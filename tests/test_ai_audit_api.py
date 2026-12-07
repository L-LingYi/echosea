"""Tests for the opt-in Read-Only AI Audit API (/api/audit/*)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.audit import AUDIT_CONFIG_SCOPE_ID, AUDIT_CONFIG_SCOPE_TYPE, scrub_secrets
from app.config import Settings
from app.main import create_app
from app.models.db import (
    AlertEvent,
    ChatMessage,
    MemoryEpisode,
    OutboxDelivery,
    QQIdentity,
    SystemConfig,
    UsageMetric,
)


def _make_app():
    settings = Settings(
        database_url="sqlite+aiosqlite:///:memory:",
        snowluma_http_url="",
        snowluma_mode="reverse_ws",
        environment="test",
    )
    return create_app(settings_override=settings, force_memory_store=True, enable_background_scheduler=False)


def _admin_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "companion2026"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_audit_api_disabled_by_default_and_hidden_as_404():
    app = _make_app()
    with TestClient(app) as client:
        # Unauthenticated probe gets 404 (not 401/403) when disabled
        r = client.get("/api/audit/snapshot")
        assert r.status_code == 404
        assert r.headers.get("cache-control") == "no-store, private"

        # Enabling without generating a token first is rejected
        headers = _admin_headers(client)
        r_cfg = client.get("/api/audit/config", headers=headers)
        assert r_cfg.status_code == 200
        cfg = r_cfg.json()
        assert cfg["enabled"] is False
        assert cfg["has_token"] is False
        assert cfg["include_messages"] is True
        assert cfg["include_private_dm"] is False
        assert cfg["mask_qq"] is True

        r_bad = client.put("/api/audit/config", headers=headers, json={"enabled": True})
        assert r_bad.status_code == 400


def test_audit_token_lifecycle_auth_guards_and_rate_limit():
    app = _make_app()
    with TestClient(app) as client:
        headers = _admin_headers(client)

        # Rotate generates token once and auto-enables
        rot = client.post("/api/audit/token/rotate", headers=headers, json={"expires_days": 7})
        assert rot.status_code == 200
        body = rot.json()
        token = body["token"]
        assert token.startswith("es_audit_")
        assert body["enabled"] is True
        assert body["has_token"] is True
        assert body["token_prefix"] == token[:14]
        assert body["token_expires_at"] is not None

        # Config endpoint never returns raw token
        cfg_resp = client.get("/api/audit/config", headers=headers).json()
        assert "token" not in cfg_resp
        assert "token_hash" not in cfg_resp

        # Query string ?token=... is explicitly rejected
        r_query = client.get(f"/api/audit/snapshot?token={token}")
        assert r_query.status_code == 401

        # Valid Bearer header succeeds
        r_ok = client.get("/api/audit/snapshot", headers={"Authorization": f"Bearer {token}"})
        assert r_ok.status_code == 200
        snap = r_ok.json()
        assert snap["health"]["db_ok"] is True
        assert "cost" not in snap["traffic_and_latency"]
        assert "estimated_cost_usd" not in str(snap)
        assert r_ok.headers.get("cache-control") == "no-store, private"

        # Brute-force wrong tokens triggers independent 429 without blocking admin login
        for _ in range(10):
            r_fail = client.get("/api/audit/snapshot", headers={"Authorization": "Bearer es_audit_wrong"})
            assert r_fail.status_code == 401
        r_blocked = client.get("/api/audit/snapshot", headers={"Authorization": f"Bearer {token}"})
        assert r_blocked.status_code == 429

        # Admin login is still unblocked!
        r_admin = client.post("/api/auth/login", json={"username": "admin", "password": "companion2026"})
        assert r_admin.status_code == 200

        # Revoke disables endpoint again -> returns 404
        r_rev = client.post("/api/audit/token/revoke", headers=headers)
        assert r_rev.status_code == 200
        assert r_rev.json()["enabled"] is False
        assert r_rev.json()["has_token"] is False
        assert client.get("/api/audit/snapshot", headers={"Authorization": f"Bearer {token}"}).status_code == 404


def test_audit_snapshot_privacy_masking_dm_filtering_and_log_scrubbing():
    app = _make_app()
    with TestClient(app) as client:
        headers = _admin_headers(client)
        token = client.post("/api/audit/token/rotate", headers=headers, json={"expires_days": 0}).json()["token"]

        # Seed group msg, private DM msg, outbox reply, L2/L3 memories, usage metric, and alert
        import asyncio

        async def _seed():
            async with app.state.db_manager.session_factory() as session:
                session.add_all([
                    QQIdentity(qq_id=123456789, nickname="Alice"),
                    QQIdentity(qq_id=987654321, nickname="Bob"),
                ])
                await session.flush()
                session.add_all([
                    ChatMessage(
                        message_id="m_grp_1",
                        request_id="req_grp_1",
                        scene="group",
                        group_id=555666777,
                        sender_qq=123456789,
                        sender_display_name="Alice",
                        raw_text="喂 [CQ:at,qq=987654321] 我QQ是123456789 帮我看看",
                        gatekeeper_decision="direct_pass",
                        gatekeeper_score=0.92,
                    ),
                    ChatMessage(
                        message_id="m_dm_1",
                        request_id="req_dm_1",
                        scene="private",
                        peer_qq=987654321,
                        sender_qq=987654321,
                        sender_display_name="Bob",
                        raw_text="这是私聊机密内容SECRET_DM_TEXT",
                        gatekeeper_decision="direct_pass",
                        gatekeeper_score=1.0,
                    ),
                    OutboxDelivery(
                        scene="group",
                        target_id=555666777,
                        request_id="req_grp_1",
                        payload_text="收到啦，马上帮你看~",
                        status="sent",
                        feedback_status="engaged",
                    ),
                    MemoryEpisode(
                        scope="public_group",
                        group_id=555666777,
                        title="群周年",
                        content="大家在群里聊了新版本",
                        privacy_tier="L1",
                        importance=0.8,
                        is_anniversary=True,
                    ),
                    MemoryEpisode(
                        scope="private_dm",
                        qq_id=987654321,
                        title="私密纪念",
                        content="PRIVATE_L3_SECRET_MEMORY",
                        privacy_tier="L3",
                        importance=0.9,
                        is_anniversary=True,
                    ),
                    UsageMetric(
                        slot="main_brain",
                        provider_name="opencode-go",
                        model_name="deepseek-v4.1-flash",
                        prompt_tokens=1000,
                        cached_tokens=600,
                        completion_tokens=120,
                        estimated_cost_usd=0.0123,
                        ttft_ms=850,
                        total_ms=1400,
                        source="production",
                        success=True,
                    ),
                    AlertEvent(
                        severity="warning",
                        category="slow_response",
                        title="响应偏慢",
                        detail="Bearer sk-live-secret-token-1234567890",
                    ),
                ])
                await session.commit()

        asyncio.run(_seed())

        # Emit a warning log containing a fake secret to verify ring buffer + scrubbing
        logging.getLogger("test.audit").warning("upstream failed with api_key=sk-supersecretkey999999")

        # Default policy: include_messages=True, include_private_dm=False, mask_qq=True
        r = client.get("/api/audit/snapshot?hours=24", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        snap = r.json()

        # Group message included & anonymized; private DM excluded
        msgs = snap["messages_sample"]
        assert len(msgs) == 1
        assert msgs[0]["scene"] == "group"
        assert msgs[0]["group_id"].startswith("g_")
        assert msgs[0]["sender_id"].startswith("u_")
        assert "123456789" not in msgs[0]["text"]
        assert "987654321" not in msgs[0]["text"]
        assert msgs[0]["bot_replies"][0]["text"] == "收到啦，马上帮你看~"
        assert msgs[0]["bot_replies"][0]["feedback_status"] == "engaged"
        assert "SECRET_DM_TEXT" not in str(snap)

        # L3 private anniversary excluded by default
        anns = snap["memory_and_queues"]["new_anniversaries"]
        assert len(anns) == 1
        assert anns[0]["title"] == "群周年"
        assert "PRIVATE_L3_SECRET_MEMORY" not in str(snap)

        # Tokens present, cost absent
        assert snap["traffic_and_latency"]["total_tokens"] == 1120
        assert snap["traffic_and_latency"]["prompt_cache_hit_rate_pct"] == 60.0

        # Logs and alerts scrubbed of secrets
        assert "sk-supersecretkey999999" not in str(snap["recent_logs"])
        assert "sk-live-secret-token-1234567890" not in str(snap["recent_alerts"])
        assert any("upstream failed" in item["message"] for item in snap["recent_logs"])

        # Opt-in include_private_dm=True and mask_qq=False
        client.put(
            "/api/audit/config",
            headers=headers,
            json={"include_private_dm": True, "mask_qq": False},
        )
        r2 = client.get("/api/audit/snapshot?hours=24", headers={"Authorization": f"Bearer {token}"})
        assert r2.status_code == 200
        snap2 = r2.json()
        assert len(snap2["messages_sample"]) == 2
        assert any("SECRET_DM_TEXT" in m["text"] for m in snap2["messages_sample"])
        assert len(snap2["memory_and_queues"]["new_anniversaries"]) == 2


def test_expired_audit_token_rejected():
    app = _make_app()
    with TestClient(app) as client:
        headers = _admin_headers(client)
        token = client.post("/api/audit/token/rotate", headers=headers, json={"expires_days": 1}).json()["token"]

        import asyncio

        async def _expire():
            async with app.state.db_manager.session_factory() as session:
                row = (
                    await session.execute(
                        select(SystemConfig).where(
                            SystemConfig.scope_type == AUDIT_CONFIG_SCOPE_TYPE,
                            SystemConfig.scope_id == AUDIT_CONFIG_SCOPE_ID,
                        )
                    )
                ).scalar_one()
                cfg = dict(row.config_json)
                cfg["token_expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
                row.config_json = cfg
                await session.commit()

        asyncio.run(_expire())

        r = client.get("/api/audit/snapshot", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401
        assert "expired" in r.json()["detail"].lower()


def test_scrub_secrets_helper():
    assert "[REDACTED]" in scrub_secrets("Authorization: Bearer abcdefgh1234567890")
    assert "[REDACTED]" in scrub_secrets("es_audit_abcdefghijklmnopqrstuvwxyz123456")
    assert "[REDACTED]" in scrub_secrets("sk-proj-1234567890abcdef")
