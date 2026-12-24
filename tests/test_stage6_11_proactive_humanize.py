from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import LingeringThought
from echosea.domain.state import AgentState, ChannelState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.llm import BrainChannel, LLMResponse

ROOT = Path(__file__).resolve().parents[1]


class MutableClock:
    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 12, 24, 14, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


class FakeRedisCache:
    def __init__(self) -> None:
        self.used_cues: dict[str, int] = {}
        self.cooldowns: dict[str, tuple[str, int]] = {}
        self.awaiting_human: set[str] = set()
        self.last_dream_date: str = ""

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

    async def set_proactive_awaiting_human(self, channel_id: str) -> None:
        self.awaiting_human.add(channel_id)

    async def clear_proactive_awaiting_human(self, channel_id: str) -> None:
        self.awaiting_human.discard(channel_id)

    async def load_all_proactive_awaiting_human(self) -> set[str]:
        return set(self.awaiting_human)

    async def save_last_dream_date(self, date_str: str, *, ttl_seconds: int = 48 * 3600) -> None:
        self.last_dream_date = str(date_str)

    async def load_last_dream_date(self) -> str:
        return self.last_dream_date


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


class ProactiveGateRouter:
    def __init__(
        self,
        *,
        gate_responses: list[dict[str, Any]] | None = None,
        speaker_text: str = "昨晚烧退了吗，好点没",
    ) -> None:
        self.gate_responses = list(gate_responses or [{"should_speak": True, "monologue": "顺口问问他退烧没"}])
        self.speaker_text = speaker_text
        self.calls: list[Any] = []

    async def complete(self, req: Any) -> LLMResponse:
        self.calls.append(req)
        if req.channel == BrainChannel.SUBCONSCIOUS and getattr(req, "expect_json", False):
            if "潜意识直觉把关器" in (req.system_prompt or ""):
                payload = self.gate_responses.pop(0) if self.gate_responses else {"should_speak": False, "monologue": ""}
                return LLMResponse(text=json.dumps(payload, ensure_ascii=False), parsed_json=payload)
            payload = {"monologue": "看看", "urge_delta": 0, "intent": "silent", "reason": "test"}
            return LLMResponse(text=json.dumps(payload, ensure_ascii=False), parsed_json=payload)
        return LLMResponse(text=self.speaker_text)


def _make_runtime(
    *,
    clock: MutableClock,
    storage: InMemoryStorage,
    redis_cache: FakeRedisCache,
    router: ProactiveGateRouter,
    channel_id: str = "group:611",
) -> tuple[EchoSeaRuntime, StubGateway, SpeakerEngine]:
    gw = StubGateway()
    prompts = PromptLoader(ROOT / "config" / "prompts")
    buf = SensoryBuffer()
    resolver = IdentityResolver(storage)
    sub = SubconsciousStream(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    spk = SpeakerEngine(
        router=router,
        gateway=gw,
        storage=storage,
        sensory_buffer=buf,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    fb = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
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
        router=router,
        state=state,
        redis_cache=redis_cache,
        proactive_bubble_enabled=True,
        debounce_override=0.0,
    )
    rt._feedback_delay = 999.0
    return rt, gw, spk


async def _flush_tasks() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_dreamer_skips_zero_human_day_no_self_echo() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    router = ProactiveGateRouter()
    prompts = PromptLoader(ROOT / "config" / "prompts")
    dreamer = DreamConsolidator(router=router, storage=storage, clock=clock, prompts=prompts)
    now = clock.now()

    bot_only_events = [
        UnifiedEvent(
            event_id="bot-1",
            event_type=EventType.MESSAGE,
            platform="qq",
            channel_id="group:quiet",
            channel_type="group",
            timestamp=now,
            text="上次说的草莓扔了没",
            sender=IdentitySnapshot(canonical_id="bot-daidai", primary_alias="小呆呆", display_name="小呆呆", intimacy=1.0),
        ),
        UnifiedEvent(
            event_id="proactive-abc",
            event_type=EventType.MESSAGE,
            platform="qq",
            channel_id="group:quiet",
            channel_type="group",
            timestamp=now,
            text="自言自语冒泡",
        ),
        UnifiedEvent(
            event_id="sys-1",
            event_type=EventType.SYSTEM,
            platform="qq",
            channel_id="group:quiet",
            channel_type="group",
            timestamp=now,
            text="[系统事件] 某人入群",
        ),
    ]

    report = await dreamer.consolidate(channel_id="group:quiet", day_events=bot_only_events)
    assert report.episodes_added == []
    assert report.thoughts_added == []
    assert report.proposal_added is None
    assert len(router.calls) == 0


@pytest.mark.asyncio
async def test_proactive_awaiting_human_persists_across_restart_and_clears_on_human_msg() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    now = clock.now()

    for idx in (1, 2):
        await storage.add_lingering_thought(
            LingeringThought(
                thought_id=f"lt-ah-{idx}",
                channel_id="group:611",
                thought_text=f"阿澈昨晚发烧，顺口问问情况 {idx}",
                evidence_excerpt="昨晚发烧38.5",
                created_at=now - timedelta(hours=4),
                expires_at=now + timedelta(days=3),
            )
        )

    router1 = ProactiveGateRouter(
        gate_responses=[{"should_speak": True, "monologue": "顺口问问阿澈今天退烧没"}]
    )
    rt1, gw1, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, router=router1, channel_id="group:611"
    )
    assert await rt1.maybe_proactive_bubble("group:611") is True
    await _flush_tasks()
    assert len(gw1.sent) == 1
    assert "group:611" in redis_cache.awaiting_human

    # Restart 4h later (past 2h cooldown), still NO human reply -> must NOT send second bubble
    clock.advance(hours=4)
    router2 = ProactiveGateRouter(
        gate_responses=[{"should_speak": True, "monologue": "再问一句"}]
    )
    rt2, gw2, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, router=router2, channel_id="group:611"
    )
    await rt2.start()
    try:
        assert "group:611" in rt2._proactive_awaiting_human
        assert await rt2.maybe_proactive_bubble("group:611") is False
        assert len(gw2.sent) == 0

        # Real human sends a message -> clears awaiting_human
        human_ev = UnifiedEvent(
            event_id="msg-human-1",
            event_type=EventType.MESSAGE,
            platform="qq",
            channel_id="group:611",
            channel_type="group",
            timestamp=clock.now(),
            text="好多了，今天退烧了",
            raw_meta={"platform_user_id": "u-ache", "display_name": "阿澈"},
        )
        await rt2.on_event(human_ev)
        await _flush_tasks()
        assert "group:611" not in rt2._proactive_awaiting_human
        assert "group:611" not in redis_cache.awaiting_human

        # Advance past idle window -> now allowed to proactively bubble again
        clock.advance(hours=2)
        assert await rt2.maybe_proactive_bubble("group:611") is True
        await _flush_tasks()
        assert len(gw2.sent) == 1
    finally:
        await rt2.stop()


