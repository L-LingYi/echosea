"""Tests for v2.3.14: Audit API timeline accuracy, voice command gatekeeper guard, and perspective/boundary prompts."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.gatekeeper import GatekeeperService
from app.core.prompt_builder import build_prompt_messages
from app.core.redis_store import StateStore
from app.main import create_app
from app.models.db import ChatMessage, OutboxDelivery, PersonaVersion, QQIdentity
from app.models.schemas import GatekeeperDecision, MessageEnvelope


def _make_app():
    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        snowluma_http_url="",
        snowluma_mode="reverse_ws",
        environment="test",
    )
    return create_app(settings_override=settings, force_memory_store=True, enable_background_scheduler=False)


def _admin_headers(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"username": "admin", "password": "companion2026"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_audit_timeline_separates_quoted_text_dedups_proactive_and_multi_bubble():
    app = _make_app()
    with TestClient(app) as client:
        headers = _admin_headers(client)
        token = client.post("/api/audit/token/rotate", headers=headers, json={"expires_days": 0}).json()["token"]
        now = datetime.now(timezone.utc)

        async def _seed():
            async with app.state.db_manager.session_factory() as session:
                session.add_all([
                    QQIdentity(qq_id=1001, nickname="阴天"),
                    QQIdentity(qq_id=9999, nickname="小呆呆"),
                ])
                await session.flush()
                session.add_all([
                    # 1. Silent user message with expanded_reply_text (QQ quote) -> must NOT pollute bot_replies
                    ChatMessage(
                        message_id="m_q_1",
                        request_id="req_q_1",
                        scene="group",
                        group_id=486135657,
                        sender_qq=1001,
                        sender_display_name="阴天",
                        raw_text="你用语音 ，喜欢声音你不用语音",
                        expanded_reply_text="樱花色的开始: 我喜欢你的声音",
                        gatekeeper_decision="silent",
                        gatekeeper_score=0.05,
                        created_at=now,
                    ),
                    # 2. Multi-bubble bot_reply sharing req_multi -> bot_replies attached only once & role=assistant
                    ChatMessage(
                        message_id="m_b_1",
                        request_id="req_multi",
                        scene="group",
                        group_id=486135657,
                        sender_qq=9999,
                        sender_display_name="小呆呆",
                        raw_text="气泡一",
                        gatekeeper_decision="bot_reply",
                        gatekeeper_score=1.0,
                        created_at=now,
                    ),
                    ChatMessage(
                        message_id="m_b_2",
                        request_id="req_multi",
                        scene="group",
                        group_id=486135657,
                        sender_qq=9999,
                        sender_display_name="小呆呆",
                        raw_text="气泡二",
                        gatekeeper_decision="bot_reply",
                        gatekeeper_score=1.0,
                        created_at=now,
                    ),
                    OutboxDelivery(
                        scene="group",
                        target_id=486135657,
                        request_id="req_multi",
                        payload_text="气泡一",
                        status="sent",
                        feedback_status="engaged",
                        created_at=now,
                    ),
                    OutboxDelivery(
                        scene="group",
                        target_id=486135657,
                        request_id="req_multi",
                        payload_text="气泡二",
                        status="sent",
                        feedback_status="engaged",
                        created_at=now,
                    ),
                    # 3. Proactive message mirrored in both OutboxDelivery and ChatMessage -> merged into 1 entry
                    OutboxDelivery(
                        scene="group",
                        target_id=486135657,
                        request_id="proactive_1",
                        payload_text="早安速览测试",
                        gatekeeper_action="proactive",
                        status="sent",
                        feedback_status="none",
                        created_at=now,
                    ),
                    ChatMessage(
                        message_id="m_pro_1",
                        request_id="bot_mirror_pro_1",
                        scene="group",
                        group_id=486135657,
                        sender_qq=9999,
                        sender_display_name="小呆呆",
                        raw_text="早安速览测试",
                        gatekeeper_decision="bot_reply",
                        gatekeeper_score=1.0,
                        created_at=now,
                    ),
                ])
                await session.commit()

        asyncio.run(_seed())

        r = client.get("/api/audit/snapshot?hours=24", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        snap = r.json()
        assert snap["meta"]["version"] == "2.3.14"

        msgs = snap["messages_sample"]
        q_entry = next(m for m in msgs if "喜欢声音你不用语音" in m["text"])
        assert q_entry["role"] == "user"
        assert q_entry["bot_replies"] == []
        assert "樱花色的开始" in q_entry["quoted_text"]

        multi_entries = [m for m in msgs if m["text"] in ("气泡一", "气泡二")]
        assert len(multi_entries) == 2
        assert all(m["role"] == "assistant" for m in multi_entries)
        assert sum(1 for m in multi_entries if m["bot_replies"]) == 1

        pro_entries = [m for m in msgs if m["text"] == "早安速览测试"]
        assert len(pro_entries) == 1
        assert pro_entries[0]["role"] == "assistant"
        assert pro_entries[0]["is_proactive"] is True


@pytest.mark.asyncio
async def test_gatekeeper_allows_explicit_voice_command_on_quoted_msg_during_active_chat():
    store = StateStore(force_memory=True)
    gk = GatekeeperService(store)
    group_id = 486135657
    await store.record_group_bot_activity(group_id, ttl_seconds=300)

    # QQ quote auto-injects @quoted_sender; explicit voice instruction during active bot chat should direct_pass
    env_quoted = MessageEnvelope(
        message_id="m_voice_q",
        scene="group",
        group_id=group_id,
        sender_qq=1001,
        self_qq=9999,
        display_name="阴天",
        raw_text="你用语音 ，喜欢声音你不用语音",
        mentioned_qqs=[2002],
        reply_to_msg_id="m_prev_2002",
        quoted_sender_qq=2002,
        expanded_reply_text="樱花色的开始: 我喜欢你的声音",
    )
    dec = await gk.evaluate(env_quoted, "小呆呆", ["呆呆"], replied_to_bot=False)
    assert dec.action == "direct_pass"
    assert dec.target == "bot"

    # Explicit @other_user WITHOUT quoting should still stay silent (do not hijack peer @ mentions)
    env_direct_at_other = MessageEnvelope(
        message_id="m_at_other",
        scene="group",
        group_id=group_id,
        sender_qq=1001,
        self_qq=9999,
        display_name="阴天",
        raw_text="你用语音说一下",
        mentioned_qqs=[2002],
        reply_to_msg_id=None,
    )
    dec2 = await gk.evaluate(env_direct_at_other, "小呆呆", ["呆呆"], replied_to_bot=False)
    assert dec2.action == "silent"
    assert dec2.target == "other_user"


def test_prompt_enforces_first_person_boundary_and_soft_entry_voice_continuity():
    persona = PersonaVersion(
        version_tag="v2.3.14",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="m_turn",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        self_qq=9999,
        display_name="阴天",
        raw_text="我最最最最最喜欢小黑了，轮到你了",
    )
    decision = GatekeeperDecision(action="soft_entry", target="bot", score=0.68, reason="hot follow-up")
    memory_ctx = {
        "l5_self_state": {"energy_level": 85, "mood": "excited"},
        "l4_acquaintance": {"relationship_level": 200, "public_profile": {}},
        "l4_group_slang": [],
        "l2_ambient_summaries": [],
        "l1_group_to_dm_bridge": [],
        "l3_episodes": [],
        "l1_working": [],
    }
    msgs = build_prompt_messages(persona=persona, memory_ctx=memory_ctx, envelope=env, decision=decision)
    joined = "\n".join(str(m.get("content", "")) for m in msgs)
    assert "保持第一人称「我」的本人视角" in joined
    assert "绝不顺着起哄念出对单人的排他表白台词" in joined
    assert "<tts>" in joined
    assert "轮到你了" in joined
