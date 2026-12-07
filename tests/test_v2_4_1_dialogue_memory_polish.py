"""Tests for v2.4.1: expression bank tie-break & harvest filters, LLM ambient summary, and preferred_address prompt cue."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.core.expression_service import ExpressionBankService
from app.core.memory_service import MemoryService
from app.core.prompt_builder import build_prompt_messages
from app.core.reflection_service import ReflectionService
from app.models.db import ChatMessage, ExpressionExample, PersonaVersion
from app.models.schemas import GatekeeperDecision, MessageEnvelope


@pytest.mark.asyncio
async def test_expression_retrieve_does_not_hijack_unrelated_queries_with_group_learned(db_session) -> None:
    seed = ExpressionExample(
        situation="群友随便分享日常摸鱼或琐事",
        style_reply="听着挺舒服，今天时间过得真快",
        tone_tag="casual",
        scene="group",
        source="seed",
        is_enabled=True,
        usage_count=2,
    )
    learned = ExpressionExample(
        situation="群友说「但是加的是账户余额」时自然接话",
        style_reply="那能交易实体卡吗",
        tone_tag="casual",
        scene="group",
        source="group_learned",
        is_enabled=True,
        usage_count=0,
    )
    db_session.add_all([seed, learned])
    await db_session.commit()

    svc = ExpressionBankService()
    picked = await svc.retrieve_examples(
        db_session,
        query_text="今晚吃火锅好困啊",
        scene="group",
        top_k=1,
    )
    assert len(picked) == 1
    assert picked[0]["style_reply"] == "听着挺舒服，今天时间过得真快"
    await db_session.refresh(seed)
    await db_session.refresh(learned)
    # Zero-match fallback should not inflate usage_count
    assert seed.usage_count == 2
    assert learned.usage_count == 0


@pytest.mark.asyncio
async def test_harvest_real_group_expressions_filters_card_promo_and_repetitive_noise(db_session) -> None:
    now = datetime.now(timezone.utc)
    msgs = [
        ChatMessage(
            message_id="m1",
            scene="group",
            group_id=486135657,
            sender_qq=1001,
            sender_display_name="A",
            raw_text="[分享卡片: 好友助力，一起拿皮肤！]",
            gatekeeper_decision="silent",
            created_at=now - timedelta(seconds=80),
        ),
        ChatMessage(
            message_id="m2",
            scene="group",
            group_id=486135657,
            sender_qq=1002,
            sender_display_name="B",
            raw_text="真的比永杰好玩吗",
            gatekeeper_decision="silent",
            created_at=now - timedelta(seconds=70),
        ),
        ChatMessage(
            message_id="m3",
            scene="group",
            group_id=486135657,
            sender_qq=1001,
            sender_display_name="A",
            raw_text="啊啊啊啊啊啊",
            gatekeeper_decision="silent",
            created_at=now - timedelta(seconds=50),
        ),
        ChatMessage(
            message_id="m4",
            scene="group",
            group_id=486135657,
            sender_qq=1002,
            sender_display_name="B",
            raw_text="抽到EX超梦了！！！",
            gatekeeper_decision="silent",
            created_at=now - timedelta(seconds=40),
        ),
        ChatMessage(
            message_id="m5",
            scene="group",
            group_id=486135657,
            sender_qq=1001,
            sender_display_name="A",
            raw_text="这张卡值500块",
            gatekeeper_decision="silent",
            created_at=now - timedelta(seconds=25),
        ),
        ChatMessage(
            message_id="m6",
            scene="group",
            group_id=486135657,
            sender_qq=1002,
            sender_display_name="B",
            raw_text="真能卖500元啊",
            gatekeeper_decision="silent",
            created_at=now - timedelta(seconds=15),
        ),
    ]
    ref = ReflectionService(model_hub=None)  # type: ignore[arg-type]
    added = await ref._harvest_real_group_expressions(db_session, msgs)
    assert added == 0


@pytest.mark.asyncio
async def test_ambient_summary_uses_summarizer_and_extracts_cjk_topics(db_session) -> None:
    now = datetime.now(timezone.utc)
    db_session.add_all(
        [
            ChatMessage(
                message_id="a1",
                scene="group",
                group_id=486135657,
                sender_qq=1001,
                sender_display_name="灵丶弈",
                raw_text="今晚一起联机打游戏吗",
                gatekeeper_decision="silent",
                created_at=now - timedelta(minutes=10),
            ),
            ChatMessage(
                message_id="a2",
                scene="group",
                group_id=486135657,
                sender_qq=1002,
                sender_display_name="小黑",
                raw_text="行啊，晚点联机打游戏开黑",
                gatekeeper_decision="silent",
                created_at=now - timedelta(minutes=8),
            ),
            ChatMessage(
                message_id="a3",
                scene="group",
                group_id=486135657,
                sender_qq=1003,
                sender_display_name="云中",
                raw_text="基础要求：超长提示词" + ("构图镜头" * 60),
                gatekeeper_decision="silent",
                created_at=now - timedelta(minutes=5),
            ),
        ]
    )
    await db_session.commit()

    mem = MemoryService()

    async def fake_summarizer(lines: list[str]) -> str:
        return "灵丶弈和小黑约着晚上联机开黑打游戏。"

    summary = await mem.build_ambient_summary(db_session, 486135657, summarizer=fake_summarizer)
    assert summary is not None
    assert summary.summary_text == "灵丶弈和小黑约着晚上联机开黑打游戏。"
    assert summary.topics
    assert any(t in summary.topics for t in ("联机", "游戏", "打游", "今晚"))

    # Fallback mode should skip boilerplate long AI prompt lines
    fallback_summary = await mem.build_ambient_summary(db_session, 486135657, summarizer=None)
    assert fallback_summary is not None
    assert "基础要求" not in fallback_summary.summary_text


def test_prompt_builder_emphasizes_preferred_address() -> None:
    persona = PersonaVersion(
        version_tag="test_v2_4_1",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是群聊里的小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="p1",
        scene="group",
        group_id=486135657,
        sender_qq=2445955246,
        self_qq=2164459727,
        display_name="灵丶弈",
        raw_text="呆呆在吗",
    )
    dec = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="mentioned")
    mem_ctx = {
        "l1_working": [],
        "l2_ambient_summaries": [],
        "l1_group_to_dm_bridge": [],
        "l3_episodes": [],
        "l4_group_slang": [],
        "l4_acquaintance": {
            "relationship_level": 105,
            "public_profile": {
                "relationship": {
                    "preferred_address": "01",
                    "familiarity_tier": "close_pal",
                }
            },
            "private_profile": {},
        },
        "l5_self_state": {"energy_level": 75, "mood": "chill"},
        "mentioned_users": [],
    }
    msgs = build_prompt_messages(
        persona=persona,
        envelope=env,
        decision=dec,
        memory_ctx=mem_ctx,
    )
    full_sys = "\n".join(m["content"] for m in msgs if m["role"] == "system" and isinstance(m["content"], str))
    assert "优先叫这个称呼" in full_sys
    assert "01" in full_sys
