from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.memory import LingeringThought, WorldContextItem
from echosea.domain.state import AgentState, ChannelState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.llm import LLMResponse

ROOT = Path(__file__).resolve().parents[1]


class MutableClock:
    def __init__(self, start: datetime | None = None) -> None:
        # 14:00 local-like awake hour
        self._now = start or datetime(2026, 12, 23, 14, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


class FakeRedisCache:
    def __init__(self) -> None:
        self.used_cues: dict[str, int] = {}
        self.cooldowns: dict[str, tuple[str, int]] = {}

    async def mark_proactive_used(self, cue_id: str, *, ttl_seconds: int = 14 * 86400) -> None:
        self.used_cues[cue_id] = int(ttl_seconds)

    async def is_proactive_used(self, cue_id: str) -> bool:
        return cue_id in self.used_cues

    async def save_proactive_cooldown(
        self, channel_id: str, until_iso: str, *, ttl_seconds: int
    ) -> None:
        self.cooldowns[channel_id] = (until_iso, int(ttl_seconds))

    async def clear_proactive_cooldown(self, channel_id: str) -> None:
        self.cooldowns.pop(channel_id, None)

    async def load_all_proactive_cooldowns(self) -> dict[str, str]:
        return {cid: val[0] for cid, val in self.cooldowns.items()}


class StubGateway:
    def __init__(self) -> None:
        self.capabilities = SimpleNamespace(
            can_steal_sticker=False,
            can_qzone_post=False,
            can_qzone_browse=False,
        )
        self.shadow_mode = False
        self.sent: list[tuple[str, str]] = []

    async def send_bubble(self, bubble: Any) -> str:
        self.sent.append((bubble.channel_id, bubble.text))
        return f"msg-{len(self.sent)}"

    async def react_emoji(self, channel_id: str, event_id: str, emoji: str) -> None:
        return None


class ScriptedRouter:
    def __init__(self, text_response: str = "突然想起你上次说的那个草莓后来咋样了") -> None:
        self.text_response = text_response
        self.calls: list[Any] = []

    async def complete(self, req: Any) -> LLMResponse:
        self.calls.append(req)
        if getattr(req, "expect_json", False):
            if "潜意识直觉把关器" in (getattr(req, "system_prompt", "") or ""):
                gate = {"should_speak": True, "monologue": "顺口聊一句"}
                return LLMResponse(text=json.dumps(gate, ensure_ascii=False), parsed_json=gate)
            payload = {
                "outcome": "cold_ignored",
                "delta_battery": -2.0,
                "lesson_note": "冷场了",
            }
            return LLMResponse(
                text=json.dumps(payload, ensure_ascii=False),
                parsed_json=payload,
            )
        return LLMResponse(text=self.text_response)


def _make_runtime(
    *,
    clock: MutableClock,
    storage: InMemoryStorage,
    redis_cache: FakeRedisCache,
    channel_id: str = "group:888",
    feedback_delay: float = 0.0,
) -> tuple[EchoSeaRuntime, StubGateway, SpeakerEngine]:
    rtr = ScriptedRouter()
    gw = StubGateway()
    prompts = PromptLoader(ROOT / "config" / "prompts")
    buf = SensoryBuffer()
    resolver = IdentityResolver(storage)
    sub = SubconsciousStream(
        router=rtr,
        storage=storage,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    spk = SpeakerEngine(
        router=rtr,
        gateway=gw,
        storage=storage,
        sensory_buffer=buf,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    fb = FeedbackObserver(router=rtr, storage=storage, clock=clock, prompts=prompts)
    now = clock.now()
    idle_past = now - timedelta(hours=3)
    state = AgentState(
        global_state=GlobalState(last_updated_at=now, energy=85.0),
        channels={
            channel_id: ChannelState(
                channel_id=channel_id,
                social_battery=90.0,
                last_updated_at=idle_past,
            )
        },
    )
    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gw,
        identity_resolver=resolver,
        sensory_buffer=buf,
        subconscious=sub,
        speaker=spk,
        feedback_observer=fb,
        router=rtr,
        state=state,
        redis_cache=redis_cache,
        proactive_bubble_enabled=True,
        debounce_override=0.0,
    )
    rt._feedback_delay = feedback_delay
    return rt, gw, spk


async def _flush_tasks() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_lingering_thought_persists_used_at_and_never_resends_after_restart() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    now = clock.now()

    thought = LingeringThought(
        thought_id="lt-strawberry-1",
        channel_id="group:888",
        thought_text="上次聊到的长毛草莓后来扔了没",
        evidence_excerpt="草莓放冰箱发霉长毛了",
        created_at=now - timedelta(hours=4),
        expires_at=now + timedelta(days=3),
    )
    await storage.add_lingering_thought(thought)

    rt1, gw1, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=999.0
    )
    sent_first = await rt1.maybe_proactive_bubble("group:888")
    await _flush_tasks()

    assert sent_first is True
    assert len(gw1.sent) == 1
    assert await storage.list_active_thoughts("group:888", clock.now()) == []
    assert "lt-strawberry-1" in redis_cache.used_cues

    # Simulate container restart & advance past 2h base cooldown
    clock.advance(hours=3)
    rt2, gw2, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=999.0
    )
    await rt2.start()
    try:
        sent_second = await rt2.maybe_proactive_bubble("group:888")
        assert sent_second is False
        assert len(gw2.sent) == 0
    finally:
        await rt2.stop()


