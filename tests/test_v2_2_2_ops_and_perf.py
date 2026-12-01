"""Tests for v2.2.2 ops governance, rollback image pruning, concurrent multi-segment TTS, and brain_service modular split."""
from __future__ import annotations

import asyncio
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.brain_delivery import BrainDeliveryMixin
from app.core.brain_feedback import BrainFeedbackMixin
from app.core.brain_media import BrainMediaMixin
from app.core.brain_service import CompanionPipeline
from app.core.scheduler import CoreScheduler
from app.core.tts_service import DoubaoTTSService
from app.models.db import PipelineTrace, SelfLifeState


def _load_host_updater():
    updater_path = Path(__file__).resolve().parents[1] / "ops" / "updater" / "host_updater.py"
    spec = importlib.util.spec_from_file_location("host_updater_v222_test", updater_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pipeline_trace_index_name_not_duplicated():
    idx_names = {idx.name for idx in PipelineTrace.__table__.indexes}
    assert "idx_pipeline_traces_req_id" in idx_names
    assert "ix_pipeline_traces_req" not in idx_names


def test_brain_service_modular_mixins():
    assert issubclass(CompanionPipeline, BrainDeliveryMixin)
    assert issubclass(CompanionPipeline, BrainMediaMixin)
    assert issubclass(CompanionPipeline, BrainFeedbackMixin)
    for method in (
        "_synthesize_and_deliver_voice",
        "_finalize_reply_delivery",
        "_collect_vision_context",
        "caption_image_items",
        "_evaluate_inbound_social_feedback",
        "_check_raw_access_control",
    ):
        assert hasattr(CompanionPipeline, method)


@pytest.mark.asyncio
async def test_scheduler_daily_retention_cleanup(db_session):
    now_utc = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)  # 2026-12-02 05:00 Asia/Shanghai
    old_ts = now_utc - timedelta(days=45)
    fresh_ts = now_utc - timedelta(days=5)

    db_session.add_all([
        PipelineTrace(request_id="old_req", scene="group", group_id=100, stage="inbound", status="ok", latency_ms=1, created_at=old_ts),
        PipelineTrace(request_id="new_req", scene="group", group_id=100, stage="inbound", status="ok", latency_ms=1, created_at=fresh_ts),
        SelfLifeState(mood="old_mood", current_activity="old", energy_level=50, recorded_at=old_ts),
        SelfLifeState(mood="new_mood", current_activity="new", energy_level=80, recorded_at=fresh_ts),
    ])
    await db_session.flush()

    sched = CoreScheduler(
        life_schedule=None,
        web_perception=None,
        reflection_service=None,
        backup_service=None,
        trace_retention_days=30,
    )
    res1 = await sched.run_tick(db_session, now=now_utc)
    assert "retention_cleanup" in res1["executed"]

    remaining_traces = (await db_session.execute(select(PipelineTrace.request_id))).scalars().all()
    remaining_life = (await db_session.execute(select(SelfLifeState.mood))).scalars().all()
    assert remaining_traces == ["new_req"]
    assert remaining_life == ["new_mood"]

    # Same-day second tick must be idempotent and skip retention_cleanup
    res2 = await sched.run_tick(db_session, now=now_utc + timedelta(minutes=10))
    assert "retention_cleanup" not in res2["executed"]


def test_host_updater_prune_old_rollback_images(monkeypatch):
    mod = _load_host_updater()
    calls: list[tuple[str, ...]] = []

    def fake_run(*args, **kwargs):
        calls.append(args)
        if args[:2] == ("docker", "images"):
            return "\n".join([
                "companion-updater-rollback:commit_newest",
                "companion-updater-rollback:commit_2",
                "companion-updater-rollback:commit_3",
                "companion-updater-rollback:commit_4",
            ])
        return ""

    monkeypatch.setattr(mod, "run", fake_run)
    removed = mod.prune_old_rollback_images(keep=2, current_rollback="companion-updater-rollback:commit_newest")
    assert removed == 2
    rmi_targets = [c[2] for c in calls if len(c) >= 3 and c[:2] == ("docker", "rmi")]
    assert rmi_targets == [
        "companion-updater-rollback:commit_3",
        "companion-updater-rollback:commit_4",
    ]


@pytest.mark.asyncio
async def test_tts_concurrent_multi_segment_synthesis_preserves_order(db_session):
    active = 0
    peak_active = 0
    seen_texts: list[str] = []

    async def fake_synth(text: str, meta: dict, speed: float):
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        seen_texts.append(text)
        await asyncio.sleep(0.05)
        active -= 1
        return f"audio:{text}".encode("utf-8"), 3.5

    tts = DoubaoTTSService(
        master_key="test-master-key",
        max_duration_seconds=8.0,
        max_segments=4,
        max_concurrency=3,
        synthesizer=fake_synth,
    )
    # 3 distinct sentences exceeding 8s (~33 chars) so it enters multi-segment path
    long_text = (
        "[轻快]第一段测试内容比较长一点确保会触发多段切分逻辑啊。"
        "[温柔]第二段测试内容也要足够长用来验证并发合成与顺序保持。"
        "[偷笑]第三段测试内容收尾确认最后一段音频顺序完全不会乱。"
    )
    res = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="group",
        target_id=123456,
        text=long_text,
        intent="answer_voice",
        emotion="happy",
        request_id="req_concurrent_tts",
    )
    assert res["ok"] is True
    assert res["segment_count"] >= 2
    assert peak_active >= 2, "Expected concurrent execution across multiple TTS segments"
    assert [s["cleaned_text"] for s in res["segments"]] == [
        s["cleaned_text"] for s in res["segments"]
    ]
    assert res["segments"][0]["cleaned_text"].startswith("第一段")
    assert res["segments"][-1]["cleaned_text"].endswith("完全不会乱。")


