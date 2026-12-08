"""Delivery, voice synthesis dispatch, sticker throttling, and bot message persistence mixin for CompanionPipeline."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func as _sql_func
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.memory_service import MemoryService
from app.models.db import ChatMessage, PersonaVersion, QQIdentity, ScheduledFollowup, StickerAsset
from app.models.schemas import GatekeeperDecision, MessageEnvelope

logger = logging.getLogger(__name__)


class BrainDeliveryMixin:
    """Handles bubble/voice/sticker delivery, gateway receipts, and L1 bot message write-back."""

    def _compute_bubble_delay(self, bubble_text: str) -> float:
        if self.bubble_delay_max_seconds <= 0.0:
            return 0.0
        base = 0.55 + len(bubble_text.strip()) * 0.04 + random.uniform(0.0, 0.25)
        return max(self.bubble_delay_min_seconds, min(self.bubble_delay_max_seconds, base))

    async def _can_send_sticker(self, scope: str) -> tuple[bool, str]:
        if self.sticker_cooldown_seconds <= 0.0 and self.sticker_min_reply_gap <= 0:
            return True, "disabled"
        state = await self.store.get_sticker_throttle_state(scope)
        if "last_sent_ts" not in state:
            return True, "first"
        elapsed = max(0.0, time.time() - float(state["last_sent_ts"]))
        replies_since = int(state.get("replies_since", 0))
        if self.sticker_cooldown_seconds > 0.0 and elapsed < self.sticker_cooldown_seconds:
            return False, f"cooldown:{int(elapsed)}s<{int(self.sticker_cooldown_seconds)}s"
        if self.sticker_min_reply_gap > 0 and replies_since < self.sticker_min_reply_gap:
            return False, f"reply_gap:{replies_since}<{self.sticker_min_reply_gap}"
        return True, "ok"

    async def _synthesize_and_deliver_voice(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        persona: PersonaVersion,
        request_id: str,
        target_id: int | None,
        text: str,
        intent: str,
        emotion: str = "neutral",
        trigger: str = "rule",
    ) -> tuple[dict[str, Any], list[tuple[str, str | None]], Any | None]:
        """Synthesize 1..N voice segments and deliver via OneBot with per-segment receipts and trace metadata."""
        assert self.tts_service is not None
        dest_id = target_id or envelope.sender_qq
        t_tts = time.perf_counter()
        if hasattr(self.tts_service, "synthesize_segments_and_record"):
            tts_res = await self.tts_service.synthesize_segments_and_record(
                session=session,
                scene=envelope.scene,
                target_id=dest_id,
                text=text,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
            )
        else:
            tts_res = await self.tts_service.synthesize_and_record(
                session=session,
                scene=envelope.scene,
                target_id=dest_id,
                text=text,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
            )

        seg_list = tts_res.get("segments") or ([tts_res] if tts_res.get("style_tag") else [])
        style_tags = [str(t) for t in (tts_res.get("style_tags") or []) if t] or [
            str(seg.get("style_tag")) for seg in seg_list if seg.get("style_tag")
        ]
        tts_meta: dict[str, Any] = {
            "intent": intent,
            "trigger": trigger,
            "segment_count": tts_res.get("segment_count", 1),
            "duration_seconds": tts_res.get("duration_seconds"),
            "style_tags": style_tags,
        }
        if not tts_res["ok"]:
            tts_meta["fallback_reason"] = str(tts_res.get("reason") or "tts_fallback")[:200]
        await self._trace(
            session,
            request_id,
            envelope.scene,
            envelope.group_id,
            "tts",
            "synthesized" if tts_res["ok"] else "fallback",
            latency_ms=int((time.perf_counter() - t_tts) * 1000),
            error_type=None if tts_res["ok"] else str(tts_res.get("reason") or "tts_fallback")[:64],
            meta=tts_meta,
        )
        if not tts_res["ok"]:
            return tts_res, [], None

        segments = tts_res.get("segments") or [tts_res]
        sent_items: list[tuple[str, str | None]] = []
        unsent_texts: list[str] = []
        last_out = None
        for idx, seg in enumerate(segments):
            if idx > 0:
                await asyncio.sleep(0.5)
            t_ob = time.perf_counter()
            out = await self.adapter.send_voice(session, envelope.scene, dest_id, seg["audio_b64"])
            out.request_id = request_id
            last_out = out
            await self.tts_service.mark_onebot_receipt(session, seg["delivery_id"], out.onebot_echo, out.onebot_status)
            await self._trace(
                session,
                request_id,
                envelope.scene,
                envelope.group_id,
                "onebot",
                out.onebot_status,
                latency_ms=int((time.perf_counter() - t_ob) * 1000),
                meta={"segment_index": idx + 1, "segment_count": len(segments)},
            )
            from app.core.tts_service import strip_tts_emotion_tags

            raw_seg = str(seg.get("cleaned_text") or "").strip()
            is_part = raw_seg.startswith("(") and raw_seg.endswith(")") and "/" in raw_seg
            clean_full = strip_tts_emotion_tags(text) or text
            seg_text = ("" if is_part else strip_tts_emotion_tags(raw_seg)) or (clean_full if idx == 0 else "")
            if out.status == "sent":
                sent_items.append((seg_text or clean_full, out.onebot_message_id))
            elif seg_text:
                unsent_texts.append(seg_text)

        if sent_items:
            if unsent_texts:
                remainder = " ".join(t for t in unsent_texts if t).strip()
                if remainder:
                    rem_out = await self.adapter.send_message(session, envelope.scene, dest_id, remainder)
                    rem_out.request_id = request_id
                    if rem_out.status == "sent":
                        sent_items.append((remainder, rem_out.onebot_message_id))
            record_items: list[tuple[str, str | None]] = []
            seen_txt: set[str] = set()
            for it_txt, it_mid in sent_items:
                clean_it = strip_tts_emotion_tags(it_txt) or it_txt
                if clean_it and clean_it not in seen_txt:
                    seen_txt.add(clean_it)
                    record_items.append((clean_it, it_mid))
            await self._record_bot_chat_messages(
                session=session, envelope=envelope, persona=persona, request_id=request_id,
                target_id=target_id, sent_items=record_items or sent_items[:1], should_quote=False,
            )
            if envelope.scene == "group" and envelope.group_id is not None:
                await self.store.record_user_attention(
                    envelope.group_id,
                    envelope.sender_qq,
                    ttl_seconds=int(self.gatekeeper.attention_decay_seconds) + 20,
                )
                await self.store.record_group_bot_activity(
                    envelope.group_id,
                    ttl_seconds=max(180, int(self.gatekeeper.group_topic_warmth_seconds) + 30),
                )
        return tts_res, sent_items, last_out

    async def _finalize_reply_delivery(
        self,
        session: AsyncSession,
        payload: dict[str, Any],
        group_id: int | None = None,
        generation_id: int | None = None,
    ) -> dict[str, Any]:
        request_id: str = payload["request_id"]
        envelope: MessageEnvelope = payload["envelope"]
        decision: GatekeeperDecision = payload["decision"]
        persona: PersonaVersion = payload["persona"]
        target_id: int | None = payload["target_id"]
        should_quote: bool = payload["should_quote"]
        bubbles: list[str] = payload["bubbles"]
        filler_delivery: dict[str, Any] | None = payload["filler_delivery"]
        filler_text: str | None = payload["filler_text"]
        search_queries: list[str] = payload["search_queries"]
        sticker_tags: list[str] = payload["sticker_tags"]
        completion = payload["completion"]

        t_ob = time.perf_counter()
        deliveries = [filler_delivery] if filler_delivery else []
        sent_bubbles: list[str] = []
        sent_bubble_records: list[tuple[str, str | None]] = []
        cancelled_stale = False
        has_promised_followup = bool(filler_delivery) or bool(search_queries)

        for idx, bubble in enumerate(bubbles):
            if generation_id is not None and group_id is not None:
                if idx == 0 and self.bubble_delay_max_seconds > 0.0 and self.natural_first_bubble_delay_max_seconds > 0.0:
                    first_delay = min(self.natural_first_bubble_delay_max_seconds, max(0.35, len(bubble) * 0.035))
                    await asyncio.sleep(first_delay)
                elif idx > 0:
                    delay = self._compute_bubble_delay(bubble)
                    if delay > 0.0:
                        await asyncio.sleep(delay)
                if await self.store.is_recalled(envelope.message_id):
                    cancelled_stale = True
                    break
                if self._group_generations.get(group_id) != generation_id:
                    if has_promised_followup or (decision.action == "direct_pass" and idx == 0):
                        if idx == 0 and envelope.scene == "group":
                            should_quote = True
                    else:
                        cancelled_stale = True
                        break

            reply_id = envelope.message_id if (idx == 0 and should_quote) else None
            delivery = await self.adapter.send_message(
                session=session,
                scene=envelope.scene,
                target_id=target_id or envelope.sender_qq,
                text=bubble,
                reply_to_msg_id=reply_id,
            )
            delivery.request_id = request_id
            delivery.gatekeeper_action = decision.action
            delivery.trigger_msg_id = envelope.message_id
            delivery.feedback_status = "pending" if envelope.scene == "group" else "none"
            deliveries.append(
                {
                    "id": delivery.id,
                    "text": bubble,
                    "status": delivery.status,
                    "onebot_status": delivery.onebot_status,
                    "onebot_message_id": delivery.onebot_message_id,
                }
            )
            if delivery.status == "sent":
                sent_bubbles.append(bubble)
                sent_bubble_records.append((bubble, delivery.onebot_message_id))

        receipt_statuses = {delivery["onebot_status"] for delivery in deliveries}
        text_status = next(
            (status for status in ("failed", "unverified", "submitted", "accepted") if status in receipt_statuses),
            "skipped",
        )
        await self._trace(
            session, request_id, envelope.scene, envelope.group_id, "onebot",
            text_status,
            latency_ms=int((time.perf_counter() - t_ob) * 1000),
            meta={"bubbles": len(deliveries), "cancelled_stale": cancelled_stale},
        )
        if not sent_bubbles and cancelled_stale:
            return {"handled": "aborted_stale_generation", "request_id": request_id, "decision": decision.model_dump()}

        sticker_scope = (
            f"group:{envelope.group_id}"
            if (envelope.scene == "group" and envelope.group_id is not None)
            else f"private:{target_id or envelope.sender_qq}"
        )
        sent_sticker = None
        if not cancelled_stale and sticker_tags and self.sticker_service is not None:
            allowed, throttle_reason = await self._can_send_sticker(sticker_scope)
            if not allowed:
                logger.info("Sticker suppressed for %s (%s): tag=%s", sticker_scope, throttle_reason, sticker_tags[0])
            else:
                asset = await self.sticker_service.pick_sticker_for_tag(session, sticker_tags[0])
                if asset and (asset.source_url or asset.file_path):
                    from pathlib import Path as _Path

                    src_url = (asset.source_url or "").strip()
                    local_path = (asset.file_path or "").strip()
                    is_ephemeral_qq_url = any(
                        host in src_url.lower()
                        for host in ("multimedia.nt.qq.com.cn", "gchat.qpic.cn", "c2cpicdw.qpic.cn")
                    )
                    if local_path and _Path(local_path).is_file() and (not src_url or is_ephemeral_qq_url):
                        sticker_source = local_path
                    else:
                        sticker_source = src_url or local_path
                    stk_out = await self.adapter.send_sticker(
                        session,
                        envelope.scene,
                        target_id or envelope.sender_qq,
                        sticker_source,
                    )
                    stk_out.request_id = request_id
                    stk_out.feedback_status = "none"
                    if stk_out.status == "sent":
                        sent_sticker = {"id": asset.id, "tag": sticker_tags[0], "phash": asset.phash}
                        await self.store.record_sticker_sent(sticker_scope)
                        await self._record_bot_sticker_message(
                            session=session,
                            envelope=envelope,
                            persona=persona,
                            request_id=request_id,
                            target_id=target_id,
                            asset=asset,
                            tag=sticker_tags[0],
                            gateway_msg_id=stk_out.onebot_message_id,
                        )
                        if envelope.scene == "group" and envelope.group_id is not None and asset.id is not None:
                            await self.store.set_pending_sticker_feedback(envelope.group_id, asset.id, ttl_seconds=120)

        if sent_sticker is None and sent_bubbles:
            await self.store.record_reply_without_sticker(sticker_scope)

        if decision.action == "direct_pass":
            speaker_ident = await session.get(QQIdentity, envelope.sender_qq)
            if speaker_ident is not None:
                speaker_ident.relationship_level = int(speaker_ident.relationship_level or 0) + 2
        if sent_bubble_records:
            await self._record_bot_chat_messages(
                session=session,
                envelope=envelope,
                persona=persona,
                request_id=request_id,
                target_id=target_id,
                sent_items=sent_bubble_records,
                should_quote=should_quote,
            )
            if envelope.scene == "group" and envelope.group_id is not None:
                await self.store.record_user_attention(
                    envelope.group_id,
                    envelope.sender_qq,
                    ttl_seconds=int(self.gatekeeper.attention_decay_seconds) + 20,
                )
                await self.store.record_group_bot_activity(
                    envelope.group_id,
                    ttl_seconds=max(180, int(self.gatekeeper.group_topic_warmth_seconds) + 30),
                )
            await self._mark_inline_followups(
                session,
                payload.get("pending_followups") or [],
                " ".join(sent_bubbles),
            )

        await self.event_bus.emit(
            "on_reply_sent",
            {"request_id": request_id, "scene": envelope.scene, "target_id": target_id, "bubbles": sent_bubbles, "sticker": sent_sticker},
        )
        return {
            "handled": decision.action,
            "request_id": request_id,
            "decision": decision.model_dump(),
            "bubbles": sent_bubbles or bubbles,
            "deliveries": deliveries,
            "filler": filler_text,
            "search_queries": search_queries,
            "sticker": sent_sticker,
            "cancelled_stale": cancelled_stale,
            "provider": completion.provider_name,
            "used_fallback": completion.used_fallback,
        }

    async def _mark_inline_followups(
        self,
        session: AsyncSession,
        pending_followups: list[dict[str, Any]],
        reply_text: str,
    ) -> None:
        """Mark inline-surfaced followups as surfaced, and promote to sent if reply actually asked about it."""
        if not pending_followups:
            return
        try:
            now_utc = datetime.now(timezone.utc)
            reply_toks = {t for t in MemoryService._tokenize_for_recall(reply_text) if len(t) >= 2}
            for fup in pending_followups:
                fid = fup.get("id") if isinstance(fup, dict) else None
                if not fid:
                    continue
                row = await session.get(ScheduledFollowup, int(fid))
                if row is None or row.status != "pending":
                    continue
                row.surfaced_at = now_utc
                topic_toks = {t for t in MemoryService._tokenize_for_recall(row.topic) if len(t) >= 2}
                if topic_toks and (topic_toks & reply_toks):
                    row.status = "sent"
                    row.sent_at = now_utc
            await session.flush()
        except Exception as exc:
            logger.debug("Mark inline followups skipped [%s]: %s", type(exc).__name__, exc)

    async def _record_bot_chat_messages(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        persona: PersonaVersion,
        request_id: str,
        target_id: int | None,
        sent_items: list[tuple[str, str | None]],
        should_quote: bool,
        fallback_suffix: str | None = None,
    ) -> None:
        """Persist each actually-sent bot bubble with its real gateway message_id and internal request_id."""
        bot_qq = envelope.self_qq or self.adapter.bot_qq
        if not bot_qq or not sent_items:
            return
        await self.identity_service.ensure_bot_identity_stub(session, bot_qq, persona.bot_name)
        peer_qq = (target_id or envelope.sender_qq) if envelope.scene == "private" else None
        for idx, (bubble_text, gateway_msg_id) in enumerate(sent_items):
            if gateway_msg_id:
                msg_id = str(gateway_msg_id)
            elif fallback_suffix:
                msg_id = f"bot_{request_id}_{fallback_suffix}"
            elif len(sent_items) == 1:
                msg_id = f"bot_{request_id}"
            else:
                msg_id = f"bot_{request_id}_{idx}"
            session.add(
                ChatMessage(
                    message_id=msg_id,
                    request_id=request_id,
                    scene=envelope.scene,
                    group_id=envelope.group_id,
                    peer_qq=peer_qq,
                    sender_qq=bot_qq,
                    sender_display_name=persona.bot_name,
                    raw_text=bubble_text,
                    expanded_reply_text=f"{envelope.display_name}: {envelope.raw_text}" if (idx == 0 and should_quote) else None,
                    gatekeeper_decision="bot_reply",
                    gatekeeper_score=1.0,
                    is_recalled=False,
                    is_ambient_only=False,
                )
            )
        await session.flush()

    async def _record_bot_sticker_message(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        persona: PersonaVersion,
        request_id: str,
        target_id: int | None,
        asset: StickerAsset,
        tag: str,
        gateway_msg_id: str | None = None,
    ) -> None:
        """Write lightweight visual-tagged ChatMessage to L1 when bot sends a sticker (fixes sticker amnesia)."""
        bot_qq = envelope.self_qq or self.adapter.bot_qq
        if not bot_qq:
            return
        await self.identity_service.ensure_bot_identity_stub(session, bot_qq, persona.bot_name)
        peer_qq = (target_id or envelope.sender_qq) if envelope.scene == "private" else None
        tags = list(asset.emotion_tags or ([tag] if tag else []))[:3]
        hint = (asset.context_hint or "").strip()
        summary = f"[发送表情包: {', '.join(tags) or '斗图'}]"
        if hint:
            summary += f" ({hint[:40]})"
        msg_id = str(gateway_msg_id or f"bot_{request_id}_stk")
        session.add(
            ChatMessage(
                message_id=msg_id,
                request_id=request_id,
                scene=envelope.scene,
                group_id=envelope.group_id,
                peer_qq=peer_qq,
                sender_qq=bot_qq,
                sender_display_name=persona.bot_name,
                raw_text=summary,
                media_meta=[
                    {
                        "type": "sticker",
                        "sticker_id": asset.id,
                        "phash": asset.phash,
                        "tags": tags,
                        "context_hint": hint,
                    }
                ],
                gatekeeper_decision="bot_reply",
                gatekeeper_score=1.0,
                is_recalled=False,
                is_ambient_only=False,
            )
        )
        await session.flush()

    async def count_newer_group_messages(
        self,
        session: AsyncSession,
        group_id: int,
        target_message_id: str,
    ) -> int:
        target_row = (
            await session.execute(
                select(ChatMessage.id)
                .where(ChatMessage.group_id == group_id, ChatMessage.message_id == target_message_id)
                .order_by(ChatMessage.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if target_row is None:
            return 0
        return int(
            (
                await session.execute(
                    select(_sql_func.count(ChatMessage.id)).where(
                        ChatMessage.group_id == group_id,
                        ChatMessage.scene == "group",
                        ChatMessage.id > target_row,
                    )
                )
            ).scalar_one()
            or 0
        )

    async def should_quote_target(
        self,
        session: AsyncSession,
        group_id: int,
        target_message_id: str,
        elapsed_seconds: float = 0.0,
        after_filler: bool = False,
    ) -> bool:
        """Smart Quoting: quote if buried by >=N newer messages, reply took >=25s, or newer msgs arrived after filler."""
        if elapsed_seconds >= self.smart_quote_min_delay_seconds:
            return True
        newer_count = await self.count_newer_group_messages(session, group_id, target_message_id)
        if after_filler and newer_count >= 1:
            return True
        return newer_count >= self.smart_quote_min_intervening
