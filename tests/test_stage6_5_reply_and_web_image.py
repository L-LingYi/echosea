"""Tests for Stage 6.5: reply_target_id validation, SnowLuma non-degradation, and web image search/send."""

import hashlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.web_client import LiveWebSense, download_valid_web_image
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble, PlatformCapabilities
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse

TZ_SH = timezone(timedelta(hours=8))
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"


@pytest.mark.asyncio
async def test_snowluma_reaction_message_not_found_does_not_degrade_capability() -> None:
    now = datetime(2026, 12, 17, 17, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    guard = QQGuard(clock=clock)

    async def fake_rpc(action: str, params: dict[str, Any]) -> Any:
        raise RuntimeError("OneBot RPC set_msg_emoji_like failed: {'retcode': 100, 'wording': 'message not found'}")

    adapter = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        shadow_mode=False,
        rpc_transport=fake_rpc,
    )
    assert adapter.capabilities.can_react_emoji is True
    await adapter.send_reaction("group:123", "999999", "😂")
    assert adapter.capabilities.can_react_emoji is True

    # Real unsupported API error MUST still degrade
    async def fake_unsupported(action: str, params: dict[str, Any]) -> Any:
        raise RuntimeError("OneBot RPC set_msg_emoji_like failed: unknown action")

    adapter._rpc_override = fake_unsupported
    await adapter.send_reaction("group:123", "999999", "😂")
    assert adapter.capabilities.can_react_emoji is False


@pytest.mark.asyncio
async def test_runtime_invalid_reply_target_id_falls_back_to_latest_real_inbound() -> None:
    now = datetime(2026, 12, 17, 17, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)
    buf = SensoryBuffer()

    class _GW:
        capabilities = PlatformCapabilities(can_react_emoji=True)

        def __init__(self) -> None:
            self.reactions: list[tuple[str, str, str]] = []

        async def send_bubble(self, bubble: OutgoingBubble) -> str:
            return "b-1"

        async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> None:
            self.reactions.append((channel_id, target_event_id, emoji))

    class _Router:
        async def complete(self, req: LLMRequest) -> LLMResponse:
            return LLMResponse(
                text="{}",
                parsed_json={
                    "monologue": "01发了张搞笑图，贴个笑哭",
                    "intent": "react_emoji",
                    "emoji": "😂",
                    "reply_target_id": "01",  # Invalid nickname instead of message id
                },
            )

    gw = _GW()
    router = _Router()
    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gw,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buf,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(
            router=router, storage=storage, gateway=gw, sensory_buffer=buf, clock=clock, prompts=prompts
        ),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        router=router,
        state=AgentState(global_state=GlobalState(last_updated_at=now)),
        debounce_override=0.01,
    )
    ev = UnifiedEvent(
        event_id="12345678",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        timestamp=now,
        text="看这张图笑死",
        sender=IdentitySnapshot(canonical_id="u-01", primary_alias="01", display_name="01", intimacy=0.9),
    )
    buf.push(ev)
    batch = buf.drain("group:888")
    assert batch is not None
    resolved = rt._resolve_valid_reply_target_id("group:888", batch, "01")
    assert resolved == "12345678"
    assert rt._resolve_valid_reply_target_id("group:888", batch, "bot-fake") == "12345678"
    assert rt._resolve_valid_reply_target_id("group:888", batch, "12345678") == "12345678"


def test_download_valid_web_image_filters_invalid_small_and_large() -> None:
    class _FakeResp:
        def __init__(self, status: int, ctype: str, data: bytes) -> None:
            self.status = status
            self.headers = {"Content-Type": ctype}
            self._buf = io.BytesIO(data)

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    # 1. Valid PNG (10KB)
    valid_bytes = b"\x89PNG\r\n\x1a\n" + b"x" * 10240
    with patch("urllib.request.urlopen", return_value=_FakeResp(200, "image/png", valid_bytes)):
        res = download_valid_web_image("https://example.com/ok.png")
        assert res is not None
        assert res[0] == valid_bytes
        assert res[1] == hashlib.sha256(valid_bytes).hexdigest()

    # 2. Non-image content-type
    with patch("urllib.request.urlopen", return_value=_FakeResp(200, "text/html", b"x" * 10240)):
        assert download_valid_web_image("https://example.com/page.html") is None

    # 3. Too small (<5KB)
    with patch("urllib.request.urlopen", return_value=_FakeResp(200, "image/jpeg", b"tiny")):
        assert download_valid_web_image("https://example.com/tiny.jpg") is None

    # 4. Too large (>4MB)
    with patch("urllib.request.urlopen", return_value=_FakeResp(200, "image/jpeg", b"x" * (4 * 1024 * 1024 + 50))):
        assert download_valid_web_image("https://example.com/huge.jpg") is None


