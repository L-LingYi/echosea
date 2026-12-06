"""Phase 2 & 3 Operations API: Hot-Topic Perception, Nightly Reflection, Life Schedule, Plugins, Backups."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin, get_db, get_runtime
from app.core.access_control import parse_id_list
from app.core.proactive_service import (
    EXCLUDED_TAG_PRESETS,
    PREFERRED_TAG_PRESETS,
    get_daily_digest_config,
    normalize_daily_digest_config,
    save_daily_digest_config,
)
from app.core.profile_schema import relationship_tier
from app.core.scheduler import SCHEDULER_SCOPE_ID, SCHEDULER_SCOPE_TYPE
from app.models.db import (
    AlertChannel,
    AlertEvent,
    BackupRecord,
    DailyBriefing,
    ExpressionExample,
    HotTopicSource,
    LifeScheduleSlot,
    MemoryEpisode,
    ModelProvider,
    PipelineTrace,
    QQIdentity,
    StickerAsset,
    SystemConfig,
    UsageMetric,
)

router = APIRouter(prefix="/api/ops", tags=["perception_schedule_plugins"])


# --- Internet Hot-Topic Slow & Fast Channels ---
@router.get("/hot-sources")
async def list_hot_sources(_admin=Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    rows = list((await session.execute(select(HotTopicSource).order_by(HotTopicSource.id.asc()))).scalars().all())
    return [{"id": r.id, "name": r.name, "category": r.category, "feed_url": r.feed_url, "is_enabled": r.is_enabled} for r in rows]


@router.post("/hot-sources")
async def add_hot_source(body: dict[str, Any], _admin=Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    src = HotTopicSource(
        name=str(body.get("name", "热榜源")),
        category=str(body.get("category", "general")),
        feed_url=str(body.get("feed_url", "")),
        is_enabled=bool(body.get("is_enabled", True)),
    )
    session.add(src)
    await session.flush()
    return {"ok": True, "id": src.id}


HOT_SOURCE_PRESETS = [
    # 全网综合热搜
    {"name": "每日 60 秒读懂世界", "category": "hot", "feed_url": "https://60s.viki.moe/v2/60s"},
    {"name": "全网综合热点 (夸克)", "category": "hot", "feed_url": "https://60s.viki.moe/v2/quark"},
    {"name": "B站热搜榜", "category": "hot", "feed_url": "https://s.search.bilibili.com/main/hotword"},
    {"name": "知乎热榜", "category": "hot", "feed_url": "https://newsnow.busiyi.world/api/s?id=zhihu"},
    {"name": "微博热搜", "category": "hot", "feed_url": "https://newsnow.busiyi.world/api/s?id=weibo"},
    # AI 热榜 & 前沿资讯
    {"name": "每日 AI 资讯", "category": "ai", "feed_url": "https://60s.viki.moe/v2/ai-news"},
    {"name": "量子位 AI", "category": "ai", "feed_url": "https://www.qbitai.com/feed"},
    {"name": "HuggingFace 每日论文", "category": "ai", "feed_url": "https://huggingface.co/api/daily_papers"},
    {"name": "Hacker News AI 热门", "category": "ai", "feed_url": "https://hnrss.org/newest?q=AI+OR+LLM&points=50"},
    {"name": "极客公园", "category": "ai", "feed_url": "https://www.geekpark.net/rss"},
    # GitHub 热榜
    {"name": "GitHub Trending 日榜", "category": "github", "feed_url": "https://mshibanami.github.io/GitHubTrendingRSS/daily/all.xml"},
]


@router.get("/hot-sources/presets")
async def list_hot_source_presets(_admin=Depends(get_current_admin)):
    return HOT_SOURCE_PRESETS


@router.patch("/hot-sources/{source_id}")
async def update_hot_source(
    source_id: int,
    body: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    src = await session.get(HotTopicSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Hot source not found")
    if "is_enabled" in body:
        src.is_enabled = bool(body["is_enabled"])
    if "name" in body and body["name"]:
        src.name = str(body["name"])
    if "category" in body and body["category"]:
        src.category = str(body["category"])
    if "feed_url" in body and body["feed_url"]:
        src.feed_url = str(body["feed_url"])
    await session.flush()
    return {"ok": True, "id": src.id, "is_enabled": src.is_enabled}


@router.delete("/hot-sources/{source_id}")
async def delete_hot_source(
    source_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    src = await session.get(HotTopicSource, source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="Hot source not found")
    await session.delete(src)
    return {"ok": True}


@router.post("/briefings/refresh")
async def refresh_briefing(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    briefing = await runtime.web_perception.refresh_daily_briefing(session)
    if briefing is None:
        return {"ok": False, "message": "No enabled hot-topic sources or items fetched"}
    return {"ok": True, "id": briefing.id, "digest_text": briefing.digest_text}


@router.get("/briefings/latest")
async def get_latest_briefing(_admin=Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    row = (await session.execute(select(DailyBriefing).order_by(DailyBriefing.created_at.desc()).limit(1))).scalar_one_or_none()
    if row is None:
        return {"digest_text": "", "source_items": []}
    return {"id": row.id, "briefing_date": row.briefing_date.isoformat(), "digest_text": row.digest_text, "source_items": row.source_items}


@router.get("/daily-digest/config")
async def get_daily_hot_digest_config(_admin=Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    cfg = await get_daily_digest_config(session)
    sched_row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == SCHEDULER_SCOPE_TYPE,
                SystemConfig.scope_id == SCHEDULER_SCOPE_ID,
            )
        )
    ).scalar_one_or_none()
    last_date = (sched_row.config_json or {}).get("last_daily_digest_date") if sched_row and isinstance(sched_row.config_json, dict) else None
    return {
        **cfg,
        "last_daily_digest_date": last_date,
        "preferred_tag_presets": PREFERRED_TAG_PRESETS,
        "excluded_tag_presets": EXCLUDED_TAG_PRESETS,
    }


@router.put("/daily-digest/config")
async def update_daily_hot_digest_config(
    body: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    saved = await save_daily_digest_config(session, body)
    return {"ok": True, **saved}


@router.post("/daily-digest/send")
async def send_daily_hot_digest(
    body: dict[str, Any] | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    payload = body or {}
    dry_run = bool(payload.get("dry_run", False))
    force = bool(payload.get("force", True))
    raw_groups = payload.get("group_ids")
    override_groups = parse_id_list(raw_groups) if raw_groups is not None else None
    if getattr(runtime, "proactive_service", None) is None:
        raise HTTPException(status_code=503, detail="Proactive service unavailable")
    override_keys = ("preferred_tags", "excluded_tags", "max_items", "focus_hint", "allow_member_trigger")
    config_override = None
    if any(k in payload for k in override_keys):
        base_cfg = await get_daily_digest_config(session)
        merged = {**base_cfg}
        for k in override_keys:
            if k in payload and payload[k] is not None:
                merged[k] = payload[k]
        config_override = normalize_daily_digest_config(merged)
    return await runtime.proactive_service.run_daily_hot_digest(
        session=session,
        config=config_override,
        web_perception=getattr(runtime, "web_perception", None),
        force=force,
        dry_run=dry_run,
        override_group_ids=override_groups,
    )


# --- Nightly Offline Reflection Engine ---
@router.post("/reflection/run")
async def run_reflection(
    body: dict[str, Any] | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    body = body or {}
    return await runtime.reflection_service.run_nightly_reflection(
        session=session,
        group_id=body.get("group_id"),
        lookback_hours=int(body.get("lookback_hours", 24)),
    )


# --- Character Life Schedule State Machine ---
@router.get("/schedule")
async def list_schedule(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    slots = await runtime.life_schedule.ensure_default_slots(session)
    return [
        {
            "id": s.id,
            "start_hour": s.start_hour,
            "end_hour": s.end_hour,
            "activity": s.activity,
            "default_mood": s.default_mood,
            "energy_target": s.energy_target,
            "is_sleeping": s.is_sleeping,
        }
        for s in slots
    ]


@router.post("/schedule/sync")
async def sync_schedule_state(
    body: dict[str, Any] | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    body = body or {}
    state = await runtime.life_schedule.sync_current_state(
        session=session,
        local_hour=body.get("local_hour"),
        diary_note=str(body.get("diary_note") or ""),
    )
    return {
        "ok": True,
        "energy_level": state.energy_level,
        "mood": state.mood,
        "current_activity": state.current_activity,
        "diary_entry": state.diary_entry,
    }


# --- Plugins & Remote Backup Audit ---
@router.get("/plugins")
async def list_plugins(_admin=Depends(get_current_admin), runtime=Depends(get_runtime)):
    return {
        "loaded_plugins": runtime.plugin_manager.list_loaded(),
        "bus_hooks": runtime.event_bus.list_plugins(),
    }


@router.get("/backups")
async def list_backups(_admin=Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    rows = list((await session.execute(select(BackupRecord).order_by(BackupRecord.created_at.desc()).limit(30))).scalars().all())
    return [
        {
            "id": r.id,
            "filename": r.filename,
            "remote_target": r.remote_target,
            "size_bytes": r.size_bytes,
            "status": r.status,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/backup-config")
async def get_backup_config(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    return await runtime.backup_service.get_safe_config(session)


@router.put("/backup-config")
async def save_backup_config(
    body: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    return await runtime.backup_service.save_config(session, body)


@router.post("/backup-config/oauth-url")
async def get_aliyun_oauth_url(
    body: dict[str, Any] | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    redirect_uri = str((body or {}).get("redirect_uri") or "oob")
    return await runtime.backup_service.build_aliyun_oauth_url(session, redirect_uri=redirect_uri)


@router.post("/backup-config/exchange-code")
async def exchange_aliyun_oauth_code(
    body: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    code = str(body.get("code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="请提供授权回调 code")
    return await runtime.backup_service.exchange_aliyun_code(session, code)


@router.post("/backup-config/test")
async def test_backup_connection(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    return await runtime.backup_service.test_connection(session)


@router.post("/backups/trigger")
async def trigger_backup_hook(
    body: dict[str, Any] | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    body = body or {}
    custom_name = body.get("filename")
    try:
        rec = await runtime.backup_service.run_backup(session, custom_filename=custom_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if rec.status == "failed":
        await runtime.alert_service.notify(
            session,
            severity="critical",
            category="backup_failure",
            title=f"异地备份上传失败：{rec.filename}",
            detail=f"目标：{rec.remote_target}，原因：{rec.error_message or '未知错误'}",
        )
    bus_payload = {"filename": rec.filename, "remote_target": rec.remote_target, "status": rec.status}
    if body.get("simulated_error"):
        bus_payload["simulated_error"] = body["simulated_error"]
    bus_res = await runtime.event_bus.emit("on_backup_requested", bus_payload)
    return {
        "ok": rec.status == "success",
        "id": rec.id,
        "filename": rec.filename,
        "remote_target": rec.remote_target,
        "size_bytes": rec.size_bytes,
        "status": rec.status,
        "error_message": rec.error_message,
        "bus_result": bus_res,
    }


@router.post("/backups/restore")
async def restore_backup_snapshot(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=True),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    raw_bytes = await file.read()
    if len(raw_bytes) > 64 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="快照文件超过 64MB 限制")
    try:
        return await runtime.backup_service.verify_and_restore(session, raw_bytes, dry_run=dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/diagnostics/bundle")
async def export_diagnostics_bundle(
    download: bool = Query(default=False),
    days: int = Query(default=7, ge=1, le=30),
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """One-click sanitized diagnostics bundle (zero secrets, zero raw chat text, zero QQ PII)."""
    now_utc = datetime.now(timezone.utc)
    since = now_utc - timedelta(days=days)

    providers = list((await session.execute(select(ModelProvider).order_by(ModelProvider.slot.asc()))).scalars().all())
    provider_views = [
        {
            "slot": p.slot,
            "role": p.role,
            "name": p.name,
            "protocol": p.protocol,
            "model_name": p.model_name,
            "is_enabled": p.is_enabled,
            "last_health_status": p.last_health_status,
            "last_health_ms": p.last_health_ms,
        }
        for p in providers
    ]

    trace_rows = list(
        (
            await session.execute(
                select(PipelineTrace).where(PipelineTrace.created_at >= since).order_by(PipelineTrace.created_at.desc()).limit(500)
            )
        )
        .scalars()
        .all()
    )
    by_stage_vals: dict[str, list[int]] = {}
    for tr in trace_rows:
        if tr.latency_ms and tr.latency_ms > 0:
            by_stage_vals.setdefault(tr.stage, []).append(int(tr.latency_ms))
    latency_by_stage: dict[str, dict[str, int]] = {}
    for stage, vals in by_stage_vals.items():
        s_vals = sorted(vals)
        n = len(s_vals)
        latency_by_stage[stage] = {
            "count": n,
            "p50_ms": s_vals[n // 2],
            "p95_ms": s_vals[min(n - 1, int(n * 0.95))],
            "max_ms": s_vals[-1],
        }

    u_rows = (
        await session.execute(
            select(UsageMetric.prompt_tokens, UsageMetric.cached_tokens, UsageMetric.success).where(
                UsageMetric.created_at >= since, UsageMetric.source != "probe"
            )
        )
    ).all()
    total_prompt = sum(int(r[0] or 0) for r in u_rows)
    total_cached = sum(int(r[1] or 0) for r in u_rows)
    cache_hit_pct = round((total_cached / total_prompt) * 100.0, 2) if total_prompt else 0.0

    bot_qq = int(getattr(getattr(runtime, "settings", None), "bot_qq", 0) or 0)
    identities = list((await session.execute(select(QQIdentity))).scalars().all())
    tier_dist = {"stranger": 0, "acquaintance": 0, "close_pal": 0}
    stable_traits_populated = 0
    for ident in identities:
        if bot_qq and ident.qq_id == bot_qq:
            continue
        tk, _ = relationship_tier(ident.relationship_level)
        tier_dist[tk] = tier_dist.get(tk, 0) + 1
        pub_traits = (ident.public_profile or {}).get("stable_traits") or {}
        if any(pub_traits.get(k) for k in ("interests", "expertise", "schedule_habits")):
            stable_traits_populated += 1

    episodes_total = int((await session.execute(select(func.count(MemoryEpisode.id)))).scalar_one() or 0)
    episodes_invalidated = int(
        (await session.execute(select(func.count(MemoryEpisode.id)).where(MemoryEpisode.invalidated_at.is_not(None)))).scalar_one() or 0
    )
    episodes_archived = int(
        (await session.execute(select(func.count(MemoryEpisode.id)).where(MemoryEpisode.is_archived.is_(True)))).scalar_one() or 0
    )

    latest_briefing = (
        await session.execute(select(DailyBriefing).order_by(DailyBriefing.created_at.desc()).limit(1))
    ).scalar_one_or_none()
    briefing_sources: dict[str, int] = {}
    if latest_briefing and isinstance(latest_briefing.source_items, list):
        for it in latest_briefing.source_items:
            if isinstance(it, dict):
                src_name = str(it.get("source") or "unknown")
                briefing_sources[src_name] = briefing_sources.get(src_name, 0) + 1

    alert_channels = list((await session.execute(select(AlertChannel))).scalars().all())
    recent_alerts = list((await session.execute(select(AlertEvent).order_by(AlertEvent.created_at.desc()).limit(20))).scalars().all())
    sticker_total = int((await session.execute(select(func.count(StickerAsset.id)))).scalar_one() or 0)
    sticker_approved = int(
        (await session.execute(select(func.count(StickerAsset.id)).where(StickerAsset.status == "approved"))).scalar_one() or 0
    )
    expr_count = int((await session.execute(select(func.count(ExpressionExample.id)))).scalar_one() or 0)
    recent_backups = list((await session.execute(select(BackupRecord).order_by(BackupRecord.created_at.desc()).limit(5))).scalars().all())

    mood_svc = getattr(runtime, "mood_service", None)
    mood_state = await mood_svc.get_snapshot() if mood_svc is not None else {}

    bundle = {
        "project": "EchoSea",
        "version": getattr(runtime.settings, "app_version", "2.3.0"),
        "commit": getattr(runtime.settings, "app_git_commit", ""),
        "generated_at": now_utc.isoformat(),
        "window_days": days,
        "providers": provider_views,
        "latency_by_stage": latency_by_stage,
        "prompt_cache_hit_rate_pct": cache_hit_pct,
        "production_calls": len(u_rows),
        "memory_stats": {
            "identities_excluding_bot": sum(tier_dist.values()),
            "tier_distribution": tier_dist,
            "stable_traits_populated": stable_traits_populated,
            "episodes_total": episodes_total,
            "episodes_invalidated": episodes_invalidated,
            "episodes_archived": episodes_archived,
            "expression_bank_count": expr_count,
        },
        "briefing_source_distribution": briefing_sources,
        "alert_summary": {
            "enabled_channel_types": [c.channel_type for c in alert_channels if c.is_enabled],
            "recent_alerts": [
                {"severity": a.severity, "category": a.category, "delivered_count": len(a.delivered_channels or []), "created_at": a.created_at.isoformat()}
                for a in recent_alerts
            ],
        },
        "sticker_stats": {"total": sticker_total, "approved": sticker_approved},
        "backup_summary": [
            {"remote_target": b.remote_target.split(":")[0], "size_bytes": b.size_bytes, "status": b.status, "created_at": b.created_at.isoformat()}
            for b in recent_backups
        ],
        "mood_state": mood_state,
        "recent_traces": [
            {
                "request_id": t.request_id,
                "scene": t.scene,
                "stage": t.stage,
                "status": t.status,
                "latency_ms": t.latency_ms,
                "error_type": t.error_type,
                "created_at": t.created_at.isoformat(),
            }
            for t in trace_rows[:100]
        ],
    }

    if download:
        content = json.dumps(bundle, ensure_ascii=False, indent=2)
        ver = bundle["version"]
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="echosea_diagnostics_v{ver}.json"'},
        )
    return bundle
