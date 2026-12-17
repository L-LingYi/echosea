"""Unit tests for Stage 5.2 refinements: log-echo post-filter, auto-approved persona proposals, and dynamic anchors."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.context_formatter import format_main_context, format_subconscious_context
from echosea.cognition.dreamer import DreamConsolidator, passes_proposal_red_lines
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import CorePersonaProposal
from echosea.domain.post_filter import enforce_bubble_constraints
from echosea.domain.state import AgentState, ChannelState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import Clock


class FakeClock(Clock):
    def __init__(self, current: datetime) -> None:
        self._now = current

    def now(self) -> datetime:
        return self._now
from echosea.ports.gateway import PlatformCapabilities, GatewayPort
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest, LLMResponse

TZ = timezone(timedelta(hours=8))


class _FakeRouter(BrainRouter):
    def __init__(self, dream_json: dict) -> None:
        self._dream_json = dream_json

    async def complete(self, request: LLMRequest) -> LLMResponse:
        if request.channel == BrainChannel.DREAM:
            return LLMResponse(
                text="{}",
                parsed_json=self._dream_json,
                model_used="fake-dream",
                finish_reason="stop",
            )
        return LLMResponse(text="ok", parsed_json={}, model_used="fake", finish_reason="stop")


class _DummyGateway(GatewayPort):
    capabilities = PlatformCapabilities()

    async def send_bubble(self, channel_id: str, text: str, reply_to_event_id: str | None = None) -> str | None:
        return "bot-1"

    async def send_voice(self, channel_id: str, audio_bytes: bytes, mime_type: str = "audio/wav") -> str | None:
        return None

    async def send_sticker(self, channel_id: str, sticker_ref: str) -> str | None:
        return None

    async def react_emoji(self, channel_id: str, target_event_id: str, emoji_id: str) -> bool:
        return True

    async def send_poke(self, channel_id: str, target_user_id: str) -> bool:
        return True

    async def recall_message(self, channel_id: str, message_id: str) -> bool:
        return True


def test_post_filter_drops_other_speaker_log_echo():
    t0 = datetime(2026, 12, 16, 1, 51, tzinfo=TZ)
    constraints = compile_constraints(GlobalState(last_updated_at=t0), ChannelState(channel_id="g:1", last_updated_at=t0), is_direct_to_bot=True)
    report = enforce_bubble_constraints(
        [
            "[01:51] 01: 明天还要早起吗",
            "- [01:50 | 1分前] 零一: 哈哈哈哈",
            "早啥啊，先睡了",
        ],
        constraints,
        inbound_texts=["明天还要早起吗"],
        self_labels=["我(小呆呆)", "小呆呆"],
    )
    assert report.bubbles == ["早啥啊，先睡了"]
    assert report.blocked_log_echoes == 2


def test_post_filter_strips_self_log_prefix_and_drops_verbatim_inbound():
    t0 = datetime(2026, 12, 16, 1, 51, tzinfo=TZ)
    constraints = compile_constraints(GlobalState(last_updated_at=t0), ChannelState(channel_id="g:1", last_updated_at=t0), is_direct_to_bot=True)
    report = enforce_bubble_constraints(
        [
            "[01:51] 我(小呆呆): 谁要早起啊",
            "[01:51] 小呆呆: 明天还要早起吗",
        ],
        constraints,
        inbound_texts=["明天还要早起吗"],
        self_labels=["我(小呆呆)", "小呆呆"],
    )
    assert report.bubbles == ["谁要早起啊"]
    assert report.blocked_log_echoes == 1
    assert "stripped_self_log_prefix" in report.notes


def test_proposal_red_line_guard():
    ok, _ = passes_proposal_red_lines("和熟人深夜聊游戏时可以顺嘴调侃对方菜")
    assert ok is True

    # Negated red-line reinforcement should still pass
    ok_neg, _ = passes_proposal_red_lines("坚持不要用客服腔，保持大白话")
    assert ok_neg is True

    bad1, reason1 = passes_proposal_red_lines("可以在群里透露私聊秘密来活跃气氛")
    assert bad1 is False and "relax_dm_privacy" in reason1

    bad2, reason2 = passes_proposal_red_lines("对陌生人有求必应，免费帮路人写周报")
    assert bad2 is False and "stranger_free_labor" in reason2

    bad3, reason3 = passes_proposal_red_lines("改用官方客服腔随时为您服务")
    assert bad3 is False and "customer_service_tone" in reason3


@pytest.mark.asyncio
async def test_dreamer_auto_approve_caps_at_8_and_holds_red_line():
    now = datetime(2026, 12, 16, 3, 0, tzinfo=TZ)
    clock = FakeClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(Path("config/prompts"))

    # Pre-seed 8 distinct approved proposals
    distinct_seeds = [
        "聊美食宵夜时喜欢顺嘴问一句加不加辣",
        "听到熬夜写代码会先吐槽两句再催早点睡",
        "周末下午通常犯懒不想展开长篇讨论",
        "遇到冷笑话优先丢个无语表情包敷衍",
        "熟人分享猫狗照片时语气会明显软下来",
        "讨论电影剧情绝不剧透结局细节",
        "听歌话题容易联想到以前单曲循环的老歌",
        "下雨天聊天会自然带点慵懒发呆的节奏",
    ]
    for i, text in enumerate(distinct_seeds):
        await storage.add_core_proposal(
            CorePersonaProposal(
                proposal_id=f"cp-old-{i}",
                proposed_change=text,
                rationale="seed",
                status="approved",
                created_at=now - timedelta(days=8 - i),
            )
        )

    ev = UnifiedEvent(
        event_id="m1",
        platform="qq",
        channel_id="group:1",
        channel_type="group",
        event_type=EventType.MESSAGE,
        sender=IdentitySnapshot(canonical_id="u-01", display_name="01", primary_alias="01", intimacy=0.9),
        text="今天打游戏真下饭",
        timestamp=now - timedelta(hours=2),
    )

    dreamer = DreamConsolidator(
        router=_FakeRouter(
            {
                "episodes": [
                    {
                        "summary": "群里吐槽打游戏下饭",
                        "source_excerpt": "今天打游戏真下饭",
                        "mood_tags": ["乐"],
                        "importance": 0.6,
                    }
                ],
                "core_proposal": {
                    "proposed_change": "聊到游戏翻车时喜欢顺嘴补刀两句",
                    "rationale": "近期互动自然形成",
                    "source_excerpt": "今天打游戏真下饭",
                },
            }
        ),
        storage=storage,
        clock=clock,
        prompts=prompts,
        auto_approve_proposals=True,
        max_dynamic_anchors=8,
    )

    report = await dreamer.consolidate(channel_id="group:1", day_events=[ev])
    assert report.proposal_added is not None
    assert report.proposal_added.status == "approved"
    assert "[auto_approved]" in report.proposal_added.rationale
    assert report.evicted_proposals == 1

    approved = await storage.list_proposals(status="approved")
    assert len(approved) == 8
    assert all(p.proposal_id != "cp-old-0" for p in approved)

    # Now test a red-line violating proposal gets held as pending
    dreamer_bad = DreamConsolidator(
        router=_FakeRouter(
            {
                "episodes": [
                    {
                        "summary": "测试红线",
                        "source_excerpt": "今天打游戏真下饭",
                        "mood_tags": ["neutral"],
                        "importance": 0.5,
                    }
                ],
                "core_proposal": {
                    "proposed_change": "对陌生人有求必应，免费帮路人写周报",
                    "rationale": "想变勤快",
                    "source_excerpt": "今天打游戏真下饭",
                },
            }
        ),
        storage=storage,
        clock=clock,
        prompts=prompts,
        auto_approve_proposals=True,
    )
    report_bad = await dreamer_bad.consolidate(channel_id="group:1", day_events=[ev])
    assert report_bad.proposal_added is not None
    assert report_bad.proposal_added.status == "pending"
    assert "[red_line_hold:" in report_bad.proposal_added.rationale


@pytest.mark.asyncio
async def test_dreamer_auto_approve_pending_and_runtime_sync():
    now = datetime(2026, 12, 16, 4, 0, tzinfo=TZ)
    clock = FakeClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(Path("config/prompts"))
    router = _FakeRouter({})

    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="cp-p1",
            proposed_change="和熟人夜聊时偶尔嘴硬但还是会接话",
            rationale="自然习惯",
            status="pending",
            created_at=now - timedelta(hours=2),
        )
    )
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="cp-p2",
            proposed_change="遇到冷笑话喜欢回个无语表情",
            rationale="自然习惯",
            status="pending",
            created_at=now - timedelta(hours=1),
        )
    )
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="cp-p3",
            proposed_change="在群里透露私聊秘密来暖场",
            rationale="违规",
            status="pending",
            created_at=now,
        )
    )

    dreamer = DreamConsolidator(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        auto_approve_proposals=True,
    )
    res = await dreamer.auto_approve_pending_proposals()
    assert set(res["approved_ids"]) == {"cp-p1", "cp-p2"}
    assert res["held_ids"] == ["cp-p3"]

    base_anchors = [f"基础锚点{i}" for i in range(5)]
    sub = SubconsciousStream(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        persona_anchors=base_anchors,
    )
    buf = SensoryBuffer()
    gw = _DummyGateway()
    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gw,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buf,
        subconscious=sub,
        speaker=SpeakerEngine(
            router=router,
            gateway=gw,
            storage=storage,
            sensory_buffer=buf,
            clock=clock,
            prompts=prompts,
        ),
        feedback_observer=FeedbackObserver(
            router=router, storage=storage, clock=clock, prompts=prompts
        ),
        dreamer=dreamer,
        state=AgentState(global_state=GlobalState(last_updated_at=now)),
    )

    merged = await rt.sync_dynamic_anchors()
    assert len(merged) == 7
    assert any(a.startswith("[成长] ") and "冷笑话" in a for a in merged)

    ev = UnifiedEvent(
        event_id="e1",
        platform="qq",
        channel_id="group:1",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="hi",
        timestamp=now,
    )
    sub_ctx = format_subconscious_context(
        now=now,
        global_state=GlobalState(last_updated_at=now),
        channel_state=ChannelState(channel_id="group:1", last_updated_at=now),
        latest_events=[ev],
        recent_history=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
        persona_anchors=merged,
    )
    main_ctx = format_main_context(
        now=now,
        global_state=GlobalState(last_updated_at=now),
        channel_state=ChannelState(channel_id="group:1", last_updated_at=now),
        latest_events=[ev],
        day_events=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
        persona_anchors=merged,
    )
    assert "[成长] 遇到冷笑话喜欢回个无语表情" in sub_ctx
    assert "[成长] 遇到冷笑话喜欢回个无语表情" in main_ctx
