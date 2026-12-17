"""Tests for FeedbackObserver, WorldSenseEngine, and DreamConsolidator."""

from datetime import datetime, timedelta, timezone

import pytest

from echosea.cognition import (
    DreamConsolidator,
    FeedbackObserver,
    PromptLoader,
    WorldSenseEngine,
)
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import (
    CorePersonaProposal,
    DynamicMeme,
    FeedbackOutcome,
    MemeKind,
    UtteranceFeedback,
)
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.mock_web import MockWebSense
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import LLMRequest, LLMResponse
from echosea.ports.web import FeedItem

TZ_CN = timezone(timedelta(hours=8))


class QueueRouter:
    def __init__(self, payloads: list[dict]) -> None:
        self._payloads = list(payloads)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(text="", parsed_json=self._payloads.pop(0), model_used="mock")


@pytest.mark.asyncio
async def test_feedback_observer_four_state_attribution_and_meme_vitality() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 20, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    prompts = PromptLoader()
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=clock.now()))

    meme = DynamicMeme(
        meme_id="m-1",
        scope_channel_id="g-1",
        kind=MemeKind.MEME,
        phrase="抽象梗",
        meaning_and_vibe="群内常用梗",
        vitality=50.0,
        last_triggered_at=clock.now(),
        created_at=clock.now(),
    )
    await storage.upsert_meme(meme)

    utt = UtteranceFeedback(
        utterance_id="u-1",
        channel_id="g-1",
        bot_bubbles=["来一句抽象梗"],
        used_meme_ids=["m-1"],
        inner_monologue="试试接个梗",
        state_snapshot={"energy": 80.0},
        created_at=clock.now(),
    )

    # 1) neutral_end -> zero penalty
    clock.advance(minutes=4)
    obs_neutral = FeedbackObserver(
        router=QueueRouter([{"outcome": "neutral_end", "lesson_note": ""}]),
        storage=storage,
        clock=clock,
        prompts=prompts,
    )
    res_n = await obs_neutral.evaluate(utterance=utt, follow_up_events=[], state=state)
    assert res_n.outcome == FeedbackOutcome.NEUTRAL_END
    assert res_n.delta_battery == 0.0
    assert (await storage.list_active_memes("g-1"))[0].vitality == 50.0

    # 2) awkward_correction -> strong pain + lesson stored + vitality -25
    clock.advance(minutes=5)
    obs_awk = FeedbackObserver(
        router=QueueRouter(
            [{"outcome": "awkward_correction", "lesson_note": "没看懂上下文别硬接"}]
        ),
        storage=storage,
        clock=clock,
        prompts=prompts,
    )
    res_a = await obs_awk.evaluate(utterance=utt, follow_up_events=[], state=state)
    assert res_a.outcome == FeedbackOutcome.AWKWARD_CORRECTION
    assert res_a.delta_battery == -22.0
    assert (await storage.list_active_memes("g-1"))[0].vitality == 25.0
    lessons = await storage.list_recent_lessons("g-1")
    assert len(lessons) == 1 and "没看懂上下文" in (lessons[0].lesson_note or "")


@pytest.mark.asyncio
async def test_world_sense_circadian_gate_and_no_direct_broadcast() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 3, 0, tzinfo=TZ_CN))  # 03:00 sleep
    storage = InMemoryStorage()
    web = MockWebSense(
        feed_fixtures=[
            FeedItem(title="新游戏优化翻车", summary="帧率掉到20", source="steam"),
            FeedItem(title="无聊财报", summary="季度营收平稳", source="news"),
        ]
    )
    router = QueueRouter(
        [
            {
                "interesting": True,
                "topic": "新游优化翻车",
                "subjective_take": "20帧也敢端上来卖钱",
                "related_aliases": ["01"],
                "promote_to_thought": True,
                "thought_text": "刚刷到那游戏优化稀烂，不知道01买了没",
            },
            {"interesting": False},
        ]
    )
    engine = WorldSenseEngine(
        web=web, router=router, storage=storage, clock=clock, prompts=PromptLoader()
    )
    assert not hasattr(engine, "_gateway")  # Architecturally cannot broadcast

    # Blocked at 03:00 AM
    sleep_state = GlobalState(energy=60.0, last_updated_at=clock.now())
    assert await engine.idle_surf(channel_id="g-1", global_state=sleep_state, sources=["steam"]) == []

    # Allowed at 15:00 with healthy energy
    clock.set(datetime(2026, 12, 12, 15, 0, tzinfo=TZ_CN))
    awake_state = GlobalState(energy=75.0, last_updated_at=clock.now())
    items = await engine.idle_surf(channel_id="g-1", global_state=awake_state, sources=["steam"])
    assert len(items) == 1
    assert items[0].topic == "新游优化翻车"
    thoughts = await storage.list_active_thoughts("g-1", clock.now())
    assert len(thoughts) == 1 and thoughts[0].source == "world_sense"


@pytest.mark.asyncio
async def test_dreamer_prunes_dead_memes_enforces_evidence_and_caps_proposals() -> None:
    clock = VirtualClock(datetime(2026, 12, 13, 3, 30, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    old_time = clock.now() - timedelta(days=15)

    await storage.upsert_meme(
        DynamicMeme(
            meme_id="m-dead",
            scope_channel_id="g-1",
            kind=MemeKind.SLANG,
            phrase="过期老梗",
            meaning_and_vibe="没人用了",
            vitality=10.0,
            last_triggered_at=old_time,
            created_at=old_time,
        )
    )
    # Fill 10 existing pending proposals to test bounded cap eviction
    for i in range(10):
        await storage.add_core_proposal(
            CorePersonaProposal(
                proposal_id=f"old-{i}",
                proposed_change=f"change-{i}",
                rationale="r",
                created_at=old_time + timedelta(minutes=i),
            )
        )

    router = QueueRouter(
        [
            {
                "episodes": [
                    {
                        "summary": "群里吐槽新游戏优化",
                        "source_excerpt": "这破优化帧率掉到20",
                        "mood_tags": ["吐槽"],
                        "importance": 0.7,
                    },
                    {
                        "summary": "没有原文证据的脑补记忆",
                        "source_excerpt": "",  # Must be rejected
                        "mood_tags": [],
                        "importance": 0.5,
                    },
                ],
                "lingering_thoughts": [
                    {
                        "thought_text": "明天顺口问问大家有没有找到好玩的新联机游戏",
                        "evidence_excerpt": "最近剧荒游戏荒",
                        "mood_affinity": "relaxed",
                    }
                ],
                "core_proposal": {
                    "proposed_change": "深夜语气更慵懒",
                    "rationale": "连续一周深夜高疲劳互动",
                },
            }
        ]
    )
    dreamer = DreamConsolidator(
        router=router, storage=storage, clock=clock, prompts=PromptLoader(), auto_approve_proposals=False
    )
    ev = UnifiedEvent(
        event_id="e-day",
        event_type=EventType.MESSAGE,
        platform="cli",
        channel_id="g-1",
        channel_type="group",
        timestamp=clock.now() - timedelta(hours=5),
        sender=IdentitySnapshot(canonical_id="u-1", display_name="01", primary_alias="01", intimacy=0.9),
        text="这破优化帧率掉到20，最近游戏荒",
    )

    report = await dreamer.consolidate(channel_id="g-1", day_events=[ev])
    assert report.pruned_memes == 1
    assert len(report.episodes_added) == 1  # Ungrounded episode rejected
    assert len(report.thoughts_added) == 1
    assert report.proposal_added is not None
    assert len(await storage.list_pending_proposals()) == 10  # Hard cap enforced
