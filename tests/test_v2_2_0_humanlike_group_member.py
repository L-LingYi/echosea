"""EchoSea v2.2.0 regression tests: humanlike group-member speech, air perception, link preview, lookup tool & P1 fixes."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from app.config import Settings
from app.core.alert_service import AlertService
from app.core.gatekeeper import GatekeeperService, is_short_filler
from app.core.model_hub import ModelHubService
from app.core.mood_service import MoodDriftService
from app.core.prompt_builder import build_prompt_messages, detect_recent_bot_cliche_streak
from app.core.redis_store import StateStore
from app.core.snowluma_adapter import SnowLumaAdapter
from app.core.social_action_service import SOCIAL_TOOL_NAMES, SocialActionService
from app.core.tts_service import DoubaoTTSService
from app.core.web_perception_service import WebPerceptionService
from app.models.db import ChatMessage, ModelProvider, PersonaVersion, QQIdentity
from app.models.schemas import GatekeeperDecision, MessageEnvelope
from app.security import encrypt_secret


def test_v220_settings_and_persona_defaults():
    settings = Settings()
    assert settings.app_version == "2.3.14"
    assert settings.main_brain_temperature == pytest.approx(0.82)
    assert settings.main_brain_frequency_penalty == pytest.approx(0.20)
    assert settings.link_preview_enabled is True

    persona_path = Path(__file__).resolve().parents[1] / "persona.json"
    pdata = json.loads(persona_path.read_text(encoding="utf-8"))
    assert pdata["version_tag"].startswith("echosea_v2_")
    assert "40%" not in pdata["system_prompt"]
    assert "微茶" in pdata["system_prompt"]
    assert len(pdata["few_shot_examples"]) >= 6


@pytest.mark.asyncio
async def test_v220_short_filler_and_group_rhythm_gatekeeper():
    assert is_short_filler("我了") is True
    assert is_short_filler("我了我了") is True
    assert is_short_filler("666") is True
    assert is_short_filler("没错") is False
    assert is_short_filler("卫戍要玩舟吗吗") is False

    store = StateStore(force_memory=True)
    gk = GatekeeperService(store=store, soft_entry_threshold=0.78, max_consecutive_turns=4)
    # Put user in hot attention window
    await store.record_user_attention(486135657, 1983133592, 80)

    # Short filler inside hot attention window should NOT get 0.35 discount
    dec = await gk.evaluate(
        envelope=MessageEnvelope(
            message_id="m_filler_1",
            scene="group",
            group_id=486135657,
            sender_qq=1983133592,
            sender_nickname="蓝豆",
            raw_text="我了我了",
            self_qq=2164459727,
        ),
        bot_name="小呆呆",
        aliases=["呆呆"],
    )
    assert dec.action == "silent"

    # Sliding-window group rhythm classifies filler_burst
    for idx in range(3):
        rhythm = await store.record_group_rhythm(
            486135657, 1000 + idx, text_len=2, is_filler=True
        )
    assert rhythm["mode"] == "filler_burst"

    # Emoji-like cooldown fires once then cools down
    assert await store.try_acquire_emoji_like_cooldown(486135657, cooldown_seconds=90) is True
    assert await store.try_acquire_emoji_like_cooldown(486135657, cooldown_seconds=90) is False


def test_v220_prompt_builder_cache_stability_and_repeat_guard():
    persona = PersonaVersion(
        version_tag="v2.2.1",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[{"user": "晚饭吃啥", "assistant": "火锅吧"}],
        banned_phrases=[],
    )
    env = MessageEnvelope(
        message_id="m1",
        scene="private",
        sender_qq=2445955246,
        sender_nickname="灵丶弈",
        raw_text="去群里喊一下蓝豆",
        self_qq=2164459727,
    )
    dec = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="dm")
    mem = {
        "l4_acquaintance": {"relationship_level": 50},
        "l5_self_state": {"energy_level": 45, "mood": "sleepy", "current_activity": "睡前刷手机困困的"},
        "l1_working": [],
        "l1_group_to_dm_bridge": [],
        "l2_ambient_summaries": ["刚才群里在聊逃脱者2"],
        "l3_episodes": [],
    }
    msgs = build_prompt_messages(
        persona=persona,
        memory_ctx=mem,
        envelope=env,
        decision=dec,
        briefing_text="今日热点摘要",
        enable_social_tools=True,
        known_groups_hint=["486135657"],
        link_previews=["[分享卡片] 血色铁轨 — 试玩版"],
    )
    # Semi-static prefix should NOT contain mutable l2_ambient_summaries
    semi_static = msgs[-3]["content"]
    dynamic_sys = msgs[-2]["content"]
    assert "今日刷网背景常识" in semi_static
    assert "近期群聊边缘旁听摘要" not in semi_static
    assert "近期群聊边缘旁听摘要" in dynamic_sys
    # Must NOT force sleepy activity roleplay into prompt
    assert "睡前刷手机困困的" not in dynamic_sys
    assert "486135657" in dynamic_sys
    assert "血色铁轨" in dynamic_sys
    assert "lookup_group_member" in msgs[0]["content"]

    # Near-duplicate consecutive bot replies trigger pseudo-DRY warning
    hint = detect_recent_bot_cliche_streak(
        [
            {"is_bot": True, "text": "就一个“我了”？被你噎得没词儿了吧~"},
            {"is_bot": True, "text": "你这“我了”都要连发两遍，是词儿不够用了吧~"},
        ],
        bot_name="小呆呆",
    )
    assert hint is not None


@pytest.mark.asyncio
async def test_v220_lookup_group_member_and_auto_group_resolution(db_session):
    store = StateStore(force_memory=True)
    adapter = SnowLumaAdapter(http_url="http://127.0.0.1:9", bot_qq=2164459727)
    svc = SocialActionService(store=store, adapter=adapter, admin_qq=2445955246)
    assert "lookup_group_member" in SOCIAL_TOOL_NAMES

    ident = QQIdentity(
        qq_id=1983133592,
        nickname="如果情绪有天气  那我困在阴天里",
        known_names=["蓝豆"],
        group_cards={"486135657": "如果情绪有天气"},
        relationship_level=15,
    )
    db_session.add(ident)
    db_session.add(
        ChatMessage(
            message_id="msg_seed_1",
            scene="group",
            group_id=486135657,
            sender_qq=1983133592,
            sender_display_name="如果情绪有天气",
            raw_text="666",
            gatekeeper_decision="silent",
        )
    )
    await db_session.commit()

    ok, res = await svc.execute_tool_call(
        db_session,
        fn_name="lookup_group_member",
        args={"query": "蓝豆"},
        actor_qq=2445955246,
        actor_name="灵丶弈",
        origin_scene="private",
        origin_group_id=None,
        origin_message_id="m_dm_1",
        request_id="req_lookup_1",
    )
    assert ok is True
    assert res["matches"][0]["qq_id"] == 1983133592
    assert 486135657 in res["matches"][0]["group_ids"]
    assert 486135657 in res["known_groups"]


@pytest.mark.asyncio
async def test_v220_link_card_preview_and_ssrf_guard():
    wp = WebPerceptionService(master_key="k" * 32, webpage_fetch_enabled=True)
    urls, cards = wp.extract_urls_and_cards(
        "看看这个 https://example.com/game?id=1 和内网 http://127.0.0.1:8000/secret",
        media_meta=[{"type": "json", "title": "血色铁轨", "desc": "中文试玩版"}],
    )
    assert "https://example.com/game?id=1" in urls
    assert any("血色铁轨" in c for c in cards)
    previews = await wp.preview_links(
        "http://127.0.0.1:8000/secret",
        media_meta=[{"type": "json", "title": "血色铁轨", "desc": "中文试玩版"}],
    )
    assert any("血色铁轨" in p for p in previews)
    assert not any("127.0.0.1" in p for p in previews)


@pytest.mark.asyncio
async def test_v220_model_hub_no_false_warning_on_tool_calls_and_tts_health(db_session, caplog):
    master_key = "test-master-key-32-bytes-minimum!!"
    p_llm = ModelProvider(
        slot="main_brain",
        role="primary",
        name="test/deepseek",
        protocol="openai_compatible",
        base_url="https://api.example.com/v1",
        model_name="deepseek-v4.1-flash",
        api_key_enc=encrypt_secret("sk-test", master_key),
        is_enabled=True,
    )
    p_tts = ModelProvider(
        slot="tts",
        role="primary",
        name="volcengine/daidai-2",
        protocol="doubao_tts",
        base_url="https://openspeech.bytedance.com",
        model_name="S_test",
        api_key_enc=encrypt_secret("tok-test", master_key),
        is_enabled=True,
    )
    db_session.add_all([p_llm, p_tts])
    await db_session.commit()

    async def fake_http(provider, api_key, messages, temperature, max_tokens, **kwargs):
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "reasoning_content": "thinking about tool",
                        "tool_calls": [
                            {"id": "tc_1", "type": "function", "function": {"name": "web_search", "arguments": '{"query":"test"}'}}
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 40},
        }

    hub = ModelHubService(master_key=master_key, alert_service=AlertService(master_key=master_key), http_caller=fake_http)
    with caplog.at_level(logging.WARNING, logger="app.core.model_hub"):
        res = await hub.chat_complete(
            db_session,
            slot="main_brain",
            messages=[{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "web_search", "parameters": {"type": "object"}}}],
        )
    assert len(res.tool_calls) == 1
    assert not any("returned empty content with reasoning_content" in r.message for r in caplog.records)

    async def fake_synth(text, voice_cfg, speed):
        return b"FAKE_MP3", 1.5

    tts = DoubaoTTSService(master_key=master_key, synthesizer=fake_synth)
    out = await tts.synthesize_and_record(db_session, "private", 1001, "测试语音")
    assert out["ok"] is True
    await db_session.refresh(p_tts)
    assert p_tts.last_health_status == "healthy"
    assert p_tts.last_health_ms is not None

    # Mood drift reacts to everyday banter cues
    mood = MoodDriftService(store=StateStore(force_memory=True))
    snap = await mood.observe_interaction("笑死，太好玩了", addressed_to_bot=True)
    assert snap["valence"] > 0.0