@pytest.mark.asyncio
async def test_subconscious_gate_skips_forced_cue_and_uses_natural_monologue() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    now = clock.now()

    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="lt-stale-joke",
            channel_id="group:611",
            thought_text="调侃草莓发霉长毛的旧梗",
            evidence_excerpt="草莓放冰箱长毛了",
            created_at=now - timedelta(hours=3),
            expires_at=now + timedelta(days=3),
        )
    )
    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="lt-real-care",
            channel_id="group:611",
            thought_text="阿澈昨晚发烧38.5，不知道今天退烧没",
            evidence_excerpt="昨晚发烧38.5有点难受",
            created_at=now - timedelta(hours=5),
            expires_at=now + timedelta(days=3),
        )
    )

    router = ProactiveGateRouter(
        gate_responses=[
            {"should_speak": False, "monologue": "", "reason": "旧梗硬聊太突兀"},
            {"should_speak": True, "monologue": "阿澈昨晚说发烧了，顺口问下今天好点没"},
        ]
    )
    rt, gw, spk = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, router=router, channel_id="group:611"
    )
    captured_thoughts: list[tuple[str, str]] = []
    orig_speak = spk.speak

    async def _spy_speak(*args: Any, **kwargs: Any) -> Any:
        captured_thoughts.append((kwargs["thought"].monologue, kwargs["formatted_context"]))
        return await orig_speak(*args, **kwargs)

    spk.speak = _spy_speak  # type: ignore[method-assign]

    # 1. Stale joke rejected by subconscious -> consumed, speaker NOT called
    sent1 = await rt.maybe_proactive_bubble("group:611")
    await _flush_tasks()
    assert sent1 is False
    assert len(gw.sent) == 0
    assert len(captured_thoughts) == 0
    assert "lt-stale-joke" in redis_cache.used_cues
    active_after_1 = await storage.list_active_thoughts("group:611", clock.now())
    assert [t.thought_id for t in active_after_1] == ["lt-real-care"]

    # 2. Real care approved by subconscious -> natural monologue without rigid prefix
    sent2 = await rt.maybe_proactive_bubble("group:611")
    await _flush_tasks()
    assert sent2 is True
    assert len(gw.sent) == 1
    assert len(captured_thoughts) == 1
    mono, ctx = captured_thoughts[0]
    assert mono == "阿澈昨晚说发烧了，顺口问下今天好点没"
    assert "突然想起之前惦记的事" not in mono
    assert "突然想起之前惦记的事" not in ctx


@pytest.mark.asyncio
async def test_last_dream_date_persistence_and_auto_identity_nicknames() -> None:
    clock = MutableClock()
    storage = InMemoryStorage()
    redis_cache = FakeRedisCache()
    router = ProactiveGateRouter()

    # 1. Persist last_dream_date and verify restore on start()
    await redis_cache.save_last_dream_date("2026-12-24")
    rt, _, _ = _make_runtime(
        clock=clock, storage=storage, redis_cache=redis_cache, router=router, channel_id="group:611"
    )
    await rt.start()
    try:
        assert rt._last_dream_date == "2026-12-24"

        # 2. Auto-created identity populates nicknames=[alias]
        ev = UnifiedEvent(
            event_id="auto-id-1",
            event_type=EventType.MESSAGE,
            platform="qq",
            channel_id="group:611",
            channel_type="group",
            timestamp=clock.now(),
            text="你好呀小呆呆",
            raw_meta={"platform_user_id": "998877", "display_name": "小星"},
        )
        # Trigger threshold: two_way=True twice
        await rt._maybe_auto_create_identity(ev, clock.now(), two_way=True)
        prof = await rt._maybe_auto_create_identity(ev, clock.now(), two_way=True)
        assert prof is not None
        assert prof.primary_alias == "小星"
        assert prof.nicknames == ["小星"]
    finally:
        await rt.stop()
