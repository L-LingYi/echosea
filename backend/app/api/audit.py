"""Read-Only AI Audit API: opt-in, token-authenticated operational snapshot for external AI review.

Security invariants:
- Disabled by default (`enabled=False`): returns 404 so scanners cannot probe the endpoint.
- Token is 256-bit random (`es_audit_...`), stored as SHA-256 hash only, revealed once on rotation.
- Header-only auth (`Authorization: Bearer <token>`); URL query `?token=` is rejected.
- Independent IP rate limiter (`audit_rate_limiter`) so failed probes never lock out admin login.
- Strictly read-only GET; never reads or exposes secrets, API keys, passwords, or cost/money figures.
- Private DM messages and L3 privacy-tier memories are excluded by default unless explicitly opted in.
- QQ/group IDs are stably anonymized by default (`mask_qq=True`) and logs are secret-scrubbed.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import os
import re
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import _extract_client_ip
from app.api.deps import bearer_scheme, get_current_admin, get_db, get_runtime
from app.models.db import (
    AlertEvent,
    ChatMessage,
    EvolutionSuggestion,
    GroupExpression,
    MemoryEpisode,
    OutboxDelivery,
    PendingAdminApproval,
    PipelineTrace,
    SelfLifeState,
    SystemConfig,
    TTSDelivery,
    UpdateJob,
    UsageMetric,
)

router = APIRouter(prefix="/api/audit", tags=["audit"])

AUDIT_CONFIG_SCOPE_TYPE = "global"
AUDIT_CONFIG_SCOPE_ID = "ai_audit_api"
AUDIT_TOKEN_PREFIX = "es_audit_"

_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
    re.compile(r"\bes_audit_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization)\s*[:=]\s*['\"]?[^\s'\",;]{6,}['\"]?"),
)
_CQ_AT_RE = re.compile(r"\[CQ:at,qq=(\d+)[^\]]*\]")
_LONG_DIGITS_RE = re.compile(r"(?<!\d)(\d{6,12})(?!\d)")


def scrub_secrets(text: str) -> str:
    """Remove accidental bearer tokens, API keys, or passwords from log/text snippets."""
    if not text:
        return ""
    out = text
    out = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub("es_audit_[REDACTED]", out)
    out = _SECRET_PATTERNS[2].sub("sk-[REDACTED]", out)
    out = _SECRET_PATTERNS[3].sub(r"\1=[REDACTED]", out)
    return out


class AuditLogRingHandler(logging.Handler):
    """Fixed-size in-memory ring buffer capturing WARNING+ logs without touching disk or Docker socket."""

    def __init__(self, maxlen: int = 200) -> None:
        super().__init__(level=logging.WARNING)
        self._records: deque[dict[str, str]] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = scrub_secrets(record.getMessage())
            if len(msg) > 300:
                msg = msg[:297] + "..."
            self._records.append(
                {
                    "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                    "level": record.levelname,
                    "logger": record.name,
                    "message": msg,
                }
            )
        except Exception:
            pass

    def recent(self, limit: int = 50) -> list[dict[str, str]]:
        if limit <= 0:
            return []
        items = list(self._records)
        return items[-limit:]


_audit_log_handler = AuditLogRingHandler(maxlen=200)


def install_audit_log_handler() -> AuditLogRingHandler:
    root = logging.getLogger()
    if _audit_log_handler not in root.handlers:
        root.addHandler(_audit_log_handler)
    return _audit_log_handler


def get_recent_audit_logs(limit: int = 50) -> list[dict[str, str]]:
    return _audit_log_handler.recent(limit=limit)


def _hash_audit_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_audit_token() -> tuple[str, str, str]:
    raw_token = f"{AUDIT_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    return raw_token, _hash_audit_token(raw_token), raw_token[:14]


def verify_audit_token(raw_token: str, stored_hash: str) -> bool:
    if not raw_token or not stored_hash:
        return False
    actual = _hash_audit_token(raw_token.strip())
    return hmac.compare_digest(actual, stored_hash)


def _mask_id(prefix: str, value: int | str | None, salt: str) -> str | None:
    if value is None:
        return None
    digest = hashlib.sha256(f"{salt}:{prefix}:{value}".encode("utf-8")).hexdigest()[:6]
    return f"{prefix}_{digest}"


def _sanitize_text(text: str | None, max_len: int = 300, mask_qq: bool = True, salt: str = "") -> str:
    if not text:
        return ""
    cleaned = scrub_secrets(str(text)).strip()
    if mask_qq:
        cleaned = _CQ_AT_RE.sub(lambda m: f"@{_mask_id('u', m.group(1), salt)}", cleaned)
        cleaned = _LONG_DIGITS_RE.sub(lambda m: _mask_id("id", m.group(1), salt) or "[ID]", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3] + "..."
    return cleaned


def _get_process_rss_mb() -> float | None:
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 2)
    except Exception:
        pass
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KB; macOS reports bytes
        mb = usage / (1024.0 * 1024.0) if usage > 10_000_000 else usage / 1024.0
        return round(mb, 2)
    except Exception:
        return None


def _default_audit_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "token_hash": "",
        "token_prefix": "",
        "token_created_at": None,
        "token_expires_at": None,
        "include_messages": True,
        "include_private_dm": False,
        "mask_qq": True,
        "last_used_at": None,
        "last_used_ip": None,
    }


async def _load_audit_config(session: AsyncSession) -> tuple[SystemConfig | None, dict[str, Any]]:
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == AUDIT_CONFIG_SCOPE_TYPE,
                SystemConfig.scope_id == AUDIT_CONFIG_SCOPE_ID,
            )
        )
    ).scalar_one_or_none()
    cfg = _default_audit_config()
    if row is not None and isinstance(row.config_json, dict):
        cfg.update(row.config_json)
    return row, cfg


async def _save_audit_config(session: AsyncSession, row: SystemConfig | None, cfg: dict[str, Any]) -> None:
    if row is None:
        row = SystemConfig(
            scope_type=AUDIT_CONFIG_SCOPE_TYPE,
            scope_id=AUDIT_CONFIG_SCOPE_ID,
            config_json=dict(cfg),
        )
        session.add(row)
    else:
        row.config_json = dict(cfg)
    await session.flush()


def _public_config_view(cfg: dict[str, Any]) -> dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    expires_at = cfg.get("token_expires_at")
    is_expired = False
    if expires_at:
        try:
            exp_dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            is_expired = now_utc >= exp_dt
        except ValueError:
            is_expired = False
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "has_token": bool(cfg.get("token_hash")),
        "token_prefix": cfg.get("token_prefix") or "",
        "token_created_at": cfg.get("token_created_at"),
        "token_expires_at": expires_at,
        "token_expired": is_expired,
        "include_messages": bool(cfg.get("include_messages", True)),
        "include_private_dm": bool(cfg.get("include_private_dm", False)),
        "mask_qq": bool(cfg.get("mask_qq", True)),
        "last_used_at": cfg.get("last_used_at"),
        "last_used_ip": cfg.get("last_used_ip"),
    }


@router.get("/config")
async def get_audit_config(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _, cfg = await _load_audit_config(session)
    return _public_config_view(cfg)


@router.put("/config")
async def update_audit_config(
    body: dict[str, Any],
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    row, cfg = await _load_audit_config(session)
    if "enabled" in body:
        want_enabled = bool(body["enabled"])
        if want_enabled and not cfg.get("token_hash"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请先生成只读审查密钥，再开启外部审查接口",
            )
        cfg["enabled"] = want_enabled
    for key in ("include_messages", "include_private_dm", "mask_qq"):
        if key in body:
            cfg[key] = bool(body[key])
    await _save_audit_config(session, row, cfg)
    return {"ok": True, **_public_config_view(cfg)}


@router.post("/token/rotate")
async def rotate_audit_token(
    body: dict[str, Any] | None = None,
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    """Generate or rotate the read-only AI audit token; plaintext is returned once."""
    body = body or {}
    expires_days_raw = body.get("expires_days", 30)
    expires_at_iso: str | None = None
    now_utc = datetime.now(timezone.utc)
    if expires_days_raw is not None and str(expires_days_raw).strip() != "":
        try:
            days_int = int(expires_days_raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="expires_days 必须为整数或留空（永不过期）")
        if days_int < 0 or days_int > 3650:
            raise HTTPException(status_code=400, detail="expires_days 范围应为 0~3650")
        if days_int > 0:
            expires_at_iso = (now_utc + timedelta(days=days_int)).isoformat()

    raw_token, token_hash, token_prefix = generate_audit_token()
    row, cfg = await _load_audit_config(session)
    cfg["token_hash"] = token_hash
    cfg["token_prefix"] = token_prefix
    cfg["token_created_at"] = now_utc.isoformat()
    cfg["token_expires_at"] = expires_at_iso
    if body.get("enable", True):
        cfg["enabled"] = True
    await _save_audit_config(session, row, cfg)
    return {
        "ok": True,
        "token": raw_token,
        **_public_config_view(cfg),
    }


@router.post("/token/revoke")
async def revoke_audit_token(
    _admin=Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    row, cfg = await _load_audit_config(session)
    cfg["enabled"] = False
    cfg["token_hash"] = ""
    cfg["token_prefix"] = ""
    cfg["token_created_at"] = None
    cfg["token_expires_at"] = None
    await _save_audit_config(session, row, cfg)
    return {"ok": True, **_public_config_view(cfg)}


@router.get("/snapshot")
async def get_audit_snapshot(
    request: Request,
    response: Response,
    hours: int = Query(default=24, ge=1, le=168),
    msg_limit: int = Query(default=200, ge=1, le=500),
    log_limit: int = Query(default=50, ge=1, le=100),
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db),
    runtime=Depends(get_runtime),
):
    """Read-only operational & dialogue-quality audit snapshot for external AI assistants."""
    no_store = {"Cache-Control": "no-store, private"}
    response.headers["Cache-Control"] = "no-store, private"

    row, cfg = await _load_audit_config(session)
    if not cfg.get("enabled") or not cfg.get("token_hash"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found", headers=no_store)

    client_ip = _extract_client_ip(request)
    limiter = getattr(runtime, "audit_rate_limiter", None)
    if limiter is not None and limiter.is_blocked(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed audit auth attempts. Retry in 5 minutes.",
            headers=no_store,
        )

    if "token" in request.query_params:
        if limiter is not None:
            limiter.record_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Pass token via Authorization: Bearer header, never in URL query string.",
            headers=no_store,
        )

    raw_token = creds.credentials if creds else ""
    if not verify_audit_token(raw_token, str(cfg.get("token_hash") or "")):
        if limiter is not None:
            limiter.record_failure(client_ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid audit token", headers=no_store)

    now_utc = datetime.now(timezone.utc)
    expires_at = cfg.get("token_expires_at")
    if expires_at:
        try:
            exp_dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if now_utc >= exp_dt:
                if limiter is not None:
                    limiter.record_failure(client_ip)
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Audit token expired", headers=no_store)
        except ValueError:
            pass

    if limiter is not None:
        limiter.reset(client_ip)

    # Record last usage (throttled to >30s to avoid hot writes on rapid polls)
    should_record_usage = True
    prev_used = cfg.get("last_used_at")
    if prev_used:
        try:
            prev_dt = datetime.fromisoformat(str(prev_used).replace("Z", "+00:00"))
            if prev_dt.tzinfo is None:
                prev_dt = prev_dt.replace(tzinfo=timezone.utc)
            if (now_utc - prev_dt).total_seconds() < 30 and cfg.get("last_used_ip") == client_ip:
                should_record_usage = False
        except ValueError:
            pass
    if should_record_usage:
        cfg["last_used_at"] = now_utc.isoformat()
        cfg["last_used_ip"] = client_ip
        await _save_audit_config(session, row, cfg)

    since = now_utc - timedelta(hours=hours)
    settings = runtime.settings
    mask_qq = bool(cfg.get("mask_qq", True))
    include_messages = bool(cfg.get("include_messages", True))
    include_private_dm = bool(cfg.get("include_private_dm", False))
    mask_salt = hashlib.sha256(settings.master_encryption_key.encode("utf-8")).hexdigest()[:16]

    # 1. Traffic & latency (strictly exclude source='probe' and never return dollar/cost fields)
    u_row = (
        await session.execute(
            select(
                func.coalesce(func.sum(UsageMetric.prompt_tokens), 0),
                func.coalesce(func.sum(UsageMetric.cached_tokens), 0),
                func.coalesce(func.sum(UsageMetric.completion_tokens), 0),
                func.coalesce(func.avg(UsageMetric.ttft_ms), 0.0),
                func.count(UsageMetric.id),
                func.count(UsageMetric.id).filter(UsageMetric.success.is_(False)),
            ).where(UsageMetric.created_at >= since, UsageMetric.source != "probe")
        )
    ).one()
    prompt_tok, cached_tok, comp_tok, avg_ttft, total_calls, failed_calls = u_row
    latencies = [
        int(x)
        for x in (
            await session.execute(
                select(UsageMetric.ttft_ms)
                .where(
                    UsageMetric.created_at >= since,
                    UsageMetric.source != "probe",
                    UsageMetric.success.is_(True),
                )
                .order_by(UsageMetric.ttft_ms.asc())
            )
        )
        .scalars()
        .all()
    ]
    p95_ttft = latencies[int(len(latencies) * 0.95)] if latencies else 0
    cache_hit_pct = round((int(cached_tok) / int(prompt_tok)) * 100, 2) if int(prompt_tok) else 0.0

    slot_rows = (
        await session.execute(
            select(
                UsageMetric.slot,
                func.coalesce(func.sum(UsageMetric.prompt_tokens), 0),
                func.coalesce(func.sum(UsageMetric.completion_tokens), 0),
                func.coalesce(func.sum(UsageMetric.cached_tokens), 0),
                func.count(UsageMetric.id),
                func.count(UsageMetric.id).filter(UsageMetric.success.is_(False)),
            )
            .where(UsageMetric.created_at >= since, UsageMetric.source != "probe")
            .group_by(UsageMetric.slot)
        )
    ).all()
    by_slot = [
        {
            "slot": r[0],
            "prompt_tokens": int(r[1]),
            "completion_tokens": int(r[2]),
            "cached_tokens": int(r[3]),
            "total_tokens": int(r[1]) + int(r[2]),
            "calls": int(r[4]),
            "failed_calls": int(r[5]),
        }
        for r in slot_rows
    ]

    # 2. Gatekeeper, Outbox feedback & Pipeline errors
    gk_rows = (
        await session.execute(
            select(ChatMessage.gatekeeper_decision, func.count(ChatMessage.id))
            .where(ChatMessage.created_at >= since)
            .group_by(ChatMessage.gatekeeper_decision)
        )
    ).all()
    gk_breakdown = {str(r[0]): int(r[1]) for r in gk_rows}
    total_msgs = sum(gk_breakdown.values())
    passed_msgs = gk_breakdown.get("direct_pass", 0) + gk_breakdown.get("soft_entry", 0)
    pass_rate_pct = round((passed_msgs / total_msgs) * 100, 2) if total_msgs else 0.0

    fb_rows = (
        await session.execute(
            select(OutboxDelivery.feedback_status, func.count(OutboxDelivery.id))
            .where(OutboxDelivery.created_at >= since)
            .group_by(OutboxDelivery.feedback_status)
        )
    ).all()
    outbox_status_rows = (
        await session.execute(
            select(OutboxDelivery.status, func.count(OutboxDelivery.id))
            .where(OutboxDelivery.created_at >= since)
            .group_by(OutboxDelivery.status)
        )
    ).all()
    trace_err_rows = (
        await session.execute(
            select(PipelineTrace.stage, PipelineTrace.error_type, func.count(PipelineTrace.id))
            .where(PipelineTrace.created_at >= since, PipelineTrace.error_type.is_not(None))
            .group_by(PipelineTrace.stage, PipelineTrace.error_type)
        )
    ).all()

    # 3. TTS stats
    tts_total = int(
        (await session.execute(select(func.count(TTSDelivery.id)).where(TTSDelivery.created_at >= since))).scalar_one()
        or 0
    )
    tts_synth = int(
        (
            await session.execute(
                select(func.count(TTSDelivery.id)).where(
                    TTSDelivery.created_at >= since, TTSDelivery.synthesis_status == "synthesized"
                )
            )
        ).scalar_one()
        or 0
    )
    tts_accepted = int(
        (
            await session.execute(
                select(func.count(TTSDelivery.id)).where(
                    TTSDelivery.created_at >= since, TTSDelivery.onebot_status == "accepted"
                )
            )
        ).scalar_one()
        or 0
    )
    tts_chars = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(func.length(TTSDelivery.cleaned_text)), 0)).where(
                    TTSDelivery.created_at >= since, TTSDelivery.synthesis_status == "synthesized"
                )
            )
        ).scalar_one()
        or 0
    )
    tts_fallbacks = (
        await session.execute(
            select(TTSDelivery.created_at, TTSDelivery.status, TTSDelivery.fallback_reason)
            .where(TTSDelivery.created_at >= since, TTSDelivery.fallback_reason.is_not(None))
            .order_by(TTSDelivery.created_at.desc())
            .limit(10)
        )
    ).all()

    # 4. Memory & queues
    total_episodes = int(
        (
            await session.execute(
                select(func.count(MemoryEpisode.id)).where(
                    MemoryEpisode.is_archived.is_(False), MemoryEpisode.invalidated_at.is_(None)
                )
            )
        ).scalar_one()
        or 0
    )
    new_episodes_count = int(
        (
            await session.execute(
                select(func.count(MemoryEpisode.id)).where(MemoryEpisode.created_at >= since)
            )
        ).scalar_one()
        or 0
    )
    tier_rows = (
        await session.execute(
            select(MemoryEpisode.privacy_tier, func.count(MemoryEpisode.id))
            .where(MemoryEpisode.is_archived.is_(False), MemoryEpisode.invalidated_at.is_(None))
            .group_by(MemoryEpisode.privacy_tier)
        )
    ).all()

    ann_stmt = (
        select(MemoryEpisode)
        .where(
            MemoryEpisode.created_at >= since,
            MemoryEpisode.is_anniversary.is_(True),
            MemoryEpisode.invalidated_at.is_(None),
        )
        .order_by(MemoryEpisode.created_at.desc())
        .limit(15)
    )
    if not include_private_dm:
        ann_stmt = ann_stmt.where(MemoryEpisode.scope != "private_dm", MemoryEpisode.privacy_tier != "L3")
    ann_rows = list((await session.execute(ann_stmt)).scalars().all())

    pending_evol = int(
        (
            await session.execute(
                select(func.count(EvolutionSuggestion.id)).where(EvolutionSuggestion.status == "pending")
            )
        ).scalar_one()
        or 0
    )
    pending_expr = int(
        (
            await session.execute(
                select(func.count(GroupExpression.id)).where(GroupExpression.status == "pending")
            )
        ).scalar_one()
        or 0
    )
    pending_approvals = int(
        (
            await session.execute(
                select(func.count(PendingAdminApproval.id)).where(PendingAdminApproval.status == "pending")
            )
        ).scalar_one()
        or 0
    )

    latest_life = (
        await session.execute(select(SelfLifeState).order_by(SelfLifeState.recorded_at.desc()).limit(1))
    ).scalar_one_or_none()
    mood_svc = getattr(runtime, "mood_service", None)
    mood_drift = await mood_svc.get_snapshot() if mood_svc is not None else None

    latest_update = (
        await session.execute(select(UpdateJob).order_by(UpdateJob.created_at.desc()).limit(1))
    ).scalar_one_or_none()

    # 5. Recent alerts
    alert_rows = list(
        (
            await session.execute(
                select(AlertEvent)
                .where(AlertEvent.created_at >= since)
                .order_by(AlertEvent.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )

    # 6. Full chronological conversation timeline (user messages + matched replies + standalone proactive bot messages)
    messages_sample: list[dict[str, Any]] = []
    messages_total_in_window = 0
    outbox_total_in_window = 0
    if include_messages:
        msg_base = select(ChatMessage).where(ChatMessage.created_at >= since)
        ob_base = select(OutboxDelivery).where(OutboxDelivery.created_at >= since)
        if not include_private_dm:
            msg_base = msg_base.where(ChatMessage.scene != "private")
            ob_base = ob_base.where(OutboxDelivery.scene != "private")

        messages_total_in_window = int(
            (await session.execute(select(func.count()).select_from(msg_base.subquery()))).scalar_one() or 0
        )
        outbox_total_in_window = int(
            (await session.execute(select(func.count()).select_from(ob_base.subquery()))).scalar_one() or 0
        )

        msg_rows = list(
            (await session.execute(msg_base.order_by(ChatMessage.created_at.desc()).limit(msg_limit)))
            .scalars()
            .all()
        )
        msg_rows.reverse()

        ob_rows = list(
            (await session.execute(ob_base.order_by(OutboxDelivery.created_at.desc()).limit(msg_limit)))
            .scalars()
            .all()
        )
        ob_rows.reverse()

        outbox_by_req: dict[str, list[dict[str, Any]]] = {}
        matched_ob_ids: set[int] = set()
        msg_req_ids = {m.request_id for m in msg_rows if m.request_id}
        for ob in ob_rows:
            if ob.request_id and ob.request_id in msg_req_ids:
                matched_ob_ids.add(ob.id)
                outbox_by_req.setdefault(ob.request_id, []).append(
                    {
                        "text": _sanitize_text(ob.payload_text, max_len=500, mask_qq=mask_qq, salt=mask_salt),
                        "feedback_status": ob.feedback_status,
                        "status": ob.status,
                        "created_at": ob.created_at.isoformat(),
                    }
                )

        timeline_entries: list[tuple[datetime, dict[str, Any]]] = []
        attached_req_ids: set[str] = set()
        bot_msg_index: dict[tuple[str, Any, str], list[tuple[datetime, dict[str, Any]]]] = {}
        for m in msg_rows:
            req_id = m.request_id or ""
            if req_id and req_id not in attached_req_ids:
                bot_replies = outbox_by_req.get(req_id, [])
                if bot_replies:
                    attached_req_ids.add(req_id)
            else:
                bot_replies = []
            is_bot_row = m.gatekeeper_decision == "bot_reply"
            sender_id = _mask_id("u", m.sender_qq, mask_salt) if mask_qq else str(m.sender_qq)
            group_id = _mask_id("g", m.group_id, mask_salt) if (mask_qq and m.group_id is not None) else m.group_id
            sanitized_text = _sanitize_text(m.raw_text, max_len=500, mask_qq=mask_qq, salt=mask_salt)
            entry: dict[str, Any] = {
                "role": "assistant" if is_bot_row else "user",
                "created_at": m.created_at.isoformat(),
                "scene": m.scene,
                "group_id": group_id,
                "sender_id": sender_id,
                "sender_name": _sanitize_text(m.sender_display_name, max_len=40, mask_qq=mask_qq, salt=mask_salt),
                "text": sanitized_text,
                "gatekeeper_decision": m.gatekeeper_decision,
                "gatekeeper_score": round(float(m.gatekeeper_score or 0.0), 3),
                "is_recalled": bool(m.is_recalled),
                "bot_replies": bot_replies,
            }
            if m.expanded_reply_text:
                entry["quoted_text"] = _sanitize_text(m.expanded_reply_text, max_len=300, mask_qq=mask_qq, salt=mask_salt)
            timeline_entries.append((m.created_at, entry))
            if is_bot_row:
                bot_msg_index.setdefault((m.scene, group_id, sanitized_text), []).append((m.created_at, entry))

        # Include standalone proactive / digest / follow-up bot messages not tied to a sampled user message
        for ob in ob_rows:
            if ob.id in matched_ob_ids:
                continue
            target_masked = (
                _mask_id("g" if ob.scene == "group" else "u", ob.target_id, mask_salt)
                if mask_qq
                else str(ob.target_id)
            )
            ob_group_id = target_masked if ob.scene == "group" else None
            ob_text = _sanitize_text(ob.payload_text, max_len=500, mask_qq=mask_qq, salt=mask_salt)
            # Deduplicate against mirrored bot_reply ChatMessage written within ±10s
            merged = False
            for msg_ts, existing_entry in bot_msg_index.get((ob.scene, ob_group_id, ob_text), []):
                if abs((ob.created_at - msg_ts).total_seconds()) <= 10.0:
                    existing_entry["is_proactive"] = True
                    existing_entry["gatekeeper_action"] = ob.gatekeeper_action or "proactive"
                    existing_entry["feedback_status"] = ob.feedback_status
                    existing_entry["status"] = ob.status
                    merged = True
                    break
            if merged:
                continue
            timeline_entries.append(
                (
                    ob.created_at,
                    {
                        "role": "assistant",
                        "created_at": ob.created_at.isoformat(),
                        "scene": ob.scene,
                        "group_id": ob_group_id,
                        "sender_id": "bot",
                        "sender_name": "bot",
                        "text": ob_text,
                        "gatekeeper_action": ob.gatekeeper_action or "proactive",
                        "feedback_status": ob.feedback_status,
                        "status": ob.status,
                        "is_proactive": True,
                    },
                )
            )

        timeline_entries.sort(key=lambda item: item[0])
        messages_sample = [entry for _, entry in timeline_entries]

    return {
        "meta": {
            "app_name": settings.app_name,
            "version": settings.app_version,
            "commit": settings.app_git_commit or "unknown",
            "generated_at": now_utc.isoformat(),
            "window_hours": hours,
            "privacy_policy": {
                "include_messages": include_messages,
                "include_private_dm": include_private_dm,
                "mask_qq": mask_qq,
            },
        },
        "health": {
            "db_ok": True,
            "state_store": getattr(getattr(runtime, "store", None), "backend_name", "unknown"),
            "gateway": runtime.adapter.status_snapshot() if getattr(runtime, "adapter", None) else {},
            "process_rss_mb": _get_process_rss_mb(),
            "latest_update_job": (
                {
                    "status": latest_update.status,
                    "to_commit": latest_update.to_commit,
                    "rolled_back": latest_update.rolled_back,
                    "created_at": latest_update.created_at.isoformat(),
                }
                if latest_update
                else None
            ),
        },
        "traffic_and_latency": {
            "total_calls": int(total_calls),
            "failed_calls": int(failed_calls),
            "prompt_tokens": int(prompt_tok),
            "cached_tokens": int(cached_tok),
            "completion_tokens": int(comp_tok),
            "total_tokens": int(prompt_tok) + int(comp_tok),
            "prompt_cache_hit_rate_pct": cache_hit_pct,
            "avg_ttft_ms": round(float(avg_ttft), 1),
            "p95_ttft_ms": p95_ttft,
            "by_slot": by_slot,
        },
        "gatekeeper_and_feedback": {
            "total_messages": total_msgs,
            "pass_rate_pct": pass_rate_pct,
            "gatekeeper_breakdown": gk_breakdown,
            "outbox_feedback_breakdown": {str(r[0]): int(r[1]) for r in fb_rows},
            "outbox_status_breakdown": {str(r[0]): int(r[1]) for r in outbox_status_rows},
            "pipeline_errors": [
                {"stage": r[0], "error_type": r[1], "count": int(r[2])} for r in trace_err_rows
            ],
        },
        "tts": {
            "total_attempts": tts_total,
            "synthesized_count": tts_synth,
            "synthesized_chars": tts_chars,
            "onebot_accepted_count": tts_accepted,
            "recent_fallbacks": [
                {
                    "created_at": r[0].isoformat(),
                    "status": r[1],
                    "reason": _sanitize_text(r[2], max_len=160, mask_qq=mask_qq, salt=mask_salt),
                }
                for r in tts_fallbacks
            ],
        },
        "memory_and_queues": {
            "active_episodes_total": total_episodes,
            "new_episodes_in_window": new_episodes_count,
            "by_privacy_tier": {str(r[0]): int(r[1]) for r in tier_rows},
            "new_anniversaries": [
                {
                    "id": ep.id,
                    "scope": ep.scope,
                    "privacy_tier": ep.privacy_tier,
                    "importance": round(float(ep.importance or 0.0), 2),
                    "title": _sanitize_text(ep.title, max_len=120, mask_qq=mask_qq, salt=mask_salt),
                    "content": _sanitize_text(ep.content, max_len=240, mask_qq=mask_qq, salt=mask_salt),
                    "created_at": ep.created_at.isoformat(),
                }
                for ep in ann_rows
            ],
            "pending_evolution_suggestions": pending_evol,
            "pending_group_expressions": pending_expr,
            "pending_admin_approvals": pending_approvals,
            "mood_drift": mood_drift,
            "latest_life_state": (
                {
                    "energy_level": latest_life.energy_level,
                    "mood": latest_life.mood,
                    "activity": latest_life.current_activity,
                    "recorded_at": latest_life.recorded_at.isoformat(),
                }
                if latest_life
                else None
            ),
        },
        "messages_coverage": {
            "returned_entries": len(messages_sample),
            "user_messages_in_window": messages_total_in_window,
            "bot_outbox_in_window": outbox_total_in_window,
            "msg_limit": msg_limit,
        },
        "messages_sample": messages_sample,
        "recent_alerts": [
            {
                "id": a.id,
                "severity": a.severity,
                "category": a.category,
                "title": _sanitize_text(a.title, max_len=160, mask_qq=mask_qq, salt=mask_salt),
                "detail": _sanitize_text(a.detail, max_len=240, mask_qq=mask_qq, salt=mask_salt),
                "created_at": a.created_at.isoformat(),
            }
            for a in alert_rows
        ],
        "recent_logs": get_recent_audit_logs(limit=log_limit),
    }
