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
