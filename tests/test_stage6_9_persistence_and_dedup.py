from __future__ import annotations

import asyncio
import json
import logging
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
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import CorePersonaProposal
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.llm import LLMResponse

ROOT = Path(__file__).resolve().parents[1]


class MutableClock:
    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 12, 23, 15, 0, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


class FakeRedisCache:
    def __init__(self) -> None:
        self.controls: dict[str, Any] | None = None
        self.mutes: dict[str, tuple[dict[str, Any], int]] = {}

    async def save_runtime_controls(self, controls: dict[str, Any]) -> None:
        self.controls = dict(controls)

    async def load_runtime_controls(self) -> dict[str, Any] | None:
        return dict(self.controls) if self.controls is not None else None

    async def save_channel_mute(
        self, channel_id: str, payload: dict[str, Any], *, ttl_seconds: int
    ) -> None:
        self.mutes[channel_id] = (dict(payload), int(ttl_seconds))

    async def clear_channel_mute(self, channel_id: str) -> None:
        self.mutes.pop(channel_id, None)

    async def load_all_channel_mutes(self) -> dict[str, dict[str, Any]]:
        return {cid: dict(val[0]) for cid, val in self.mutes.items()}


class StubGateway:
    def __init__(self, *, fail_error: Exception | None = None) -> None:
        self.capabilities = SimpleNamespace(
            can_steal_sticker=False,
            can_qzone_post=False,
            can_qzone_browse=False,
        )
        self.shadow_mode = False
        self.sent: list[tuple[str, str]] = []
        self.fail_error = fail_error

    async def send_bubble(self, bubble: Any) -> str:
        if self.fail_error is not None:
            raise self.fail_error
        self.sent.append((bubble.channel_id, bubble.text))
        return f"msg-{len(self.sent)}"

    async def react_emoji(self, channel_id: str, event_id: str, emoji: str) -> None:
        return None


class ScriptedRouter:
    def __init__(
        self,
        *,
        json_response: dict[str, Any] | None = None,
        text_response: str = "今天确实有点冷",
    ) -> None:
        self.json_response = json_response or {
            "monologue": "老朋友问我冷不冷，随便搭一句",
            "urge_delta": 10,
            "intent": "speak",
            "reason": "chat",
        }
        self.text_response = text_response
        self.calls: list[Any] = []

    async def complete(self, req: Any) -> LLMResponse:
        self.calls.append(req)
        if getattr(req, "expect_json", False):
            return LLMResponse(
                text=json.dumps(self.json_response, ensure_ascii=False),
                parsed_json=dict(self.json_response),
            )
        return LLMResponse(text=self.text_response)


