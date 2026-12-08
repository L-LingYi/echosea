"""Regression tests for 2026-12-08 EchoSea bot runtime fixes and DeepSeek official Search API."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import select

from app.core.alert_service import AlertService
from app.core.brain_service import CompanionPipeline
from app.core.event_bus import PluginEventBus
from app.core.gatekeeper import (
    GatekeeperService,
    is_contextless_short_fragment,
    is_direct_second_person_followup,
)
from app.core.identity_service import IdentityService
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.proactive_service import ProactiveOutreachService
from app.core.prompt_builder import (
    build_prompt_messages,
    contains_cantonese_dialect,
    is_performance_recite_request,
    is_practical_question_request,
)
from app.core.redis_store import StateStore
from app.core.search_orchestrator import SearchOrchestrator
from app.core.snowluma_adapter import SnowLumaAdapter
from app.core.tts_service import (
    detect_voice_intent,
    extract_dialect_recite_request,
    resolve_v3_context_text,
)
from app.core.web_perception_service import (
    WebPerceptionService,
    build_deepseek_search_url,
    is_deepseek_search_provider,
)
from app.models.db import ModelProvider, PersonaVersion
from app.models.schemas import GatekeeperDecision, MessageEnvelope


# ---------------------------------------------------------------------------
# 1. [P0] Stale cancellation after search filler + search query cap
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_search_with_filler_not_cancelled_by_face_or_intervening_message():
    from app.core.database import DatabaseManager

    mgr = DatabaseManager()
    mgr.init("sqlite+aiosqlite:///:memory:")
    await mgr.create_all()
    try:
        search_started = asyncio.Event()
        allow_search_finish = asyncio.Event()

        async def slow_search(query: str):
            search_started.set()
            await allow_search_finish.wait()
            return [{"title": "黑神话与近期热门游戏", "url": "https://example.com/games", "summary": "最近热门游戏盘点"}]

        async def mock_llm(_p, _k, messages, _t, _m, tools=None, **_kw):
            has_tool = any(m.get("role") == "tool" for m in messages)
            if not has_tool:
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "等我翻翻最近的游戏单子哈",
                                "tool_calls": [
                                    {
                                        "id": "call_games_1",
                                        "type": "function",
                                        "function": {"name": "web_search", "arguments": '{"query": "2026 最近好玩的游戏"}'},
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20},
                }
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                "最近口碑不错的有几款新游，联机和单机都有得选。\n"
                                "你要是偏爱肉鸽或者合作开黑，我可以再按类型给你挑两款细说。"
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 150, "completion_tokens": 45},
            }

        store = StateStore(force_memory=True)
        hub = ModelHubService("k-p0-stale", AlertService("k-p0-stale"), http_caller=mock_llm)
        async with mgr.session_factory() as s_init:
            await hub.upsert_provider(
                s_init,
                {
                    "slot": "main_brain",
                    "role": "primary",
                    "name": "Brain-Stale",
                    "protocol": "openai_compatible",
                    "base_url": "https://api.example.com/v1",
                    "model_name": "deepseek-chat",
                    "api_key": "k",
                },
            )
            await s_init.commit()

        web_perc = WebPerceptionService(master_key="k-p0-stale", search_caller=slow_search)
        sent_records: list[tuple[str, str | None]] = []
        adapter = SnowLumaAdapter(http_url="", bot_qq=888888)
        orig_send = adapter.send_message

        async def spy_send(session, scene, target_id, text, reply_to_msg_id=None):
            sent_records.append((text, reply_to_msg_id))
            return await orig_send(session, scene, target_id, text, reply_to_msg_id=reply_to_msg_id)

        adapter.send_message = spy_send  # type: ignore[method-assign]

        pipe = CompanionPipeline(
            store=store,
            identity_service=IdentityService(),
            gatekeeper=GatekeeperService(store=store),
            memory_service=MemoryService(),
            model_hub=hub,
            adapter=adapter,
            event_bus=PluginEventBus(),
            web_perception=web_perc,
            bubble_delay_min_seconds=0.05,
            bubble_delay_max_seconds=0.05,
        )

        async def _run_env(env: MessageEnvelope):
            async with mgr.session_factory() as s:
                out = await pipe.process_envelope(s, env)
                await s.commit()
                return out

        task_search = asyncio.create_task(
            _run_env(
                MessageEnvelope(
                    message_id="msg_game_req",
                    scene="group",
                    group_id=486135657,
                    sender_qq=50001,
                    sender_nickname="阿凯",
                    raw_text="小呆呆，盘点一下最近好玩的游戏",
                    mentioned_qqs=[888888],
                    self_qq=888888,
                )
            )
        )
        await asyncio.wait_for(search_started.wait(), timeout=2.0)

        # Simulate exact 11:03:44 face 178 arriving while search is running (does not bump generation)
        gen_before_face = pipe._group_generations.get(486135657)
        face_task = asyncio.create_task(
            _run_env(
                MessageEnvelope(
                    message_id="msg_face_178",
                    scene="group",
                    group_id=486135657,
                    sender_qq=50001,
                    sender_nickname="阿凯",
                    raw_text="",
                    media_meta=[{"type": "face", "id": "178"}],
                    self_qq=888888,
                )
            )
        )
        await asyncio.sleep(0.02)
        assert pipe._group_generations.get(486135657) == gen_before_face

        # Also simulate another group member sending a brief message (bumps generation!) before search finishes
        chatter_task = asyncio.create_task(
            _run_env(
                MessageEnvelope(
                    message_id="msg_intervene",
                    scene="group",
                    group_id=486135657,
                    sender_qq=50002,
                    sender_nickname="老王",
                    raw_text="蹲一个推荐",
                    self_qq=888888,
                )
            )
        )
        await asyncio.sleep(0.05)
        allow_search_finish.set()

        res_search = await task_search
        res_face = await face_task
        await chatter_task

        assert res_face["handled"] == "silent"
        assert res_search["handled"] == "direct_pass"
        assert res_search["cancelled_stale"] is False
        assert res_search["filler"] == "等我翻翻最近的游戏单子哈"
        assert len(res_search["bubbles"]) == 2
        # Filler + 2 answer bubbles were all delivered; first answer bubble quotes original request
        assert len(sent_records) == 3
        assert sent_records[0][0] == "等我翻翻最近的游戏单子哈"
        assert sent_records[1][1] == "msg_game_req"
        assert "口碑不错" in sent_records[1][0]
    finally:
        await mgr.dispose()


@pytest.mark.asyncio
async def test_search_orchestrator_caps_queries_and_deduplicates(db_session):
    search_calls: list[str] = []

    async def fake_search(query: str):
        search_calls.append(query)
        return [{"title": f"结果-{query}", "url": "https://example.com/r", "summary": "测试摘要"}]

    llm_calls: list[dict] = []

    async def fake_chat_complete(**kwargs):
        llm_calls.append(kwargs)
        return SimpleNamespace(
            content="整理好了，推荐这几款游戏。",
            tool_calls=[],
            raw_message={"role": "assistant", "content": "整理好了，推荐这几款游戏。"},
        )

    hub = SimpleNamespace(chat_complete=AsyncMock(side_effect=fake_chat_complete))
    wp = WebPerceptionService(master_key="k", search_caller=fake_search)
    orch = SearchOrchestrator(model_hub=hub, web_perception=wp, max_search_calls=2, max_total_tool_calls=3)

    persona = PersonaVersion(
        version_tag="t_cap",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    env = MessageEnvelope(
        message_id="m_cap",
        scene="group",
        group_id=1001,
        sender_qq=2001,
        sender_nickname="测试",
        raw_text="盘点最近好玩的游戏",
        self_qq=888888,
    )
    dec = GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="direct")
    initial = SimpleNamespace(
        content="等我查一下",
        tool_calls=[
            {"id": "c1", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "2026 好玩游戏"}'}},
            {"id": "c2", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "2026  好玩游戏"}'}},
            {"id": "c3", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "第三个多余搜索"}'}},
            {"id": "c4", "type": "function", "function": {"name": "web_search", "arguments": '{"query": "第四个多余搜索"}'}},
        ],
        raw_message={"role": "assistant", "content": "等我查一下"},
    )
    _, queries = await orch.execute_isolated_search_session(
        session=db_session,
        persona=persona,
        memory_ctx={"l5_self_state": {"energy_level": 80, "mood": "relaxed"}, "l1_working": [], "l1_group_to_dm_bridge": [], "l3_episodes": []},
        envelope=env,
        decision=dec,
        briefing_text="",
        base_messages=[{"role": "user", "content": "盘点最近好玩的游戏"}],
        initial_completion=initial,
        request_id="req_cap_test",
    )
    # Round sliced to max 2 calls and duplicate query hit cache -> only 1 real search!
    assert len(search_calls) == 1
    assert queries == ["2026 好玩游戏"]
    assert llm_calls[0].get("disable_thinking") is True


# ---------------------------------------------------------------------------
# 2. [P0] DeepSeek official Search API (/v1/tools/search)
# ---------------------------------------------------------------------------
def test_deepseek_search_url_normalization_and_provider_detection():
    assert build_deepseek_search_url("https://api.deepseek.com") == "https://api.deepseek.com/v1/tools/search"
    assert build_deepseek_search_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1/tools/search"
    assert build_deepseek_search_url("https://api.deepseek.com/v1/tools/search") == "https://api.deepseek.com/v1/tools/search"
    assert is_deepseek_search_provider(SimpleNamespace(slot="web_search", protocol="deepseek_search", base_url="https://proxy.example.com/v1")) is True
    assert is_deepseek_search_provider(SimpleNamespace(slot="web_search", protocol="openai_compatible", base_url="https://api.deepseek.com/v1/tools/search")) is True
    assert is_deepseek_search_provider(SimpleNamespace(slot="web_search", protocol="tavily", base_url="https://api.tavily.com/search")) is False


@pytest.mark.asyncio
async def test_deepseek_search_fast_search_probe_discover_and_fallback(monkeypatch, db_session):
    seen_requests: list[tuple[str, dict, dict]] = []
    fail_deepseek = [False]

    def respond(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content) if request.content else {}
        seen_requests.append((url, dict(request.headers), body))
        if "/v1/tools/search" in url:
            if fail_deepseek[0]:
                return httpx.Response(502, json={"error": "upstream down"})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "2026 年度热门独立游戏盘点",
                            "site_name": "机核",
                            "site_icon": "https://example.com/icon.png",
                            "authority": 3,
                            "rerank_score": 2.18,
                            "date": "2026-12-07",
                            "url": "https://example.com/gcores-games",
                            "summary": "汇总今年口碑最高的五款独立与联机新作。",
                        }
                    ]
                },
            )
        if "cn.bing.com/search" in url:
            return httpx.Response(
                200,
                text='<ol><li class="b_algo"><h2><a href="https://example.com/fb">Bing回退标题</a></h2><div class="b_caption"><p>Bing回退摘要</p></div></li></ol>',
            )
        return httpx.Response(404)

    client_cls = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client_cls(transport=httpx.MockTransport(respond), **kw))

    master_key = "test-deepseek-search-key"
    hub = ModelHubService(master_key, AlertService(master_key))
    prov = await hub.upsert_provider(
        db_session,
        {
            "slot": "web_search",
            "role": "primary",
            "name": "DeepSeek 官方搜索",
            "protocol": "deepseek_search",
            "base_url": "https://api.deepseek.com/v1",
            "model_name": "deepseek-search",
            "api_key": "sk-ds-fake-test",
            "timeout_seconds": 10,
            "extra_config": {"max_results": 3},
        },
    )
    await db_session.flush()

    # 1. Native fast_search hits /v1/tools/search and parses summary + site_name + date + url
    svc = WebPerceptionService(master_key=master_key, default_free_search_enabled=True)
    formatted = await svc.fast_search(db_session, "最近好玩的游戏")
    assert "2026 年度热门独立游戏盘点" in formatted
    assert "汇总今年口碑最高的五款独立与联机新作" in formatted
    assert "机核" in formatted
    assert "2026-12-07" in formatted
    assert "https://example.com/gcores-games" in formatted
    assert seen_requests[0][0] == "https://api.deepseek.com/v1/tools/search"
    assert seen_requests[0][1].get("authorization") == "Bearer sk-ds-fake-test"
    assert seen_requests[0][2] == {"query": "最近好玩的游戏", "max_results": 3}
    assert prov.last_health_status == "healthy"

    # 2. Health probe uses /v1/tools/search (not /chat/completions)
    probe_res = await hub.probe_provider(db_session, prov.id)
    assert probe_res["ok"] is True
    assert "search_ready(1 results" in probe_res["sample_reply"]

    # 3. discover_models returns DeepSeek Search preset
    disc = await hub.discover_models(
        db_session,
        slot="web_search",
        protocol="deepseek_search",
        base_url="https://api.deepseek.com/v1/tools/search",
    )
    assert disc["ok"] is True
    assert any(m["id"] == "deepseek-search" for m in disc["models"])

    # 4. On upstream error, gracefully falls back to free Bing search
    fail_deepseek[0] = True
    fb_out = await svc.fast_search(db_session, "测试回退")
    assert "Bing回退标题" in fb_out
    assert "Bing回退摘要" in fb_out
    assert prov.last_health_status == "error"


# ---------------------------------------------------------------------------
# 3. [P1] Cantonese recite voice intent, Baocaiming, and stale dialect isolation
# ---------------------------------------------------------------------------
def test_dialect_recite_voice_intent_and_context_text():
    assert extract_dialect_recite_request("用粤语说，我来跟你玩") == ("粤语", "我来跟你玩")
    assert extract_dialect_recite_request("粤语，我来跟你玩") == ("粤语", "我来跟你玩")
    assert extract_dialect_recite_request("用粤语说，我从来都不会输") == ("粤语", "我从来都不会输")
    assert extract_dialect_recite_request("小呆呆用四川话说：你莫慌") == ("四川话", "你莫慌")
    # Negative guards
    assert extract_dialect_recite_request("你会用粤语说吗") is None
    assert extract_dialect_recite_request("粤语，太难听懂了") is None
    assert extract_dialect_recite_request("我刚才用粤语说过啦") is None

    assert detect_voice_intent("用粤语说，我来跟你玩") == "answer_voice"
    assert detect_voice_intent("粤语，我来跟你玩") == "answer_voice"
    assert detect_voice_intent("用粤语说，我从来都不会输") == "answer_voice"
    assert detect_voice_intent("别发语音，用粤语说，我来跟你玩") == "force_text"
    assert detect_voice_intent("你会用粤语说吗") == "default"

    assert "粤语" in resolve_v3_context_text("粤语")
    assert "口音" in resolve_v3_context_text("粤语")


def test_baocaiming_and_stale_cantonese_isolation_in_prompt():
    assert contains_cantonese_dialect("嚟啦，你想点玩先？") is True
    assert contains_cantonese_dialect("好呀，输咗唔准赖账㗎") is True
    assert contains_cantonese_dialect("今天晚饭吃啥呀") is False
    assert is_performance_recite_request("来一段报菜名") is True
    assert is_performance_recite_request("帮我来个贯口报菜名") is True
    assert is_performance_recite_request("今晚吃什么菜") is False

    persona = PersonaVersion(
        version_tag="t_dialect",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    now_local = datetime(2026, 12, 8, 19, 2, 5, tzinfo=timezone(timedelta(hours=8)))
    stale_02am = datetime(2026, 12, 8, 2, 5, 42, tzinfo=timezone(timedelta(hours=8)))

    mem_ctx = {
        "l5_self_state": {"energy_level": 85, "mood": "relaxed"},
        "l4_acquaintance": {"relationship_level": 120, "public_profile": {}},
        "l4_group_slang": [],
        "l2_ambient_summaries": ["凌晨大家在玩粤语，小呆呆回了：好呀，输咗唔准赖账㗎"],
        "l1_group_to_dm_bridge": [],
        "l3_episodes": [],
        "l1_working": [
            {
                "sender_qq": 1001,
                "sender": "群友A",
                "text": "用粤语说，我来跟你玩",
                "is_bot": False,
                "created_at": stale_02am.isoformat(),
            },
            {
                "sender_qq": 888888,
                "sender": "小呆呆",
                "text": "好呀，输咗唔准赖账㗎",
                "is_bot": True,
                "created_at": stale_02am.isoformat(),
            },
        ],
    }
    env_bcm = MessageEnvelope(
        message_id="m_bcm",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友A",
        raw_text="来一段报菜名",
        expanded_reply_text="小呆呆: 你们今晚都打算吃点啥热乎的？",
        self_qq=888888,
    )
    msgs_bcm = build_prompt_messages(
        persona=persona,
        memory_ctx=mem_ctx,
        envelope=env_bcm,
        decision=GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="reply"),
        current_time=now_local,
    )
    joined_bcm = "\n".join(str(m.get("content") or "") for m in msgs_bcm)
    assert "输咗唔准赖账㗎" not in joined_bcm
    assert "[早先粤语互动已略]" in joined_bcm
    assert "[语言/口音重置]" in joined_bcm
    assert "[曲艺/贯口表演指令]" in joined_bcm

    # Conversely, an explicit Cantonese recite request injects the recite directive
    env_yue = MessageEnvelope(
        message_id="m_yue",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友A",
        raw_text="粤语，我来跟你玩",
        self_qq=888888,
    )
    msgs_yue = build_prompt_messages(
        persona=persona,
        memory_ctx=mem_ctx,
        envelope=env_yue,
        decision=GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="voice"),
        current_time=now_local,
    )
    joined_yue = "\n".join(str(m.get("content") or "") for m in msgs_yue)
    assert "[方言/台词复述指令]" in joined_yue
    assert "我来跟你玩" in joined_yue
    assert "[语言/口音重置]" not in joined_yue


# ---------------------------------------------------------------------------
# 4. [P1] Practical troubleshooting question vs flirting + soft_entry silence
# ---------------------------------------------------------------------------
def test_practical_question_routes_to_direct_explanation_not_flirting():
    assert is_practical_question_request("为什么别人有图我没有图") is True
    assert is_practical_question_request("为什么啊") is True
    assert is_practical_question_request("打开一直报错怎么回事") is True
    assert is_practical_question_request("为什么谈恋爱这么难") is False

    persona = PersonaVersion(
        version_tag="t_prac",
        bot_name="小呆呆",
        aliases=["呆呆"],
        system_prompt="你是小呆呆。",
        few_shot_examples=[],
        banned_phrases=[],
        is_active=True,
    )
    mem_ctx = {
        "l5_self_state": {"energy_level": 80, "mood": "relaxed"},
        "l4_acquaintance": {"relationship_level": 100, "public_profile": {}},
        "l4_group_slang": [],
        "l2_ambient_summaries": [],
        "l1_group_to_dm_bridge": [],
        "l3_episodes": [],
        "l1_working": [],
    }
    env = MessageEnvelope(
        message_id="m_noimg",
        scene="group",
        group_id=486135657,
        sender_qq=1002,
        sender_nickname="群友B",
        raw_text="为什么别人有图我没有图",
        self_qq=888888,
    )
    msgs = build_prompt_messages(
        persona=persona,
        memory_ctx=mem_ctx,
        envelope=env,
        decision=GatekeeperDecision(action="direct_pass", target="bot", score=1.0, reason="direct"),
    )
    joined = "\n".join(str(m.get("content") or "") for m in msgs)
    assert "【就事论事解答模式】" in joined
    assert "微茶反撩" not in joined


@pytest.mark.asyncio
async def test_cold_group_contextless_fragment_silenced_and_soft_entry_self_silent(db_session):
    assert is_contextless_short_fragment("不到啊") is True
    assert is_contextless_short_fragment("不知道") is True
    assert is_contextless_short_fragment("因为我想你了") is False
    assert is_contextless_short_fragment("有人吗？") is False

    store = StateStore(force_memory=True)
    gk = GatekeeperService(store=store, soft_entry_threshold=0.65)

    async def scorer_067(_env, _target):
        return {"target": "group_open", "score": 0.67, "reason": "ambiguous short remark"}

    env_cold = MessageEnvelope(
        message_id="m_budao",
        scene="group",
        group_id=486135657,
        sender_qq=3001,
        sender_nickname="群友C",
        raw_text="不到啊",
        self_qq=888888,
    )
    dec = await gk.evaluate(env_cold, "小呆呆", ["呆呆"], llm_scorer=scorer_067)
    assert dec.action == "silent"

    # Even if a borderline soft_entry reaches Main Brain, returning [SILENT] or lost-context meta-line suppresses send
    for llm_reply in ("[SILENT]", "你这是在接哪句啊，我一下没跟上"):
        sent_msgs: list[str] = []

        async def mock_llm(_p, _k, _msgs, _t, _m, **_kw):
            return {"choices": [{"message": {"content": llm_reply}}]}

        hub = ModelHubService("k-se-silent", AlertService("k-se-silent"), http_caller=mock_llm)
        await hub.upsert_provider(
            db_session,
            {
                "slot": "main_brain",
                "role": "primary",
                "name": "Brain-SE",
                "protocol": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "model_name": "m1",
                "api_key": "k",
            },
        )
        adapter = SnowLumaAdapter(http_url="", bot_qq=888888)

        async def spy_send(_s, _sc, _tid, text, reply_to_msg_id=None):
            sent_msgs.append(text)
            return SimpleNamespace(id=1, status="sent", onebot_status="accepted", onebot_message_id="1")

        adapter.send_message = spy_send  # type: ignore[method-assign]
        st2 = StateStore(force_memory=True)
        await st2.record_group_bot_activity(486135657, ttl_seconds=300)
        gk2 = GatekeeperService(store=st2, soft_entry_threshold=0.60)

        async def pass_soft_entry(**_kw):
            return GatekeeperDecision(action="soft_entry", target="group_open", score=0.68, reason="borderline")

        gk2.evaluate = AsyncMock(side_effect=pass_soft_entry)  # type: ignore[method-assign]
        pipe = CompanionPipeline(
            store=st2,
            identity_service=IdentityService(),
            gatekeeper=gk2,
            memory_service=MemoryService(),
            model_hub=hub,
            adapter=adapter,
            event_bus=PluginEventBus(),
        )
        res = await pipe.process_envelope(
            db_session,
            MessageEnvelope(
                message_id=f"m_se_{len(llm_reply)}",
                scene="group",
                group_id=486135657,
                sender_qq=3002,
                sender_nickname="群友D",
                raw_text="那也没办法咯",
                self_qq=888888,
            ),
        )
        assert res["handled"] == "soft_entry_self_silent"
        assert sent_msgs == []


# ---------------------------------------------------------------------------
# 5. [P1] Recent interaction direct emotional follow-up not dropped by warmth
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_recent_interaction_direct_emotional_followup_passes_gatekeeper(db_session):
    assert is_direct_second_person_followup("因为我想你了") is True
    assert is_direct_second_person_followup("那你呢") is True
    assert is_direct_second_person_followup("今天吃火锅") is False

    # Part A: E2E brain_delivery records per-user attention when bot replies to a soft_entry image!
    async def mock_llm(_p, _k, _msgs, _t, _m, **_kw):
        return {"choices": [{"message": {"content": "小猪崽怎么这么乖，头上还别着个小熊"}}]}

    store = StateStore(force_memory=True)
    hub = ModelHubService("k-att-e2e", AlertService("k-att-e2e"), http_caller=mock_llm)
    await hub.upsert_provider(
        db_session,
        {
            "slot": "main_brain",
            "role": "primary",
            "name": "Brain-Att",
            "protocol": "openai_compatible",
            "base_url": "https://api.example.com/v1",
            "model_name": "m1",
            "api_key": "k",
        },
    )
    gk = GatekeeperService(store=store, soft_entry_threshold=0.70)
    orig_eval = gk.evaluate
    gk.evaluate = AsyncMock(  # type: ignore[method-assign]
        return_value=GatekeeperDecision(action="soft_entry", target="group_open", score=0.78, reason="cute image")
    )
    pipe = CompanionPipeline(
        store=store,
        identity_service=IdentityService(),
        gatekeeper=gk,
        memory_service=MemoryService(),
        model_hub=hub,
        adapter=SnowLumaAdapter(http_url="", bot_qq=888888),
        event_bus=PluginEventBus(),
    )
    env_img = MessageEnvelope(
        message_id="m_pig_img",
        scene="group",
        group_id=486135657,
        sender_qq=1983133592,
        sender_nickname="群友X",
        raw_text="",
        media_meta=[{"type": "image", "url": "https://example.com/pig.jpg"}],
        self_qq=888888,
    )
    res_img = await pipe.process_envelope(db_session, env_img)
    assert res_img["handled"] == "soft_entry"
    assert await store.get_user_attention_age_seconds(486135657, 1983133592) is not None

    # Restore real GatekeeperService.evaluate and simulate 134s elapsed (18:44:20 -> 18:46:34)
    gk.evaluate = orig_eval  # type: ignore[method-assign]
    att_key = "attention:486135657:1983133592"
    att_val = await store.get_json(att_key)
    att_val["ts"] -= 134.0
    await store.set_json(att_key, att_val, ttl_seconds=260)

    # Part B: 18:46:34 same user says "因为我想你了" with moderate LLM score 0.47 -> must PASS!
    async def miss_you_scorer(_env, _target):
        return {"target": "group_open", "score": 0.47, "reason": "emotional line"}

    env_miss = MessageEnvelope(
        message_id="m_miss_you",
        scene="group",
        group_id=486135657,
        sender_qq=1983133592,
        sender_nickname="群友X",
        raw_text="因为我想你了",
        self_qq=888888,
    )
    dec_miss = await gk.evaluate(env_miss, "小呆呆", ["呆呆"], llm_scorer=miss_you_scorer)
    assert dec_miss.action == "soft_entry"
    assert dec_miss.target == "bot"

    # Part C: Even without personal attention key (e.g. warmth-only window, same speaker), still passes!
    await store.clear_user_attention(486135657, 1983133592)
    await store.set_json("group_bot_active:486135657", {"ts": datetime.now(timezone.utc).timestamp() - 134.0}, ttl_seconds=330)
    dec_warm = await gk.evaluate(env_miss, "小呆呆", ["呆呆"], llm_scorer=miss_you_scorer)
    assert dec_warm.action == "soft_entry"
    assert dec_warm.target == "bot"

    # Guardrail: if LLM explicitly classifies as other_user, still stays silent!
    async def other_user_scorer(_env, _target):
        return {"target": "other_user", "score": 0.47, "reason": "talking to peer"}

    dec_other = await gk.evaluate(env_miss, "小呆呆", ["呆呆"], llm_scorer=other_user_scorer)
    assert dec_other.action == "silent"
    assert dec_other.target == "other_user"


# ---------------------------------------------------------------------------
# 6. [P2] Proactive cold-group cross-group dedup & persona boundary
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_proactive_cold_bubbles_cross_group_dedup_and_persona_boundary():
    assert ProactiveOutreachService.is_proactive_boundary_violation(
        "这降温冻得我手指头都懒得伸出被窝，你们今晚都打算吃点啥热乎的？"
    ) is True
    assert ProactiveOutreachService.is_proactive_boundary_violation(
        "这冷天儿，我连手指头都不想从兜里掏出来。"
    ) is True
    assert ProactiveOutreachService.is_proactive_boundary_violation(
        "刚刷到新游戏发售预告，看着玩法挺上头的"
    ) is False

    assert ProactiveOutreachService.is_proactive_duplicate(
        "这降温冻得手指头都懒得动，你们今晚吃啥热乎的",
        ["这冷天儿，我连手指头都不想从兜里掏出来。"],
    ) is True

    store = StateStore(force_memory=True)
    sent_bubbles: list[tuple[int, str]] = []
    adapter = MagicMock()
    adapter.bot_qq = 888888

    async def fake_send(_s, _scene, gid, text):
        sent_bubbles.append((gid, text))
        return SimpleNamespace(status="sent", onebot_message_id=f"m_{len(sent_bubbles)}")

    adapter.send_message = AsyncMock(side_effect=fake_send)
    identity_svc = MagicMock()
    identity_svc.ensure_bot_identity_stub = AsyncMock()

    seen_prompts: list[str] = []
    # Group 1 attempt 1 -> boundary violation -> retry -> clean bubble 1
    # Group 2 attempt 1 -> duplicate of bubble 1 -> retry -> distinct bubble 2
    llm_outputs = iter(
        [
            "这冷天儿，我连手指头都不想从兜里掏出来。",
            "听说新开源模型跑分挺猛，有人试过本地部署没",
            "听说新开源模型跑分挺猛，有人试过部署没",
            "新游戏宣传片看着美术真顶，你们蹲不蹲首发",
        ]
    )

    async def fake_chat_complete(**kwargs):
        msgs = kwargs.get("messages") or []
        seen_prompts.append("\n".join(str(m.get("content") or "") for m in msgs))
        return SimpleNamespace(content=next(llm_outputs), provider_name="deepseek")

    model_hub = MagicMock()
    model_hub.chat_complete = AsyncMock(side_effect=fake_chat_complete)

    svc = ProactiveOutreachService(
        store=store,
        adapter=adapter,
        identity_service=identity_svc,
        model_hub=model_hub,
        enabled=True,
    )
    svc._is_sleeping_hour = AsyncMock(return_value=False)

    briefing = SimpleNamespace(
        source_items=[
            {"title": "新开源模型发布并刷新榜单"},
            {"title": "热门动作新游公布实机预告片"},
        ]
    )
    old_ts = datetime(2026, 12, 8, 0, 0, 0, tzinfo=timezone.utc)

    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    res_brief = MagicMock(); res_brief.scalar_one_or_none.return_value = briefing
    res_groups = MagicMock(); res_groups.all.return_value = [(759047760, old_ts), (486135657, old_ts)]
    res_acl = MagicMock(); res_acl.scalar_one_or_none.return_value = None
    res_empty = MagicMock(); res_empty.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(
        side_effect=[res_brief, res_groups, res_acl, res_empty, res_empty, res_empty, res_empty]
    )

    now_day = datetime(2026, 12, 8, 6, 0, 0, tzinfo=timezone.utc)
    sent = await svc.run_cold_group_bubbles(session, now_utc=now_day)
    assert sent == 2
    assert len(sent_bubbles) == 2
    assert sent_bubbles[0] == (759047760, "听说新开源模型跑分挺猛，有人试过本地部署没")
    assert sent_bubbles[1] == (486135657, "新游戏宣传片看着美术真顶，你们蹲不蹲首发")
    # Group 2 prompt received Group 1's bubble in avoidance block AND rotated to the 2nd briefing item
    assert "听说新开源模型跑分挺猛" in seen_prompts[2]
    assert "热门动作新游公布实机预告片" in seen_prompts[2]
