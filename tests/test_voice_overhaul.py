"""Unit tests for seed-icl-2.0 emotional voice overhaul, TTS sanitization, and no-duplicate voice/text delivery."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.events import EventType, UnifiedEvent
from echosea.infra.media_clients import DoubaoSeedICLTTS, sanitize_for_tts
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.gateway import OutgoingBubble, PlatformCapabilities
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse
from echosea.ports.media import TTSResult

REPO_ROOT = Path(__file__).resolve().parents[1]
TZ_CN = timezone(timedelta(hours=8))


class _FixedClock:
    def __init__(self, dt: datetime) -> None:
        self._dt = dt

    def now(self) -> datetime:
        return self._dt


class _RecordingGateway:
    def __init__(self, *, can_send_voice: bool = True) -> None:
        self.capabilities = PlatformCapabilities(can_send_voice=can_send_voice)
        self.ws_connected = True
        self.shadow_mode = False
        self.sent_bubbles: list[OutgoingBubble] = []
        self.sent_voices: list[tuple[str, bytes]] = []

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        self.sent_bubbles.append(bubble)
        return f"msg-{len(self.sent_bubbles)}"

    async def send_reaction(self, channel_id: str, message_id: str, emoji: str) -> None:
        return None

    async def send_poke(self, channel_id: str, target_user_id: str) -> None:
        return None

    async def send_sticker(self, channel_id: str, local_path: str) -> str:
        return "stk-1"

    async def send_voice(self, channel_id: str, audio_bytes: bytes, audio_format: str = "mp3") -> str:
        self.sent_voices.append((channel_id, audio_bytes))
        return f"voc-{len(self.sent_voices)}"

    async def recall_message(self, message_id: str) -> None:
        return None

    async def handle_friend_request(self, flag: str, approve: bool, remark: str = "") -> None:
        return None

    async def get_recent_messages(self, channel_id: str, limit: int = 10) -> list[UnifiedEvent]:
        return []


class _FakeRouter:
    def __init__(self, *, sub_json: dict[str, Any], speaker_text: str) -> None:
        self._sub_json = sub_json
        self._speaker_text = speaker_text
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if request.channel == BrainChannel.SUBCONSCIOUS:
            return LLMResponse(
                text=json.dumps(self._sub_json, ensure_ascii=False),
                parsed_json=dict(self._sub_json),
                model_used="mock-sub",
            )
        return LLMResponse(
            text=self._speaker_text,
            parsed_json=None,
            model_used="mock-main",
        )


class _RecordingTTS:
    def __init__(
        self,
        *,
        voice_mode: str = "accent_only",
        should_fail: bool = False,
        audio: bytes = b"FAKE-MP3-BYTES",
    ) -> None:
        self.voice_mode = voice_mode
        self.should_fail = should_fail
        self.audio = audio
        self.calls: list[dict[str, Any]] = []
        self.total_chars = 0

    async def synthesize(
        self, text: str, *, tone: str = "", speech_rate: int = 0
    ) -> TTSResult:
        self.calls.append({"text": text, "tone": tone, "speech_rate": speech_rate})
        if self.should_fail:
            raise RuntimeError("mock upstream TTS 500")
        self.total_chars += len(text)
        return TTSResult(audio_bytes=self.audio, char_count=len(text), segments=1)


def _build_runtime(
    *,
    router: _FakeRouter,
    gateway: _RecordingGateway,
    tts: _RecordingTTS,
    energy: float = 75.0,
) -> EchoSeaRuntime:
    clock = _FixedClock(datetime(2026, 12, 13, 2, 10, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    prompts = PromptLoader(REPO_ROOT / "config" / "prompts")
    buffer = SensoryBuffer()
    sub = SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts)
    spk = SpeakerEngine(
        router=router,
        gateway=gateway,
        storage=storage,
        sensory_buffer=buffer,
        clock=clock,
        prompts=prompts,
    )
    fb = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=sub,
        speaker=spk,
        feedback_observer=fb,
        tts=tts,
        router=router,
        debounce_override=0.0,
        feedback_delay_seconds=0.0,
    )
    rt.state.global_state.energy = energy
    return rt


def test_sanitize_for_tts_cleans_noise_and_skips_empty() -> None:
    raw = "**哈哈哈哈**😂😂 看看 [这个](https://example.com/a) https://foo.bar/baz >_< (╯°□°）╯\n\n太离谱了吧！！！~~~"
    cleaned = sanitize_for_tts(raw)
    assert "https://" not in cleaned
    assert "**" not in cleaned
    assert "😂" not in cleaned
    assert ">_<" not in cleaned
    assert "╯" not in cleaned
    assert "哈哈哈哈" in cleaned
    assert "太离谱了吧" in cleaned
    assert "\n" not in cleaned

    # Only emoji / symbols / URL -> empty string so synthesis is skipped
    assert sanitize_for_tts("😂😂 https://example.com ~~~ >_<") == ""


@pytest.mark.asyncio
async def test_doubao_v3_tts_payload_includes_context_texts_and_speech_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOUBAO_TTS_API_KEY", "fake-tts-key")
    monkeypatch.setenv("DOUBAO_TTS_VOICE_TYPE", "S_vJW5YO3l2")
    monkeypatch.setenv("DOUBAO_TTS_APP_ID", "app-123")

    captured_payloads: list[dict[str, Any]] = []

    class _FakeHTTPResp:
        def __enter__(self) -> "_FakeHTTPResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def __iter__(self):
            chunk = json.dumps(
                {"code": 0, "data": base64.b64encode(b"MP3DATA").decode("ascii")}
            ).encode("utf-8")
            yield b"data: " + chunk + b"\n"

    def _fake_urlopen(req: Any, timeout: float = 30.0) -> _FakeHTTPResp:
        captured_payloads.append(json.loads(req.data.decode("utf-8")))
        return _FakeHTTPResp()

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    tts = DoubaoSeedICLTTS(resource_id="seed-icl-2.0", voice_mode="accent_only")
    res = await tts.synthesize(
        "困死了，你还不睡啊😂",
        tone="语气慵懒有点困，带点无奈笑意",
        speech_rate=-8,
    )
    assert res.audio_bytes == b"MP3DATA"
    assert len(captured_payloads) == 1
    req_params = captured_payloads[0]["req_params"]
    assert req_params["text"] == "困死了，你还不睡啊"
    assert req_params["audio_params"]["speech_rate"] == -8
    additions = json.loads(req_params["additions"])
    assert additions == {
        "model_type": 4,
        "context_texts": ["语气慵懒有点困，带点无奈笑意"],
    }

    # Empty after sanitization -> skips HTTP completely
    res_empty = await tts.synthesize("😂😂😂 https://a.bc", tone="开心")
    assert res_empty.audio_bytes == b""
    assert len(captured_payloads) == 1


@pytest.mark.asyncio
async def test_voice_accent_success_sends_only_voice_without_duplicate_text() -> None:
    router = _FakeRouter(
        sub_json={
            "monologue": "大半夜还让我发语音，真拿你没办法",
            "urge_delta": 10,
            "intent": "speak",
            "voice_accent": True,
            "voice_tone": "语气慵懒有点困，带点无奈笑意",
            "reason": "熟人想听语音",
        },
        speaker_text="行吧行吧，大半夜的真拿你没办法，快去睡觉。",
    )
    gateway = _RecordingGateway(can_send_voice=True)
    tts = _RecordingTTS(voice_mode="accent_only")
    rt = _build_runtime(router=router, gateway=gateway, tts=tts, energy=28.0)

    ev = UnifiedEvent(
        event_id="e-1",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="dm:2445955246",
        channel_type="dm",
        timestamp=rt.clock.now(),
        text="呆呆发条语音听听",
        is_at_bot=True,
    )
    rt._buffer.push(ev)  # noqa: SLF001
    outcome = await rt.process_channel_now("dm:2445955246")  # noqa: SLF001
    assert outcome == "speak"

    # Speaker received voice-mode awareness prompt & tone hint
    main_reqs = [r for r in router.requests if r.channel == BrainChannel.MAIN]
    assert len(main_reqs) == 1
    assert "[本轮输出方式：语音点缀]" in main_reqs[0].user_prompt
    assert "语气慵懒有点困，带点无奈笑意" in main_reqs[0].user_prompt

    # Voice sent once with tone & low-energy speech_rate (-8); ZERO duplicate text bubbles!
    assert len(tts.calls) == 1
    assert tts.calls[0]["tone"] == "语气慵懒有点困，带点无奈笑意"
    assert tts.calls[0]["speech_rate"] == -8
    assert len(gateway.sent_voices) == 1
    assert len(gateway.sent_bubbles) == 0

    # EventBus turn card records voice_accent=True and spoken text
    turns = [e for e in rt.event_bus.history() if e.kind == "turn"]
    assert len(turns) == 1
    assert turns[0].payload["voice_accent"] is True
    assert turns[0].payload["bubbles"] == ["行吧行吧，大半夜的真拿你没办法，快去睡觉。"]


@pytest.mark.asyncio
async def test_voice_accent_failure_gracefully_falls_back_to_text_bubble() -> None:
    router = _FakeRouter(
        sub_json={
            "monologue": "想语音吐槽一句",
            "urge_delta": 8,
            "intent": "speak",
            "voice_accent": True,
            "voice_tone": "语速轻快，带点调侃",
            "reason": "情绪上头",
        },
        speaker_text="你这操作我是真没看懂。",
    )
    gateway = _RecordingGateway(can_send_voice=True)
    tts = _RecordingTTS(voice_mode="accent_only", should_fail=True)
    rt = _build_runtime(router=router, gateway=gateway, tts=tts)

    ev = UnifiedEvent(
        event_id="e-2",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="dm:2445955246",
        channel_type="dm",
        timestamp=rt.clock.now(),
        text="你看我刚干了啥",
        is_at_bot=True,
    )
    rt._buffer.push(ev)  # noqa: SLF001
    outcome = await rt.process_channel_now("dm:2445955246")  # noqa: SLF001
    assert outcome == "speak"

    # TTS failed -> smoothly fell back to sending the text bubble
    assert len(tts.calls) == 1
    assert len(gateway.sent_voices) == 0
    assert len(gateway.sent_bubbles) == 1
    assert gateway.sent_bubbles[0].text == "你这操作我是真没看懂。"

    turns = [e for e in rt.event_bus.history() if e.kind == "turn"]
    assert turns[0].payload["voice_accent"] is False


@pytest.mark.asyncio
async def test_voice_mode_off_strictly_blocks_tts() -> None:
    router = _FakeRouter(
        sub_json={
            "monologue": "想发语音",
            "urge_delta": 5,
            "intent": "speak",
            "voice_accent": True,
            "voice_tone": "开心",
            "reason": "想发语音",
        },
        speaker_text="先打字回你吧。",
    )
    gateway = _RecordingGateway(can_send_voice=True)
    tts = _RecordingTTS(voice_mode="off")
    rt = _build_runtime(router=router, gateway=gateway, tts=tts)

    ev = UnifiedEvent(
        event_id="e-3",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="dm:2445955246",
        channel_type="dm",
        timestamp=rt.clock.now(),
        text="发个语音呗",
        is_at_bot=True,
    )
    rt._buffer.push(ev)  # noqa: SLF001
    outcome = await rt.process_channel_now("dm:2445955246")  # noqa: SLF001
    assert outcome == "speak"

    # Strictly blocked when voice_mode == "off"
    assert len(tts.calls) == 0
    assert len(gateway.sent_voices) == 0
    assert len(gateway.sent_bubbles) == 1
    assert gateway.sent_bubbles[0].text == "先打字回你吧。"
    main_reqs = [r for r in router.requests if r.channel == BrainChannel.MAIN]
    assert "[本轮输出方式：语音点缀]" not in main_reqs[0].user_prompt
