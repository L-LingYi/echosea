"""Tests for v2.3.13: post-bot deixis anchor, pure QQ face emoji silence guard, and cross-day digest dedup."""
from __future__ import annotations

import pytest

from app.core.gatekeeper import GatekeeperService, is_pure_face_only
from app.core.proactive_service import ProactiveOutreachService
from app.core.prompt_builder import build_prompt_messages
from app.core.redis_store import StateStore
from app.models.db import PersonaVersion
from app.models.schemas import GatekeeperDecision, MessageEnvelope


@pytest.mark.asyncio
async def test_pure_qq_face_emoji_stays_silent_in_open_group_and_attention_window() -> None:
    assert is_pure_face_only("", [{"id": "427", "type": "face"}]) is True
    assert is_pure_face_only("哈哈", [{"id": "427", "type": "face"}]) is False
    assert is_pure_face_only("", [{"type": "image", "url": "https://example.com/a.jpg"}]) is False

    store = StateStore(force_memory=True)
    gk = GatekeeperService(store)
    llm_called = False

    async def should_not_pass(env: MessageEnvelope, target: str) -> dict:
        nonlocal llm_called
        llm_called = True
        return {"score": 0.85, "target": "group_open", "reason": "high score"}

    env = MessageEnvelope(
        message_id="m_face_1",
        scene="group",
        group_id=486135657,
        sender_qq=1474828772,
        self_qq=9999,
        display_name="无情老六忙",
        raw_text="",
        media_meta=[{"id": "427", "type": "face"}],
    )
    dec = await gk.evaluate(env, "小呆呆", ["呆呆"], llm_scorer=should_not_pass)
    assert dec.action == "silent"
    assert "Pure QQ face" in dec.reason
    assert llm_called is False


def test_post_bot_imageless_deixis_injects_targeted_anchor() -> None:
    persona = PersonaVersion(
        version_tag="v2.3.13",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="m_gf",
        scene="group",
        group_id=486135657,
        sender_qq=1983133592,
        self_qq=9999,
        display_name="阴天",
        raw_text="这是谁女朋友",
    )
    decision = GatekeeperDecision(action="soft_entry", target="bot", score=0.74, reason="follow-up")
    memory_ctx = {
        "l5_self_state": {"energy_level": 80, "mood": "relaxed"},
        "l4_acquaintance": {"relationship_level": 200, "public_profile": {}},
        "l4_group_slang": [],
        "l2_ambient_summaries": [],
        "l1_group_to_dm_bridge": [],
        "l3_episodes": [],
        "l1_working": [
            {"sender_qq": 1983133592, "sender": "阴天", "text": "人机交互的边界是什么", "is_bot": False},
            {"sender_qq": 9999, "sender": "小呆呆", "text": "边界就是我嘴上不生气，你别当真就蹬鼻子上脸喵", "is_bot": True},
        ],
    }
    msgs = build_prompt_messages(persona=persona, memory_ctx=memory_ctx, envelope=env, decision=decision)
    joined = "\n".join(str(m.get("content", "")) for m in msgs)
    assert "[紧接回应指代提示]" in joined
    assert "图呢" in joined

    env_with_img = env.model_copy(update={"media_meta": [{"type": "image", "url": "https://example.com/gf.jpg"}]})
    msgs_img = build_prompt_messages(persona=persona, memory_ctx=memory_ctx, envelope=env_with_img, decision=decision)
    joined_img = "\n".join(str(m.get("content", "")) for m in msgs_img)
    assert "[紧接回应指代提示]" not in joined_img


def test_cross_day_digest_deduplication_filters_repeated_headlines() -> None:
    yesterday_digest = (
        "12月6日周日，速览来了～\n"
        "1. 亚马逊云科技宣布为AI Agent重构云服务，从“为人做云”转向“为智能体做云”。\n"
        "2. 刘靖康对话Tim聊AI时代影像。"
    )
    today_items = [
        {"category": "ai", "source": "每日 AI 资讯", "title": "亚马逊云科技宣布为AI Agent重构云服务"},
        {"category": "hot", "source": "B站热搜榜", "title": "英伟达AI服务器被曝暂停出货"},
        {"category": "hot", "source": "B站热搜榜", "title": "GTA6 新预告片传闻引爆玩家社区"},
        {"category": "hot", "source": "夸克", "title": "华北多地发布暴雪黄色预警"},
    ]
    fresh, skipped = ProactiveOutreachService.deduplicate_cross_day_items(today_items, [yesterday_digest], min_keep=3)
    fresh_titles = [it["title"] for it in fresh]
    assert "亚马逊云科技宣布为AI Agent重构云服务" not in fresh_titles
    assert "英伟达AI服务器被曝暂停出货" in fresh_titles
    assert len(skipped) == 1
