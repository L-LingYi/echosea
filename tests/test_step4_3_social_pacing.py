"""Step 4.3 tests: group social pacing, @other preservation, and circadian vibe transitions."""

from datetime import datetime, timedelta, timezone

import pytest

from echosea.cognition import (
    IdentityResolver,
    PromptLoader,
    SensoryBuffer,
    SpeakerEngine,
)
from echosea.cognition.context_formatter import format_subconscious_context
from echosea.cognition.sensory_buffer import SensoryBatch
from echosea.cognition.subconscious import SubconsciousThought
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import IdentityProfile
from echosea.domain.state import AgentState, ChannelState, CircadianConfig, GlobalState
from echosea.infra.adapters.onebot_parser import parse_message_content
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.llm import LLMRequest, LLMResponse

TZ_CN = timezone(timedelta(hours=8))


class _DummyGateway:
    def __init__(self) -> None:
        self.bubbles: list[OutgoingBubble] = []

    async def send_bubble(self, bubble: OutgoingBubble) -> None:
        self.bubbles.append(bubble)


class _DummyRouter:
    async def generate(self, req: LLMRequest) -> LLMResponse:
        return LLMResponse(text="", model="dummy")


def test_onebot_parser_preserves_at_other_and_tracks_ids() -> None:
    # Array segment format
    parsed_arr = parse_message_content(
        [
            {"type": "at", "data": {"qq": "123456789"}},
            {"type": "text", "data": {"text": " 今晚打瓦吗"}},
        ],
        self_id="999000",
    )
    assert not parsed_arr.mentioned_bot
    assert parsed_arr.at_user_ids == ["123456789"]
    assert "[@123456789]" in parsed_arr.text
    assert "今晚打瓦吗" in parsed_arr.text

    # CQ string format with @bot vs @other
    parsed_cq = parse_message_content(
        "[CQ:at,qq=987654321] 想你了",
        self_id="999000",
    )
    assert not parsed_cq.mentioned_bot
    assert parsed_cq.at_user_ids == ["987654321"]
    assert "[@987654321]" in parsed_cq.text

    parsed_bot = parse_message_content(
        "[CQ:at,qq=999000] 干嘛呢",
        self_id="999000",
    )
    assert parsed_bot.mentioned_bot is True
    assert parsed_bot.at_user_ids == []


@pytest.mark.asyncio
async def test_identity_resolver_rewrites_at_other_to_alias_or_short_id() -> None:
    now = datetime(2026, 12, 12, 15, 0, tzinfo=TZ_CN)
    storage = InMemoryStorage()
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-alan",
            primary_alias="阿蓝",
            platform_bindings={"qq:123456789": "阿蓝本蓝"},
            intimacy=0.75,
            updated_at=now,
        )
    )
    resolver = IdentityResolver(storage)

    ev = UnifiedEvent(
        event_id="e-at-1",
        event_type=EventType.MESSAGE,
        platform="qq",
        channel_id="group-1",
        channel_type="group",
        timestamp=now,
        text="[@123456789] [@987654321] 你们俩上线了没",
        raw_meta={
            "platform_user_id": "111222",
            "at_user_ids": ["123456789", "987654321"],
            "at_others": True,
        },
    )
    enriched = await resolver.enrich(ev, display_name="路人甲")
    assert "[@阿蓝]" in enriched.text
    assert "[@4321]" in enriched.text
    assert any(m.primary_alias == "阿蓝" for m in enriched.mentioned_entities)


