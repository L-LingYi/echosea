"""Regression tests for v2.3.10 production dialogue & ops audit fixes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.proactive_service import ProactiveOutreachService
from app.core.prompt_builder import build_prompt_messages
from app.models.schemas import GatekeeperDecision, MessageEnvelope


def _make_ep(ep_id, title, content, importance=0.7, created_hours_ago=24.0, last_recalled_hours_ago=None):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=ep_id, title=title, content=content, importance=importance,
        created_at=now - timedelta(hours=created_hours_ago),
        last_recalled_at=(now - timedelta(hours=last_recalled_hours_ago)) if last_recalled_hours_ago is not None else None,
        embedding_json=None, emotional_salience=0.4, emotion_valence=0.2,
        is_anniversary=False, recall_count=0, is_archived=False,
    )


def test_memory_cooldown_prevents_overfitting_on_unrelated_query():
    svc = MemoryService()
    ep_otter = _make_ep(1, "小海獭捡石头", "讲过小海獭捡最圆石头的故事", importance=0.88, created_hours_ago=48, last_recalled_hours_ago=1.0)
    ep_game = _make_ep(2, "星露谷联机", "群友喜欢星露谷养老", importance=0.72, created_hours_ago=12, last_recalled_hours_ago=None)
    ranked = svc._hybrid_rank_episodes([ep_otter, ep_game], "今天晚饭吃啥", None, None, limit=2)
    ids = [e.id for e in ranked]
    assert 1 not in ids
    # v2.4.0 Relevance Floor: unrelated dinner query must NOT inject unrelated game memories
    assert ids == []


def test_memory_cooldown_still_allows_direct_lexical_match():
    svc = MemoryService()
    ep_otter = _make_ep(1, "小海獭捡石头", "讲过小海獭捡最圆石头的故事", importance=0.88, created_hours_ago=48, last_recalled_hours_ago=1.0)
    ep_game = _make_ep(2, "星露谷联机", "群友喜欢星露谷养老", importance=0.72, created_hours_ago=12, last_recalled_hours_ago=None)
    ranked = svc._hybrid_rank_episodes([ep_otter, ep_game], "再提一下小海獭捡石头", None, None, limit=2)
    assert ranked[0].id == 1


@pytest.mark.asyncio
async def test_proactive_cold_bubble_skips_instead_of_robotic_fallback_when_llm_empty():
    store = MagicMock()
    store.get_json = AsyncMock(return_value=None)
    store.set_json = AsyncMock()
    adapter = MagicMock()
    adapter.send_message = AsyncMock()
    model_hub = MagicMock()
    model_hub.chat_complete = AsyncMock(return_value=SimpleNamespace(content="", provider_name="deepseek"))

    svc = ProactiveOutreachService(store=store, adapter=adapter, identity_service=MagicMock(), model_hub=model_hub, enabled=True)
    svc._is_sleeping_hour = AsyncMock(return_value=False)

    briefing = SimpleNamespace(source_items=[{"title": "[宽带症候群] AI FDE 实战: 我在国家会议中心布 Wi-Fi"}])
    old_ts = datetime(2026, 12, 5, 0, 0, 0, tzinfo=timezone.utc)

    session = MagicMock()
    res_brief = MagicMock(); res_brief.scalar_one_or_none.return_value = briefing
    res_groups = MagicMock(); res_groups.all.return_value = [(123456, old_ts)]
    res_acl = MagicMock(); res_acl.scalar_one_or_none.return_value = None
    res_amb = MagicMock(); res_amb.scalars.return_value.all.return_value = []
    res_expr = MagicMock(); res_expr.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(side_effect=[res_brief, res_groups, res_acl, res_amb, res_expr])

    now_day = datetime(2026, 12, 5, 6, 0, 0, tzinfo=timezone.utc)
    sent = await svc.run_cold_group_bubbles(session, now_utc=now_day)
    assert sent == 0
    adapter.send_message.assert_not_called()
    call_kwargs = model_hub.chat_complete.call_args.kwargs
    assert call_kwargs.get("disable_thinking") is True
    assert call_kwargs.get("max_tokens", 0) >= 180


def test_prompt_builder_includes_voice_capability_and_anti_cross_speaker_rules():
    env = MessageEnvelope(
        message_id="m1", scene="group", group_id=1001, sender_qq=2002,
        display_name="无情老六忙", raw_text="用语音说句话",
    )
    persona = SimpleNamespace(bot_name="小呆呆", aliases=["呆呆"], system_prompt="你是小呆呆", style_examples=[], few_shot_examples=[], speech_style="", core_values="", banned_phrases=[], background="", personality_traits=[])
    decision = GatekeeperDecision(action="direct_pass", score=1.0, target="bot", reason="direct")
    memory_ctx = {
        "l1_working": [], "l1_group_to_dm_bridge": [], "l2_ambient_summaries": [],
        "l3_episodes": [{"title": "旧故事", "content": "小海獭", "created_at": None}],
        "l4_acquaintance_card": {}, "l4_approved_slang": [],
        "l5_self_state": {"mood": "relaxed", "energy_level": 80},
    }
    msgs = build_prompt_messages(persona, memory_ctx, env, decision)
    full = "\n".join(str(m.get("content") or "") for m in msgs)
    assert "具备真实语音发送能力" in full
    assert "严禁说「我发不出语音" in full
    assert "绝不把别人刚才提的要求或吐槽安到" in full
    assert "禁止夹杂突兀英文词" in full
    assert "切勿重复旧故事" in full


@pytest.mark.asyncio
async def test_model_hub_auto_disables_thinking_for_short_main_brain_calls():
    hub = ModelHubService(master_key="test-secret-key", alert_service=MagicMock())
    captured = {}

    class _FakeResp:
        def raise_for_status(self): return None
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    async def _fake_post(url, headers=None, json=None, timeout=None):
        captured["payload"] = dict(json or {})
        return _FakeResp()

    hub._http_client = SimpleNamespace(post=_fake_post)
    provider = SimpleNamespace(
        slot="main_brain", base_url="https://opencode.ai/inference/go/openai/v1",
        model_name="deepseek-v4.1-flash", extra_config={}, timeout_seconds=15,
    )
    await hub._call_openai_compatible(provider, "k", [{"role": "user", "content": "hi"}], 0.7, 120)
    assert captured["payload"].get("thinking") == {"type": "disabled"}
    assert captured["payload"].get("reasoning_effort") == "none"

def test_fuzzy_trace_memory_clarity_and_flashbulb_protection():
    now = datetime.now(timezone.utc)
    fresh = _make_ep(10, "新事", "今天聊的", created_hours_ago=12)
    mid = _make_ep(11, "上周", "上周聊的", created_hours_ago=24 * 7)
    old_plain = _make_ep(12, "旧日常", "二十天前的普通闲聊", created_hours_ago=24 * 20)
    old_flash = _make_ep(13, "高情绪旧事", "特别开心的一天", created_hours_ago=24 * 30)
    old_flash.emotional_salience = 0.80
    assert MemoryService._classify_memory_clarity(fresh, now) == "vivid"
    assert MemoryService._classify_memory_clarity(mid, now) == "impression"
    assert MemoryService._classify_memory_clarity(old_plain, now) == "fuzzy_gist"
    assert MemoryService._classify_memory_clarity(old_flash, now) == "vivid"


def test_associative_one_hop_recall_links_shared_entity():
    svc = MemoryService()
    now = datetime.now(timezone.utc)
    ep1 = _make_ep(21, "周末联机逃脱者2", "群友想周末联机打逃脱者2", created_hours_ago=24)
    ep2 = _make_ep(22, "群友逃脱者2鸽子", "上次约逃脱者2结果大家全鸽了", created_hours_ago=72)
    ep3 = _make_ep(23, "午饭吃拉面", "中午吃了豚骨拉面", created_hours_ago=12)
    assoc = svc._spread_associative_recall([ep1], [ep1, ep2, ep3], now)
    assert assoc is not None and assoc.id == 22


@pytest.mark.asyncio
async def test_mood_cross_user_hostility_shield_and_memory_resonance():
    from app.core.mood_service import MoodDriftService

    mem_store = {}
    store = MagicMock()
    store.get_json = AsyncMock(side_effect=lambda k: mem_store.get(k))
    async def _set(k, v, ttl_seconds=None):
        mem_store[k] = v
    store.set_json = AsyncMock(side_effect=_set)

    mood = MoodDriftService(store=store)
    # User A teases bot -> negative bleed to global should be damped (8% of -0.25 = -0.02)
    await mood.observe_interaction("你个笨蛋太菜了", addressed_to_bot=True, user_qq=111)
    assert mem_store[mood.KEY]["valence"] >= -0.03

    # High-salience warm recalled memory nudges snapshot valence up with resonance hint
    snap = {"valence": 0.0, "prompt_hint": "心情平和"}
    out = await mood.apply_memory_resonance(
        [{"title": "一起看烟花", "emotional_salience": 0.85, "emotion_valence": 0.80}],
        user_qq=222,
        snapshot=snap,
    )
    assert out["valence"] > 0.0
    assert "温暖回忆" in out.get("memory_resonance_hint", "")