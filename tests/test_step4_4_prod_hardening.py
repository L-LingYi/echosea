"""Step 4.4 tests: 1970 quote guard, surf 24h dedup, manual dream API, prompt cache order, sticker PG sync."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from echosea.app.console_api import create_console_app
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition import (
    DreamConsolidator,
    FeedbackObserver,
    IdentityResolver,
    PromptLoader,
    SensoryBuffer,
    SpeakerEngine,
    SubconsciousStream,
    WorldSenseEngine,
)
from echosea.cognition.context_formatter import format_subconscious_context
from echosea.cognition.sensory_buffer import SensoryBatch
from echosea.cognition.subconscious import SubconsciousThought
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.state import AgentState, ChannelState, GlobalState
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.sticker_repo import StickerRepo
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.mock_web import MockWebSense
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.llm import LLMRequest, LLMResponse
from echosea.ports.media import VisionResult
from echosea.ports.web import FeedItem

TZ_CN = timezone(timedelta(hours=8))


class _RecordingGateway:
    def __init__(self, *, fail_on_idx: int | None = None) -> None:
        self.bubbles: list[OutgoingBubble] = []
        self._fail_on_idx = fail_on_idx
        self._calls = 0

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        idx = self._calls
        self._calls += 1
        if self._fail_on_idx is not None and idx == self._fail_on_idx:
            raise RuntimeError("mock send_bubble network error")
        self.bubbles.append(bubble)
        return f"msg-{idx}"


class _CaptureRouter:
    def __init__(self, responses: list[LLMResponse] | None = None) -> None:
        self.requests: list[LLMRequest] = []
        self._responses = list(responses or [])

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self._responses:
            return self._responses.pop(0)
        return LLMResponse(text="好吧行", model_used="mock")


@pytest.mark.asyncio
async def test_speaker_drops_hallucinated_reply_target_and_guards_failed_send() -> None:
    clock = VirtualClock(datetime(2026, 12, 14, 14, 0, tzinfo=TZ_CN))
    buf = SensoryBuffer()
    gw = _RecordingGateway(fail_on_idx=1)
    speaker = SpeakerEngine(
        router=_CaptureRouter(),
        gateway=gw,
        storage=InMemoryStorage(),
        sensory_buffer=buf,
        clock=clock,
        prompts=PromptLoader(),
        typing_pause_fn=lambda _: _noop(),
    )
    ev = UnifiedEvent(
        event_id="987654321",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:100",
        channel_type="group",
        timestamp=clock.now(),
        text="测试一下",
    )
    buf.push(ev)
    batch = buf.drain("group:100")
    assert batch is not None
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=clock.now()))

    # Hallucinated alias "01" must NOT be passed as reply_to_event_id; 2nd bubble fails and must NOT be recorded
    thought = SubconsciousThought(monologue="回一下", urge_delta=5, intent="speak", reply_target_id="01")
    sent, _, _, _ = await speaker.deliver_text_bubbles(
        batch=batch, thought=thought, state=state, bubbles=["第一句", "第二句失败"]
    )
    assert sent == ["第一句"]
    assert len(gw.bubbles) == 1
    assert gw.bubbles[0].reply_to_event_id is None


@pytest.mark.asyncio
async def test_onebot_send_bubble_rejects_invalid_reply_ids() -> None:
    clock = VirtualClock(datetime(2026, 12, 14, 14, 0, tzinfo=TZ_CN))
    sent_payloads: list[dict[str, Any]] = []

    async def fake_rpc(action: str, params: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
        sent_payloads.append(params)
        return {"message_id": 111}

    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(policies={}, clock=clock),
        rpc_transport=fake_rpc,
    )
    adapter._capabilities.can_quote = True  # noqa: SLF001

    for bad_id in ("", "0", "01", "null", "abc", "bot-123"):
        sent_payloads.clear()
        await adapter.send_bubble(
            OutgoingBubble(channel_id="group:100", text="hi", reply_to_event_id=bad_id)
        )
        assert not any(seg.get("type") == "reply" for seg in sent_payloads[0]["message"]), bad_id

    for good_id in ("123456789", "-987654321"):
        sent_payloads.clear()
        await adapter.send_bubble(
            OutgoingBubble(channel_id="group:100", text="hi", reply_to_event_id=good_id)
        )
        reply_segs = [seg for seg in sent_payloads[0]["message"] if seg.get("type") == "reply"]
        assert len(reply_segs) == 1 and reply_segs[0]["data"]["id"] == good_id


@pytest.mark.asyncio
async def test_world_sense_dedups_before_llm_for_24h() -> None:
    clock = VirtualClock(datetime(2026, 12, 14, 15, 0, tzinfo=TZ_CN))
    seen_redis: set[str] = set()

    class _FakeRedis:
        async def is_surf_item_seen(self, k: str) -> bool:
            return k in seen_redis

        async def mark_surf_item_seen(self, k: str, *, ttl_seconds: int = 86400) -> None:
            assert ttl_seconds >= 86400
            seen_redis.add(k)

    feed_item = FeedItem(
        title="TGA 年度最佳公布，玩家吵翻了",
        url="https://example.com/tga-2026",
        source="游研社",
        summary="热议不断",
    )

    class _FixedWeb(MockWebSense):
        async def fetch_feeds(self, sources: list[str], *, limit: int = 4) -> list[FeedItem]:
            return [feed_item]

    router = _CaptureRouter(
        [
            LLMResponse(
                text='{"interesting": true, "topic": "TGA吵翻天", "subjective_take": "每年都吵"}',
                parsed_json={"interesting": True, "topic": "TGA吵翻天", "subjective_take": "每年都吵"},
                model_used="mock",
            )
        ]
    )
    ws = WorldSenseEngine(
        web=_FixedWeb(),
        router=router,
        storage=InMemoryStorage(),
        clock=clock,
        prompts=PromptLoader(),
        redis_cache=_FakeRedis(),
    )
    gs = GlobalState(energy=80.0, last_updated_at=clock.now())

    first = await ws.idle_surf(channel_id="global", global_state=gs, sources=["https://example.com"])
    assert len(first) == 1
    assert len(router.requests) == 1

    # 45 minutes later with same item -> skipped BEFORE calling LLM
    clock.advance(minutes=45)
    second = await ws.idle_surf(channel_id="global", global_state=gs, sources=["https://example.com"])
    assert len(second) == 0
    assert len(router.requests) == 1


@pytest.mark.asyncio
async def test_prompt_prefix_cache_ordering_and_static_speaker_system() -> None:
    clock = VirtualClock(datetime(2026, 12, 14, 15, 0, tzinfo=TZ_CN))
    ev = UnifiedEvent(
        event_id="1001",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:100",
        channel_type="group",
        timestamp=clock.now(),
        text="今天吃啥",
    )
    ctx = format_subconscious_context(
        now=clock.now(),
        global_state=GlobalState(energy=75.0, last_updated_at=clock.now()),
        channel_state=ChannelState(channel_id="group:100", last_updated_at=clock.now()),
        latest_events=[ev],
        recent_history=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["大白话"],
    )
    assert ctx.index("[自我称呼与底色]") < ctx.index("[当前时间与状态]") < ctx.index("[近期对话流]")

    router = _CaptureRouter([LLMResponse(text="随便吃点呗", model_used="mock")])
    buf = SensoryBuffer()
    buf.push(ev)
    batch = buf.drain("group:100")
    assert batch is not None
    speaker = SpeakerEngine(
        router=router,
        gateway=_RecordingGateway(),
        storage=InMemoryStorage(),
        sensory_buffer=buf,
        clock=clock,
        prompts=PromptLoader(),
        typing_pause_fn=lambda _: _noop(),
    )
    state = AgentState(global_state=GlobalState(energy=75.0, last_updated_at=clock.now()))
    await speaker.speak(
        batch=batch,
        thought=SubconsciousThought(monologue="随便糊弄一句", urge_delta=5, intent="speak"),
        formatted_context=ctx,
        state=state,
    )
    req = router.requests[0]
    assert "{vibe_guidance}" not in req.system_prompt
    assert req.user_prompt.index("[自我称呼与底色]") < req.user_prompt.index("[当前体感]") < req.user_prompt.index("[此刻内心独白")


@pytest.mark.asyncio
async def test_manual_dream_endpoint_and_sticker_pg_sync(tmp_path: Path) -> None:
    clock = VirtualClock(datetime(2026, 12, 14, 15, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    dream_json = {
        "episodes": [
            {"summary": "大家聊了晚饭吃火锅", "source_excerpt": "今晚吃火锅", "mood_tags": ["happy"], "importance": 0.7}
        ],
        "lingering_thoughts": [
            {"thought_text": "有点馋红油锅底了", "evidence_excerpt": "今晚吃火锅", "mood_affinity": "warm"}
        ],
    }
    router = _CaptureRouter(
        [LLMResponse(text="{}", parsed_json=dream_json, model_used="glm-5.3", finish_reason="stop")]
    )
    prompts = PromptLoader()
    buf = SensoryBuffer()
    gw = _RecordingGateway()
    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gw,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buf,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(router=router, gateway=gw, storage=storage, sensory_buffer=buf, clock=clock, prompts=prompts),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        dreamer=DreamConsolidator(router=router, storage=storage, clock=clock, prompts=prompts),
    )
    runtime._day_events["group:100"] = __import__("collections").deque(  # noqa: SLF001
        [
            UnifiedEvent(
                event_id="1001",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="group:100",
                channel_type="group",
                timestamp=clock.now(),
                text="今晚吃火锅",
            )
        ]
    )

    app = create_console_app(runtime, ui_token="tok-dream")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.post("/api/runtime/dream")
        assert unauth.status_code == 401
        resp = await client.post("/api/runtime/dream", headers={"Authorization": "Bearer tok-dream"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["episodes_added"] == 1
        assert data["thoughts_added"] == 1
        assert data["memes_added"] == 0
        assert "duration_ms" in data

    # StickerRepo syncs to storage and reloads
    saved_rows: dict[str, dict[str, Any]] = {}

    class _FakeStickerStorage:
        async def upsert_sticker(self, entry: Any) -> None:
            saved_rows[entry.sticker_id] = entry.model_dump()

        async def list_stickers_db(self) -> list[dict[str, Any]]:
            return list(saved_rows.values())

        async def delete_sticker_db(self, sticker_id: str) -> None:
            saved_rows.pop(sticker_id, None)

    class _FakeVision:
        async def analyze_image(self, image_bytes: bytes, *, for_sticker: bool = False) -> VisionResult:
            return VisionResult(is_sticker=True, description="笑哭猫", emotion_tags=["笑死"], vibe_note="笑死")

    s_store = _FakeStickerStorage()
    repo1 = StickerRepo(
        storage_dir=tmp_path / "stickers",
        vision=_FakeVision(),
        guard=QQGuard(policies={}, clock=clock),
        clock=clock,
        storage=s_store,
    )
    entry = await repo1.ingest_sticker(b"fake-image-bytes-123", ext="png")
    assert entry is not None
    assert entry.sticker_id in saved_rows

    repo2 = StickerRepo(
        storage_dir=tmp_path / "stickers",
        vision=_FakeVision(),
        guard=QQGuard(policies={}, clock=clock),
        clock=clock,
        storage=s_store,
    )
    restored = await repo2.load_from_storage()
    assert restored == 1
    assert repo2.count() == 1


async def _noop() -> None:
    return None
