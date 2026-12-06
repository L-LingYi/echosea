"""Unified Core Scheduler for periodic LifeSchedule, Daily Briefing, Nightly Reflection, and Backups."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import resolve_timezone
from app.core.proactive_service import get_daily_digest_config
from app.models.db import OutboxDelivery, PipelineTrace, SelfLifeState, SystemConfig, UsageMetric

logger = logging.getLogger(__name__)

SCHEDULER_SCOPE_TYPE = "global"
SCHEDULER_SCOPE_ID = "core_scheduler"


class CoreScheduler:
    """Runs periodic background maintenance with persistent idempotency markers in SystemConfig."""

    def __init__(
        self,
        life_schedule: Any,
        web_perception: Any,
        reflection_service: Any,
        backup_service: Any,
        alert_service: Any | None = None,
        update_service: Any | None = None,
        proactive_service: Any | None = None,
        mood_service: Any | None = None,
        timezone_name: str = "Asia/Shanghai",
        schedule_interval_seconds: int = 900,
        trace_retention_days: int = 30,
    ) -> None:
        self.life_schedule = life_schedule
        self.web_perception = web_perception
        self.reflection_service = reflection_service
        self.backup_service = backup_service
        self.alert_service = alert_service
        self.update_service = update_service
        self.proactive_service = proactive_service
        self.mood_service = mood_service
        self.timezone_name = timezone_name
        self.schedule_interval_seconds = schedule_interval_seconds
        self.trace_retention_days = max(1, int(trace_retention_days))

    async def _load_state(self, session: AsyncSession) -> tuple[SystemConfig, dict[str, Any]]:
        stmt = select(SystemConfig).where(
            SystemConfig.scope_type == SCHEDULER_SCOPE_TYPE,
            SystemConfig.scope_id == SCHEDULER_SCOPE_ID,
        )
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            row = SystemConfig(
                scope_type=SCHEDULER_SCOPE_TYPE,
                scope_id=SCHEDULER_SCOPE_ID,
                config_json={},
            )
            session.add(row)
            await session.flush()
        return row, dict(row.config_json or {})

    async def run_tick(self, session: AsyncSession, now: datetime | None = None) -> dict[str, Any]:
        """Evaluate all due maintenance jobs and update persistent markers."""
        tz = resolve_timezone(self.timezone_name)
        utc_now = (now.astimezone(timezone.utc) if now is not None and now.tzinfo else (now.replace(tzinfo=timezone.utc) if now else datetime.now(timezone.utc)))
        local_dt = utc_now.astimezone(tz)
        today_str = local_dt.date().isoformat()
        hhmm = (local_dt.hour, local_dt.minute)

        cfg_row, state = await self._load_state(session)
        executed: list[str] = []

        # 1. Life Schedule sync (every 15 minutes)
        last_sync_raw = state.get("last_schedule_sync_at")
        sync_due = True
        if last_sync_raw:
            try:
                last_sync = datetime.fromisoformat(str(last_sync_raw))
                sync_due = (utc_now - last_sync) >= timedelta(seconds=self.schedule_interval_seconds)
            except ValueError:
                sync_due = True
        if sync_due and self.life_schedule is not None:
            try:
                life_state = await self.life_schedule.sync_current_state(session, local_hour=local_dt.hour)
                state["last_schedule_sync_at"] = utc_now.isoformat()
                executed.append("life_schedule")
                if self.mood_service is not None and hasattr(self.mood_service, "simulate_tick"):
                    await self.mood_service.simulate_tick(
                        baseline_mood=str(getattr(life_state, "mood", None) or "relaxed"),
                        baseline_energy=int(getattr(life_state, "energy_level", None) or 80),
                        activity=str(getattr(life_state, "current_activity", None) or ""),
                        local_hour=local_dt.hour,
                        now_ts=utc_now.timestamp(),
                    )
                    executed.append("mood_simulation")
            except Exception as exc:
                logger.warning("CoreScheduler life_schedule sync failed [%s]: %s", type(exc).__name__, exc)

        # 2. Morning Daily Briefing refresh (after 08:10 local time, once per day)
        if hhmm >= (8, 10) and state.get("last_briefing_date") != today_str and self.web_perception is not None:
            try:
                await self.web_perception.refresh_daily_briefing(session)
                state["last_briefing_date"] = today_str
                executed.append("daily_briefing")
            except Exception as exc:
                logger.warning("CoreScheduler daily_briefing failed [%s]: %s", type(exc).__name__, exc)

        # 2b. Daily Curated High-Density Hot-Topic Group Digest (at/after configured time, once per day)
        if self.proactive_service is not None and state.get("last_daily_digest_date") != today_str:
            try:
                digest_cfg = await get_daily_digest_config(session)
                digest_hhmm = (int(digest_cfg.get("send_hour", 9)), int(digest_cfg.get("send_minute", 30)))
                if digest_cfg.get("enabled") and hhmm >= digest_hhmm:
                    digest_res = await self.proactive_service.run_daily_hot_digest(
                        session,
                        now_utc=utc_now,
                        config=digest_cfg,
                        web_perception=self.web_perception,
                    )
                    if digest_res.get("sent_count", 0) > 0:
                        state["last_daily_digest_date"] = today_str
                        executed.append(f"daily_hot_digest:{digest_res['sent_count']}")
            except Exception as exc:
                logger.warning("CoreScheduler daily_hot_digest failed [%s]: %s", type(exc).__name__, exc)

        # 3. Nightly Reflection & Anniversary Extraction (after 03:30 local time, once per day)
        if hhmm >= (3, 30) and state.get("last_reflection_date") != today_str and self.reflection_service is not None:
            try:
                await self.reflection_service.run_nightly_reflection(session)
                state["last_reflection_date"] = today_str
                executed.append("nightly_reflection")
            except Exception as exc:
                logger.warning("CoreScheduler nightly_reflection failed [%s]: %s", type(exc).__name__, exc)

        # 4. Scheduled Backup check
        if self.backup_service is not None:
            try:
                rec = await self.backup_service.run_scheduled_if_due(session, alert_service=self.alert_service)
                state["last_backup_check_at"] = utc_now.isoformat()
                if rec is not None:
                    executed.append("scheduled_backup")
            except Exception as exc:
                logger.warning("CoreScheduler scheduled_backup failed [%s]: %s", type(exc).__name__, exc)

        # 5. Tier 3 Unattended Safe Patch Auto-Update check (off-peak local hour, e.g. 04:00)
        if self.update_service is not None:
            try:
                upd_res = await self.update_service.run_scheduled_auto_update(session, local_dt)
                if upd_res and upd_res.get("action") in ("triggered", "notified"):
                    state["last_auto_update_check_at"] = utc_now.isoformat()
                    executed.append(f"auto_update:{upd_res['action']}")
            except Exception as exc:
                logger.warning("CoreScheduler auto_update failed [%s]: %s", type(exc).__name__, exc)

        # 6. Restrained Proactive Outreach (casual promise follow-up + cold-group interest bubble, every 30 min)
        if self.proactive_service is not None:
            last_pro_raw = state.get("last_proactive_check_at")
            pro_due = True
            if last_pro_raw:
                try:
                    last_pro = datetime.fromisoformat(str(last_pro_raw))
                    pro_due = (utc_now - last_pro) >= timedelta(minutes=30)
                except ValueError:
                    pro_due = True
            if pro_due:
                try:
                    sent_f = await self.proactive_service.run_due_followups(session, now_utc=utc_now)
                    sent_c = await self.proactive_service.run_cold_group_bubbles(session, now_utc=utc_now)
                    state["last_proactive_check_at"] = utc_now.isoformat()
                    if sent_f or sent_c:
                        executed.append(f"proactive:{sent_f + sent_c}")
                except Exception as exc:
                    logger.warning("CoreScheduler proactive outreach failed [%s]: %s", type(exc).__name__, exc)

        # 7. Daily Retention Cleanup (after 04:30 local time, once per day)
        if hhmm >= (4, 30) and state.get("last_retention_cleanup_date") != today_str and self.trace_retention_days > 0:
            try:
                cutoff = utc_now - timedelta(days=self.trace_retention_days)
                res_traces = await session.execute(
                    delete(PipelineTrace).where(PipelineTrace.created_at < cutoff)
                )
                res_life = await session.execute(
                    delete(SelfLifeState).where(SelfLifeState.recorded_at < cutoff)
                )
                long_cutoff = utc_now - timedelta(days=max(90, self.trace_retention_days * 3))
                res_usage = await session.execute(delete(UsageMetric).where(UsageMetric.created_at < long_cutoff))
                res_outbox = await session.execute(delete(OutboxDelivery).where(OutboxDelivery.created_at < long_cutoff))
                pruned_traces = int(res_traces.rowcount or 0)
                pruned_life = int(res_life.rowcount or 0)
                pruned_usage = int(res_usage.rowcount or 0)
                pruned_outbox = int(res_outbox.rowcount or 0)
                state["last_retention_cleanup_date"] = today_str
                state["last_retention_pruned"] = {
                    "pipeline_traces": pruned_traces,
                    "self_life_states": pruned_life,
                    "usage_metrics": pruned_usage,
                    "outbox_deliveries": pruned_outbox,
                }
                executed.append("retention_cleanup")
                if pruned_traces or pruned_life:
                    logger.info(
                        "CoreScheduler retention_cleanup pruned pipeline_traces=%d self_life_states=%d (cutoff=%dd)",
                        pruned_traces,
                        pruned_life,
                        self.trace_retention_days,
                    )
            except Exception as exc:
                logger.warning("CoreScheduler retention_cleanup failed [%s]: %s", type(exc).__name__, exc)

        if state != (cfg_row.config_json or {}):
            cfg_row.config_json = state
            await session.flush()

        return {"local_time": local_dt.isoformat(), "executed": executed, "state": state}

    async def run_loop(
        self,
        session_factory: Any,
        stop_event: asyncio.Event,
        tick_seconds: float = 60.0,
    ) -> None:
        """Background scheduler loop waking every tick_seconds until stop_event is set."""
        while not stop_event.is_set():
            try:
                async with session_factory() as session:
                    await self.run_tick(session)
                    await session.commit()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("CoreScheduler tick error [%s]: %s", type(exc).__name__, exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=tick_seconds)
            except asyncio.TimeoutError:
                continue
