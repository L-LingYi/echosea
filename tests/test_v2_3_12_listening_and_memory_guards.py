"""Tests for v2.3.12: listening hold window, unfinished fragment de-escalation, anniversary ad guard, and anti-repeat prompt hint."""
from __future__ import annotations

import pytest

from app.core.gatekeeper import (
    GatekeeperService,
    is_listening_hold_request,
    is_unfinished_fragment,
)
from app.core.prompt_builder import build_prompt_messages
from app.core.redis_store import StateStore
from app.core.reflection_service import FEW_SHOT_REJECT_CUES, is_anniversary_candidate
from app.models.db import PersonaVersion
from app.models.schemas import GatekeeperDecision, MessageEnvelope


@pytest.mark.asyncio
async def test_listening_hold_blocks_mid_thought_interruptions_and_releases_on_question() -> None:
    store = StateStore(force_memory=True)
    gk = GatekeeperService(store)

    async def fake_llm(env: MessageEnvelope, target: str) -> dict:
        return {"score": 0.78, "target": "bot", "reason": "active follow-up"}

    # 1. User @s bot saying "你听我说完" -> direct_pass + activates listening hold
    e1 = MessageEnvelope(
        message_id="m1",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        self_qq=9999,
        display_name="樱花色的开始",
        raw_text="你听我说完",
        mentioned_qqs=[9999],
    )
    d1 = await gk.evaluate(e1, "小呆呆", ["呆呆"], llm_scorer=fake_llm)
    assert d1.action == "direct_pass"
    hold = await store.get_listening_hold(486135657)
    assert hold is not None and hold["speaker_qq"] == 1001

    # 2. Next mid-thought message from same user -> held silent instead of interrupting
    e2 = MessageEnvelope(
        message_id="m2",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        self_qq=9999,
        display_name="樱花色的开始",
        raw_text="大概50包就出一张",
    )
    d2 = await gk.evaluate(e2, "小呆呆", ["呆呆"], llm_scorer=fake_llm)
    assert d2.action == "silent"
    assert "Listening hold" in d2.reason

    # 3. User finishes with a question -> clears listening hold and allows reply
    e3 = MessageEnvelope(
        message_id="m3",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        self_qq=9999,
        display_name="樱花色的开始",
        raw_text="所以是不是超赚？",
    )
    d3 = await gk.evaluate(e3, "小呆呆", ["呆呆"], llm_scorer=fake_llm)
    assert d3.action == "soft_entry"
    assert await store.get_listening_hold(486135657) is None


@pytest.mark.asyncio
async def test_unfinished_fragment_raises_soft_entry_threshold() -> None:
    assert is_unfinished_fragment("然后中间开出来的其他的卡") is True
    assert is_unfinished_fragment("但是这一个卡包才40块") is True
    assert is_unfinished_fragment("但是这能回本吗？") is False
    assert is_listening_hold_request("你听我说完") is True

    store = StateStore(force_memory=True)
    gk = GatekeeperService(store)
    await store.record_group_bot_activity(486135657, ttl_seconds=300)

    async def mid_llm(env: MessageEnvelope, target: str) -> dict:
        return {"score": 0.62, "target": "group_open", "reason": "continuation"}

    e_frag = MessageEnvelope(
        message_id="m_frag",
        scene="group",
        group_id=486135657,
        sender_qq=1002,
        self_qq=9999,
        display_name="樱花色的开始",
        raw_text="然后中间开出来的其他的卡",
    )
    d_frag = await gk.evaluate(e_frag, "小呆呆", ["呆呆"], llm_scorer=mid_llm)
    assert d_frag.action == "silent"


def test_anniversary_candidate_blocks_promo_invite_and_allows_real_milestones() -> None:
    ad_msg = "邀请你认识一下小豆：你的主动个人助理，邀请码：NDSPA7 有效期至：2026-12-03 https://activity.doubao.com/"
    assert is_anniversary_candidate(ad_msg) is False
    assert is_anniversary_candidate("今天是我生日，祝我快乐") is True
    assert is_anniversary_candidate("不知不觉和大家认识一年了") is True
    assert is_anniversary_candidate("来认识一下新朋友") is False
    assert "小石头" in FEW_SHOT_REJECT_CUES
    assert "我不用睡" in FEW_SHOT_REJECT_CUES


def test_prompt_builder_adds_repeat_input_anti_parrot_hint_and_sleep_guard() -> None:
    persona = PersonaVersion(
        version_tag="v2.3.12",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="m_rep",
        scene="group",
        group_id=486135657,
        sender_qq=2002,
        self_qq=9999,
        display_name="阴天",
        raw_text="我要睡觉了",
    )
    decision = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="direct")
    memory_ctx = {
        "l5_self_state": {"energy_level": 25, "mood": "sleepy"},
        "l4_acquaintance": {"relationship_level": 80, "public_profile": {}},
        "l4_group_slang": [],
        "l2_ambient_summaries": [],
        "l1_group_to_dm_bridge": [],
        "l3_episodes": [],
        "l1_working": [
            {"sender_qq": 2002, "sender": "阴天", "text": "我要睡觉了", "is_bot": False},
            {"sender_qq": 9999, "sender": "小呆呆", "text": "去吧，手别再往抽卡上碰了", "is_bot": True},
        ],
    }
    msgs = build_prompt_messages(persona=persona, memory_ctx=memory_ctx, envelope=env, decision=decision)
    joined = "\n".join(str(m.get("content", "")) for m in msgs)
    assert "[重复发言提醒]" in joined
    assert "反正我不用睡" in joined