def test_search_web_images_tavily_parses_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    payload = {
        "images": [
            "https://img.example.com/1.jpg",
            {"url": "https://img.example.com/2.png"},
            "https://img.example.com/1.jpg",  # duplicate
            "ftp://invalid.example.com/bad.jpg",
        ]
    }

    class _FakeResp:
        def read(self) -> bytes:
            return json.dumps(payload).encode("utf-8")

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    client = LiveWebSense()
    with patch("urllib.request.urlopen", return_value=_FakeResp()):
        urls = client.search_web_images("服务器机房", max_results=5)
    assert urls == ["https://img.example.com/1.jpg", "https://img.example.com/2.png"]


@pytest.mark.asyncio
async def test_web_image_send_subtype_0_and_anti_loop_and_dedup() -> None:
    now = datetime(2026, 12, 17, 17, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append((action, params))
        return {"message_id": 200}

    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        shadow_mode=False,
        rpc_transport=fake_rpc,
    )

    class _FakeWeb:
        def search_web_images(self, query: str, max_results: int = 5) -> list[str]:
            return [f"https://img.example.com/{query}.jpg"]

    class _FakeWS:
        _web = _FakeWeb()

    class _Router:
        async def complete(self, req: LLMRequest) -> LLMResponse:
            return LLMResponse(text="{}", parsed_json={})

    buf = SensoryBuffer()
    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=adapter,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buf,
        subconscious=SubconsciousStream(router=_Router(), storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(
            router=_Router(), storage=storage, gateway=adapter, sensory_buffer=buf, clock=clock, prompts=prompts
        ),
        feedback_observer=FeedbackObserver(router=_Router(), storage=storage, clock=clock, prompts=prompts),
        world_sense=_FakeWS(),  # type: ignore[arg-type]
        router=_Router(),
        state=AgentState(global_state=GlobalState(last_updated_at=now)),
    )

    def _fake_dl(url: str) -> tuple[bytes, str]:
        data = (url + "-" * 6000).encode("utf-8")
        return data, hashlib.sha256(data).hexdigest()

    with patch("echosea.infra.web_client.download_valid_web_image", side_effect=_fake_dl):
        assert await rt._try_send_web_image("group:1", "q1", now) is True
        # Duplicate URL/hash within 10m -> skipped
        assert await rt._try_send_web_image("group:1", "q1", now + timedelta(seconds=10)) is False
        assert await rt._try_send_web_image("group:1", "q2", now + timedelta(seconds=20)) is True
        assert await rt._try_send_web_image("group:1", "q3", now + timedelta(seconds=30)) is True
        # 4th within 5 minutes -> blocked by anti-loop guard
        assert await rt._try_send_web_image("group:1", "q4", now + timedelta(seconds=40)) is False

    assert len(calls) == 3
    for action, params in calls:
        assert action == "send_group_msg"
        assert params["message"][0]["type"] == "image"
        assert params["message"][0]["data"]["sub_type"] == 0
    day_evs = list(rt._day_events.get("group:1", ()))
    assert any("我顺手网上找了张图发出去：q1" in e.text for e in day_evs)


