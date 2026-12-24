"""Resident asyncio cognitive runtime wiring SnowLuma, cognition loop, stickers, feedback, surf, dream, proactive bubble, and EventBus."""

import asyncio
import inspect
import logging
import time
import random
import re
import urllib.request
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from echosea.app.config_store import probe_provider_models, read_editable_config, write_editable_config
from echosea.app.event_bus import EventBus
from echosea.cognition.context_formatter import (
    build_cross_channel_hint,
    detect_self_alias_hits,
    format_main_context,
)
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.sensory_buffer import SensoryBatch, SensoryBuffer
from echosea.cognition.speaker import BOT_SNAPSHOT, SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream, SubconsciousThought
from echosea.cognition.system_sense import SystemSense
from echosea.cognition.commitments import (
    cancel_commitments_by_ids,
    execute_due_commitments,
    maybe_extract_and_save_commitment,
    reset_ignored_streak_on_interaction,
)
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, IdentityProfile, UtteranceFeedback, WorldContextItem
from echosea.domain.state import AgentState, CircadianConfig, GlobalState
from echosea.infra.adapters.onebot_parser import format_ban_duration
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.sticker_repo import MAX_STICKER_BYTES, StickerRepo
from echosea.infra.media_clients import OpenAICompatSTT, sanitize_for_tts
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort
from echosea.ports.media import TTSPort
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.runtime")
_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)

# Semantic fallback QQ face IDs when sticker library is empty or misses a tag
_STICKER_EMOJI_MAP: list[tuple[tuple[str, ...], str]] = [
    (("安慰", "抱抱", "摸摸", "贴贴", "心疼", "拍拍", "辛苦"), "49"),
    (("笑", "哈哈", "乐", "爆笑", "离谱", "草"), "14"),
    (("无语", "汗", "白眼", "尴尬", "离大谱", "沉默"), "27"),
    (("哭", "难过", "委屈", "破防", "悲"), "5"),
    (("赞", "牛", "强", "厉害", "好耶", "棒"), "76"),
    (("喜欢", "爱", "比心", "开心", "暖"), "66"),
]


_EMERGENCY_WAKEUP_KEYWORDS: tuple[str, ...] = (
    "救命", "急事", "出事了", "急救", "医院", "报警", "快醒醒",
    "真的急", "撑不住", "崩溃了", "出车祸", "发烧", "急救车",
)
_SECRET_RE = re.compile(r"(Bearer\s+[A-Za-z0-9._\-]+|oc_sk_[A-Za-z0-9_\-]+|sk-[A-Za-z0-9_\-]+)", re.IGNORECASE)
_HTTP_CODE_RE = re.compile(r"\b(401|403|404|408|429|500|502|503|504)\b")


def _summarize_runtime_error(exc: Exception) -> tuple[str, int | None]:
    raw = _SECRET_RE.sub("[REDACTED]", str(exc) or type(exc).__name__)
    code_match = _HTTP_CODE_RE.search(raw)
    status_code = int(code_match.group(1)) if code_match else None
    low = raw.lower()
    if status_code == 401 or "unauthorized" in low or "invalid api key" in low:
        prefix = "模型鉴权失败 (401)：请检查 API Key 是否过期或无效"
    elif status_code == 403 or "forbidden" in low:
        prefix = "模型访问被拒绝 (403)：请检查账号权限或请求头"
    elif status_code == 429 or "rate limit" in low or "too many requests" in low:
        prefix = "模型触发限流 (429)：当前额度或频率受限，稍后自动恢复"
    elif "timed out" in low or "timeout" in low or isinstance(exc, TimeoutError):
        prefix = "模型请求超时：上游响应过慢"
    elif status_code and status_code >= 500:
        prefix = f"上游模型服务异常 ({status_code})"
    else:
        prefix = f"认知回合异常 ({type(exc).__name__})"
    detail = raw.strip().replace("\n", " ")
    if len(detail) > 160:
        detail = detail[:157] + "..."
    return f"{prefix} · {detail}" if detail else prefix, status_code


def _semantic_emoji_for_sticker(tag: str, monologue: str) -> str:
    combined = f"{tag} {monologue}".lower()
    for keywords, emoji_id in _STICKER_EMOJI_MAP:
        if any(kw in combined for kw in keywords):
            return emoji_id
    return "128"


def _download_image_sync(url: str, max_bytes: int = MAX_STICKER_BYTES) -> bytes:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            data = resp.read(max_bytes + 1)
        if len(data) > max_bytes:
            logger.warning("[看图/下载] 图片超过大小上限(%dB)，跳过 | url=%s", max_bytes, url[:120])
            return b""
        return data
    except Exception as exc:
        logger.warning("[看图/下载] 下载图片失败 | url=%s | err=%s", url[:120], exc)
        return b""


VOICE_SAFETY_MAX_CHARS = 450
_VOICE_END_PUNCT = ("。", "！", "？", "!", "?", "…")


