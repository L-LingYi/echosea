from __future__ import annotations

import asyncio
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
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import IdentityProfile, ScheduledCommitment
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.adapters.onebot_parser import parse_onebot_payload
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.llm import LLMResponse

ROOT = Path(__file__).resolve().parents[1]


class MutableClock:
    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


class CountingRouter:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    async def complete(self, req: Any) -> LLMResponse:
        self.calls.append(req)
        if getattr(req, "expect_json", False):
            return LLMResponse(
                text='{"monologue":"刚放出来先瞅一眼","urge_delta":2,"intent":"silent","reason":"test"}',
                parsed_json={
                    "monologue": "刚放出来先瞅一眼",
                    "urge_delta": 2,
                    "intent": "silent",
                    "reason": "test",
                },
            )
        return LLMResponse(text="哼，关我小黑屋是吧")


class StubGateway:
    def __init__(self, members: dict[str, list[dict[str, str]]] | None = None) -> None:
        self.capabilities = SimpleNamespace(can_steal_sticker=False)
        self.sent: list[tuple[str, str]] = []
        self._members = members or {}

    async def send_bubble(
        self, channel_id: str, text: str, reply_to_event_id: str | None = None
    ) -> str:
        self.sent.append((channel_id, text))
        return f"msg-{len(self.sent)}"

    async def get_group_member_list(self, group_id: str) -> list[dict[str, str]]:
        return list(self._members.get(str(group_id), []))


def _make_runtime(
    *,
    now: datetime | None = None,
    storage: InMemoryStorage | None = None,
    gateway: StubGateway | None = None,
) -> tuple[EchoSeaRuntime, MutableClock, CountingRouter, InMemoryStorage, StubGateway]:
    start = now or datetime(2026, 12, 17, 14, 0, 0, tzinfo=timezone.utc)
    clock = MutableClock(start)
    store = storage or InMemoryStorage()
    router = CountingRouter()
    gw = gateway or StubGateway()
    prompts = PromptLoader(ROOT / "config" / "prompts")
    buf = SensoryBuffer()
    resolver = IdentityResolver(store)
    sub = SubconsciousStream(
        router=router,
        storage=store,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    spk = SpeakerEngine(
        router=router,
        gateway=gw,
        storage=store,
        sensory_buffer=buf,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
    )
    fb = FeedbackObserver(router=router, storage=store, clock=clock, prompts=prompts)
    rt = EchoSeaRuntime(
        clock=clock,
        storage=store,
        gateway=gw,
        identity_resolver=resolver,
        sensory_buffer=buf,
        subconscious=sub,
        speaker=spk,
        feedback_observer=fb,
        router=router,
        state=AgentState(global_state=GlobalState(last_updated_at=start, energy=80.0)),
        debounce_override=0.0,
    )
    return rt, clock, router, store, gw


def _parse(payload: dict[str, Any], *, now: datetime, self_id: str):
    return parse_onebot_payload({**payload, 'self_id': self_id}, platform='qq', now=now)


def test_parse_onebot_group_ban_variants():
    now = datetime(2026, 12, 17, 14, 0, 0, tzinfo=timezone.utc)

    # 1. Single-target self ban
    ev, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 10001,
            "user_id": 888888,
            "operator_id": 12345678,
            "duration": 300,
        },
        now=now,
        self_id="888888",
    )
    assert ev is not None
    assert ev.event_type == EventType.SYSTEM
    assert ev.channel_id == "group:10001"
    assert ev.raw_meta["notice_type"] == "group_ban"
    assert ev.raw_meta["sub_type"] == "ban"
    assert ev.raw_meta["duration"] == 300
    assert ev.raw_meta["is_whole_ban"] is False
    assert ev.raw_meta["is_self_ban"] is True
    assert ev.raw_meta["is_direct_to_bot"] is True
    assert "5分钟" in ev.text

    # 2. Single-target self lift_ban
    ev_lift, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "lift_ban",
            "group_id": 10001,
            "user_id": 888888,
            "operator_id": 12345678,
            "duration": 0,
        },
        now=now,
        self_id="888888",
    )
    assert ev_lift is not None
    assert ev_lift.raw_meta["sub_type"] == "lift_ban"
    assert ev_lift.raw_meta["is_self_ban"] is True
    assert ev_lift.raw_meta["is_whole_ban"] is False
    assert "解除了你的禁言" in ev_lift.text

    # 3. Whole-group ban (user_id == 0)
    ev_whole, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 10001,
            "user_id": 0,
            "operator_id": 12345678,
            "duration": 0,
        },
        now=now,
        self_id="888888",
    )
    assert ev_whole is not None
    assert ev_whole.raw_meta["is_whole_ban"] is True
    assert ev_whole.raw_meta["is_self_ban"] is True
    assert ev_whole.raw_meta["is_direct_to_bot"] is True
    assert "全员禁言" in ev_whole.text

    # 4. Third-party ban
    ev_other, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 10001,
            "user_id": 55566677,
            "operator_id": 12345678,
            "duration": 600,
        },
        now=now,
        self_id="888888",
    )
    assert ev_other is not None
    assert ev_other.raw_meta["is_whole_ban"] is False
    assert ev_other.raw_meta["is_self_ban"] is False
    assert ev_other.raw_meta["is_direct_to_bot"] is False
    assert "10分钟" in ev_other.text


