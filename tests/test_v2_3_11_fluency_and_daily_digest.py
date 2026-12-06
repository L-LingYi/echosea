"""Tests for v2.3.11: AI-slop rewrite guard, sentence fluency, and daily curated hot-topic group digest."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings
from app.core.access_control import save_access_control
from app.core.proactive_service import (
    ProactiveOutreachService,
    detect_daily_digest_request,
    get_daily_digest_config,
    save_daily_digest_config,
)
from app.core.prompt_builder import (
    build_prompt_messages,
    find_banned_phrase_hit,
    sanitize_anti_ai_flavor,
)
from app.core.scheduler import CoreScheduler
from app.main import create_app
from app.models.db import ChatMessage, DailyBriefing, ModelProvider, PipelineTrace, QQIdentity
from app.models.schemas import GatekeeperDecision, MessageEnvelope


def test_find_banned_phrase_hit_and_fluency_prompt_guards():
    assert find_banned_phrase_hit("这话我可记账上了") == "记账上"
    assert find_banned_phrase_hit("开吧，热坏了没人赔") == "没人赔"
    assert find_banned_phrase_hit("这话我可记下了，以后多偏心我一点") == "记下了"
    assert find_banned_phrase_hit("热就开空调吧，别硬撑着") is None
    assert sanitize_anti_ai_flavor("好的，接住了，以后多聊") == "好的，以后多聊"

    env = MessageEnvelope(
        message_id="m1",
        scene="group",
        group_id=486135657,
        sender_qq=12345,
        display_name="群友A",
        raw_text="好热",
    )
    persona = SimpleNamespace(
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆",
        few_shot_examples=[],
        banned_phrases=[],
    )
    decision = GatekeeperDecision(action="direct_pass", score=1.0, target="bot", reason="direct")
    memory_ctx = {
        "l1_working": [],
        "l1_group_to_dm_bridge": [],
        "l2_ambient_summaries": [],
        "l3_episodes": [],
        "l4_acquaintance": {},
        "l4_group_slang": [],
        "l5_self_state": {"mood": "relaxed", "energy_level": 80},
    }
    msgs = build_prompt_messages(persona, memory_ctx, env, decision)
    full = "\n".join(str(m.get("content") or "") for m in msgs)
    assert "记账/记账上/记小本本/没人赔/赔不起" in full
    assert "中文语序通顺、主谓完整" in full


@pytest.mark.asyncio
async def test_brain_pipeline_rewrites_ai_slop_instead_of_mid_sentence_amputation(tmp_path: Path):
    db_file = tmp_path / "slop_rewrite.db"
    scripted = [
        "这话我可记账上了，以后多偏心我一点",
        "这话我当真啦，以后记得多偏心我一点",
    ]
    llm_calls: list[dict] = []

    async def fake_http_caller(provider, api_key, messages, temperature=0.7, max_tokens=512, tools=None, **_kwargs):
        llm_calls.append({"messages": messages})
        content = scripted.pop(0) if scripted else "行"
        return {
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 8},
        }

    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        master_encryption_key="test-master-key-32-bytes-long-v2311",
        jwt_secret_key="test-jwt-secret-key-v2311-2026!",
        admin_default_username="admin",
        admin_default_password="TestPassword2311!",
        snowluma_access_token="tok-v2311",
        snowluma_http_url="",
        bot_qq=888888,
        admin_qq=999999,
        bubble_delay_max_seconds=0.0,
        natural_first_bubble_delay_max_seconds=0.0,
    )
    app = create_app(
        settings_override=settings,
        http_caller=fake_http_caller,
        systemone_caller=AsyncMock(return_value={"status": "sent", "message_id": "m_out"}),
    )

    async with app.router.lifespan_context(app):
        async with app.state.db_manager.session_factory() as s:
            from app.security import encrypt_secret

            s.add(
                ModelProvider(
                    slot="main_brain",
                    role="primary",
                    name="mock-main",
                    protocol="openai",
                    base_url="https://mock.local/v1",
                    api_key_enc=encrypt_secret("sk-mock", settings.master_encryption_key),
                    model_name="mock-model",
                    is_enabled=True,
                )
            )
            await s.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/onebot/event",
                headers={"Authorization": "Bearer tok-v2311"},
                json={
                    "post_type": "message",
                    "message_type": "group",
                    "message_id": "m_slop_1",
                    "group_id": 486135657,
                    "user_id": 1111,
                    "sender": {"nickname": "群友A"},
                    "raw_message": "小呆呆比群友好多了",
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["handled"] == "direct_pass"
            joined = "".join(data["bubbles"])
            assert "记账" not in joined
            assert "我可就，" not in joined
            assert "这话我当真啦" in joined
            assert len(llm_calls) == 2

        async with app.state.db_manager.session_factory() as s:
            traces = (
                await s.execute(select(PipelineTrace).where(PipelineTrace.stage == "anti_ai_rewrite"))
            ).scalars().all()
            assert len(traces) == 1
            assert traces[0].meta_json.get("matched_phrase") == "记账上"


@pytest.mark.asyncio
async def test_daily_hot_digest_synthesis_delivery_acl_and_idempotency(db_session, state_store):
    db_session.add(QQIdentity(qq_id=10001, nickname="群友"))
    db_session.add(QQIdentity(qq_id=888888, nickname="小呆呆"))
    db_session.add(
        ChatMessage(
            message_id="msg_g1",
            scene="group",
            group_id=486135657,
            sender_qq=10001,
            sender_display_name="群友",
            raw_text="早",
            gatekeeper_decision="silent",
            gatekeeper_score=0.1,
        )
    )
    db_session.add(
        ChatMessage(
            message_id="msg_g2_blk",
            scene="group",
            group_id=999888,
            sender_qq=10001,
            sender_display_name="群友",
            raw_text="hi",
            gatekeeper_decision="silent",
            gatekeeper_score=0.1,
        )
    )
    await save_access_control(db_session, {"group_mode": "blacklist", "group_blacklist": [999888]})
    db_session.add(
        DailyBriefing(
            briefing_date=datetime(2026, 12, 6, 1, 0, tzinfo=timezone.utc).date(),
            category="daily",
            digest_text="raw",
            source_items=[
                {"source": "每日 AI 资讯", "category": "ai", "title": "OpenAI 发布新推理模型，成本降一半"},
                {"source": "GitHub Trending", "category": "github", "title": "foo/bar: fast local agent runtime"},
                {"source": "每日 60 秒", "category": "hot", "title": "11月中国物流业景气指数50.9%，连续7个月扩张"},
            ],
        )
    )
    await db_session.flush()

    sent_calls: list[tuple[str, int, str]] = []

    class _FakeAdapter:
        bot_qq = 888888

        async def send_message(self, session, scene, target_id, text):
            sent_calls.append((scene, target_id, text))
            return SimpleNamespace(status="sent", onebot_message_id=f"ob_{len(sent_calls)}")

    model_hub = MagicMock()
    model_hub.chat_complete = AsyncMock(
        return_value=SimpleNamespace(
            content=(
                "周日早上好，挑了今天最值得看的几条动态：\n"
                "1. AI圈出了个新推理模型，把调用成本直接打下来一半，小团队也能用得起了。\n"
                "2. GitHub 上有个本地 Agent 运行时项目突然爆火，主打轻量和低延迟。\n"
                "3. 11月国内物流景气指数保持在50.9%，连续7个月维持扩张趋势。\n"
                "有想细聊的随时喊我～<appraisal>dp:0.1|cause:发早报</appraisal>"
            )
        )
    )

    svc = ProactiveOutreachService(
        adapter=_FakeAdapter(),
        model_hub=model_hub,
        store=state_store,
        identity_service=MagicMock(ensure_bot_identity_stub=AsyncMock()),
        enabled=True,
    )
    now_utc = datetime(2026, 12, 6, 1, 35, tzinfo=timezone.utc)  # 09:35 CST

    # 1. Dry-run preview returns synthesized digest without sending
    preview = await svc.run_daily_hot_digest(db_session, now_utc=now_utc, dry_run=True)
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert "<appraisal>" not in preview["digest_text"]
    assert "1. AI圈出了个新推理模型" in preview["digest_text"]
    assert len(sent_calls) == 0

    # 2. Real send delivers only to allowed active group 486135657 (999888 is blacklisted)
    res1 = await svc.run_daily_hot_digest(db_session, now_utc=now_utc, force=False)
    assert res1["ok"] is True
    assert res1["sent_count"] == 1
    assert res1["sent_groups"] == [486135657]
    assert len(sent_calls) == 1

    # 3. Second call same day with force=False is idempotent
    res2 = await svc.run_daily_hot_digest(db_session, now_utc=now_utc, force=False)
    assert res2["sent_count"] == 0
    assert res2["skipped_groups"] == [486135657]
    assert len(sent_calls) == 1

    # 4. Scheduler triggers once when hhmm >= configured time
    await save_daily_digest_config(
        db_session,
        {"enabled": True, "send_hour": 9, "send_minute": 30, "target_groups": [486135657], "max_items": 4},
    )
    scheduler = CoreScheduler(
        life_schedule=None,
        web_perception=None,
        reflection_service=None,
        backup_service=None,
        proactive_service=svc,
    )
    # Remove idempotency marker in state_store to simulate first scheduler run today
    await state_store.set_json("proactive:daily_digest:486135657:2026-12-06", False, ttl_seconds=1)
    # Wait: key truthiness in store: overwrite with None/empty or test next day
    next_day_utc = datetime(2026, 12, 7, 1, 35, tzinfo=timezone.utc)
    tick1 = await scheduler.run_tick(db_session, now=next_day_utc)
    assert "daily_hot_digest:1" in tick1["executed"]
    tick2 = await scheduler.run_tick(db_session, now=next_day_utc)
    assert not any(e.startswith("daily_hot_digest") for e in tick2["executed"])


@pytest.mark.asyncio
async def test_daily_digest_ops_api_endpoints(tmp_path: Path):
    db_file = tmp_path / "digest_api.db"
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        master_encryption_key="test-master-key-32-bytes-long-v2311",
        jwt_secret_key="test-jwt-secret-key-v2311-2026!",
        admin_default_username="admin",
        admin_default_password="TestPassword2311!",
        snowluma_access_token="tok-v2311",
        snowluma_http_url="",
        bot_qq=888888,
        admin_qq=999999,
    )
    app = create_app(
        settings_override=settings,
        force_memory_store=True,
        enable_background_scheduler=False,
        http_caller=AsyncMock(
            return_value={
                "choices": [{"message": {"role": "assistant", "content": "今日热点速览：\n1. 测试总结条目一条。"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            }
        ),
        systemone_caller=AsyncMock(return_value={"status": "sent", "message_id": "ob_1"}),
    )
    async with app.router.lifespan_context(app):
        async with app.state.db_manager.session_factory() as s:
            from app.security import encrypt_secret

            s.add(
                ModelProvider(
                    slot="main_brain",
                    role="primary",
                    name="mock-main",
                    protocol="openai",
                    base_url="https://mock.local/v1",
                    api_key_enc=encrypt_secret("sk-mock", settings.master_encryption_key),
                    model_name="mock-model",
                    is_enabled=True,
                )
            )
            s.add(
                DailyBriefing(
                    briefing_date=datetime.now(timezone.utc).date(),
                    category="daily",
                    digest_text="raw",
                    source_items=[{"source": "热榜", "category": "hot", "title": "测试新闻"}],
                )
            )
            await s.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            tok_resp = await client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "TestPassword2311!"},
            )
            assert tok_resp.status_code == 200
            headers = {"Authorization": f"Bearer {tok_resp.json()['access_token']}"}

            g_resp = await client.get("/api/ops/daily-digest/config", headers=headers)
            assert g_resp.status_code == 200
            g_data = g_resp.json()
            assert g_data["send_hour"] == 9
            assert g_data["allow_member_trigger"] is True
            assert "AI / 大模型" in g_data["preferred_tag_presets"]
            assert "娱乐八卦" in g_data["excluded_tag_presets"]

            p_resp = await client.put(
                "/api/ops/daily-digest/config",
                headers=headers,
                json={
                    "enabled": True,
                    "allow_member_trigger": True,
                    "send_hour": 10,
                    "send_minute": 15,
                    "max_items": 4,
                    "target_groups": "486135657",
                    "preferred_tags": ["AI / 大模型", "开源 / GitHub"],
                    "excluded_tags": ["娱乐八卦", "加密货币 / 币圈"],
                },
            )
            assert p_resp.status_code == 200
            assert p_resp.json()["target_groups"] == [486135657]
            assert p_resp.json()["preferred_tags"] == ["AI / 大模型", "开源 / GitHub"]
            assert p_resp.json()["excluded_tags"] == ["娱乐八卦", "加密货币 / 币圈"]

            s_resp = await client.post(
                "/api/ops/daily-digest/send",
                headers=headers,
                json={"dry_run": True, "excluded_tags": ["加密货币 / 币圈", "体育赛事"]},
            )
            assert s_resp.status_code == 200
            assert s_resp.json()["ok"] is True
            assert "测试总结条目" in s_resp.json()["digest_text"]


def test_detect_daily_digest_request_cases():
    assert detect_daily_digest_request("今日热点") == (True, False, "")
    assert detect_daily_digest_request("/热点总结") == (True, False, "")
    assert detect_daily_digest_request("今日AI热点 刷新") == (True, True, "AI")
    assert detect_daily_digest_request("总结一下今天热点", addressed_to_bot=True) == (True, False, "")
    assert detect_daily_digest_request("今天有啥关于开源的热点？", addressed_to_bot=True) == (True, False, "开源")
    # Casual group chat must NOT trigger digest
    assert detect_daily_digest_request("今天天气真热") == (False, False, "")
    assert detect_daily_digest_request("这个热点我也看了") == (False, False, "")


@pytest.mark.asyncio
async def test_group_member_on_demand_digest_trigger_tags_cache_and_toggle(tmp_path: Path):
    db_file = tmp_path / "member_digest.db"
    llm_prompts: list[str] = []

    async def fake_http_caller(provider, api_key, messages, temperature=0.7, max_tokens=512, tools=None, **_kwargs):
        llm_prompts.append("\n".join(str(m.get("content") or "") for m in messages))
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "今天给你挑了3条硬核动态：\n1. AI开源生态持续提速。\n2. 某轻量项目登顶GitHub。",
                    }
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 15},
        }

    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        master_encryption_key="test-master-key-32-bytes-long-v2311",
        jwt_secret_key="test-jwt-secret-key-v2311-2026!",
        admin_default_username="admin",
        admin_default_password="TestPassword2311!",
        snowluma_access_token="tok-v2311",
        snowluma_http_url="",
        bot_qq=888888,
        admin_qq=999999,
    )
    app = create_app(
        settings_override=settings,
        force_memory_store=True,
        enable_background_scheduler=False,
        http_caller=fake_http_caller,
        systemone_caller=AsyncMock(return_value={"status": "sent", "message_id": "ob_mem_1"}),
    )

    async with app.router.lifespan_context(app):
        async with app.state.db_manager.session_factory() as s:
            from app.security import encrypt_secret

            s.add(
                ModelProvider(
                    slot="main_brain",
                    role="primary",
                    name="mock-main",
                    protocol="openai",
                    base_url="https://mock.local/v1",
                    api_key_enc=encrypt_secret("sk-mock", settings.master_encryption_key),
                    model_name="mock-model",
                    is_enabled=True,
                )
            )
            s.add(
                DailyBriefing(
                    briefing_date=datetime.now(timezone.utc).date(),
                    category="daily",
                    digest_text="raw",
                    source_items=[
                        {"source": "每日 AI 资讯", "category": "ai", "title": "开源大模型推理速度翻倍"},
                        {"source": "娱乐八卦", "category": "hot", "title": "某明星官宣恋情"},
                    ],
                )
            )
            await save_daily_digest_config(
                s,
                {
                    "enabled": True,
                    "allow_member_trigger": True,
                    "preferred_tags": ["AI / 大模型"],
                    "excluded_tags": ["娱乐八卦", "加密货币 / 币圈"],
                    "max_items": 4,
                },
            )
            await s.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # 1. Group member sends standalone "今日热点" without @bot -> handled via daily_digest + tag filters injected
            r1 = await client.post(
                "/api/onebot/event",
                headers={"Authorization": "Bearer tok-v2311"},
                json={
                    "post_type": "message",
                    "message_type": "group",
                    "message_id": "m_digest_1",
                    "group_id": 486135657,
                    "user_id": 2222,
                    "sender": {"nickname": "群友B"},
                    "raw_message": "今日热点",
                },
            )
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["handled"] == "daily_digest"
            assert d1["cached"] is False
            assert "AI开源生态持续提速" in d1["bubbles"][0]
            assert len(llm_prompts) == 1
            assert "优先关注领域标签：AI / 大模型" in llm_prompts[0]
            assert "明确不关注/必须过滤排除的标签：娱乐八卦、加密货币 / 币圈" in llm_prompts[0]

            # 2. Second request same day hits Redis cache (zero extra LLM calls)
            r2 = await client.post(
                "/api/onebot/event",
                headers={"Authorization": "Bearer tok-v2311"},
                json={
                    "post_type": "message",
                    "message_type": "group",
                    "message_id": "m_digest_2",
                    "group_id": 486135657,
                    "user_id": 3333,
                    "sender": {"nickname": "群友C"},
                    "raw_message": "热点总结",
                },
            )
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["handled"] == "daily_digest"
            assert d2["cached"] is True
            assert len(llm_prompts) == 1

            # 3. Disable allow_member_trigger via API -> falls back to normal chat (not daily_digest shortcut)
            tok_resp = await client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "TestPassword2311!"},
            )
            headers = {"Authorization": f"Bearer {tok_resp.json()['access_token']}"}
            put_resp = await client.put(
                "/api/ops/daily-digest/config",
                headers=headers,
                json={"allow_member_trigger": False},
            )
            assert put_resp.status_code == 200
            assert put_resp.json()["allow_member_trigger"] is False

            r3 = await client.post(
                "/api/onebot/event",
                headers={"Authorization": "Bearer tok-v2311"},
                json={
                    "post_type": "message",
                    "message_type": "group",
                    "message_id": "m_digest_3",
                    "group_id": 486135657,
                    "user_id": 2222,
                    "sender": {"nickname": "群友B"},
                    "raw_message": "今日热点",
                },
            )
            assert r3.status_code == 200
            assert r3.json()["handled"] != "daily_digest"


@pytest.mark.asyncio
async def test_model_hub_retries_truncated_length_reply_with_thinking_disabled(db_session):
    from app.core.model_hub import ModelHubService
    from app.security import encrypt_secret

    assert sanitize_anti_ai_flavor("好呀（摇尾巴）以后常来") == "好呀以后常来"

    calls: list[dict] = []

    async def fake_http_caller(provider, api_key, messages, temperature=0.7, max_tokens=512, **kwargs):
        calls.append({"max_tokens": max_tokens, "disable_thinking": bool(kwargs.get("disable_thinking"))})
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {
                            "role": "assistant",
                            "content": "蹭饭那条简直照",
                            "reasoning_content": "先思考一下用户发的猫娘设定和群友昵称...",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 220},
            }
        return {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": "蹭饭那条简直照着蓝豆写的吧",
                    },
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 14},
        }

    master_key = "test-master-key-32-bytes-long-v2311"
    db_session.add(
        ModelProvider(
            slot="main_brain",
            role="primary",
            name="mock-thinking",
            protocol="openai_compatible",
            base_url="https://mock.local/v1",
            api_key_enc=encrypt_secret("sk-mock", master_key),
            model_name="deepseek-v4.1-flash",
            is_enabled=True,
        )
    )
    await db_session.flush()

    hub = ModelHubService(master_key=master_key, alert_service=MagicMock(), http_caller=fake_http_caller)
    res = await hub.chat_complete(
        session=db_session,
        slot="main_brain",
        messages=[{"role": "user", "content": "符合蓝豆是现象吗"}],
        max_tokens=220,
        disable_thinking=False,
    )
    assert res.content == "蹭饭那条简直照着蓝豆写的吧"
    assert len(calls) == 2
    assert calls[0]["disable_thinking"] is False
    assert calls[1]["disable_thinking"] is True
    assert calls[1]["max_tokens"] >= 360