def assemble_voice_text(
    bubbles: list[str], *, max_chars: int = VOICE_SAFETY_MAX_CHARS
) -> str:
    """Join multi-bubble TTS text cleanly and enforce physical max_chars at sentence boundaries."""
    parts: list[str] = []
    for raw in bubbles:
        cleaned = sanitize_for_tts(raw).strip()
        if not cleaned:
            continue
        if not cleaned.endswith((*_VOICE_END_PUNCT, "，", ",", "；", ";")):
            cleaned = f"{cleaned}。"
        parts.append(cleaned)
    joined = "".join(parts).strip()
    if not joined:
        return ""
    if len(joined) <= max_chars:
        return joined

    window = joined[:max_chars]
    best_idx = -1
    for ch in _VOICE_END_PUNCT:
        idx = window.rfind(ch)
        if idx > best_idx:
            best_idx = idx
    if best_idx >= max(0, max_chars // 4):
        return window[: best_idx + 1].strip()

    for ch in ("，", ",", "；", ";"):
        idx = window.rfind(ch)
        if idx > best_idx:
            best_idx = idx
    if best_idx >= max(0, max_chars // 3):
        return window[:best_idx].rstrip("，,;； ") + "。"

    return window.rstrip()


def split_long_bubbles_for_text_fallback(
    bubbles: list[str], *, max_bubble_chars: int = 80
) -> list[str]:
    """Split long voice-intended paragraphs into short chat bubbles when TTS falls back to text."""
    out: list[str] = []
    limit = max(20, int(max_bubble_chars))
    for raw in bubbles:
        s = str(raw or "").strip()
        if not s:
            continue
        if len(s) <= limit:
            out.append(s)
            continue
        # First split by newlines, then by sentence-ending punctuation
        remaining = s
        while remaining:
            if len(remaining) <= limit:
                out.append(remaining)
                break
            window = remaining[:limit]
            cut = -1
            for ch in ("\n", "。", "！", "？", "!", "?", "…"):
                idx = window.rfind(ch)
                if idx > cut:
                    cut = idx
            if cut >= max(10, limit // 4):
                piece = remaining[: cut + 1].strip()
                remaining = remaining[cut + 1 :].strip()
            else:
                for ch in ("，", ",", "；", ";", " "):
                    idx = window.rfind(ch)
                    if idx > cut:
                        cut = idx
                if cut >= max(10, limit // 3):
                    piece = remaining[: cut + 1].strip()
                    remaining = remaining[cut + 1 :].strip()
                else:
                    piece = window.strip()
                    remaining = remaining[limit:].strip()
            if piece:
                out.append(piece)
    return out


async def _default_fetch_image(url: str) -> bytes:
    if not url.startswith(("http://", "https://")):
        return b""
    return await asyncio.to_thread(_download_image_sync, url, MAX_STICKER_BYTES)


class EchoSeaRuntime:
    """Orchestrates continuous sensory ingestion, cognitive decisions, and background life loops."""

    def __init__(
        self,
        *,
        clock: Clock,
        storage: StoragePort,
        gateway: GatewayPort,
        identity_resolver: IdentityResolver,
        sensory_buffer: SensoryBuffer,
        subconscious: SubconsciousStream,
        speaker: SpeakerEngine,
        feedback_observer: FeedbackObserver,
        world_sense: WorldSenseEngine | None = None,
        system_sense: SystemSense | None = None,
        dreamer: DreamConsolidator | None = None,
        sticker_repo: StickerRepo | None = None,
        vision: Any | None = None,
        tts: TTSPort | None = None,
        stt: Any | None = None,
        guard: QQGuard | None = None,
        redis_cache: Any | None = None,
        router: Any | None = None,
        models_yaml_path: Path | str | None = None,
        event_bus: EventBus | None = None,
        state: AgentState | None = None,
        circadian: CircadianConfig | None = None,
        feedback_delay_seconds: float = 240.0,
        surf_interval_seconds: float = 2700.0,
        surf_feeds: dict[str, str] | None = None,
        image_fetcher: Callable[[str], Awaitable[bytes]] | None = None,
        debounce_override: float | None = None,
        proactive_bubble_enabled: bool = False,
        proactive_check_interval_seconds: float = 1800.0,
        proactive_min_energy: float = 65.0,
        proactive_min_battery: float = 60.0,
        proactive_min_idle_minutes: float = 45.0,
        proactive_cold_cooldown_hours: float = 12.0,
    ) -> None:
        self._clock = clock
        self._storage = storage
        self._gateway = gateway
        if hasattr(gateway, "set_alias_resolver"):
            gateway.set_alias_resolver(self._resolve_outbound_aliases)
        self._identity = identity_resolver
        if hasattr(self._identity, "update_self_aliases"):
            self._identity.update_self_aliases(
                persona_name=str(getattr(subconscious, "_persona_name", "小呆呆") or "小呆呆"),
                self_aliases=list(getattr(subconscious, "_self_aliases", ["小呆呆", "呆呆"]) or []),
            )
        self._buffer = sensory_buffer
        self._subconscious = subconscious
        self._base_persona_anchors: list[str] = [
            a for a in (getattr(subconscious, '_persona_anchors', []) or [])
            if not str(a).startswith('[成长]')
        ]
        self._speaker = speaker
        self._feedback = feedback_observer
        self._world_sense = world_sense
        self._system_sense = system_sense or SystemSense(
            clock=clock, gateway=gateway, router=router
        )
        self._dreamer = dreamer
        self._sticker_repo = sticker_repo
        self._vision = (
            vision
            if vision is not None
            else (getattr(sticker_repo, "_vision", None) if sticker_repo is not None else None)
        )
        self._tts = tts
        self._stt = stt if stt is not None else OpenAICompatSTT()
        self._guard = guard or getattr(gateway, "_guard", None)
        self._redis_cache = redis_cache
        self._router = router
        if models_yaml_path is not None:
            self._models_yaml_path = Path(models_yaml_path)
        elif router is not None and hasattr(router, "config_path"):
            self._models_yaml_path = Path(router.config_path)
        else:
            self._models_yaml_path = Path(__file__).resolve().parents[3] / "config" / "models.yaml"
        self.event_bus = event_bus or EventBus()
        self.state = state or AgentState(global_state=GlobalState(last_updated_at=clock.now()))
        self._circadian = circadian or CircadianConfig()
        self._feedback_delay = feedback_delay_seconds
        self._surf_interval = surf_interval_seconds
        self._surf_feeds = surf_feeds or {}
        self._fetch_image = image_fetcher or _default_fetch_image
        self._debounce_override = debounce_override

        # Restrained proactive bubble settings & cold-room cooldown state
        self.proactive_bubble_enabled = bool(proactive_bubble_enabled)
        self._proactive_interval = float(proactive_check_interval_seconds)
        self._proactive_min_energy = float(proactive_min_energy)
        self._proactive_min_battery = float(proactive_min_battery)
        self._proactive_min_idle_minutes = float(proactive_min_idle_minutes)
        self._proactive_cold_cooldown_hours = float(proactive_cold_cooldown_hours)
        self._proactive_cooldown_until: dict[str, datetime] = {}
        self._proactive_awaiting_human: set[str] = set()
        self._used_proactive_ids: set[str] = set()
        self._last_channel_activity: dict[str, datetime] = {}
        self._channel_names: dict[str, str] = {}
        # Group ban / mute tracking & anti-spam intimacy deduction cooldown
        self._channel_muted_until: dict[str, datetime] = {}
        self._channel_mute_info: dict[str, dict[str, Any]] = {}
        self._ban_intimacy_cooldown: dict[tuple[str, str], datetime] = {}
        self._ban_protected_close_friends: set[str] = set()
        # Cross-channel self-repetition guard (only bot's own sent bubbles within 15m)
        self._recent_bot_bubbles: deque[tuple[datetime, str]] = deque(maxlen=16)
        # Per-acquaintance last interaction (canonical_id -> (channel_id, channel_type, timestamp))
        self._person_last_interaction: dict[str, tuple[str, str, datetime]] = {}
        # Non-hot group vision rate limit: channel_id -> recent call timestamps (max 3 / 60s)
        self._non_hot_vision_timestamps: dict[str, deque[datetime]] = {}

        self._started_at: datetime = clock.now()
        self.last_active_at: datetime | None = None
        self._last_dream_date: str = ""
        self._last_woken_at: datetime | None = None
        self._commitment_check_interval: float = 60.0
        self._day_events: dict[str, deque[UnifiedEvent]] = {}
        self._day_summaries: dict[str, str] = {}
        self._group_fold_max_events: int = 150
        self._group_fold_max_chars: int = 12000
        self._sleep_unread: dict[str, list[UnifiedEvent]] = {}
        self._recent_dm_pings: dict[str, deque[datetime]] = {}
        self._web_image_sent_times: dict[str, deque[datetime]] = {}
        self._web_image_seen_keys: dict[str, deque[tuple[datetime, str]]] = {}
        # Progressive auto-identity counters (daily valid msgs & two-way interactions)
        self._unprofiled_date: str = clock.now().strftime("%Y-%m-%d")
        self._unprofiled_daily_msgs: dict[str, int] = {}
        self._unprofiled_two_way: dict[str, int] = {}
        self._debounce_tasks: dict[str, asyncio.Task[None]] = {}
        self._channel_locks: dict[str, asyncio.Lock] = {}
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._stop_event = asyncio.Event()

        # Daily per-brain token usage accumulator (resets on local calendar date)
        self._token_date: str = clock.now().strftime("%Y-%m-%d")
        self._token_by_brain: dict[str, dict[str, int]] = self._empty_token_buckets()
        if self._router is not None and hasattr(self._router, "set_usage_hook"):
            self._router.set_usage_hook(self._on_llm_usage)

    @property
    def storage(self) -> StoragePort:
        return self._storage

    @property
    def sticker_repo(self) -> StickerRepo | None:
        return self._sticker_repo

    @property
    def clock(self) -> Clock:
        return self._clock

    def bot_self_aliases(self) -> list[str]:
        pname = str(getattr(self._subconscious, "_persona_name", "小呆呆") or "小呆呆").strip()
        aliases = [
            str(a).strip()
            for a in (getattr(self._subconscious, "_self_aliases", ["小呆呆", "呆呆"]) or [])
            if str(a).strip()
        ]
        out: list[str] = []
        for item in [pname, *aliases]:
            if item and item not in out:
                out.append(item)
        return out

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task[None]:
        task = asyncio.create_task(coro)  # type: ignore[arg-type]
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def sync_dynamic_anchors(self, *, max_dynamic: int = 8) -> list[str]:
        """Merge base persona anchors with up to max_dynamic approved growth proposals."""
        try:
            approved = await self._storage.list_proposals(status="approved")
        except Exception as exc:
            logger.debug("Failed to load approved proposals for dynamic anchors: %s", exc)
            return list(getattr(self._subconscious, "_persona_anchors", []) or [])

        ordered = sorted(approved, key=lambda p: p.created_at, reverse=True)
        seen: set[str] = set()
        growth: list[str] = []
        for prop in ordered:
            text = (prop.proposed_change or "").strip()
            key = re.sub(r"\s+", "", text).lower()
            if not text or key in seen:
                continue
            seen.add(key)
            growth.append(f"[成长] {text}")
            if len(growth) >= max_dynamic:
                break

        merged = [*self._base_persona_anchors, *growth]
        if hasattr(self._subconscious, "_persona_anchors"):
            self._subconscious._persona_anchors = list(merged)  # noqa: SLF001
        return merged

    async def start(self) -> None:
        """Load persisted AgentState and start background circadian/surf/dream/proactive loops."""
        loaded = await self._storage.load_state()
        if loaded is not None:
            self.state = loaded
        await self._load_runtime_controls()
        await self._load_channel_mutes()
        await self._load_proactive_cooldowns()
        await self._load_proactive_awaiting_human()
        await self._load_last_dream_date()
        await self._load_daily_tokens()
        await self._load_day_events()
        await self._load_day_summaries()
        await self._load_sleep_unread()
        await self.sync_dynamic_anchors()
        self._started_at = self._clock.now()
        if self._system_sense is not None:
            self._system_sense.set_started_at(self._started_at)
        self._stop_event.clear()
        self._spawn(self._circadian_loop())
        if self._world_sense is not None and self._surf_feeds:
            self._spawn(self._world_sense_loop())
        if self._dreamer is not None:
            self._spawn(self._dream_loop())
        self._spawn(self._proactive_loop())
        self._spawn(self._commitment_loop())
        self._spawn(self._preload_channel_names())
        logger.info(
            "EchoSeaRuntime started | energy=%.0f | shadow_mode=%s | proactive=%s",
            self.state.global_state.energy,
            getattr(self._gateway, "shadow_mode", False),
            self.proactive_bubble_enabled,
        )

    async def stop(self) -> None:
        """Cancel timers and background loops cleanly and flush state."""
        self._stop_event.set()
        for task in list(self._debounce_tasks.values()):
            task.cancel()
        self._debounce_tasks.clear()
        for task in list(self._bg_tasks):
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
        try:
            await self._storage.save_state(self.state)
        except Exception as exc:
            logger.warning("Failed to flush state on shutdown: %s", exc)

    # --- Inbound Event Entrypoint ---
    async def on_event(self, event: UnifiedEvent) -> None:
        """Enrich identity, route friend requests & sticker steals, and schedule debounced cognition."""
        enriched = await self._identity.enrich(
            event,
            display_name=str(event.raw_meta.get("display_name", "")),
        )
        now = self._clock.now()
        self.last_active_at = now
        self._last_channel_activity[enriched.channel_id] = now
        if (
            enriched.event_type == EventType.MESSAGE
            and not str(enriched.event_id or "").startswith(("bot-", "proactive-"))
            and (enriched.sender is None or enriched.sender.canonical_id != "bot-daidai")
        ):
            self._clear_proactive_awaiting_human(enriched.channel_id)
        try:
            await reset_ignored_streak_on_interaction(
                self._storage,
                enriched.channel_id,
                sender_canonical_id=enriched.sender.canonical_id if enriched.sender else "",
                sender_uid=str((enriched.raw_meta or {}).get("platform_user_id") or ""),
            )
        except Exception:
            pass
        await self.resolve_channel_name(enriched.channel_id, event=enriched)
        notice_type = str((enriched.raw_meta or {}).get("notice_type") or "")
        is_group_ban = enriched.event_type == EventType.SYSTEM and notice_type == "group_ban"

        if (
            enriched.sender is None
            and enriched.event_type != EventType.FRIEND_REQUEST
            and not is_group_ban
        ):
            auto_prof = await self._maybe_auto_create_identity(enriched, now, two_way=False)
            if auto_prof is not None:
                enriched = await self._identity.enrich(
                    event,
                    display_name=str(event.raw_meta.get("display_name", "")),
                )
        if enriched.attachments and any(
            str(att.get("type") or "").strip().lower() == "record"
            for att in enriched.attachments
        ):
            enriched = await self._enrich_inbound_voice_event(enriched)

        if is_group_ban:
            enriched, should_evaluate = await self._handle_group_ban_notice(enriched, now)
            self._day_events.setdefault(enriched.channel_id, deque(maxlen=500)).append(enriched)
            self._spawn(self._persist_day_event(enriched.channel_id, enriched))
            if not should_evaluate:
                self._buffer.record_bot_utterance(enriched)
                return
        else:
            self._day_events.setdefault(enriched.channel_id, deque(maxlen=500)).append(enriched)
            self._spawn(self._persist_day_event(enriched.channel_id, enriched))

        if enriched.event_type == EventType.FRIEND_REQUEST:
            await self._handle_friend_request(enriched)
            return

        if (
            enriched.event_type == EventType.SYSTEM
            and notice_type in ("group_increase", "group_decrease")
        ):
            self._buffer.record_bot_utterance(enriched)
            return

        # Physical mute guard: still observe & record messages, skip outbound cognition to save tokens
        if self.is_channel_muted(enriched.channel_id, now):
            self._buffer.record_bot_utterance(enriched)
            logger.info(
                "[禁言静默保护] 频道=%s | 禁言期内仅旁观记录，跳过出站决策",
                enriched.channel_id,
            )
            return

        if (
            enriched.event_type == EventType.POKE
            and not enriched.is_direct_to_bot()
        ):
            target_uid = str((enriched.raw_meta or {}).get("target_user_id") or "").strip()
            if target_uid:
                try:
                    t_prof = await self._storage.resolve_identity(enriched.platform, target_uid)
                    if t_prof is not None and t_prof.primary_alias:
                        enriched = enriched.model_copy(
                            update={"text": f"戳了戳 {t_prof.primary_alias}"}
                        )
                        self._day_events[enriched.channel_id][-1] = enriched
                except Exception:
                    pass

        # Lightweight async sticker ingestion for group images (non-blocking)
        if (
            self._sticker_repo is not None
            and self._gateway.capabilities.can_steal_sticker
            and enriched.attachments
        ):
            for att in enriched.attachments:
                att_type = str(att.get("type", "")).strip().lower()
                att_url = str(att.get("url") or att.get("file") or "").strip()
                if att_type in ("image", "mface") and att_url.startswith(("http://", "https://")):
                    self._spawn(self._ingest_sticker_async(att_url))
                    break  # At most 1 image per message to keep Vision cost light

        # True sleep / elastic nap silent queue gate with acquaintance strong wakeup
        if self._is_resting_at(now):
            if self._is_emergency_wakeup(enriched, now):
                logger.info(
                    "[紧急唤醒] 频道=%s | 触发高门槛唤醒，中断休眠进入响应",
                    enriched.channel_id,
                )
                self.state.global_state.sleep_state = "awake"
                self.state.global_state.nap_until = None
                self.state.global_state.just_woke_by_ping_until = now + timedelta(minutes=8)
                self.state.global_state.mark_late_night_activity(now)
            elif self._is_acquaintance_strong_wakeup(enriched):
                logger.info(
                    "[熟人破眠唤醒] 频道=%s | 熟人=%s | 注入半梦半醒体感简短回复",
                    enriched.channel_id,
                    enriched.sender.primary_alias if enriched.sender else "",
                )
                self.state.global_state.just_woke_by_ping_until = now + timedelta(minutes=8)
                self.state.global_state.mark_late_night_activity(now)
            else:
                self._sleep_unread.setdefault(enriched.channel_id, []).append(enriched)
                self._spawn(self._persist_sleep_unread(enriched.channel_id, enriched))
                logger.info(
                    "[休眠静默缓冲] 频道=%s | 状态=%s | 未读累计=%d",
                    enriched.channel_id,
                    self.state.global_state.sleep_state,
                    len(self._sleep_unread[enriched.channel_id]),
                )
                return

        self._buffer.push(enriched)
        self._schedule_debounce(enriched.channel_id)

    @staticmethod
    def _is_mute_send_error(err: str) -> bool:
        low = (err or "").lower()
        return (
            "result=120" in low
            or "retcode=120" in low
            or "'result': 120" in low
            or '"result": 120' in low
            or "禁言" in err
        )

    def _apply_short_mute_fallback(
        self,
        channel_id: str,
        now: datetime,
        *,
        seconds: int = 600,
        reason: str = "result=120",
    ) -> datetime:
        """Set a short mute fallback on send failure (e.g. result=120) without shortening an existing mute."""
        fallback_until = now + timedelta(seconds=max(60, int(seconds)))
        existing_until = self._channel_muted_until.get(channel_id)
        if existing_until is not None and existing_until >= fallback_until:
            return existing_until
        info = {
            "operator_id": "",
            "operator_name": "系统兜底",
            "duration": max(60, int(seconds)),
            "banned_at": now,
            "is_whole_ban": False,
            "fallback_reason": reason[:120],
        }
        self._channel_muted_until[channel_id] = fallback_until
        self._channel_mute_info[channel_id] = info
        self._spawn(self._persist_channel_mute(channel_id, fallback_until, info, now))
        return fallback_until

    async def _persist_channel_mute(
        self,
        channel_id: str,
        muted_until: datetime,
        info: dict[str, Any],
        now: datetime,
    ) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "save_channel_mute"):
            return
        remaining = max(1, int((muted_until - now).total_seconds()))
        payload = {
            "muted_until": muted_until.isoformat(),
            "operator_id": str(info.get("operator_id") or ""),
            "operator_name": str(info.get("operator_name") or ""),
            "duration": int(info.get("duration") or 0),
            "banned_at": (
                info["banned_at"].isoformat()
                if isinstance(info.get("banned_at"), datetime)
                else str(info.get("banned_at") or "")
            ),
            "is_whole_ban": bool(info.get("is_whole_ban")),
        }
        try:
            await self._redis_cache.save_channel_mute(
                channel_id, payload, ttl_seconds=remaining + 60
            )
        except Exception as exc:
            logger.debug("Failed to persist channel_mute to Redis: %s", exc)

    async def _clear_persisted_channel_mute(self, channel_id: str) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "clear_channel_mute"):
            return
        try:
            await self._redis_cache.clear_channel_mute(channel_id)
        except Exception as exc:
            logger.debug("Failed to clear channel_mute in Redis: %s", exc)

    async def _load_channel_mutes(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_all_channel_mutes"):
            return
        now = self._clock.now()
        try:
            saved = await self._redis_cache.load_all_channel_mutes()
        except Exception as exc:
            logger.debug("Failed to load channel_mutes from Redis: %s", exc)
            return
        restored = 0
        for cid, data in (saved or {}).items():
            raw_until = str(data.get("muted_until") or "").strip()
            if not raw_until:
                continue
            try:
                until = datetime.fromisoformat(raw_until)
            except ValueError:
                continue
            if until <= now:
                await self._clear_persisted_channel_mute(cid)
                continue
            banned_at: datetime | str = str(data.get("banned_at") or "")
            try:
                if banned_at:
                    banned_at = datetime.fromisoformat(banned_at)
            except ValueError:
                pass
            self._channel_muted_until[cid] = until
            self._channel_mute_info[cid] = {
                "operator_id": str(data.get("operator_id") or ""),
                "operator_name": str(data.get("operator_name") or ""),
                "duration": int(data.get("duration") or 0),
                "banned_at": banned_at,
                "is_whole_ban": bool(data.get("is_whole_ban")),
            }
            restored += 1
        if restored:
            logger.info("[禁言状态恢复] 从 Redis 恢复 %d 个未过期频道禁言", restored)

    async def _persist_runtime_controls(self, controls: dict[str, Any]) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "save_runtime_controls"):
            return
        payload = {
            "shadow_mode": bool(controls.get("shadow_mode", False)),
            "qq_guard_enabled": bool(controls.get("qq_guard_enabled", True)),
            "qzone_enabled": bool(controls.get("qzone_enabled", False)),
            "proactive_bubble_enabled": bool(controls.get("proactive_bubble_enabled", False)),
        }
        try:
            await self._redis_cache.save_runtime_controls(payload)
        except Exception as exc:
            logger.debug("Failed to persist runtime_controls to Redis: %s", exc)

    async def _load_runtime_controls(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_runtime_controls"):
            return
        try:
            saved = await self._redis_cache.load_runtime_controls()
        except Exception as exc:
            logger.debug("Failed to load runtime_controls from Redis: %s", exc)
            return
        if not saved:
            return
        self.update_runtime_controls(
            shadow_mode=bool(saved["shadow_mode"]) if "shadow_mode" in saved else None,
            qq_guard_enabled=bool(saved["qq_guard_enabled"]) if "qq_guard_enabled" in saved else None,
            qzone_enabled=bool(saved["qzone_enabled"]) if "qzone_enabled" in saved else None,
            proactive_bubble_enabled=(
                bool(saved["proactive_bubble_enabled"])
                if "proactive_bubble_enabled" in saved
                else None
            ),
            _persist=False,
        )
        logger.info("[运行开关恢复] 从 Redis 恢复热开关: %s", saved)

    async def _is_proactive_cue_used(self, cue_id: str) -> bool:
        if cue_id in self._used_proactive_ids:
            return True
        if self._redis_cache is not None and hasattr(self._redis_cache, "is_proactive_used"):
            try:
                used = await self._redis_cache.is_proactive_used(cue_id)
                if used:
                    self._used_proactive_ids.add(cue_id)
                    return True
            except Exception as exc:
                logger.debug("Failed to check proactive_used in Redis: %s", exc)
        return False

    async def _mark_proactive_cue_used(self, cue_id: str) -> None:
        self._used_proactive_ids.add(cue_id)
        if self._redis_cache is not None and hasattr(self._redis_cache, "mark_proactive_used"):
            try:
                await self._redis_cache.mark_proactive_used(cue_id)
            except Exception as exc:
                logger.debug("Failed to persist proactive_used to Redis: %s", exc)

    async def _persist_proactive_cooldown(
        self, channel_id: str, until: datetime, now: datetime
    ) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "save_proactive_cooldown"):
            return
        remaining = max(1, int((until - now).total_seconds()))
        try:
            await self._redis_cache.save_proactive_cooldown(
                channel_id, until.isoformat(), ttl_seconds=remaining + 60
            )
        except Exception as exc:
            logger.debug("Failed to persist proactive_cooldown to Redis: %s", exc)

    async def _clear_persisted_proactive_cooldown(self, channel_id: str) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "clear_proactive_cooldown"):
            return
        try:
            await self._redis_cache.clear_proactive_cooldown(channel_id)
        except Exception as exc:
            logger.debug("Failed to clear proactive_cooldown in Redis: %s", exc)

    def _set_proactive_cooldown(
        self, channel_id: str, until: datetime, now: datetime
    ) -> datetime:
        existing = self._proactive_cooldown_until.get(channel_id)
        final_until = existing if (existing is not None and existing >= until) else until
        self._proactive_cooldown_until[channel_id] = final_until
        self._spawn(self._persist_proactive_cooldown(channel_id, final_until, now))
        return final_until

    async def _load_proactive_cooldowns(self) -> None:
        if self._redis_cache is None or not hasattr(
            self._redis_cache, "load_all_proactive_cooldowns"
        ):
            return
        now = self._clock.now()
        try:
            saved = await self._redis_cache.load_all_proactive_cooldowns()
        except Exception as exc:
            logger.debug("Failed to load proactive_cooldowns from Redis: %s", exc)
            return
        restored = 0
        for cid, raw_until in (saved or {}).items():
            try:
                until = datetime.fromisoformat(str(raw_until).strip())
            except ValueError:
                await self._clear_persisted_proactive_cooldown(cid)
                continue
            if until <= now:
                await self._clear_persisted_proactive_cooldown(cid)
                continue
            self._proactive_cooldown_until[cid] = until
            restored += 1
        if restored:
            logger.info("[主动冒泡冷却恢复] 从 Redis 恢复 %d 个未过期频道冷却", restored)

    def _mark_proactive_awaiting_human(self, channel_id: str) -> None:
        self._proactive_awaiting_human.add(channel_id)
        if self._redis_cache is not None and hasattr(
            self._redis_cache, "set_proactive_awaiting_human"
        ):
            self._spawn(self._persist_proactive_awaiting_human(channel_id, True))

    def _clear_proactive_awaiting_human(self, channel_id: str) -> None:
        was_waiting = channel_id in self._proactive_awaiting_human
        self._proactive_awaiting_human.discard(channel_id)
        if was_waiting and self._redis_cache is not None and hasattr(
            self._redis_cache, "clear_proactive_awaiting_human"
        ):
            self._spawn(self._persist_proactive_awaiting_human(channel_id, False))

    async def _persist_proactive_awaiting_human(
        self, channel_id: str, awaiting: bool
    ) -> None:
        try:
            if awaiting:
                await self._redis_cache.set_proactive_awaiting_human(channel_id)
            else:
                await self._redis_cache.clear_proactive_awaiting_human(channel_id)
        except Exception as exc:
            logger.debug("Failed to persist proactive_awaiting_human: %s", exc)

    async def _load_proactive_awaiting_human(self) -> None:
        if self._redis_cache is None or not hasattr(
            self._redis_cache, "load_all_proactive_awaiting_human"
        ):
            return
        try:
            saved = await self._redis_cache.load_all_proactive_awaiting_human()
        except Exception as exc:
            logger.debug("Failed to load proactive_awaiting_human from Redis: %s", exc)
            return
        if saved:
            self._proactive_awaiting_human.update(str(c) for c in saved)
            logger.info(
                "[主动冒泡防连扰恢复] 从 Redis 恢复 %d 个等待人类回应频道",
                len(saved),
            )

    async def _persist_last_dream_date(self, date_str: str) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "save_last_dream_date"):
            return
        try:
            await self._redis_cache.save_last_dream_date(date_str)
        except Exception as exc:
            logger.debug("Failed to persist last_dream_date to Redis: %s", exc)

    async def _load_last_dream_date(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_last_dream_date"):
            return
        try:
            saved = await self._redis_cache.load_last_dream_date()
        except Exception as exc:
            logger.debug("Failed to load last_dream_date from Redis: %s", exc)
            return
        if saved:
            self._last_dream_date = str(saved).strip()
            logger.info("[做梦日期恢复] 从 Redis 恢复 last_dream_date=%s", self._last_dream_date)

    def is_channel_muted(self, channel_id: str, now: datetime | None = None) -> bool:
        """Return True if bot is currently muted in channel_id; auto-clear expired mutes."""
        until = self._channel_muted_until.get(channel_id)
        if until is None:
            return False
        cur = now or self._clock.now()
        if cur < until:
            return True
        self._channel_muted_until.pop(channel_id, None)
        self._channel_mute_info.pop(channel_id, None)
        self._spawn(self._clear_persisted_channel_mute(channel_id))
        return False

    async def _resolve_user_readable_name(
        self, platform: str, user_id: str, group_id: str = ""
    ) -> str:
        uid = str(user_id or "").strip()
        if not uid or uid == "0":
            return "管理员"
        try:
            prof = await self._storage.resolve_identity(platform, uid)
            if prof is not None and prof.primary_alias:
                return prof.primary_alias.strip()
        except Exception:
            pass
        if group_id and hasattr(self._gateway, "get_group_member_list"):
            try:
                members = await self._gateway.get_group_member_list(group_id)
                for m in members or []:
                    if str(m.get("user_id") or "").strip() == uid:
                        name = str(m.get("card") or m.get("nickname") or "").strip()
                        if name:
                            return name
            except Exception:
                pass
        return uid[-4:] if len(uid) > 6 else uid

    async def _handle_group_ban_notice(
        self, event: UnifiedEvent, now: datetime
    ) -> tuple[UnifiedEvent, bool]:
        """Handle QQ group_ban / lift_ban notices: readable text, mute guard, and dynamic intimacy."""
        meta = dict(event.raw_meta or {})
        channel_id = event.channel_id
        gid = str(meta.get("group_id") or "").strip()
        sub_type = str(meta.get("sub_type") or "").strip().lower()
        target_uid = str(meta.get("target_user_id") or "").strip()
        operator_id = str(meta.get("operator_id") or "").strip()
        try:
            duration = max(0, int(meta.get("duration") or 0))
        except (TypeError, ValueError):
            duration = 0
        is_whole_ban = bool(meta.get("is_whole_ban"))
        is_self_ban = bool(meta.get("is_self_ban"))

        operator_name = await self._resolve_user_readable_name(
            event.platform, operator_id, gid
        )
        target_name = (
            ""
            if (is_whole_ban or is_self_ban)
            else await self._resolve_user_readable_name(event.platform, target_uid, gid)
        )

        if is_whole_ban:
            text = (
                f"[系统：{operator_name} 开启了全员禁言]"
                if sub_type == "ban"
                else f"[系统：{operator_name} 解除了全员禁言]"
            )
        elif is_self_ban:
            text = (
                f"[系统：你被 {operator_name} 禁言了 {format_ban_duration(duration)}]"
                if sub_type == "ban"
                else f"[系统：{operator_name} 解除了你的禁言]"
            )
        else:
            text = (
                f"[系统：{target_name} 被 {operator_name} 禁言了 {format_ban_duration(duration)}]"
                if sub_type == "ban"
                else f"[系统：{operator_name} 解除了 {target_name} 的禁言]"
            )

        updated_meta = {
            **meta,
            "operator_name": operator_name,
            "target_name": target_name,
        }
        updated_event = event.model_copy(update={"text": text, "raw_meta": updated_meta})

        # 1. Self or whole-group ban -> activate physical mute guard
        if is_self_ban and sub_type == "ban":
            muted_until = (
                now + timedelta(days=30)
                if (is_whole_ban and duration <= 0)
                else now + timedelta(seconds=max(1, duration))
            )
            mute_info = {
                "operator_id": operator_id,
                "operator_name": operator_name,
                "duration": duration,
                "banned_at": now,
                "is_whole_ban": is_whole_ban,
            }
            self._channel_muted_until[channel_id] = muted_until
            self._channel_mute_info[channel_id] = mute_info
            self._spawn(self._persist_channel_mute(channel_id, muted_until, mute_info, now))
            existing_task = self._debounce_tasks.pop(channel_id, None)
            if existing_task is not None and not existing_task.done():
                existing_task.cancel()

            if not is_whole_ban:
                self.state.global_state.energy = max(
                    0.0, round(self.state.global_state.energy - 5.0, 2)
                )
                if operator_id:
                    cooldown_key = (channel_id, operator_id)
                    last_deduct = self._ban_intimacy_cooldown.get(cooldown_key)
                    if last_deduct is None or (now - last_deduct).total_seconds() >= 300.0:
                        try:
                            prof = await self._storage.resolve_identity(
                                event.platform, operator_id
                            )
                        except Exception:
                            prof = None
                        if prof is not None:
                            orig = float(prof.intimacy)
                            if orig >= 0.70:
                                self._ban_protected_close_friends.add(prof.canonical_id)
                            is_close = orig >= 0.70 or prof.canonical_id in self._ban_protected_close_friends
                            if duration <= 600:
                                delta = -0.02 if is_close else -0.05
                            elif duration <= 3600:
                                delta = -0.04 if is_close else -0.08
                            else:
                                delta = -0.06 if is_close else -0.12
                            new_val = orig + delta
                            if is_close:
                                new_val = max(0.55, new_val)
                            new_val = max(0.05, min(1.0, round(new_val, 4)))
                            prof.intimacy = new_val
                            prof.updated_at = now
                            await self._storage.upsert_identity(prof)
                            self.refresh_identity_channel_names(prof)
                            self._ban_intimacy_cooldown[cooldown_key] = now
                            if updated_event.sender is not None and updated_event.sender.canonical_id == prof.canonical_id:
                                updated_event = updated_event.model_copy(
                                    update={
                                        "sender": updated_event.sender.model_copy(
                                            update={"intimacy": new_val}
                                        )
                                    }
                                )
                            logger.info(
                                "[禁言好感反馈] 频道=%s | 操作人=%s | 时长=%ds | 亲密度 %.2f -> %.2f",
                                channel_id,
                                operator_name,
                                duration,
                                orig,
                                new_val,
                            )
            return updated_event, False

        # 2. Self or whole-group lift_ban -> clear mute state
        if is_self_ban and sub_type == "lift_ban":
            prev_info = self._channel_mute_info.pop(channel_id, None)
            prev_until = self._channel_muted_until.pop(channel_id, None)
            self._spawn(self._clear_persisted_channel_mute(channel_id))

            if (
                not is_whole_ban
                and prev_info is not None
                and prev_until is not None
                and now < prev_until
                and operator_id
                and operator_id != str(prev_info.get("operator_id") or "")
            ):
                try:
                    rescuer = await self._storage.resolve_identity(
                        event.platform, operator_id
                    )
                except Exception:
                    rescuer = None
                if rescuer is not None:
                    orig = float(rescuer.intimacy)
                    new_val = min(1.0, round(orig + 0.02, 4))
                    rescuer.intimacy = new_val
                    rescuer.updated_at = now
                    await self._storage.upsert_identity(rescuer)
                    self.refresh_identity_channel_names(rescuer)
                    if updated_event.sender is not None and updated_event.sender.canonical_id == rescuer.canonical_id:
                        updated_event = updated_event.model_copy(
                            update={
                                "sender": updated_event.sender.model_copy(
                                    update={"intimacy": new_val}
                                )
                            }
                        )
                    logger.info(
                        "[解禁解围回暖] 频道=%s | 解围人=%s | 亲密度 %.2f -> %.2f",
                        channel_id,
                        operator_name,
                        orig,
                        new_val,
                    )

            # Single-target self lift_ban enters one normal subconscious check; whole-group lift_ban stays quiet
            return updated_event, (not is_whole_ban)

        # 3. Third-party ban/lift_ban -> passive group context only
        return updated_event, False

    async def _handle_friend_request(self, event: UnifiedEvent) -> None:
        flag = str(event.raw_meta.get("flag", ""))
        uid = str(event.raw_meta.get("platform_user_id", ""))
        known = event.sender is not None or bool(event.mentioned_entities)
        if known and flag and hasattr(self._gateway, "handle_friend_request"):
            alias = (
                event.sender.primary_alias
                if event.sender
                else event.mentioned_entities[0].primary_alias
            )
            ok = await self._gateway.handle_friend_request(flag, approve=True, remark=alias)
            logger.info(
                "[好友审核] 自动通过熟人申请 | uid=%s | 关联人物=%s | 附言=%r | 结果=%s",
                uid,
                alias,
                event.text,
                ok,
            )
        else:
            logger.info(
                "[好友审核] 未知来源申请暂不自动通过 | uid=%s | 附言=%r",
                uid,
                event.text,
            )

    async def _ingest_sticker_async(self, url: str) -> None:
        if self._sticker_repo is None:
            return
        try:
            data = await self._fetch_image(url)
            if not data:
                logger.warning("[表情包库] 图片下载为空，跳过收录 | url=%s", url[:120])
                return
            entry = await self._sticker_repo.ingest_sticker(data)
            if entry is not None:
                logger.info(
                    "[表情包库] 收录/更新 | id=%s | 标签=%s | 库总量=%d",
                    entry.sticker_id,
                    entry.emotion_tags,
                    self._sticker_repo.count(),
                )
                self.event_bus.publish(
                    kind="sticker",
                    payload={
                        "sticker_id": entry.sticker_id,
                        "emotion_tags": entry.emotion_tags,
                        "vibe_note": entry.vibe_note,
                        "sticker_count": self._sticker_repo.count(),
                    },
                    timestamp=self._clock.now(),
                )
        except Exception as exc:
            logger.warning("[表情包库] 异步收录失败 | url=%s | err=%s", url[:120], exc)

    def _schedule_debounce(self, channel_id: str) -> None:
        existing = self._debounce_tasks.get(channel_id)
        if existing is not None and not existing.done():
            existing.cancel()

        ch_state = self.state.get_channel(channel_id, self._clock.now())
        in_hot = ch_state.is_in_active_thread(self._clock.now())
        delay = (
            self._debounce_override
            if self._debounce_override is not None
            else self._buffer.debounce_seconds(channel_id, in_active_thread=in_hot)
        )

        async def _delayed() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.process_channel_now(channel_id)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.exception("Channel %s cognitive turn failed: %s", channel_id, exc)

        self._debounce_tasks[channel_id] = self._spawn(_delayed())

    # --- Channel Display Name Resolution (Display Layer Only) ---
    def get_channel_name(self, channel_id: str) -> str:
        if not channel_id:
            return ""
        return self._channel_names.get(channel_id) or channel_id

    def refresh_identity_channel_names(self, profile: Any) -> None:
        alias = str(getattr(profile, "primary_alias", "") or "").strip()
        bindings = getattr(profile, "platform_bindings", None) or {}
        if not alias or not isinstance(bindings, dict):
            return
        for binding_key in bindings:
            if ":" in str(binding_key):
                _, uid = str(binding_key).split(":", 1)
                if uid:
                    self._channel_names[f"dm:{uid}"] = alias

    async def _preload_channel_names(self) -> None:
        changed = False
        if hasattr(self._gateway, "get_group_list"):
            try:
                groups = await self._gateway.get_group_list()
                for gid, gname in groups.items():
                    cid = f"group:{gid}"
                    if gname and self._channel_names.get(cid) != gname:
                        self._channel_names[cid] = gname
                        changed = True
            except Exception as exc:
                logger.debug("Preload group list skipped: %s", exc)

        try:
            identities = await self._storage.list_identities()
            for prof in identities:
                self.refresh_identity_channel_names(prof)
                changed = True
        except Exception as exc:
            logger.debug("Preload identity names skipped: %s", exc)

        for cid in list(self.state.channels.keys()):
            if cid not in self._channel_names:
                name = await self.resolve_channel_name(cid)
                if name and name != cid:
                    changed = True

        if changed and self._channel_names:
            self.event_bus.publish(
                kind="state",
                payload={"channel_names": dict(self._channel_names)},
                timestamp=self._clock.now(),
            )

    async def resolve_channel_name(
        self, channel_id: str, *, event: UnifiedEvent | None = None
    ) -> str:
        if not channel_id:
            return ""
        if channel_id.startswith("group:"):
            cached = self._channel_names.get(channel_id)
            if cached:
                return cached
            gid = channel_id.split(":", 1)[1]
            if hasattr(self._gateway, "get_group_info"):
                gname = await self._gateway.get_group_info(gid)
                if gname:
                    self._channel_names[channel_id] = gname
                    return gname
            return channel_id

        if channel_id.startswith(("dm:", "private:")):
            uid = channel_id.split(":", 1)[1]
            if event is not None and event.sender is not None and event.sender.primary_alias:
                alias = event.sender.primary_alias.strip()
                if alias:
                    self._channel_names[channel_id] = alias
                    return alias

            platform = getattr(self._gateway, "platform_name", "snowluma")
            try:
                prof = await self._storage.get_identity_by_platform(platform, uid)
                if prof is not None and prof.primary_alias:
                    alias = prof.primary_alias.strip()
                    if alias:
                        self._channel_names[channel_id] = alias
                        return alias
            except Exception:
                pass

            if event is not None:
                raw_nick = str(event.raw_meta.get("display_name") or "").strip()
                if raw_nick:
                    self._channel_names[channel_id] = raw_nick
                    return raw_nick

            cached = self._channel_names.get(channel_id)
            if cached:
                return cached

            if hasattr(self._gateway, "get_stranger_info"):
                nick = await self._gateway.get_stranger_info(uid)
                if nick:
                    self._channel_names[channel_id] = nick
                    return nick
            return channel_id

        return self._channel_names.get(channel_id) or channel_id

    def _publish_runtime_error(
        self,
        *,
        stage: str,
        exc: Exception,
        channel_id: str = "",
    ) -> None:
        summary, status_code = _summarize_runtime_error(exc)
        self.event_bus.publish(
            kind="error",
            channel_id=channel_id,
            channel_name=self.get_channel_name(channel_id),
            timestamp=self._clock.now(),
            payload={
                "stage": stage,
                "error_type": type(exc).__name__,
                "status_code": status_code,
                "message": summary,
            },
        )

    # --- Cross-Channel Anti-Repetition & Acquaintance Continuity ---
    def record_bot_bubbles(self, bubbles: list[str], now: datetime) -> None:
        for text in bubbles:
            cleaned = text.strip()
            if cleaned:
                self._recent_bot_bubbles.append((now, cleaned))

    def get_recent_bot_bubbles(
        self, now: datetime, *, window_minutes: int = 15, limit: int = 6
    ) -> list[str]:
        cutoff = now - timedelta(minutes=window_minutes)
        valid = [text for ts, text in self._recent_bot_bubbles if ts >= cutoff]
        return valid[-limit:]

    def _build_sender_continuity_hint(
        self, latest: UnifiedEvent, channel_id: str, now: datetime
    ) -> str:
        if latest.sender is None or not latest.sender.canonical_id:
            return ""
        prev = self._person_last_interaction.get(latest.sender.canonical_id)
        if prev is None:
            return ""
        prev_cid, prev_ctype, prev_ts = prev
        return build_cross_channel_hint(
            prev_channel_id=prev_cid,
            prev_channel_type=prev_ctype,
            prev_ts=prev_ts,
            current_channel_id=channel_id,
            now=now,
            window_minutes=15,
        )

    def _record_sender_interaction(
        self, latest: UnifiedEvent, channel_id: str, now: datetime
    ) -> None:
        if latest.sender is not None and latest.sender.canonical_id:
            self._person_last_interaction[latest.sender.canonical_id] = (
                channel_id,
                latest.channel_type,
                now,
            )

    def _should_run_dialogue_vision(
        self, batch: SensoryBatch, ch_state: Any, now: datetime
    ) -> bool:
        if not batch.events:
            return False
        latest = batch.events[-1]
        if latest.channel_type == "dm":
            return True
        if ch_state.is_in_active_thread(now):
            return True
        if any(e.is_direct_to_bot() for e in batch.events):
            return True
        if any(e.sender is not None and e.sender.intimacy >= 0.6 for e in batch.events):
            return True
        return False

    async def _enrich_inbound_voice_event(self, event: UnifiedEvent) -> UnifiedEvent:
        """Transcribe inbound QQ voice (`record`) via STT when configured, else degrade gracefully."""
        record_att = next(
            (
                att
                for att in (event.attachments or [])
                if str(att.get("type") or "").strip().lower() == "record"
            ),
            None,
        )
        if record_att is None:
            return event

        transcript = ""
        stt = self._stt
        if stt is not None and getattr(stt, "is_configured", False):
            url = str(record_att.get("url") or "").strip()
            file_id = str(record_att.get("file") or "").strip()
            if not url.startswith(("http://", "https://")) and file_id.startswith(
                ("http://", "https://")
            ):
                url = file_id
            if not url.startswith(("http://", "https://")) and file_id and hasattr(
                self._gateway, "get_record_url"
            ):
                try:
                    url = await self._gateway.get_record_url(file_id, out_format="mp3")
                except Exception as exc:
                    logger.debug("[语音识别] get_record_url 失败: %s", exc)
            if url.startswith(("http://", "https://")):
                try:
                    audio_bytes = await asyncio.wait_for(
                        self._fetch_image(url), timeout=10.0
                    )
                    if audio_bytes:
                        res = await asyncio.wait_for(
                            stt.transcribe(audio_bytes, fmt="mp3"), timeout=20.0
                        )
                        transcript = str(getattr(res, "text", "") or "").strip()
                except Exception as exc:
                    logger.warning("[语音识别] 下载/转写失败，走降级占位: %s", exc)

        voice_note = (
            f"[语音消息：{transcript}]"
            if transcript
            else "[发了一条语音消息（暂时没听清内容）]"
        )
        new_text = (
            f"{event.text.strip()} {voice_note}".strip()
            if event.text.strip()
            else voice_note
        )
        if hasattr(self._gateway, "update_cached_message_text") and event.event_id:
            self._gateway.update_cached_message_text(event.event_id, new_text)
        return event.model_copy(
            update={
                "text": new_text,
                "raw_meta": {
                    **(event.raw_meta or {}),
                    "voice_transcript": transcript,
                },
            }
        )

    async def _maybe_enrich_batch_vision(
        self, batch: SensoryBatch, ch_state: Any, now: datetime
    ) -> None:
        if self._vision is None or not self._should_run_dialogue_vision(batch, ch_state, now):
            return
        target_ev: UnifiedEvent | None = None
        target_url = ""
        for ev in reversed(batch.events):
            if str((ev.raw_meta or {}).get("vision_desc") or "").strip():
                continue
            for att in ev.attachments or []:
                att_type = str(att.get("type") or "").strip().lower()
                att_url = str(att.get("url") or att.get("file") or "").strip()
                if not att_url.startswith(("http://", "https://")):
                    continue
                if att_type == "image":
                    target_ev = ev
                    target_url = att_url
                    break
                if att_type == "mface" and not str(att.get("summary") or "").strip():
                    target_ev = ev
                    target_url = att_url
                    break
            if target_ev is not None:
                break
        if target_ev is None or not target_url:
            return

        # Non-hot, non-DM, non-@ group images are throttled to max 3 calls per 60s per channel
        latest = batch.events[-1]
        is_exempt = (
            latest.channel_type == "dm"
            or ch_state.is_in_active_thread(now)
            or any(e.is_direct_to_bot() for e in batch.events)
        )
        if not is_exempt:
            dq = self._non_hot_vision_timestamps.setdefault(target_ev.channel_id, deque())
            while dq and (now - dq[0]).total_seconds() >= 60.0:
                dq.popleft()
            if len(dq) >= 3:
                logger.info(
                    "[看图] 非热聊群聊看图限流跳过 | 频道=%s | 60s内已调用=%d",
                    target_ev.channel_id,
                    len(dq),
                )
                return
            dq.append(now)

        try:
            img_bytes = await asyncio.wait_for(self._fetch_image(target_url), timeout=10.0)
            if not img_bytes:
                return
            res = await asyncio.wait_for(
                self._vision.analyze_image(
                    img_bytes,
                    prompt="用一句简洁自然的中文描述这张图的核心画面和情绪/笑点（不超过60字）。",
                    for_sticker=False,
                ),
                timeout=20.0,
            )
            desc = str(getattr(res, "description", "") or "").strip()
            if desc:
                target_ev.raw_meta["vision_desc"] = desc
                if hasattr(self._gateway, "update_cached_message_text") and target_ev.event_id:
                    updated_summary = " ".join(
                        p for p in [target_ev.text.strip(), f"[图片画面：{desc}]"] if p
                    )
                    self._gateway.update_cached_message_text(
                        target_ev.event_id, updated_summary
                    )
                logger.info(
                    "[看图] 频道=%s | 描述=%r",
                    target_ev.channel_id,
                    desc[:80],
                )
        except Exception as exc:
            logger.warning(
                "[看图] 对话按需看图跳过/超时 | 频道=%s | err=%s",
                target_ev.channel_id,
                exc,
            )

    # --- Core Cognitive Turn ---
    async def process_channel_now(self, channel_id: str) -> str:
        """Drain pending batch for channel_id and execute full subconscious -> action cycle."""
        lock = self._channel_locks.setdefault(channel_id, asyncio.Lock())
        async with lock:
            batch = self._buffer.drain(channel_id)
            if batch is None:
                return "empty"

            now = self._clock.now()
            if self.is_channel_muted(channel_id, now):
                return "muted"
            self.state.global_state.drift_to(now, self._circadian)
            ch_state = self.state.get_channel(channel_id, now)
            ch_state.drift_to(now)

            latest = batch.events[-1]
            if hasattr(self._speaker, "_is_batch_addressed_to_bot") and self._speaker._is_batch_addressed_to_bot(batch, ch_state, now):  # noqa: SLF001
                ch_state.unanswered_chime_in = False
            await self._maybe_enrich_batch_vision(batch, ch_state, now)
            continuity_hint = self._build_sender_continuity_hint(latest, channel_id, now)
            try:
                thought, ctx = await self._subconscious.process(
                    batch, self.state, cross_channel_hint=continuity_hint
                )
            except Exception as exc:
                logger.exception("Channel %s subconscious failed: %s", channel_id, exc)
                self._publish_runtime_error(stage="subconscious", exc=exc, channel_id=channel_id)
                return "error"
            logger.info(
                "[潜意识] 频道=%s | 独白=%r | 意图=%s | 理由=%s",
                channel_id,
                thought.monologue,
                thought.intent,
                thought.reason,
            )

            self._record_sender_interaction(latest, channel_id, now)
            if getattr(thought, "cancel_commitment_ids", None):
                try:
                    await cancel_commitments_by_ids(
                        self._storage, channel_id, list(thought.cancel_commitment_ids)
                    )
                except Exception as exc:
                    logger.debug("Commitment cancel hook skipped: %s", exc)
            turn_id = f"turn-{uuid.uuid4().hex[:10]}"
            sender_label = (
                latest.sender.primary_alias
                if latest.sender is not None
                else str(latest.raw_meta.get("display_name") or latest.raw_meta.get("platform_user_id") or "")
            )
            turn_payload: dict[str, Any] = {
                "sender": sender_label,
                "input_text": latest.text,
                "monologue": thought.monologue,
                "intent": thought.intent,
                "reason": thought.reason,
                "curiosity_query": thought.curiosity_query,
                "bubbles": [],
                "interrupted": False,
                "reaction": None,
                "poke_target": None,
                "sticker_id": None,
                "voice_accent": False,
                "state_snapshot": {
                    "energy": round(self.state.global_state.energy, 1),
                    "mood": round(ch_state.mood, 2),
                    "social_battery": round(ch_state.social_battery, 1),
                    "urge": round(ch_state.urge, 1),
                },
                "feedback": None,
            }

            if thought.intent == "silent":
                self.event_bus.publish(
                    kind="turn", payload=turn_payload, channel_id=channel_id, channel_name=self.get_channel_name(channel_id), turn_id=turn_id, timestamp=now
                )
                await self._storage.save_state(self.state)
                return "silent"

            if thought.intent == "react_emoji":
                target_id = self._resolve_valid_reply_target_id(channel_id, batch, thought.reply_target_id) or latest.event_id
                emoji = thought.emoji or "128"
                ok = await self._gateway.send_reaction(channel_id, target_id, emoji)
                if ok:
                    logger.info("[轻互动] 频道=%s | 贴表情=%s -> msg=%s", channel_id, emoji, target_id)
                    turn_payload["reaction"] = {"target_id": target_id, "emoji": emoji}
                    self.event_bus.publish(
                        kind="turn", payload=turn_payload, channel_id=channel_id, channel_name=self.get_channel_name(channel_id), turn_id=turn_id, timestamp=now
                    )
                else:
                    logger.warning("[轻互动跳过] 频道=%s | 贴表情=%s -> msg=%s 未实际发出", channel_id, emoji, target_id)
                await self._storage.save_state(self.state)
                return "react_emoji"

            if thought.intent == "poke_back":
                target_uid = thought.poke_target_id or str(latest.raw_meta.get("platform_user_id", ""))
                if target_uid and self._gateway.capabilities.can_poke:
                    await self._gateway.send_poke(channel_id, target_uid)
                    logger.info("[轻互动] 频道=%s | 回戳 -> uid=%s", channel_id, target_uid)
                    turn_payload["poke_target"] = target_uid
                self.event_bus.publish(
                    kind="turn", payload=turn_payload, channel_id=channel_id, channel_name=self.get_channel_name(channel_id), turn_id=turn_id, timestamp=now
                )
                await self._storage.save_state(self.state)
                return "poke_back"

            if thought.intent == "send_sticker":
                query_tag = thought.sticker_tag or thought.monologue
                chosen_id = await self._try_send_sticker(channel_id, query_tag)
                if chosen_id is not None:
                    turn_payload["sticker_id"] = chosen_id
                    self.event_bus.publish(
                        kind="turn", payload=turn_payload, channel_id=channel_id, channel_name=self.get_channel_name(channel_id), turn_id=turn_id, timestamp=now
                    )
                    await self._storage.save_state(self.state)
                    return "send_sticker"

                # Graceful degradation: never swallow send_sticker silently on empty/miss library!
                if self._gateway.capabilities.can_react_emoji:
                    target_id = self._resolve_valid_reply_target_id(channel_id, batch, thought.reply_target_id) or latest.event_id
                    fallback_emoji = thought.emoji or _semantic_emoji_for_sticker(query_tag, thought.monologue)
                    ok = await self._gateway.send_reaction(channel_id, target_id, fallback_emoji)
                    if ok:
                        logger.info(
                            "[轻互动降级] 频道=%s | 表情包库未命中(tag=%r) -> 降级贴表情=%s -> msg=%s",
                            channel_id,
                            query_tag,
                            fallback_emoji,
                            target_id,
                        )
                        turn_payload["intent"] = "react_emoji"
                        turn_payload["degraded_from"] = "send_sticker"
                        turn_payload["reaction"] = {"target_id": target_id, "emoji": fallback_emoji}
                        self.event_bus.publish(
                            kind="turn", payload=turn_payload, channel_id=channel_id, channel_name=self.get_channel_name(channel_id), turn_id=turn_id, timestamp=now
                        )
                    else:
                        logger.warning(
                            "[轻互动降级跳过] 频道=%s | 表情包库未命中(tag=%r) -> 降级贴表情=%s -> msg=%s 未实际发出",
                            channel_id,
                            query_tag,
                            fallback_emoji,
                            target_id,
                        )
                    await self._storage.save_state(self.state)
                    return "react_emoji"

                # Gateway does not support reactions either -> degrade to brief speaker reply
                logger.info(
                    "[轻互动降级] 频道=%s | 表情包库未命中且不支持贴表情(tag=%r) -> 降级简短发言",
                    channel_id,
                    query_tag,
                )
                turn_payload["intent"] = "speak"
                turn_payload["degraded_from"] = "send_sticker"

            # intent == "speak" (or degraded from send_sticker)
            tts_mode = str(getattr(self._tts, "voice_mode", "accent_only") or "accent_only").strip().lower()
            voice_mode_active = bool(
                thought.voice_accent
                and self._tts is not None
                and tts_mode != "off"
                and self._gateway.capabilities.can_send_voice
            )
            await self._maybe_fold_group_day_events(channel_id)
            matched_thought = await self._match_stimulus_thought(channel_id, batch, now)
            stimulus_hint = (
                f"脑海里顺带冒出个之前的余韵念头（自然顺口带一句就行，不想提也可以略过）：{matched_thought.thought_text}"
                if matched_thought is not None
                else ""
            )
            web_img_query = str(getattr(thought, "image_search_query", "") or "").strip()
            web_img_sent = False
            if web_img_query and not voice_mode_active:
                web_img_sent = await self._try_send_web_image(channel_id, web_img_query, now)
            extra_parts = [p for p in [stimulus_hint] if p]
            if web_img_sent:
                turn_payload["image_search_query"] = web_img_query
                extra_parts.append(
                    f"你刚才已经顺手从网上找了张图发出去了（搜图词：{web_img_query}），顺口配一句自然口语吐槽就行，别提搜索过程"
                )
            main_ctx = await self._build_main_context(
                batch=batch,
                ch_state=ch_state,
                now=now,
                cross_channel_hint=continuity_hint,
                curiosity_notes=thought.curiosity_notes,
                extra_hint="；".join(extra_parts),
            )
            try:
                res = await self._speaker.speak(
                    batch=batch,
                    thought=thought,
                    formatted_context=main_ctx,
                    state=self.state,
                    recent_bot_bubbles=self.get_recent_bot_bubbles(now),
                    voice_mode_active=voice_mode_active,
                    defer_send=voice_mode_active,
                )
            except Exception as exc:
                logger.exception("Channel %s speaker failed: %s", channel_id, exc)
                self._publish_runtime_error(stage="main", exc=exc, channel_id=channel_id)
                return "error"

            voice_sent = False
            if voice_mode_active and res.planned_bubbles:
                candidate = assemble_voice_text(res.planned_bubbles, max_chars=VOICE_SAFETY_MAX_CHARS)
                speech_rate = 0
                if self.state.global_state.energy < 35.0:
                    speech_rate = -8
                elif ch_state.mood > 0.45 or ch_state.urge > 60.0:
                    speech_rate = 6
                if candidate:
                    voice_sent = await self._try_send_voice_accent(
                        channel_id,
                        candidate,
                        tone=getattr(thought, "voice_tone", ""),
                        speech_rate=speech_rate,
                    )
                if voice_sent:
                    # Voice succeeded -> do NOT send duplicate text bubble
                    res.sent_bubbles = [candidate]
                    res.feedback_record = await self._speaker.commit_utterance(
                        batch=batch,
                        thought=thought,
                        state=self.state,
                        sent_bubbles=res.sent_bubbles,
                        meme_ids=res.used_meme_ids,
                    )
                else:
                    # Voice failed or sanitized empty -> split long voice script into short chat bubbles
                    fallback_bubbles = split_long_bubbles_for_text_fallback(
                        res.planned_bubbles, max_bubble_chars=80
                    )
                    sent, interrupted, dropped, fb = await self._speaker.deliver_text_bubbles(
                        batch=batch,
                        thought=thought,
                        state=self.state,
                        bubbles=fallback_bubbles or res.planned_bubbles,
                        meme_ids=res.used_meme_ids,
                    )
                    res.sent_bubbles = sent
                    res.interrupted = interrupted
                    res.dropped_by_barge_in = dropped
                    res.feedback_record = fb
                    res.send_error = getattr(self._speaker, "last_send_error", "")

            send_err = (getattr(res, "send_error", "") or "").strip()
            if send_err and self._is_mute_send_error(send_err):
                self._apply_short_mute_fallback(
                    channel_id,
                    self._clock.now(),
                    seconds=600,
                    reason=send_err[:120],
                )
                logger.warning(
                    "[发送受阻/疑似禁言] 频道=%s | 已启用10分钟静默兜底 | 错误=%s",
                    channel_id,
                    send_err[:180],
                )

            if not res.sent_bubbles:
                dropped_cnt = int(getattr(res.filter_report, "dropped_bubbles", 0) or 0) if res.filter_report is not None else 0
                if send_err:
                    if self._is_mute_send_error(send_err):
                        cancel_reason = f"send_blocked_muted({send_err[:120]})"
                    else:
                        cancel_reason = f"send_failed({send_err[:120]})"
                        logger.warning(
                            "[发送失败] 频道=%s | 规划气泡=%d | 错误=%s",
                            channel_id,
                            len(res.planned_bubbles),
                            send_err[:180],
                        )
                elif res.interrupted:
                    cancel_reason = "barge_in(被新消息打断)"
                    logger.info(
                        "[发言取消] 频道=%s | 原因=%s | 规划气泡=%d | 打断丢弃=%d",
                        channel_id,
                        cancel_reason,
                        len(res.planned_bubbles),
                        len(res.dropped_by_barge_in),
                    )
                elif dropped_cnt > 0:
                    cancel_reason = f"post_filter(过滤丢弃={dropped_cnt})"
                    logger.info(
                        "[发言取消] 频道=%s | 原因=%s | 规划气泡=%d | raw_tail=%r",
                        channel_id,
                        cancel_reason,
                        len(res.planned_bubbles),
                        res.raw_text[-120:],
                    )
                else:
                    cancel_reason = "empty_model_output(模型空输出或截断)"
                    logger.warning(
                        "[发言取消][发言截断/空响应] 频道=%s | 原因=%s | 意图=%s | raw_tail=%r",
                        channel_id,
                        cancel_reason,
                        turn_payload["intent"],
                        res.raw_text[-200:],
                    )
            else:
                logger.info(
                    "[发言] 频道=%s | 语音=%s | 气泡=%s | 打断=%s",
                    channel_id,
                    voice_sent,
                    res.sent_bubbles,
                    res.interrupted,
                )
                if latest.sender is None:
                    await self._maybe_auto_create_identity(latest, self._clock.now(), two_way=True)

            if res.sent_bubbles:
                sent_now = self._clock.now()
                self.record_bot_bubbles(res.sent_bubbles, sent_now)
                self._record_bot_day_event(channel_id, res.sent_bubbles, sent_now)
                if self._router is not None and latest.sender is not None:
                    try:
                        await maybe_extract_and_save_commitment(
                            router=self._router,
                            storage=self._storage,
                            clock=self._clock,
                            event=latest,
                            bot_bubbles=list(res.sent_bubbles),
                            commitment_candidate=bool(getattr(thought, "commitment_candidate", False)),
                            recent_history=list(batch.recent_history[-6:]),
                            persona_name=str(getattr(self._subconscious, "_persona_name", "小呆呆") or "小呆呆"),
                        )
                    except Exception as exc:
                        logger.debug("Commitment extraction hook skipped: %s", exc)
                if matched_thought is not None:
                    matched_thought.used_at = sent_now
                    await self._storage.add_lingering_thought(matched_thought)
                    logger.info(
                        "[余韵触发] 频道=%s | 念头=%s | 已标记 used_at",
                        channel_id,
                        matched_thought.thought_id,
                    )
            turn_payload["bubbles"] = list(res.sent_bubbles)
            turn_payload["interrupted"] = bool(res.interrupted)
            turn_payload["voice_accent"] = voice_sent
            turn_payload["state_snapshot"] = {
                "energy": round(self.state.global_state.energy, 1),
                "mood": round(ch_state.mood, 2),
                "social_battery": round(ch_state.social_battery, 1),
                "urge": round(ch_state.urge, 1),
            }
            self.event_bus.publish(
                kind="turn", payload=turn_payload, channel_id=channel_id, channel_name=self.get_channel_name(channel_id), turn_id=turn_id, timestamp=self._clock.now()
            )

            if res.feedback_record is not None:
                self._schedule_feedback(res.feedback_record, turn_id=turn_id)

            await self._storage.save_state(self.state)
            return "speak"

    def _resolve_valid_reply_target_id(
        self, channel_id: str, batch: SensoryBatch, raw_target_id: str
    ) -> str:
        """Validate reply_target_id against real inbound event_ids; fallback to latest real inbound event."""
        valid_ids: set[str] = set()
        for ev in (*batch.recent_history, *batch.events, *self._day_events.get(channel_id, ())):
            eid = str(ev.event_id or "").strip()
            if eid and not eid.startswith("bot-"):
                valid_ids.add(eid)
        candidate = str(raw_target_id or "").strip()
        if candidate and candidate in valid_ids:
            return candidate
        for pool in (batch.events, batch.recent_history, list(self._day_events.get(channel_id, ()))):
            for ev in reversed(pool):
                eid = str(ev.event_id or "").strip()
                if eid and not eid.startswith("bot-"):
                    if candidate:
                        logger.debug(
                            "[reply_target_id纠偏] 频道=%s | 无效id=%r -> 回退最新入站id=%s",
                            channel_id,
                            candidate,
                            eid,
                        )
                    return eid
        return ""

    async def _try_send_web_image(
        self, channel_id: str, query: str, now: datetime
    ) -> bool:
        """Search and send one validated web image (sub_type=0) with anti-loop & dedup guards."""
        clean_q = str(query or "").strip()
        if not clean_q or not hasattr(self._gateway, "send_image_bytes"):
            return False

        # Anti-loop guard: max 3 web images per channel within 5 minutes
        sent_q = self._web_image_sent_times.setdefault(channel_id, deque(maxlen=16))
        while sent_q and (now - sent_q[0]).total_seconds() > 300.0:
            sent_q.popleft()
        if len(sent_q) >= 3:
            logger.info("[网图防刷屏] 频道=%s | 5分钟内已发%d张，跳过本次搜图", channel_id, len(sent_q))
            return False

        # 10-minute dedup window for identical URL or sha256 hash
        seen_q = self._web_image_seen_keys.setdefault(channel_id, deque(maxlen=64))
        while seen_q and (now - seen_q[0][0]).total_seconds() > 600.0:
            seen_q.popleft()
        seen_keys = {k for _, k in seen_q}

        web_client = getattr(self._world_sense, "_web", None) if self._world_sense is not None else None
        if web_client is None or not hasattr(web_client, "search_web_images"):
            from echosea.infra.web_client import LiveWebSense

            web_client = LiveWebSense()

        from echosea.infra.web_client import download_valid_web_image

        try:
            candidates = await asyncio.to_thread(web_client.search_web_images, clean_q, 5)
        except Exception as exc:
            logger.debug("[搜图失败] query=%r | err=%s", clean_q, exc)
            return False

        for url in candidates:
            if url in seen_keys:
                continue
            dl = await asyncio.to_thread(download_valid_web_image, url)
            if dl is None:
                continue
            img_bytes, sha = dl
            if sha in seen_keys:
                continue
            try:
                await self._gateway.send_image_bytes(channel_id, img_bytes, sub_type=0)
            except Exception as exc:
                logger.warning("[网图发送失败] channel=%s | err=%s", channel_id, exc)
                return False
            sent_q.append(now)
            seen_q.append((now, url))
            seen_q.append((now, sha))
            self._record_bot_day_event(
                channel_id, [f"[我顺手网上找了张图发出去：{clean_q}]"], now
            )
            logger.info("[网图发送] 频道=%s | query=%r | bytes=%d", channel_id, clean_q, len(img_bytes))
            return True
        return False

    async def _try_send_sticker(self, channel_id: str, query_tag: str) -> str | None:
        if self._sticker_repo is None or not self._gateway.capabilities.can_send_sticker:
            return None
        matches = self._sticker_repo.find_by_emotion(query_tag)
        if not matches:
            return None
        chosen = matches[0]
        sent_id = await self._gateway.send_sticker(channel_id, chosen.local_path)
        if not sent_id:
            return None
        chosen.last_used_at = self._clock.now()
        logger.info("[轻互动] 频道=%s | 甩表情包=%s (%s)", channel_id, chosen.sticker_id, chosen.emotion_tags)
        return chosen.sticker_id

    async def _try_send_voice_accent(
        self,
        channel_id: str,
        text: str,
        *,
        tone: str = "",
        speech_rate: int = 0,
    ) -> bool:
        if self._tts is None or not hasattr(self._gateway, "send_voice"):
            return False
        tts_mode = str(getattr(self._tts, "voice_mode", "accent_only") or "accent_only").strip().lower()
        if tts_mode == "off":
            return False
        cleaned = assemble_voice_text([text], max_chars=VOICE_SAFETY_MAX_CHARS)
        if not cleaned:
            return False
        try:
            sig = inspect.signature(self._tts.synthesize)
            kwargs: dict[str, Any] = {}
            if "tone" in sig.parameters:
                kwargs["tone"] = tone
            if "speech_rate" in sig.parameters:
                kwargs["speech_rate"] = speech_rate
            tts_res = await self._tts.synthesize(cleaned, **kwargs)
            if tts_res.audio_bytes:
                await self._gateway.send_voice(channel_id, tts_res.audio_bytes)
                logger.info(
                    "[语音点缀] 频道=%s | 字数=%d | 语速=%d | 语气=%r",
                    channel_id,
                    tts_res.char_count,
                    speech_rate,
                    tone[:24] if tone else "",
                )
                return True
        except Exception as exc:
            logger.warning("Voice accent synthesis/send failed: %s", exc)
        return False

    def _schedule_feedback(
        self,
        record: UtteranceFeedback,
        *,
        turn_id: str | None = None,
        is_proactive: bool = False,
    ) -> None:
        target_turn_id = turn_id or record.utterance_id

        async def _eval_later() -> None:
            try:
                if self._feedback_delay > 0:
                    await asyncio.sleep(self._feedback_delay)
                history = self._buffer.recent_history(record.channel_id)
                follow_ups = [
                    ev
                    for ev in history
                    if ev.timestamp > record.created_at
                    and (ev.sender is None or ev.sender.canonical_id != "bot-daidai")
                ]
                evaluated = await self._feedback.evaluate(
                    utterance=record,
                    follow_up_events=follow_ups,
                    state=self.state,
                )
                logger.info(
                    "[反馈复盘] 频道=%s | 归因=%s | 反思=%s",
                    record.channel_id,
                    evaluated.outcome.value,
                    evaluated.lesson_note or "无",
                )
                if is_proactive and (
                    not follow_ups or evaluated.outcome == FeedbackOutcome.COLD_IGNORED
                ):
                    now_fb = self._clock.now()
                    until = now_fb + timedelta(hours=self._proactive_cold_cooldown_hours)
                    until = self._set_proactive_cooldown(record.channel_id, until, now_fb)
                    logger.info(
                        "[主动冒泡退潮] 频道=%s 无人回应 -> 进入 %.1fh 冷场冷却 (至 %s)",
                        record.channel_id,
                        self._proactive_cold_cooldown_hours,
                        until.strftime("%Y-%m-%d %H:%M"),
                    )

                self.event_bus.attach_feedback(
                    target_turn_id,
                    {
                        "utterance_id": record.utterance_id,
                        "outcome": evaluated.outcome.value,
                        "delta_battery": round(evaluated.delta_battery, 2),
                        "lesson_note": evaluated.lesson_note,
                    },
                    channel_id=record.channel_id,
                    channel_name=self.get_channel_name(record.channel_id),
                    timestamp=self._clock.now(),
                )
                await self._storage.save_state(self.state)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("Feedback observer failed for %s: %s", record.utterance_id, exc)

        self._spawn(_eval_later())

    # --- Restrained Proactive Bubble (with Cold-Room Cooldown) ---
    async def run_due_commitments_now(
        self, *, post_wake_delay_seconds: float | None = None
    ) -> list[dict[str, Any]]:
        """Run one pass of single-shot personal commitment expiry & execution."""
        if self._router is None:
            return []
        prompts = getattr(self._speaker, "_prompts", None)
        if prompts is None:
            return []
        persona_name = str(getattr(self._subconscious, "_persona_name", "小呆呆") or "小呆呆")
        results = await execute_due_commitments(
            router=self._router,
            storage=self._storage,
            gateway=self._gateway,
            clock=self._clock,
            prompts=prompts,
            state=self.state,
            persona_name=persona_name,
            last_woken_at=self._last_woken_at,
            post_wake_delay_seconds=post_wake_delay_seconds,
            is_channel_muted=self.is_channel_muted,
        )
        now = self._clock.now()
        for item in results:
            if item.get("status") in {"done", "rescheduled"} and item.get("bubble"):
                bubble_text = str(item["bubble"])
                ch_id = str(item["channel_id"])
                self.record_bot_bubbles([bubble_text], now)
                self._record_bot_day_event(ch_id, [bubble_text], now)
        return results

    async def _commitment_loop(self) -> None:
        """60s background check for personal commitments, independent of proactive_bubble_enabled."""
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._commitment_check_interval
                )
                break
            except asyncio.TimeoutError:
                pass
            try:
                await self.run_due_commitments_now()
            except Exception as exc:
                logger.warning("Commitment loop error: %s", exc)

    async def _proactive_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._proactive_interval)
                return
            except asyncio.TimeoutError:
                if not self.proactive_bubble_enabled:
                    continue
                for cid in list(self.state.channels.keys()):
                    try:
                        await self.maybe_proactive_bubble(cid)
                    except Exception as exc:
                        logger.warning("Proactive bubble check failed for %s: %s", cid, exc)

    async def maybe_proactive_bubble(self, channel_id: str) -> bool:
        """Restrained proactive bubble: awake + high energy + idle + personal thought/related world item only."""
        if not self.proactive_bubble_enabled:
            return False

        now = self._clock.now()
        if self.is_channel_muted(channel_id, now):
            return False
        self.state.global_state.drift_to(now, self._circadian)
        if self._circadian.is_sleep_window(now.hour):
            return False
        if self.state.global_state.energy < self._proactive_min_energy:
            return False

        if channel_id in self._proactive_awaiting_human:
            return False

        cooldown_until = self._proactive_cooldown_until.get(channel_id)
        if cooldown_until is not None and now < cooldown_until:
            return False

        existing_ch = self.state.channels.get(channel_id)
        recent = self._buffer.recent_history(channel_id)
        if recent:
            last_ts = recent[-1].timestamp
        elif channel_id in self._last_channel_activity:
            last_ts = self._last_channel_activity[channel_id]
        elif existing_ch is not None:
            last_ts = self._last_channel_activity.setdefault(channel_id, existing_ch.last_updated_at)
        else:
            last_ts = now
        ch_state = self.state.get_channel(channel_id, now)
        if ch_state.social_battery < self._proactive_min_battery:
            return False
        if ch_state.is_in_active_thread(now):
            return False

        # Ensure channel has been quiet long enough so we never butt into active chatter
        if (now - last_ts).total_seconds() < self._proactive_min_idle_minutes * 60.0:
            return False

        # Strictly select personal lingering thought OR acquaintance-linked world item (never generic news)
        cue_id = ""
        cue_kind = ""
        cue_text = ""
        cue_source = ""
        cue_context = ""

        chosen_thought_id = ""
        thoughts = await self._storage.list_active_thoughts(channel_id, now)
        unused_thoughts = []
        for t in thoughts:
            if not await self._is_proactive_cue_used(t.thought_id):
                unused_thoughts.append(t)
        if unused_thoughts:
            chosen = unused_thoughts[0]
            cue_id = chosen.thought_id
            chosen_thought_id = chosen.thought_id
            chosen.used_at = now
            cue_kind = "余韵牵挂"
            cue_text = chosen.thought_text
            cue_source = chosen.evidence_excerpt
            cue_context = (
                f"[主动起念背景（自然随口聊一句即可，绝不打卡腔或硬提“突然想起”）]\n"
                f"- 牵挂：{chosen.thought_text}\n- 原话背景：{chosen.evidence_excerpt}"
            )
        else:
            world_items = await self._storage.list_valid_world_context(now, limit=6)
            linked = []
            for w in world_items:
                if w.related_aliases and not await self._is_proactive_cue_used(w.item_id):
                    linked.append(w)
            if linked:
                w = linked[0]
                cue_id = w.item_id
                cue_kind = "熟人相关见闻"
                cue_text = f"{w.topic}（{w.subjective_take}）"
                cue_source = f"相关熟人：{', '.join(w.related_aliases)}"
                cue_context = (
                    f"[主动起念背景（顺口分享或轻吐槽一句，绝不播报新闻）]\n"
                    f"- 相关熟人：{', '.join(w.related_aliases)}\n"
                    f"- 话题：{w.topic}\n- 个人看法：{w.subjective_take}"
                )

        if not cue_id:
            return False

        lock = self._channel_locks.setdefault(channel_id, asyncio.Lock())
        async with lock:
            if chosen_thought_id and hasattr(self._storage, "mark_thought_used"):
                await self._storage.mark_thought_used(chosen_thought_id, now)
            await self._mark_proactive_cue_used(cue_id)

            # Subconscious intuition gate: decide whether speaking now feels natural or forced
            if hasattr(self._subconscious, "evaluate_proactive_cue"):
                should_speak, monologue = await self._subconscious.evaluate_proactive_cue(
                    channel_id=channel_id,
                    cue_kind=cue_kind,
                    cue_text=cue_text,
                    cue_source=cue_source,
                    recent_history=list(recent[-6:]),
                    now=now,
                )
            else:
                should_speak, monologue = True, cue_text

            if not should_speak:
                logger.info(
                    "[主动冒泡潜意识放弃] 频道=%s | 候选=%s | 已消费跳过不打扰",
                    channel_id,
                    cue_id,
                )
                return False

            ch_type = "dm" if channel_id.startswith(("dm:", "private:")) else "group"
            synthetic = UnifiedEvent(
                event_id=f"proactive-{uuid.uuid4().hex[:8]}",
                event_type=EventType.MESSAGE,
                platform=getattr(self._gateway, "platform_name", "snowluma"),
                channel_id=channel_id,
                channel_type=ch_type,  # type: ignore[arg-type]
                timestamp=now,
                text="",
            )
            batch = SensoryBatch(
                channel_id=channel_id,
                events=[synthetic],
                recent_history=list(recent[-8:]),
                epoch=self._buffer.current_epoch(channel_id),
            )
            thought = SubconsciousThought(
                monologue=monologue,
                intent="speak",
                reason="proactive_bubble",
            )
            res = await self._speaker.speak(
                batch=batch,
                thought=thought,
                formatted_context=cue_context,
                state=self.state,
                recent_bot_bubbles=self.get_recent_bot_bubbles(now),
            )
            if res.sent_bubbles:
                sent_now = self._clock.now()
                self.record_bot_bubbles(res.sent_bubbles, sent_now)
                self._record_bot_day_event(channel_id, res.sent_bubbles, sent_now)
                self._set_proactive_cooldown(
                    channel_id, sent_now + timedelta(hours=2), sent_now
                )
                self._mark_proactive_awaiting_human(channel_id)
            if not res.sent_bubbles and not res.interrupted:
                logger.warning(
                    "[主动冒泡截断/空响应] 频道=%s | raw_tail=%r",
                    channel_id,
                    res.raw_text[-200:],
                )
                return False

            turn_id = f"turn-{uuid.uuid4().hex[:10]}"
            logger.info("[主动冒泡] 频道=%s | 气泡=%s", channel_id, res.sent_bubbles)
            self.event_bus.publish(
                kind="turn",
                channel_id=channel_id,
                channel_name=self.get_channel_name(channel_id),
                turn_id=turn_id,
                timestamp=self._clock.now(),
                payload={
                    "sender": "主动冒泡",
                    "input_text": "",
                    "monologue": monologue,
                    "intent": "speak",
                    "reason": "proactive_bubble",
                    "bubbles": list(res.sent_bubbles),
                    "interrupted": bool(res.interrupted),
                    "proactive": True,
                    "feedback": None,
                },
            )
            if res.feedback_record is not None:
                self._schedule_feedback(res.feedback_record, turn_id=turn_id, is_proactive=True)
            await self._storage.save_state(self.state)
            return True

    # --- Circadian True Sleep, Wake-Up Catch-Up & Elastic Nap ---
    def _has_active_hot_thread(self, now: datetime) -> datetime | None:
        """Return the latest active_thread_until across all channels if any is still hot."""
        latest_until: datetime | None = None
        for ch in self.state.channels.values():
            if ch.is_in_active_thread(now) and ch.active_thread_until is not None:
                if latest_until is None or ch.active_thread_until > latest_until:
                    latest_until = ch.active_thread_until
        return latest_until

    def _is_acquaintance_strong_wakeup(self, event: UnifiedEvent) -> bool:
        """Profiled acquaintance explicitly @ing or DMing breaks sleep for a brief sleepy reply.
        Unprofiled strangers (sender is None) NEVER wake the bot during sleep.
        """
        if event.sender is None:
            return False
        is_dm = event.channel_type == "dm" or event.channel_id.startswith(("dm:", "private:"))
        if is_dm:
            return True
        return event.is_direct_to_bot()

    def _is_resting_at(self, now: datetime) -> bool:
        """Return True if the bot is currently in true night sleep or an active elastic nap."""
        gs = self.state.global_state
        today = now.date().isoformat()
        if gs.sleep_state == "napping":
            if gs.nap_until is not None and now < gs.nap_until:
                return True
            return False
        if self._circadian.is_sleep_time(now, wake_jitter_minutes=gs.wake_jitter_minutes):
            if gs.sleep_state != "sleeping" and gs.wake_date != today:
                # Defer entering sleep while any channel is still in an active hot thread
                hot_until = self._has_active_hot_thread(now)
                if hot_until is not None:
                    gs.sleep_defer_until = hot_until + timedelta(minutes=12)
                    return False
                if gs.sleep_defer_until is not None and now < gs.sleep_defer_until:
                    return False
                gs.sleep_defer_until = None
                gs.sleep_state = "sleeping"
            return gs.sleep_state == "sleeping"
        return False

    def _is_emergency_wakeup(self, event: UnifiedEvent, now: datetime) -> bool:
        """High-bar emergency wakeup during sleep/nap:
        1) High-intimacy DM (>=0.75) sending >= 3 messages within 2 minutes; OR
        2) Clear emergency / strong distress keywords in DM or from an acquaintance (intimacy >= 0.4).
        """
        is_dm = event.channel_type == "dm" or event.channel_id.startswith(("dm:", "private:"))
        intimacy = event.sender.intimacy if event.sender is not None else 0.0

        if is_dm and intimacy >= 0.75:
            dq = self._recent_dm_pings.setdefault(event.channel_id, deque(maxlen=10))
            dq.append(now)
            cutoff = now - timedelta(seconds=120)
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= 3:
                return True

        if is_dm or intimacy >= 0.4:
            text = (event.text or "").strip()
            if any(kw in text for kw in _EMERGENCY_WAKEUP_KEYWORDS):
                return True

        return False

    async def _load_sleep_unread(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_all_sleep_unread"):
            return
        try:
            saved = await self._redis_cache.load_all_sleep_unread()
            for cid, evs in saved.items():
                if evs:
                    self._sleep_unread[cid] = list(evs)
            if saved:
                logger.info(
                    "Restored %d channel(s) of sleep_unread from Redis (%d total events)",
                    len(saved),
                    sum(len(v) for v in saved.values()),
                )
        except Exception as exc:
            logger.debug("Failed to load sleep_unread from Redis: %s", exc)

    async def _persist_sleep_unread(self, channel_id: str, event: UnifiedEvent) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "append_sleep_unread"):
            return
        try:
            await self._redis_cache.append_sleep_unread(channel_id, event)
        except Exception as exc:
            logger.debug("Failed to persist sleep_unread to Redis: %s", exc)

    async def _clear_persisted_sleep_unread(self, channel_id: str) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "clear_sleep_unread"):
            return
        try:
            await self._redis_cache.clear_sleep_unread(channel_id)
        except Exception as exc:
            logger.debug("Failed to clear sleep_unread in Redis: %s", exc)

    async def _process_unread_catchup(
        self, now: datetime, *, reason: str
    ) -> list[str]:
        """Process buffered sleep/nap unread messages once on wakeup.

        - DM unread -> merged into 1 natural catch-up reply.
        - Group unread with explicit @ or bot name mention -> merged into 1 natural reply.
        - Unrelated overnight/nap group chatter -> kept in day_events ONLY, NEVER necroposted.
        """
        if not self._sleep_unread:
            return []
        pending = list(self._sleep_unread.items())
        self._sleep_unread.clear()

        self_aliases = list(getattr(self._subconscious, "_self_aliases", ["小呆呆", "呆呆"]) or [])
        replied_channels: list[str] = []

        for cid, events in pending:
            await self._clear_persisted_sleep_unread(cid)
            if not events:
                continue

            is_dm = cid.startswith(("dm:", "private:"))
            if not is_dm:
                has_direct = any(ev.is_direct_to_bot() for ev in events)
                has_alias = bool(detect_self_alias_hits(events, self_aliases))
                if not (has_direct or has_alias):
                    logger.info(
                        "[醒后略过无关群聊] 频道=%s | 保留 %d 条进日内上下文，不挖坟回复",
                        cid,
                        len(events),
                    )
                    continue

            lock = self._channel_locks.setdefault(cid, asyncio.Lock())
            async with lock:
                ch_state = self.state.get_channel(cid, now)
                ch_state.drift_to(now)
                day_evs = list(self._day_events.get(cid, ()))
                batch = SensoryBatch(
                    channel_id=cid,
                    events=events[-5:],
                    recent_history=day_evs[-20:] if day_evs else list(events[-20:]),
                    epoch=self._buffer.current_epoch(cid),
                )
                if reason == "nap_wake":
                    extra_hint = (
                        f"你刚午睡醒还有点懵，看到午休期间积压了 {len(events)} 条找你的未读消息，"
                        "请把它们自然合并成 1 次简短回复，绝对不要逐条回复或像客服补单。"
                    )
                    monologue = f"刚午睡醒有点懵，看到刚才有 {len(events)} 条未读消息，合并顺口回一下。"
                else:
                    extra_hint = (
                        f"你刚睡醒看到睡眠期间积压了 {len(events)} 条找你的未读消息，"
                        "请自然合并成 1 次回复顺带接一下，绝对不要逐条回复或像客服补单。"
                    )
                    monologue = f"刚睡醒看到昨晚/今早积压的 {len(events)} 条未读，合并自然回一句。"

                main_ctx = await self._build_main_context(
                    batch=batch,
                    ch_state=ch_state,
                    now=now,
                    extra_hint=extra_hint,
                )
                thought = SubconsciousThought(
                    monologue=monologue,
                    intent="speak",
                    reason=f"{reason}_catchup",
                )
                try:
                    res = await self._speaker.speak(
                        batch=batch,
                        thought=thought,
                        formatted_context=main_ctx,
                        state=self.state,
                        recent_bot_bubbles=self.get_recent_bot_bubbles(now),
                    )
                except Exception as exc:
                    logger.warning("Wake-up catch-up speaker failed for %s: %s", cid, exc)
                    continue

                if res.sent_bubbles:
                    sent_now = self._clock.now()
                    self.record_bot_bubbles(res.sent_bubbles, sent_now)
                    self._record_bot_day_event(cid, res.sent_bubbles, sent_now)
                    replied_channels.append(cid)
                    turn_id = f"turn-{uuid.uuid4().hex[:10]}"
                    logger.info(
                        "[醒后未读合并回复] 频道=%s | 场景=%s | 未读=%d | 气泡=%s",
                        cid,
                        reason,
                        len(events),
                        res.sent_bubbles,
                    )
                    self.event_bus.publish(
                        kind="turn",
                        channel_id=cid,
                        channel_name=self.get_channel_name(cid),
                        turn_id=turn_id,
                        timestamp=sent_now,
                        payload={
                            "sender": "醒后未读回复",
                            "input_text": events[-1].text,
                            "monologue": monologue,
                            "intent": "speak",
                            "reason": f"{reason}_catchup",
                            "bubbles": list(res.sent_bubbles),
                            "interrupted": bool(res.interrupted),
                            "feedback": None,
                        },
                    )
                    if res.feedback_record is not None:
                        self._schedule_feedback(res.feedback_record, turn_id=turn_id)

        return replied_channels

    async def tick_circadian(
        self,
        *,
        force_wake_jitter: int | None = None,
        force_nap_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Advance circadian state machine: night sleep, morning wake catch-up, and elastic nap."""
        now = self._clock.now()
        today = now.date().isoformat()
        gs = self.state.global_state
        gs.drift_to(now, self._circadian)
        for ch in self.state.channels.values():
            ch.drift_to(now)

        action = "steady"
        caught_up: list[str] = []
        folded_channels: list[str] = []

        # 1. Night sleep window (default 02:30 ~ 07:00 + 5~15m jitter) with hot-thread deferral
        if self._circadian.is_sleep_time(now, wake_jitter_minutes=gs.wake_jitter_minutes):
            if gs.sleep_state != "sleeping" and gs.wake_date != today:
                hot_until = self._has_active_hot_thread(now)
                if hot_until is not None:
                    gs.sleep_defer_until = hot_until + timedelta(minutes=12)
                    action = "defer_sleep"
                    logger.info(
                        "[生物钟] 仍有热聊频道，顺延入睡至 %s",
                        gs.sleep_defer_until.strftime("%H:%M"),
                    )
                elif gs.sleep_defer_until is not None and now < gs.sleep_defer_until:
                    action = "defer_sleep"
                else:
                    gs.sleep_defer_until = None
                    gs.wake_jitter_minutes = (
                        int(force_wake_jitter)
                        if force_wake_jitter is not None
                        else random.randint(5, 15)
                    )
                    gs.sleep_state = "sleeping"
                    gs.nap_until = None
                    action = "enter_sleep"
                    logger.info(
                        "[生物钟] 进入深夜真休眠 | 起床抖动=+%d分钟",
                        gs.wake_jitter_minutes,
                    )

        # 2. Morning wake-up transition (left sleep window)
        elif gs.sleep_state == "sleeping":
            gs.sleep_state = "awake"
            gs.wake_date = today
            self._last_woken_at = now
            action = "morning_wake"
            logger.info("[生物钟] 早晨自然醒来 | 开始扫描隔夜未读")
            caught_up = await self._process_unread_catchup(now, reason="morning_wake")

        # 3. Elastic nap wake-up transition
        elif gs.sleep_state == "napping" and gs.nap_until is not None and now >= gs.nap_until:
            gs.sleep_state = "awake"
            gs.nap_until = None
            self._last_woken_at = now
            gs.just_woke_from_nap_until = now + timedelta(minutes=15)
            gs.energy = min(100.0, gs.energy + 18.0)
            action = "nap_wake"
            logger.info("[生物钟] 午睡醒来（刚午睡醒有点懵）| 开始处理午休未读")
            caught_up = await self._process_unread_catchup(now, reason="nap_wake")

        # 4. Elastic nap entry (12:30 ~ 14:30 if tired / late-night / low channel battery)
        elif (
            gs.sleep_state == "awake"
            and self._circadian.is_nap_window(now)
            and gs.nap_date != today
        ):
            had_late_night = gs.had_late_night_today(now)
            low_energy = gs.energy < 55.0
            low_battery = any(ch.social_battery < 55.0 for ch in self.state.channels.values())
            if had_late_night or low_energy or low_battery:
                nap_mins = (
                    int(force_nap_minutes)
                    if force_nap_minutes is not None
                    else random.randint(30, 60)
                )
                gs.sleep_state = "napping"
                gs.nap_date = today
                gs.nap_until = now + timedelta(minutes=nap_mins)
                action = "enter_nap"
                logger.info(
                    "[生物钟] 触发弹性午睡 %d 分钟（熬夜=%s | 精力=%.0f | 低电量频道=%s）",
                    nap_mins,
                    had_late_night,
                    gs.energy,
                    low_battery,
                )
                # Lightweight micro-fold for long morning group logs
                for cid in list(self._day_events.keys()):
                    if await self._maybe_fold_group_day_events(cid, force_half=True):
                        folded_channels.append(cid)

        await self._storage.save_state(self.state)
        return {
            "sleep_state": gs.sleep_state,
            "action": action,
            "caught_up_channels": caught_up,
            "folded_channels": folded_channels,
        }

    # --- Background Life Loops ---
    async def _circadian_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
                return
            except asyncio.TimeoutError:
                await self.tick_circadian()

    async def _world_sense_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._surf_interval)
                return
            except asyncio.TimeoutError:
                if self._world_sense is None or not self._surf_feeds:
                    continue
                await self.trigger_surf()

    async def trigger_surf(self, channel_id: str | None = None) -> list[WorldContextItem]:
        """Trigger one idle surf cycle on demand (used by both background loop and Console API)."""
        if self._world_sense is None:
            return []
        target_ch = channel_id or next(iter(self.state.channels.keys()), "group:default")
        sources = list(self._surf_feeds.keys()) or ["default"]
        try:
            items = await self._world_sense.idle_surf(
                channel_id=target_ch,
                global_state=self.state.global_state,
                sources=sources,
            )
            if items:
                logger.info("[空闲冲浪] 消化新见闻 %d 条: %s", len(items), [i.topic for i in items])
            self.event_bus.publish(
                kind="surf",
                channel_id=target_ch,
                channel_name=self.get_channel_name(target_ch),
                payload={
                    "count": len(items),
                    "topics": [i.topic for i in items],
                    "sources": sources,
                },
                timestamp=self._clock.now(),
            )
            return items
        except Exception as exc:
            logger.warning("Idle surf error: %s", exc)
            self._publish_runtime_error(stage="surf", exc=exc, channel_id=target_ch)
            return []

    def _record_bot_day_event(
        self, channel_id: str, bubbles: list[str], now: datetime
    ) -> None:
        joined = " / ".join(b.strip() for b in bubbles if b and b.strip())
        if not joined:
            return
        ch_type = "dm" if channel_id.startswith(("dm:", "private:")) else "group"
        bot_ev = UnifiedEvent(
            event_id=f"bot-{uuid.uuid4().hex[:8]}",
            event_type=EventType.MESSAGE,
            platform=getattr(self._gateway, "platform_name", "snowluma"),
            channel_id=channel_id,
            channel_type=ch_type,  # type: ignore[arg-type]
            timestamp=now,
            sender=BOT_SNAPSHOT,
            text=joined,
        )
        self._day_events.setdefault(channel_id, deque(maxlen=500)).append(bot_ev)
        self._spawn(self._persist_day_event(channel_id, bot_ev))

    async def _match_stimulus_thought(
        self, channel_id: str, batch: SensoryBatch, now: datetime
    ) -> Any | None:
        """Find an unexpired lingering thought triggered by keywords or speaker alias in the current batch."""
        thoughts = await self._storage.list_active_thoughts(channel_id, now)
        if not thoughts:
            return None
        haystack_parts = [ev.text or "" for ev in batch.events]
        for ev in batch.events:
            if ev.sender is not None:
                haystack_parts.append(ev.sender.primary_alias)
                haystack_parts.extend(ev.sender.known_aliases)
        haystack = " ".join(haystack_parts).lower()
        if not haystack.strip():
            return None

        token_re = re.compile(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{3,}", re.IGNORECASE)
        stop = {"今天", "明天", "昨天", "那个", "这个", "觉得", "一下", "什么", "怎么", "哈哈", "小呆呆"}
        for th in thoughts:
            if not th.is_active(now):
                continue
            source_text = f"{th.thought_text} {th.evidence_excerpt}"
            tokens = [t.lower() for t in token_re.findall(source_text) if t.lower() not in stop]
            if any(tok in haystack for tok in tokens):
                return th
        return None

    async def _build_main_context(
        self,
        *,
        batch: SensoryBatch,
        ch_state: Any,
        now: datetime,
        cross_channel_hint: str = "",
        curiosity_notes: str = "",
        extra_hint: str = "",
    ) -> str:
        lessons = await self._storage.list_recent_lessons(batch.channel_id, limit=4)
        memes = await self._storage.list_active_memes(batch.channel_id, min_vitality=10.0)
        world_items = await self._storage.list_valid_world_context(now, limit=6)
        episodes = await self._storage.list_recent_episodes(batch.channel_id, limit=5)

        day_evs = list(self._day_events.get(batch.channel_id, ()))
        if not day_evs:
            day_evs = list(batch.recent_history)
        day_sum = self._day_summaries.get(batch.channel_id, "")
        persona_name = str(getattr(self._subconscious, "_persona_name", "小呆呆") or "小呆呆")
        self_aliases = list(getattr(self._subconscious, "_self_aliases", ["小呆呆", "呆呆"]) or [])
        persona_anchors = list(getattr(self._subconscious, "_persona_anchors", []) or [])

        alias_map = await self._build_latest_alias_map()
        identity_profiles: dict[str, Any] = {}
        try:
            for prof in await self._storage.list_identities():
                identity_profiles[prof.canonical_id] = prof
        except Exception:
            pass
        bedtime_note_text = ""
        try:
            latest_mood_note = await self._storage.get_latest_daily_mood_note(channel_id=batch.channel_id)
            if latest_mood_note is not None and latest_mood_note.note_text.strip():
                age_hours = (now - latest_mood_note.created_at).total_seconds() / 3600.0
                if -0.5 <= age_hours <= 12.0:
                    bedtime_note_text = latest_mood_note.note_text.strip()
        except Exception:
            pass
        return format_main_context(
            now=now,
            global_state=self.state.global_state,
            channel_state=ch_state,
            latest_events=batch.events,
            day_events=day_evs,
            lessons=lessons,
            memes=memes,
            world_items=world_items,
            episodes=episodes,
            day_summary=day_sum,
            curiosity_notes=curiosity_notes,
            persona_name=persona_name,
            self_aliases=self_aliases,
            persona_anchors=persona_anchors,
            cross_channel_hint=cross_channel_hint,
            extra_hint=extra_hint,
            alias_map=alias_map,
            system_sense_note=(
                self._system_sense.describe_feeling(now)
                if self._system_sense is not None
                else ""
            ),
            bedtime_note=bedtime_note_text,
            identity_profiles=identity_profiles,
        )

    async def _resolve_outbound_aliases(self) -> dict[str, set[str]]:
        """Map profiled primary_alias & nicknames -> set of numeric platform user IDs for auto-@."""
        mapping: dict[str, set[str]] = {}
        try:
            for prof in await self._storage.list_identities():
                uids: set[str] = set()
                for bkey in prof.platform_bindings:
                    raw_uid = bkey.split(":", 1)[1].strip() if ":" in bkey else bkey.strip()
                    if raw_uid.isdigit():
                        uids.add(raw_uid)
                if not uids:
                    continue
                for name in [prof.primary_alias, *prof.nicknames]:
                    cleaned = str(name or "").strip()
                    if cleaned:
                        mapping.setdefault(cleaned, set()).update(uids)
        except Exception:
            pass
        return mapping

    async def _build_latest_alias_map(self) -> dict[str, str]:
        alias_map: dict[str, str] = {}
        try:
            for prof in await self._storage.list_identities():
                alias_map[prof.canonical_id] = prof.primary_alias
                for bkey in prof.platform_bindings:
                    alias_map[bkey] = prof.primary_alias
        except Exception:
            pass
        return alias_map

    async def refresh_identity_alias_in_history(self, profile: IdentityProfile) -> int:
        """Immediately propagate edited primary_alias into in-memory & Redis day_events and channel names."""
        self.refresh_identity_channel_names(profile)
        updated_count = 0
        binding_keys = set(profile.platform_bindings.keys())
        for cid, dq in list(self._day_events.items()):
            changed = False
            new_events: list[UnifiedEvent] = []
            for ev in dq:
                uid = str((ev.raw_meta or {}).get("platform_user_id") or "").strip()
                bkey = f"{ev.platform}:{uid}" if uid else ""
                if ev.sender is not None and ev.sender.canonical_id == profile.canonical_id:
                    new_sender = ev.sender.model_copy(
                        update={
                            "primary_alias": profile.primary_alias,
                            "known_aliases": list(profile.nicknames),
                            "intimacy": profile.intimacy,
                            "interaction_style": profile.interaction_style,
                        }
                    )
                    new_events.append(ev.model_copy(update={"sender": new_sender}))
                    changed = True
                    updated_count += 1
                elif bkey and bkey in binding_keys and ev.sender is None:
                    from echosea.domain.events import IdentitySnapshot

                    snap = IdentitySnapshot(
                        canonical_id=profile.canonical_id,
                        display_name=str((ev.raw_meta or {}).get("display_name") or profile.primary_alias),
                        primary_alias=profile.primary_alias,
                        known_aliases=list(profile.nicknames),
                        intimacy=profile.intimacy,
                        interaction_style=profile.interaction_style,
                    )
                    new_events.append(ev.model_copy(update={"sender": snap}))
                    changed = True
                    updated_count += 1
                else:
                    new_events.append(ev)
            if changed:
                self._day_events[cid] = deque(new_events, maxlen=500)
                await self._replace_persisted_day_events(cid, new_events)
        return updated_count

    async def _maybe_auto_create_identity(
        self,
        event: UnifiedEvent,
        now: datetime,
        *,
        two_way: bool = False,
    ) -> IdentityProfile | None:
        """Progressively auto-profile an unprofiled group/DM user after >=2 two-way turns or >=5 daily valid msgs."""
        today = now.strftime("%Y-%m-%d")
        if today != self._unprofiled_date:
            self._unprofiled_date = today
            self._unprofiled_daily_msgs.clear()

        uid = str((event.raw_meta or {}).get("platform_user_id") or "").strip()
        if not uid or str(event.event_id or "").startswith("bot-"):
            return None
        platform = event.platform or getattr(self._gateway, "platform_name", "snowluma")
        key = f"{platform}:{uid}"

        if two_way:
            self._unprofiled_two_way[key] = self._unprofiled_two_way.get(key, 0) + 1
        else:
            is_valid = len((event.text or "").strip()) >= 2 or bool(event.attachments)
            if is_valid:
                self._unprofiled_daily_msgs[key] = self._unprofiled_daily_msgs.get(key, 0) + 1

        daily_cnt = self._unprofiled_daily_msgs.get(key, 0)
        two_way_cnt = self._unprofiled_two_way.get(key, 0)
        if two_way_cnt < 2 and daily_cnt < 5:
            return None

        existing = await self._storage.resolve_identity(platform, uid)
        if existing is not None:
            return existing

        raw_name = str((event.raw_meta or {}).get("display_name") or "").strip()
        alias = raw_name or uid
        profile = IdentityProfile(
            canonical_id=f"auto-{platform}-{uid}",
            primary_alias=alias,
            nicknames=[alias] if alias else [],
            platform_bindings={key: alias},
            intimacy=0.25,
            interaction_style="群里慢慢混脸熟的群友",
            profile_summary="",
            updated_at=now,
        )
        await self._storage.upsert_identity(profile)
        await self.refresh_identity_alias_in_history(profile)
        trigger_reason = f"two_way={two_way_cnt}" if two_way_cnt >= 2 else f"daily_msgs={daily_cnt}"
        logger.info(
            "[自动建档] %s (%s) | 触发=%s | 初始亲密度=0.25",
            profile.primary_alias,
            profile.canonical_id,
            trigger_reason,
        )
        return profile

    @staticmethod
    def _estimate_events_chars(events: list[UnifiedEvent]) -> int:
        total = 0
        for ev in events:
            total += len(ev.text or "") + 24
        return total

    async def _summarize_folded_events(
        self, channel_id: str, events: list[UnifiedEvent]
    ) -> str:
        if not events:
            return ""
        lines: list[str] = []
        for ev in events:
            who = (
                "我(小呆呆)"
                if str(ev.event_id).startswith("bot-")
                or (ev.sender is not None and ev.sender.canonical_id == "bot-daidai")
                else (
                    ev.sender.primary_alias
                    if ev.sender is not None
                    else str((ev.raw_meta or {}).get("display_name") or "群友")
                )
            )
            lines.append(f"[{ev.timestamp.strftime('%H:%M')}] {who}: {(ev.text or '')[:120]}")
        transcript = "\n".join(lines[-80:])

        if self._router is not None:
            try:
                from echosea.ports.llm import BrainChannel, LLMRequest

                resp = await self._router.complete(
                    LLMRequest(
                        channel=BrainChannel.SUBCONSCIOUS,
                        system_prompt=(
                            "把下面这段群聊较早对话压缩成 3~5 句客观、紧凑的中文要点摘要，"
                            "保留关键人物、核心话题、约定或笑点，不要编造，不超过 260 字。"
                        ),
                        user_prompt=transcript,
                        max_tokens=400,
                        temperature=0.3,
                        expect_json=False,
                    )
                )
                text = (resp.text or "").strip()
                if text and not text.startswith("{"):
                    return text[:360]
            except Exception as exc:
                logger.debug("Fold summary LLM fallback for %s: %s", channel_id, exc)

        start_t = events[0].timestamp.strftime("%H:%M")
        end_t = events[-1].timestamp.strftime("%H:%M")
        speakers: list[str] = []
        for ev in events:
            name = (
                ev.sender.primary_alias
                if ev.sender is not None
                else str((ev.raw_meta or {}).get("display_name") or "")
            )
            if name and name not in speakers:
                speakers.append(name)
        samples = [ev.text.strip()[:30] for ev in events if (ev.text or "").strip()][:4]
        return (
            f"{start_t}~{end_t} 群里共有 {len(events)} 条对话"
            f"（参与：{'、'.join(speakers[:5]) or '群友'}），主要聊到：{'；'.join(samples)}"
        )

    async def _maybe_fold_group_day_events(
        self, channel_id: str, *, force_half: bool = False
    ) -> bool:
        """Block-fold the first half of long group day_events into day_summary (no sliding eviction)."""
        if channel_id.startswith(("dm:", "private:")):
            return False
        dq = self._day_events.get(channel_id)
        if not dq:
            return False
        events = list(dq)
        if force_half:
            if len(events) < 20:
                return False
        else:
            if (
                len(events) <= self._group_fold_max_events
                and self._estimate_events_chars(events) <= self._group_fold_max_chars
            ):
                return False

        half = max(1, len(events) // 2)
        to_fold = events[:half]
        remaining = events[half:]
        chunk_summary = await self._summarize_folded_events(channel_id, to_fold)
        prev_summary = self._day_summaries.get(channel_id, "").strip()
        merged = f"{prev_summary}\n{chunk_summary}".strip() if prev_summary else chunk_summary
        if len(merged) > 1600:
            merged = merged[-1600:]
        self._day_summaries[channel_id] = merged
        self._day_events[channel_id] = deque(remaining, maxlen=500)
        await self._persist_day_summary(channel_id, merged)
        await self._replace_persisted_day_events(channel_id, remaining)
        logger.info(
            "[日内折叠] 频道=%s | 折叠前段 %d 条 -> 保留后段 %d 条 | 摘要长度=%d",
            channel_id,
            len(to_fold),
            len(remaining),
            len(merged),
        )
        return True

    async def _load_day_events(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_all_day_events"):
            return
        try:
            saved = await self._redis_cache.load_all_day_events()
            for cid, evs in saved.items():
                if evs:
                    dq = self._day_events.setdefault(cid, deque(maxlen=500))
                    dq.extend(evs[-500:])
            if saved:
                logger.info(
                    "Restored %d channel(s) of day_events from Redis (%d total events)",
                    len(saved),
                    sum(len(v) for v in saved.values()),
                )
        except Exception as exc:
            logger.debug("Failed to load day_events from Redis: %s", exc)

    async def _load_day_summaries(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_all_day_summaries"):
            return
        try:
            saved = await self._redis_cache.load_all_day_summaries()
            for cid, summary in saved.items():
                if summary:
                    self._day_summaries[cid] = summary
            if saved:
                logger.info("Restored %d channel(s) of day_summary from Redis", len(saved))
        except Exception as exc:
            logger.debug("Failed to load day_summaries from Redis: %s", exc)

    async def _persist_day_event(self, channel_id: str, event: UnifiedEvent) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "append_day_event"):
            return
        try:
            await self._redis_cache.append_day_event(channel_id, event)
        except Exception as exc:
            logger.debug("Failed to persist day_event to Redis: %s", exc)

    async def _replace_persisted_day_events(
        self, channel_id: str, events: list[UnifiedEvent]
    ) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "replace_day_events"):
            return
        try:
            await self._redis_cache.replace_day_events(channel_id, events)
        except Exception as exc:
            logger.debug("Failed to replace day_events in Redis: %s", exc)

    async def _persist_day_summary(self, channel_id: str, summary: str) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "save_day_summary"):
            return
        try:
            await self._redis_cache.save_day_summary(channel_id, summary)
        except Exception as exc:
            logger.debug("Failed to persist day_summary to Redis: %s", exc)

    async def _clear_persisted_day_events(self, channel_id: str) -> None:
        if self._redis_cache is not None and hasattr(self._redis_cache, "clear_day_events"):
            try:
                await self._redis_cache.clear_day_events(channel_id)
            except Exception as exc:
                logger.debug("Failed to clear day_events in Redis: %s", exc)
        if self._redis_cache is not None and hasattr(self._redis_cache, "clear_day_summary"):
            try:
                await self._redis_cache.clear_day_summary(channel_id)
            except Exception as exc:
                logger.debug("Failed to clear day_summary in Redis: %s", exc)

    async def trigger_dream_now(self, channel_id: str | None = None) -> dict[str, Any]:
        """Run a full Dreamer consolidation pass on demand and return metrics."""
        t0 = time.perf_counter()
        if self._dreamer is None:
            return {
                "channels_processed": [],
                "episodes_added": 0,
                "memes_added": 0,
                "thoughts_added": 0,
                "pruned_memes": 0,
                "duration_ms": 0,
                "details": [],
                "error": "dreamer_unavailable",
            }

        targets: list[tuple[str, list[UnifiedEvent], str]] = []
        if channel_id:
            evs = list(self._day_events.get(channel_id, ()))
            dsum = self._day_summaries.get(channel_id, "")
            if evs or dsum:
                targets.append((channel_id, evs, dsum))
        else:
            all_cids = list(dict.fromkeys([*self._day_events.keys(), *self._day_summaries.keys()]))
            for cid in all_cids:
                evs = list(self._day_events.get(cid, ()))
                dsum = self._day_summaries.get(cid, "")
                if evs or dsum:
                    targets.append((cid, evs, dsum))

        total_ep = 0
        total_mm = 0
        total_th = 0
        total_pruned = 0
        total_props = 0
        total_id_upd = 0
        total_decayed = 0
        details: list[dict[str, Any]] = []
        processed: list[str] = []

        for cid, evs, dsum in targets:
            try:
                report = await self._dreamer.consolidate(
                    channel_id=cid, day_events=evs, day_summary=dsum
                )
                ep_cnt = len(report.episodes_added)
                mm_cnt = len(getattr(report, "memes_added", []) or [])
                th_cnt = len(report.thoughts_added)
                prop_cnt = 1 if report.proposal_added is not None else 0
                id_upd_list = list(getattr(report, "identity_updates_applied", []) or [])
                decayed_cnt = int(getattr(report, "decayed_memories", 0) or 0)
                total_ep += ep_cnt
                total_mm += mm_cnt
                total_th += th_cnt
                total_pruned += report.pruned_memes
                total_props += prop_cnt
                total_id_upd += len(id_upd_list)
                total_decayed += decayed_cnt
                processed.append(cid)
                details.append(
                    {
                        "channel_id": cid,
                        "events_count": len(evs),
                        "episodes_added": ep_cnt,
                        "memes_added": mm_cnt,
                        "thoughts_added": th_cnt,
                        "proposals_added": prop_cnt,
                        "identity_updates": id_upd_list,
                        "decayed_memories": decayed_cnt,
                        "pruned_memes": report.pruned_memes,
                        "episode_summaries": [ep.summary for ep in report.episodes_added],
                        "thought_texts": [th.thought_text for th in report.thoughts_added],
                    }
                )
                logger.info(
                    "[深夜做梦] 频道=%s | 记忆=%d | 群梗=%d | 余韵=%d | 提案=%d | 档案回写=%d | 软衰减=%d | 淘汰死梗=%d",
                    cid,
                    ep_cnt,
                    mm_cnt,
                    th_cnt,
                    prop_cnt,
                    len(id_upd_list),
                    decayed_cnt,
                    report.pruned_memes,
                )
                if cid in self._day_events:
                    self._day_events[cid].clear()
                self._day_summaries.pop(cid, None)
                await self._clear_persisted_day_events(cid)
            except Exception as exc:
                logger.warning("Dream consolidation failed for %s: %s", cid, exc)
                self._publish_runtime_error(stage="dream", exc=exc, channel_id=cid)
                details.append({"channel_id": cid, "events_count": len(evs), "error": str(exc)})

        await self.sync_dynamic_anchors()
        duration_ms = int((time.perf_counter() - t0) * 1000.0)
        return {
            "channels_processed": processed,
            "episodes_added": total_ep,
            "memes_added": total_mm,
            "thoughts_added": total_th,
            "proposals_added": total_props,
            "identity_updates_applied": total_id_upd,
            "decayed_memories": total_decayed,
            "pruned_memes": total_pruned,
            "duration_ms": duration_ms,
            "details": details,
        }

    async def _dream_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=1800.0)
                return
            except asyncio.TimeoutError:
                if self._dreamer is None:
                    continue
                now = self._clock.now()
                today = now.strftime("%Y-%m-%d")
                if not (3 <= now.hour < 5) or self._last_dream_date == today:
                    continue
                self._last_dream_date = today
                self._spawn(self._persist_last_dream_date(today))
                await self.trigger_dream_now()

    @staticmethod
    def _empty_token_buckets() -> dict[str, dict[str, int]]:
        return {
            "subconscious": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0},
            "main": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0},
            "dream": {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0},
        }

    def _ensure_token_date(self) -> str:
        today = self._clock.now().strftime("%Y-%m-%d")
        if today != self._token_date:
            self._token_date = today
            self._token_by_brain = self._empty_token_buckets()
        return today

    async def _load_daily_tokens(self) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "load_daily_token_usage"):
            return
        today = self._ensure_token_date()
        try:
            saved = await self._redis_cache.load_daily_token_usage(today)
            if not saved or saved.get("date") != today:
                return
            by_brain = saved.get("by_brain")
            if isinstance(by_brain, dict):
                fresh = self._empty_token_buckets()
                for brain, vals in by_brain.items():
                    if not isinstance(vals, dict):
                        continue
                    bucket = fresh.setdefault(
                        str(brain),
                        {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0},
                    )
                    for k in ("prompt_tokens", "completion_tokens", "cached_tokens", "total_tokens", "requests"):
                        bucket[k] = int(vals.get(k, 0) or 0)
                self._token_by_brain = fresh
        except Exception as exc:
            logger.debug("Failed to load daily token usage from Redis: %s", exc)

    async def _persist_daily_tokens(self, snapshot: dict[str, Any]) -> None:
        if self._redis_cache is None or not hasattr(self._redis_cache, "save_daily_token_usage"):
            return
        try:
            await self._redis_cache.save_daily_token_usage(str(snapshot["date"]), snapshot)
        except Exception as exc:
            logger.debug("Failed to persist daily token usage to Redis: %s", exc)

    def _on_llm_usage(self, channel: Any, resp: Any) -> None:
        brain = channel.value if hasattr(channel, "value") else str(channel)
        self.record_token_usage(
            brain,
            prompt_tokens=int(getattr(resp, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(resp, "completion_tokens", 0) or 0),
            cached_tokens=int(getattr(resp, "cached_tokens", 0) or 0),
        )

    def record_token_usage(
        self,
        brain: str,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
    ) -> dict[str, Any]:
        self._ensure_token_date()
        key = str(brain or "main")
        bucket = self._token_by_brain.setdefault(
            key,
            {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0},
        )
        p = max(0, int(prompt_tokens))
        c = max(0, int(completion_tokens))
        cached = max(0, int(cached_tokens))
        bucket["prompt_tokens"] += p
        bucket["completion_tokens"] += c
        bucket["cached_tokens"] += cached
        bucket["total_tokens"] += p + c
        bucket["requests"] += 1

        snapshot = self.token_usage_snapshot()
        try:
            asyncio.get_running_loop()
            self._spawn(self._persist_daily_tokens(snapshot))
        except RuntimeError:
            pass
        self.event_bus.publish(
            kind="state",
            payload={"token_usage": snapshot},
            timestamp=self._clock.now(),
        )
        return snapshot

    def token_usage_snapshot(self) -> dict[str, Any]:
        today = self._ensure_token_date()
        total = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0, "requests": 0}
        by_brain_copy: dict[str, dict[str, int]] = {}
        for brain, vals in self._token_by_brain.items():
            row = {k: int(vals.get(k, 0)) for k in total}
            by_brain_copy[brain] = row
            for k in total:
                total[k] += row[k]
        return {
            "date": today,
            "total": total,
            "by_brain": by_brain_copy,
        }

    # --- Health, Console Snapshot & Live Controls ---
    def health_snapshot(self) -> dict[str, Any]:
        now = self._clock.now()
        return {
            "status": "ok",
            "ws_connected": bool(getattr(self._gateway, "ws_connected", False)),
            "shadow_mode": bool(getattr(self._gateway, "shadow_mode", False)),
            "global_energy": round(self.state.global_state.energy, 1),
            "active_channels": {
                cid: {
                    "channel_name": self.get_channel_name(cid),
                    "display_name": self.get_channel_name(cid),
                    "mood": round(ch.mood, 2),
                    "social_battery": round(ch.social_battery, 1),
                    "urge": round(ch.urge, 1),
                }
                for cid, ch in self.state.channels.items()
            },
            "last_active_at": self.last_active_at.isoformat() if self.last_active_at else None,
            "uptime_seconds": round((now - self._started_at).total_seconds(), 1),
            "sticker_count": self._sticker_repo.count() if self._sticker_repo else 0,
            "tts_chars": int(getattr(self._tts, "total_chars", 0)),
        }

    def runtime_status(self) -> dict[str, Any]:
        """Rich runtime snapshot for GET /api/runtime."""
        now = self._clock.now()
        base = self.health_snapshot()
        caps = self._gateway.capabilities
        qzone_enabled = bool(caps.can_qzone_post or caps.can_qzone_browse)
        if hasattr(self._gateway, "qzone") and hasattr(self._gateway.qzone, "enabled"):
            qzone_enabled = bool(self._gateway.qzone.enabled)
        return {
            **base,
            "circadian": {
                "wake_hour": self._circadian.wake_hour,
                "wake_minute": self._circadian.wake_minute,
                "sleep_start_hour": self._circadian.sleep_start_hour,
                "sleep_start_minute": self._circadian.sleep_start_minute,
                "current_hour": now.hour,
                "sleep_state": self.state.global_state.sleep_state,
                "nap_until": self.state.global_state.nap_until.isoformat()
                if self.state.global_state.nap_until
                else None,
                "sleep_unread_channels": len(self._sleep_unread),
                "is_awake": self.state.global_state.sleep_state == "awake"
                and not self._circadian.is_sleep_time(
                    now, wake_jitter_minutes=self.state.global_state.wake_jitter_minutes
                ),
            },
            "qq_guard_enabled": bool(self._guard.enabled) if self._guard is not None else False,
            "qzone_enabled": qzone_enabled,
            "proactive_bubble_enabled": self.proactive_bubble_enabled,
            "sticker_max_items": self._sticker_repo.max_items if self._sticker_repo else 0,
            "surf_feeds": list(self._surf_feeds.keys()),
            "token_usage": self.token_usage_snapshot(),
            "channels": {
                cid: {
                    "channel_name": self.get_channel_name(cid),
                    "display_name": self.get_channel_name(cid),
                    "mood": round(ch.mood, 2),
                    "social_battery": round(ch.social_battery, 1),
                    "urge": round(ch.urge, 1),
                    "in_active_thread": ch.is_in_active_thread(now),
                    "active_thread_until": ch.active_thread_until.isoformat()
                    if ch.active_thread_until
                    else None,
                    "muted_until": (
                        muted_until.isoformat()
                        if (muted_until := self._channel_muted_until.get(cid)) is not None
                        and muted_until > now
                        else None
                    ),
                    "last_updated_at": ch.last_updated_at.isoformat() if ch.last_updated_at else None,
                }
                for cid, ch in self.state.channels.items()
            },
        }

    def update_runtime_controls(
        self,
        *,
        shadow_mode: bool | None = None,
        qq_guard_enabled: bool | None = None,
        qzone_enabled: bool | None = None,
        proactive_bubble_enabled: bool | None = None,
        _persist: bool = True,
    ) -> dict[str, Any]:
        """Hot-toggle runtime safety switches without restarting the daemon."""
        if shadow_mode is not None:
            if hasattr(self._gateway, "shadow_mode"):
                setattr(self._gateway, "shadow_mode", bool(shadow_mode))
            if hasattr(self._gateway, "qzone") and hasattr(self._gateway.qzone, "shadow_mode"):
                self._gateway.qzone.shadow_mode = bool(shadow_mode)
        if qq_guard_enabled is not None and self._guard is not None:
            self._guard.enabled = bool(qq_guard_enabled)
        if qzone_enabled is not None:
            enabled = bool(qzone_enabled)
            self._gateway.capabilities.can_qzone_post = enabled
            self._gateway.capabilities.can_qzone_browse = enabled
            if hasattr(self._gateway, "qzone") and hasattr(self._gateway.qzone, "enabled"):
                self._gateway.qzone.enabled = enabled
        if proactive_bubble_enabled is not None:
            self.proactive_bubble_enabled = bool(proactive_bubble_enabled)

        snapshot = self.runtime_status()
        if _persist:
            self._spawn(self._persist_runtime_controls(snapshot))
        self.event_bus.publish(
            kind="state",
            payload={
                "shadow_mode": snapshot["shadow_mode"],
                "qq_guard_enabled": snapshot["qq_guard_enabled"],
                "qzone_enabled": snapshot["qzone_enabled"],
                "proactive_bubble_enabled": snapshot["proactive_bubble_enabled"],
                "global_energy": snapshot["global_energy"],
            },
            timestamp=self._clock.now(),
        )
        return snapshot

    # --- Config Center Read & Hot-Reload ---
    def get_editable_config(self) -> dict[str, Any]:
        """Return secret-free editable configuration snapshot from models.yaml."""
        return read_editable_config(
            self._models_yaml_path,
            fallback_surf_feeds=self._surf_feeds,
        )

    def apply_editable_config(self, patch_data: dict[str, Any]) -> dict[str, Any]:
        """Validate, atomically write models.yaml, hot-reload runtime components, and broadcast state."""
        updated = write_editable_config(
            self._models_yaml_path,
            patch_data,
            fallback_surf_feeds=self._surf_feeds,
        )

        # 1. Reload LLM router & Vision config (providers, models, fallback, temperature, max_tokens, extra_body)
        if self._router is not None and hasattr(self._router, "reload"):
            self._router.reload()
        if self._vision is not None and hasattr(self._vision, "reload"):
            self._vision.reload()

        # 2. Refresh persona across subconscious & speaker
        persona = updated["persona"]
        existing_growth = [
            a for a in (getattr(self._subconscious, "_persona_anchors", []) or [])
            if str(a).startswith("[成长]")
        ]
        self._base_persona_anchors = [
            a for a in persona["anchors"] if not str(a).startswith("[成长]")
        ]
        if hasattr(self._subconscious, "update_persona"):
            self._subconscious.update_persona(
                persona_name=persona["name"],
                self_aliases=persona["self_aliases"],
                persona_anchors=[*self._base_persona_anchors, *existing_growth],
            )
        if hasattr(self._speaker, "update_persona"):
            self._speaker.update_persona(
                persona_name=persona["name"],
                self_aliases=persona["self_aliases"],
            )
        if hasattr(self._identity, "update_self_aliases"):
            self._identity.update_self_aliases(
                persona_name=persona["name"],
                self_aliases=persona["self_aliases"],
            )

        # 3. Refresh TTS voice_mode, proactive bubble thresholds, and surf RSS feeds
        behavior = updated["behavior"]
        if self._tts is not None and hasattr(self._tts, "voice_mode"):
            setattr(self._tts, "voice_mode", behavior["voice_mode"])

        self.proactive_bubble_enabled = bool(behavior["proactive_bubble_enabled"])
        self._proactive_min_energy = float(behavior["proactive_min_energy"])
        self._proactive_min_battery = float(behavior["proactive_min_battery"])
        self._proactive_min_idle_minutes = float(behavior["proactive_min_idle_minutes"])
        self._proactive_cold_cooldown_hours = float(behavior["proactive_cold_cooldown_hours"])

        new_feeds = {item["name"]: item["url"] for item in behavior.get("surf_feeds", [])}
        self._surf_feeds = new_feeds
        if self._world_sense is not None:
            web_client = getattr(self._world_sense, "_web", None)
            if web_client is not None and hasattr(web_client, "update_feeds"):
                web_client.update_feeds(new_feeds)
            if web_client is not None and hasattr(web_client, "update_search_strategy"):
                web_client.update_search_strategy(str(behavior.get("search_strategy", "tavily_first")))

        # 4. Notify connected console clients via SSE state event
        snapshot = self.runtime_status()
        self.event_bus.publish(
            kind="state",
            payload={
                "proactive_bubble_enabled": snapshot["proactive_bubble_enabled"],
                "surf_feeds": snapshot["surf_feeds"],
                "global_energy": snapshot["global_energy"],
                "config_updated": True,
            },
            timestamp=self._clock.now(),
        )
        return updated

    async def probe_provider_models(self, provider_id: str) -> dict[str, Any]:
        """Probe available model IDs from a configured provider via server-side GET /models."""
        return await asyncio.to_thread(probe_provider_models, self._models_yaml_path, provider_id)

    async def test_web_search(
        self, query: str, *, strategy: str | None = None
    ) -> dict[str, Any]:
        """Run a live web search test using the active or overridden search strategy."""
        web_client = getattr(self._world_sense, "_web", None) if self._world_sense is not None else None
        if web_client is not None and hasattr(web_client, "test_search"):
            return await web_client.test_search(query, limit=3, strategy_override=strategy)
        from echosea.infra.web_client import LiveWebSense

        fallback_client = LiveWebSense(search_strategy=strategy or "tavily_first")
        return await fallback_client.test_search(query, limit=3, strategy_override=strategy)

