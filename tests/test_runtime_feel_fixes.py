"""Unit tests for the 4 production runtime & feel fixes:
1. send_sticker empty/miss graceful degradation (react_emoji -> speaker)
2. Speaker empty/truncation WARNING log with raw_tail + 2048 max_tokens & router extra_body
3. Self-alias & persona anchors awareness without @ mention
4. Restrained proactive bubble with cold-room 12h cooldown
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.config import RuntimeConfig
from echosea.app.event_bus import EventBus
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.context_formatter import format_subconscious_context
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import LingeringThought, WorldContextItem
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.adapters.sticker_repo import StickerRepo
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.router import OpenAICompatRouter
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse
from echosea.ports.media import VisionResult

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"


class _ScriptedRouter:
    def __init__(
        self,
        *,
        sub_data: dict[str, Any] | None = None,
        speaker_raw: str = '{"bubbles": ["摸摸头，别太累啦"], "used_meme_ids": []}',
        feedback_outcome: str = "cold_ignored",
    ) -> None:
        self._sub_data = sub_data or {
            "monologue": "好可怜，发张安慰表情包拍拍他",
            "intent": "send_sticker",
            "sticker_tag": "安慰",
            "reason": "想轻互动安慰一下",
            "urge_delta": 5.0,
        }
        self._speaker_raw = speaker_raw
        self._feedback_outcome = feedback_outcome
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if request.channel == BrainChannel.MAIN:
            return LLMResponse(text=self._speaker_raw, parsed_json=None, model_used="stub-main")
        if "潜意识直觉把关器" in request.system_prompt:
            gate = {"should_speak": True, "monologue": "顺口问问露营咋样了"}
            return LLMResponse(text=json.dumps(gate, ensure_ascii=False), parsed_json=gate, model_used="stub-gate")
        if "delta_battery" in request.system_prompt or "lesson_note" in request.system_prompt:
            fb = {
                "outcome": self._feedback_outcome,
                "delta_battery": -3.0 if self._feedback_outcome == "cold_ignored" else 3.0,
                "lesson_note": "冷场了",
            }
            return LLMResponse(text=json.dumps(fb, ensure_ascii=False), parsed_json=fb, model_used="stub-fb")
        return LLMResponse(
            text=json.dumps(self._sub_data, ensure_ascii=False),
            parsed_json=self._sub_data,
            model_used="stub-sub",
        )


class _StubVision:
    async def analyze_image(self, image_bytes: bytes, *, for_sticker: bool = False) -> VisionResult:
        return VisionResult(description="img", is_sticker=True, emotion_tags=["测试"], vibe_note="test")


def _make_runtime(
    tmp_path: Path,
    router: _ScriptedRouter,
    *,
    can_react: bool = True,
    proactive_enabled: bool = False,
    now: datetime | None = None,
) -> tuple[EchoSeaRuntime, VirtualClock, InMemoryStorage, list[tuple[str, dict[str, Any]]]]:
    clock = VirtualClock(now or datetime(2026, 5, 10, 17, 40, tzinfo=timezone.utc))
    storage = InMemoryStorage()
    guard = QQGuard.from_config({"enabled": True, "jitter_seconds": [0.0, 0.0]}, clock=clock)
    rpc_calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        rpc_calls.append((action, params))
        return {"status": "ok", "data": {"message_id": 2001}}

    gateway = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        shadow_mode=False,
        qzone_enabled=False,
        rpc_transport=_fake_rpc,
    )
    gateway.capabilities.can_react_emoji = can_react

    prompts = PromptLoader(PROMPTS_DIR)
    buffer = SensoryBuffer()
    subconscious = SubconsciousStream(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["松弛不端客服腔"],
    )
    speaker = SpeakerEngine(
        router=router,
        gateway=gateway,
        storage=storage,
        sensory_buffer=buffer,
        clock=clock,
        prompts=prompts,
    )
    feedback = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
    sticker_repo = StickerRepo(
        storage_dir=tmp_path / "stickers",
        vision=_StubVision(),
        guard=guard,
        clock=clock,
        max_items=10,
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
        sticker_repo=sticker_repo,
        guard=guard,
        event_bus=EventBus(),
        feedback_delay_seconds=0.02,
        debounce_override=0.0,
        proactive_bubble_enabled=proactive_enabled,
        proactive_min_energy=65.0,
        proactive_min_battery=60.0,
        proactive_min_idle_minutes=45.0,
        proactive_cold_cooldown_hours=12.0,
    )
    return runtime, clock, storage, rpc_calls


@pytest.mark.asyncio
async def test_send_sticker_empty_library_degrades_to_react_emoji(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    router = _ScriptedRouter()
    runtime, clock, _, rpc_calls = _make_runtime(tmp_path, router, can_react=True)
    caplog.set_level(logging.INFO, logger="echosea.runtime")

    ev = UnifiedEvent(
        event_id="9001",
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="今天加班好累啊",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "10001", "display_name": "阿远"},
    )
    runtime._buffer.push(ev)  # noqa: SLF001
    outcome = await runtime.process_channel_now("group:888")

    assert outcome == "react_emoji"
    assert any(act == "set_msg_emoji_like" and p["emoji_id"] == "49" for act, p in rpc_calls)
    assert any("[轻互动降级]" in rec.message for rec in caplog.records)
    turns = [e for e in runtime.event_bus.history() if e.kind == "turn"]
    assert turns[-1].payload["degraded_from"] == "send_sticker"
    assert turns[-1].payload["reaction"]["emoji"] == "49"


@pytest.mark.asyncio
async def test_send_sticker_miss_degrades_to_speaker_when_react_unsupported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    router = _ScriptedRouter()
    runtime, clock, _, rpc_calls = _make_runtime(tmp_path, router, can_react=False)
    caplog.set_level(logging.INFO, logger="echosea.runtime")

    ev = UnifiedEvent(
        event_id="9002",
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="心态崩了",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "10001", "display_name": "阿远"},
    )
    runtime._buffer.push(ev)  # noqa: SLF001
    outcome = await runtime.process_channel_now("group:888")

    assert outcome == "speak"
    assert any(act == "send_group_msg" for act, _ in rpc_calls)
    assert any("[轻互动降级]" in rec.message and "降级简短发言" in rec.message for rec in caplog.records)
    await runtime.stop()


@pytest.mark.asyncio
async def test_speaker_empty_response_logs_warning_with_raw_tail(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    truncated_tail = '{"bubbles": ["这句还没输出完就被思考模型截断' + "x" * 240
    router = _ScriptedRouter(
        sub_data={"monologue": "接一句", "intent": "speak", "reason": "熟人搭话"},
        speaker_raw=truncated_tail,
    )
    runtime, clock, _, _ = _make_runtime(tmp_path, router)
    caplog.set_level(logging.WARNING, logger="echosea.runtime")

    ev = UnifiedEvent(
        event_id="9003",
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆在吗",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "10001", "display_name": "阿远"},
    )
    runtime._buffer.push(ev)  # noqa: SLF001
    outcome = await runtime.process_channel_now("group:888")

    assert outcome == "speak"
    warn_logs = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("[发言截断/空响应]" in msg and truncated_tail[-40:] in msg for msg in warn_logs)


def test_constraints_and_router_extra_body_and_2048_headroom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 5, 10, 18, 0, tzinfo=timezone.utc)
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=now))
    ch = state.get_channel("group:1", now)
    assert compile_constraints(state.global_state, ch, is_direct_to_bot=True).max_json_tokens == 2048

    cfg_file = tmp_path / "models.yaml"
    cfg_file.write_text(
        """
