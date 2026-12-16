"""Stage 6.3 tests: multi-bubble voice assembly, 450-char sentence-boundary cap, and full TTS handoff."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.runtime import (
    VOICE_SAFETY_MAX_CHARS,
    EchoSeaRuntime,
    assemble_voice_text,
)
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble, PlatformCapabilities
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse

TZ_SH = timezone(timedelta(hours=8))
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"


def test_assemble_voice_text_multi_bubble_and_sentence_boundary_cap() -> None:
    bubbles = [
        "从前海边有只总爱熬夜的小水母，每天晚上都在礁石旁边数星星",
        "结果数着数着自己先困了，抱着贝壳打了个大大的哈欠。",
        "后来月亮姐姐实在看不下去，就用云朵给它盖了床被子，让它乖乖闭眼睡觉啦",
    ]
    joined = assemble_voice_text(bubbles)
    assert len(joined) > 60
    assert "小水母" in joined
    assert "大大的哈欠。" in joined
    assert joined.endswith("乖乖闭眼睡觉啦。")

    # Exceeding 450 chars truncates cleanly at sentence boundary
    long_bubbles = [
        "第一段故事讲的是风吹过海面，浪花轻轻拍在沙滩上，把贝壳都排成了一排。" * 3,
        "第二段故事讲的是小螃蟹打着哈欠钻回沙洞，把今天捡到的亮晶晶石头收好。" * 3,
        "第三段尾巴应该在超出物理安全上限之后被安全截断，不能把半句话生硬劈成两半。" * 3,
    ]
    capped = assemble_voice_text(long_bubbles, max_chars=VOICE_SAFETY_MAX_CHARS)
    assert len(capped) <= VOICE_SAFETY_MAX_CHARS
    assert capped.endswith(("。", "！", "？"))


@pytest.mark.asyncio
async def test_runtime_voice_story_not_truncated_at_60_and_recorded_in_day_events() -> None:
    now = datetime(2026, 12, 17, 0, 15, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()
    prompts = PromptLoader(PROMPTS_DIR)

    story_text = (
        "行吧看你睡不着，我就给你现编一个呗。\n"
        "海边有只懒洋洋的小水母，每天晚上都飘在浅水里看月亮，结果看着看着自己先泛困了。\n"
        "它找了块软乎乎的珊瑚当枕头，把触手团成一团，没过两分钟就呼呼睡着了，你也赶紧闭眼吧。"
    )

    class _Router:
        async def complete(self, req: LLMRequest) -> LLMResponse:
            if req.channel == BrainChannel.SUBCONSCIOUS:
                return LLMResponse(
                    text="{}",
                    parsed_json={
                        "monologue": "01睡不着想听睡前故事，声音放柔点顺手哄他睡觉吧。",
                        "urge_delta": 10,
                        "intent": "speak",
                        "voice_accent": True,
                        "voice_tone": "轻柔慢一点、像睡前现编故事",
                        "reason": "熟人讨睡前语音故事",
                    },
                    model_used="deepseek-v4.1-flash",
                )
            return LLMResponse(text=story_text, model_used="gemini-4-argon")

    class _TTS:
        voice_mode = "accent_only"

        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []

        async def synthesize(self, text: str, *, tone: str = "", speech_rate: int = 0) -> Any:
            self.calls.append((text, tone))

            class _Res:
                audio_bytes = b"RIFFfakewav"
                char_count = len(text)

            return _Res()

    class _Gateway:
        capabilities = PlatformCapabilities(can_send_voice=True)

        def __init__(self) -> None:
            self.voices: list[bytes] = []
            self.bubbles: list[OutgoingBubble] = []

        async def send_bubble(self, bubble: OutgoingBubble) -> str:
            self.bubbles.append(bubble)
            return "b-1"

        async def send_voice(self, channel_id: str, audio_bytes: bytes) -> str:
            self.voices.append(audio_bytes)
            return "v-1"

        async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> None:
            return None

        async def send_poke(self, channel_id: str, target_user_id: str) -> None:
            return None

    tts = _TTS()
    gw = _Gateway()
    router = _Router()
    bot_snap = IdentitySnapshot(canonical_id="bot-daidai", primary_alias="小呆呆", display_name="小呆呆")
    state = AgentState(global_state=GlobalState(last_updated_at=now, energy=80.0, sleep_state="awake"))

    rt = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gw,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=SensoryBuffer(),
        subconscious=SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts),
        speaker=SpeakerEngine(
            router=router,
            storage=storage,
            gateway=gw,
            clock=clock,
            prompts=prompts,
            sensory_buffer=SensoryBuffer(),
        ),
        feedback_observer=FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts),
        tts=tts,
        router=router,
        state=state,
        debounce_override=0.01,
    )

    ev = UnifiedEvent(
        event_id="ev-story",
        platform="onebot_v11",
        channel_id="group:small_01",
        channel_type="group",
        event_type=EventType.MENTION,
        text="睡不着，用语音给我讲个长点的睡前故事嘛",
        timestamp=now,
        sender=IdentitySnapshot(canonical_id="u-01", primary_alias="01", display_name="01", intimacy=0.95),
    )
    await rt.on_event(ev)
    # Wait briefly for debounce + _run_turn
    import asyncio
    await asyncio.sleep(0.15)

    assert len(tts.calls) == 1
    spoken_text, tone = tts.calls[0]
    assert len(spoken_text) > 80
    assert "小水母" in spoken_text
    assert "呼呼睡着了" in spoken_text
    assert tone == "轻柔慢一点、像睡前现编故事"
    assert len(gw.voices) == 1
    assert len(gw.bubbles) == 0
    day_evs = list(rt._day_events.get("group:small_01", ()))
    assert any(spoken_text in e.text for e in day_evs if str(e.event_id).startswith("bot-"))
