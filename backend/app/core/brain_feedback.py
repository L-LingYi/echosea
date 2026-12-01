"""Social feedback evaluation, sticker feedback, access control, poke batching, and burst merge mixin."""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import check_inbound_access, get_access_control
from app.core.sticker_service import POSITIVE_REACTION_CUES
from app.models.db import ChatMessage, OutboxDelivery, PersonaVersion, PipelineTrace, QQIdentity, StickerAsset
from app.models.schemas import GatekeeperDecision, MessageEnvelope

logger = logging.getLogger(__name__)

REJECTION_FEEDBACK_CUES = (
    "闭嘴",
    "别说话",
    "别回了",
    "少插嘴",
    "别接话",
    "没问你",
    "不是问你",
    "人工智障",
    "答非所问",
    "烦死了",
    "真蠢",
    "智障",
)
ENGAGEMENT_FEEDBACK_CUES = (
    "哈哈",
    "笑死",
    "草",
    "确实",
    "对对",
    "牛",
    "666",
    "好家伙",
    "有道理",
    "懂了",
    "谢谢",
    "谢啦",
    "不错",
    "可以",
    "真的假的",
    "细说",
    "乐",
    "典",
    "绷不住",
)


class BrainFeedbackMixin:
    """Handles inbound ACL, poke notices, burst merging, and post-reply social/sticker feedback."""

    @staticmethod
    def _merge_burst_envelopes(batch: list[MessageEnvelope]) -> MessageEnvelope:
        """Combine rapid consecutive envelopes from the same speaker into one envelope."""
        if len(batch) == 1:
            return batch[0]
        latest = batch[-1]
        texts = [e.raw_text.strip() for e in batch if (e.raw_text or "").strip()]
        merged_mentions: list[int] = []
        merged_media: list[dict[str, Any]] = []
        for env in batch:
            for qq in env.mentioned_qqs:
                if qq not in merged_mentions:
                    merged_mentions.append(qq)
            merged_media.extend(env.media_meta)
        return latest.model_copy(
            update={
                "raw_text": "\n".join(texts),
                "mentioned_qqs": merged_mentions,
                "media_meta": merged_media,
            }
        )

    async def _check_raw_access_control(
        self,
        session: AsyncSession,
        raw_event: dict[str, Any],
    ) -> tuple[bool, str]:
        """Fast complete-intercept ACL check before any message persistence or model work."""
        post_type = raw_event.get("post_type")
        if post_type == "message":
            scene = "group" if raw_event.get("message_type") == "group" else "private"
            gid = int(raw_event["group_id"]) if scene == "group" and raw_event.get("group_id") else None
            sender = raw_event.get("sender") or {}
            uid = int(raw_event.get("user_id") or sender.get("user_id") or 0)
        elif post_type == "notice":
            gid = int(raw_event["group_id"]) if raw_event.get("group_id") else None
            scene = "group" if gid else "private"
            uid = int(raw_event.get("user_id") or 0)
        else:
            return True, "ok"

        cfg = await get_access_control(session)
        return check_inbound_access(cfg, scene=scene, group_id=gid, sender_qq=uid, admin_qq=self.admin_qq)

    async def _process_batched_poke(self, session_factory: Any, raw_event: dict[str, Any], poke_count: int) -> dict[str, Any]:
        async with session_factory() as s:
            res = await self._handle_poke_notice(s, raw_event, poke_count=poke_count, request_id=f"req_{uuid.uuid4().hex[:12]}")
            await s.commit()
            return res

    async def _handle_poke_notice(
        self,
        session: AsyncSession,
        raw_event: dict[str, Any],
        *,
        poke_count: int,
        request_id: str,
    ) -> dict[str, Any]:
        bot_qq = int(raw_event.get("self_id") or self.adapter.bot_qq or 0)
        target_id = int(raw_event.get("target_id") or 0)
        sender_qq = int(raw_event.get("user_id") or 0)
        gid = int(raw_event["group_id"]) if raw_event.get("group_id") else None
        scene = "group" if gid else "private"
        if bot_qq and target_id and target_id != bot_qq:
            return {"handled": "poke_other_ignored", "request_id": request_id}
        if sender_qq <= 0 or (bot_qq and sender_qq == bot_qq):
            return {"handled": "poke_self_ignored", "request_id": request_id}

        acl = await get_access_control(session)
        if sender_qq in set(acl.get("action_blacklist") or []):
            return {"handled": "poke_action_blacklisted", "request_id": request_id}

        # Positive interaction signal for elastic anti-harassment state machine
        scope = f"group:{gid}" if gid else f"private:{sender_qq}"
        await self.social_action_service.record_positive_reaction(scope, sender_qq)

        ident = await session.get(QQIdentity, sender_qq)
        disp = (ident.nickname if ident and ident.nickname else str(sender_qq))
        env = MessageEnvelope(
            message_id=f"poke_{request_id}",
            scene=scene,  # type: ignore[arg-type]
            group_id=gid,
            sender_qq=sender_qq,
            sender_nickname=disp,
            raw_text=f"（刚才连戳了你 {poke_count} 下，你可以俏皮回应或酌情反戳回去）",
            mentioned_qqs=[bot_qq] if bot_qq else [],
            self_qq=bot_qq,
        )
        return await self.process_envelope(session, env, request_id=request_id)

    async def _get_recent_pending_outbox_rows(
        self,
        session: AsyncSession,
        group_id: int,
        now_utc: datetime,
    ) -> list[OutboxDelivery]:
        cutoff = now_utc - timedelta(seconds=120)
        return list(
            (
                await session.execute(
                    select(OutboxDelivery)
                    .where(
                        OutboxDelivery.scene == "group",
                        OutboxDelivery.target_id == group_id,
                        OutboxDelivery.status == "sent",
                        OutboxDelivery.feedback_status == "pending",
                        OutboxDelivery.created_at >= cutoff,
                    )
                    .order_by(OutboxDelivery.created_at.desc())
                    .limit(5)
                )
            )
            .scalars()
            .all()
        )

    async def _apply_social_feedback_verdict(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        pending_rows: list[OutboxDelivery],
        verdict: str,
        now_utc: datetime,
    ) -> str:
        latest = pending_rows[0]
        target_req_id = latest.request_id
        for row in pending_rows:
            if row.request_id == target_req_id or target_req_id is None:
                row.feedback_status = verdict
                row.feedback_updated_at = now_utc

        ident = await session.get(QQIdentity, envelope.sender_qq)
        if ident is not None:
            delta = 1 if verdict == "engaged" else -2
            ident.relationship_level = max(0, int(ident.relationship_level or 0) + delta)

        if verdict == "engaged" and target_req_id:
            trace_row = (
                await session.execute(
                    select(PipelineTrace)
                    .where(PipelineTrace.request_id == target_req_id, PipelineTrace.stage == "main_brain")
                    .order_by(PipelineTrace.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            ep_ids = (trace_row.meta_json or {}).get("recalled_episode_ids", []) if trace_row else []
            if ep_ids:
                await self.memory_service.reinforce_episodes(session, ep_ids)

        await session.flush()
        return verdict

    async def _evaluate_inbound_social_feedback(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        persona: PersonaVersion,
        replied_to_bot: bool,
    ) -> str | None:
        """Backfill implicit social feedback (engaged / rejected) on bot group replies within 120s."""
        if envelope.scene != "group" or envelope.group_id is None:
            return None
        bot_qq = envelope.self_qq or self.adapter.bot_qq
        if bot_qq and envelope.sender_qq == bot_qq:
            return None

        now_utc = datetime.now(timezone.utc)
        pending_rows = await self._get_recent_pending_outbox_rows(session, envelope.group_id, now_utc)
        if not pending_rows:
            return None

        latest = pending_rows[0]
        text = (envelope.raw_text or "").strip()
        bot_mentioned = bool(bot_qq and bot_qq in envelope.mentioned_qqs)
        if not text and not replied_to_bot and not bot_mentioned:
            return None

        other_mentioned = any(q != bot_qq for q in envelope.mentioned_qqs)
        all_names = [n.strip().lower() for n in [persona.bot_name, *(persona.aliases or [])] if n and n.strip()]
        mentions_bot_name = bool(text) and any(name in text.lower() for name in all_names)

        verdict: str | None = None
        if text and any(cue in text for cue in REJECTION_FEEDBACK_CUES) and (replied_to_bot or bot_mentioned or mentions_bot_name or not other_mentioned):
            verdict = "rejected"
        elif text and latest.trigger_msg_id:
            orig_msg = (
                await session.execute(
                    select(ChatMessage)
                    .where(ChatMessage.message_id == latest.trigger_msg_id, ChatMessage.group_id == envelope.group_id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if orig_msg is not None and orig_msg.sender_qq == envelope.sender_qq and not replied_to_bot:
                q1 = self.memory_service._tokenize_for_recall(orig_msg.raw_text)
                q2 = self.memory_service._tokenize_for_recall(text)
                if q1 and q2 and (len(q1 & q2) / len(q1 | q2)) >= 0.75:
                    verdict = "rejected"

        if verdict is None and not other_mentioned:
            if replied_to_bot or bot_mentioned or mentions_bot_name or (text and any(cue in text for cue in ENGAGEMENT_FEEDBACK_CUES)):
                verdict = "engaged"

        if verdict is None:
            return None

        return await self._apply_social_feedback_verdict(session, envelope, pending_rows, verdict, now_utc)

    async def _confirm_post_gatekeeper_engagement(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        decision: GatekeeperDecision,
        pre_verdict: str | None,
    ) -> str | None:
        """Confirm engagement when gatekeeper recognizes active continuation/follow-up with the bot."""
        if envelope.scene != "group" or envelope.group_id is None or pre_verdict is not None:
            return None
        bot_qq = envelope.self_qq or self.adapter.bot_qq
        if bot_qq and envelope.sender_qq == bot_qq:
            return None
        if decision.action not in ("direct_pass", "soft_entry"):
            return None
        reason_code = self._gatekeeper_reason_code(decision)
        if decision.target not in ("bot", "third_person_about_bot") and reason_code not in (
            "attention_passed",
            "group_warmth_passed",
        ):
            return None
        bot_mentioned = bool(bot_qq and bot_qq in envelope.mentioned_qqs)
        other_mentioned = any(q != bot_qq for q in envelope.mentioned_qqs)
        if other_mentioned and not bot_mentioned:
            return None

        now_utc = datetime.now(timezone.utc)
        pending_rows = await self._get_recent_pending_outbox_rows(session, envelope.group_id, now_utc)
        if not pending_rows:
            return None
        return await self._apply_social_feedback_verdict(session, envelope, pending_rows, "engaged", now_utc)

    async def _evaluate_sticker_social_feedback(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
    ) -> None:
        """Close 120s feedback loop on bot-sent stickers: follow-up sticker/laugh boosts weight; negative cues decay."""
        if envelope.scene != "group" or envelope.group_id is None or self.sticker_service is None:
            return
        pending = await self.store.get_pending_sticker_feedback(envelope.group_id)
        if not pending:
            return
        sticker_id = int(pending.get("sticker_id") or 0)
        sent_ts = float(pending.get("ts") or 0.0)
        if sticker_id <= 0:
            return
        elapsed = time.time() - sent_ts
        txt = (envelope.raw_text or "").strip()
        has_media_reply = any(isinstance(m, dict) and m.get("type") in ("image", "mface") for m in (envelope.media_meta or []))
        if elapsed <= 120.0:
            if has_media_reply or any(c in txt for c in POSITIVE_REACTION_CUES):
                await self.sticker_service.record_sticker_feedback(session, sticker_id, positive=True)
                await self.store.clear_pending_sticker_feedback(envelope.group_id)
            elif any(c in txt for c in (*REJECTION_FEEDBACK_CUES, "冷场", "尴尬", "不好笑", "烂图")):
                await self.sticker_service.record_sticker_feedback(session, sticker_id, positive=False)
                await self.store.clear_pending_sticker_feedback(envelope.group_id)
        else:
            await self.sticker_service.record_sticker_feedback(session, sticker_id, positive=False)
            await self.store.clear_pending_sticker_feedback(envelope.group_id)
