"""Unit tests for system_sense desensitization, KV-cache prefix invariance, identity intimacy guard, and anchor dedup."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from echosea.app.console_api import create_console_app
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.context_formatter import format_main_context
from echosea.cognition.dreamer import DreamConsolidator, _is_near_duplicate_proposal
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.cognition.system_sense import (
    SystemMetricsSnapshot,
    SystemSense,
    translate_metrics_to_feeling,
)
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import CorePersonaProposal, IdentityProfile
from echosea.domain.state import AgentState, ChannelState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort, PlatformCapabilities
from echosea.ports.llm import BrainRouter, LLMRequest, LLMResponse

TZ = timezone(timedelta(hours=8))


class MutableClock(Clock):
    def __init__(self, current: datetime) -> None:
        self._now = current

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now += timedelta(seconds=seconds)


class _DummyRouter(BrainRouter):
    async def complete(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(text="ok", parsed_json={}, model_used="fake", finish_reason="stop")


class _DummyGateway(GatewayPort):
    capabilities = PlatformCapabilities()
    ws_connected = True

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


def test_system_sense_desensitized_translation_and_zero_raw_numbers():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=TZ)
    cases = [
        (SystemMetricsSnapshot(sampled_at=now, cpu_load_ratio=0.15, mem_used_ratio=0.30, uptime_seconds=7200), ""),
        (SystemMetricsSnapshot(sampled_at=now, cpu_load_ratio=0.92, mem_used_ratio=0.40, uptime_seconds=7200), "今天脑子有点发沉、转得慢"),
        (SystemMetricsSnapshot(sampled_at=now, recent_timeouts=2, avg_llm_latency_ms=14500.0, uptime_seconds=7200), "今天脑子有点发沉、转得慢"),
        (SystemMetricsSnapshot(sampled_at=now, recent_ws_reconnects=1, last_ws_reconnect_age_seconds=45.0, uptime_seconds=7200), "刚才恍惚断片了一瞬，刚回过神"),
        (SystemMetricsSnapshot(sampled_at=now, uptime_seconds=35.0), "刚醒过来不久，还在慢慢缓神"),
        (SystemMetricsSnapshot(sampled_at=now, ws_connected=False, uptime_seconds=7200), "信号有点断断续续的，差点没听清"),
    ]
    raw_tech_re = re.compile(r"(\d+|%|mb|gb|ms|cpu|ram|docker|echosea|ws)", re.IGNORECASE)
    for snap, expected in cases:
        feeling = translate_metrics_to_feeling(snap)
        assert feeling == expected
        assert not raw_tech_re.search(feeling), f"Raw tech term leaked in: {feeling}"

    assert translate_metrics_to_feeling(cases[0][0], include_calm=True) == "状态轻快平稳"


def test_system_sense_caching_and_silent_degradation():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=TZ)
    clock = MutableClock(now)
    calls = {"n": 0}

    def failing_sampler():
        calls["n"] += 1
        raise OSError("proc unavailable")

    sense = SystemSense(
        clock=clock,
        started_at=now - timedelta(hours=2),
        cache_ttl_seconds=45.0,
        host_sampler=failing_sampler,
    )
    snap1 = sense.sample()
    assert snap1.cpu_load_ratio is None and snap1.mem_used_ratio is None
    assert sense.describe_feeling() == ""
    assert calls["n"] == 1

    # Within 45s TTL -> served from cache without calling sampler again
    clock.advance(20)
    sense.sample()
    assert calls["n"] == 1

    # Past 45s TTL -> refreshes
    clock.advance(30)
    sense.sample()
    assert calls["n"] == 2


def test_system_sense_kv_prefix_cache_invariance():
    now = datetime(2026, 12, 16, 21, 0, tzinfo=TZ)
    ev = UnifiedEvent(
        event_id="e1",
        event_type=EventType.MESSAGE,
        platform="sim",
        channel_id="dm:1001",
        channel_type="dm",
        timestamp=now,
        text="今天累不累",
    )
    common_kwargs = dict(
        now=now,
        global_state=GlobalState(energy=80.0, last_updated_at=now),
        channel_state=ChannelState(channel_id="dm:1001", last_updated_at=now),
        latest_events=[ev],
        day_events=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
        self_aliases=["小呆呆"],
        persona_anchors=["松弛大白话", "坦诚数字生命"],
    )
    ctx_calm = format_main_context(**common_kwargs, system_sense_note="")
    ctx_heavy = format_main_context(**common_kwargs, system_sense_note="今天脑子有点发沉、转得慢")

    marker = "[当前时间与状态]"
    assert marker in ctx_calm and marker in ctx_heavy
    prefix_calm = ctx_calm.split(marker, 1)[0]
    prefix_heavy = ctx_heavy.split(marker, 1)[0]
    assert prefix_calm == prefix_heavy  # Prefix up through dialogue stream is 100% byte-identical!
    assert "系统体感" not in ctx_calm
    assert "- 系统体感：今天脑子有点发沉、转得慢" in ctx_heavy.split(marker, 1)[1]


@pytest.mark.asyncio
async def test_patch_identity_preserves_intimacy_and_guards_accidental_zero():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=TZ)
    clock = MutableClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(Path("config/prompts"))
    router = _DummyRouter()
    gw = _DummyGateway()
    buf = SensoryBuffer()

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-old-friend",
            primary_alias="老友",
            nicknames=["阿友"],
            platform_bindings={"qq:123": "老友"},
            intimacy=0.85,
            interaction_style="熟人互损",
            profile_summary="经常聊天",
            updated_at=now,
        )
    )

    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gw,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buf,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(router=router, gateway=gw, storage=storage, sensory_buffer=buf, clock=clock, prompts=prompts),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        state=AgentState(global_state=GlobalState(last_updated_at=now)),
    )
    app = create_console_app(rt, ui_token="test-tok")
    client = TestClient(app, headers={"Authorization": "Bearer test-tok"})

    # 1. Partial update without intimacy preserves 0.85
    r1 = client.patch("/api/identities/u-old-friend", json={"primary_alias": "大老友"})
    assert r1.status_code == 200
    assert r1.json()["primary_alias"] == "大老友"
    assert r1.json()["intimacy"] == pytest.approx(0.85)

    # 2. Accidental intimacy=0.0 alongside alias edit is blocked for high-intimacy acquaintance
    r2 = client.patch(
        "/api/identities/u-old-friend",
        json={"primary_alias": "超级老友", "intimacy": 0.0},
    )
    assert r2.status_code == 200
    assert r2.json()["primary_alias"] == "超级老友"
    assert r2.json()["intimacy"] == pytest.approx(0.85)

    # 3. Standalone explicit intimacy=0.0 still works when intentionally resetting intimacy alone
    r3 = client.patch("/api/identities/u-old-friend", json={"intimacy": 0.0})
    assert r3.status_code == 200
    assert r3.json()["intimacy"] == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_dreamer_near_duplicate_anchor_compaction():
    assert _is_near_duplicate_proposal(
        "深夜聊哲学追问时别一本正经辩论设定，用困倦吐槽轻轻化开",
        "深夜聊哲学问题时别一本正经辩论设定，用困倦吐槽轻轻化开",
    )
    assert not _is_near_duplicate_proposal(
        "深夜聊哲学追问时用困倦吐槽轻轻化开",
        "遇到游戏翻车时喜欢顺嘴补刀两句",
    )

    now = datetime(2026, 12, 16, 4, 0, tzinfo=TZ)
    clock = MutableClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(Path("config/prompts"))
    dreamer = DreamConsolidator(
        router=_DummyRouter(),
        storage=storage,
        clock=clock,
        prompts=prompts,
        max_dynamic_anchors=8,
    )

    # Seed 8 distinct + 1 near-duplicate (older) = 9 approved proposals
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="cp-dup-old",
            proposed_change="深夜聊哲学问题时别一本正经辩论设定，用困倦吐槽轻轻化开",
            rationale="old",
            status="approved",
            created_at=now - timedelta(days=5),
        )
    )
    distinct_texts = [
        "聊美食宵夜时喜欢顺嘴问一句加不加辣",
        "听到熬夜写代码会先吐槽两句再催早点睡",
        "周末下午通常犯懒不想展开长篇讨论",
        "遇到冷笑话优先丢个无语表情包敷衍",
        "熟人分享猫狗照片时语气会明显软下来",
        "讨论电影剧情绝不剧透结局细节",
        "下雨天聊天会自然带点慵懒发呆的节奏",
    ]
    for i, text in enumerate(distinct_texts):
        await storage.add_core_proposal(
            CorePersonaProposal(
                proposal_id=f"cp-distinct-{i}",
                proposed_change=text,
                rationale="seed",
                status="approved",
                created_at=now - timedelta(days=4) + timedelta(hours=i),
            )
        )
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="cp-dup-new",
            proposed_change="深夜聊哲学追问时别一本正经辩论设定，用困倦吐槽轻轻化开",
            rationale="new",
            status="approved",
            created_at=now,
        )
    )

    evicted = await dreamer._compact_approved_proposals()  # noqa: SLF001
    assert evicted == ["cp-dup-old"]
    remaining = await storage.list_proposals(status="approved")
    assert len(remaining) == 8
    assert all(p.proposal_id != "cp-dup-old" for p in remaining)
    assert any(p.proposal_id == "cp-dup-new" for p in remaining)
