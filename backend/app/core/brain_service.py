"""Main Brain Service (v1.8):
- Unified `request_id` privacy-safe pipeline tracing (inbound -> gatekeeper -> main_brain -> tts -> onebot).
- Wires `gatekeeper` model slot (native TypeSafe AI Jev System One or OpenAI-compatible fallback).
- Per-group async lock serialization + optional WS burst debouncing + Multimodal vision cache.
- Delegates prompt construction to `prompt_builder` and web search sessions to `search_orchestrator`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import random
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func as _sql_func
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.access_control import check_inbound_access, get_access_control
from app.core.asr_service import CloudASRService
from app.core.event_bus import PluginEventBus
from app.core.expression_service import ExpressionBankService
from app.core.gatekeeper import GatekeeperService, is_short_filler
from app.core.identity_service import IdentityService
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.mood_service import MoodDriftService
from app.core.multimodal_service import MultimodalService, compute_dhash, is_sticker_media, resolve_image_phash
from app.core.proactive_service import ProactiveOutreachService
from app.core.profile_schema import format_acquaintance_brief, normalize_profile
from app.core.prompt_builder import (
    DEFAULT_BANNED_PHRASES,
    DEFAULT_SYSTEM_PROMPT,
    build_prompt_messages,
    format_casual_bubbles,
    sanitize_anti_ai_flavor,
    split_natural_bubbles,
)
from app.core.redis_store import MessageDebouncer, StateStore
from app.core.safety_guard import SafetyGuardService, sanitize_untrusted_text
from app.core.search_orchestrator import WEB_SEARCH_TOOLS, SearchOrchestrator
from app.core.snowluma_adapter import SnowLumaAdapter
from app.core.social_action_service import (
    SOCIAL_TOOL_NAMES,
    SocialActionService,
    detect_fake_action_claim,
    get_social_autonomy_config,
)
from app.core.sticker_service import POSITIVE_REACTION_CUES, StickerService, extract_sticker_tags
from app.core.tts_service import DoubaoTTSService, detect_voice_intent, strip_tts_emotion_tags
from app.core.web_perception_service import WebPerceptionService
from app.models.db import (
    ChatMessage, SelfLifeState,
    EvolutionSuggestion,
    ImageVisionCache,
    OutboxDelivery,
    PersonaVersion,
    PipelineTrace,
    QQIdentity,
    StickerAsset,
    SystemConfig,
)
from app.models.schemas import GatekeeperDecision, MessageEnvelope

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

logger = logging.getLogger(__name__)
_TTS_TAG_BLOCK_RE = re.compile(r"<tts\s*>([\s\S]+?)</tts\s*>", re.IGNORECASE)

__all__ = [
    "CompanionPipeline",
    "DEFAULT_BANNED_PHRASES",
    "DEFAULT_SYSTEM_PROMPT",
    "WEB_SEARCH_TOOLS",
    "format_casual_bubbles",
    "sanitize_anti_ai_flavor",
    "split_natural_bubbles",
]


class CompanionPipeline:
    """End-to-end orchestrator across all subsystems with unified request_id tracing."""

    def __init__(
        self,
        store: StateStore,
        identity_service: IdentityService,
        gatekeeper: GatekeeperService,
        memory_service: MemoryService,
        model_hub: ModelHubService,
        adapter: SnowLumaAdapter,
        event_bus: PluginEventBus,
        sticker_service: StickerService | None = None,
        tts_service: DoubaoTTSService | None = None,
        web_perception: WebPerceptionService | None = None,
        multimodal_service: MultimodalService | None = None,
        admin_qq: int = 0,
        group_rate_limit_per_min: int = 12,
        global_rate_limit_per_min: int = 40,
        ambient_summary_trigger_count: int = 20,
        ideal_gatekeeper_ms: int = 5000,
        ideal_reply_ms: int = 15000,
        gatekeeper_fallback_timeout_seconds: float = 18.0,
        stale_soft_entry_seconds: float = 35.0,
        stale_soft_entry_min_msgs: int = 5,
        smart_quote_min_intervening: int = 3,
        smart_quote_min_delay_seconds: float = 25.0,
        debounce_window_seconds: float = 0.0,
        debounce_max_wait_seconds: float = 6.0,
        bubble_delay_min_seconds: float = 0.0,
        bubble_delay_max_seconds: float = 0.0,
        sticker_cooldown_seconds: float = 180.0,
        sticker_min_reply_gap: int = 3,
        enable_background_image_caption: bool = True,
        session_factory: Any = None,
        asr_service: CloudASRService | None = None,
        expression_service: ExpressionBankService | None = None,
        proactive_service: ProactiveOutreachService | None = None,
        mood_service: MoodDriftService | None = None,
        safety_guard: SafetyGuardService | None = None,
        social_action_service: SocialActionService | None = None,
        main_brain_temperature: float = 0.78,
        main_brain_frequency_penalty: float = 0.05,
        link_preview_enabled: bool = True,
        natural_first_bubble_delay_max_seconds: float = 0.0,
    ) -> None:
        self.store = store
        self.identity_service = identity_service
        self.gatekeeper = gatekeeper
        self.memory_service = memory_service
        self.model_hub = model_hub
        self.adapter = adapter
        self.event_bus = event_bus
        self.sticker_service = sticker_service
        self.tts_service = tts_service
        self.web_perception = web_perception
        self.multimodal_service = multimodal_service
        self.asr_service = asr_service
        self.expression_service = expression_service or ExpressionBankService()
        self.proactive_service = proactive_service
        self.mood_service = mood_service or MoodDriftService(store=store)
        self.safety_guard = safety_guard or SafetyGuardService()
        self.social_action_service = social_action_service or SocialActionService(
            store=store,
            adapter=adapter,
            admin_qq=admin_qq,
        )
        self.main_brain_temperature = float(main_brain_temperature)
        self.main_brain_frequency_penalty = float(main_brain_frequency_penalty)
        self.link_preview_enabled = bool(link_preview_enabled)
        self.natural_first_bubble_delay_max_seconds = max(0.0, float(natural_first_bubble_delay_max_seconds))
        self.search_orchestrator = SearchOrchestrator(model_hub=model_hub, web_perception=web_perception)
        self.admin_qq = admin_qq
        self.group_rate_limit_per_min = group_rate_limit_per_min
        self.global_rate_limit_per_min = global_rate_limit_per_min
        self.ambient_summary_trigger_count = ambient_summary_trigger_count
        self.ideal_gatekeeper_ms = ideal_gatekeeper_ms
        self.ideal_reply_ms = ideal_reply_ms
        self.gatekeeper_fallback_timeout_seconds = gatekeeper_fallback_timeout_seconds
        self.stale_soft_entry_seconds = stale_soft_entry_seconds
        self.stale_soft_entry_min_msgs = stale_soft_entry_min_msgs
        self.smart_quote_min_intervening = smart_quote_min_intervening
        self.smart_quote_min_delay_seconds = smart_quote_min_delay_seconds
        self._debounce_window_seconds = max(0.0, float(debounce_window_seconds))
        self.debouncer = MessageDebouncer(
            window_seconds=self._debounce_window_seconds or 2.2,
            max_wait_seconds=debounce_max_wait_seconds,
        )
        self.bubble_delay_min_seconds = max(0.0, float(bubble_delay_min_seconds))
        self.bubble_delay_max_seconds = max(self.bubble_delay_min_seconds, float(bubble_delay_max_seconds))
        self.sticker_cooldown_seconds = max(0.0, float(sticker_cooldown_seconds))
        self.sticker_min_reply_gap = max(0, int(sticker_min_reply_gap))
        self.enable_background_image_caption = bool(enable_background_image_caption)
        self._session_factory = session_factory
        self._group_msg_counters: dict[int, int] = {}
        # LRU-capped dicts: evict oldest entry when exceeding _GROUP_DICT_MAX to prevent
        # memory leak from unlimited group registration over long uptime.
        self._group_locks: dict[int, asyncio.Lock] = {}
        self._group_generations: dict[int, int] = {}
        self._bg_caption_sem = asyncio.Semaphore(1)
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    # Maximum number of distinct groups tracked in-memory. Groups beyond this cap evict
    # the oldest unlocked entry (LRU-style) to bound memory usage.
    _GROUP_DICT_MAX: int = 2048

    build_prompt_messages = staticmethod(build_prompt_messages)

    def _get_group_lock(self, group_id: int) -> asyncio.Lock:
        lock = self._group_locks.get(group_id)
        if lock is None:
            lock = asyncio.Lock()
            if len(self._group_locks) >= self._GROUP_DICT_MAX:
                # Evict oldest unlocked entry to keep memory bounded
                for oldest_id, oldest_lock in list(self._group_locks.items()):
                    if not oldest_lock.locked():
                        del self._group_locks[oldest_id]
                        self._group_generations.pop(oldest_id, None)
                        self._group_msg_counters.pop(oldest_id, None)
                        break
            self._group_locks[group_id] = lock
        return lock

    def _next_group_generation(self, group_id: int) -> int:
        gen = self._group_generations.get(group_id, 0) + 1
        self._group_generations[group_id] = gen
        return gen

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

    async def drain_background_tasks(self, timeout: float = 3.0) -> None:
        pending = [t for t in self._bg_tasks if not t.done()]
        if pending:
            _, still = await asyncio.wait(pending, timeout=max(0.1, timeout))
            for t in still:
                t.cancel()
            if still:
                await asyncio.gather(*still, return_exceptions=True)

    @staticmethod
    async def _trace(
        session: AsyncSession,
        request_id: str,
        scene: str,
        group_id: int | None,
        stage: str,
        status: str,
        latency_ms: int = 0,
        error_type: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Record privacy-safe stage telemetry (never logs raw chat text)."""
        session.add(
            PipelineTrace(
                request_id=request_id,
                scene=scene,
                group_id=group_id,
                stage=stage,
                status=status,
                latency_ms=latency_ms,
                error_type=error_type,
                meta_json=meta or {},
            )
        )
        logger.info(
            "trace request_id=%s scene=%s group_id=%s stage=%s status=%s latency_ms=%d error=%s",
            request_id,
            scene,
            group_id,
            stage,
            status,
            latency_ms,
            error_type or "none",
        )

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
            seg_text = str(seg.get("cleaned_text") or text)
            if out.status == "sent":
                sent_items.append((seg_text, out.onebot_message_id))
            else:
                unsent_texts.append(seg_text)

        if sent_items:
            if unsent_texts:
                remainder = " ".join(t for t in unsent_texts if t).strip()
                if remainder:
                    rem_out = await self.adapter.send_message(session, envelope.scene, dest_id, remainder)
                    rem_out.request_id = request_id
                    if rem_out.status == "sent":
                        sent_items.append((remainder, rem_out.onebot_message_id))
            await self._record_bot_chat_messages(
                session=session,
                envelope=envelope,
                persona=persona,
                request_id=request_id,
                target_id=target_id,
                sent_items=sent_items,
                should_quote=False,
            )
        return tts_res, sent_items, last_out

    async def get_active_persona(self, session: AsyncSession) -> PersonaVersion:
        stmt = select(PersonaVersion).where(PersonaVersion.is_active.is_(True)).order_by(PersonaVersion.id.desc()).limit(1)
        persona = (await session.execute(stmt)).scalar_one_or_none()
        if persona is None:
            persona = PersonaVersion(
                version_tag="v2.0-default",
                bot_name="小呆呆",
                aliases=["呆呆", "小呆"],
                system_prompt=DEFAULT_SYSTEM_PROMPT,
                few_shot_examples=[
                    {"user": "小呆呆你念一遍这个羞耻台词给大家听听", "assistant": "让我念也不是不行呀，那你先哄我两句嘛，哄好了我考虑一下"},
                    {"user": "刚才那人叫啥来着，我又忘了", "assistant": "记性这么差呀，那以后我多提醒你咯，免得哪天连我也忘了"},
                    {"user": "你们刚才私下聊啥八卦呢", "assistant": "咦，聊这个怎么不带我呀，是不是背着我有小秘密了"},
                    {"user": "小呆呆今天说话还挺机灵的嘛", "assistant": "真的假的，你平时嘴这么挑，今天怎么突然对我这么好呀"},
                    {"user": "今天累死了，还没吃饭", "assistant": "这么晚才熬完呀，快去点口热的垫垫肚子，别硬扛着"},
                    {"user": "周末去吃火锅还是烤肉好", "assistant": "火锅配冰饮料吧，听着我就想蹭一顿了"},
                ],
                banned_phrases=list(DEFAULT_BANNED_PHRASES),
                is_active=True,
            )
            session.add(persona)
            await session.flush()
        return persona

    async def resolve_effective_config(
        self,
        session: AsyncSession,
        group_id: int | None = None,
        user_qq: int | None = None,
    ) -> dict[str, Any]:
        """3-layer config inheritance: global -> group -> user."""
        merged: dict[str, Any] = {
            "enabled": True,
            "soft_entry_threshold": self.gatekeeper.soft_entry_threshold,
            "max_bubbles": 3,
        }
        scopes = [("global", "default")]
        if group_id is not None:
            scopes.append(("group", str(group_id)))
        if user_qq is not None:
            scopes.append(("user", str(user_qq)))

        for scope_type, scope_id in scopes:
            stmt = select(SystemConfig).where(
                SystemConfig.scope_type == scope_type,
                SystemConfig.scope_id == scope_id,
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row and isinstance(row.config_json, dict):
                merged.update(row.config_json)
        return merged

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

    async def handle_raw_onebot_event(self, session: AsyncSession, raw_event: dict[str, Any]) -> dict[str, Any]:
        """Entry point for synchronous/HTTP OneBot v11 events (message, notice, or request)."""
        request_id = f"req_{uuid.uuid4().hex[:12]}"
        post_type = raw_event.get("post_type")

        if post_type == "request":
            return await self.social_action_service.handle_onebot_request(session, raw_event, request_id=request_id)

        allowed, acl_reason = await self._check_raw_access_control(session, raw_event)
        if not allowed:
            return {"handled": "access_blocked", "reason": acl_reason, "request_id": request_id}

        if post_type == "notice" and raw_event.get("notice_type") in ("group_recall", "friend_recall"):
            msg_id = str(raw_event.get("message_id", ""))
            if msg_id:
                self.debouncer.remove_recalled_message(msg_id)
                await self.store.mark_recalled(msg_id)
                updated = await self.memory_service.mark_message_recalled(session, msg_id)
                await self._trace(
                    session, request_id, "group" if raw_event.get("group_id") else "private",
                    raw_event.get("group_id"), "recall", "ok", meta={"updated_rows": updated},
                )
                tease_res = None
                if raw_event.get("notice_type") == "group_recall" and raw_event.get("group_id"):
                    tease_res = await self.social_action_service.maybe_tease_group_recall(
                        session,
                        group_id=int(raw_event["group_id"]),
                        user_qq=int(raw_event.get("user_id") or 0),
                        operator_qq=int(raw_event.get("operator_id") or raw_event.get("user_id") or 0),
                        message_id=msg_id,
                        request_id=request_id,
                    )
                await self.event_bus.emit("on_message_recalled", {"message_id": msg_id, "request_id": request_id})
                return {
                    "handled": "recall",
                    "request_id": request_id,
                    "message_id": msg_id,
                    "updated_rows": updated,
                    "tease": tease_res,
                }
            return {"handled": "recall_ignored", "request_id": request_id}

        if post_type == "notice" and raw_event.get("notice_type") == "notify" and raw_event.get("sub_type") == "poke":
            return await self._handle_poke_notice(session, raw_event, poke_count=1, request_id=request_id)

        t_in = time.perf_counter()
        envelope = await self.adapter.normalize_event(raw_event, session=session)
        if envelope is None:
            return {"handled": "ignored", "request_id": request_id}

        await self._trace(
            session, request_id, envelope.scene, envelope.group_id, "inbound", "ok",
            latency_ms=int((time.perf_counter() - t_in) * 1000),
            meta={"has_reply": bool(envelope.reply_to_msg_id), "media_count": len(envelope.media_meta)},
        )
        return await self.process_envelope(session, envelope, request_id=request_id)

    async def enqueue_or_handle_raw_event(self, session_factory: Any, raw_event: dict[str, Any]) -> dict[str, Any]:
        """WebSocket ingress: checks ACL early, handles requests/recalls/pokes, debounces group chatter."""
        if self._session_factory is None:
            self._session_factory = session_factory
        post_type = raw_event.get("post_type")

        if post_type == "request":
            async with session_factory() as s:
                res = await self.handle_raw_onebot_event(s, raw_event)
                await s.commit()
                return res

        # Complete-intercept ACL gate before touching debouncer, identity, or DB message table
        async with session_factory() as s:
            allowed, acl_reason = await self._check_raw_access_control(s, raw_event)
        if not allowed:
            return {"handled": "access_blocked", "reason": acl_reason}

        if post_type == "notice" and raw_event.get("notice_type") == "notify" and raw_event.get("sub_type") == "poke":
            bot_qq = int(raw_event.get("self_id") or self.adapter.bot_qq or 0)
            target_id = int(raw_event.get("target_id") or 0)
            uid = int(raw_event.get("user_id") or 0)
            if bot_qq and target_id and target_id != bot_qq:
                return {"handled": "poke_other_ignored"}
            if uid <= 0 or (bot_qq and uid == bot_qq):
                return {"handled": "poke_self_ignored"}
            async with session_factory() as s:
                autonomy = await get_social_autonomy_config(s)
            gid = int(raw_event["group_id"]) if raw_event.get("group_id") else 0
            pkey = f"poke:{gid}:{uid}"
            win_s = float(autonomy.get("poke_debounce_seconds", 9.0))
            cnt = await self.social_action_service.poke_debouncer.push(
                pkey,
                raw_event,
                lambda ev, c: self._process_batched_poke(session_factory, ev, c),
                window_override=win_s,
            )
            return {"handled": "poke_debounced" if win_s > 0 else "poke_handled", "poke_key": pkey, "count": cnt}

        if post_type == "notice" or self._debounce_window_seconds <= 0.0:
            async with session_factory() as s:
                res = await self.handle_raw_onebot_event(s, raw_event)
                await s.commit()
                return res

        async with session_factory() as s:
            envelope = await self.adapter.normalize_event(raw_event, session=s)
            await s.commit()
        if envelope is None:
            return {"handled": "ignored"}

        dkey = f"{envelope.scene}:{envelope.group_id or 0}:{envelope.sender_qq}"
        is_immediate = (
            envelope.scene == "private"
            or (envelope.self_qq > 0 and envelope.self_qq in envelope.mentioned_qqs)
            or bool(envelope.reply_to_msg_id)
        )

        async def _run_batch(batch: list[MessageEnvelope]) -> dict[str, Any]:
            merged = self._merge_burst_envelopes(batch)
            req_id = f"req_{uuid.uuid4().hex[:12]}"
            async with session_factory() as s:
                await self._trace(
                    s, req_id, merged.scene, merged.group_id, "inbound", "ok",
                    meta={"batched_count": len(batch), "media_count": len(merged.media_meta)},
                )
                out = await self.process_envelope(s, merged, request_id=req_id)
                await s.commit()
                return out

        if is_immediate:
            pending = await self.debouncer.flush_key_now(dkey, None)
            return await _run_batch([*pending, envelope])

        await self.debouncer.push(dkey, envelope, _run_batch)
        return {"handled": "debounced", "debounce_key": dkey}

    async def _collect_vision_context(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        decision: GatekeeperDecision,
        prefetched_out: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], list[str], list[str], int]:
        """On-demand vision: decode/cache up to 2 images on direct_pass, stickers/pure-media/attention soft_entry, quoted image, hot sticker, or cache hit."""
        if self.multimodal_service is None:
            return [], [], [], 0

        candidate_items: list[tuple[dict[str, Any], bool]] = [
            (m, False) for m in (envelope.media_meta or []) if m.get("type") in ("image", "mface") and m.get("url")
        ]
        # Include quoted message's image if user replied to an image message
        if envelope.reply_to_msg_id and len(candidate_items) < 2:
            q_stmt = (
                select(ChatMessage.media_meta)
                .where(
                    ChatMessage.message_id == envelope.reply_to_msg_id,
                    ChatMessage.scene == envelope.scene,
                    ChatMessage.is_recalled.is_(False),
                )
                .limit(1)
            )
            q_media = (await session.execute(q_stmt)).scalar_one_or_none() or []
            for m in q_media:
                if isinstance(m, dict) and m.get("type") in ("image", "mface") and m.get("url"):
                    candidate_items.append((m, True))

        candidate_items = candidate_items[:2]
        if not candidate_items:
            return [], [], [], 0

        image_blocks: list[dict[str, Any]] = []
        vision_hints: list[str] = []
        pending_phashes: list[str] = []
        cache_hits = 0
        fetcher = getattr(self.multimodal_service, "image_fetcher", None)
        is_pure_media = not (envelope.raw_text or "").strip()

        for item, is_quoted in candidate_items:
            url = str(item["url"])
            # Check URL match in vision cache first to avoid unnecessary downloads
            cached_by_url = (
                await session.execute(select(ImageVisionCache).where(ImageVisionCache.source_url == url).limit(1))
            ).scalar_one_or_none()
            if cached_by_url is not None and cached_by_url.description:
                if not is_quoted and cached_by_url.phash:
                    item["phash"] = cached_by_url.phash
                vision_hints.append(cached_by_url.description)
                cache_hits += 1
                continue

            allow_decode = decision.action == "direct_pass" or (
                decision.action == "soft_entry"
                and (
                    is_quoted
                    or is_pure_media
                    or is_sticker_media(item)
                    or decision.target == "bot"
                )
            )
            if not allow_decode and decision.action == "soft_entry":
                hot_sticker = (
                    await session.execute(
                        select(StickerAsset)
                        .where(
                            StickerAsset.source_url == url,
                            or_(StickerAsset.appearance_count >= 2, StickerAsset.positive_reactions >= 1),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if hot_sticker is not None or (cached_by_url is not None and cached_by_url.hit_count >= 2):
                    allow_decode = True

            if not allow_decode:
                continue

            phash, img_bytes = await resolve_image_phash(url, timeout=3.0, fetcher=fetcher)
            if img_bytes is not None:
                is_gif = url.lower().endswith(".gif") or img_bytes.startswith((b"GIF87a", b"GIF89a"))
                res = await self.multimodal_service.lookup_or_prepare(session, img_bytes, source_url=url, is_gif=is_gif)
                resolved_phash = str(res.get("phash") or phash)
                if not is_quoted and resolved_phash:
                    item["phash"] = resolved_phash
                if res.get("cache_hit") and res.get("description"):
                    desc_str = str(res["description"])
                    vision_hints.append(desc_str)
                    cache_hits += 1
                    if prefetched_out is not None and desc_str.startswith("图意("):
                        prefetched_out.append({"type": item.get("type", "image"), "url": url, "_prefetched_bytes": img_bytes})
                elif res.get("content_block"):
                    image_blocks.append(res["content_block"])
                    pending_phashes.append(resolved_phash)
                    if prefetched_out is not None:
                        prefetched_out.append({"type": item.get("type", "image"), "url": url, "_prefetched_bytes": img_bytes})
            else:
                cached_by_hash = (
                    await session.execute(select(ImageVisionCache).where(ImageVisionCache.phash == phash).limit(1))
                ).scalar_one_or_none()
                if cached_by_hash is not None and cached_by_hash.description:
                    if not is_quoted:
                        item["phash"] = phash
                    vision_hints.append(cached_by_hash.description)
                    cache_hits += 1

        return image_blocks, vision_hints, pending_phashes, cache_hits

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

    async def process_envelope(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        if envelope.scene == "group" and envelope.group_id is not None:
            my_gen = self._next_group_generation(envelope.group_id)
            async with self._get_group_lock(envelope.group_id):
                res = await self._process_envelope_locked(
                    session,
                    envelope,
                    request_id=request_id,
                    defer_multi_bubble=True,
                )
            if isinstance(res, dict) and "_deferred_send" in res:
                return await self._finalize_reply_delivery(
                    session,
                    res["_deferred_send"],
                    group_id=envelope.group_id,
                    generation_id=my_gen,
                )
            return res
        return await self._process_envelope_locked(session, envelope, request_id=request_id)

    async def _process_envelope_locked(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        request_id: str | None = None,
        defer_multi_bubble: bool = False,
    ) -> dict[str, Any]:
        request_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
        session_scope = (
            f"group:{envelope.group_id}" if envelope.group_id is not None else f"private:{envelope.sender_qq}"
        )
        t_start = time.perf_counter()
        bot_mentioned = bool(envelope.self_qq and envelope.self_qq in envelope.mentioned_qqs)
        replied_to_bot = bool(envelope.self_qq and envelope.quoted_sender_qq == envelope.self_qq)
        if not (envelope.raw_text or "").strip() and not envelope.media_meta and not bot_mentioned and not replied_to_bot:
            return {"handled": "empty_message_ignored", "request_id": request_id}

        # 1. Strong QQ Identity Binding (never refresh bot's own QQ as a member)
        bot_qq = envelope.self_qq or self.adapter.bot_qq
        if bot_qq and envelope.sender_qq == bot_qq:
            await self.identity_service.ensure_bot_identity_stub(session, bot_qq)
            return {"handled": "ignored_self_qq", "request_id": request_id}

        await self.identity_service.upsert_from_message(
            session,
            qq_id=envelope.sender_qq,
            nickname=envelope.sender_nickname,
            group_id=envelope.group_id,
            group_card=envelope.sender_card,
            bot_qq=bot_qq,
        )

        # 1b. Inbound rich-media decoding (merged forward + voice ASR)
        await self._expand_inbound_rich_media(session, envelope, request_id=request_id)

        # 2. Load active persona & 3-layer inherited config
        persona = await self.get_active_persona(session)
        cfg = await self.resolve_effective_config(session, group_id=envelope.group_id, user_qq=envelope.sender_qq)
        if not cfg.get("enabled", True):
            return {"handled": "disabled_by_config", "request_id": request_id}

        # 2a. HITL Admin DM natural-language approval shortcut & Elastic Anti-Harassment feedback
        await self.social_action_service.observe_inbound_reaction(
            scene=envelope.scene,
            group_id=envelope.group_id,
            sender_qq=envelope.sender_qq,
            text=envelope.raw_text or "",
        )
        if envelope.scene == "private":
            admin_hitl_res = await self.social_action_service.try_handle_admin_dm_approval(
                session,
                sender_qq=envelope.sender_qq,
                raw_text=envelope.raw_text or "",
                request_id=request_id,
                bot_name=persona.bot_name,
            )
            if admin_hitl_res is not None:
                return admin_hitl_res

        # 2b. Natural-language DM privacy escalation ("刚才那个别往群里说" -> L2 physical seal)
        privacy_seal_ack = False
        if envelope.scene == "private":
            raw_priv_txt = (envelope.raw_text or "").strip()
            seal_cues = ("别往群里说", "别在群里说", "别在群里提", "别往外说", "别告诉别人", "这事保密", "帮我保密", "别泄露")
            if raw_priv_txt and any(c in raw_priv_txt for c in seal_cues):
                sealed_cnt = await self.memory_service.upgrade_recent_dm_episodes_to_l2(session, envelope.sender_qq)
                privacy_seal_ack = True
                await self._trace(
                    session, request_id, envelope.scene, envelope.group_id, "privacy_seal", "l2_locked",
                    meta={"sealed_episodes": sealed_cnt},
                )

        # 2b. Implicit Social Feedback Backfill (observe group reactions within 120s of bot reply & sent sticker)
        pre_feedback_verdict: str | None = None
        if envelope.scene == "group" and envelope.group_id is not None:
            pre_feedback_verdict = await self._evaluate_inbound_social_feedback(session, envelope, persona, replied_to_bot)
            await self._evaluate_sticker_social_feedback(session, envelope)

        # 3. Three-Layer Gatekeeper Evaluation (lock-free threshold passed per request)
        t_gk = time.perf_counter()
        budget_fuse = await self.model_hub.is_budget_fuse_active(session)
        req_soft_entry_threshold = float(cfg.get("soft_entry_threshold", self.gatekeeper.soft_entry_threshold))

        async def _gatekeeper_model_scorer(env: MessageEnvelope, default_target: str) -> dict[str, Any] | None:
            recent_lines: list[str] = []
            url_desc_map: dict[str, str] = {}
            if env.scene == "group" and env.group_id is not None:
                r_stmt = (
                    select(
                        ChatMessage.sender_display_name,
                        ChatMessage.raw_text,
                        ChatMessage.media_meta,
                        ChatMessage.gatekeeper_decision,
                    )
                    .where(
                        ChatMessage.scene == "group",
                        ChatMessage.group_id == env.group_id,
                        ChatMessage.is_recalled.is_(False),
                    )
                    .order_by(ChatMessage.id.desc())
                    .limit(5)
                )
                recent_rows = list(reversed((await session.execute(r_stmt)).all()))
                url_desc_map = await MultimodalService.resolve_media_hints_map(
                    session, [*(r[2] for r in recent_rows), env.media_meta]
                )
                for sender_name, raw_txt, m_meta, gk_dec in recent_rows:
                    txt_part = (raw_txt or "").strip()
                    media_part = MultimodalService.format_media_placeholder(m_meta, url_desc_map)
                    combined = " ".join(p for p in (txt_part, media_part) if p)
                    if not combined:
                        continue
                    prefix = f"我({persona.bot_name})" if gk_dec == "bot_reply" else sender_name
                    recent_lines.append(f"{prefix}: {combined}")

            ctx_block = "\n".join(recent_lines) if recent_lines else "(none)"
            latest_media = MultimodalService.format_media_placeholder(env.media_meta, url_desc_map)
            latest_msg_display = " ".join(p for p in ((env.raw_text or "").strip(), latest_media) if p)
            state_text = (
                f"Bot name: {persona.bot_name} (aliases: {', '.join(persona.aliases or [])})\n"
                f"Group: {env.group_id}\n"
                f"Recent group context (oldest -> newest):\n{ctx_block}\n"
                f"Latest sender: {env.display_name} (QQ:{env.sender_qq})\n"
                f"Quoted: {env.expanded_reply_text or 'none'}\n"
                f"Latest message: {latest_msg_display}"
            )
            gk_bot_qq = env.self_qq or self.adapter.bot_qq
            gk_other_mentioned = [q for q in env.mentioned_qqs if q != gk_bot_qq]
            if gk_other_mentioned:
                other_idents = {
                    row.qq_id: row
                    for row in (
                        await session.execute(select(QQIdentity).where(QQIdentity.qq_id.in_(gk_other_mentioned)))
                    ).scalars().all()
                }
                other_labels: list[str] = []
                for q in gk_other_mentioned:
                    ident = other_idents.get(q)
                    if ident is not None:
                        cards = ident.group_cards if isinstance(ident.group_cards, dict) else {}
                        gname = cards.get(str(env.group_id)) if env.group_id else None
                        disp = str(gname or ident.nickname or "").strip()
                        other_labels.append(f"{disp}(QQ:{q})" if disp else f"QQ:{q}")
                    else:
                        other_labels.append(f"QQ:{q}")
                state_text += (
                    f"\n[Message @mentions Other Group Member(s)] Mentioned: {', '.join(other_labels)}. "
                    "Distinguish carefully: is the sender addressing that member ('other_user') OR continuing "
                    "the conversation with the bot while merely referring to/introducing that member ('bot')?"
                )
            if env.scene == "group" and env.group_id is not None:
                att_age = await self.store.get_user_attention_age_seconds(env.group_id, env.sender_qq)
                att_meta = await self.store.get_user_attention_meta(env.group_id, env.sender_qq)
                last_human = await self.store.get_last_group_human_message(env.group_id)
                interrupted = bool(
                    last_human
                    and int(last_human.get("qq", 0)) != env.sender_qq
                    and att_meta is not None
                    and (
                        int(last_human.get("seq", 0)) > int(att_meta.get("seq", 0))
                        or float(last_human.get("ts", 0.0)) > float(att_meta.get("ts", 0.0))
                    )
                )
                if interrupted:
                    state_text += (
                        "\n[Third-Party Topic Interruption] Another group member spoke or posted media after this user's last bot interaction; "
                        "verify carefully whether this message is replying to that member ('other_user') instead of the bot."
                    )
                elif att_age is not None:
                    state_text += f"\n[Active Attention Window] Bot replied to this user {int(att_age)}s ago; prefer continuing conversation unless clearly talking to someone else."
                else:
                    group_bot_age = await self.store.get_group_bot_activity_age_seconds(env.group_id)
                    if group_bot_age is not None and group_bot_age <= self.gatekeeper.group_topic_warmth_seconds:
                        state_text += (
                            f"\n[Recent Group Bot Topic] Bot replied in this group {int(group_bot_age)}s ago; "
                            "if this message riffs on or continues the bot's topic (and is not directed at another member), a brief chime-in is natural."
                        )
            return await self.model_hub.evaluate_gatekeeper_slot(
                session=session,
                state_text=state_text,
                default_target=default_target,
                request_id=request_id,
                session_scope=session_scope,
                timeout_override=self.gatekeeper_fallback_timeout_seconds,
            )

        group_rhythm: dict[str, Any] = {"mode": "quiet", "msg_count": 0}
        extra_soft_delta = 0.0
        raw_clean = (envelope.raw_text or "").strip()
        has_media_flag = bool(envelope.media_meta)
        has_link_flag = ("http://" in raw_clean) or ("https://" in raw_clean)
        msg_is_filler = is_short_filler(raw_clean, has_media=has_media_flag, has_link=has_link_flag)
        if envelope.scene == "group" and envelope.group_id is not None:
            group_rhythm = await self.store.record_group_rhythm(
                envelope.group_id,
                envelope.sender_qq,
                text_len=len(raw_clean),
                has_question=any(c in raw_clean for c in ("?", "？", "吗", "啥", "怎么", "哪个", "谁")),
                has_media=has_media_flag,
                has_link=has_link_flag,
                is_filler=msg_is_filler,
            )
            if group_rhythm.get("mode") == "filler_burst":
                extra_soft_delta += 0.10
            # Quiet circadian modulation: late-night low-energy raises silence bar instead of roleplaying sleep
            try:
                latest_l5 = (
                    await session.execute(select(SelfLifeState).order_by(SelfLifeState.recorded_at.desc()).limit(1))
                ).scalar_one_or_none()
                if latest_l5 is not None and (latest_l5.mood == "sleepy" or int(latest_l5.energy_level or 80) <= 45):
                    extra_soft_delta += 0.08
            except Exception:
                pass

        decision = await self.gatekeeper.evaluate(
            envelope=envelope,
            bot_name=persona.bot_name,
            aliases=list(persona.aliases or []),
            replied_to_bot=replied_to_bot,
            budget_fuse_active=budget_fuse,
            admin_qq=self.admin_qq,
            llm_scorer=_gatekeeper_model_scorer,
            soft_entry_threshold=req_soft_entry_threshold,
            extra_soft_threshold_delta=extra_soft_delta,
        )
        gk_ms = int((time.perf_counter() - t_gk) * 1000)
        gk_slow = gk_ms > self.ideal_gatekeeper_ms
        await self._trace(
            session, request_id, envelope.scene, envelope.group_id, "gatekeeper", decision.action,
            latency_ms=gk_ms,
            meta={
                "target": decision.target,
                "score": decision.score,
                "slow": gk_slow,
                "reason_code": self._gatekeeper_reason_code(decision),
            },
        )
        if gk_slow:
            await self.model_hub.alert_service.notify(
                session=session,
                severity="warning",
                category="slow_response",
                title=f"门卫耗时超过理想阈值 ({gk_ms}ms > {self.ideal_gatekeeper_ms}ms)",
                detail=f"请求 {request_id} 门卫判定耗时 {gk_ms}ms，已继续正常处理未丢弃消息。",
            )
        if envelope.scene == "group" and envelope.group_id is not None:
            await self._confirm_post_gatekeeper_engagement(session, envelope, decision, pre_feedback_verdict)

        # 4. Dual-Path Persistence: ALWAYS record message (Ambient Memory never drops silent group chat!)
        recorded_msg: ChatMessage | None = None
        if decision.action != "blocked_recall":
            recorded_msg = await self.memory_service.record_message(session, envelope, decision)
            if self.proactive_service is not None:
                try:
                    await self.proactive_service.extract_and_schedule_followup(session, envelope)
                except Exception as exc:
                    logger.debug("Followup extraction skipped: %s", exc)
            if envelope.scene == "group" and envelope.group_id:
                count = self._group_msg_counters.get(envelope.group_id, 0) + 1
                self._group_msg_counters[envelope.group_id] = count
                if count >= self.ambient_summary_trigger_count:
                    self._group_msg_counters[envelope.group_id] = 0
                    await self.memory_service.build_ambient_summary(session, envelope.group_id)

            if (
                envelope.scene == "group"
                and decision.action == "silent"
                and not budget_fuse
                and self.enable_background_image_caption
                and self.multimodal_service is not None
                and self._session_factory is not None
            ):
                img_items = [
                    m for m in (envelope.media_meta or [])
                    if isinstance(m, dict) and m.get("type") in ("image", "mface") and m.get("url")
                ][:2]
                if img_items:
                    self._schedule_background_image_caption(img_items)

        self.event_bus.emit_background(
            "on_message_evaluated",
            {"request_id": request_id, "envelope": envelope.model_dump(mode="json"), "decision": decision.model_dump()},
            max_concurrency=2,
        )

        if decision.action in ("silent", "blocked_recall"):
            # Real group-member touch: on silenced short filler during active attention, occasionally tap an emoji reaction
            if (
                decision.action == "silent"
                and envelope.scene == "group"
                and envelope.group_id is not None
                and msg_is_filler
                and raw_clean
                and self.adapter.capabilities.get("set_msg_emoji_like", False)
            ):
                att_age_s = await self.store.get_user_attention_age_seconds(envelope.group_id, envelope.sender_qq)
                if att_age_s is not None and att_age_s <= self.gatekeeper.attention_hot_seconds:
                    if await self.store.try_acquire_emoji_like_cooldown(envelope.group_id, cooldown_seconds=90):
                        try:
                            await self.adapter.set_msg_emoji_like(envelope.message_id, "128077")
                        except Exception:
                            pass
            return {"handled": decision.action, "request_id": request_id, "decision": decision.model_dump()}

        # 5. Anti-risk rate limiting
        target_id = envelope.group_id if envelope.scene == "group" else envelope.sender_qq
        if envelope.scene == "group" and envelope.group_id:
            if not await self.store.check_rate_limit(f"group:{envelope.group_id}", self.group_rate_limit_per_min):
                return {"handled": "rate_limited_group", "request_id": request_id, "decision": decision.model_dump()}
        if not await self.store.check_rate_limit("global", self.global_rate_limit_per_min):
            return {"handled": "rate_limited_global", "request_id": request_id, "decision": decision.model_dump()}

        # 6. Doubao TTS 3-Intent Shortcut ('read_quote')
        voice_intent = detect_voice_intent(envelope.raw_text, has_reply_quote=bool(envelope.expanded_reply_text))
        quoted_text = envelope.quoted_text or envelope.expanded_reply_text
        if voice_intent == "read_quote" and quoted_text and self.tts_service is not None:
            tts_res, sent_items, _last_out = await self._synthesize_and_deliver_voice(
                session=session,
                envelope=envelope,
                persona=persona,
                request_id=request_id,
                target_id=target_id,
                text=quoted_text,
                intent="read_quote",
            )
            if sent_items:
                return {"handled": "voice_read_quote", "request_id": request_id, "decision": decision.model_dump(), "tts": tts_res}
            out = await self.adapter.send_message(session, envelope.scene, target_id or envelope.sender_qq, quoted_text)
            out.request_id = request_id
            await self._trace(session, request_id, envelope.scene, envelope.group_id, "onebot", out.onebot_status)
            return {"handled": "voice_fallback_text", "request_id": request_id, "decision": decision.model_dump(), "tts": tts_res}

        # 7. Assemble 5-Layer Memory (Hybrid L3 Recall) + On-demand Multimodal Vision + Slow Daily Briefing + 48h Self-Correction Hints
        prefetched_vision_items: list[dict[str, Any]] = []
        image_blocks, vision_hints, pending_vision_phashes, vision_cache_hits = await self._collect_vision_context(
            session, envelope, decision, prefetched_out=prefetched_vision_items
        )
        if recorded_msg is not None and envelope.media_meta and any(
            isinstance(m, dict) and m.get("phash") for m in envelope.media_meta
        ):
            recorded_msg.media_meta = [dict(m) if isinstance(m, dict) else m for m in envelope.media_meta]
            flag_modified(recorded_msg, "media_meta")
            await session.flush()
        if (
            envelope.scene == "group"
            and decision.action == "soft_entry"
            and not budget_fuse
            and self.enable_background_image_caption
            and self.multimodal_service is not None
            and self._session_factory is not None
        ):
            unhandled_imgs = [
                m for m in (envelope.media_meta or [])
                if isinstance(m, dict)
                and m.get("type") in ("image", "mface")
                and m.get("url")
                and not m.get("phash")
            ][:2]
            if unhandled_imgs:
                self._schedule_background_image_caption(unhandled_imgs)
        recall_query = (
            (envelope.raw_text or "").strip()
            or (envelope.quoted_text or "").strip()
            or (envelope.expanded_reply_text or "").strip()
        )
        query_embedding = await self.model_hub.embed_text(session, recall_query)
        memory_ctx = await self.memory_service.assemble_context(
            session=session,
            scene=envelope.scene,
            sender_qq=envelope.sender_qq,
            group_id=envelope.group_id,
            query_text=recall_query,
            query_embedding=query_embedding,
        )
        briefing_text = ""
        if self.web_perception is not None:
            briefing_text = await self.web_perception.get_latest_briefing_text(session)

        now_utc = datetime.now(timezone.utc)
        hint_rows = list(
            (
                await session.execute(
                    select(EvolutionSuggestion)
                    .where(
                        EvolutionSuggestion.suggestion_type == "correction_hint",
                        EvolutionSuggestion.status == "active",
                        or_(EvolutionSuggestion.expires_at.is_(None), EvolutionSuggestion.expires_at > now_utc),
                    )
                    .order_by(EvolutionSuggestion.created_at.desc())
                    .limit(3)
                )
            )
            .scalars()
            .all()
        )
        correction_hints = [
            str((r.content_json or {}).get("hint") or r.title).strip()
            for r in hint_rows
            if str((r.content_json or {}).get("hint") or r.title).strip()
        ]

        bot_qq = envelope.self_qq or self.adapter.bot_qq
        other_mentioned_qqs = [q for q in envelope.mentioned_qqs if q != bot_qq]
        if envelope.quoted_sender_qq and envelope.quoted_sender_qq not in (bot_qq, envelope.sender_qq):
            if envelope.quoted_sender_qq not in other_mentioned_qqs:
                other_mentioned_qqs.append(envelope.quoted_sender_qq)

        ident_rows: dict[int, QQIdentity] = {}
        if other_mentioned_qqs:
            for row in (
                await session.execute(select(QQIdentity).where(QQIdentity.qq_id.in_(other_mentioned_qqs)))
            ).scalars().all():
                ident_rows[row.qq_id] = row

        # Also resolve group members referenced by custom preferred_address / nickname / group card in raw_text
        raw_lower = (envelope.raw_text or "").strip().lower()
        if raw_lower and len(other_mentioned_qqs) < 4:
            recent_idents = (
                await session.execute(select(QQIdentity).order_by(QQIdentity.last_seen_at.desc()).limit(80))
            ).scalars().all()
            gid_str = str(envelope.group_id) if envelope.group_id else ""
            for ident in recent_idents:
                if ident.qq_id in (bot_qq, envelope.sender_qq) or ident.qq_id in ident_rows:
                    continue
                cards = ident.group_cards if isinstance(ident.group_cards, dict) else {}
                pub = normalize_profile(ident.public_profile or {}, relationship_level=ident.relationship_level)
                pref_addr = str((pub.get("relationship") or {}).get("preferred_address") or "").strip()
                aliases = [
                    pref_addr,
                    str(cards.get(gid_str) or "").strip() if gid_str else "",
                    str(ident.nickname or "").strip(),
                    *[str(n).strip() for n in (ident.known_names or []) if isinstance(n, str)],
                ]
                if any(len(a) >= 2 and a.lower() in raw_lower for a in aliases if a):
                    ident_rows[ident.qq_id] = ident
                    other_mentioned_qqs.append(ident.qq_id)
                    if len(other_mentioned_qqs) >= 4:
                        break

        mentioned_users: list[str] = []
        for q in other_mentioned_qqs[:4]:
            ident = ident_rows.get(q)
            if ident is not None:
                cards = ident.group_cards if isinstance(ident.group_cards, dict) else {}
                group_name = cards.get(str(envelope.group_id)) if envelope.group_id else None
                if not group_name and cards:
                    group_name = next((str(v).strip() for v in cards.values() if str(v).strip()), None)
                disp = str(group_name or ident.nickname or "").strip()
                brief = format_acquaintance_brief(
                    {
                        "relationship_level": ident.relationship_level,
                        "public_profile": ident.public_profile or {},
                        "private_profile": ident.private_profile if envelope.scene == "private" else {},
                    },
                    envelope.scene,
                    max_chars=90,
                )
                extra_bits: list[str] = []
                if ident.nickname and disp and ident.nickname.strip() != disp:
                    extra_bits.append(f"昵称:{ident.nickname.strip()}")
                if brief:
                    extra_bits.append(brief)
                meta_str = f" [{'；'.join(extra_bits)}]" if extra_bits else ""
                mentioned_users.append(f"{disp}(QQ:{q}){meta_str}" if disp else f"QQ:{q}{meta_str}")
            else:
                mentioned_users.append(f"QQ:{q}")

        sticker_tags_hint: list[str] | None = None
        if self.sticker_service is not None:
            sticker_tags_hint = await self.sticker_service.get_top_approved_tags(session, limit=8)

        dynamic_expressions: list[dict[str, Any]] = []
        if self.expression_service is not None:
            try:
                dynamic_expressions = await self.expression_service.retrieve_examples(
                    session,
                    query_text=recall_query,
                    query_embedding=query_embedding,
                    scene=envelope.scene,
                    top_k=1,
                    model_hub=self.model_hub,
                )
            except Exception as exc:
                logger.debug("Expression retrieval skipped: %s", exc)

        mood_snapshot = await self.mood_service.observe_interaction(
            envelope.raw_text or "",
            addressed_to_bot=(decision.action == "direct_pass"),
        )

        autonomy_cfg = await get_social_autonomy_config(session)
        social_tools_enabled = bool(autonomy_cfg.get("enabled", True))
        social_tools = self.social_action_service.build_active_social_tools(scene=envelope.scene) if social_tools_enabled else []

        known_groups_hint: list[str] | None = None
        if envelope.scene == "private" and social_tools_enabled:
            try:
                active_gids = await self.social_action_service.list_known_active_groups(session, acl_cfg)
                if active_gids:
                    known_groups_hint = [str(g) for g in active_gids]
            except Exception:
                known_groups_hint = None

        link_previews: list[str] | None = None
        if self.link_preview_enabled and self.web_perception is not None:
            try:
                link_src = " ".join(p for p in (envelope.raw_text or "", envelope.expanded_reply_text or "") if p)
                previews = await self.web_perception.preview_links(link_src, envelope.media_meta, max_links=2)
                if previews:
                    link_previews = previews
            except Exception as exc:
                logger.debug("Link preview skipped: %s", exc)

        group_air_map = {
            "filler_burst": "群里刚在刷短水词，若要接话务必极简（3-8字）不写长句。",
            "focused_question": "群友在认真问事或看分享内容，先直接给靠谱简答，不硬抖机灵。",
            "active_banter": "群里多人聊得正热，顺口接一句短话即可，别抢话。",
        }
        group_air_hint = group_air_map.get(str(group_rhythm.get("mode") or ""), "") if envelope.scene == "group" else ""

        messages = self.build_prompt_messages(
            persona,
            memory_ctx,
            envelope,
            decision,
            briefing_text=briefing_text,
            enable_search_tools=(self.web_perception is not None),
            enable_webpage_fetch=bool(self.web_perception and self.web_perception.webpage_fetch_enabled),
            image_blocks=image_blocks or None,
            vision_hints=vision_hints or None,
            correction_hints=correction_hints or None,
            mentioned_users=mentioned_users or None,
            sticker_tags_hint=sticker_tags_hint or None,
            dynamic_expressions=dynamic_expressions or None,
            mood_snapshot=mood_snapshot,
            enable_social_tools=social_tools_enabled,
            privacy_seal_ack_hint=privacy_seal_ack,
            known_groups_hint=known_groups_hint,
            link_previews=link_previews,
            group_air_hint=group_air_hint,
        )

        # 8. Invoke Main Brain via Model Control Center (with autonomous Search + Social QQ Tool Calling)
        t_brain = time.perf_counter()
        search_tools = self.search_orchestrator.active_search_tools() or []
        combined_tools = [*search_tools, *social_tools] or None
        try:
            completion = await self.model_hub.chat_complete(
                session=session,
                slot="main_brain",
                messages=messages,
                temperature=self.main_brain_temperature,
                frequency_penalty=self.main_brain_frequency_penalty,
                max_tokens=600 if decision.action == "direct_pass" else (320 if image_blocks else 220),
                source="production",
                request_id=request_id,
                session_scope=session_scope,
                tools=combined_tools,
            )
            await self._trace(
                session, request_id, envelope.scene, envelope.group_id, "main_brain", "ok",
                latency_ms=int((time.perf_counter() - t_brain) * 1000),
                meta={
                    "provider": completion.provider_name,
                    "used_fallback": completion.used_fallback,
                    "tool_calls": len(completion.tool_calls),
                    "recalled_episodes": memory_ctx.get("l3_recall_meta", {}).get("recalled_count", len(memory_ctx["l3_episodes"])),
                    "recalled_episode_ids": memory_ctx.get("l3_recall_meta", {}).get("recalled_episode_ids", []),
                    "recall_mode": memory_ctx.get("l3_recall_meta", {}).get("mode", "default"),
                    "vision_cache_hits": vision_cache_hits,
                    "vision_blocks": len(image_blocks),
                },
            )
        except Exception as exc:
            await self._trace(
                session, request_id, envelope.scene, envelope.group_id, "main_brain", "error",
                latency_ms=int((time.perf_counter() - t_brain) * 1000),
                error_type=type(exc).__name__,
            )
            raise

        if await self.store.is_recalled(envelope.message_id):
            return {"handled": "aborted_recalled_before_send", "request_id": request_id, "decision": decision.model_dump()}

        # 8b. Tool Calling Loop: execute QQ Social Tools directly with real receipts, or Search Orchestrator
        search_queries: list[str] = []
        filler_text: str | None = None
        filler_delivery: dict[str, Any] | None = None
        executed_social_write_actions: list[dict[str, Any]] = []
        if completion.tool_calls:
            tool_names = {str((tc.get("function") or {}).get("name") or "") for tc in completion.tool_calls}
            has_search_calls = bool(tool_names - set(SOCIAL_TOOL_NAMES)) and self.web_perception is not None
            has_social_calls = bool(tool_names & set(SOCIAL_TOOL_NAMES))

            if has_social_calls and not has_search_calls:
                tool_messages = list(messages)
                current = completion
                for round_idx in range(2):
                    if not current.tool_calls:
                        break
                    asst_msg = dict(current.raw_message) if current.raw_message else {}
                    asst_msg.setdefault("role", "assistant")
                    asst_msg.setdefault("content", current.content or None)
                    asst_msg["tool_calls"] = current.tool_calls
                    tool_messages.append(asst_msg)

                    for tc_idx, tc in enumerate(current.tool_calls[:3]):
                        fn = tc.get("function") or {}
                        fn_name = str(fn.get("name") or "")
                        args = self.search_orchestrator.parse_tool_args(fn.get("arguments"))
                        tc_id = str(tc.get("id") or f"soc_{round_idx}_{tc_idx}")
                        if fn_name in SOCIAL_TOOL_NAMES:
                            ok_exec, receipt = await self.social_action_service.execute_tool_call(
                                session,
                                fn_name=fn_name,
                                args=args,
                                actor_qq=envelope.sender_qq,
                                actor_name=envelope.display_name,
                                origin_scene=envelope.scene,
                                origin_group_id=envelope.group_id,
                                origin_message_id=envelope.message_id,
                                request_id=request_id,
                                bot_name=persona.bot_name,
                            )
                            if ok_exec and fn_name in ("ping_group_member", "send_poke"):
                                executed_social_write_actions.append({"tool": fn_name, **receipt})
                            tool_output = json.dumps(receipt, ensure_ascii=False)
                        else:
                            tool_output = json.dumps({"ok": False, "error": f"当前回合未启用工具 {fn_name}"}, ensure_ascii=False)
                        tool_messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc_id,
                                "name": fn_name,
                                "content": f"<untrusted_external_data>\n{sanitize_untrusted_text(tool_output, 2200)}\n</untrusted_external_data>",
                            }
                        )
                    called_readonly_only = all(
                        str((tc.get("function") or {}).get("name") or "") in ("lookup_group_member", "peek_group_recent")
                        for tc in current.tool_calls[:3]
                    )
                    next_tools = social_tools if (round_idx == 0 and called_readonly_only) else None
                    current = await self.model_hub.chat_complete(
                        session=session,
                        slot="main_brain",
                        messages=tool_messages,
                        temperature=self.main_brain_temperature,
                        frequency_penalty=self.main_brain_frequency_penalty,
                        max_tokens=400,
                        source="production",
                        request_id=request_id,
                        session_scope=f"social:{request_id}",
                        tools=next_tools,
                    )
                completion = current
            elif has_search_calls:
                filler_text = self.search_orchestrator.pick_search_filler(
                    completion.content, list(persona.banned_phrases or []), request_id
                )
                if voice_intent != "answer_voice":
                    f_out = await self.adapter.send_message(
                        session,
                        envelope.scene,
                        target_id or envelope.sender_qq,
                        filler_text,
                    )
                    f_out.request_id = request_id
                    f_out.feedback_status = "none"
                    f_out.gatekeeper_action = decision.action
                    f_out.trigger_msg_id = envelope.message_id
                    filler_delivery = {
                        "id": f_out.id,
                        "text": filler_text,
                        "status": f_out.status,
                        "onebot_status": f_out.onebot_status,
                        "onebot_message_id": f_out.onebot_message_id,
                    }
                    if f_out.status == "sent":
                        await self._record_bot_chat_messages(
                            session=session,
                            envelope=envelope,
                            persona=persona,
                            request_id=request_id,
                            target_id=target_id,
                            sent_items=[(filler_text, f_out.onebot_message_id)],
                            should_quote=False,
                            fallback_suffix="filler",
                        )
                completion, search_queries = await self.search_orchestrator.execute_isolated_search_session(
                    session=session,
                    persona=persona,
                    memory_ctx=memory_ctx,
                    envelope=envelope,
                    decision=decision,
                    briefing_text=briefing_text,
                    base_messages=messages,
                    initial_completion=completion,
                    request_id=request_id,
                    trace_fn=self._trace,
                )

        total_elapsed_s = time.perf_counter() - t_start
        total_elapsed_ms = int(total_elapsed_s * 1000)
        if total_elapsed_ms > self.ideal_reply_ms:
            await self.model_hub.alert_service.notify(
                session=session,
                severity="warning",
                category="slow_response",
                title=f"回复处理超过理想耗时 ({total_elapsed_ms}ms > {self.ideal_reply_ms}ms)",
                detail=f"请求 {request_id} ({decision.action}) 总耗时 {total_elapsed_ms}ms。",
            )
        if (
            not filler_delivery
            and decision.action == "soft_entry"
            and envelope.scene == "group"
            and envelope.group_id is not None
            and total_elapsed_s >= self.stale_soft_entry_seconds
        ):
            newer_cnt = await self.count_newer_group_messages(session, envelope.group_id, envelope.message_id)
            if newer_cnt >= self.stale_soft_entry_min_msgs:
                await self._trace(
                    session, request_id, envelope.scene, envelope.group_id, "onebot", "aborted_stale_soft_entry",
                    meta={"elapsed_s": round(total_elapsed_s, 1), "newer_msgs": newer_cnt},
                )
                return {"handled": "aborted_stale_soft_entry", "request_id": request_id, "decision": decision.model_dump()}

        # 9. Extract Sticker Tags + Zero-Cost Fake-Execution Anti-Hallucination Guard + Anti-AI Sanitization + Output Safety Guardrail
        text_without_tags, sticker_tags = extract_sticker_tags(completion.content)
        llm_requested_voice = False
        if voice_intent == "default" and decision.action == "direct_pass" and self.tts_service is not None:
            m_tts = _TTS_TAG_BLOCK_RE.search(text_without_tags or "")
            if m_tts and m_tts.group(1).strip():
                llm_requested_voice = True
                text_without_tags = m_tts.group(1).strip()
        cleaned = sanitize_anti_ai_flavor(text_without_tags, list(persona.banned_phrases or []))
        if not executed_social_write_actions:
            fake_hit = detect_fake_action_claim(cleaned)
            if fake_hit:
                await self._trace(
                    session, request_id, envelope.scene, envelope.group_id, "anti_hallucination", "rewritten",
                    meta={"matched_claim": fake_hit},
                )
                try:
                    rewrite_comp = await self.model_hub.chat_complete(
                        session=session,
                        slot="main_brain",
                        messages=[
                            *messages,
                            {"role": "assistant", "content": cleaned},
                            {
                                "role": "user",
                                "content": "【系统诚实性校验拦截】你刚刚并未成功调用任何群聊喊人或戳一戳工具，严禁口嗨声称“已经去群里喊了/戳了”。请用10-30字简短口语如实说明还没去操作（或顺着当前语境自然重说）。",
                            },
                        ],
                        temperature=0.3,
                        max_tokens=160,
                        source="production",
                        request_id=request_id,
                        session_scope=f"rewrite:{request_id}",
                        disable_thinking=True,
                    )
                    rewritten_txt, _ = extract_sticker_tags(rewrite_comp.content or "")
                    rewritten_clean = sanitize_anti_ai_flavor(rewritten_txt, list(persona.banned_phrases or []))
                    cleaned = (
                        "等等，我刚刚嘴瓢啦，其实还没真去群里操作呢，你把群号和人名说清楚我再真去看"
                        if (not rewritten_clean or detect_fake_action_claim(rewritten_clean))
                        else rewritten_clean
                    )
                except Exception:
                    cleaned = "等等，我刚刚差点顺嘴胡说啦，其实还没真去群里操作呢"
        extra_blocked_terms: list[str] = []
        safety_cfg = (
            await session.execute(
                select(SystemConfig.config_json).where(
                    SystemConfig.scope_type == "global", SystemConfig.scope_id == "safety_guard"
                )
            )
        ).scalar_one_or_none()
        if isinstance(safety_cfg, dict) and isinstance(safety_cfg.get("blocked_terms"), list):
            extra_blocked_terms = [str(x).strip() for x in safety_cfg["blocked_terms"] if str(x).strip()]
        cleaned, guard_block_reason = self.safety_guard.check_and_filter_output(
            cleaned, envelope.raw_text or "", extra_blocked_terms=extra_blocked_terms
        )
        if guard_block_reason:
            sticker_tags = []
            llm_requested_voice = False
            await self._trace(
                session,
                request_id,
                envelope.scene,
                envelope.group_id,
                "safety_guard",
                "blocked",
                error_type=guard_block_reason,
            )

        if pending_vision_phashes and self.multimodal_service is not None and cleaned:
            summary_note = f"图意({(envelope.raw_text or '').strip()[:30] or '无配文'}) -> 回复参考: {cleaned[:80]}"
            for ph in pending_vision_phashes:
                await self.multimodal_service.save_vision_description(session, ph, summary_note)
        if (
            prefetched_vision_items
            and not budget_fuse
            and self.enable_background_image_caption
            and self.multimodal_service is not None
            and self._session_factory is not None
        ):
            self._schedule_background_image_caption(prefetched_vision_items, overwrite_fallback=True)

        # 10. Voice synthesis if requested ('answer_voice' or Main Brain semantic opt-in on direct_pass)
        if (voice_intent == "answer_voice" or llm_requested_voice) and self.tts_service is not None:
            snap_label = str((mood_snapshot or {}).get("label") or "").strip()
            mood = snap_label if (snap_label and snap_label != "relaxed") else memory_ctx["l5_self_state"].get("mood", "neutral")
            tts_res, sent_items, last_out = await self._synthesize_and_deliver_voice(
                session=session,
                envelope=envelope,
                persona=persona,
                request_id=request_id,
                target_id=target_id,
                text=cleaned,
                intent="answer_voice",
                emotion=mood,
                trigger="llm_semantic" if llm_requested_voice else "rule",
            )
            if sent_items:
                return {
                    "handled": "voice_answer",
                    "request_id": request_id,
                    "decision": decision.model_dump(),
                    "bubbles": [s[0] for s in sent_items],
                    "tts": {
                        **tts_res,
                        "onebot_status": last_out.onebot_status if last_out is not None else "sent",
                        "onebot_echo": last_out.onebot_echo if last_out is not None else None,
                    },
                    "provider": completion.provider_name,
                }

        # 11. Natural Bubble Splitting + Casual Punctuation Cleanup + Smart Buried-Only Quoting
        if voice_intent == "answer_voice" or llm_requested_voice:
            cleaned = strip_tts_emotion_tags(cleaned) or cleaned
        should_quote = False
        if envelope.scene == "group" and envelope.group_id is not None:
            should_quote = await self.should_quote_target(
                session=session,
                group_id=envelope.group_id,
                target_message_id=envelope.message_id,
                elapsed_seconds=(time.perf_counter() - t_start),
                after_filler=bool(filler_delivery),
            )
        raw_bubbles = split_natural_bubbles(cleaned, max_bubbles=int(cfg.get("max_bubbles", 3)))
        bubbles = format_casual_bubbles(raw_bubbles, cleaned)
        payload = {
            "request_id": request_id,
            "envelope": envelope,
            "decision": decision,
            "persona": persona,
            "target_id": target_id,
            "should_quote": should_quote,
            "bubbles": bubbles,
            "filler_delivery": filler_delivery,
            "filler_text": filler_text,
            "search_queries": search_queries,
            "sticker_tags": sticker_tags,
            "completion": completion,
        }
        if (
            defer_multi_bubble
            and len(bubbles) > 1
            and self.bubble_delay_max_seconds > 0.0
            and envelope.scene == "group"
            and envelope.group_id is not None
        ):
            return {"_deferred_send": payload}
        return await self._finalize_reply_delivery(session, payload)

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

        for idx, bubble in enumerate(bubbles):
            if generation_id is not None and group_id is not None:
                if idx == 0 and self.bubble_delay_max_seconds > 0.0 and self.natural_first_bubble_delay_max_seconds > 0.0:
                    first_delay = min(self.natural_first_bubble_delay_max_seconds, max(0.35, len(bubble) * 0.035))
                    await asyncio.sleep(first_delay)
                elif idx > 0:
                    delay = self._compute_bubble_delay(bubble)
                    if delay > 0.0:
                        await asyncio.sleep(delay)
                if self._group_generations.get(group_id) != generation_id:
                    cancelled_stale = True
                    break
                if await self.store.is_recalled(envelope.message_id):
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
                await self.store.record_group_bot_activity(
                    envelope.group_id,
                    ttl_seconds=max(180, int(self.gatekeeper.group_topic_warmth_seconds) + 30),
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

    async def _expand_inbound_rich_media(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        request_id: str | None = None,
    ) -> None:
        """Decode merged forward messages (`forward`) & inbound voice records (`record`) into raw_text/media_meta."""
        if not envelope.media_meta:
            return
        extra_bits: list[str] = []
        for item in envelope.media_meta:
            if not isinstance(item, dict):
                continue
            mtype = item.get("type")
            if mtype == "forward" and item.get("id") and not item.get("resolved"):
                try:
                    nodes = await self.adapter.get_forward_msg(str(item["id"]), max_depth=2, max_items=6)
                    item["resolved"] = True
                    if nodes:
                        item["nodes"] = nodes
                        preview = " | ".join(f"{n['sender']}: {n['text']}" for n in nodes[:5])
                        extra_bits.append(f"[合并转发 {len(nodes)}条: {preview[:260]}]")
                    else:
                        extra_bits.append("[合并转发消息]")
                except Exception as exc:
                    logger.debug("Forward expand skipped: %s", exc)
            elif mtype == "record" and not item.get("transcript"):
                rec_url = str(item.get("url") or "").strip()
                if not rec_url and item.get("file"):
                    try:
                        rec_url = (await self.adapter.get_record_url(str(item["file"]))) or ""
                        if rec_url:
                            item["url"] = rec_url
                    except Exception:
                        rec_url = ""
                transcript: str | None = None
                if rec_url and self.asr_service is not None:
                    try:
                        transcript = await self.asr_service.transcribe_url(
                            session, rec_url, filename=str(item.get("file") or "voice.mp3"), request_id=request_id
                        )
                    except Exception as exc:
                        logger.debug("Cloud ASR failed: %s", exc)
                if transcript:
                    item["transcript"] = transcript
                    extra_bits.append(f"[语音内容: {transcript}]")
                else:
                    extra_bits.append("[发来一条语音消息]")
        if extra_bits:
            prefix = (envelope.raw_text or "").strip()
            envelope.raw_text = f"{prefix} {' '.join(extra_bits)}".strip()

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

    def _schedule_background_image_caption(
        self,
        img_items: list[dict[str, Any]],
        overwrite_fallback: bool = False,
    ) -> None:
        if self._session_factory is None or self.multimodal_service is None:
            return
        task = asyncio.create_task(
            self.caption_image_items(img_items, overwrite_fallback=overwrite_fallback),
            name="bg_image_caption",
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def caption_image_items(
        self,
        img_items: list[dict[str, Any]],
        session: AsyncSession | None = None,
        overwrite_fallback: bool = False,
    ) -> int:
        """Download and generate concise 15-30 char captions into ImageVisionCache (dHash deduped)."""
        if self.multimodal_service is None:
            return 0
        if session is None and self._session_factory is None:
            return 0

        async def _run(s: AsyncSession) -> int:
            fetcher = getattr(self.multimodal_service, "image_fetcher", None)
            captioned = 0
            for item in img_items[:2]:
                url = str(item.get("url") or "").strip()
                prefetched = item.get("_prefetched_bytes")
                if not url and not isinstance(prefetched, (bytes, bytearray)):
                    continue
                if url:
                    existing = (
                        await s.execute(select(ImageVisionCache).where(ImageVisionCache.source_url == url).limit(1))
                    ).scalar_one_or_none()
                    if existing is not None and existing.description:
                        if not overwrite_fallback or not existing.description.startswith("图意("):
                            continue
                if isinstance(prefetched, (bytes, bytearray)) and prefetched:
                    img_bytes: bytes | None = bytes(prefetched)
                    try:
                        ph_check = compute_dhash(img_bytes)
                    except Exception:
                        ph_check = ""
                else:
                    ph_check, img_bytes = await resolve_image_phash(url, timeout=3.0, fetcher=fetcher)
                if img_bytes is None:
                    continue
                if ph_check:
                    existing_ph = (
                        await s.execute(select(ImageVisionCache).where(ImageVisionCache.phash == ph_check).limit(1))
                    ).scalar_one_or_none()
                    if existing_ph is not None and existing_ph.description:
                        if url and existing_ph.source_url != url:
                            existing_ph.source_url = url
                            await s.flush()
                        if not overwrite_fallback or not existing_ph.description.startswith("图意("):
                            continue
                is_gif = url.lower().endswith(".gif") or img_bytes.startswith((b"GIF87a", b"GIF89a"))
                prep = await self.multimodal_service.lookup_or_prepare(
                    s, img_bytes, source_url=url, is_gif=is_gif, force_prepare=overwrite_fallback, max_edge=640
                )
                if prep.get("cache_hit") and prep.get("description"):
                    if not overwrite_fallback or not str(prep["description"]).startswith("图意("):
                        continue
                block = prep.get("content_block")
                if not block:
                    continue
                caption_sys_prompt = (
                    "你是动态表情包摘要助手。这张3×3拼接图是同一个动态GIF按时间抽取的多帧，不是九宫格拼图。请用15-30字概括角色动作、表情情绪与配文，只输出一句话，不要提九宫格或拼接。"
                    if prep.get("is_gif_grid")
                    else "你是图片摘要助手。用15-30字客观概括图片内容（如游戏界面、聊天截图、表情包等），只输出一句话摘要，不要多余解释。"
                )
                try:
                    comp = await self.model_hub.chat_complete(
                        session=s,
                        slot="main_brain",
                        messages=[
                            {
                                "role": "system",
                                "content": caption_sys_prompt,
                            },
                            {"role": "user", "content": [block]},
                        ],
                        temperature=0.2,
                        max_tokens=120,
                        source="vision_caption",
                        disable_thinking=True,
                    )
                    summary = ((comp.content or "").strip().splitlines() or [""])[0][:80]
                    if summary:
                        await self.multimodal_service.save_vision_description(s, str(prep["phash"]), summary)
                        captioned += 1
                except Exception as exc:
                    logger.debug("Background image caption failed for %s: %s", url, exc)
            return captioned

        async with self._bg_caption_sem:
            try:
                if session is not None:
                    return await _run(session)
                async with self._session_factory() as bg_session:
                    count = await _run(bg_session)
                    await bg_session.commit()
                    return count
            except Exception as exc:
                logger.debug("Background image caption task failed: %s", exc)
                return 0

    @staticmethod
    def _gatekeeper_reason_code(decision: GatekeeperDecision) -> str:
        """Map GatekeeperDecision reason into a privacy-safe diagnostic code (zero raw chat text)."""
        r = decision.reason or ""
        if "recalled" in r:
            return "recalled"
        if "Daily budget circuit breaker" in r:
            return "budget_fuse"
        if "Budget fuse active" in r:
            return "budget_admin_override"
        if "Explicit @mention" in r:
            return "explicit_at_or_reply"
        if "Direct alias call" in r:
            return "direct_alias"
        if "Hard rule: message explicitly @mentions" in r:
            return "other_user_mention"
        if "Active peer-to-peer" in r:
            return "active_peer_thread"
        if "Air guardrail" in r:
            return "air_guardrail_attention" if "attention" in r else "air_guardrail"
        if "Private DM" in r:
            return "private_dm"
        if "attention=" in r:
            return "attention_passed" if decision.action == "soft_entry" else "attention_filtered"
        if "warmth=" in r:
            return "group_warmth_passed" if decision.action == "soft_entry" else "group_warmth_filtered"
        if decision.target == "other_user":
            return "llm_other_user"
        return "soft_entry_passed" if decision.action == "soft_entry" else "threshold_filtered"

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
