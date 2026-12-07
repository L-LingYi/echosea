"""Unit & API tests for EchoSea v2.1.0 WebUI refactor & 6 backend enhancements."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import httpx
import pytest
import pytest_asyncio

from app.config import Settings
from app.main import create_app
from app.models.db import (
    AlertChannel,
    MemoryEpisode,
    PipelineTrace,
    QQIdentity,
    StickerAsset,
    SystemConfig,
)


@pytest_asyncio.fixture
async def client_v21(tmp_path: Path):
    db_file = tmp_path / "v21_test.db"
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        master_encryption_key="test-master-key-32-bytes-long-v21!",
        jwt_secret_key="test-jwt-secret-key-v21-2026!",
        admin_default_username="admin",
        admin_default_password="test-password-123",
    )
    app = create_app(
        settings_override=settings,
        force_memory_store=True,
        enable_background_scheduler=False,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            login_resp = await client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "test-password-123"},
            )
            assert login_resp.status_code == 200
            yield client, app


@pytest.mark.asyncio
async def test_healthz_and_version_2_1_0(client_v21):
    client, _ = client_v21
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["version"] == "2.3.14"

    # Verify SPA History fallback routes and wallpaper WebP static assets
    for spa_route in ("/", "/login", "/monitor/overview", "/memory/sea", "/config/models", "/system/updates"):
        r = await client.get(spa_route)
        assert r.status_code == 200
        assert "EchoSea" in r.text
        assert r.headers.get("cache-control") == "no-cache"

    for wp in ("ocean-fish", "sakura-desk", "summer-soda", "star-sea", "cat-cafe"):
        w = await client.get(f"/static/wallpapers/{wp}.webp")
        assert w.status_code == 200
        assert len(w.content) > 50_000


@pytest.mark.asyncio
async def test_traces_filters_and_pagination(client_v21):
    client, app = client_v21
    now = datetime.now(timezone.utc)
    async with app.state.db_manager.session_factory() as s:
        s.add_all([
            PipelineTrace(
                request_id="req_alpha_1",
                scene="group",
                group_id=1001,
                stage="inbound",
                status="ok",
                latency_ms=15,
                created_at=now - timedelta(minutes=10),
            ),
            PipelineTrace(
                request_id="req_alpha_1",
                scene="group",
                group_id=1001,
                stage="gatekeeper",
                status="silent",
                latency_ms=42,
                created_at=now - timedelta(minutes=9),
            ),
            PipelineTrace(
                request_id="req_beta_2",
                scene="group",
                group_id=2002,
                stage="main_brain",
                status="error",
                latency_ms=800,
                error_type="TimeoutError",
                created_at=now - timedelta(days=5),
            ),
        ])
        await s.commit()

    res_group = await client.get("/api/dashboard/traces?group_id=1001")
    assert res_group.status_code == 200
    assert res_group.headers.get("X-Total-Count") == "2"
    assert len(res_group.json()) == 2

    res_stage = await client.get("/api/dashboard/traces?stage=main_brain&status=error")
    assert res_stage.status_code == 200
    assert len(res_stage.json()) == 1
    assert res_stage.json()[0]["request_id"] == "req_beta_2"

    res_since = await client.get("/api/dashboard/traces?since=1h")
    assert res_since.status_code == 200
    assert len(res_since.json()) == 2

    res_page = await client.get("/api/dashboard/traces?limit=10&offset=1")
    assert res_page.status_code == 200
    assert res_page.headers.get("X-Total-Count") == "3"
    assert len(res_page.json()) == 2


@pytest.mark.asyncio
async def test_memory_identities_and_episodes_search_filters(client_v21):
    client, app = client_v21
    async with app.state.db_manager.session_factory() as s:
        s.add_all([
            QQIdentity(qq_id=10086, nickname="阿明", group_cards={"101": "摸鱼明"}, known_names=["阿明", "明哥"]),
            QQIdentity(qq_id=20001, nickname="红姐", group_cards={"202": "露营红姐"}, known_names=["红姐"]),
        ])
        await s.flush()
        s.add_all([
            MemoryEpisode(scope="public_group", group_id=101, qq_id=10086, title="五排连胜", content="昨晚五排", is_archived=False),
            MemoryEpisode(scope="private_dm", group_id=None, qq_id=10086, title="私密归档", content="旧换工作焦虑", is_archived=True),
        ])
        await s.commit()

    r_q = await client.get("/api/memory/identities?q=摸鱼")
    assert r_q.status_code == 200
    assert r_q.headers.get("X-Total-Count") == "1"
    assert r_q.json()[0]["qq_id"] == 10086

    r_gid = await client.get("/api/memory/identities?group_id=202")
    assert r_gid.status_code == 200
    assert [x["qq_id"] for x in r_gid.json()] == [20001]

    r_ep_no_arch = await client.get("/api/memory/episodes?include_archived=false")
    assert r_ep_no_arch.status_code == 200
    assert r_ep_no_arch.headers.get("X-Total-Count") == "1"
    assert r_ep_no_arch.json()[0]["title"] == "五排连胜"

    r_ep_q = await client.get("/api/memory/episodes?q=焦虑&include_archived=true")
    assert r_ep_q.status_code == 200
    assert len(r_ep_q.json()) == 1
    assert r_ep_q.json()[0]["is_archived"] is True


@pytest.mark.asyncio
async def test_stickers_search_and_patch(client_v21):
    client, app = client_v21
    async with app.state.db_manager.session_factory() as s:
        s.add_all([
            StickerAsset(phash="p1", source_url="https://example.com/1.png", emotion_tags=["开心", "猫猫"], context_hint="早上打招呼", status="approved"),
            StickerAsset(phash="p2", source_url="https://example.com/2.png", emotion_tags=["无语"], context_hint="加班吐槽", status="pending"),
        ])
        await s.commit()

    r_q = await client.get("/api/stickers?q=猫猫")
    assert r_q.status_code == 200
    assert r_q.headers.get("X-Total-Count") == "1"
    sid = r_q.json()[0]["id"]

    r_patch = await client.patch(
        f"/api/stickers/{sid}",
        json={"emotion_tags": ["开心", "贴贴"], "context_hint": "早安问候"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["emotion_tags"] == ["开心", "贴贴"]
    assert r_patch.json()["context_hint"] == "早安问候"


@pytest.mark.asyncio
async def test_persona_draft_patch_and_config_delete(client_v21):
    client, _ = client_v21
    # Create inactive draft
    c_draft = await client.post(
        "/api/persona/versions",
        json={
            "version_tag": "v2.1-draft",
            "bot_name": "小呆呆",
            "aliases": ["呆呆"],
            "system_prompt": "初始草稿提示词",
            "banned_phrases": ["你好"],
            "activate": False,
        },
    )
    assert c_draft.status_code == 200
    draft_id = c_draft.json()["id"]

    # Edit draft succeeds
    p_draft = await client.patch(
        f"/api/persona/versions/{draft_id}",
        json={"system_prompt": "修订后的草稿提示词", "aliases": ["呆呆", "阿呆"]},
    )
    assert p_draft.status_code == 200
    assert p_draft.json()["system_prompt"] == "修订后的草稿提示词"
    assert p_draft.json()["aliases"] == ["呆呆", "阿呆"]

    # Active version cannot be edited in-place
    versions = (await client.get("/api/persona/versions")).json()
    active_id = next(v["id"] for v in versions if v["is_active"])
    p_active = await client.patch(f"/api/persona/versions/{active_id}", json={"system_prompt": "违规修改"})
    assert p_active.status_code == 409

    # Upsert and delete group config
    up = await client.put(
        "/api/persona/configs",
        json={"scope_type": "group", "scope_id": "123456", "config_json": {"soft_entry_threshold": 0.72}},
    )
    assert up.status_code == 200
    cfgs = (await client.get("/api/persona/configs")).json()
    cid = next(c["id"] for c in cfgs if c["scope_type"] == "group" and c["scope_id"] == "123456")

    del_res = await client.delete(f"/api/persona/configs/{cid}")
    assert del_res.status_code == 200
    cfgs_after = (await client.get("/api/persona/configs")).json()
    assert not any(c["id"] == cid for c in cfgs_after)


@pytest.mark.asyncio
async def test_alert_single_channel_test_and_summary(client_v21):
    client, app = client_v21
    sent_qqs: list[tuple[int, str]] = []

    async def _mock_qq(admin_qq: int, text: str) -> bool:
        sent_qqs.append((admin_qq, text))
        return True

    app.state.alert_service.set_qq_sender(_mock_qq)
    cr = await client.post(
        "/api/alerts/channels",
        json={"channel_type": "qq_admin", "name": "主管理员QQ", "config": {"admin_qq": 99887766}},
    )
    assert cr.status_code == 200
    ch_id = cr.json()["id"]

    chs = (await client.get("/api/alerts/channels")).json()
    assert chs[0]["config_summary"] == "QQ 99887766"

    tr = await client.post(f"/api/alerts/channels/{ch_id}/test")
    assert tr.status_code == 200
    data = tr.json()
    assert data["ok"] is True
    assert data["channel_id"] == ch_id
    assert isinstance(data["latency_ms"], int)
    assert len(sent_qqs) == 1
    assert sent_qqs[0][0] == 99887766