providers:
  openai_compat:
    base_url_env: TEST_BASE
    api_key_env: TEST_KEY
channels:
  subconscious:
    provider: openai_compat
    model: fast-model
    max_tokens: 2048
    extra_body:
      enable_thinking: false
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_BASE", "https://example.invalid/v1")
    monkeypatch.setenv("TEST_KEY", "sk-test")

    captured: dict[str, Any] = {}

    class _FakeResp:
        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode("utf-8")

    def _fake_urlopen(req: Any, timeout: float = 10.0) -> _FakeResp:
        captured["payload"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    router = OpenAICompatRouter(cfg_file)
    res = asyncio.run(
        router.complete(
            LLMRequest(
                channel=BrainChannel.SUBCONSCIOUS,
                system_prompt="sys",
                user_prompt="usr",
                max_tokens=512,
                expect_json=True,
            )
        )
    )
    assert res.model_used == "fast-model"
    assert captured["payload"]["max_tokens"] == 2048
    assert captured["payload"]["enable_thinking"] is False


def test_self_alias_awareness_without_at_mention() -> None:
    cfg = RuntimeConfig.load()
    assert cfg.persona_name == "小呆呆"
    assert "小呆呆" in cfg.self_aliases
    assert "呆呆" not in cfg.self_aliases
    assert len(cfg.persona_anchors) >= 4

    now = datetime(2026, 5, 10, 18, 0, tzinfo=timezone.utc)
    state = AgentState(global_state=GlobalState(energy=75.0, last_updated_at=now))
    ch = state.get_channel("group:888", now)
    ev = UnifiedEvent(
        event_id="m-alias",
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="小呆呆今天怎么这么安静呀",
        timestamp=now,
    )
    ctx = format_subconscious_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev],
        recent_history=[ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name=cfg.persona_name,
        self_aliases=cfg.self_aliases,
        persona_anchors=cfg.persona_anchors,
    )
    assert "[自我称呼与底色]" in ctx
    assert "本轮非@自称感知：是（有人提到了「小呆呆」" in ctx
    assert "底色：" in ctx


