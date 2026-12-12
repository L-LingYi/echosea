"""Loose anti-loop safety fuse for QQ actions: config-driven, toggleable, zero rigid curfews."""

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from echosea.infra.db.redis_state import RedisSensoryCache
from echosea.ports.clock import Clock


@dataclass(frozen=True)
class ActionPolicy:
    max_count: int
    window_seconds: int
    min_jitter: float = 0.0
    max_jitter: float = 0.0
    cooldown_seconds: int = 0


# Loose anti-infinite-loop defaults (no curfews, no long per-target cooldowns)
DEFAULT_QQ_POLICIES: dict[str, ActionPolicy] = {
    "react_emoji": ActionPolicy(max_count=30, window_seconds=60, min_jitter=0.3, max_jitter=1.2),
    "poke": ActionPolicy(max_count=10, window_seconds=60, min_jitter=0.3, max_jitter=1.5),
    "recall_own": ActionPolicy(max_count=5, window_seconds=3600),
    "qzone_post": ActionPolicy(max_count=10, window_seconds=86400),
    "qzone_like": ActionPolicy(max_count=30, window_seconds=3600, min_jitter=0.3, max_jitter=1.5),
    "qzone_comment": ActionPolicy(max_count=15, window_seconds=3600, min_jitter=0.3, max_jitter=1.5),
    "friend_manage": ActionPolicy(max_count=20, window_seconds=3600, min_jitter=0.5, max_jitter=1.5),
    "sticker_steal": ActionPolicy(max_count=30, window_seconds=3600),
}


class QQGuard:
    """Config-driven anti-loop fuse with optional natural micro-jitter and master toggle."""

    def __init__(
        self,
        *,
        clock: Clock,
        redis_cache: RedisSensoryCache | None = None,
        policies: dict[str, ActionPolicy] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        platform: str = "snowluma",
        enabled: bool = True,
    ) -> None:
        self._clock = clock
        self._redis = redis_cache
        self._policies = dict(DEFAULT_QQ_POLICIES)
        if policies:
            self._policies.update(policies)
        self._sleep = sleep_fn or asyncio.sleep
        self._platform = platform
        self.enabled = enabled
        # In-memory fallback when Redis is absent
        self._mem_hits: dict[str, list[float]] = {}
        self._mem_cooldowns: dict[str, float] = {}

    @classmethod
    def from_config(
        cls,
        cfg: dict[str, Any] | None,
        *,
        clock: Clock,
        redis_cache: RedisSensoryCache | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        platform: str = "snowluma",
    ) -> "QQGuard":
        """Build QQGuard from the `qq_guard` section of config/models.yaml."""
        section = cfg or {}
        enabled = bool(section.get("enabled", True))
        raw_policies = section.get("policies") or {}
        parsed: dict[str, ActionPolicy] = {}
        for name, item in raw_policies.items():
            if not isinstance(item, dict):
                continue
            parsed[str(name)] = ActionPolicy(
                max_count=int(item.get("max_count", 30)),
                window_seconds=int(item.get("window_seconds", 60)),
                min_jitter=float(item.get("min_jitter", 0.0)),
                max_jitter=float(item.get("max_jitter", 0.0)),
                cooldown_seconds=int(item.get("cooldown_seconds", 0)),
            )
        return cls(
            clock=clock,
            redis_cache=redis_cache,
            policies=parsed or None,
            sleep_fn=sleep_fn,
            platform=platform,
            enabled=enabled,
        )

    async def acquire(
        self,
        action: str,
        *,
        target: str = "global",
        apply_jitter: bool = True,
    ) -> bool:
        """Check loose anti-loop circuit breaker and apply light async jitter if allowed."""
        if not self.enabled:
            return True

        policy = self._policies.get(action)
        if policy is None:
            return True

        now_ts = self._clock.now().timestamp()

        if self._redis is not None:
            if policy.cooldown_seconds > 0 and await self._redis.is_on_cooldown(
                platform=self._platform, action=action, target=target
            ):
                return False
            allowed = await self._redis.check_and_record_budget(
                platform=self._platform,
                action=action,
                max_count=policy.max_count,
                window_seconds=policy.window_seconds,
                now_ts=now_ts,
            )
            if not allowed:
                return False
            if policy.cooldown_seconds > 0:
                await self._redis.set_cooldown(
                    platform=self._platform,
                    action=action,
                    target=target,
                    ttl_seconds=policy.cooldown_seconds,
                )
        else:
            cd_key = f"{action}:{target}"
            if policy.cooldown_seconds > 0 and self._mem_cooldowns.get(cd_key, 0.0) > now_ts:
                return False
            cutoff = now_ts - policy.window_seconds
            hits = [t for t in self._mem_hits.get(action, []) if t > cutoff]
            if len(hits) >= policy.max_count:
                self._mem_hits[action] = hits
                return False
            hits.append(now_ts)
            self._mem_hits[action] = hits
            if policy.cooldown_seconds > 0:
                self._mem_cooldowns[cd_key] = now_ts + policy.cooldown_seconds

        if apply_jitter and policy.max_jitter > 0:
            delay = random.uniform(policy.min_jitter, policy.max_jitter)
            await self._sleep(delay)
        return True
