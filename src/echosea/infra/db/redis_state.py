"""Redis 7 hot-state cache, sliding sensory buffer, and rate-limit store.

Strictly isolated from v2.6.1 via dedicated key prefix (`es3:`) and DB index (default db=3).
"""

import json
from typing import Any

from echosea.domain.events import UnifiedEvent
from echosea.domain.state import AgentState


class RedisSensoryCache:
    """Isolated `es3:` Redis helper for sensory buffer, barge-in epoch, state, and rate limits."""

    def __init__(self, client: Any, *, prefix: str = "es3:") -> None:
        if not prefix.endswith(":"):
            prefix = f"{prefix}:"
        self._redis = client
        self._prefix = prefix

    @classmethod
    def from_url(
        cls, url: str, *, db: int = 3, prefix: str = "es3:"
    ) -> "RedisSensoryCache":
        import redis.asyncio as aioredis

        client = aioredis.from_url(url, db=db, decode_responses=True)
        return cls(client, prefix=prefix)

    def key(self, *parts: str) -> str:
        """Build a strictly namespaced `es3:...` Redis key."""
        return self._prefix + ":".join(parts)

    # --- Sensory Buffer & Atomic Barge-in Epoch ---
    async def push_event(self, event: UnifiedEvent, *, ttl_seconds: int = 600) -> int:
        buf_key = self.key("buf", event.channel_id)
        epoch_key = self.key("epoch", event.channel_id)
        await self._redis.rpush(buf_key, event.model_dump_json())
        await self._redis.expire(buf_key, ttl_seconds)
        epoch = int(await self._redis.incr(epoch_key))
        await self._redis.expire(epoch_key, 86400)
        return epoch

    async def current_epoch(self, channel_id: str) -> int:
        val = await self._redis.get(self.key("epoch", channel_id))
        return int(val) if val is not None else 0

    async def drain_events(self, channel_id: str) -> list[UnifiedEvent]:
        buf_key = self.key("buf", channel_id)
        raw_items = await self._redis.lrange(buf_key, 0, -1)
        if raw_items:
            await self._redis.delete(buf_key)
        return [UnifiedEvent.model_validate_json(item) for item in raw_items]

    # --- Hot Agent State Cache ---
    async def save_state(self, state: AgentState, *, ttl_seconds: int = 3600) -> None:
        await self._redis.set(
            self.key("state", "agent"), state.model_dump_json(), ex=ttl_seconds
        )

    async def load_state(self) -> AgentState | None:
        raw = await self._redis.get(self.key("state", "agent"))
        if not raw:
            return None
        return AgentState.model_validate_json(raw)

    # --- Sliding-Window Rate Limit & Cooldowns (for Step 2.2 QQ Guard) ---
    async def check_and_record_budget(
        self,
        *,
        platform: str,
        action: str,
        max_count: int,
        window_seconds: int,
        now_ts: float,
    ) -> bool:
        """Return True and record action if within sliding-window budget, else False."""
        rl_key = self.key("rl", platform, action)
        cutoff = now_ts - window_seconds
        await self._redis.zremrangebyscore(rl_key, "-inf", cutoff)
        current = int(await self._redis.zcard(rl_key))
        if current >= max_count:
            return False
        member = json.dumps({"t": now_ts, "n": current})
        await self._redis.zadd(rl_key, {member: now_ts})
        await self._redis.expire(rl_key, window_seconds + 60)
        return True

    async def set_cooldown(
        self, *, platform: str, action: str, target: str, ttl_seconds: int
    ) -> None:
        await self._redis.set(self.key("cd", platform, action, target), "1", ex=ttl_seconds)

    async def is_on_cooldown(self, *, platform: str, action: str, target: str) -> bool:
        return bool(await self._redis.exists(self.key("cd", platform, action, target)))

    # --- Daily Token Usage Persistence (survives container restarts) ---
    async def save_daily_token_usage(
        self, date_key: str, data: dict[str, Any], *, ttl_seconds: int = 172800
    ) -> None:
        await self._redis.set(
            self.key("tokens", date_key),
            json.dumps(data, ensure_ascii=False),
            ex=ttl_seconds,
        )

    async def load_daily_token_usage(self, date_key: str) -> dict[str, Any] | None:
        raw = await self._redis.get(self.key("tokens", date_key))
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None

    # --- Idle Surf Persistent Dedup (TTL >= 24h) ---
    async def is_surf_item_seen(self, key_hash: str) -> bool:
        return bool(await self._redis.exists(self.key("surf", "seen", key_hash)))

    async def mark_surf_item_seen(self, key_hash: str, *, ttl_seconds: int = 86400) -> None:
        await self._redis.set(
            self.key("surf", "seen", key_hash),
            "1",
            ex=max(86400, int(ttl_seconds)),
        )

    # --- Intra-Day Cumulative Events & Block Summary Persistence (survives container restarts) ---
    async def append_day_event(
        self,
        channel_id: str,
        event: UnifiedEvent,
        *,
        max_items: int = 500,
        ttl_seconds: int = 172800,
    ) -> None:
        ev_key = self.key("day_events", channel_id)
        ch_set = self.key("day_events", "channels")
        await self._redis.rpush(ev_key, event.model_dump_json())
        await self._redis.ltrim(ev_key, -max_items, -1)
        await self._redis.expire(ev_key, ttl_seconds)
        await self._redis.sadd(ch_set, channel_id)
        await self._redis.expire(ch_set, ttl_seconds)

    async def replace_day_events(
        self,
        channel_id: str,
        events: list[UnifiedEvent],
        *,
        ttl_seconds: int = 172800,
    ) -> None:
        ev_key = self.key("day_events", channel_id)
        ch_set = self.key("day_events", "channels")
        await self._redis.delete(ev_key)
        if not events:
            await self._redis.srem(ch_set, channel_id)
            return
        for ev in events:
            await self._redis.rpush(ev_key, ev.model_dump_json())
        await self._redis.expire(ev_key, ttl_seconds)
        await self._redis.sadd(ch_set, channel_id)
        await self._redis.expire(ch_set, ttl_seconds)

    async def load_all_day_events(self) -> dict[str, list[UnifiedEvent]]:
        ch_set = self.key("day_events", "channels")
        channels = await self._redis.smembers(ch_set)
        result: dict[str, list[UnifiedEvent]] = {}
        for cid in channels or []:
            ev_key = self.key("day_events", str(cid))
            raw_items = await self._redis.lrange(ev_key, 0, -1)
            events: list[UnifiedEvent] = []
            for raw in raw_items or []:
                try:
                    events.append(UnifiedEvent.model_validate_json(raw))
                except Exception:
                    continue
            if events:
                result[str(cid)] = events
        return result

    async def clear_day_events(self, channel_id: str) -> None:
        await self._redis.delete(self.key("day_events", channel_id))
        await self._redis.srem(self.key("day_events", "channels"), channel_id)

    async def save_day_summary(
        self,
        channel_id: str,
        summary: str,
        *,
        ttl_seconds: int = 172800,
    ) -> None:
        sum_key = self.key("day_summary", channel_id)
        ch_set = self.key("day_summary", "channels")
        cleaned = summary.strip()
        if not cleaned:
            await self.clear_day_summary(channel_id)
            return
        await self._redis.set(sum_key, cleaned, ex=ttl_seconds)
        await self._redis.sadd(ch_set, channel_id)
        await self._redis.expire(ch_set, ttl_seconds)

    async def load_all_day_summaries(self) -> dict[str, str]:
        ch_set = self.key("day_summary", "channels")
        channels = await self._redis.smembers(ch_set)
        result: dict[str, str] = {}
        for cid in channels or []:
            val = await self._redis.get(self.key("day_summary", str(cid)))
            if val and str(val).strip():
                result[str(cid)] = str(val).strip()
        return result

    async def clear_day_summary(self, channel_id: str) -> None:
        await self._redis.delete(self.key("day_summary", channel_id))
        await self._redis.srem(self.key("day_summary", "channels"), channel_id)

    # --- Sleep / Nap Unread Queue Persistence ---
    async def append_sleep_unread(
        self,
        channel_id: str,
        event: UnifiedEvent,
        *,
        max_items: int = 100,
        ttl_seconds: int = 86400,
    ) -> None:
        uq_key = self.key("sleep_unread", channel_id)
        ch_set = self.key("sleep_unread", "channels")
        await self._redis.rpush(uq_key, event.model_dump_json())
        await self._redis.ltrim(uq_key, -max_items, -1)
        await self._redis.expire(uq_key, ttl_seconds)
        await self._redis.sadd(ch_set, channel_id)
        await self._redis.expire(ch_set, ttl_seconds)

    async def load_all_sleep_unread(self) -> dict[str, list[UnifiedEvent]]:
        ch_set = self.key("sleep_unread", "channels")
        channels = await self._redis.smembers(ch_set)
        result: dict[str, list[UnifiedEvent]] = {}
        for cid in channels or []:
            uq_key = self.key("sleep_unread", str(cid))
            raw_items = await self._redis.lrange(uq_key, 0, -1)
            events: list[UnifiedEvent] = []
            for raw in raw_items or []:
                try:
                    events.append(UnifiedEvent.model_validate_json(raw))
                except Exception:
                    continue
            if events:
                result[str(cid)] = events
        return result

    async def clear_sleep_unread(self, channel_id: str) -> None:
        await self._redis.delete(self.key("sleep_unread", channel_id))
        await self._redis.srem(self.key("sleep_unread", "channels"), channel_id)

    # --- Runtime Controls Persistence (no expiry; survives container restarts) ---
    async def save_runtime_controls(self, controls: dict[str, Any]) -> None:
        await self._redis.set(
            self.key("runtime_controls"),
            json.dumps(controls, ensure_ascii=False),
        )

    async def load_runtime_controls(self) -> dict[str, Any] | None:
        raw = await self._redis.get(self.key("runtime_controls"))
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None

    # --- Channel Mute Countdown Persistence (TTL = remaining + 60s) ---
    async def save_channel_mute(
        self,
        channel_id: str,
        data: dict[str, Any],
        *,
        ttl_seconds: int,
    ) -> None:
        mute_key = self.key("channel_mute", channel_id)
        ch_set = self.key("channel_mute", "channels")
        ttl = max(60, int(ttl_seconds))
        await self._redis.set(mute_key, json.dumps(data, ensure_ascii=False), ex=ttl)
        await self._redis.sadd(ch_set, channel_id)

    async def clear_channel_mute(self, channel_id: str) -> None:
        await self._redis.delete(self.key("channel_mute", channel_id))
        await self._redis.srem(self.key("channel_mute", "channels"), channel_id)

    async def load_all_channel_mutes(self) -> dict[str, dict[str, Any]]:
        ch_set = self.key("channel_mute", "channels")
        channels = await self._redis.smembers(ch_set)
        result: dict[str, dict[str, Any]] = {}
        for cid in channels or []:
            cid_s = str(cid)
            raw = await self._redis.get(self.key("channel_mute", cid_s))
            if not raw:
                await self._redis.srem(ch_set, cid_s)
                continue
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    result[cid_s] = parsed
            except json.JSONDecodeError:
                await self._redis.srem(ch_set, cid_s)
        return result

    # --- Proactive Bubble Used Cue IDs (TTL 14 days) & Channel Cooldowns ---
    async def mark_proactive_used(
        self, cue_id: str, *, ttl_seconds: int = 14 * 86400
    ) -> None:
        await self._redis.set(
            self.key("proactive_used", cue_id),
            "1",
            ex=max(60, int(ttl_seconds)),
        )

    async def is_proactive_used(self, cue_id: str) -> bool:
        raw = await self._redis.get(self.key("proactive_used", cue_id))
        return raw is not None

    async def save_proactive_cooldown(
        self,
        channel_id: str,
        until_iso: str,
        *,
        ttl_seconds: int,
    ) -> None:
        cd_key = self.key("proactive_cooldown", channel_id)
        ch_set = self.key("proactive_cooldown", "channels")
        ttl = max(60, int(ttl_seconds))
        await self._redis.set(cd_key, until_iso, ex=ttl)
        await self._redis.sadd(ch_set, channel_id)

    async def clear_proactive_cooldown(self, channel_id: str) -> None:
        await self._redis.delete(self.key("proactive_cooldown", channel_id))
        await self._redis.srem(self.key("proactive_cooldown", "channels"), channel_id)

    async def load_all_proactive_cooldowns(self) -> dict[str, str]:
        ch_set = self.key("proactive_cooldown", "channels")
        channels = await self._redis.smembers(ch_set)
        result: dict[str, str] = {}
        for cid in channels or []:
            cid_s = str(cid)
            raw = await self._redis.get(self.key("proactive_cooldown", cid_s))
            if not raw:
                await self._redis.srem(ch_set, cid_s)
                continue
            result[cid_s] = str(raw)
        return result

    # --- Proactive Awaiting-Human Guard (no TTL; cleared on any real human message) ---
    async def set_proactive_awaiting_human(self, channel_id: str) -> None:
        await self._redis.set(self.key("proactive_awaiting_human", channel_id), "1")
        await self._redis.sadd(self.key("proactive_awaiting_human", "channels"), channel_id)

    async def clear_proactive_awaiting_human(self, channel_id: str) -> None:
        await self._redis.delete(self.key("proactive_awaiting_human", channel_id))
        await self._redis.srem(self.key("proactive_awaiting_human", "channels"), channel_id)

    async def load_all_proactive_awaiting_human(self) -> set[str]:
        ch_set = self.key("proactive_awaiting_human", "channels")
        channels = await self._redis.smembers(ch_set)
        result: set[str] = set()
        for cid in channels or []:
            cid_s = str(cid)
            raw = await self._redis.get(self.key("proactive_awaiting_human", cid_s))
            if raw is not None:
                result.add(cid_s)
            else:
                await self._redis.srem(ch_set, cid_s)
        return result

    # --- Last Dream Date Persistence (TTL 48h; prevents duplicate dream on 03:00-05:00 restarts) ---
    async def save_last_dream_date(
        self, date_str: str, *, ttl_seconds: int = 48 * 3600
    ) -> None:
        await self._redis.set(
            self.key("last_dream_date"),
            str(date_str),
            ex=max(3600, int(ttl_seconds)),
        )

    async def load_last_dream_date(self) -> str:
        raw = await self._redis.get(self.key("last_dream_date"))
        return str(raw).strip() if raw else ""

    async def close(self) -> None:
        close_fn = getattr(self._redis, "aclose", None) or getattr(self._redis, "close", None)
        if close_fn is not None:
            res = close_fn()
            if hasattr(res, "__await__"):
                await res