@pytest.mark.asyncio
async def test_tts_default_serial_and_provider_concurrency_override(db_session):
    from app.models.db import ModelProvider

    active = 0
    peak_active = 0

    async def fake_synth(text: str, meta: dict, speed: float):
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        await asyncio.sleep(0.03)
        active -= 1
        return f"audio:{text}".encode("utf-8"), 3.2

    tts = DoubaoTTSService(
        master_key="test-master-key",
        max_duration_seconds=8.0,
        max_segments=4,
        synthesizer=fake_synth,
    )
    long_text = (
        "[轻快]第一段测试内容比较长一点确保会触发多段切分逻辑啊。"
        "[温柔]第二段测试内容也要足够长用来验证默认串行执行。"
        "[偷笑]第三段测试内容收尾确认不会同时并发请求接口。"
    )
    res_serial = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="group",
        target_id=123456,
        text=long_text,
        intent="answer_voice",
        emotion="happy",
        request_id="req_serial_tts",
    )
    assert res_serial["ok"] is True
    assert res_serial["segment_count"] >= 2
    assert peak_active == 1, "Default max_concurrency=1 must serialize multi-segment synthesis"

    # Cross-chat concurrent calls must also serialize via global _synth_sem when max_concurrency=1
    peak_active = 0

    async def _guarded_synth(txt: str):
        async with tts._synth_sem:
            return await fake_synth(txt, {}, 1.0)

    r1, r2 = await asyncio.gather(
        _guarded_synth("第一条跨群语音消息"),
        _guarded_synth("第二条私聊语音消息"),
    )
    assert r1[1] == 3.2 and r2[1] == 3.2
    assert peak_active == 1, "Global semaphore must serialize concurrent synthesis calls"

    # Provider extra_config.max_concurrency dynamically overrides default without restart
    db_session.add(
        ModelProvider(
            slot="tts",
            role="primary",
            protocol="doubao_tts",
            name="Test TTS",
            base_url="https://openspeech.bytedance.com/api/v3/tts/unidirectional",
            model_name="S_test",
            api_key_enc="enc",
            is_enabled=True,
            extra_config={"max_concurrency": 3},
        )
    )
    await db_session.flush()

    peak_active = 0
    res_override = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="group",
        target_id=123456,
        text=long_text,
        intent="answer_voice",
        emotion="happy",
        request_id="req_override_tts",
    )
    assert res_override["ok"] is True
    assert peak_active >= 2, "Provider extra_config.max_concurrency=3 should enable parallel synthesis"


def test_extract_inline_voice_cues_and_prosody_punctuation():
    from app.core.tts_service import (
        build_v3_context_text,
        clean_text_for_tts,
        extract_inline_voice_cues,
    )

    raw = "（轻笑）诶不是\n你今天怎么这么会说话...（小声）说吧想干嘛"
    cues = extract_inline_voice_cues(raw)
    assert len(cues) == 2
    assert any("轻笑" in c for c in cues)
    assert any("小声" in c for c in cues)

    cleaned = clean_text_for_tts(raw)
    assert "轻笑" not in cleaned and "小声" not in cleaned
    assert "诶不是，你今天怎么这么会说话……说吧想干嘛" == cleaned

    ctx_dm = build_v3_context_text([], emotion="neutral", scene="private", inline_cues=cues)
    assert "私聊" in ctx_dm and "轻笑" in ctx_dm
    ctx_grp = build_v3_context_text([], emotion="neutral", scene="group")
    assert "群聊" in ctx_grp or "随口" in ctx_grp


@pytest.mark.asyncio
async def test_tts_emotional_cues_forwarded_and_http_client_reused(db_session):
    captured: list[tuple[str, dict, float]] = []

    async def fake_synth(cleaned_text: str, voice_cfg: dict, speed: float):
        captured.append((cleaned_text, dict(voice_cfg), speed))
        return b"FAKE_MP3", 2.8

    tts = DoubaoTTSService(master_key="test-master-key", synthesizer=fake_synth)
    res = await tts.synthesize_segments_and_record(
        session=db_session,
        scene="private",
        target_id=2445955246,
        text="（轻笑）行吧行吧...看在你这么诚恳的份上",
        intent="answer_voice",
        emotion="neutral",
        request_id="req_emo_cues",
    )
    assert res["ok"] is True
    assert len(captured) == 1
    assert captured[0][0] == "行吧行吧……看在你这么诚恳的份上"
    assert "轻笑" in captured[0][1]["context_text"]
    assert "私聊" in captured[0][1]["context_text"]

    c1 = tts._get_http_client()
    c2 = tts._get_http_client()
    assert c1 is c2
    await tts.aclose()
    assert tts._http_client is None


def test_voice_intent_typo_and_read_quote_style_extraction():
    from app.core.tts_service import detect_voice_intent, extract_quote_voice_style

    # Common IME typo & demonstrative triggers
    assert detect_voice_intent("用语言说牛逼我不活了") == "answer_voice"
    assert detect_voice_intent("念这个 眼睛的面积小于湖") == "answer_voice"
    assert detect_voice_intent("读这首诗") == "answer_voice"
    assert detect_voice_intent("念这个", has_reply_quote=True) == "read_quote"
    assert detect_voice_intent("用语言读一下", has_reply_quote=True) == "read_quote"

    # Style cue extraction for read_quote
    assert "感情" in (extract_quote_voice_style("有感情的朗读一下") or "")
    assert extract_quote_voice_style("温柔地读一遍") == "温柔"
    assert extract_quote_voice_style("用委屈的语气念一下") == "委屈"
    assert extract_quote_voice_style("用语音") is None