@pytest.mark.asyncio
async def test_unsolicited_chime_in_does_not_activate_hot_thread_and_cues_cooldown() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 15, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    prompts = PromptLoader()
    buf = SensoryBuffer()
    speaker = SpeakerEngine(
        router=_DummyRouter(),
        gateway=_DummyGateway(),
        storage=storage,
        sensory_buffer=buf,
        clock=clock,
        prompts=prompts,
    )

    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=clock.now()))
    ev_other = UnifiedEvent(
        event_id="e-1",
        event_type=EventType.MESSAGE,
        platform="qq",
        channel_id="group-99",
        channel_type="group",
        timestamp=clock.now(),
        text="[@阿蓝] 今晚开黑吗",
        raw_meta={"platform_user_id": "111", "display_name": "小明", "at_others": True},
    )
    batch = SensoryBatch(channel_id="group-99", epoch=1, events=[ev_other], recent_history=[ev_other])
    thought = SubconsciousThought(monologue="插一句嘴", urge_delta=10, intent="speak")

    await speaker.commit_utterance(
        batch=batch, thought=thought, state=state, sent_bubbles=["带我一个"]
    )
    ch = state.get_channel("group-99", clock.now())
    assert not ch.is_in_active_thread(clock.now())
    assert ch.unanswered_chime_in is True

    # Next message is B replying to A (not addressing bot) -> context formatter warns to stay silent
    clock.advance(seconds=15)
    ev_followup = UnifiedEvent(
        event_id="e-2",
        event_type=EventType.MESSAGE,
        platform="qq",
        channel_id="group-99",
        channel_type="group",
        timestamp=clock.now(),
        text="[@小明] 来了来了，想你了",
        raw_meta={"platform_user_id": "222", "display_name": "阿蓝", "at_others": True},
    )
    ctx = format_subconscious_context(
        now=clock.now(),
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev_followup],
        recent_history=[ev_other, ev_followup],
        lessons=[],
        memes=[],
        world_items=[],
    )
    assert "上次插嘴暂无人接茬" in ctx
    assert "请保持沉默旁观" in ctx

    # When someone directly @s the bot, active thread lights up and unanswered_chime_in clears
    clock.advance(seconds=10)
    ev_direct = UnifiedEvent(
        event_id="e-3",
        event_type=EventType.MENTION,
        platform="qq",
        channel_id="group-99",
        channel_type="group",
        timestamp=clock.now(),
        text="小呆呆你也来？",
        raw_meta={"platform_user_id": "222", "display_name": "阿蓝"},
    )
    await speaker.commit_utterance(
        batch=SensoryBatch(channel_id="group-99", epoch=2, events=[ev_direct], recent_history=[ev_other, ev_followup, ev_direct]),
        thought=thought,
        state=state,
        sent_bubbles=["马上上号"],
    )
    ch2 = state.get_channel("group-99", clock.now())
    assert ch2.is_in_active_thread(clock.now()) is True
    assert ch2.unanswered_chime_in is False


def test_circadian_grogginess_late_night_and_slower_morning_recovery() -> None:
    circadian = CircadianConfig()

    # 1. Late night (02:30): drowsy vibe + mark_late_night_activity records today's date
    t_late = datetime(2026, 12, 12, 2, 30, tzinfo=TZ_CN)
    gs_late = GlobalState(energy=20.0, last_updated_at=t_late)
    gs_late.mark_late_night_activity(t_late)
    assert gs_late.last_late_night_wakeup_date == "2026-12-12"
    ch = ChannelState(channel_id="dm-1", last_updated_at=t_late)
    c_late = compile_constraints(gs_late, ch, is_direct_to_bot=True, now=t_late)
    assert "凌晨熬夜犯困" in c_late.vibe_guidance()

    # 2. Early morning (07:30) with low energy: morning grogginess without self-narration
    t_early = datetime(2026, 12, 12, 7, 30, tzinfo=TZ_CN)
    gs_early = GlobalState(energy=22.0, last_updated_at=t_early)
    c_early = compile_constraints(gs_early, ch, is_direct_to_bot=True, now=t_early)
    assert "起床气" in c_early.vibe_guidance()
    assert "绝不要自己解释" in c_early.vibe_guidance()

    # 3. Post-late-night morning (09:30 -> 10:30): slower recovery + sluggish vibe
    t_morn_start = datetime(2026, 12, 12, 9, 30, tzinfo=TZ_CN)
    t_morn_end = datetime(2026, 12, 12, 10, 30, tzinfo=TZ_CN)
    gs_normal = GlobalState(energy=30.0, last_updated_at=t_morn_start)
    gs_hangover = GlobalState(
        energy=30.0,
        last_late_night_wakeup_date="2026-12-12",
        last_updated_at=t_morn_start,
    )
    gs_normal.drift_to(t_morn_end, circadian)
    gs_hangover.drift_to(t_morn_end, circadian)
    assert gs_hangover.energy < gs_normal.energy

    c_hangover = compile_constraints(gs_hangover, ch, is_direct_to_bot=True, now=t_morn_end)
    assert "昨晚睡太晚还没完全缓过来" in c_hangover.vibe_guidance()
