"""Tests for v2.6.0: ACT-R activation, Beta-Bernoulli bandit threshold tuning, offline eval harness, and group highlight report."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.eval_service import DialogueEvalService
from app.core.gatekeeper import GatekeeperService
from app.core.identity_service import IdentityService
from app.core.memory_service import MemoryService
from app.core.model_hub import ModelHubService
from app.core.alert_service import AlertService
from app.core.reflection_service import ReflectionService
from app.core.redis_store import StateStore
from app.core.report_service import GroupReportService
from app.models.db import (
    ChatMessage,
    GroupExpression,
    MemoryEpisode,
    OutboxDelivery,
    QQIdentity,
    SystemConfig,
)


class _FakeJudgeHub:
    def __init__(self, content: str) -> None:
        self.content = content

    async def chat_complete(self, session, **kwargs):
        return SimpleNamespace(content=self.content, finish_reason="stop")


@pytest.mark.asyncio
async def test_actr_spaced_repetition_outranks_and_archives(db_session) -> None:
    ident_svc = IdentityService()
    await ident_svc.upsert_from_message(db_session, 10021, "阿乐", group_id=486135657)
    now = datetime.now(timezone.utc)

    # Single old episode vs. spaced-repetition reinforced episode created at the same old date
    old_single = MemoryEpisode(
        scope="public_group",
        group_id=486135657,
        qq_id=10021,
        subject_qq=10021,
        title="联机吃鸡夜",
        content="阿乐之前晚上一起开黑吃鸡翻车",
        importance=0.52,
        recall_count=0,
        recall_timestamps=[],
        created_at=now - timedelta(days=50),
    )
    spaced_multi = MemoryEpisode(
        scope="public_group",
        group_id=486135657,
        qq_id=10021,
        subject_qq=10021,
        title="联机吃鸡高光",
        content="阿乐开黑吃鸡决赛圈一穿四",
        importance=0.52,
        recall_count=0,
        recall_timestamps=[],
        created_at=now - timedelta(days=50),
    )
    db_session.add_all([old_single, spaced_multi])
    await db_session.commit()

    mem = MemoryService()
    assert mem._compute_actr_activation(old_single, now) == pytest.approx(mem._compute_actr_activation(spaced_multi, now), rel=1e-4)

    # Simulate spaced recall timestamps over 40 -> 5 days ago on spaced_multi
    spaced_multi.recall_timestamps = [
        round((now - timedelta(days=d)).timestamp(), 2) for d in (40, 28, 15, 5)
    ]
    act_single = mem._compute_actr_activation(old_single, now)
    act_spaced = mem._compute_actr_activation(spaced_multi, now)
    assert act_spaced > act_single
    assert act_single < 0.18

    # Test reinforce_episodes records timestamp and caps at 16
    spaced_multi.recall_timestamps = [float(i + 1) for i in range(16)]
    await db_session.commit()
    await mem.reinforce_episodes(db_session, [spaced_multi.id])
    await db_session.refresh(spaced_multi)
    assert len(spaced_multi.recall_timestamps) == 16
    assert spaced_multi.recall_timestamps[-1] > 1_000_000.0

    # Test metabolize_episodes archives low-activation ordinary single episode
    res = await mem.metabolize_episodes(db_session, archive_after_days=30, now_utc=now)
    await db_session.refresh(old_single)
    assert res["archived"] >= 1
    assert old_single.is_archived is True


@pytest.mark.asyncio
async def test_beta_bernoulli_bandit_tuning_direction(db_session) -> None:
    now = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)
    # Group 8101: high engagement (6 engaged, 0 cold_drop, 0 rejected) -> lowers threshold
    for idx in range(6):
        db_session.add(
            OutboxDelivery(
                scene="group",
                target_id=8101,
                request_id=f"eng_{idx}",
                payload_text=f"接话{idx}",
                status="sent",
                feedback_status="engaged",
                gatekeeper_action="soft_entry",
                created_at=now - timedelta(hours=4),
            )
        )
    db_session.add(SystemConfig(scope_type="group", scope_id="8101", config_json={"soft_entry_threshold": 0.68}))

    # Group 8102: rejections (1 engaged, 3 cold_drop, 2 rejected) -> raises threshold
    for idx in range(6):
        fb = "engaged" if idx == 0 else ("rejected" if idx <= 2 else "cold_drop")
        db_session.add(
            OutboxDelivery(
                scene="group",
                target_id=8102,
                request_id=f"rej_{idx}",
                payload_text=f"冷场{idx}",
                status="sent",
                feedback_status=fb,
                gatekeeper_action="soft_entry",
                created_at=now - timedelta(hours=4),
            )
        )
    db_session.add(SystemConfig(scope_type="group", scope_id="8102", config_json={"soft_entry_threshold": 0.64}))
    await db_session.commit()

    hub = ModelHubService(master_key="m" * 32, alert_service=AlertService(master_key="m" * 32))
    refl = ReflectionService(model_hub=hub)
    tuned = await refl._tune_group_thresholds(db_session, now, now.date().isoformat())
    assert tuned == 2

    cfg_1 = (
        await db_session.execute(select(SystemConfig).where(SystemConfig.scope_type == "group", SystemConfig.scope_id == "8101"))
    ).scalar_one()
    cfg_2 = (
        await db_session.execute(select(SystemConfig).where(SystemConfig.scope_type == "group", SystemConfig.scope_id == "8102"))
    ).scalar_one()

    assert cfg_1.config_json["soft_entry_threshold"] == pytest.approx(0.66)
    assert cfg_1.config_json["bandit_posterior"]["p_mean"] > 0.55
    assert cfg_2.config_json["soft_entry_threshold"] == pytest.approx(0.66)
    assert cfg_2.config_json["bandit_posterior"]["p_mean"] < 0.38


@pytest.mark.asyncio
async def test_offline_dialogue_eval_harness_and_judge(db_session) -> None:
    svc = DialogueEvalService()
    good = svc.evaluate_reply_quality("周末去吃锅底呗，我请可乐")
    assert good["passed"] is True
    assert good["score"] == 1.0

    bad = svc.evaluate_reply_quality("**她其实**已经记小本本上了！！！", banned_phrases=["小本本"])
    assert bad["passed"] is False
    assert set(bad["failures"]) >= {"no_banned_phrases", "no_markdown_noise", "no_third_person_drift", "no_exclamation_spam"}

    ds_path = Path(__file__).resolve().parent / "eval_dataset_v1.json"
    cases = svc.load_dataset(ds_path)
    assert len(cases) >= 14

    store = StateStore(force_memory=True)
    await store.connect()
    try:
        gk = GatekeeperService(store=store, soft_entry_threshold=0.70)
        res = await svc.evaluate_gatekeeper_dataset(gk, cases, bot_name="小呆呆", aliases=["呆呆", "小呆"])
        assert res["accuracy"] >= 0.85, f"Misclassified: {res['misclassified']}"
    finally:
        await store.close()

    judge_res = await svc.judge_pairwise_with_llm(
        _FakeJudgeHub('```json\n{"winner": "B", "reason": "更自然口语"}\n```'),
        db_session,
        context="群友：今天好累",
        reply_a="作为一个人工智能，我建议你多休息。",
        reply_b="摸摸头，下班赶紧去吃顿好的",
    )
    assert judge_res["winner"] == "B"
    assert "自然" in judge_res["reason"]


@pytest.mark.asyncio
async def test_group_report_service_aggregates_and_isolates_privacy(db_session) -> None:
    now = datetime.now(timezone.utc)
    ident = QQIdentity(
        qq_id=10025,
        nickname="大橘",
        group_cards={"486135657": "群宠大橘"},
        relationship_level=45,
        public_profile={"relationship": {"preferred_address": "橘总"}},
        private_profile={"relationship": {"interaction_style": "绝密私聊情绪倾诉"}},
    )
    bot = QQIdentity(qq_id=2164459727, nickname="小呆呆")
    db_session.add_all(
        [
            ident,
            bot,
            ChatMessage(
                message_id="rep_m1",
                scene="group",
                group_id=486135657,
                sender_qq=10025,
                sender_display_name="大橘",
                raw_text="今晚开黑吗",
                gatekeeper_decision="silent",
                created_at=now - timedelta(days=1),
            ),
            ChatMessage(
                message_id="rep_m2",
                scene="group",
                group_id=486135657,
                sender_qq=10025,
                sender_display_name="大橘",
                raw_text="快上号",
                gatekeeper_decision="silent",
                created_at=now - timedelta(days=1),
            ),
            ChatMessage(
                message_id="rep_b1",
                scene="group",
                group_id=486135657,
                sender_qq=2164459727,
                sender_display_name="小呆呆",
                raw_text="来了来了",
                gatekeeper_decision="bot_reply",
                created_at=now - timedelta(days=1),
            ),
            GroupExpression(
                group_id=486135657,
                phrase="手欠",
                meaning="手痒瞎点",
                origin="灵弈手滑把bot重启",
                status="approved",
                usage_count=9,
            ),
            MemoryEpisode(
                scope="public_group",
                group_id=486135657,
                qq_id=10025,
                title="群内名场面",
                content="大橘带队拿下十连胜",
                importance=0.9,
                is_anniversary=True,
                created_at=now - timedelta(days=2),
            ),
            MemoryEpisode(
                scope="private_dm",
                group_id=None,
                qq_id=10025,
                title="私密倾诉绝对不能泄漏",
                content="大橘在私聊倾诉感情烦恼",
                importance=0.99,
                privacy_tier="L2",
                created_at=now - timedelta(days=2),
            ),
        ]
    )
    await db_session.commit()

    report = await GroupReportService().build_group_report(
        db_session,
        486135657,
        days=30,
        now_utc=now,
        bot_qqs={2164459727},
    )
    assert report["message_stats"]["human_messages"] == 2
    assert report["message_stats"]["bot_replies"] == 1
    assert report["top_speakers"][0]["display_name"] == "群宠大橘"
    assert report["top_speakers"][0]["preferred_address"] == "橘总"
    assert report["top_slang"][0]["origin"] == "灵弈手滑把bot重启"
    assert len(report["highlights"]) == 1
    assert report["highlights"][0]["title"] == "群内名场面"

    serialized = json.dumps(report, ensure_ascii=False)
    assert "绝密私聊情绪倾诉" not in serialized
    assert "私密倾诉绝对不能泄漏" not in serialized
    assert "感情烦恼" not in serialized
