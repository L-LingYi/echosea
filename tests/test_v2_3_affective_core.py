"""Tests for EchoSea v2.3 Affective Core:
- Dual-layer PAD continuous mood/emotion state machine (global slow mood + per-user fast emotion)
- Single-pass <appraisal> Chain-of-Emotion extraction, stripping & causal continuity
- Bounded Warmth & Chain-of-Affect negative-streak boundary guard
- Emotion-Attended Stateful Memory (EASM) retrieval & slower emotional metabolism
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.memory_service import MemoryService
from app.core.mood_service import MoodDriftService
from app.core.prompt_builder import (
    DEFAULT_SYSTEM_PROMPT,
    build_prompt_messages,
    extract_appraisal_block,
    sanitize_anti_ai_flavor,
)
from app.core.redis_store import StateStore
from app.models.db import MemoryEpisode, PersonaVersion
from app.models.schemas import GatekeeperDecision, MessageEnvelope


@pytest.mark.asyncio
async def test_dual_layer_pad_per_user_isolation_and_global_bleed():
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store, half_life_seconds=3600.0, global_half_life_seconds=18000.0)

    # User A roasts the bot -> User A gets tsundere_pout
    snap_a = await mood.observe_interaction("你真笨蛋人工智障", addressed_to_bot=True, user_qq=10001, now_ts=1000.0)
    assert snap_a["valence"] < -0.15
    assert snap_a["label"] == "tsundere_pout"

    # User B hasn't offended the bot -> only sees mild 25% global bleed, NOT User A's pout
    snap_b = await mood.get_snapshot(user_qq=10002, now_ts=1010.0)
    assert snap_b["label"] == "relaxed"
    assert snap_b["valence"] > snap_a["valence"]
    assert abs(snap_b["valence"]) < 0.10


@pytest.mark.asyncio
async def test_distress_care_and_negative_streak_boundary_guard():
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store)

    # Distress cue activates warm_concern / empathetic listening stance
    s_care = await mood.observe_interaction("今天被老板骂了真的好崩溃好累", addressed_to_bot=True, user_qq=20001, now_ts=1000.0)
    assert s_care["label"] == "warm_concern"
    assert s_care["relational_stance"] == "empathetic_listen"
    assert "套话" in s_care["prompt_hint"]

    # 3 consecutive hostile roasts activate cool_boundary (Chain-of-Affect defense)
    for i in range(3):
        s_hostile = await mood.observe_interaction("人工智障太菜了闭嘴", addressed_to_bot=True, user_qq=20002, now_ts=2000.0 + i * 10)
    assert s_hostile["negative_streak"] >= 3
    assert s_hostile["label"] == "cool_boundary"
    assert s_hostile["relational_stance"] == "guarded_boundary"

    # Coaxing resets negative_streak
    s_coax = await mood.observe_interaction("我错了别气啦给你顺毛", addressed_to_bot=True, user_qq=20002, now_ts=2050.0)
    assert s_coax["negative_streak"] == 0
    assert s_coax["valence"] > s_hostile["valence"]


def test_extract_appraisal_block_formats_and_zero_leak():
    # Standard pipe format
    raw = "<appraisal>dp:+0.22|da:+0.10|dd:0.05|tone:warm|cause:对方分享了涨薪|thought:替ta开心，顺口夸一句</appraisal>哇恭喜呀，今晚必须加鸡腿！"
    clean, app = extract_appraisal_block(raw)
    assert clean == "哇恭喜呀，今晚必须加鸡腿！"
    assert app is not None
    assert abs(app["dp"] - 0.22) < 1e-6
    assert app["tone"] == "warm"
    assert "涨薪" in app["cause"]
    assert "加鸡腿" not in app["thought"]

    # JSON format
    raw_json = '<appraisal>{"dp": -0.2, "da": 0.1, "tone": "care", "cause": "熬夜失眠", "thought": "有点担心"}</appraisal>怎么又熬夜了呀'
    clean_j, app_j = extract_appraisal_block(raw_json)
    assert clean_j == "怎么又熬夜了呀"
    assert app_j is not None and app_j["tone"] == "care"

    # Unclosed truncated tag must be stripped cleanly without leaking
    raw_unclosed = "先睡吧别硬撑了<appraisal>dp:-0.1|cause:对方很累"
    clean_u, app_u = extract_appraisal_block(raw_unclosed)
    assert "<appraisal" not in clean_u
    assert clean_u == "先睡吧别硬撑了"
    assert app_u is None

    # sanitize_anti_ai_flavor also strips any residual appraisal block
    assert sanitize_anti_ai_flavor("<appraisal>dp:0.1|cause:测试</appraisal>收到啦哈哈") == "哈哈"


@pytest.mark.asyncio
async def test_apply_appraisal_and_prompt_continuity():
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store)

    updated = await mood.apply_appraisal(
        {
            "dp": -0.25,
            "da": 0.12,
            "dd": 0.05,
            "tone": "pout",
            "cause": "群友说我像冷冰冰的人机",
            "thought": "哼，明明记得ta爱喝芋泥波波",
        },
        user_qq=30001,
        now_ts=5000.0,
    )
    assert updated["last_cause"] == "群友说我像冷冰冰的人机"
    assert "芋泥波波" in updated["last_thought"]
    assert "上次互动留下的心绪" in updated["prompt_hint"]

    persona = PersonaVersion(version_tag="v2.3-test", bot_name="小呆呆", aliases=["呆呆"], system_prompt=DEFAULT_SYSTEM_PROMPT)
    env = MessageEnvelope(
        message_id="m_aff_1",
        scene="private",
        sender_qq=30001,
        display_name="阿明",
        raw_text="刚才开玩笑的别生气呀",
    )
    dec = GatekeeperDecision(action="direct_pass", score=1.0, target="bot", reason="dm")
    mem_ctx = {
        "l1_working": [],
        "l1_group_to_dm_bridge": [],
        "l2_ambient_summaries": [],
        "l3_episodes": [
            {
                "id": 1,
                "title": "熬夜赶毕设",
                "content": "阿明上次通宵改论文差点崩溃",
                "emotion_valence": -0.6,
                "emotional_salience": 0.85,
            }
        ],
        "l4_acquaintance": {"relationship_level": 40},
        "l4_group_slang": [],
        "l5_self_state": {"energy_level": 80, "mood": "relaxed", "current_activity": "摸鱼"},
    }
    msgs = build_prompt_messages(persona, mem_ctx, env, dec, mood_snapshot=updated, enable_appraisal=True)
    sys_all = "\n".join(m["content"] for m in msgs if m["role"] == "system")
    assert "有边界的温暖" in sys_all
    assert "群友说我像冷冰冰的人机" in sys_all
    assert "[当时偏低落/敏感]" in sys_all
    assert "<appraisal>" in sys_all


@pytest.mark.asyncio
async def test_easm_emotion_attended_recall_and_slower_metabolism(db_session):
    mem = MemoryService()
    old_time = datetime.now(timezone.utc) - timedelta(days=45)

    # Create two episodes with identical importance & lexical overlap, differing in emotional salience/valence
    ep_plain = MemoryEpisode(
        scope="private_dm",
        qq_id=40001,
        title="周三加班日常",
        content="普通加班写了点文档",
        importance=0.60,
        emotion_valence=0.0,
        emotional_salience=0.1,
        created_at=old_time,
    )
    ep_emotional = MemoryEpisode(
        scope="private_dm",
        qq_id=40001,
        title="周三加班崩溃倾诉",
        content="加班到凌晨两点觉得很委屈",
        importance=0.60,
        emotion_valence=-0.8,
        emotional_salience=0.9,
        created_at=old_time,
    )
    db_session.add_all([ep_plain, ep_emotional])
    await db_session.flush()

    # Negative current valence + query "加班" should rank emotionally congruent & salient episode first
    ranked = mem._hybrid_rank_episodes(
        [ep_plain, ep_emotional],
        query_text="今天加班好累",
        query_embedding=None,
        pg_fts_ranks=None,
        limit=2,
        current_valence=-0.5,
    )
    assert ranked[0].id == ep_emotional.id

    # 30-day metabolism decays high-salience emotional memory slower (0.88x vs 0.75x)
    await mem.metabolize_episodes(db_session, archive_after_days=30)
    assert ep_emotional.importance > ep_plain.importance
    assert ep_emotional.is_archived is False
