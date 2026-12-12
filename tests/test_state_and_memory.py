"""Tests for global+local state isolation, circadian drift, and vitality memory."""

from datetime import datetime, timedelta, timezone

from echosea.domain.memory import (
    DynamicMeme,
    FeedbackOutcome,
    IdentityProfile,
    LingeringThought,
    MemeKind,
    WorldContextItem,
)
from echosea.domain.state import AgentState, GlobalState
from echosea.ports.clock import VirtualClock

TZ_CN = timezone(timedelta(hours=8))


def test_global_energy_drifts_with_circadian_clock() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 22, 0, tzinfo=TZ_CN))
    state = AgentState(global_state=GlobalState(energy=82.0, last_updated_at=clock.now()))

    # Fast-forward to 03:00 AM (sleep window)
    clock.advance(hours=5)
    state.get_channel("group-1", clock.now())
    assert state.global_state.energy < 25.0


def test_channel_mood_and_battery_are_isolated() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 20, 0, tzinfo=TZ_CN))
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=clock.now()))

    group_a = state.get_channel("group-A", clock.now())
    dm_01 = state.get_channel("dm-01", clock.now())

    # Group A suffers an awkward cold silence
    group_a.apply_interaction(mood_delta=-0.6, battery_delta=-55.0, now=clock.now())

    assert group_a.social_battery == 20.0
    assert group_a.mood < 0.0
    # DM channel stays unaffected
    assert dm_01.social_battery == 75.0
    assert dm_01.mood > 0.0


def test_dynamic_meme_vitality_natural_selection() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 15, 0, tzinfo=TZ_CN))
    meme = DynamicMeme(
        meme_id="m-1",
        scope_channel_id="group-A",
        kind=MemeKind.MEME,
        phrase="50块钱油葬",
        meaning_and_vibe="疯狂星期四变体抽象玩梗",
        vitality=50.0,
        last_triggered_at=clock.now(),
        created_at=clock.now(),
    )

    clock.advance(minutes=4)
    meme.apply_feedback(FeedbackOutcome.WARM, clock.now())
    assert meme.vitality == 58.0
    assert meme.positive_hits == 1

    # Neutral natural end incurs zero penalty
    clock.advance(minutes=10)
    meme.apply_feedback(FeedbackOutcome.NEUTRAL_END, clock.now())
    assert meme.vitality == 58.0

    # Awkward correction hits hard
    clock.advance(minutes=10)
    meme.apply_feedback(FeedbackOutcome.AWKWARD_CORRECTION, clock.now())
    assert meme.vitality == 33.0
    assert meme.negative_hits == 1

    # 10 days of silence decays vitality to zero
    clock.advance(days=10)
    meme.apply_time_decay(clock.now(), daily_decay=4.0)
    assert meme.vitality == 0.0


def test_world_context_and_lingering_thought_ttl() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 14, 0, tzinfo=TZ_CN))
    world_item = WorldContextItem(
        item_id="w-1",
        topic="Steam新游翻车",
        subjective_take="优化烂成这样还敢卖298，真当玩家是大冤种",
        created_at=clock.now(),
        expires_at=clock.now() + timedelta(hours=6),
    )
    thought = LingeringThought(
        thought_id="t-1",
        channel_id="group-A",
        thought_text="刚刷到那个优化稀烂的新游，突然想到01之前说想买",
        evidence_excerpt="Steam评论区多半差评",
        source="world_sense",
        created_at=clock.now(),
        expires_at=clock.now() + timedelta(hours=12),
    )
    profile = IdentityProfile(
        canonical_id="u-landou",
        primary_alias="蓝豆",
        nicknames=["豆子", "蓝豆豆"],
        updated_at=clock.now(),
    )

    assert profile.matches_alias("豆子")
    assert world_item.is_valid(clock.now())
    assert thought.is_active(clock.now())

    clock.advance(hours=7)
    assert not world_item.is_valid(clock.now())
    assert thought.is_active(clock.now())