@pytest.mark.asyncio
async def test_mute_silent_guard_records_day_events_skips_llm_and_defers_commitments():
    rt, clock, router, store, gw = _make_runtime()
    await store.upsert_identity(
        IdentityProfile(
            canonical_id="u-close",
            primary_alias="阿星",
            platform_bindings={"qq:1110001": "阿星"},
            intimacy=0.80,
            updated_at=clock.now(),
        )
    )

    # 1. Self ban for 5 minutes (300s)
    ban_ev, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 20001,
            "user_id": 999999,
            "operator_id": 1110001,
            "duration": 300,
        },
        now=clock.now(),
        self_id="999999",
    )
    assert ban_ev is not None
    await rt.on_event(ban_ev)
    assert rt.is_channel_muted("group:20001") is True
    assert rt._day_events["group:20001"][-1].text == "[系统：你被 阿星 禁言了 5分钟]"
    assert len(router.calls) == 0

    # 2. Group message arrives during mute -> recorded in day_events, ZERO LLM calls
    chat_ev = UnifiedEvent(
        event_id="m-during-mute",
        event_type=EventType.MENTION,
        platform="qq",
        channel_id="group:20001",
        channel_type="group",
        timestamp=clock.advance(seconds=30),
        text="小呆呆怎么不说话啦哈哈哈",
        raw_meta={"platform_user_id": "1110001", "display_name": "阿星"},
    )
    await rt.on_event(chat_ev)
    await asyncio.sleep(0.05)
    assert any(e.event_id == "m-during-mute" for e in rt._day_events["group:20001"])
    assert len(router.calls) == 0

    # 3. Due commitment during mute -> skipped, not sent, remains pending
    cm = ScheduledCommitment(
        id="cm-muted-1",
        channel_id="group:20001",
        instigator_id="u-close",
        instigator_alias="阿星",
        target_alias="阿星",
        action_summary="喊他喝水",
        due_at=clock.now() - timedelta(seconds=10),
        created_at=clock.now() - timedelta(minutes=10),
    )
    await store.add_commitment(cm)
    cm_results = await rt.run_due_commitments_now()
    assert cm_results == []
    assert gw.sent == []
    assert len(router.calls) == 0
    still_pending = await store.list_commitments(channel_id="group:20001", status="pending")
    assert len(still_pending) == 1

    # 4. Single-target self lift_ban -> clears mute and runs 1 subconscious evaluation
    clock.advance(seconds=90)
    lift_ev, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "lift_ban",
            "group_id": 20001,
            "user_id": 999999,
            "operator_id": 1110001,
            "duration": 0,
        },
        now=clock.now(),
        self_id="999999",
    )
    assert lift_ev is not None
    await rt.on_event(lift_ev)
    await asyncio.sleep(0.05)
    assert rt.is_channel_muted("group:20001") is False
    assert rt._day_events["group:20001"][-1].text == "[系统：阿星 解除了你的禁言]"
    assert len(router.calls) == 1


