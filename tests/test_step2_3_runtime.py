"""Integration tests for Step 2.3: EchoSeaRuntime wiring, Step 2.2 action dispatch, and /health."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.config import RuntimeConfig
from echosea.app.health import HealthServer
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, IdentityProfile
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.adapters.sticker_repo import StickerRepo
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse
from echosea.ports.media import TTSResult, VisionResult

TZ_CN = timezone(timedelta(hours=8))


async def _noop_sleep(_sec: float) -> None:
    return None


async def _noop_pause(_bubble: str) -> None:
    return None


class _ScriptedRouter:
    """Deterministic BrainRouter returning scripted subconscious, speaker, and feedback JSON."""

    def __init__(self, sub_queue: list[dict[str, Any]]) -> None:
        self._sub_queue = list(sub_queue)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        if request.channel == BrainChannel.SUBCONSCIOUS:
            if "随后 3~5 分钟" in request.user_prompt:
                data = {"outcome": FeedbackOutcome.WARM.value, "lesson_note": "接得自然"}
            else:
                data = self._sub_queue.pop(0) if self._sub_queue else {"monologue": "嗯", "intent": "silent"}
            return LLMResponse(text=json.dumps(data, ensure_ascii=False), parsed_json=data)
        # MAIN speaker channel
        data = {"bubbles": ["来啦来啦", "刚看到你消息"], "used_meme_ids": []}
        return LLMResponse(text=json.dumps(data, ensure_ascii=False), parsed_json=data)


class _StubVision:
    async def analyze_image(self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False) -> VisionResult:
        return VisionResult(description="笑哭猫", emotion_tags=["笑死", "吐槽"], vibe_note="乐子人", is_sticker=True)


class _StubTTS:
    def __init__(self) -> None:
        self.total_chars = 0

    async def synthesize(self, text: str) -> TTSResult:
        self.total_chars += len(text)
        return TTSResult(audio_bytes=b"FAKE_MP3_BYTES", char_count=len(text), segments=1)


@pytest.mark.asyncio
async def test_runtime_wires_poke_friend_sticker_reaction_speak_voice_and_feedback(tmp_path: Path) -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-01",
            primary_alias="01",
            nicknames=["灵弈"],
            platform_bindings={"snowluma:10001": "01"},
            intimacy=0.95,
            updated_at=clock.now(),
        )
    )

    rpc_calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        rpc_calls.append((action, params))
        return {"message_id": 900 + len(rpc_calls)}

    guard = QQGuard(clock=clock, sleep_fn=_noop_sleep)
    adapter = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        shadow_mode=False,
        qzone_enabled=False,
        rpc_transport=fake_rpc,
    )
    adapter.ws_connected = True

    router = _ScriptedRouter(
        [
            {"monologue": "敢戳我，戳回去", "intent": "poke_back", "reason": "被熟人戳了"},
            {"monologue": "哈哈甩张图", "intent": "send_sticker", "sticker_tag": "笑死", "reason": "懒得打字"},
            {"monologue": "点个赞就行", "intent": "react_emoji", "emoji": "128", "reason": "轻互动"},
            {
                "monologue": "01叫我发语音",
                "intent": "speak",
                "reply_target_id": "msg-4",
                "voice_accent": True,
                "reason": "熟人直球",
            },
        ]
    )

    prompts = PromptLoader()
    buffer = SensoryBuffer()
    sticker_repo = StickerRepo(
        storage_dir=tmp_path / "stickers",
        vision=_StubVision(),
        guard=guard,
        clock=clock,
    )
    tts = _StubTTS()

    async def fake_fetch(_url: str) -> bytes:
        return b"FAKE_STICKER_IMG_BYTES"

    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=adapter,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(
            router=router,
            gateway=adapter,
            storage=storage,
            sensory_buffer=buffer,
            clock=clock,
            prompts=prompts,
            typing_pause_fn=_noop_pause,
        ),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        sticker_repo=sticker_repo,
        tts=tts,
        feedback_delay_seconds=0.01,
        debounce_override=0.01,
        image_fetcher=fake_fetch,
    )
    await runtime.start()

    try:
        # 1) Friend Request: known acquaintance (mentions 01) -> approved; stranger -> ignored
        await runtime.on_event(
            UnifiedEvent(
                event_id="fr-1",
                event_type=EventType.FRIEND_REQUEST,
                platform="snowluma",
                channel_id="dm:20001",
                channel_type="dm",
                timestamp=clock.now(),
                text="我是灵弈的小号",
                raw_meta={"platform_user_id": "20001", "flag": "flag-ok"},
            )
        )
        await runtime.on_event(
            UnifiedEvent(
                event_id="fr-2",
                event_type=EventType.FRIEND_REQUEST,
                platform="snowluma",
                channel_id="dm:20002",
                channel_type="dm",
                timestamp=clock.now(),
                text="加个好友推广",
                raw_meta={"platform_user_id": "20002", "flag": "flag-spam"},
            )
        )
        friend_rpcs = [p for a, p in rpc_calls if a == "set_friend_add_request"]
        assert len(friend_rpcs) == 1 and friend_rpcs[0]["flag"] == "flag-ok" and friend_rpcs[0]["approve"] is True

        # 2) POKE -> poke_back -> group_poke RPC
        await runtime.on_event(
            UnifiedEvent(
                event_id="poke-1",
                event_type=EventType.POKE,
                platform="snowluma",
                channel_id="group:888",
                channel_type="group",
                timestamp=clock.now(),
                text="戳了戳小呆呆",
                raw_meta={"platform_user_id": "10001", "display_name": "01"},
            )
        )
        await asyncio.sleep(0.05)
        assert any(a == "group_poke" and p["user_id"] == 10001 for a, p in rpc_calls)

        # 3) Group image -> async StickerRepo steal, then send_sticker intent dispatches image
        await runtime.on_event(
            UnifiedEvent(
                event_id="msg-2",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="group:888",
                channel_type="group",
                timestamp=clock.now(),
                text="看这个表情包",
                attachments=[{"type": "image", "url": "https://img.example/cat.jpg"}],
                raw_meta={"platform_user_id": "10001", "display_name": "01"},
            )
        )
        await asyncio.sleep(0.06)
        assert sticker_repo.count() == 1
        assert any(
            a == "send_group_msg" and p["message"][0]["type"] == "image"
            for a, p in rpc_calls
        )

        # 4) react_emoji -> set_msg_emoji_like RPC
        await runtime.on_event(
            UnifiedEvent(
                event_id="303",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="group:888",
                channel_type="group",
                timestamp=clock.now(),
                text="哈哈不错",
                raw_meta={"platform_user_id": "10001", "display_name": "01"},
            )
        )
        await asyncio.sleep(0.05)
        assert any(a == "set_msg_emoji_like" and p["message_id"] == 303 for a, p in rpc_calls)

        # 5) speak with native reply quote + voice_accent + delayed FeedbackObserver
        await runtime.on_event(
            UnifiedEvent(
                event_id="msg-4",
                event_type=EventType.MENTION,
                platform="snowluma",
                channel_id="group:888",
                channel_type="group",
                timestamp=clock.now(),
                text="小呆呆说句话听听",
                raw_meta={"platform_user_id": "10001", "display_name": "01"},
            )
        )
        await asyncio.sleep(0.08)

        # Native quote on first bubble
        assert any(
            a == "send_group_msg"
            and len(p["message"]) >= 2
            and p["message"][0]["type"] == "reply"
            and p["message"][0]["data"]["id"] == "msg-4"
            for a, p in rpc_calls
        )
        # Accent voice sent via record segment
        assert any(
            a == "send_group_msg" and p["message"][0]["type"] == "record"
            for a, p in rpc_calls
        )
        assert tts.total_chars > 0

        # Delayed FeedbackObserver ran and recorded WARM highlight
        highlights = await storage.list_warm_highlights("group:888", limit=5)
        assert len(highlights) == 1 and highlights[0].outcome == FeedbackOutcome.WARM

        # 6) HealthServer HTTP /health integration check
        health = HealthServer(host="127.0.0.1", port=0, snapshot_fn=runtime.health_snapshot)
        await health.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", health.bound_port)
            writer.write(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            await writer.drain()
            raw_resp = await reader.read()
            writer.close()
            await writer.wait_closed()

            header_bytes, body_bytes = raw_resp.split(b"\r\n\r\n", 1)
            assert b"200 OK" in header_bytes
            snap = json.loads(body_bytes.decode("utf-8"))
            assert snap["status"] == "ok"
            assert snap["ws_connected"] is True
            assert snap["sticker_count"] == 1
            assert snap["tts_chars"] > 0
            assert "group:888" in snap["active_channels"]
        finally:
            await health.stop()
    finally:
        await runtime.stop()


def test_runtime_config_loads_qq_guard_from_models_yaml() -> None:
    cfg = RuntimeConfig.load()
    assert cfg.qq_guard_cfg.get("enabled") is True
    assert "poke" in (cfg.qq_guard_cfg.get("policies") or {})
    assert cfg.shadow_mode is False
    assert cfg.qzone_enabled is False