@pytest.mark.asyncio
async def test_send_reaction_chinese_word_and_negative_message_id() -> None:
    now = datetime(2026, 12, 17, 19, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    guard = QQGuard(clock=clock)
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append((action, params))
        return {"status": "ok"}

    adapter = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        rpc_transport=_rpc,
    )

    ok1 = await adapter.send_reaction("group:123", "-233111505", "笑死")
    assert ok1 is True
    assert calls[-1] == ("set_msg_emoji_like", {"message_id": -233111505, "emoji_id": "182"})
    assert isinstance(calls[-1][1]["message_id"], int)

    ok2 = await adapter.send_reaction("group:123", "-233111506", "[吃瓜]")
    assert ok2 is True
    assert calls[-1] == ("set_msg_emoji_like", {"message_id": -233111506, "emoji_id": "277"})

    ok3 = await adapter.send_reaction("group:123", "10086", "😅")
    assert ok3 is True
    assert calls[-1] == ("set_msg_emoji_like", {"message_id": 10086, "emoji_id": "27"})

    ok4 = await adapter.send_reaction("group:123", "10087", "76")
    assert ok4 is True
    assert calls[-1] == ("set_msg_emoji_like", {"message_id": 10087, "emoji_id": "76"})

    ok5 = await adapter.send_reaction("group:123", "10088", "[表情:流汗]")
    assert ok5 is True
    assert calls[-1] == ("set_msg_emoji_like", {"message_id": 10088, "emoji_id": "27"})

    ok_empty = await adapter.send_reaction("group:123", "10089", "   ")
    assert ok_empty is False
    assert len(calls) == 5


@pytest.mark.asyncio
async def test_send_reaction_failure_returns_false_and_runtime_no_false_success_log(caplog: pytest.LogCaptureFixture) -> None:
    now = datetime(2026, 12, 17, 19, 10, tzinfo=TZ_SH)
    clock = VirtualClock(now)

    # 1. RPC error returns False
    async def _fail_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("OneBot RPC error: retcode=100 message not found")

    adapter_err = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=_fail_rpc,
    )
    assert await adapter_err.send_reaction("group:123", "-12345", "笑死") is False
    assert adapter_err.capabilities.can_react_emoji is True

    # 2. Rate-limited guard returns False
    class _DenyGuard(QQGuard):
        async def acquire(self, action: str, target: str = "") -> bool:
            return False

    adapter_rl = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=_DenyGuard(clock=clock),
        rpc_transport=lambda a, p: None,
    )
    assert await adapter_rl.send_reaction("group:123", "-12345", "😂") is False

    # 3. Runtime checks bool return and does not fake success log/event on False
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)
    buf = SensoryBuffer()

    class _Router:
        async def complete(self, req: LLMRequest) -> LLMResponse:
            return LLMResponse(
                text="{}",
                parsed_json={
                    "monologue": "好笑，贴个表情",
                    "intent": "react_emoji",
                    "emoji": "笑死",
                },
            )

    published: list[dict[str, Any]] = []
    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=adapter_err,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buf,
        subconscious=SubconsciousStream(router=_Router(), storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(
            router=_Router(), storage=storage, gateway=adapter_err, sensory_buffer=buf, clock=clock, prompts=prompts
        ),
        feedback_observer=FeedbackObserver(router=_Router(), storage=storage, clock=clock, prompts=prompts),
        router=_Router(),
        state=AgentState(global_state=GlobalState(last_updated_at=now)),
        debounce_override=0.0,
    )
    orig_pub = rt.event_bus.publish
    rt.event_bus.publish = lambda **kw: (published.append(kw), orig_pub(**kw))  # type: ignore[assignment]

    ev = UnifiedEvent(
        event_id="-233111505",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        timestamp=now,
        text="哈哈哈笑死",
        sender=IdentitySnapshot(canonical_id="u-01", primary_alias="01", display_name="01", intimacy=0.9),
    )
    buf.push(ev)
    caplog.clear()
    with caplog.at_level("INFO"):
        res = await rt.process_channel_now("group:888")
    assert res == "react_emoji"
    assert not any("[轻互动] 频道=group:888 | 贴表情=" in rec.message for rec in caplog.records)
    assert any("[轻互动跳过]" in rec.message for rec in caplog.records)
    assert not any(p.get("kind") == "turn" and p.get("payload", {}).get("reaction") for p in published)
