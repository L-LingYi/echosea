"""24h Alerting Channels & History API."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin, get_db, get_runtime
from app.models.db import AlertChannel, AlertEvent
from app.models.schemas import AlertChannelUpsert
from app.security import decrypt_secret, encrypt_secret

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def _summarize_channel_config(channel: AlertChannel, master_key: str) -> str:
    try:
        raw = decrypt_secret(channel.config_enc, master_key)
        cfg = json.loads(raw) if raw else {}
    except Exception:
        return "加密配置"
    if channel.channel_type == "webhook":
        url = str(cfg.get("url") or "").strip()
        if not url:
            return "未配置 URL"
        parsed = urlsplit(url)
        return f"{parsed.scheme}://{parsed.netloc}/..." if parsed.netloc else "Webhook URL"
    if channel.channel_type == "smtp":
        host = str(cfg.get("host") or "").strip()
        port = cfg.get("port", 465)
        to_addr = str(cfg.get("to_addr") or "").strip()
        return f"{host}:{port} → {to_addr}" if host else "SMTP 邮件"
    if channel.channel_type == "qq_admin":
        qq = cfg.get("admin_qq") or cfg.get("target_qq") or ""
        return f"QQ {qq}" if qq else "管理员私聊"
    return "已加密配置"


@router.get("/channels")
async def list_channels(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    rows = list((await session.execute(select(AlertChannel).order_by(AlertChannel.id.asc()))).scalars().all())
    return [
        {
            "id": r.id,
            "channel_type": r.channel_type,
            "name": r.name,
            "is_enabled": r.is_enabled,
            "config_summary": _summarize_channel_config(r, runtime.settings.master_encryption_key),
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/channels")
async def create_channel(
    payload: AlertChannelUpsert,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    enc = encrypt_secret(json.dumps(payload.config, ensure_ascii=False), runtime.settings.master_encryption_key)
    ch = AlertChannel(
        channel_type=payload.channel_type,
        name=payload.name,
        config_enc=enc,
        is_enabled=payload.is_enabled,
    )
    session.add(ch)
    await session.flush()
    return {"ok": True, "id": ch.id}


@router.delete("/channels/{channel_id}")
async def delete_channel(
    channel_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    ch = await session.get(AlertChannel, channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="Alert channel not found")
    await session.delete(ch)
    return {"ok": True}


@router.post("/channels/{channel_id}/test")
async def test_single_channel(
    channel_id: int,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    ch = await session.get(AlertChannel, channel_id)
    if ch is None:
        raise HTTPException(status_code=404, detail="Alert channel not found")
    return await runtime.alert_service.test_single_channel(ch)


@router.post("/test")
async def send_test_alert(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    event = await runtime.alert_service.notify(
        session=session,
        severity="info",
        category="manual_test",
        title="告警通道测试通知",
        detail="这是一条来自 Companion System v1.0 云端控制台的测试告警消息。",
        bypass_cooldown=True,
    )
    return {"ok": True, "delivered_channels": event.delivered_channels if event else []}


@router.get("/events")
async def list_alert_events(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    rows = list((await session.execute(select(AlertEvent).order_by(AlertEvent.created_at.desc()).limit(50))).scalars().all())
    return [
        {
            "id": r.id,
            "severity": r.severity,
            "category": r.category,
            "title": r.title,
            "detail": r.detail,
            "delivered_channels": r.delivered_channels,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
