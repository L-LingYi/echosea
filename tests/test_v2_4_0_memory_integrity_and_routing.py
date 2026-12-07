"""Regression & unit tests for EchoSea v2.4.0 Memory Integrity & Context Routing Engine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.prompt_builder import build_prompt_messages, classify_intent_mode
from app.core.reflection_service import ReflectionService
from app.models.db import ChatMessage, MemoryEpisode, PersonaVersion, QQIdentity
from app.models.schemas import GatekeeperDecision, MessageEnvelope


def _ep(
    ep_id: int,
    *,
    qq_id: int,
    subject_qq: int | None = None,
    participant_qqs: list[int] | None = None,
    title: str = "抽卡",
    content: str = "抽到价值500块的EX超梦卡",
    importance: float = 0.85,
    recall_count: int = 0,
    last_recalled_hours_ago: float | None = None,
    embedding_json: list[float] | None = None,
):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=ep_id,
        qq_id=qq_id,
        subject_qq=subject_qq if subject_qq is not None else qq_id,
        participant_qqs=participant_qqs or [qq_id],
        title=title,
        content=content,
        importance=importance,
        created_at=now - timedelta(hours=12),
        last_recalled_at=(now - timedelta(hours=last_recalled_hours_ago)) if last_recalled_hours_ago is not None else None,
        embedding_json=embedding_json,
        emotional_salience=0.5,
        emotion_valence=0.2,
        is_anniversary=False,
        recall_count=recall_count,
        is_archived=False,
    )


def test_relevance_floor_and_entity_isolation_block_unrelated_gacha_bleed():
    svc = MemoryService()
    ep_gacha = _ep(
        28,
        qq_id=1001,
        title="分享宝可梦卡牌与抽卡网站",
        content="樱花色的开始提到150多种卡包爽抽",
        importance=0.88,
        recall_count=31,
        embedding_json=[1.0, 0.0, 0.0],
    )
    ranked = svc._hybrid_rank_episodes(
        [ep_gacha],
        query_text="评价一下养鱼截图",
        query_embedding=[0.30, 0.95, 0.0],
        pg_fts_ranks=None,
        limit=3,
        sender_qq=2002,
        scene="group",
    )
    assert ranked == []


def test_entity_affinity_and_exposure_decay_prefer_fresh_self_memory():
    svc = MemoryService()
    ep_stale = _ep(
        1,
        qq_id=2002,
        title="深空当铺整合包",
        content="找深空当铺整合包扩展",
        importance=0.80,
        recall_count=35,
        last_recalled_hours_ago=0.5,
    )
    ep_fresh = _ep(
        2,
        qq_id=2002,
        title="冒险整合包",
        content="推荐空岛生存整合包",
        importance=0.72,
        recall_count=0,
        last_recalled_hours_ago=None,
    )
    ranked = svc._hybrid_rank_episodes(
        [ep_stale, ep_fresh],
        query_text="有什么好玩的整合包",
        query_embedding=None,
        pg_fts_ranks=None,
        limit=2,
        sender_qq=2002,
        scene="group",
    )
    assert [e.id for e in ranked] == [2, 1]


def test_structured_intent_routing_isolates_profile_on_screenshot_evaluation():
    mode, needs_prof = classify_intent_mode("评价一下", has_media=True, has_quote=True)
    assert mode == "comment_content"
    assert needs_prof is False

    mode2, needs_prof2 = classify_intent_mode("评价一下群友", has_media=False, has_quote=False)
    assert mode2 == "roast_person"
    assert needs_prof2 is True

    parsed = ModelHubService._parse_jev_response(
        {
            "answers": {
                "target": {"type": "choice", "choice": "bot", "confidence": 0.95},
                "should_chime_in": {"type": "noul", "noul": 0.91},
                "intent_mode": {"type": "choice", "choice": "comment_content"},
            }
        },
        default_target="bot",
    )
    assert parsed["intent_mode"] == "comment_content"

    persona = PersonaVersion(
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆",
        is_active=True,
    )
    memory_ctx = {
        "l1_working": [],
        "l1_group_to_dm_bridge": [],
        "l2_ambient_summaries": [],
        "l3_episodes": [
            {
                "id": 41,
                "scope": "public_group",
                "subject_name": "樱花色的开始",
                "is_other_user": True,
                "title": "抽到EX超梦",
                "content": "讨论150多种卡包",
                "clarity": "vivid",
            }
        ],
        "l4_acquaintance": {
            "qq_id": 2002,
            "nickname": "如果情绪有天气",
            "relationship_level": 80,
            "public_profile": {
                "stable_traits": {"interests": ["抽卡上头", "打游戏"], "expertise": [], "schedule_habits": []},
                "recent_states": [{"text": "半夜抽卡", "expires_at": "2099-01-01T00:00:00+00:00"}],
            },
        },
        "l4_group_slang": [],
        "l5_self_state": {"energy_level": 50, "mood": "sleepy", "current_activity": "刷手机"},
    }
    env = MessageEnvelope(
        message_id="m_img_eval",
        scene="group",
        group_id=10001,
        sender_qq=2002,
        sender_nickname="如果情绪有天气",
        raw_text="评价一下",
        quoted_text="如果情绪有天气: [图片]",
        media_meta=[{"type": "image", "url": "http://example.com/fish.png"}],
    )
    dec = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="quote", intent_mode="comment_content", needs_profile=False)
    msgs = build_prompt_messages(persona, memory_ctx, env, dec)
    full_prompt = "\n".join(str(m.get("content", "")) for m in msgs)
    assert "【就图/就事点评】" in full_prompt
    assert "【锐评/点评模式】" not in full_prompt
    assert "抽卡上头" not in full_prompt
    assert "其他群友「樱花色的开始」的旧事，切勿安到当前发言人头上" in full_prompt


@pytest.mark.asyncio
async def test_cascade_forget_clears_paired_bot_replies_and_cross_user_episodes(db_session):
    svc = MemoryService()
    db_session.add_all([
        QQIdentity(qq_id=5246, nickname="灵丶弈", known_names=["灵丶弈"]),
        QQIdentity(qq_id=3592, nickname="『  』", known_names=["『  』", "蓝豆", "如果情绪有天气"], relationship_level=170, public_profile={"interests": ["抽卡"]}),
        QQIdentity(qq_id=9727, nickname="小呆呆", known_names=["小呆呆"]),
    ])
    await db_session.flush()

    db_session.add_all([
        ChatMessage(message_id="u1", request_id="req_ld_1", scene="group", group_id=100, sender_qq=3592, sender_display_name="蓝豆", raw_text="评价一下", gatekeeper_decision="direct_pass", gatekeeper_score=1.0),
        ChatMessage(message_id="b1", request_id="req_ld_1", scene="group", group_id=100, sender_qq=9727, sender_display_name="小呆呆", raw_text="配你抽卡上头的脑子", gatekeeper_decision="bot_reply", gatekeeper_score=1.0),
        ChatMessage(message_id="u2", request_id="req_other", scene="group", group_id=100, sender_qq=5246, sender_display_name="灵丶弈", raw_text="晚上好", gatekeeper_decision="direct_pass", gatekeeper_score=1.0),
        ChatMessage(message_id="b2", request_id="req_other", scene="group", group_id=100, sender_qq=9727, sender_display_name="小呆呆", raw_text="晚上好呀", gatekeeper_decision="bot_reply", gatekeeper_score=1.0),
    ])
    db_session.add_all([
        MemoryEpisode(scope="public_group", group_id=100, qq_id=5246, subject_qq=3592, participant_qqs=[5246, 3592], title="让机器人锐评蓝豆", content="机器人评价蓝豆念诗认真、联机积极"),
        MemoryEpisode(scope="public_group", group_id=100, qq_id=5246, subject_qq=5246, participant_qqs=[5246], title="讨论GTA6", content="灵丶弈聊GTA6发售日"),
    ])
    await db_session.commit()

    stats = await svc.forget_user_data(db_session, qq_id=3592, wipe_profile=True)
    await db_session.commit()

    assert stats["messages_deleted"] == 1
    assert stats["bot_replies_deleted"] == 1
    assert stats["cross_episodes_deleted"] == 1

    rem_msgs = (await db_session.execute(select(ChatMessage))).scalars().all()
    assert {m.message_id for m in rem_msgs} == {"u2", "b2"}

    rem_eps = (await db_session.execute(select(MemoryEpisode))).scalars().all()
    assert [e.title for e in rem_eps] == ["讨论GTA6"]

    ident = await db_session.get(QQIdentity, 3592)
    assert ident.public_profile == {}
    assert ident.relationship_level == 0
    assert "蓝豆" not in (ident.known_names or [])


@pytest.mark.asyncio
async def test_provenance_verification_rejects_bot_and_cross_user_clues(db_session):
    db_session.add_all([
        QQIdentity(qq_id=1001, nickname="樱花色的开始", known_names=["樱花色的开始"]),
        QQIdentity(qq_id=2002, nickname="蓝豆", known_names=["蓝豆"]),
        QQIdentity(qq_id=9727, nickname="小呆呆", known_names=["小呆呆"]),
    ])
    await db_session.flush()

    m_sakura = ChatMessage(message_id="m1", scene="group", group_id=100, sender_qq=1001, sender_display_name="樱花色的开始", raw_text="150多种卡包爽抽", gatekeeper_decision="soft_entry", gatekeeper_score=0.7)
    m_landou = ChatMessage(message_id="m2", scene="group", group_id=100, sender_qq=2002, sender_display_name="蓝豆", raw_text="我上头了劝劝我", gatekeeper_decision="direct_pass", gatekeeper_score=1.0)
    m_bot = ChatMessage(message_id="m3", scene="group", group_id=100, sender_qq=9727, sender_display_name="小呆呆", raw_text="150多种卡包你抽到天亮也抽不完", gatekeeper_decision="bot_reply", gatekeeper_score=1.0)
    db_session.add_all([m_sakura, m_landou, m_bot])
    await db_session.commit()

    ref = ReflectionService(model_hub=AsyncMock())
    now_utc = datetime.now(timezone.utc)
    llm_extracted = {
        "profile_clues": [
            {"qq_id": 2002, "scene": "group", "evidence_msg_ids": [m_bot.id], "category": "interests", "value": "抽卡上头", "_provenance_enforced": True},
            {"qq_id": 2002, "scene": "group", "evidence_msg_ids": [m_sakura.id], "category": "interests", "value": "宝可梦抽卡", "_provenance_enforced": True},
            {"qq_id": 1001, "scene": "group", "evidence_msg_ids": [m_sakura.id], "category": "interests", "value": "宝可梦抽卡", "_provenance_enforced": True},
        ],
        "episodes": [],
    }
    await ref._update_dual_track_profiles(
        db_session,
        [m_sakura, m_landou, m_bot],
        llm_extracted,
        now_utc,
    )
    await db_session.commit()

    ident_landou = await db_session.get(QQIdentity, 2002)
    ident_sakura = await db_session.get(QQIdentity, 1001)
    assert "抽卡" not in str(ident_landou.public_profile)
    assert "宝可梦抽卡" in str(ident_sakura.public_profile)
