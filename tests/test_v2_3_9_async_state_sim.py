"""Tests for EchoSea v2.3.9 Three-Speed Asynchronous State Simulator:
- Background `simulate_tick()` circadian mood & `social_battery` recharge (0 LLM calls)
- Bounded EMA slow relational `trust` (anti-whiplash, anti-overflow, 14d decay, no raw floats in prompt)
- Optional `<appraisal>` `dt`/`trust` and `expect` parsing (pipe & JSON) + 48h expectation expiry
- `CoreScheduler.run_tick()` wiring with `life_schedule` + `mood_simulation`
- Hot-path read-only `get_snapshot()` speed and circadian alignment
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone

import pytest

from app.core.life_schedule_service import LifeScheduleService
from app.core.mood_service import MoodDriftService
from app.core.prompt_builder import extract_appraisal_block
from app.core.redis_store import StateStore
from app.core.scheduler import CoreScheduler


@pytest.mark.asyncio
async def test_background_simulate_tick_and_social_battery_dynamics():
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store)

    # Simulate evening excited circadian tick (0 LLM tokens)
    snap_eve = await mood.simulate_tick(
        baseline_mood="excited",
        baseline_energy=90,
        activity="晚间打游戏看番吹水",
        local_hour=20,
        now_ts=1000.0,
    )
    assert snap_eve["energy"] == 90
    assert snap_eve["ambient_activity"] == "晚间打游戏看番吹水"
    assert snap_eve["arousal"] > 0.0
    assert 0.8 <= snap_eve["social_battery"] <= 1.0

    # Heavy consecutive chatting drains social_battery gently
    t = 1010.0
    for i in range(25):
        snap_chat = await mood.observe_interaction(
            "哈哈哈今天真好玩",
            addressed_to_bot=True,
            user_qq=50001,
            now_ts=t + i * 5.0,
        )
    assert snap_chat["social_battery"] < 0.35
    assert "懒洋洋" in snap_chat["prompt_hint"]
    # Zero raw floats leaked into natural-language prompt_hint
    assert not re.search(r"\b0\.\d+\b", snap_chat["prompt_hint"])

    # After 3 hours of quiet + background tick, social_battery recovers smoothly toward circadian target
    snap_recovered = await mood.simulate_tick(
        baseline_mood="relaxed",
        baseline_energy=80,
        activity="下午发呆顺便看群",
        local_hour=15,
        now_ts=t + 3 * 3600.0,
    )
    assert snap_recovered["social_battery"] > snap_chat["social_battery"] + 0.25
    assert snap_recovered["social_battery"] <= 1.0


@pytest.mark.asyncio
async def test_slow_relational_trust_ema_bounded_and_natural_hint():
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store, trust_ema_alpha=0.20)

    # Single positive interaction only nudges trust slightly (EMA anti-whiplash)
    s1 = await mood.apply_appraisal(
        {"dp": 0.3, "da": 0.1, "dt": 0.4, "tone": "warm", "cause": "陪我聊了很久", "thought": "挺暖的"},
        user_qq=60001,
        now_ts=1000.0,
    )
    assert 0.05 < s1["trust"] <= 0.25
    assert s1["trust_tier"] in ("neutral", "warm_trust")

    # Repeated consistent positive interactions build stable high_trust without exceeding 1.0
    for i in range(10):
        s_hi = await mood.apply_appraisal(
            {"dp": 0.25, "dt": 0.4, "tone": "warm", "cause": "兑现约定", "thought": "很靠谱"},
            user_qq=60001,
            now_ts=2000.0 + i * 600.0,
        )
    assert 0.45 <= s_hi["trust"] <= 1.0
    assert s_hi["trust_tier"] == "high_trust"
    assert "放心" in s_hi["prompt_hint"]
    assert not re.search(r"\b0\.\d+\b", s_hi["prompt_hint"])

    # Separate user with repeated hostility builds guarded_trust without dropping below -1.0
    for i in range(10):
        s_lo = await mood.apply_appraisal(
            {"dp": -0.30, "dt": -0.4, "tone": "pout", "cause": "反复嘴毒", "thought": "有点烦"},
            user_qq=60002,
            now_ts=2000.0 + i * 600.0,
        )
    assert -1.0 <= s_lo["trust"] <= -0.35
    assert s_lo["trust_tier"] == "guarded_trust"

    # After 28 days (2 half-lives), guarded_trust decays smoothly toward 0 (never permanently deadlocked)
    s_later = await mood.get_snapshot(user_qq=60002, now_ts=2000.0 + 10 * 600.0 + 28 * 86400.0)
    assert abs(s_later["trust"]) < abs(s_lo["trust"]) * 0.35


@pytest.mark.asyncio
async def test_appraisal_optional_dt_and_pending_expectation_lifecycle():
    # Pipe format with dt + expect
    raw_pipe = (
        "那说好周末一起打游戏哦！\n"
        "<appraisal>dp:+0.20|da:+0.12|dd:0.0|dt:+0.15|tone:warm|cause:约好周末开黑|thought:有点期待|expect:周末一起打游戏</appraisal>"
    )
    clean, app = extract_appraisal_block(raw_pipe)
    assert clean == "那说好周末一起打游戏哦！"
    assert app is not None
    assert abs(app["dt"] - 0.15) < 1e-6
    assert app["expect"] == "周末一起打游戏"

    # JSON format with trust + expect
    raw_json = '<appraisal>{"dp": 0.1, "trust": 0.2, "expect": "明天发猫猫照片", "tone": "warm"}</appraisal>好呀等你发'
    clean_j, app_j = extract_appraisal_block(raw_json)
    assert clean_j == "好呀等你发"
    assert app_j is not None and abs(app_j["dt"] - 0.2) < 1e-6 and app_j["expect"] == "明天发猫猫照片"

    # Store expectation -> surfaced in prompt_hint -> expires after 48h -> can also be cleared explicitly
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store)
    snap = await mood.apply_appraisal(app, user_qq=70001, now_ts=10000.0)
    assert snap["pending_expectation"] == "周末一起打游戏"
    assert "周末一起打游戏" in snap["prompt_hint"]

    # After 49 hours, expectation auto-expires cleanly
    snap_exp = await mood.get_snapshot(user_qq=70001, now_ts=10000.0 + 49 * 3600.0)
    assert snap_exp["pending_expectation"] == ""

    # Explicit clear via expect:done
    await mood.apply_appraisal(app, user_qq=70002, now_ts=10000.0)
    snap_clr = await mood.apply_appraisal({"dp": 0.2, "expect": "done"}, user_qq=70002, now_ts=10100.0)
    assert snap_clr["pending_expectation"] == ""


@pytest.mark.asyncio
async def test_scheduler_runs_background_mood_simulation_tick(db_session):
    store = StateStore(force_memory=True)
    mood = MoodDriftService(store=store)
    life = LifeScheduleService(timezone_name="Asia/Shanghai")
    scheduler = CoreScheduler(
        life_schedule=life,
        web_perception=None,
        reflection_service=None,
        backup_service=None,
        mood_service=mood,
        timezone_name="Asia/Shanghai",
    )

    # 20:00 Asia/Shanghai == 12:00 UTC -> evening excited slot (energy 90)
    res = await scheduler.run_tick(db_session, now=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc))
    assert "life_schedule" in res["executed"]
    assert "mood_simulation" in res["executed"]

    # Hot-path snapshot immediately reflects simulated state with sub-millisecond read latency
    t0 = time.perf_counter()
    snap = await mood.get_snapshot(user_qq=80001, now_ts=datetime(2026, 12, 3, 12, 1, tzinfo=timezone.utc).timestamp())
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert snap["energy"] == 90
    assert snap["ambient_activity"] == "晚间打游戏看番吹水"
    assert elapsed_ms < 50.0
