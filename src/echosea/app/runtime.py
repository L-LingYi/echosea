"""Resident asyncio cognitive runtime wiring SnowLuma, cognition loop, stickers, feedback, surf, and dream."""

import asyncio
import logging
import urllib.request
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import UtteranceFeedback
from echosea.domain.state import AgentState, CircadianConfig, GlobalState
from echosea.infra.adapters.sticker_repo import MAX_STICKER_BYTES, StickerRepo
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort
from echosea.ports.media import TTSPort
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.runtime")
_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


def _download_image_sync(url: str, max_bytes: int = MAX_STICKER_BYTES) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=8.0) as resp:
        data = resp.read(max_bytes + 1)
    return data if len(data) <= max_bytes else b""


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
        dreamer: DreamConsolidator | None = None,
        sticker_repo: StickerRepo | None = None,
        tts: TTSPort | None = None,
        state: AgentState | None = None,
        circadian: CircadianConfig | None = None,
        feedback_delay_seconds: float = 240.0,
        surf_interval_seconds: float = 2700.0,
        surf_feeds: dict[str, str] | None = None,
        image_fetcher: Callable[[str], Awaitable[bytes]] | None = None,
        debounce_override: float | None = None,
    ) -> None:
        self._clock = clock
        self._storage = storage
        self._gateway = gateway
        self._identity = identity_resolver
        self._buffer = sensory_buffer
        self._subconscious = subconscious
        self._speaker = speaker
        self._feedback = feedback_observer
        self._world_sense = world_sense
        self._dreamer = dreamer
        self._sticker_repo = sticker_repo
        self._tts = tts
        self.state = state or AgentState(global_state=GlobalState(last_updated_at=clock.now()))
        self._circadian = circadian or CircadianConfig()
        self._feedback_delay = feedback_delay_seconds
        self._surf_interval = surf_interval_seconds
        self._surf_feeds = surf_feeds or {}
        self._fetch_image = image_fetcher or _default_fetch_image
        self._debounce_override = debounce_override

        self._started_at: datetime = clock.now()
        self.last_active_at: datetime | None = None
        self._last_dream_date: str = ""
        self._day_events: dict[str, deque[UnifiedEvent]] = {}
        self._debounce_tasks: dict[str, asyncio.Task[None]] = {}
        self._channel_locks: dict[str, asyncio.Lock] = {}
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._stop_event = asyncio.Event()

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task[None]:
        task = asyncio.create_task(coro)  # type: ignore[arg-type]
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def start(self) -> None:
        """Load persisted AgentState and start background circadian/surf/dream loops."""
        loaded = await self._storage.load_state()
        if loaded is not None:
            self.state = loaded
        self._started_at = self._clock.now()
        self._stop_event.clear()
        self._spawn(self._circadian_loop())
        if self._world_sense is not None and self._surf_feeds:
            self._spawn(self._world_sense_loop())
        if self._dreamer is not None:
            self._spawn(self._dream_loop())
        logger.info(
            "EchoSeaRuntime started | energy=%.0f | shadow_mode=%s",
            self.state.global_state.energy,
            getattr(self._gateway, "shadow_mode", False),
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
        self._day_events.setdefault(enriched.channel_id, deque(maxlen=200)).append(enriched)

        if enriched.event_type == EventType.FRIEND_REQUEST:
            await self._handle_friend_request(enriched)
            return

        # Lightweight async sticker ingestion for group images (non-blocking)
        if (
            self._sticker_repo is not None
            and self._gateway.capabilities.can_steal_sticker
            and enriched.attachments
        ):
            for att in enriched.attachments:
                att_type = str(att.get("type", ""))
                att_url = str(att.get("url") or att.get("file") or "")
                if att_type == "image" and att_url.startswith(("http://", "https://")):
                    self._spawn(self._ingest_sticker_async(att_url))
                    break  # At most 1 image per message to keep Vision cost light

        self._buffer.push(enriched)
        self._schedule_debounce(enriched.channel_id)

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
                return
            entry = await self._sticker_repo.ingest_sticker(data)
            if entry is not None:
                logger.info(
                    "[表情包库] 收录/更新 | id=%s | 标签=%s | 库总量=%d",
                    entry.sticker_id,
                    entry.emotion_tags,
                    self._sticker_repo.count(),
                )
        except Exception as exc:
            logger.debug("Sticker async ingest skipped: %s", exc)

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

    # --- Core Cognitive Turn ---
    async def process_channel_now(self, channel_id: str) -> str:
        """Drain pending batch for channel_id and execute full subconscious -> action cycle."""
        lock = self._channel_locks.setdefault(channel_id, asyncio.Lock())
        async with lock:
            batch = self._buffer.drain(channel_id)
            if batch is None:
                return "empty"

            now = self._clock.now()
            self.state.global_state.drift_to(now, self._circadian)
            ch_state = self.state.get_channel(channel_id, now)
            ch_state.drift_to(now)

            thought, ctx = await self._subconscious.process(batch, self.state)
            logger.info(
                "[潜意识] 频道=%s | 独白=%r | 意图=%s | 理由=%s",
                channel_id,
                thought.monologue,
                thought.intent,
                thought.reason,
            )

            latest = batch.events[-1]
            if thought.intent == "silent":
                await self._storage.save_state(self.state)
                return "silent"

            if thought.intent == "react_emoji":
                target_id = thought.reply_target_id or latest.event_id
                emoji = thought.emoji or "128"
                await self._gateway.send_reaction(channel_id, target_id, emoji)
                logger.info("[轻互动] 频道=%s | 贴表情=%s -> msg=%s", channel_id, emoji, target_id)
                await self._storage.save_state(self.state)
                return "react_emoji"

            if thought.intent == "poke_back":
                target_uid = thought.poke_target_id or str(latest.raw_meta.get("platform_user_id", ""))
                if target_uid and self._gateway.capabilities.can_poke:
                    await self._gateway.send_poke(channel_id, target_uid)
                    logger.info("[轻互动] 频道=%s | 回戳 -> uid=%s", channel_id, target_uid)
                await self._storage.save_state(self.state)
                return "poke_back"

            if thought.intent == "send_sticker":
                sent = await self._try_send_sticker(channel_id, thought.sticker_tag or thought.monologue)
                await self._storage.save_state(self.state)
                return "send_sticker" if sent else "silent"

            # intent == "speak"
            res = await self._speaker.speak(
                batch=batch,
                thought=thought,
                formatted_context=ctx,
                state=self.state,
            )
            logger.info(
                "[发言] 频道=%s | 气泡=%s | 打断=%s",
                channel_id,
                res.sent_bubbles,
                res.interrupted,
            )
            if (
                res.sent_bubbles
                and thought.voice_accent
                and self._tts is not None
                and self._gateway.capabilities.can_send_voice
            ):
                await self._try_send_voice_accent(channel_id, res.sent_bubbles[0])

            if res.feedback_record is not None:
                self._schedule_feedback(res.feedback_record)

            await self._storage.save_state(self.state)
            return "speak"

    async def _try_send_sticker(self, channel_id: str, query_tag: str) -> bool:
        if self._sticker_repo is None or not self._gateway.capabilities.can_send_sticker:
            return False
        matches = self._sticker_repo.find_by_emotion(query_tag)
        if not matches:
            return False
        chosen = matches[0]
        await self._gateway.send_sticker(channel_id, chosen.local_path)
        chosen.last_used_at = self._clock.now()
        logger.info("[轻互动] 频道=%s | 甩表情包=%s (%s)", channel_id, chosen.sticker_id, chosen.emotion_tags)
        return True

    async def _try_send_voice_accent(self, channel_id: str, text: str) -> None:
        if self._tts is None or not hasattr(self._gateway, "send_voice"):
            return
        try:
            tts_res = await self._tts.synthesize(text)
            if tts_res.audio_bytes:
                await self._gateway.send_voice(channel_id, tts_res.audio_bytes)
                logger.info("[语音点缀] 频道=%s | 字数=%d", channel_id, tts_res.char_count)
        except Exception as exc:
            logger.warning("Voice accent synthesis/send failed: %s", exc)

    def _schedule_feedback(self, record: UtteranceFeedback) -> None:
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
                await self._storage.save_state(self.state)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("Feedback observer failed for %s: %s", record.utterance_id, exc)

        self._spawn(_eval_later())

    # --- Background Life Loops ---
    async def _circadian_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=600.0)
                return
            except asyncio.TimeoutError:
                now = self._clock.now()
                self.state.global_state.drift_to(now, self._circadian)
                for ch in self.state.channels.values():
                    ch.drift_to(now)
                await self._storage.save_state(self.state)

    async def _world_sense_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._surf_interval)
                return
            except asyncio.TimeoutError:
                if self._world_sense is None or not self._surf_feeds:
                    continue
                target_ch = next(iter(self.state.channels.keys()), "group:default")
                try:
                    items = await self._world_sense.idle_surf(
                        channel_id=target_ch,
                        global_state=self.state.global_state,
                        sources=list(self._surf_feeds.keys()),
                    )
                    if items:
                        logger.info("[空闲冲浪] 消化新见闻 %d 条: %s", len(items), [i.topic for i in items])
                except Exception as exc:
                    logger.warning("Idle surf error: %s", exc)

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
                for cid, evs in list(self._day_events.items()):
                    if not evs:
                        continue
                    try:
                        report = await self._dreamer.consolidate(channel_id=cid, day_events=list(evs))
                        logger.info(
                            "[深夜做梦] 频道=%s | 沉淀记忆=%d | 余韵念头=%d | 淘汰死梗=%d",
                            cid,
                            len(report.episodes_added),
                            len(report.thoughts_added),
                            report.pruned_memes,
                        )
                        evs.clear()
                    except Exception as exc:
                        logger.warning("Dream consolidation failed for %s: %s", cid, exc)

    # --- Health & Observability ---
    def health_snapshot(self) -> dict[str, Any]:
        now = self._clock.now()
        return {
            "status": "ok",
            "ws_connected": bool(getattr(self._gateway, "ws_connected", False)),
            "shadow_mode": bool(getattr(self._gateway, "shadow_mode", False)),
            "global_energy": round(self.state.global_state.energy, 1),
            "active_channels": {
                cid: {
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
