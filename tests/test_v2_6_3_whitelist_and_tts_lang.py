"""Regression tests for:
1. [P0] Group whitelist leak fix across proactive outreach, social actions, and unified SnowLuma outbound guard.
2. [P1] TTS supported-language discovery, protocol defaults, manual override, and unsupported-language natural refusal.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio

from app.core.access_control import check_outbound_access, save_access_control
from app.core.alert_service import AlertService
from app.core.brain_service import CompanionPipeline
from app.core.database import DatabaseManager
from app.core.event_bus import PluginEventBus
from app.core.gatekeeper import GatekeeperService
from app.core.identity_service import IdentityService
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.proactive_service import ProactiveOutreachService
from app.core.prompt_builder import build_prompt_messages
from app.core.redis_store import StateStore
from app.core.snowluma_adapter import SnowLumaAdapter
from app.core.social_action_service import SocialActionService
from app.core.tts_service import (
    DoubaoTTSService,
    detect_voice_intent,
    extract_requested_speech_language,
    get_default_tts_supported_languages,
    is_language_supported,
    normalize_language_code,
    normalize_supported_languages,
    resolve_tts_language_capabilities,
)
from app.models.db import (
    ChatMessage,
    DailyBriefing,
    ModelProvider,
    OutboxDelivery,
    PersonaVersion,
    QQIdentity,
    ScheduledFollowup,
)
from app.models.schemas import GatekeeperDecision, MessageEnvelope
from app.security import encrypt_secret

TEST_KEY = "unit-test-master-key-32bytes-v263!!"


@pytest_asyncio.fixture
async def db_session():
    mgr = DatabaseManager()
    mgr.init("sqlite+aiosqlite:///:memory:")
    await mgr.create_all()
    async with mgr.session_factory() as session:
        yield session
    await mgr.dispose()


# ===========================================================================
# Task 1: Group Whitelist Enforcement & Unified Outbound Guard
# ===========================================================================


def test_check_outbound_access_matrix():
    wl_cfg = {
        "group_mode": "whitelist",
        "group_whitelist": [486135657],
        "group_blacklist": [],
        "private_mode": "disabled",
        "private_whitelist": [],
        "private_blacklist": [],
        "exempt_admin_qq": True,
    }
    assert check_outbound_access(wl_cfg, scene="group", target_id=486135657) == (True, "ok")
    assert check_outbound_access(wl_cfg, scene="group", target_id=759047760) == (False, "group_not_in_whitelist")
    assert check_outbound_access(wl_cfg, scene="private", target_id=10001, admin_qq=10001) == (True, "admin_exempt")
    assert check_outbound_access(wl_cfg, scene="private", target_id=20002, admin_qq=10001) == (False, "private_disabled")

    bl_cfg = {
        "group_mode": "blacklist",
        "group_whitelist": [],
        "group_blacklist": [759047760],
        "private_mode": "blacklist",
        "private_whitelist": [],
        "private_blacklist": [30003],
        "exempt_admin_qq": True,
    }
    assert check_outbound_access(bl_cfg, scene="group", target_id=759047760) == (False, "group_blacklisted")
    assert check_outbound_access(bl_cfg, scene="group", target_id=486135657) == (True, "ok")
    assert check_outbound_access(bl_cfg, scene="private", target_id=30003) == (False, "private_blacklisted")


@pytest.mark.asyncio
async def test_cold_group_bubbles_strictly_respect_whitelist_even_with_historical_messages(db_session, caplog):
    await save_access_control(
        db_session,
        {
            "group_mode": "whitelist",
            "group_whitelist": [486135657],
            "group_blacklist": [],
        },
    )

    old_ts = datetime(2026, 12, 8, 0, 0, 0, tzinfo=timezone.utc)
    db_session.add_all(
        [
            QQIdentity(qq_id=10001, nickname="群友A"),
            ChatMessage(
                message_id="hist_non_wl",
                scene="group",
                group_id=759047760,
                sender_qq=10001,
                sender_display_name="群友A",
                raw_text="以前在非白名单群说过话",
                gatekeeper_decision="ambient",
                gatekeeper_score=0.0,
                created_at=old_ts,
            ),
            ChatMessage(
                message_id="hist_wl",
                scene="group",
                group_id=486135657,
                sender_qq=10001,
                sender_display_name="群友A",
                raw_text="白名单群里聊过游戏",
                gatekeeper_decision="ambient",
                gatekeeper_score=0.0,
                created_at=old_ts,
            ),
            DailyBriefing(
                briefing_date=datetime(2026, 12, 8, tzinfo=timezone.utc).date(),
                digest_text="今日热榜",
                source_items=[{"title": "热门新游发布实机演示"}],
                created_at=old_ts,
            ),
        ]
    )
    await db_session.flush()

    store = StateStore(force_memory=True)
    await store.connect()
    adapter = SnowLumaAdapter(http_url="http://mock-snowluma", bot_qq=888888, admin_qq=99999)
    sent_targets: list[tuple[str, int, str]] = []

    async def fake_send(action, params, echo):
        gid = params.get("group_id") or params.get("user_id")
        txt = params["message"][0]["data"].get("text", "")
        sent_targets.append((action, int(gid), txt))
        return "accepted", f"mid_{len(sent_targets)}"

    adapter._send = AsyncMock(side_effect=fake_send)

    model_hub = MagicMock()
    model_hub.chat_complete = AsyncMock(
        return_value=SimpleNamespace(content="刚看到那款新游放实机了，画面还挺顶的", provider_name="deepseek")
    )
    svc = ProactiveOutreachService(
        adapter=adapter,
        model_hub=model_hub,
        store=store,
        identity_service=IdentityService(),
        enabled=True,
    )
    now_day = datetime(2026, 12, 8, 6, 0, 0, tzinfo=timezone.utc)  # 14:00 Asia/Shanghai
    with caplog.at_level(logging.INFO):
        sent = await svc.run_cold_group_bubbles(db_session, now_utc=now_day)

    assert sent == 1
    assert len(sent_targets) == 1
    assert sent_targets[0][1] == 486135657
    assert all(gid != 759047760 for _, gid, _ in sent_targets)
    assert "759047760" in caplog.text and "group_not_in_whitelist" in caplog.text


@pytest.mark.asyncio
async def test_daily_digest_and_followups_strictly_filter_non_whitelisted_groups(db_session, caplog):
    await save_access_control(
        db_session,
        {
            "group_mode": "whitelist",
            "group_whitelist": [486135657],
            "group_blacklist": [],
        },
    )

    now = datetime(2026, 12, 8, 6, 0, 0, tzinfo=timezone.utc)  # 14:00 local
    recent = now - timedelta(hours=2)
    db_session.add_all(
        [
            QQIdentity(qq_id=10002, nickname="小王"),
            ChatMessage(
                message_id="m_non_wl_recent",
                scene="group",
                group_id=759047760,
                sender_qq=10002,
                sender_display_name="小王",
                raw_text="早上好呀",
                gatekeeper_decision="ambient",
                gatekeeper_score=0.0,
                created_at=recent,
            ),
            ChatMessage(
                message_id="m_wl_recent",
                scene="group",
                group_id=486135657,
                sender_qq=10002,
                sender_display_name="小王",
                raw_text="今天天气不错",
                gatekeeper_decision="ambient",
                gatekeeper_score=0.0,
                created_at=recent,
            ),
            ScheduledFollowup(
                scene="group",
                group_id=759047760,
                qq_id=10002,
                topic="非白名单群面试",
                context_summary="小王提到面试",
                due_at=now - timedelta(minutes=10),
                status="pending",
                created_at=now - timedelta(hours=12),
            ),
            ScheduledFollowup(
                scene="group",
                group_id=486135657,
                qq_id=10002,
                topic="白名单群考试",
                context_summary="小王提到考试",
                due_at=now - timedelta(minutes=10),
                status="pending",
                created_at=now - timedelta(hours=12),
            ),
            DailyBriefing(
                briefing_date=datetime(2026, 12, 8, tzinfo=timezone.utc).date(),
                digest_text="热点",
                source_items=[
                    {"title": "新AI模型开源发布", "category": "tech", "source": "热榜"},
                    {"title": "开源数据库性能翻倍", "category": "tech", "source": "热榜"},
                    {"title": "国内芯片新突破", "category": "tech", "source": "热榜"},
                ],
                created_at=recent,
            ),
        ]
    )
    await db_session.flush()

    store = StateStore(force_memory=True)
    await store.connect()
    adapter = SnowLumaAdapter(http_url="http://mock-snowluma", bot_qq=888888, admin_qq=99999)
    sent_groups: list[int] = []

    async def fake_send(action, params, echo):
        sent_groups.append(int(params["group_id"]))
        return "accepted", f"mid_{len(sent_groups)}"

    adapter._send = AsyncMock(side_effect=fake_send)
    svc = ProactiveOutreachService(
        adapter=adapter,
        model_hub=None,
        store=store,
        identity_service=IdentityService(),
        enabled=True,
    )

    with caplog.at_level(logging.INFO):
        sent_followups = await svc.run_due_followups(db_session, now_utc=now)
        digest_res = await svc.run_daily_hot_digest(
            db_session,
            now_utc=now,
            force=True,
            override_group_ids=[486135657, 759047760],
        )

    assert sent_followups == 1
    assert digest_res["sent_groups"] == [486135657]
    assert sent_groups == [486135657, 486135657]
    assert 759047760 not in sent_groups
    assert "Skipping scheduled followup" in caplog.text
    assert "Skipping daily digest for group 759047760" in caplog.text


@pytest.mark.asyncio
async def test_snowluma_unified_outbound_guard_blocks_non_whitelisted_group_and_exempts_admin(db_session):
    await save_access_control(
        db_session,
        {
            "group_mode": "whitelist",
            "group_whitelist": [486135657],
            "group_blacklist": [],
            "private_mode": "disabled",
            "exempt_admin_qq": True,
        },
    )
    adapter = SnowLumaAdapter(http_url="http://mock-snowluma", bot_qq=888888, admin_qq=10001)
    adapter._send = AsyncMock(return_value=("accepted", "mid_ok"))

    # All 4 outbound paths to non-whitelisted group 759047760 are hard-blocked before _send()
    d_msg = await adapter.send_message(db_session, "group", 759047760, "绝不该发出的暖群消息")
    d_ping = await adapter.send_group_ping(db_session, 759047760, 20002, "喊一下")
    d_voice = await adapter.send_voice(db_session, "group", 759047760, "AAAA")
    d_stk = await adapter.send_sticker(db_session, "group", 759047760, "https://example.com/a.png")
    for d in (d_msg, d_ping, d_voice, d_stk):
        assert d.status == "blocked"
        assert d.onebot_status == "blocked"
        assert "group_not_in_whitelist" in (d.error_message or "")
    adapter._send.assert_not_called()

    # Non-admin private message blocked under private_mode=disabled
    d_dm_block = await adapter.send_message(db_session, "private", 20002, "私聊")
    assert d_dm_block.status == "blocked"
    assert "private_disabled" in (d_dm_block.error_message or "")
    adapter._send.assert_not_called()

    # Whitelisted group allowed
    d_wl = await adapter.send_message(db_session, "group", 486135657, "白名单群正常发信")
    assert d_wl.status == "sent"
    # Admin private message allowed via exempt_admin_qq
    d_admin = await adapter.send_message(db_session, "private", 10001, "管理员私聊告警")
    assert d_admin.status == "sent"
    # Explicit bypass_acl=True (system alert channel) allowed even for another admin QQ
    d_bypass = await adapter.send_message(db_session, "private", 55555, "系统告警通道", bypass_acl=True)
    assert d_bypass.status == "sent"
    assert adapter._send.await_count == 3


@pytest.mark.asyncio
async def test_social_action_recall_tease_and_poke_respect_group_whitelist(db_session):
    await save_access_control(
        db_session,
        {
            "group_mode": "whitelist",
            "group_whitelist": [486135657],
            "group_blacklist": [],
        },
    )
    now = datetime.now(timezone.utc)
    db_session.add_all(
        [
            QQIdentity(qq_id=30001, nickname="熟人", relationship_level=8),
            ChatMessage(
                message_id="rc_1",
                scene="group",
                group_id=759047760,
                sender_qq=30001,
                sender_display_name="熟人",
                raw_text="哈哈",
                gatekeeper_decision="ambient",
                gatekeeper_score=0.0,
                created_at=now,
            ),
        ]
    )
    await db_session.flush()

    store = StateStore(force_memory=True)
    await store.connect()
    adapter = SnowLumaAdapter(http_url="http://mock-snowluma", bot_qq=888888, admin_qq=10001)
    adapter._send = AsyncMock(return_value=("accepted", "m1"))
    adapter.send_poke = AsyncMock(return_value={"ok": True})
    svc = SocialActionService(store=store, adapter=adapter, admin_qq=10001)

    res_tease = await svc.maybe_tease_group_recall(
        db_session,
        group_id=759047760,
        user_qq=30001,
        operator_qq=30001,
        message_id="rc_1",
        request_id="req_rc",
        roll_override=0.01,
    )
    assert res_tease is None
    adapter._send.assert_not_called()

    ok_poke, poke_res = await svc.execute_tool_call(
        db_session,
        fn_name="send_poke",
        args={"group_id": 759047760, "target_qq": 30001},
        actor_qq=10001,
        actor_name="管理员",
        origin_scene="private",
        origin_group_id=None,
        origin_message_id="m_poke",
        request_id="req_poke",
    )
    assert ok_poke is False
    assert "group_not_in_whitelist" in str(poke_res.get("error", ""))
    adapter.send_poke.assert_not_called()

    # Under group_mode=disabled, stale group_whitelist entries are NOT returned as active groups
    await save_access_control(
        db_session,
        {"group_mode": "disabled", "group_whitelist": [486135657]},
    )
    assert await svc.list_known_active_groups(db_session) == []


# ===========================================================================
# Task 2: TTS Language Capability Discovery & Unsupported-Language Refusal
# ===========================================================================


def test_tts_language_normalization_and_speech_request_extraction():
    assert normalize_language_code("中文") == "zh-CN"
    assert normalize_language_code("粤语") == "yue"
    assert normalize_language_code("cantonese") == "yue"
    assert normalize_language_code("zh-HK") == "yue"
    assert normalize_language_code("四川话") == "zh-sichuan"
    assert normalize_language_code("ja-JP") == "ja"
    assert normalize_language_code("火星语") == "火星语"
    assert normalize_supported_languages("中文, 粤语, en-US, yue") == ["zh-CN", "yue", "en"]

    assert is_language_supported("zh-CN", ["zh-CN"]) is True
    assert is_language_supported("yue", ["zh-CN"]) is False
    assert is_language_supported("yue", ["zh-CN", "yue"]) is True
    assert is_language_supported("方言", ["zh-CN"]) is False
    assert is_language_supported("方言", ["zh-CN", "zh-sichuan"]) is True
    assert is_language_supported("火星语", ["zh-CN", "en", "ja"]) is False

    # Supported & unsupported language/dialect speech extraction
    samples = [
        ("用粤语说，我来跟你玩", "yue"),
        ("粤语，我来跟你玩", "yue"),
        ("小呆呆用四川话说：你莫慌", "zh-sichuan"),
        ("说两句东北话听听", "zh-dongbei"),
        ("用上海话打个招呼", "zh-shanghai"),
        ("来句闽南语", "nan"),
        ("用英语语音回复我", "en"),
        ("用日语说一句早上好", "ja"),
        ("用韩语唱首歌", "ko"),
        ("用法语发条语音", "fr"),
        ("用德语自我介绍", "de"),
        ("用俄语说一句你好", "ru"),
        ("用西班牙语问好", "es"),
        ("用阿拉伯语念一下", "ar"),
        ("用泰语说萨瓦迪卡", "th"),
        ("用藏语说扎西德勒", "bo"),
        ("用维吾尔语说你好", "ug"),
        ("用火星语说一段", "火星语"),
    ]
    for text, expected_code in samples:
        extracted = extract_requested_speech_language(text)
        assert extracted is not None, f"Failed to detect speech language for: {text}"
        assert extracted["code"] == expected_code, f"Wrong code for {text}: {extracted}"

    # Quoted read request with language
    q_lang = extract_requested_speech_language("用日语念一下", has_reply_quote=True)
    assert q_lang is not None and q_lang["code"] == "ja"

    # Negative / non-speech / force_text guards
    for non_speech in (
        "别发语音，用粤语说，我来跟你玩",
        "你会用粤语说吗",
        "粤语，太难听懂了",
        "我刚才用粤语说过啦",
        "日语的早上好怎么写",
        "帮我把这句话翻译成法语",
        "英语怎么拼",
        "用成语说一下",
        "今天学了日语",
    ):
        assert extract_requested_speech_language(non_speech) is None, f"False positive on: {non_speech}"
    assert detect_voice_intent("你会用粤语说吗") == "default"
    assert detect_voice_intent("别发语音，用粤语说，我来跟你玩") == "force_text"


@pytest.mark.asyncio
async def test_tts_probe_discovers_remote_api_languages_and_respects_manual_override(db_session):
    hub = ModelHubService(master_key=TEST_KEY, alert_service=AlertService(master_key=TEST_KEY))

    # 1. Custom TTS gateway exposing /voices metadata API
    prov_api = await hub.upsert_provider(
        db_session,
        {
            "slot": "tts",
            "role": "primary",
            "name": "Custom-Multi-TTS",
            "protocol": "openai_tts",
            "base_url": "https://tts.example.test/v1/audio/speech",
            "model_name": "voice_daidai_multi",
            "api_key": "tok_test",
            "extra_config": {},
        },
    )

    async def mock_get(url, headers=None, timeout=None):
        if url.endswith("/voices"):
            return httpx.Response(
                200,
                json={
                    "voices": [
                        {
                            "id": "voice_daidai_multi",
                            "supported_languages": ["zh-CN", "en-US", "ja-JP", "cantonese"],
                        },
                        {
                            "id": "other_voice",
                            "supported_languages": ["fr-FR"],
                        },
                    ]
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    hub._http_client.get = AsyncMock(side_effect=mock_get)
    probe_res = await hub.probe_provider(db_session, prov_api.id)
    assert probe_res["ok"] is True
    assert probe_res["language_capability_source"] == "api"
    assert probe_res["supported_languages"] == ["zh-CN", "en", "ja", "yue"]
    assert prov_api.extra_config["supported_languages"] == ["zh-CN", "en", "ja", "yue"]
    assert prov_api.extra_config["language_capability_source"] == "api"

    # 2. Manual override takes precedence and is NOT overwritten by subsequent probe
    await hub.upsert_provider(
        db_session,
        {
            "slot": "tts",
            "role": "primary",
            "name": "Custom-Multi-TTS",
            "protocol": "openai_tts",
            "base_url": "https://tts.example.test/v1/audio/speech",
            "model_name": "voice_daidai_multi",
            "extra_config": {"supported_languages": ["中文", "英语"]},
        },
    )
    assert prov_api.extra_config["supported_languages"] == ["zh-CN", "en"]
    assert prov_api.extra_config["language_capability_source"] == "manual"

    probe_after_manual = await hub.probe_provider(db_session, prov_api.id)
    assert probe_after_manual["ok"] is True
    assert probe_after_manual["language_capability_source"] == "manual"
    assert probe_after_manual["supported_languages"] == ["zh-CN", "en"]
    await hub.aclose()


@pytest.mark.asyncio
async def test_doubao_seed_icl_v2_defaults_to_zh_en_per_official_docs_on_probe(db_session, monkeypatch):
    hub = ModelHubService(master_key=TEST_KEY, alert_service=AlertService(master_key=TEST_KEY))

    # Matches production volcengine/daidai-2 config (seed-icl-2.0: zh-CN + en per Volcengine docs 6561/1598757)
    prov_clone = await hub.upsert_provider(
        db_session,
        {
            "slot": "tts",
            "role": "primary",
            "name": "volcengine/daidai-2",
            "protocol": "doubao_tts",
            "base_url": "https://openspeech.bytedance.com/api/v3/tts/unidirectional",
            "model_name": "S_vJW5YO3l2",
            "api_key": "volc_test_key",
            "extra_config": {"cluster": "seed-icl-2.0", "resource_id": "seed-icl-2.0"},
        },
    )
    # Before probe: safe view immediately exposes official default ["zh-CN", "en"]
    safe_before = hub.to_safe_view(prov_clone)
    assert safe_before["supported_languages"] == ["zh-CN", "en"]
    assert safe_before["language_capability_source"] == "provider_default"

    monkeypatch.setattr(
        DoubaoTTSService,
        "_call_doubao_api",
        AsyncMock(return_value=(b"\xff\xfb\x90\x00" + b"\x00" * 400, 1.2)),
    )
    probe_res = await hub.probe_provider(db_session, prov_clone.id)
    assert probe_res["ok"] is True
    assert probe_res["supported_languages"] == ["zh-CN", "en"]
    assert probe_res["language_capability_source"] == "provider_default"
    assert prov_clone.extra_config["supported_languages"] == ["zh-CN", "en"]

    # Preset Doubao 3.0 multilingual voice defaults to ["zh-CN", "en"]
    prov_v3 = ModelProvider(
        slot="tts",
        role="fallback",
        name="doubao-3",
        protocol="doubao_tts",
        base_url="https://voice.cn-beijing.volces.com/api/v3/text-to-speech",
        model_name="multi_female_tuanzi_v3_uranus_bigtts",
        api_key_enc=encrypt_secret("k", TEST_KEY),
        extra_config={"model_id": "doubao-seed-tts-3.0"},
    )
    assert get_default_tts_supported_languages(prov_v3) == ["zh-CN", "en"]
    await hub.aclose()


@pytest.mark.asyncio
async def test_pipeline_refuses_unsupported_tts_language_naturally_and_allows_when_supported(db_session):
    db_session.add(
        PersonaVersion(
            version_tag="v_tts_lang",
            bot_name="小呆呆",
            aliases=["呆呆"],
            system_prompt="你是小呆呆。",
            few_shot_examples=[],
            banned_phrases=[],
            is_active=True,
        )
    )
    tts_prov = ModelProvider(
        slot="tts",
        role="primary",
        name="volcengine/daidai-2",
        protocol="doubao_tts",
        base_url="https://openspeech.bytedance.com/api/v3/tts/unidirectional",
        model_name="S_vJW5YO3l2",
        api_key_enc=encrypt_secret("volc_key", TEST_KEY),
        extra_config={"cluster": "seed-icl-2.0", "resource_id": "seed-icl-2.0"},
        is_enabled=True,
    )
    brain_prov = ModelProvider(
        slot="main_brain",
        role="primary",
        name="mock-brain",
        protocol="openai_compatible",
        base_url="https://api.example.test/v1",
        model_name="mock-chat",
        api_key_enc=encrypt_secret("brain_key", TEST_KEY),
        extra_config={},
        is_enabled=True,
    )
    db_session.add_all([tts_prov, brain_prov])
    await db_session.flush()

    captured_prompts: list[str] = []
    llm_reply_box = {"content": "<tts>[无奈]粤语我真不会讲，硬念出来怕你笑死</tts>"}

    async def fake_http_caller(provider, api_key, messages, temperature, max_tokens, **kwargs):
        captured_prompts.append("\n".join(str(m.get("content") or "") for m in messages))
        return {
            "choices": [{"message": {"content": llm_reply_box["content"]}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 15},
        }

    synth_calls: list[str] = []

    async def fake_synth(cleaned, meta, speed):
        synth_calls.append(cleaned)
        return b"FAKE_MP3_BYTES", 2.0

    store = StateStore(force_memory=True)
    await store.connect()
    hub = ModelHubService(master_key=TEST_KEY, alert_service=AlertService(master_key=TEST_KEY), http_caller=fake_http_caller)
    adapter = SnowLumaAdapter(http_url="http://mock-snowluma", bot_qq=888888, admin_qq=10001)
    adapter._send = AsyncMock(return_value=("accepted", "ob_mid"))
    tts_svc = DoubaoTTSService(master_key=TEST_KEY, synthesizer=fake_synth)

    pipeline = CompanionPipeline(
        store=store,
        identity_service=IdentityService(),
        gatekeeper=GatekeeperService(store=store),
        memory_service=MemoryService(),
        model_hub=hub,
        adapter=adapter,
        event_bus=PluginEventBus(),
        tts_service=tts_svc,
        admin_qq=10001,
        bubble_delay_max_seconds=0.0,
    )

    # Case 1: seed-icl-2.0 defaults to ["zh-CN", "en"] -> Cantonese request must NOT trigger TTS
    env_yue = MessageEnvelope(
        message_id="m_yue_1",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友A",
        raw_text="用粤语说，我来跟你玩",
        mentioned_qqs=[888888],
        self_qq=888888,
    )
    res_yue = await pipeline.process_envelope(db_session, env_yue)
    assert res_yue["handled"] == "direct_pass"
    assert synth_calls == []
    assert "[语音语种能力限制]" in captured_prompts[-1]
    assert "[方言/台词复述指令]" not in captured_prompts[-1]
    assert any("粤语我真不会讲" in b for b in res_yue["bubbles"])
    assert not any("<tts>" in b or "[无奈]" in b for b in res_yue["bubbles"])

    # Case 2: Japanese / Korean / French / Sichuanese / Martian requests also refuse in text without invoking TTS
    for idx, (msg_txt, reply_txt, expected_lang) in enumerate(
        [
            ("用日语说一句早上好", "日语语音我还真不会说，普通话倒是可以", "日语"),
            ("用韩语唱首歌", "韩语我真唱不来呀，换中文行不", "韩语"),
            ("用法语发条语音", "法语我真不会讲呀，别为难我了", "法语"),
            ("小呆呆用四川话说：你莫慌", "四川话我真不太会讲，硬念容易变味", "四川话"),
            ("用火星语说一段", "火星语超纲啦，我真不会说", "火星语"),
        ],
        start=2,
    ):
        llm_reply_box["content"] = reply_txt
        env = MessageEnvelope(
            message_id=f"m_lang_{idx}",
            scene="group",
            group_id=486135657,
            sender_qq=1001,
            sender_nickname="群友A",
            raw_text=msg_txt,
            mentioned_qqs=[888888],
            self_qq=888888,
        )
        res = await pipeline.process_envelope(db_session, env)
        assert res["handled"] == "direct_pass"
        assert synth_calls == []
        assert "[语音语种能力限制]" in captured_prompts[-1]
        assert expected_lang in captured_prompts[-1]

    # Case 2b: English IS supported by seed-icl-2.0 default ["zh-CN", "en"] -> triggers TTS normally!
    llm_reply_box["content"] = "<tts>[轻快]Good morning, how is your day going?</tts>"
    env_en_ok = MessageEnvelope(
        message_id="m_en_ok",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友A",
        raw_text="用英语语音回复我",
        mentioned_qqs=[888888],
        self_qq=888888,
    )
    res_en = await pipeline.process_envelope(db_session, env_en_ok)
    assert res_en["handled"] == "voice_answer"
    assert len(synth_calls) == 1
    assert "Good morning" in synth_calls[0]
    assert "[语音语种能力限制]" not in captured_prompts[-1]
    synth_calls.clear()

    # Case 3: Quoted read_quote with unsupported language bypasses TTS shortcut and refuses in text
    llm_reply_box["content"] = "粤语我不会念呀，换普通话行不行"
    env_quote_yue = MessageEnvelope(
        message_id="m_q_yue",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友A",
        raw_text="用粤语念一下",
        expanded_reply_text="群友B: 今晚吃火锅",
        quoted_text="今晚吃火锅",
        mentioned_qqs=[888888],
        self_qq=888888,
    )
    res_q = await pipeline.process_envelope(db_session, env_quote_yue)
    assert res_q["handled"] == "direct_pass"
    assert synth_calls == []
    assert "[语音语种能力限制]" in captured_prompts[-1]

    # Case 4: Once admin manually enables Cantonese ("yue") in supported_languages, Cantonese recite triggers TTS!
    tts_prov.extra_config = {
        "cluster": "seed-icl-2.0",
        "resource_id": "seed-icl-2.0",
        "supported_languages": ["zh-CN", "yue"],
        "language_capability_source": "manual",
    }
    await db_session.flush()
    llm_reply_box["content"] = "<tts>[粤语]我嚟同你玩呀</tts>"
    env_yue_ok = MessageEnvelope(
        message_id="m_yue_ok",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友A",
        raw_text="用粤语说，我来跟你玩",
        mentioned_qqs=[888888],
        self_qq=888888,
    )
    res_ok = await pipeline.process_envelope(db_session, env_yue_ok)
    assert res_ok["handled"] == "voice_answer"
    assert len(synth_calls) == 1
    assert "我嚟同你玩呀" in synth_calls[0]
    assert "[方言/台词复述指令]" in captured_prompts[-1]
    assert "[语音语种能力限制]" not in captured_prompts[-1]
    await hub.aclose()