@pytest.mark.asyncio
async def test_world_memory_persists_to_redis_and_never_resends_after_restart() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    now = clock.now()

    item = WorldContextItem(
        item_id="wm-tech-1",
        topic="新显卡发布",
        subjective_take="感觉又是一波空气卡",
        related_aliases=["阿澈"],
        created_at=now - timedelta(hours=2),
        expires_at=now + timedelta(days=5),
    )
    await storage.add_world_context(item)

    rt1, gw1, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=999.0
    )
    sent_first = await rt1.maybe_proactive_bubble("group:888")
    await _flush_tasks()

    assert sent_first is True
    assert len(gw1.sent) == 1
    assert "wm-tech-1" in redis_cache.used_cues
    assert redis_cache.used_cues["wm-tech-1"] == 14 * 86400

    # Simulate restart & advance past 2h cooldown -> WorldContextItem still valid in DB, but blocked by Redis
    clock.advance(hours=3)
    rt2, gw2, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=999.0
    )
    await rt2.start()
    try:
        sent_second = await rt2.maybe_proactive_bubble("group:888")
        assert sent_second is False
        assert len(gw2.sent) == 0
    finally:
        await rt2.stop()


@pytest.mark.asyncio
async def test_proactive_base_and_cold_cooldowns_persist_across_restart() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    now = clock.now()

    for idx in (1, 2):
        await storage.add_lingering_thought(
            LingeringThought(
                thought_id=f"lt-cd-{idx}",
                channel_id="group:888",
                thought_text=f"惦记事项 {idx}",
                evidence_excerpt="之前聊过",
                created_at=now - timedelta(hours=4),
                expires_at=now + timedelta(days=3),
            )
        )

    # 1. Verify 2h base cooldown persists on success
    rt1, gw1, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=999.0
    )
    assert await rt1.maybe_proactive_bubble("group:888") is True
    await _flush_tasks()
    assert len(gw1.sent) == 1
    assert "group:888" in redis_cache.cooldowns
    base_until_iso, base_ttl = redis_cache.cooldowns["group:888"]
    assert datetime.fromisoformat(base_until_iso) == now + timedelta(hours=2)
    assert base_ttl == 2 * 3600 + 60

    # Restart 1h later -> still blocked by restored 2h cooldown
    clock.advance(hours=1)
    rt2, gw2, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=0.0
    )
    await rt2.start()
    try:
        assert await rt2.maybe_proactive_bubble("group:888") is False
        assert len(gw2.sent) == 0

        # Advance 2h past base cooldown -> second thought fires, and cold-room feedback sets 12h cooldown
        clock.advance(hours=2)
        rt2._last_channel_activity["group:888"] = clock.now() - timedelta(hours=3)
        assert await rt2.maybe_proactive_bubble("group:888") is True
        await _flush_tasks()
        await asyncio.sleep(0.02)
        await _flush_tasks()
    finally:
        await rt2.stop()

    cold_until_iso, cold_ttl = redis_cache.cooldowns["group:888"]
    cold_until = datetime.fromisoformat(cold_until_iso)
    assert cold_until >= clock.now() + timedelta(hours=11, minutes=59)
    assert cold_ttl >= 12 * 3600

    # Add a 3rd thought and restart 4h later -> still blocked by restored 12h cold-room cooldown
    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="lt-cd-3",
            channel_id="group:888",
            thought_text="惦记事项 3",
            evidence_excerpt="之前聊过",
            created_at=clock.now(),
            expires_at=clock.now() + timedelta(days=3),
        )
    )
    clock.advance(hours=4)
    rt3, gw3, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="group:888", feedback_delay=999.0
    )
    await rt3.start()
    try:
        assert await rt3.maybe_proactive_bubble("group:888") is False
        assert len(gw3.sent) == 0
    finally:
        await rt3.stop()


@pytest.mark.asyncio
async def test_dm_channel_recognized_as_private_in_proactive_bubble() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    now = clock.now()

    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="lt-dm-1",
            channel_id="dm:12345",
            thought_text="问问私聊朋友今天怎么样",
            evidence_excerpt="昨晚私聊提到加班",
            created_at=now - timedelta(hours=4),
            expires_at=now + timedelta(days=3),
        )
    )

    rt, gw, spk = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, channel_id="dm:12345", feedback_delay=999.0
    )
    captured_channel_types: list[str] = []
    orig_speak = spk.speak

    async def _wrapped_speak(*args: Any, **kwargs: Any) -> Any:
        batch = kwargs["batch"]
        captured_channel_types.append(batch.events[0].channel_type)
        return await orig_speak(*args, **kwargs)

    spk.speak = _wrapped_speak  # type: ignore[method-assign]

    sent = await rt.maybe_proactive_bubble("dm:12345")
    await _flush_tasks()

    assert sent is True
    assert captured_channel_types == ["dm"]
    assert len(gw.sent) == 1
