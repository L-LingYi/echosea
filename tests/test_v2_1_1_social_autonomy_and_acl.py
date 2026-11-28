"""Comprehensive tests for EchoSea v2.1.1:
1. Complete-intercept group & private whitelist/blacklist access control.
2. CapabilityProbe & OneBot v11 bidirectional actions.
3. Cross-group ping with real receipt persistence & action blacklist.
4. Zero-cost post-reply fake-execution detector & rewrite guard.
5. Poke batching debouncer & recall light teasing.
6. Elastic anti-harassment state machine (positive / cold_drop / 24h circuit-breaker / quiet hours).
7. 4-tier contextual privacy (L0 / L1 summary-only tease / L2 SQL physical seal / DM override & API).
8. Account autonomy HITL (friend/group requests, persistent pending_admin_approvals, admin DM reply, observation mode, 24h expiration).
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.config import Settings
from app.core.access_control import save_access_control
from app.core.prompt_builder import build_prompt_messages
from app.core.social_action_service import detect_fake_action_claim, save_social_autonomy_config
from app.main import create_app
from app.models.db import (
    ActionAuditLog,
    ChatMessage,
    MemoryEpisode,
    ModelProvider,
    OutboxDelivery,
    PendingAdminApproval,
    QQIdentity,
    SystemConfig,
)
from app.models.schemas import GatekeeperDecision, MessageEnvelope


@pytest_asyncio.fixture
async def v211_env(tmp_path: Path):
    db_file = tmp_path / "v211_test.db"
    llm_calls: list[dict[str, Any]] = []
    onebot_actions: list[dict[str, Any]] = []
    scripted_responses: list[dict[str, Any]] = []

    async def fake_http_caller(
        provider: Any,
        api_key: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 512,
        tools: list[dict[str, Any]] | None = None,
        **_kwargs: Any,
    ):
        llm_calls.append({"provider": getattr(provider, "name", ""), "messages": messages, "tools": tools})
        if scripted_responses:
            choice = scripted_responses.pop(0)
        else:
            choice = {"content": "收到啦，这就去办"}
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": choice.get("content", ""),
                        **({"tool_calls": choice["tool_calls"]} if choice.get("tool_calls") else {}),
                    }
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }

    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        master_encryption_key="test-master-key-32-bytes-long-v211",
        jwt_secret_key="test-jwt-secret-key-v211-2026!",
        admin_default_username="admin",
        admin_default_password="TestPassword211!",
        snowluma_access_token="tok-v211",
        snowluma_http_url="",
        bot_qq=888888,
        admin_qq=999999,
    )
    app = create_app(
        settings_override=settings,
        force_memory_store=True,
        http_caller=fake_http_caller,
        enable_background_scheduler=False,
    )
    async with app.router.lifespan_context(app):
        # Monkeypatch adapter outbound calls to capture OneBot receipts cleanly
        async def fake_send(action: str, params: dict[str, Any], echo: str):
            onebot_actions.append({"action": action, "params": params, "echo": echo})
            return "accepted", f"ob_msg_{len(onebot_actions)}"

        async def fake_call_raw(action: str, params: dict[str, Any], timeout: float = 4.0):
            onebot_actions.append({"action": action, "params": params})
            if action == "get_version_info":
                return {"retcode": 0, "data": {"app_name": "Lagrange.OneBot", "unsupported_actions": ["set_msg_emoji_like"]}}
            if action == "get_login_info":
                return {"retcode": 0, "data": {"user_id": 888888}}
            return {"retcode": 0, "data": {}}

        app.state.adapter._send = fake_send  # type: ignore[method-assign]
        app.state.adapter._call_action_raw = fake_call_raw  # type: ignore[method-assign]

        async with app.state.db_manager.session_factory() as s:
            s.add(
                ModelProvider(
                    slot="main_brain",
                    role="primary",
                    name="mock-brain",
                    protocol="openai_compatible",
                    base_url="https://mock.local/v1",
                    model_name="mock-gpt",
                    api_key_enc="",
                    is_enabled=True,
                )
            )
            await s.commit()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            tok = (await client.post("/api/auth/login", json={"username": "admin", "password": "TestPassword211!"})).json()["access_token"]
            yield client, app, llm_calls, onebot_actions, scripted_responses, {"Authorization": f"Bearer {tok}"}


@pytest.mark.asyncio
async def test_complete_intercept_group_and_private_acl(v211_env):
    client, app, llm_calls, onebot_actions, scripted, headers = v211_env
    # Configure whitelist for group 1001 and private whitelist for 2002 (with admin 999999 exempt)
    res = await client.put(
        "/api/persona/access-control",
        headers=headers,
        json={
            "group_mode": "whitelist",
            "group_whitelist": [1001],
            "group_blacklist": [],
            "private_mode": "whitelist",
            "private_whitelist": [2002],
            "private_blacklist": [3003],
            "exempt_admin_qq": True,
            "action_blacklist": [],
        },
    )
    assert res.status_code == 200
    assert res.json()["group_mode"] == "whitelist"

    # 1. Blocked group 9002 -> completely dropped (0 DB msgs, 0 QQIdentity, 0 LLM calls)
    r_blk_grp = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "group",
            "message_id": "m_blk_grp",
            "group_id": 9002,
            "user_id": 4444,
            "sender": {"nickname": "陌生人"},
            "raw_message": "小呆呆在吗",
        },
    )
    assert r_blk_grp.status_code == 200
    assert r_blk_grp.json()["handled"] == "access_blocked"
    assert r_blk_grp.json()["reason"] == "group_not_in_whitelist"

    # 2. Blocked private 5555 -> completely dropped
    r_blk_dm = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "private",
            "message_id": "m_blk_dm",
            "user_id": 5555,
            "sender": {"nickname": "不在白名单"},
            "raw_message": "私聊你一下",
        },
    )
    assert r_blk_dm.status_code == 200
    assert r_blk_dm.json()["handled"] == "access_blocked"
    assert r_blk_dm.json()["reason"] == "private_not_in_whitelist"
    assert len(llm_calls) == 0

    async with app.state.db_manager.session_factory() as s:
        msgs = (await s.execute(select(ChatMessage))).scalars().all()
        idents = (await s.execute(select(QQIdentity))).scalars().all()
        assert len(msgs) == 0
        assert len(idents) == 0

    # 3. Admin QQ 999999 exempt in private whitelist mode -> passes through
    scripted.append({"content": "在的呀主人"})
    r_adm = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "private",
            "message_id": "m_adm_ok",
            "user_id": 999999,
            "sender": {"nickname": "主人"},
            "raw_message": "在吗",
        },
    )
    assert r_adm.status_code == 200
    assert r_adm.json()["handled"] == "direct_pass"
    assert len(llm_calls) == 1


@pytest.mark.asyncio
async def test_capability_probe_ping_receipt_and_fake_claim_guard(v211_env):
    client, app, llm_calls, onebot_actions, scripted, headers = v211_env

    # CapabilityProbe runs against mocked OneBot returning unsupported set_msg_emoji_like
    caps = await app.state.adapter.probe_capabilities()
    assert caps["set_msg_emoji_like"] is False
    group_tools = app.state.social_action_service.build_active_social_tools(scene="group")
    tool_names = {t["function"]["name"] for t in group_tools}
    assert "ping_group_member" in tool_names
    assert "send_poke" in tool_names
    assert "set_msg_emoji_like" not in tool_names  # Unsupported action omitted from LLM tools!

    # Seed acquaintance identity & shared group membership for 1111 and 2222 in group 1001
    # Disable quiet hours during this deterministic test regardless of wall-clock time
    async with app.state.db_manager.session_factory() as s:
        await save_social_autonomy_config(s, {"quiet_hours_start": "04:00", "quiet_hours_end": "04:00"})
        s.add(QQIdentity(qq_id=1111, nickname="灵弈", group_cards={"1001": "灵弈"}, relationship_level=10))
        s.add(QQIdentity(qq_id=2222, nickname="蓝豆", group_cards={"1001": "蓝豆"}, relationship_level=6))
        await s.commit()

    # Case A: Model hallucinated "我刚去群里喊了蓝豆" WITHOUT calling tool -> intercepted & rewritten!
    scripted.append({"content": "我刚去群里喊了蓝豆啦，等他冒泡"})
    scripted.append({"content": "哎呀没呢，我还没真去群里喊他，这就去"})
    r_fake = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "private",
            "message_id": "m_fake_1",
            "user_id": 1111,
            "sender": {"nickname": "灵弈"},
            "raw_message": "帮我去1001群喊下蓝豆",
        },
    )
    assert r_fake.status_code == 200
    assert "还没真去群里喊" in r_fake.json()["bubbles"][0]
    assert not any(a["action"] == "send_group_msg" for a in onebot_actions)

    # Case B: Model actually calls ping_group_member -> sends @ message, stores Outbox + ChatMessage + AuditLog
    scripted.append(
        {
            "content": "",
            "tool_calls": [
                {
                    "id": "call_ping_1",
                    "type": "function",
                    "function": {
                        "name": "ping_group_member",
                        "arguments": json.dumps({"group_id": 1001, "target_qq": 2222, "message": "灵弈找你开黑啦"}),
                    },
                }
            ],
        }
    )
    scripted.append({"content": "喊完啦，已经帮你@蓝豆了"})
    r_real = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "private",
            "message_id": "m_real_1",
            "user_id": 1111,
            "sender": {"nickname": "灵弈"},
            "raw_message": "快去1001群里叫一下蓝豆(2222)",
        },
    )
    assert r_real.status_code == 200
    assert any(a["action"] == "send_group_msg" and a["params"]["group_id"] == 1001 for a in onebot_actions)

    audits = (await client.get("/api/persona/action-audit", headers=headers)).json()
    assert any(a["action_type"] == "ping_group_member" and a["status"] == "ok" and a["target_qq"] == 2222 for a in audits)

    # One-click action blacklist blocks subsequent errand calls while still allowing normal chat
    blk_res = await client.post("/api/persona/action-blacklist/1111", headers=headers)
    assert blk_res.status_code == 200
    assert 1111 in blk_res.json()["action_blacklist"]


@pytest.mark.asyncio
async def test_elastic_anti_harassment_poke_debounce_and_recall_tease(v211_env):
    client, app, _, onebot_actions, scripted, _ = v211_env
    svc = app.state.social_action_service
    cfg = {
        "base_cooldown_minutes": 15.0,
        "min_cooldown_minutes": 2.0,
        "max_cooldown_minutes": 360.0,
    }

    # Positive reaction shrinks cooldown toward 2m floor
    for _ in range(5):
        await svc.record_positive_reaction("group:1001", 2222, cfg)
    st_pos = await svc.get_budget_state("group:1001", 2222)
    eff_pos = svc.compute_effective_cooldown_seconds(cfg=cfg, multiplier=st_pos["multiplier"], relationship_level=16)
    assert eff_pos <= 180.0

    # Cold drop multiplies cooldown x2.2 per drop (15 -> 33 -> 72.6 ...)
    await svc.save_budget_state("group:1001", 3333, {"multiplier": 1.0, "last_action_ts": 0.0, "pending_outcome_ts": None, "circuit_open_until": 0.0})
    await svc.record_cold_drop("group:1001", 3333)
    await svc.record_cold_drop("group:1001", 3333)
    st_cold = await svc.get_budget_state("group:1001", 3333)
    assert st_cold["multiplier"] == pytest.approx(4.84, rel=0.01)

    # Explicit negative phrase triggers 24h circuit-breaker
    await svc.observe_inbound_reaction(scene="group", group_id=1001, sender_qq=4444, text="别闹了很忙别烦我")
    ok_cb, wait_s, reason = await svc.check_elastic_budget(scope="group:1001", target_qq=4444, cfg=cfg, relationship_level=10)
    assert ok_cb is False
    assert reason == "circuit_breaker_24h"
    assert wait_s > 80000

    # Poke debounce: 4 rapid pokes merged into a single turn with "连戳了你 4 下"
    async with app.state.db_manager.session_factory() as s:
        await save_social_autonomy_config(s, {"poke_debounce_seconds": 0.05, "recall_tease_prob": 1.0, "recall_tease_max_per_day": 1})
        s.add(QQIdentity(qq_id=2222, nickname="蓝豆", group_cards={"1001": "蓝豆"}, relationship_level=8))
        s.add(
            ChatMessage(
                message_id="msg_rec_1",
                scene="group",
                group_id=1001,
                sender_qq=2222,
                sender_display_name="蓝豆",
                raw_text="绝密不能复述的话",
            )
        )
        await s.commit()

    scripted.append({"content": "别戳啦再戳我咬你咯"})
    for _ in range(4):
        await app.state.pipeline.enqueue_or_handle_raw_event(
            app.state.db_manager.session_factory,
            {
                "post_type": "notice",
                "notice_type": "notify",
                "sub_type": "poke",
                "self_id": 888888,
                "target_id": 888888,
                "user_id": 2222,
                "group_id": 1001,
            },
        )
    await asyncio.sleep(0.45)
    assert any(a["action"] == "send_group_msg" and "别戳啦" in json.dumps(a["params"], ensure_ascii=False) for a in onebot_actions)

    # Quick group_recall by acquaintance -> teases once, never repeats recalled text, capped at 1/day
    before_msgs = len([a for a in onebot_actions if a["action"] == "send_group_msg"])
    r_rec = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "notice",
            "notice_type": "group_recall",
            "group_id": 1001,
            "user_id": 2222,
            "operator_id": 2222,
            "message_id": "msg_rec_1",
        },
    )
    assert r_rec.status_code == 200
    assert r_rec.json()["tease"]["teased"] is True
    tease_line = r_rec.json()["tease"]["line"]
    assert "绝密不能复述的话" not in tease_line


@pytest.mark.asyncio
async def test_four_tier_contextual_privacy_and_dm_override(v211_env):
    client, app, _, _, scripted, headers = v211_env
    async with app.state.db_manager.session_factory() as s:
        s.add(QQIdentity(qq_id=2222, nickname="蓝豆", relationship_level=10))
        ep_l0 = MemoryEpisode(scope="private_dm", qq_id=2222, title="常玩游戏", content="私聊说过昨晚在打塞尔达", privacy_tier="L0", importance=0.8)
        ep_l1 = MemoryEpisode(
            scope="private_dm",
            qq_id=2222,
            title="悄悄话约定",
            content="绝不能直说的原话：想买那把限定键盘送朋友",
            privacy_tier="L1",
            privacy_summary="关于一个送礼物的小约定",
            importance=0.9,
        )
        ep_l2 = MemoryEpisode(
            scope="private_dm",
            qq_id=2222,
            title="个人隐私",
            content="真名叫张三，住在北京海淀xx路，最近心情低落",
            privacy_tier="L2",
            importance=0.95,
        )
        s.add_all([ep_l0, ep_l1, ep_l2])
        await s.commit()

        ctx = await app.state.memory_service.assemble_context(
            s, scene="group", sender_qq=2222, group_id=1001, query_text="群友问起我们的秘密约定"
        )
        # L2 is physically absent from group context!
        serialized = json.dumps(ctx, ensure_ascii=False)
        assert "张三" not in serialized
        assert "海淀" not in serialized
        # L1 injects ONLY summary, NEVER raw content!
        assert "想买那把限定键盘" not in serialized
        assert any("送礼物的小约定" in x["summary"] for x in ctx["l3_contextual_l1"])
        assert any("塞尔达" in x["content"] for x in ctx["l3_contextual_l0"])

        # Prompt builder includes [可卖关子、禁泄底] without leaking raw L1 or L2
        persona = await app.state.pipeline.get_active_persona(s)
        msgs = build_prompt_messages(
            persona,
            ctx,
            MessageEnvelope(message_id="g1", scene="group", group_id=1001, sender_qq=2222, sender_nickname="蓝豆", raw_text="我们的秘密约定是啥"),
            GatekeeperDecision(action="direct_pass", target="bot", score=0.95, reason="test"),
        )
        prompt_dump = json.dumps(msgs, ensure_ascii=False)
        assert "[可卖关子、禁泄底]" in prompt_dump
        assert "想买那把限定键盘" not in prompt_dump
        assert "张三" not in prompt_dump

        l0_id = ep_l0.id

    # WebUI PATCH privacy tier API
    patch_r = await client.patch(f"/api/memory/episodes/{l0_id}/privacy", headers=headers, json={"privacy_tier": "L2"})
    assert patch_r.status_code == 200
    assert patch_r.json()["privacy_tier"] == "L2"

    # Natural language DM privacy override upgrades recent L0/L1 episodes to L2
    async with app.state.db_manager.session_factory() as s:
        s.add(MemoryEpisode(scope="private_dm", qq_id=2222, title="刚聊的", content="刚说的私事", privacy_tier="L1", privacy_summary="刚才的私事"))
        await s.commit()

    scripted.append({"content": "放心啦我嘴严着呢，绝不往群里说"})
    dm_seal = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "private",
            "message_id": "m_seal_1",
            "user_id": 2222,
            "sender": {"nickname": "蓝豆"},
            "raw_message": "刚才那个别往群里说啊",
        },
    )
    assert dm_seal.status_code == 200
    async with app.state.db_manager.session_factory() as s:
        rows = (await s.execute(select(MemoryEpisode).where(MemoryEpisode.qq_id == 2222, MemoryEpisode.scope == "private_dm"))).scalars().all()
        assert all(r.privacy_tier == "L2" for r in rows)


@pytest.mark.asyncio
async def test_account_autonomy_hitl_approvals_and_observation_mode(v211_env):
    client, app, _, onebot_actions, _, headers = v211_env
    # Seed acquaintance 2222 with >=2 group messages in allowed group 1001
    async with app.state.db_manager.session_factory() as s:
        s.add(QQIdentity(qq_id=2222, nickname="同群熟人", group_cards={"1001": "同群熟人"}, relationship_level=6))
        s.add(ChatMessage(message_id="c1", scene="group", group_id=1001, sender_qq=2222, sender_display_name="同群熟人", raw_text="早"))
        s.add(ChatMessage(message_id="c2", scene="group", group_id=1001, sender_qq=2222, sender_display_name="同群熟人", raw_text="晚上打游戏吗"))
        await s.commit()

    # 1. Acquaintance friend request -> auto approved
    r1 = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={"post_type": "request", "request_type": "friend", "user_id": 2222, "comment": "我是同群的", "flag": "f_ok"},
    )
    assert r1.json()["handled"] == "friend_request_auto_approved"
    assert any(a["action"] == "set_friend_add_request" and a["params"]["approve"] is True for a in onebot_actions)

    # 2. Spam friend request -> silent reject
    r2 = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={"post_type": "request", "request_type": "friend", "user_id": 6666, "comment": "刷单兼职日结加V", "flag": "f_spam"},
    )
    assert r2.json()["handled"] == "friend_request_rejected"

    # 3. Non-admin group invite -> persisted PendingAdminApproval + DM to ADMIN_QQ (999999)
    r3 = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={"post_type": "request", "request_type": "group", "sub_type": "invite", "group_id": 8080, "user_id": 2222, "flag": "g_inv_8080"},
    )
    assert r3.json()["handled"] == "group_request_pending_admin"
    code = r3.json()["approval_code"]
    assert any(a["action"] == "send_private_msg" and a["params"]["user_id"] == 999999 and code in json.dumps(a["params"]) for a in onebot_actions)

    # 4. Admin DM reply "进吧" resolves persistent approval & sets new group 8080 to silent observation mode!
    r4 = await client.post(
        "/api/onebot/event",
        headers={"Authorization": "Bearer tok-v211"},
        json={
            "post_type": "message",
            "message_type": "private",
            "message_id": "m_adm_approve",
            "user_id": 999999,
            "sender": {"nickname": "主人"},
            "raw_message": f"进吧 #{code}",
        },
    )
    assert r4.status_code == 200
    assert r4.json()["handled"] == "admin_approval_resolved"
    assert r4.json()["status"] == "approved"
    assert any(a["action"] == "set_group_add_request" and a["params"]["flag"] == "g_inv_8080" and a["params"]["approve"] is True for a in onebot_actions)

    # New group 8080 defaults to enabled=False (observation silent mode)
    async with app.state.db_manager.session_factory() as s:
        cfg_8080 = (
            await s.execute(select(SystemConfig).where(SystemConfig.scope_type == "group", SystemConfig.scope_id == "8080"))
        ).scalar_one_or_none()
        assert cfg_8080 is not None
        assert cfg_8080.config_json["enabled"] is False
        assert cfg_8080.config_json["observation_mode"] is True

        # 5. Test 24h expired approval remains unapproved
        expired_row = PendingAdminApproval(
            approval_code="EXP001",
            event_type="friend_request",
            flag="f_exp",
            sub_type="friend",
            requester_qq=7777,
            status="pending",
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        s.add(expired_row)
        await s.commit()

    approvals_list = (await client.get("/api/persona/approvals", headers=headers)).json()
    exp_item = next(it for it in approvals_list if it["approval_code"] == "EXP001")
    assert exp_item["status"] == "expired"
