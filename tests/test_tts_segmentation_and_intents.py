"""Tests for TTS Plan B: relaxed intents, sentence splitting, multi-segment synthesis, and BrainPipeline trace details."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core.alert_service import AlertService
from app.core.brain_service import CompanionPipeline
from app.core.event_bus import PluginEventBus
from app.core.gatekeeper import GatekeeperService
from app.core.identity_service import IdentityService
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.prompt_builder import build_prompt_messages
from app.core.redis_store import StateStore
from app.core.snowluma_adapter import SnowLumaAdapter
from app.core.tts_service import (
    DoubaoTTSService,
    detect_voice_intent,
    max_chars_for_tts,
    split_text_for_tts,
)
from app.models.db import PipelineTrace, SelfLifeState, TTSDelivery
from app.models.schemas import MessageEnvelope

JIANG_JIN_JIU_204 = (
    "君不见黄河之水天上来，奔流到海不复回。君不见高堂明镜悲白发，朝如青丝暮成雪。"
    "人生得意须尽欢，莫使金樽空对月。天生我材必有用，千金散尽还复来。"
    "烹羊宰牛且为乐，会须一饮三百杯。岑夫子，丹丘生，将进酒，杯莫停。"
    "与君歌一曲，请君为我倾耳听。钟鼓馔玉不足贵，但愿长醉不复醒。"
    "古来圣贤皆寂寞，惟有饮者留其名。陈王昔时宴平乐，斗酒十千恣欢谑。"
    "主人何为言少钱，径须沽取对君酌。五花马，千金裘，呼儿将出换美酒，与尔同销万古愁。"
)


def test_detect_voice_intent_relaxed_and_precedence():
    # Relaxed non-quote triggers
    assert detect_voice_intent("再读一遍将进酒") == "answer_voice"
    assert detect_voice_intent("念一下这段话") == "answer_voice"
    assert detect_voice_intent("朗读一下") == "answer_voice"
    assert detect_voice_intent("来个全文朗诵") == "answer_voice"
    assert detect_voice_intent("把这句念出来") == "answer_voice"
    assert detect_voice_intent("背给我听") == "answer_voice"

    # Quote triggers take precedence when replying to a quoted message
    assert detect_voice_intent("读一遍", has_reply_quote=True) == "read_quote"
    assert detect_voice_intent("念一下", has_reply_quote=True) == "read_quote"
    assert detect_voice_intent("朗诵一下", has_reply_quote=True) == "read_quote"

    # force_text always wins
    assert detect_voice_intent("别发语音，再读一遍", has_reply_quote=True) == "force_text"
    assert detect_voice_intent("用文字念一下") == "force_text"

    # Negative cases (avoid false positives)
    assert detect_voice_intent("我刚读了一遍文档") == "default"
    assert detect_voice_intent("今天天气真好") == "default"
    assert detect_voice_intent("好想念你啊") == "default"
    assert detect_voice_intent("这是个好概念啊") == "default"
    assert detect_voice_intent("别念叨了") == "default"
    assert detect_voice_intent("你读书真多") == "default"
    assert detect_voice_intent("已读不回") == "default"
    assert detect_voice_intent("复读机啊") == "default"
    assert detect_voice_intent("书里读到的") == "default"

    # Natural colloquial voice/recite/listen triggers
    assert detect_voice_intent("念啊") == "answer_voice"
    assert detect_voice_intent("小呆呆念啊") == "answer_voice"
    assert detect_voice_intent("给我念一段小王子") == "answer_voice"
    assert detect_voice_intent("帮我念首诗") == "answer_voice"
    assert detect_voice_intent("念念这句") == "answer_voice"
    assert detect_voice_intent("读两句听听") == "answer_voice"
    assert detect_voice_intent("想听你的声音") == "answer_voice"
    assert detect_voice_intent("想听你说话") == "answer_voice"
    assert detect_voice_intent("说来听听") == "answer_voice"
    assert detect_voice_intent("发个语音") == "answer_voice"
    assert detect_voice_intent("开麦") == "answer_voice"
    assert detect_voice_intent("念啊", has_reply_quote=True) == "read_quote"
    assert detect_voice_intent("帮我念念", has_reply_quote=True) == "read_quote"
    assert detect_voice_intent("不方便听，念一下也不行") == "force_text"


def test_max_chars_and_split_text_for_tts():
    # Sleepy speed = 0.88, max_duration = 45.0 -> 45 * 4.2 * 0.88 = 166.32 -> 166
    limit = max_chars_for_tts(45.0, 0.88)
    assert limit == 166
    assert round(max(1.0, limit / (4.2 * 0.88)), 2) <= 45.0

    # Short text stays single chunk
    assert split_text_for_tts("今晚吃火锅！", limit) == ["今晚吃火锅！"]

    # 204-char poem splits cleanly into 2 sentence-aligned chunks
    chunks = split_text_for_tts(JIANG_JIN_JIU_204, limit)
    assert len(chunks) == 2
    assert all(len(c) <= limit for c in chunks)
    assert chunks[0].endswith("。")
    assert "".join(chunks) == JIANG_JIN_JIU_204

    # Punctuation-free long string falls back to hard slicing
    raw_long = "啊" * 350
    hard_chunks = split_text_for_tts(raw_long, 166)
    assert len(hard_chunks) == 3
    assert [len(c) for c in hard_chunks] == [166, 166, 18]


@pytest.mark.asyncio
async def test_synthesize_segments_and_record_success_limits_and_rollback(db_session):
    calls: list[str] = []

    async def ok_synth(text, opts, speed):
        calls.append(text)
        return f"AUDIO:{len(text)}".encode("utf-8"), 18.0

    tts = DoubaoTTSService(master_key="k", max_duration_seconds=45.0, max_segments=3, synthesizer=ok_synth)
    res = await tts.synthesize_segments_and_record(
        db_session,
        scene="group",
        target_id=486135657,
        text=JIANG_JIN_JIU_204,
        intent="answer_voice",
        emotion="sleepy",
        request_id="req_poem_ok",
    )
    assert res["ok"] is True
    assert res["segment_count"] == 2
    assert len(res["segments"]) == 2
    assert len(calls) == 2
    assert res["duration_seconds"] == 36.0

    rows = list(
        (await db_session.execute(select(TTSDelivery).where(TTSDelivery.request_id == "req_poem_ok"))).scalars().all()
    )
    assert len(rows) == 2
    assert all(r.synthesis_status == "synthesized" for r in rows)

    # Exceeding max_segments (4 chunks) -> 0 synthesizer calls, single fallback_text row
    calls.clear()
    too_long = JIANG_JIN_JIU_204 * 3
    res_over = await tts.synthesize_segments_and_record(
        db_session,
        scene="group",
        target_id=486135657,
        text=too_long,
        intent="answer_voice",
        emotion="sleepy",
        request_id="req_poem_over",
    )
    assert res_over["ok"] is False
    assert len(calls) == 0
    assert res_over["reason"].startswith("exceeded_max_segments_3(")

    # Daily char limit pre-check across combined chunks -> 0 synthesizer calls
    tts_limited = DoubaoTTSService(
        master_key="k",
        max_duration_seconds=45.0,
        max_segments=3,
        daily_char_limit=100,
        synthesizer=ok_synth,
    )
    res_lim = await tts_limited.synthesize_segments_and_record(
        db_session,
        scene="group",
        target_id=486135657,
        text=JIANG_JIN_JIU_204,
        intent="answer_voice",
        emotion="sleepy",
        request_id="req_poem_limit",
    )
    assert res_lim["ok"] is False
    assert res_lim["reason"] == "tts_daily_char_limit_exceeded"
    assert len(calls) == 0

    # Mid-batch error: chunk 1 succeeds, chunk 2 fails -> chunk 1 marked skipped/fallback_text
    attempt = 0

    async def fail_second(text, opts, speed):
        nonlocal attempt
        attempt += 1
        if attempt == 2:
            raise TimeoutError("upstream timeout")
        return b"AUDIO_SEG_1", 15.0

    tts_partial = DoubaoTTSService(master_key="k", max_duration_seconds=45.0, max_segments=3, synthesizer=fail_second)
    res_partial = await tts_partial.synthesize_segments_and_record(
        db_session,
        scene="group",
        target_id=486135657,
        text=JIANG_JIN_JIU_204,
        intent="answer_voice",
        emotion="sleepy",
        request_id="req_poem_partial",
    )
    assert res_partial["ok"] is False
    assert res_partial["fallback_text"] == JIANG_JIN_JIU_204
    partial_rows = list(
        (
            await db_session.execute(
                select(TTSDelivery).where(TTSDelivery.request_id == "req_poem_partial").order_by(TTSDelivery.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(partial_rows) == 2
    assert partial_rows[0].synthesis_status == "synthesized"
    assert partial_rows[0].onebot_status == "skipped"
    assert partial_rows[0].status == "fallback_text"
    assert partial_rows[1].synthesis_status == "failed"


@pytest.mark.asyncio
async def test_prompt_builder_includes_voice_length_guidance(db_session):
    persona = SimpleNamespace(bot_name="小呆呆", aliases=["呆呆"], system_prompt="你是小呆呆", few_shot_examples=[])
    env = MessageEnvelope(
        message_id="m_voice_prompt",
        scene="group",
        group_id=486135657,
        sender_qq=1001,
        sender_nickname="群友",
        raw_text="用语音背将进酒",
        self_qq=999999,
    )
    from app.models.schemas import GatekeeperDecision

    mem_ctx = await MemoryService().assemble_context(
        db_session,
        scene=env.scene,
        sender_qq=env.sender_qq,
        group_id=env.group_id,
        query_text=env.raw_text,
    )
    msgs = build_prompt_messages(
        persona=persona,
        memory_ctx=mem_ctx,
        envelope=env,
        decision=GatekeeperDecision(action="direct_pass", target="group_open", score=1.0, reason="explicit"),
    )
    sys_texts = "\n".join(m["content"] for m in msgs if m["role"] == "system")
    assert "120 字以内" in sys_texts
    assert "自动分段发送" in sys_texts


@pytest.mark.asyncio
async def test_brain_pipeline_multi_segment_voice_and_trace_fallback(db_session, monkeypatch):
    monkeypatch.setattr("app.core.brain_service.asyncio.sleep", AsyncMock())
    store = StateStore(force_memory=True)
    adapter = SnowLumaAdapter(bot_qq=999999)
    send_voice_calls: list[str] = []
    send_msg_calls: list[str] = []

    async def fake_send_voice(session, scene, target_id, audio_b64):
        send_voice_calls.append(audio_b64)
        return SimpleNamespace(
            status="sent",
            onebot_status="accepted",
            onebot_echo=f"echo_{len(send_voice_calls)}",
            onebot_message_id=str(9000 + len(send_voice_calls)),
            request_id=None,
        )

    async def fake_send_msg(session, scene, target_id, text, reply_to_msg_id=None):
        send_msg_calls.append(text)
        return SimpleNamespace(
            id=len(send_msg_calls),
            status="sent",
            onebot_status="accepted",
            onebot_echo="echo_txt",
            onebot_message_id="9999",
            request_id=None,
        )

    adapter.send_voice = fake_send_voice  # type: ignore[method-assign]
    adapter.send_message = fake_send_msg  # type: ignore[method-assign]

    async def ok_synth(text, opts, speed):
        return f"MP3:{len(text)}".encode("utf-8"), 19.0

    tts = DoubaoTTSService(master_key="k", max_duration_seconds=45.0, max_segments=3, synthesizer=ok_synth)
    model_hub = ModelHubService(master_key="k" * 32, alert_service=AlertService(master_key="k" * 32))
    model_hub.is_budget_fuse_active = AsyncMock(return_value=False)  # type: ignore[method-assign]
    model_hub.chat_complete = AsyncMock()  # type: ignore[method-assign]
    model_hub.embed_text = AsyncMock(return_value=None)  # type: ignore[method-assign]

    pipeline = CompanionPipeline(
        store=store,
        adapter=adapter,
        gatekeeper=GatekeeperService(store=store),
        identity_service=IdentityService(),
        memory_service=MemoryService(),
        model_hub=model_hub,
        event_bus=PluginEventBus(),
        tts_service=tts,
    )
    # Seed L5 mood to sleepy (0.88 speed) to reproduce the real incident
    db_session.add(SelfLifeState(energy_level=30, mood="sleepy", current_activity="犯困", diary_entry=""))
    await db_session.flush()

    # 1. 204-char poem -> 2 voice segments delivered
    model_hub.chat_complete.return_value = SimpleNamespace(
        content=f"<tts>{JIANG_JIN_JIU_204}</tts>",
        provider_name="mock-brain",
        used_fallback=False,
        tool_calls=[],
        model_name="mock",
        latency_ms=10,
        prompt_tokens=10,
        completion_tokens=10,
    )
    env_ok = MessageEnvelope(
        message_id="msg_poem_1",
        scene="group",
        group_id=486135657,
        sender_qq=2001,
        sender_nickname="群友A",
        raw_text="用语音背将进酒",
        mentioned_qqs=[999999],
        self_qq=999999,
    )
    res_ok = await pipeline.process_envelope(db_session, env_ok)
    assert res_ok["handled"] == "voice_answer"
    assert len(send_voice_calls) == 2
    assert res_ok["tts"]["segment_count"] == 2

    tts_trace_ok = (
        await db_session.execute(
            select(PipelineTrace).where(
                PipelineTrace.request_id == res_ok["request_id"],
                PipelineTrace.stage == "tts",
            )
        )
    ).scalar_one()
    assert tts_trace_ok.status == "synthesized"
    assert tts_trace_ok.meta_json.get("segment_count") == 2

    # 2. >3 segments -> text fallback with specific error_type and meta_json fallback_reason
    send_voice_calls.clear()
    send_msg_calls.clear()
    model_hub.chat_complete.return_value = SimpleNamespace(
        content=f"<tts>{JIANG_JIN_JIU_204 * 3}</tts>",
        provider_name="mock-brain",
        used_fallback=False,
        tool_calls=[],
        model_name="mock",
        latency_ms=10,
        prompt_tokens=10,
        completion_tokens=10,
    )
    env_over = MessageEnvelope(
        message_id="msg_poem_2",
        scene="group",
        group_id=486135657,
        sender_qq=2002,
        sender_nickname="群友B",
        raw_text="再读一遍长文",
        mentioned_qqs=[999999],
        self_qq=999999,
    )
    res_over = await pipeline.process_envelope(db_session, env_over)
    assert res_over["handled"] == "direct_pass"
    assert len(send_voice_calls) == 0
    assert len(send_msg_calls) >= 1

    tts_trace_fb = (
        await db_session.execute(
            select(PipelineTrace).where(
                PipelineTrace.request_id == res_over["request_id"],
                PipelineTrace.stage == "tts",
            )
        )
    ).scalar_one()
    assert tts_trace_fb.status == "fallback"
    assert tts_trace_fb.error_type is not None
    assert tts_trace_fb.error_type.startswith("exceeded_max_segments_3(")
    assert "exceeded_max_segments_3(" in str(tts_trace_fb.meta_json.get("fallback_reason", ""))


@pytest.mark.asyncio
async def test_main_brain_semantic_tts_trigger_and_force_text_guard(db_session, monkeypatch):
    monkeypatch.setattr("app.core.brain_service.asyncio.sleep", AsyncMock())
    store = StateStore(force_memory=True)
    adapter = SnowLumaAdapter(bot_qq=999999)
    send_voice_calls: list[str] = []
    send_msg_calls: list[str] = []

    async def fake_send_voice(session, scene, target_id, audio_b64):
        send_voice_calls.append(audio_b64)
        return SimpleNamespace(
            status="sent",
            onebot_status="accepted",
            onebot_echo="echo_sem",
            onebot_message_id="9101",
            request_id=None,
        )

    async def fake_send_msg(session, scene, target_id, text, reply_to_msg_id=None):
        send_msg_calls.append(text)
        return SimpleNamespace(
            id=len(send_msg_calls),
            status="sent",
            onebot_status="accepted",
            onebot_echo="echo_txt",
            onebot_message_id="9102",
            request_id=None,
        )

    adapter.send_voice = fake_send_voice  # type: ignore[method-assign]
    adapter.send_message = fake_send_msg  # type: ignore[method-assign]

    async def ok_synth(text, opts, speed):
        return f"MP3:{text}".encode("utf-8"), 3.2

    tts = DoubaoTTSService(master_key="k", max_duration_seconds=45.0, max_segments=3, synthesizer=ok_synth)
    model_hub = ModelHubService(master_key="k" * 32, alert_service=AlertService(master_key="k" * 32))
    model_hub.is_budget_fuse_active = AsyncMock(return_value=False)  # type: ignore[method-assign]
    model_hub.chat_complete = AsyncMock()  # type: ignore[method-assign]
    model_hub.embed_text = AsyncMock(return_value=None)  # type: ignore[method-assign]

    pipeline = CompanionPipeline(
        store=store,
        adapter=adapter,
        gatekeeper=GatekeeperService(store=store),
        identity_service=IdentityService(),
        memory_service=MemoryService(),
        model_hub=model_hub,
        event_bus=PluginEventBus(),
        tts_service=tts,
    )

    # 1. direct_pass + voice_intent=="default" ("哄哄我呗") + Main Brain outputs <tts>...</tts> -> semantic voice!
    model_hub.chat_complete.return_value = SimpleNamespace(
        content="<tts>[温柔哄人]乖啦，早点休息哦</tts>",
        provider_name="mock-brain",
        used_fallback=False,
        tool_calls=[],
        model_name="mock",
        latency_ms=10,
        prompt_tokens=10,
        completion_tokens=10,
    )
    env_sem = MessageEnvelope(
        message_id="msg_sem_1",
        scene="group",
        group_id=486135657,
        sender_qq=2003,
        sender_nickname="群友C",
        raw_text="哄哄我呗",
        mentioned_qqs=[999999],
        self_qq=999999,
    )
    res_sem = await pipeline.process_envelope(db_session, env_sem)
    assert res_sem["handled"] == "voice_answer"
    assert len(send_voice_calls) == 1
    tts_trace = (
        await db_session.execute(
            select(PipelineTrace).where(
                PipelineTrace.request_id == res_sem["request_id"],
                PipelineTrace.stage == "tts",
            )
        )
    ).scalar_one()
    assert tts_trace.meta_json.get("trigger") == "llm_semantic"

    # 2. force_text ("别发语音，哄哄我") -> MUST NOT send voice even if LLM outputs <tts>
    send_voice_calls.clear()
    send_msg_calls.clear()
    env_ft = MessageEnvelope(
        message_id="msg_sem_2",
        scene="group",
        group_id=486135657,
        sender_qq=2003,
        sender_nickname="群友C",
        raw_text="别发语音，哄哄我",
        mentioned_qqs=[999999],
        self_qq=999999,
    )
    res_ft = await pipeline.process_envelope(db_session, env_ft)
    assert res_ft["handled"] != "voice_answer"
    assert len(send_voice_calls) == 0
    assert len(send_msg_calls) >= 1
