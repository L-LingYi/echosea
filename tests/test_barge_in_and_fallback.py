"""Tests for multi-bubble barge-in interruption and Two-Phase tool fallback."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from echosea.cognition import (
    PromptLoader,
    SensoryBuffer,
    SpeakerEngine,
    SubconsciousThought,
    ToolResponseSession,
)
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.llm import LLMRequest, LLMResponse

TZ_CN = timezone(timedelta(hours=8))


class StaticRouter:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(text="", parsed_json=self._payload, model_used="mock")


class RecordingGateway:
    def __init__(self) -> None:
        self.bubbles: list[OutgoingBubble] = []

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        self.bubbles.append(bubble)
        return f"m-{len(self.bubbles)}"

    async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> None:
        pass


@pytest.mark.asyncio
async def test_speaker_barge_in_halts_remaining_bubbles() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 20, 0, tzinfo=TZ_CN))
    buf = SensoryBuffer()
    gw = RecordingGateway()
    storage = InMemoryStorage()
    user = IdentitySnapshot(canonical_id="u-1", display_name="阿明", primary_alias="阿明")

    ev1 = UnifiedEvent(
        event_id="e-1",
        event_type=EventType.MESSAGE,
        platform="cli",
        channel_id="g-1",
        channel_type="group",
        timestamp=clock.now(),
        sender=user,
        text="今晚吃啥",
    )
    buf.push(ev1)
    batch = buf.drain("g-1")
    assert batch is not None

    # Simulate a new group message arriving while bot pauses before bubble #2
    async def simulate_interrupt(_bubble: str) -> None:
        clock.advance(seconds=1)
        buf.push(
            UnifiedEvent(
                event_id="e-2",
                event_type=EventType.MESSAGE,
                platform="cli",
                channel_id="g-1",
                channel_type="group",
                timestamp=clock.now(),
                sender=user,
                text="算了我已经点完烧烤了",
            )
        )

    speaker = SpeakerEngine(
        router=StaticRouter({"bubbles": ["先别急", "我推荐去吃火锅", "或者楼下那家面"]}),
        gateway=gw,
        storage=storage,
        sensory_buffer=buf,
        clock=clock,
        prompts=PromptLoader(),
        typing_pause_fn=simulate_interrupt,
    )
    state = AgentState(global_state=GlobalState(energy=85.0, last_updated_at=clock.now()))
    thought = SubconsciousThought(monologue="火锅不错", intent="speak")

    res = await speaker.speak(
        batch=batch, thought=thought, formatted_context="ctx", state=state
    )
    assert res.interrupted is True
    assert res.sent_bubbles == ["先别急"]
    assert res.dropped_by_barge_in == ["我推荐去吃火锅", "或者楼下那家面"]


@pytest.mark.asyncio
async def test_tool_session_guarantees_fallback_on_timeout_and_error() -> None:
    gw = RecordingGateway()

    async def slow_search() -> list[str]:
        await asyncio.sleep(0.5)
        return ["never_reached"]

    async with ToolResponseSession(gateway=gw, channel_id="g-1") as session:
        await session.send_filler("等我翻翻最近的新游单子")
        data = await session.run_tool(slow_search(), timeout_seconds=0.05)
        if data:
            await session.send_final("找到了")

    assert session.result.filler_sent is True
    assert session.result.fallback_sent is True
    assert session.result.error_reason == "timeout"
    assert len(gw.bubbles) == 2
    assert gw.bubbles[0].is_filler is True
    assert gw.bubbles[1].is_fallback is True


@pytest.mark.asyncio
async def test_tool_session_no_duplicate_fallback_when_final_sent() -> None:
    gw = RecordingGateway()

    async def fast_search() -> list[str]:
        return ["Hades II"]

    async with ToolResponseSession(gateway=gw, channel_id="g-1") as session:
        await session.send_filler("等我翻一下")
        data = await session.run_tool(fast_search(), timeout_seconds=1.0)
        if data:
            await session.send_final(f"翻到了：{data[0]}")

    assert session.result.final_sent is True
    assert session.result.fallback_sent is False
    assert len(gw.bubbles) == 2
    assert gw.bubbles[1].is_fallback is False
