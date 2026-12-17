from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from echosea.cognition.context_formatter import (
    extract_level2_trait_evidence,
    format_main_context,
    format_subconscious_context,
)
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import (
    DynamicMeme,
    IdentityProfile,
    MemeKind,
    compact_profile_summary,
    merge_identity_portrait,
    normalize_portrait,
)
from echosea.domain.state import ChannelState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.llm import LLMResponse

ROOT = Path(__file__).resolve().parents[1]


def _now(offset_days: int = 0) -> datetime:
    return datetime(2026, 12, 17, 23, 0, 0, tzinfo=timezone.utc) + timedelta(
        days=offset_days
    )


def test_portrait_caps_dedupe_and_21d_recent_focus_decay():
    now = _now()
    # 1. Tags soft cap 12 + case-insensitive dedupe
    portrait = merge_identity_portrait(
        {},
        add_tags=[f"标签{i}" for i in range(1, 16)] + ["标签15", "标签14"],
        recent_focus=["使命召唤排位"],
        fact="男生，常玩使命召唤",
        source_excerpt="我男的，天天打使命召唤",
        channel_id="group:100",
        now=now - timedelta(days=25),
    )
    assert len(portrait["tags"]) == 12
    assert portrait["tags"][-1] == "标签15"
    assert len(portrait["recent_focus"]) == 1

    # 2. 25 days later -> old recent_focus (>21d) auto-fades when normalized/merged
    portrait2 = merge_identity_portrait(
        portrait,
        recent_focus=["滑雪计划"],
        now=now,
    )
    topics = [x["topic"] for x in portrait2["recent_focus"]]
    assert topics == ["滑雪计划"]
    assert "使命召唤排位" not in topics

    # 3. trait_evidence soft cap 20 (oldest evicted)
    p = {}
    for i in range(25):
        p = merge_identity_portrait(
            p,
            fact=f"事实{i}",
            source_excerpt=f"原话{i}",
            channel_id="group:100",
            now=now + timedelta(seconds=i),
        )
    assert len(p["trait_evidence"]) == 20
    assert p["trait_evidence"][0]["fact"] == "事实5"
    assert p["trait_evidence"][-1]["fact"] == "事实24"

    # 4. compact_profile_summary strictly <= 120 chars
    long_prev = "；".join([f"一段非常非常长的历史描述段落编号{i}" for i in range(20)])
    compact = compact_profile_summary(long_prev, p, fact_note="新增稳定事实", max_chars=120)
    assert len(compact) <= 120
    assert "新增稳定事实" in compact


@pytest.mark.asyncio
async def test_dreamer_prunes_stale_auto_passerby_and_keeps_regulars():
    now = _now()
    storage = InMemoryStorage()

    # Stale auto-* low-intimacy (>30 days) -> should be pruned
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="auto-passerby-old",
            primary_alias="路人甲",
            intimacy=0.15,
            updated_at=now - timedelta(days=35),
        )
    )
    # Recent auto-* low-intimacy (10 days) -> keep
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="auto-passerby-new",
            primary_alias="路人乙",
            intimacy=0.15,
            updated_at=now - timedelta(days=10),
        )
    )
    # Old auto-* but higher intimacy (0.50) -> keep
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="auto-friend-old",
            primary_alias="熟人丙",
            intimacy=0.50,
            updated_at=now - timedelta(days=40),
        )
    )
    # Regular non-auto profile with stale recent_focus -> keep, fade focus
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-sakura",
            primary_alias="樱花",
            intimacy=0.80,
            portrait_json={
                "tags": ["男生"],
                "recent_focus": [
                    {"topic": "旧游戏", "updated_at": (now - timedelta(days=25)).isoformat()},
                    {"topic": "新游戏", "updated_at": (now - timedelta(days=2)).isoformat()},
                ],
                "trait_evidence": [],
            },
            updated_at=now - timedelta(days=40),
        )
    )

    class DummyRouter:
        async def complete(self, req):
            return LLMResponse(text="{}", parsed_json={})

    dreamer = DreamConsolidator(
        router=DummyRouter(),
        storage=storage,
        clock=SimpleNamespace(now=lambda: now),
        prompts=PromptLoader(ROOT / "config" / "prompts"),
    )
    report = await dreamer.consolidate(channel_id="group:100", day_events=[])
    assert report.pruned_identities == 1
    assert await storage.get_identity("auto-passerby-old") is None
    assert await storage.get_identity("auto-passerby-new") is not None
    assert await storage.get_identity("auto-friend-old") is not None

    sakura = await storage.get_identity("u-sakura")
    assert sakura is not None
    assert [x["topic"] for x in sakura.portrait_json["recent_focus"]] == ["新游戏"]