@pytest.mark.asyncio
async def test_intimacy_gradients_floor_cooldown_whole_ban_and_rescue():
    gw = StubGateway(
        members={
            "30001": [{"user_id": "7770009", "card": "热心群管", "nickname": "群管小王"}]
        }
    )
    rt, clock, router, store, _ = _make_runtime(gateway=gw)

    # Close friend (0.72), regular (0.40), rescuer (0.60)
    await store.upsert_identity(
        IdentityProfile(
            canonical_id="u-close",
            primary_alias="阿星",
            platform_bindings={"qq:1001": "阿星"},
            intimacy=0.72,
            updated_at=clock.now(),
        )
    )
    await store.upsert_identity(
        IdentityProfile(
            canonical_id="u-normal",
            primary_alias="老李",
            platform_bindings={"qq:1002": "老李"},
            intimacy=0.40,
            updated_at=clock.now(),
        )
    )
    await store.upsert_identity(
        IdentityProfile(
            canonical_id="u-rescuer",
            primary_alias="小青",
            platform_bindings={"qq:1003": "小青"},
            intimacy=0.60,
            updated_at=clock.now(),
        )
    )

    # 1. Close friend short ban (300s <= 600s): 0.72 -> 0.70, energy 80 -> 75
    ev1, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 999999,
            "operator_id": 1001,
            "duration": 300,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev1)
    p_close = await store.get_identity("u-close")
    assert p_close is not None and p_close.intimacy == pytest.approx(0.70)
    assert rt.state.global_state.energy == pytest.approx(75.0)

    # 2. Same operator bans again within 5 min -> cooldown prevents double deduction, still logged
    clock.advance(seconds=60)
    ev1_dup, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 999999,
            "operator_id": 1001,
            "duration": 7200,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev1_dup)
    p_close = await store.get_identity("u-close")
    assert p_close is not None and p_close.intimacy == pytest.approx(0.70)
    assert len(rt._day_events["group:30001"]) == 2

    # 3. Different person (u-rescuer) lifts ban early -> +0.02 (0.60 -> 0.62)
    clock.advance(seconds=30)
    ev_rescue, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "lift_ban",
            "group_id": 30001,
            "user_id": 999999,
            "operator_id": 1003,
            "duration": 0,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev_rescue)
    p_rescuer = await store.get_identity("u-rescuer")
    assert p_rescuer is not None and p_rescuer.intimacy == pytest.approx(0.62)
    assert rt._day_events["group:30001"][-1].sender is not None
    assert rt._day_events["group:30001"][-1].sender.intimacy == pytest.approx(0.62)

    # 4. Repeated long bans by originally close friend (>5m apart) stop at soft floor 0.55
    for _ in range(5):
        clock.advance(minutes=6)
        ev_long, _ = _parse(
            {
                "post_type": "notice",
                "notice_type": "group_ban",
                "sub_type": "ban",
                "group_id": 30001,
                "user_id": 999999,
                "operator_id": 1001,
                "duration": 7200,
            },
            now=clock.now(),
            self_id="999999",
        )
        await rt.on_event(ev_long)
    p_close = await store.get_identity("u-close")
    assert p_close is not None and p_close.intimacy == pytest.approx(0.55)

    # 5. Normal user medium ban (1800s): 0.40 -> 0.32; then >5m long ban (7200s): 0.32 -> 0.20
    clock.advance(minutes=1)
    ev_med, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 999999,
            "operator_id": 1002,
            "duration": 1800,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev_med)
    p_norm = await store.get_identity("u-normal")
    assert p_norm is not None and p_norm.intimacy == pytest.approx(0.32)

    clock.advance(minutes=6)
    ev_norm_long, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 999999,
            "operator_id": 1002,
            "duration": 7200,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev_norm_long)
    p_norm = await store.get_identity("u-normal")
    assert p_norm is not None and p_norm.intimacy == pytest.approx(0.20)

    # 6. Whole-group ban does NOT deduct operator intimacy, and whole lift_ban does NOT trigger LLM
    router.calls.clear()
    clock.advance(minutes=10)
    ev_whole, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 0,
            "operator_id": 1002,
            "duration": 0,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev_whole)
    assert rt.is_channel_muted("group:30001") is True
    p_norm = await store.get_identity("u-normal")
    assert p_norm is not None and p_norm.intimacy == pytest.approx(0.20)

    ev_whole_lift, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "lift_ban",
            "group_id": 30001,
            "user_id": 0,
            "operator_id": 1002,
            "duration": 0,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev_whole_lift)
    await asyncio.sleep(0.05)
    assert rt.is_channel_muted("group:30001") is False
    assert len(router.calls) == 0

    # 7. Unprofiled admin resolves via get_group_member_list cache and is NOT auto-created in storage
    ev_unprofiled, _ = _parse(
        {
            "post_type": "notice",
            "notice_type": "group_ban",
            "sub_type": "ban",
            "group_id": 30001,
            "user_id": 999999,
            "operator_id": 7770009,
            "duration": 60,
        },
        now=clock.now(),
        self_id="999999",
    )
    await rt.on_event(ev_unprofiled)
    assert rt._day_events["group:30001"][-1].text == "[系统：你被 热心群管 禁言了 1分钟]"
    assert await store.resolve_identity("qq", "7770009") is None