def _make_runtime(
    *,
    clock: MutableClock | None = None,
    redis_cache: FakeRedisCache | None = None,
    gateway: StubGateway | None = None,
    router: ScriptedRouter | None = None,
    shadow_mode: bool = False,
) -> tuple[EchoSeaRuntime, MutableClock, ScriptedRouter, InMemoryStorage, StubGateway]:
    clk = clock or MutableClock()
    store = InMemoryStorage()
    rtr = router or ScriptedRouter()
    gw = gateway or StubGateway()
    gw.shadow_mode = shadow_mode
    prompts = PromptLoader(ROOT / "config" / "prompts")
    buf = SensoryBuffer()
    resolver = IdentityResolver(store)
    sub = SubconsciousStream(
        router=rtr,
        storage=store,
        clock=clk,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    spk = SpeakerEngine(
        router=rtr,
        gateway=gw,
        storage=store,
        sensory_buffer=buf,
        clock=clk,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    fb = FeedbackObserver(router=rtr, storage=store, clock=clk, prompts=prompts)
    rt = EchoSeaRuntime(
        clock=clk,
        storage=store,
        gateway=gw,
        identity_resolver=resolver,
        sensory_buffer=buf,
        subconscious=sub,
        speaker=spk,
        feedback_observer=fb,
        router=rtr,
        state=AgentState(global_state=GlobalState(last_updated_at=clk.now(), energy=80.0)),
        redis_cache=redis_cache,
        guard=SimpleNamespace(enabled=True),
        debounce_override=0.0,
    )
    return rt, clk, rtr, store, gw


async def _flush_tasks() -> None:
    for _ in range(8):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_runtime_controls_persist_and_restore_on_start() -> None:
    redis_cache = FakeRedisCache()
    clock = MutableClock()

    rt1, *_ = _make_runtime(clock=clock, redis_cache=redis_cache, shadow_mode=False)
    rt1.update_runtime_controls(
        shadow_mode=True,
        qq_guard_enabled=False,
        qzone_enabled=True,
        proactive_bubble_enabled=True,
    )
    await _flush_tasks()

    assert redis_cache.controls == {
        "shadow_mode": True,
        "qq_guard_enabled": False,
        "qzone_enabled": True,
        "proactive_bubble_enabled": True,
    }

    rt2, *_ = _make_runtime(clock=clock, redis_cache=redis_cache, shadow_mode=False)
    await rt2.start()
    try:
        st = rt2.runtime_status()
        assert st["shadow_mode"] is True
        assert st["qq_guard_enabled"] is False
        assert st["qzone_enabled"] is True
        assert st["proactive_bubble_enabled"] is True
    finally:
        await rt2.stop()


@pytest.mark.asyncio
async def test_channel_mute_persist_restore_and_lift_ban() -> None:
    redis_cache = FakeRedisCache()
    clock = MutableClock()

    rt1, *_ = _make_runtime(clock=clock, redis_cache=redis_cache)
    ban_ev = UnifiedEvent(
        event_id="ban-1",
        event_type=EventType.SYSTEM,
        platform="qq",
        channel_id="group:999",
        channel_type="group",
        sender_id="10086",
        sender_name="管理员A",
        text="[系统事件] 禁言",
        timestamp=clock.now(),
        raw_meta={
            "notice_type": "group_ban",
            "sub_type": "ban",
            "target_user_id": "bot",
            "operator_id": "10086",
            "duration": 300,
            "is_whole_ban": False,
            "is_self_ban": True,
            "is_direct_to_bot": True,
        },
    )
    await rt1.on_event(ban_ev)
    await _flush_tasks()

    assert rt1.is_channel_muted("group:999") is True
    assert "group:999" in redis_cache.mutes
    _, ttl = redis_cache.mutes["group:999"]
    assert ttl == 360

    # Insert an already-expired mute into Redis to verify cleanup on start
    expired_until = (clock.now() - timedelta(seconds=10)).isoformat()
    redis_cache.mutes["group:old"] = ({"muted_until": expired_until}, 10)

    rt2, *_ = _make_runtime(clock=clock, redis_cache=redis_cache)
    await rt2.start()
    try:
        assert rt2.is_channel_muted("group:999") is True
        assert rt2.is_channel_muted("group:old") is False
        assert "group:old" not in redis_cache.mutes

        lift_ev = UnifiedEvent(
            event_id="lift-1",
            event_type=EventType.SYSTEM,
            platform="qq",
            channel_id="group:999",
            channel_type="group",
            sender_id="10086",
            sender_name="管理员A",
            text="[系统事件] 解禁",
            timestamp=clock.now(),
            raw_meta={
                "notice_type": "group_ban",
                "sub_type": "lift_ban",
                "target_user_id": "bot",
                "operator_id": "10086",
                "duration": 0,
                "is_whole_ban": False,
                "is_self_ban": True,
                "is_direct_to_bot": True,
            },
        )
        await rt2.on_event(lift_ev)
        await _flush_tasks()

        assert rt2.is_channel_muted("group:999") is False
        assert "group:999" not in redis_cache.mutes
    finally:
        await rt2.stop()


@pytest.mark.asyncio
async def test_send_bubble_result_120_triggers_short_mute_and_proper_classification(
    caplog: pytest.LogCaptureFixture,
) -> None:
    redis_cache = FakeRedisCache()
    clock = MutableClock()
    gw = StubGateway(fail_error=RuntimeError("OneBot send_group_msg failed: result=120"))
    rt, *_ = _make_runtime(clock=clock, redis_cache=redis_cache, gateway=gw)

    ev = UnifiedEvent(
        event_id="msg-120",
        event_type=EventType.MESSAGE,
        platform="qq",
        channel_id="group:120120",
        channel_type="group",
        sender_id="u1",
        sender_name="老朋友",
        text="呆呆今天冷不冷",
        timestamp=clock.now(),
        raw_meta={"is_direct_to_bot": True},
    )

    with caplog.at_level(logging.WARNING):
        await rt.on_event(ev)
        await asyncio.sleep(0.08)
        await _flush_tasks()

    assert rt.is_channel_muted("group:120120") is True
    assert "group:120120" in redis_cache.mutes
    assert any("发送受阻/疑似禁言" in rec.message for rec in caplog.records)
    assert not any("empty_model_output" in rec.message for rec in caplog.records)

    # Ensure fallback never shortens an existing longer mute
    longer_until = clock.now() + timedelta(seconds=3600)
    rt._channel_muted_until["group:120120"] = longer_until
    kept = rt._apply_short_mute_fallback("group:120120", clock.now(), seconds=600)
    assert kept == longer_until


@pytest.mark.asyncio
async def test_dreamer_injects_approved_proposals_into_prompt() -> None:
    storage = InMemoryStorage()
    clock = MutableClock()
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="prop-approved-1",
            proposed_change="被熟人调侃时先接梗自嘲，别急着反击",
            rationale="近期群聊反馈自然",
            status="approved",
            created_at=clock.now(),
        )
    )

    router = ScriptedRouter(
        json_response={
            "day_summary": "群里闲聊了几句",
            "episodes": [],
            "memes": [],
            "identity_updates": [],
            "core_persona_proposal": None,
        }
    )
    prompts = PromptLoader(ROOT / "config" / "prompts")
    dreamer = DreamConsolidator(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
    )
    events = [
        UnifiedEvent(
            event_id="e1",
            event_type=EventType.MESSAGE,
            platform="qq",
            channel_id="group:777",
            channel_type="group",
            sender_id="u1",
            sender_name="阿明",
            text="呆呆你今天怎么又睡懒觉",
            timestamp=clock.now(),
        ),
        UnifiedEvent(
            event_id="bot-e2",
            event_type=EventType.MESSAGE,
            platform="qq",
            channel_id="group:777",
            channel_type="group",
            sender_id="bot",
            sender_name="小呆呆",
            text="被窝封印太强了起不来",
            timestamp=clock.now(),
        ),
    ]

    report = await dreamer.consolidate(
        channel_id="group:777",
        day_events=events,
    )
    assert report.proposal_added is None
    assert len(router.calls) == 1
    user_prompt = router.calls[0].user_prompt
    assert "[当前已生效的长期人设提案]" in user_prompt
    assert "被熟人调侃时先接梗自嘲，别急着反击" in user_prompt
