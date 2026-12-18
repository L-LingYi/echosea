"""Step 3.1 verification: Console API, auth, SSE turn_id feedback re-attachment, sticker pin lock, and CRUD."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from echosea.app.console_api import ConsoleServer, create_console_app
from echosea.app.event_bus import EventBus
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import (
    CorePersonaProposal,
    DynamicMeme,
    EpisodicMemory,
    IdentityProfile,
    LingeringThought,
    MemeKind,
    WorldContextItem,
)
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.adapters.sticker_repo import StickerRepo
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import LLMRequest, LLMResponse
from echosea.ports.media import VisionResult
from echosea.ports.web import FeedItem, WebSearchItem, WebSummary

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"
TEST_TOKEN = "es3-test-secret-token-2026"


class _StubRouter:
    async def complete(self, request: LLMRequest) -> LLMResponse:
        if request.channel.value == "main":
            return LLMResponse(text="咋又摸鱼呢\n[SPLIT]\n今天吃啥了", model_used="stub")
        if "curiosity_query" in request.system_prompt:
            data = {
                "monologue": "阿远又来水群了，回他两句",
                "intent": "speak",
                "reason": "熟人搭话",
                "mood_delta": 0.1,
                "urge_delta": 10.0,
                "curiosity_query": "",
                "voice_accent": False,
            }
            return LLMResponse(text=json.dumps(data, ensure_ascii=False), parsed_json=data, model_used="stub")
        if "delta_battery" in request.system_prompt or "lesson_note" in request.system_prompt:
            data = {
                "outcome": "warm",
                "delta_battery": 4.5,
                "lesson_note": "接茬很自然",
            }
            return LLMResponse(text=json.dumps(data, ensure_ascii=False), parsed_json=data, model_used="stub")
        data = {
            "interesting": True,
            "topic": "开源新模型发布",
            "subjective_take": "感觉本地跑起来会很香",
            "related_aliases": ["阿远"],
        }
        return LLMResponse(text=json.dumps(data, ensure_ascii=False), parsed_json=data, model_used="stub")


class _StubWeb:
    async def search(self, query: str, *, limit: int = 3) -> list[WebSearchItem]:
        return []

    async def fetch_feeds(self, sources: list[str], *, limit: int = 5) -> list[FeedItem]:
        return [
            FeedItem(
                title="开源小模型实测",
                url="https://example.com/news/1",
                summary="速度翻倍显存减半",
                source=sources[0] if sources else "tech",
            )
        ]

    async def fetch_summary(self, url: str) -> WebSummary | None:
        return None


class _StubVision:
    async def analyze_image(self, image_bytes: bytes, *, for_sticker: bool = False) -> VisionResult:
        return VisionResult(
            description="一只翻白眼的猫",
            is_sticker=True,
            emotion_tags=["无语", "猫猫"],
            vibe_note="经典翻白眼",
        )


def _build_runtime(tmp_path: Path, *, sticker_max_items: int = 10) -> tuple[EchoSeaRuntime, VirtualClock, InMemoryStorage]:
    clock = VirtualClock(datetime(2026, 5, 10, 20, 0, tzinfo=timezone.utc))
    storage = InMemoryStorage()
    guard = QQGuard.from_config({"enabled": True, "jitter_seconds": [0.0, 0.0]}, clock=clock)

    async def _fake_rpc(_action: str, _params: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok", "data": {"message_id": 1001}}

    gateway = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        shadow_mode=False,
        qzone_enabled=False,
        rpc_transport=_fake_rpc,
    )
    router = _StubRouter()
    prompts = PromptLoader(PROMPTS_DIR)
    world_sense = WorldSenseEngine(web=_StubWeb(), router=router, storage=storage, clock=clock, prompts=prompts)
    buffer = SensoryBuffer()
    subconscious = SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts, world_sense=world_sense)
    speaker = SpeakerEngine(router=router, gateway=gateway, storage=storage, sensory_buffer=buffer, clock=clock, prompts=prompts)
    feedback = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
    sticker_repo = StickerRepo(
        storage_dir=tmp_path / "stickers",
        vision=_StubVision(),
        guard=guard,
        clock=clock,
        max_items=sticker_max_items,
    )
    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=subconscious,
        speaker=speaker,
        feedback_observer=feedback,
        world_sense=world_sense,
        sticker_repo=sticker_repo,
        guard=guard,
        event_bus=EventBus(),
        feedback_delay_seconds=0.02,
        surf_feeds={"tech": "https://example.com/rss"},
        debounce_override=0.0,
    )
    return runtime, clock, storage


def test_health_unauthenticated_and_auth_enforcement(tmp_path: Path) -> None:
    runtime, _, _ = _build_runtime(tmp_path)

    # 1. Fail-closed when ECHOSEA_UI_TOKEN is unset
    app_no_token = create_console_app(runtime, ui_token="")
    client_no_token = TestClient(app_no_token)
    assert client_no_token.get("/health").status_code == 200
    assert client_no_token.get("/healthz").status_code == 200
    assert client_no_token.get("/api/runtime").status_code == 503

    # 2. Enforced when token is configured
    app = create_console_app(runtime, ui_token=TEST_TOKEN)
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/api/auth/verify").status_code == 401
    assert client.get("/api/auth/verify", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/auth/verify", headers={"Authorization": f"Bearer {TEST_TOKEN}"}).status_code == 200
    assert client.get(f"/api/auth/verify?token={TEST_TOKEN}").status_code == 200


@pytest.mark.asyncio
async def test_sse_stream_and_turn_id_feedback_reattachment(tmp_path: Path) -> None:
    runtime, clock, _ = _build_runtime(tmp_path)
    ev = UnifiedEvent(
        event_id="m-1",
        platform="snowluma",
        channel_id="group:999",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆晚上好呀",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "10001", "display_name": "阿远"},
    )
    await runtime.on_event(ev)
    # Wait for debounced speak turn + 20ms delayed feedback observer
    for _ in range(30):
        if any(e.kind == 'feedback' for e in runtime.event_bus.history()):
            break
        await asyncio.sleep(0.05)

    history = runtime.event_bus.history()
    turn_events = [e for e in history if e.kind == "turn"]
    fb_events = [e for e in history if e.kind == "feedback"]
    assert len(turn_events) == 1
    assert len(fb_events) == 1
    assert turn_events[0].turn_id is not None
    assert turn_events[0].turn_id == fb_events[0].turn_id
    # Buffered turn card must already have feedback attached in-place!
    assert turn_events[0].payload["feedback"]["outcome"] == "warm"
    assert turn_events[0].payload["bubbles"] == ["咋又摸鱼呢", "今天吃啥了"]

    # Verify SSE replay formatting & Last-Event-ID incremental replay
    app = create_console_app(runtime, ui_token=TEST_TOKEN)
    client = TestClient(app)
    resp = client.get(f"/api/stream?token={TEST_TOKEN}&replay_only=1")
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    body = resp.text
    assert "event: turn" in body
    assert "event: feedback" in body
    assert turn_events[0].turn_id in body

    # Incremental replay after first event only emits feedback event
    resp_inc = client.get(
        f"/api/stream?token={TEST_TOKEN}&replay_only=1",
        headers={"Last-Event-ID": turn_events[0].event_id},
    )
    assert "event: turn" not in resp_inc.text
    assert "event: feedback" in resp_inc.text

    await runtime.stop()


def test_runtime_controls_and_manual_surf(tmp_path: Path) -> None:
    runtime, _, _ = _build_runtime(tmp_path)
    app = create_console_app(runtime, ui_token=TEST_TOKEN)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    r0 = client.get("/api/runtime", headers=headers)
    assert r0.status_code == 200
    d0 = r0.json()
    assert d0["shadow_mode"] is False
    assert d0["qq_guard_enabled"] is True
    assert d0["qzone_enabled"] is False
    assert d0["circadian"]["is_awake"] is True

    # Hot-toggle all three switches
    r1 = client.patch(
        "/api/runtime",
        headers=headers,
        json={"shadow_mode": True, "qq_guard_enabled": False, "qzone_enabled": True},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["shadow_mode"] is True
    assert d1["qq_guard_enabled"] is False
    assert d1["qzone_enabled"] is True
    assert runtime._gateway.shadow_mode is True  # noqa: SLF001
    assert runtime._guard.enabled is False  # noqa: SLF001

    # Trigger manual surf
    rs = client.post("/api/runtime/surf", headers=headers, json={"channel_id": "group:999"})
    assert rs.status_code == 200
    assert rs.json()["count"] == 1
    assert rs.json()["items"][0]["topic"] == "开源新模型发布"


@pytest.mark.asyncio
async def test_identities_memories_proposals_memes_world_endpoints(tmp_path: Path) -> None:
    runtime, clock, storage = _build_runtime(tmp_path)
    now = clock.now()

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="user-ayuan",
            primary_alias="阿远",
            nicknames=["远哥"],
            platform_bindings={"snowluma:10001": "阿远"},
            intimacy=0.7,
            interaction_style="爱开玩笑",
            profile_summary="总熬夜打代码",
            updated_at=now,
        )
    )
    await storage.add_episodic_memory(
        EpisodicMemory(
            memory_id="ep-1",
            channel_id="group:999",
            source_label="摸鱼群",
            summary="阿远说周末要去露营",
            source_excerpt="阿远: 这周六准备去山里搭帐篷",
            mood_tags=["期待"],
            participant_ids=["user-ayuan"],
            created_at=now,
        )
    )
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="prop-1",
            proposed_change="深夜更偏好短句轻吐槽",
            rationale="最近深夜长句容易冷场",
            source_excerpt="连续三次深夜发超过40字没人接",
            created_at=now,
        )
    )
    await storage.add_core_proposal(
        CorePersonaProposal(
            proposal_id="prop-2",
            proposed_change="少用感叹号",
            rationale="语气偏亢奋",
            created_at=now + timedelta(seconds=1),
        )
    )
    await storage.upsert_meme(
        DynamicMeme(
            meme_id="meme-1",
            scope_channel_id="group:999",
            kind=MemeKind.MEME,
            phrase="草生",
            meaning_and_vibe="好笑",
            vitality=72.0,
            last_triggered_at=now,
            created_at=now,
        )
    )
    await storage.add_world_context(
        WorldContextItem(
            item_id="w-1",
            topic="新显卡价格跳水",
            subjective_take="再等等说不定更便宜",
            created_at=now,
            expires_at=now + timedelta(hours=12),
        )
    )
    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="th-1",
            channel_id="group:999",
            thought_text="明天问问阿远露营下雨没",
            evidence_excerpt="周六去山里搭帐篷",
            created_at=now,
            expires_at=now + timedelta(hours=24),
        )
    )

    app = create_console_app(runtime, ui_token=TEST_TOKEN)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    # Identities list & patch
    ids = client.get("/api/identities", headers=headers).json()["items"]
    assert len(ids) == 1 and ids[0]["canonical_id"] == "user-ayuan"
    patched = client.patch(
        "/api/identities/user-ayuan",
        headers=headers,
        json={"nicknames": ["远哥", "老远"], "intimacy": 0.85, "profile_summary": "喜欢露营和写代码"},
    )
    assert patched.status_code == 200
    assert patched.json()["intimacy"] == 0.85
    assert "老远" in patched.json()["nicknames"]

    # Identity cross-channel memories & delete
    mems = client.get("/api/identities/user-ayuan/memories", headers=headers).json()["items"]
    assert len(mems) == 1
    assert mems[0]["source_label"] == "摸鱼群"
    assert client.delete("/api/memories/ep-1", headers=headers).status_code == 200
    assert client.delete("/api/memories/ep-1", headers=headers).status_code == 404

    # Proposals approve (with edited_change) & reject
    props = client.get("/api/proposals?status=pending", headers=headers).json()["items"]
    assert len(props) == 2
    dec1 = client.post(
        "/api/proposals/prop-1/decide",
        headers=headers,
        json={"decision": "approve", "edited_change": "深夜尽量用15字以内短句"},
    )
    assert dec1.status_code == 200
    assert dec1.json()["status"] == "approved"
    assert dec1.json()["proposed_change"] == "深夜尽量用15字以内短句"

    dec2 = client.post("/api/proposals/prop-2/decide", headers=headers, json={"decision": "reject"})
    assert dec2.status_code == 200
    assert dec2.json()["status"] == "rejected"
    assert len(client.get("/api/proposals?status=pending", headers=headers).json()["items"]) == 0

    # Memes list & delete
    assert len(client.get("/api/memes", headers=headers).json()["items"]) == 1
    assert client.delete("/api/memes/meme-1", headers=headers).status_code == 200
    assert len(client.get("/api/memes", headers=headers).json()["items"]) == 0

    # World & lingering thoughts
    world = client.get("/api/world", headers=headers).json()
    assert len(world["world_items"]) == 1
    assert len(world["lingering_thoughts"]) == 1


@pytest.mark.asyncio
async def test_sticker_pinned_eviction_protection_image_and_disk_delete(tmp_path: Path) -> None:
    runtime, _, _ = _build_runtime(tmp_path, sticker_max_items=2)
    assert runtime.sticker_repo is not None
    img1 = b"\x89PNG\r\n\x1a\nSTICKER_ONE"
    img2 = b"\x89PNG\r\n\x1a\nSTICKER_TWO"
    img3 = b"\x89PNG\r\n\x1a\nSTICKER_THREE"

    s1 = await runtime.sticker_repo.ingest_sticker(img1, ext="png")
    s2 = await runtime.sticker_repo.ingest_sticker(img2, ext="png")
    assert s1 is not None and s2 is not None
    # Make s1 lower vitality than s2, then PIN s1 via API
    s1.vitality = 5.0
    s2.vitality = 80.0

    app = create_console_app(runtime, ui_token=TEST_TOKEN)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    p1 = client.patch(
        f"/api/stickers/{s1.sticker_id}",
        headers=headers,
        json={"pinned": True, "vibe_note": "镇群之宝", "emotion_tags": ["无语", "镇群"]},
    )
    assert p1.status_code == 200
    assert p1.json()["pinned"] is True

    # Ingest 3rd sticker -> s2 (unpinned, higher vitality) MUST be evicted instead of pinned s1!
    s3 = await runtime.sticker_repo.ingest_sticker(img3, ext="png")
    assert s3 is not None
    assert runtime.sticker_repo.get_by_id(s1.sticker_id) is not None
    assert runtime.sticker_repo.get_by_id(s2.sticker_id) is None

    # Preview image via query token
    img_resp = client.get(f"/api/stickers/{s1.sticker_id}/image?token={TEST_TOKEN}")
    assert img_resp.status_code == 200
    assert img_resp.content == img1

    # Delete sticker removes both repo entry AND disk file
    local_file = Path(s1.local_path)
    assert local_file.exists()
    del_resp = client.delete(f"/api/stickers/{s1.sticker_id}", headers=headers)
    assert del_resp.status_code == 200
    assert not local_file.exists()
    assert runtime.sticker_repo.get_by_id(s1.sticker_id) is None


@pytest.mark.asyncio
async def test_console_server_live_socket_and_spa_fallback(tmp_path: Path) -> None:
    runtime, _, _ = _build_runtime(tmp_path)
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html><body>EchoSea Console</body></html>", encoding="utf-8")

    app = create_console_app(runtime, ui_token=TEST_TOKEN, static_dir=dist_dir)
    client = TestClient(app)
    assert "EchoSea Console" in client.get("/").text
    assert "EchoSea Console" in client.get("/identities").text
    assert client.get("/api/does-not-exist").status_code == 404

    server = ConsoleServer(runtime=runtime, host="127.0.0.1", port=0, ui_token=TEST_TOKEN, static_dir=dist_dir)
    await server.start()
    try:
        assert server.bound_port > 0
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_sse_survives_keepalive_timeout_and_delivers_subsequent_events(tmp_path: Path) -> None:
    """SSE connection must remain open after keepalive timeout and deliver subsequent events."""
    import httpx

    runtime, clock, _ = _build_runtime(tmp_path)
    server = ConsoleServer(
        runtime=runtime,
        host="127.0.0.1",
        port=0,
        ui_token=TEST_TOKEN,
        sse_keepalive_seconds=0.05,
    )
    await server.start()
    try:
        url = f"http://127.0.0.1:{server.bound_port}/api/stream?token={TEST_TOKEN}"
        got_keepalive = False
        got_post_keepalive_event = False

        async with httpx.AsyncClient(timeout=5.0) as client:
            async with client.stream("GET", url) as resp:
                assert resp.status_code == 200
                line_iter = resp.aiter_lines()

                # 1. Wait until keepalive comment arrives after > sse_keepalive_seconds of silence
                async for line in line_iter:
                    if line.startswith(": keepalive"):
                        got_keepalive = True
                        break
                assert got_keepalive is True

                # 2. Publish a brand new event AFTER keepalive -> MUST arrive on the SAME connection
                runtime.event_bus.publish(
                    kind="turn",
                    channel_id="group:999",
                    turn_id="turn-after-keepalive",
                    payload={"monologue": "心跳之后依然在线", "intent": "silent", "bubbles": []},
                    timestamp=clock.now(),
                )

                async for line in line_iter:
                    if "turn-after-keepalive" in line:
                        got_post_keepalive_event = True
                        break
                assert got_post_keepalive_event is True
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_runtime_cognitive_error_publishes_sse_error_event(tmp_path: Path) -> None:
    """Model failure (e.g. 401 key expired) must emit a sanitized error event to SSE."""

    class _FailingRouter:
        async def complete(self, _request: LLMRequest) -> LLMResponse:
            raise RuntimeError("HTTP Error 401: Unauthorized Bearer oc_sk_secret_value_123")

    clock = VirtualClock(datetime(2026, 5, 10, 20, 0, tzinfo=timezone.utc))
    storage = InMemoryStorage()
    guard = QQGuard.from_config({"enabled": True, "jitter_seconds": [0.0, 0.0]}, clock=clock)

    async def _fake_rpc(_action: str, _params: dict[str, Any]) -> dict[str, Any]:
        return {"message_id": 1}

    gateway = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        rpc_transport=_fake_rpc,
    )
    failing_router = _FailingRouter()
    prompts = PromptLoader(PROMPTS_DIR)
    buffer = SensoryBuffer()
    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=SubconsciousStream(router=failing_router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(router=failing_router, gateway=gateway, storage=storage, sensory_buffer=buffer, clock=clock, prompts=prompts),
        feedback_observer=FeedbackObserver(router=failing_router, storage=storage, clock=clock, prompts=prompts),
        guard=guard,
        event_bus=EventBus(),
        debounce_override=0.0,
    )
    ev = UnifiedEvent(
        event_id="m-err-1",
        platform="snowluma",
        channel_id="group:999",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆在吗",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "10001", "display_name": "阿远"},
    )
    buffer.push(ev)
    outcome = await runtime.process_channel_now("group:999")
    assert outcome == "error"

    err_events = [e for e in runtime.event_bus.history() if e.kind == "error"]
    assert len(err_events) == 1
    assert err_events[0].channel_id == "group:999"
    assert err_events[0].payload["status_code"] == 401
    assert err_events[0].payload["stage"] == "subconscious"
    assert "oc_sk_secret" not in err_events[0].payload["message"]
    assert "[REDACTED]" in err_events[0].payload["message"]

    app = create_console_app(runtime, ui_token=TEST_TOKEN)
    client = TestClient(app)
    resp = client.get(f"/api/stream?token={TEST_TOKEN}&replay_only=1")
    assert "event: error" in resp.text


@pytest.mark.asyncio
async def test_daily_token_usage_tracking_redis_persistence_and_date_reset(tmp_path: Path) -> None:
    """Per-brain daily token usage persists via Redis, streams via state SSE, and resets next day."""
    saved_store: dict[str, dict[str, Any]] = {}

    class _FakeRedis:
        async def save_daily_token_usage(self, date_key: str, data: dict[str, Any]) -> None:
            saved_store[date_key] = data

        async def load_daily_token_usage(self, date_key: str) -> dict[str, Any] | None:
            return saved_store.get(date_key)

    runtime, clock, _ = _build_runtime(tmp_path)
    runtime._redis_cache = _FakeRedis()  # noqa: SLF001

    runtime.record_token_usage("subconscious", prompt_tokens=120, completion_tokens=30, cached_tokens=40)
    runtime.record_token_usage("main", prompt_tokens=400, completion_tokens=80, cached_tokens=100)
    await asyncio.sleep(0.02)

    snap = runtime.runtime_status()["token_usage"]
    assert snap["date"] == "2026-05-10"
    assert snap["total"]["prompt_tokens"] == 520
    assert snap["total"]["completion_tokens"] == 110
    assert snap["total"]["cached_tokens"] == 140
    assert snap["total"]["total_tokens"] == 630
    assert snap["total"]["requests"] == 2
    assert snap["by_brain"]["subconscious"]["requests"] == 1
    assert snap["by_brain"]["main"]["total_tokens"] == 480
    assert "2026-05-10" in saved_store

    # Verify SSE state event broadcast token_usage
    state_events = [e for e in runtime.event_bus.history() if e.kind == "state" and "token_usage" in e.payload]
    assert len(state_events) >= 2

    # Verify fresh runtime restores today's usage from Redis
    runtime2, _, _ = _build_runtime(tmp_path)
    runtime2._redis_cache = _FakeRedis()  # noqa: SLF001
    await runtime2._load_daily_tokens()  # noqa: SLF001
    assert runtime2.token_usage_snapshot()["total"]["total_tokens"] == 630

    # Advance to next calendar day -> counters reset cleanly
    clock.advance(days=1)
    next_snap = runtime.token_usage_snapshot()
    assert next_snap["date"] == "2026-05-11"
    assert next_snap["total"]["total_tokens"] == 0
    assert next_snap["total"]["requests"] == 0


@pytest.mark.asyncio
async def test_channel_display_names_for_groups_and_dms(tmp_path: Path) -> None:
    """Group names come from SnowLuma RPC, DM names prefer identity primary_alias then nickname/stranger."""
    clock = VirtualClock(datetime(2026, 5, 10, 20, 0, tzinfo=timezone.utc))
    storage = InMemoryStorage()
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="user-lingyi",
            primary_alias="灵弈",
            platform_bindings={"snowluma:100000001": "灵丶弈"},
            intimacy=0.9,
            updated_at=clock.now(),
        )
    )
    guard = QQGuard.from_config({"enabled": True, "jitter_seconds": [0.0, 0.0]}, clock=clock)

    async def _fake_rpc(action: str, params: dict[str, Any]) -> Any:
        if action == "get_group_list":
            return [{"group_id": 88888, "group_name": "City of the sky"}]
        if action == "get_group_info":
            return {"group_id": params["group_id"], "group_name": "测试交流群"}
        if action == "get_stranger_info":
            return {"user_id": params["user_id"], "nickname": "路人小张"}
        return {"message_id": 1001}

    gateway = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        rpc_transport=_fake_rpc,
    )
    router = _StubRouter()
    prompts = PromptLoader(PROMPTS_DIR)
    buffer = SensoryBuffer()
    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(router=router, gateway=gateway, storage=storage, sensory_buffer=buffer, clock=clock, prompts=prompts),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        guard=guard,
        event_bus=EventBus(),
        debounce_override=0.0,
    )

    await runtime._preload_channel_names()  # noqa: SLF001
    assert runtime.get_channel_name("group:88888") == "City of the sky"
    assert runtime.get_channel_name("dm:100000001") == "灵弈"

    # Unseen group resolves lazily via get_group_info
    assert await runtime.resolve_channel_name("group:77777") == "测试交流群"
    # Unknown DM falls back to get_stranger_info
    assert await runtime.resolve_channel_name("dm:30003") == "路人小张"

    # Inbound event in group:88888 attaches channel_name to SSE turn & /api/runtime
    ev = UnifiedEvent(
        event_id="m-name-1",
        platform="snowluma",
        channel_id="group:88888",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆看群名",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "100000001", "display_name": "灵丶弈"},
    )
    await runtime.on_event(ev)
    for _ in range(25):
        if any(e.kind == "turn" for e in runtime.event_bus.history()):
            break
        await asyncio.sleep(0.04)

    turn_ev = next(e for e in runtime.event_bus.history() if e.kind == "turn")
    assert turn_ev.channel_id == "group:88888"
    assert turn_ev.channel_name == "City of the sky"

    status = runtime.runtime_status()
    assert status["channels"]["group:88888"]["channel_name"] == "City of the sky"
    assert status["active_channels"]["group:88888"]["display_name"] == "City of the sky"
    await runtime.stop()


@pytest.mark.asyncio
async def test_sse_receives_turn_published_during_replay(tmp_path: Path) -> None:
    from starlette.requests import Request

    runtime, _, _ = _build_runtime(tmp_path)
    bus = runtime.event_bus
    bus.publish(kind="turn", payload={"monologue": "initial"})
    app = create_console_app(runtime, ui_token=TEST_TOKEN, sse_keepalive_seconds=0.1)
    route = next(route for route in app.routes if route.path == "/api/stream")

    async def receive():
        return {"type": "http.request", "body": b""}

    request = Request({
        "type": "http", "headers": [], "query_string": f"token={TEST_TOKEN}".encode(),
    }, receive)
    response = await route.endpoint(request)
    stream = response.body_iterator
    try:
        assert "initial" in await anext(stream)
        bus.publish(kind="turn", payload={"monologue": "during replay"})
        assert "during replay" in await anext(stream)
    finally:
        await stream.aclose()
    assert bus.subscriber_count == 0