@pytest.mark.asyncio
async def test_proactive_bubble_restrained_and_cold_cooldown(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    router = _ScriptedRouter(
        speaker_raw='{"bubbles": ["对了，阿远这周末露营没下雨吧"], "used_meme_ids": []}',
        feedback_outcome="cold_ignored",
    )
    # 15:00 awake & energetic
    start_ts = datetime(2026, 5, 10, 15, 0, tzinfo=timezone.utc)
    runtime, clock, storage, rpc_calls = _make_runtime(
        tmp_path, router, proactive_enabled=False, now=start_ts
    )
    caplog.set_level(logging.INFO, logger="echosea.runtime")

    # Initialize channel idle for 60 minutes
    ch = runtime.state.get_channel("group:888", start_ts - timedelta(minutes=60))
    ch.last_updated_at = start_ts - timedelta(minutes=60)
    ch.social_battery = 80.0
    runtime.state.global_state.energy = 85.0

    # 1. Disabled by default -> never fires
    assert await runtime.maybe_proactive_bubble("group:888") is False

    # 2. Enable proactive, add generic unrelated world item (empty related_aliases) -> still never fires!
    runtime.proactive_bubble_enabled = True
    await storage.add_world_context(
        WorldContextItem(
            item_id="wc-generic",
            topic="某国经济数据发布",
            subjective_take="一般",
            related_aliases=[],
            created_at=start_ts,
            expires_at=start_ts + timedelta(hours=8),
        )
    )
    assert await runtime.maybe_proactive_bubble("group:888") is False

    # 3. Add a personal LingeringThought -> fires proactively!
    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="lt-1",
            channel_id="group:888",
            thought_text="问问阿远露营有没有下雨",
            evidence_excerpt="阿远说周六去露营",
            created_at=start_ts - timedelta(hours=2),
            expires_at=start_ts + timedelta(hours=12),
        )
    )
    assert await runtime.maybe_proactive_bubble("group:888") is True
    assert any(act == "send_group_msg" for act, _ in rpc_calls)

    # Wait for delayed feedback (no human follow-up -> triggers 12h cold-room cooldown)
    for _ in range(30):
        if any("[主动冒泡退潮]" in rec.message for rec in caplog.records):
            break
        await asyncio.sleep(0.03)
    assert "group:888" in runtime._proactive_cooldown_until  # noqa: SLF001
    assert any("[主动冒泡退潮]" in rec.message for rec in caplog.records)

    # Even with a new thought 2 hours later, channel is still in 12h cold cooldown -> blocked!
    clock.advance(hours=2)
    await storage.add_lingering_thought(
        LingeringThought(
            thought_id="lt-2",
            channel_id="group:888",
            thought_text="另一件惦记的事",
            evidence_excerpt="测试",
            created_at=clock.now(),
            expires_at=clock.now() + timedelta(hours=12),
        )
    )
    assert await runtime.maybe_proactive_bubble("group:888") is False
    await runtime.stop()


def test_group_mention_context_preserves_direct_at_and_empty_text() -> None:
    now = datetime(2026, 5, 10, 18, 5, tzinfo=timezone.utc)
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=now))
    ch = state.get_channel("group:888", now)

    ev_with_text = UnifiedEvent(
        event_id="m-at-text",
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        event_type=EventType.MENTION,
        text="你谁啊",
        timestamp=now,
    )
    ctx_with_text = format_subconscious_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev_with_text],
        recent_history=[ev_with_text],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["松弛聊天"],
    )
    assert "- 本轮是否被直接@：是（明确在叫你）" in ctx_with_text
    assert "[@了你] 你谁啊" in ctx_with_text

    ev_pure_at = UnifiedEvent(
        event_id="m-at-empty",
        platform="snowluma",
        channel_id="group:888",
        channel_type="group",
        event_type=EventType.MENTION,
        text="   ",
        timestamp=now,
    )
    ctx_pure_at = format_subconscious_context(
        now=now,
        global_state=state.global_state,
        channel_state=ch,
        latest_events=[ev_pure_at],
        recent_history=[ev_pure_at],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
        self_aliases=["小呆呆", "呆呆"],
        persona_anchors=["松弛聊天"],
    )
    assert "- 本轮是否被直接@：是（明确在叫你）" in ctx_pure_at
    assert "[@了你] (仅@了一下，没说话)" in ctx_pure_at