def test_level2_evidence_on_demand_dm_privacy_isolation_and_kv_prefix_invariance():
    now = _now()
    prof = IdentityProfile(
        canonical_id="u-sakura",
        primary_alias="樱花",
        intimacy=0.85,
        profile_summary="男生、玩使命召唤",
        portrait_json={
            "tags": ["男生", "玩使命召唤", "爱互损"],
            "recent_focus": [{"topic": "冲使命召唤排位", "updated_at": now.isoformat()}],
            "trait_evidence": [
                {
                    "fact": "常玩使命召唤，最爱打狙击",
                    "source_excerpt": "我天天在使命召唤里架狙，枪法贼稳",
                    "episode_id": "ep-1",
                    "channel_id": "group:100",
                    "recorded_at": now.isoformat(),
                },
                {
                    "fact": "私聊说自己最近失眠焦虑",
                    "source_excerpt": "其实我最近失眠焦虑，晚上老睡不着",
                    "episode_id": "ep-2",
                    "channel_id": "dm:sakura",
                    "recorded_at": now.isoformat(),
                },
            ],
        },
        updated_at=now,
    )
    snap = IdentitySnapshot(
        canonical_id="u-sakura",
        display_name="樱花",
        primary_alias="樱花",
        intimacy=0.85,
    )

    # 1. Group chat mentions "使命召唤" AND "失眠焦虑" -> ONLY group evidence expands; DM evidence BLOCKED
    ev_hit = UnifiedEvent(
        event_id="e-hit",
        platform="qq",
        channel_id="group:100",
        channel_type="group",
        event_type=EventType.MESSAGE,
        timestamp=now,
        sender=snap,
        text="今晚打使命召唤吗？我最近失眠焦虑",
    )
    hits_group = extract_level2_trait_evidence(
        latest_events=[ev_hit],
        channel_id="group:100",
        identity_profiles={"u-sakura": prof},
        max_items=2,
    )
    assert len(hits_group) == 1
    assert "架狙" in hits_group[0]
    assert "失眠" not in hits_group[0]

    # 2. DM chat mentions "失眠焦虑" -> DM evidence CAN expand in DM
    ev_dm = ev_hit.model_copy(update={"channel_id": "dm:sakura", "channel_type": "dm"})
    hits_dm = extract_level2_trait_evidence(
        latest_events=[ev_dm],
        channel_id="dm:sakura",
        identity_profiles={"u-sakura": prof},
        max_items=2,
    )
    assert any("失眠" in h for h in hits_dm)

    # 3. KV Cache static prefix invariance in format_main_context
    gs = GlobalState(energy=80.0, social_battery=80.0, last_updated_at=now)
    cs = ChannelState(channel_id="group:100", last_updated_at=now)
    day_evs = [
        UnifiedEvent(
            event_id="d1",
            platform="qq",
            channel_id="group:100",
            channel_type="group",
            event_type=EventType.MESSAGE,
            timestamp=now - timedelta(minutes=5),
            sender=snap,
            text="晚上好呀",
        ),
        ev_hit,
    ]
    ctx_without_l2 = format_main_context(
        now=now,
        global_state=gs,
        channel_state=cs,
        latest_events=[ev_hit],
        day_events=day_evs,
        lessons=[],
        memes=[],
        world_items=[],
        day_summary="上午聊了点日常。",
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["嘴硬心软"],
        identity_profiles=None,
    )
    ctx_with_l2 = format_main_context(
        now=now,
        global_state=gs,
        channel_state=cs,
        latest_events=[ev_hit],
        day_events=day_evs,
        lessons=[],
        memes=[],
        world_items=[],
        day_summary="上午聊了点日常。",
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["嘴硬心软"],
        identity_profiles={"u-sakura": prof},
    )
    assert "[人物原话线索（按需展开）]" not in ctx_without_l2
    assert "[人物原话线索（按需展开）]" in ctx_with_l2
    assert "失眠焦虑" not in ctx_with_l2.split("[人物原话线索（按需展开）]")[1]

    # Prefix before "[当前发言人档案]" (covering persona + summary + full dialogue stream) MUST be byte-identical
    prefix_a = ctx_without_l2.split("[当前发言人档案]")[0]
    prefix_b = ctx_with_l2.split("[当前发言人档案]")[0]
    assert prefix_a == prefix_b


@pytest.mark.asyncio
async def test_trusted_circle_gate_blocks_stranger_group_core_proposals_and_isolates_memes():
    now = _now()
    storage = InMemoryStorage()

    class ProposalRouter:
        async def complete(self, req):
            return LLMResponse(
                text="{}",
                parsed_json={
                    "episodes": [
                        {
                            "summary": "群里聊了点乱七八糟的",
                            "source_excerpt": "哈哈哈哈",
                            "mood_tags": ["闲聊"],
                            "importance": 0.4,
                        }
                    ],
                    "dynamic_memes": [
                        {
                            "phrase": "外群烂梗",
                            "kind": "meme",
                            "meaning_and_vibe": "陌生人乱刷的梗",
                            "source_excerpt": "哈哈哈哈",
                        }
                    ],
                    "core_proposal": {
                        "proposed_change": "以后说话变得更暴躁一点",
                        "rationale": "外群都在互喷",
                        "source_excerpt": "哈哈哈哈",
                    },
                },
            )

    dreamer = DreamConsolidator(
        router=ProposalRouter(),
        storage=storage,
        clock=SimpleNamespace(now=lambda: now),
        prompts=PromptLoader(ROOT / "config" / "prompts"),
        auto_approve_proposals=True,
    )

    # 1. Stranger-heavy group (intimacy 0.15) -> core_proposal BLOCKED; meme stays scoped to foreign group
    stranger_ev = UnifiedEvent(
        event_id="s1",
        platform="qq",
        channel_id="group:stranger_999",
        channel_type="group",
        event_type=EventType.MESSAGE,
        timestamp=now,
        sender=IdentitySnapshot(
            canonical_id="auto-stranger",
            display_name="陌生人",
            primary_alias="陌生人",
            intimacy=0.15,
        ),
        text="哈哈哈哈",
    )
    rep_stranger = await dreamer.consolidate(
        channel_id="group:stranger_999", day_events=[stranger_ev]
    )
    assert rep_stranger.proposal_added is None
    assert await storage.list_proposals() == []
    assert len(rep_stranger.memes_added) == 1
    assert rep_stranger.memes_added[0].scope_channel_id == "group:stranger_999"

    # Foreign group meme MUST NOT leak into main group or DM
    assert await storage.list_active_memes("group:main_100", min_vitality=10.0) == []
    assert await storage.list_active_memes("dm:01", min_vitality=10.0) == []

    # Defensive check in context_formatter even if foreign meme is passed directly
    foreign_meme = DynamicMeme(
        meme_id="mm-foreign",
        scope_channel_id="group:stranger_999",
        kind=MemeKind.MEME,
        phrase="外群烂梗",
        meaning_and_vibe="陌生人乱刷的梗",
        vitality=80.0,
        last_triggered_at=now,
        created_at=now,
    )
    main_ev = stranger_ev.model_copy(
        update={"channel_id": "group:main_100", "text": "聊点啥"}
    )
    ctx_sub = format_subconscious_context(
        now=now,
        global_state=GlobalState(last_updated_at=now),
        channel_state=ChannelState(channel_id="group:main_100", last_updated_at=now),
        latest_events=[main_ev],
        recent_history=[main_ev],
        lessons=[],
        memes=[foreign_meme],
        world_items=[],
    )
    assert "外群烂梗" not in ctx_sub

    # 2. Trusted-circle group (intimacy 0.85 present) -> core_proposal ALLOWED
    trusted_ev = UnifiedEvent(
        event_id="t1",
        platform="qq",
        channel_id="group:main_100",
        channel_type="group",
        event_type=EventType.MESSAGE,
        timestamp=now,
        sender=IdentitySnapshot(
            canonical_id="u-landou",
            display_name="蓝豆",
            primary_alias="蓝豆",
            intimacy=0.85,
        ),
        text="哈哈哈哈",
    )
    rep_trusted = await dreamer.consolidate(
        channel_id="group:main_100", day_events=[trusted_ev]
    )
    assert rep_trusted.proposal_added is not None
    assert rep_trusted.proposal_added.status == "approved"
