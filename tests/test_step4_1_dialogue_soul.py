"""Step 4.1 verification: plain-text speaker bubbles, anti-repetition, cross-channel continuity, and warm highlights."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.event_bus import EventBus
from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.context_formatter import build_cross_channel_hint
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine, parse_plain_text_bubbles
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, IdentityProfile, UtteranceFeedback
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "config" / "prompts"
TZ_CN = timezone(timedelta(hours=8))


class _CaptureRouter:
    """Captures all LLM requests and returns scripted plain-text speaker replies."""

    def __init__(self, *, reply_target_id: str = "") -> None:
        self.requests: list[LLMRequest] = []
        self.reply_target_id = reply_target_id
        self.speaker_outputs: list[str] = [
            "（打了个哈欠）\n- “没干嘛，刚瘫下”\n2. 你咋又熬这么晚\n*翻白眼* 明天起不来别哭\n第四句应该被截断"
        ]
        self._speaker_idx = 0

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if request.channel == BrainChannel.SUBCONSCIOUS:
            data = {
                "monologue": "大半夜又来找我唠嗑，嘴上吐槽一下",
                "intent": "speak",
                "reason": "熟人搭话",
                "urge_delta": 10.0,
                "reply_target_id": self.reply_target_id,
            }
            return LLMResponse(
                text=json.dumps(data, ensure_ascii=False),
                parsed_json=data,
                model_used="stub-sub",
            )
        out = self.speaker_outputs[min(self._speaker_idx, len(self.speaker_outputs) - 1)]
        self._speaker_idx += 1
        return LLMResponse(text=out, parsed_json=None, model_used="stub-main")


def _build_test_runtime(
    router: _CaptureRouter,
) -> tuple[EchoSeaRuntime, VirtualClock, InMemoryStorage, list[tuple[str, dict[str, Any]]]]:
    clock = VirtualClock(datetime(2026, 12, 12, 23, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    guard = QQGuard.from_config({"enabled": True, "jitter_seconds": [0.0, 0.0]}, clock=clock)
    sent_rpcs: list[tuple[str, dict[str, Any]]] = []

    async def _fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        sent_rpcs.append((action, params))
        return {"message_id": 5000 + len(sent_rpcs)}

    gateway = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=guard,
        rpc_transport=_fake_rpc,
    )
    prompts = PromptLoader(PROMPTS_DIR)
    buffer = SensoryBuffer()
    subconscious = SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts)
    speaker = SpeakerEngine(
        router=router,
        gateway=gateway,
        storage=storage,
        sensory_buffer=buffer,
        clock=clock,
        prompts=prompts,
        typing_pause_fn=lambda _b: _noop(),
    )
    feedback = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=subconscious,
        speaker=speaker,
        feedback_observer=feedback,
        guard=guard,
        event_bus=EventBus(),
        feedback_delay_seconds=999.0,
        debounce_override=0.0,
    )
    return runtime, clock, storage, sent_rpcs


async def _noop() -> None:
    return None


def test_parse_plain_text_bubbles_cleans_formatting_and_caps_at_three() -> None:
    raw = (
        "<think>这里是一段思考过程，绝不能发出去</think>\n"
        "\n"
        "（伸了个懒腰）\n"
        "- “刚准备睡呢”\n"
        "2. *翻白眼* 你这人咋大半夜这么精神\n"
        "「行吧陪你唠两句」\n"
        "第四条应该被自然截断\n"
    )
    bubbles, memes = parse_plain_text_bubbles(raw, max_bubbles=3)
    assert memes == []
    assert bubbles == [
        "刚准备睡呢",
        "你这人咋大半夜这么精神",
        "行吧陪你唠两句",
    ]


@pytest.mark.asyncio
async def test_speaker_uses_plain_text_no_json_and_preserves_reply_target() -> None:
    router = _CaptureRouter(reply_target_id="778899")
    runtime, clock, storage, sent_rpcs = _build_test_runtime(router)

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="user-01",
            primary_alias="01",
            platform_bindings={"snowluma:2445955246": "灵丶弈"},
            intimacy=0.9,
            updated_at=clock.now(),
        )
    )
    ev = UnifiedEvent(
        event_id="778899",
        platform="snowluma",
        channel_id="group:486135657",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆干嘛呢",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "2445955246", "display_name": "灵丶弈"},
    )
    enriched = await runtime._identity.enrich(ev, display_name="灵丶弈")  # noqa: SLF001
    runtime._buffer.push(enriched)  # noqa: SLF001
    outcome = await runtime.process_channel_now("group:486135657")
    assert outcome == "speak"

    main_reqs = [r for r in router.requests if r.channel == BrainChannel.MAIN]
    sub_reqs = [r for r in router.requests if r.channel == BrainChannel.SUBCONSCIOUS]
    assert len(main_reqs) == 1
    assert main_reqs[0].expect_json is False
    assert sub_reqs[0].temperature == 0.6

    # Only first bubble carries reply segment, max 3 bubbles sent
    group_sends = [params for action, params in sent_rpcs if action == "send_group_msg"]
    assert len(group_sends) == 3
    assert group_sends[0]["message"][0] == {"type": "reply", "data": {"id": "778899"}}
    assert all(seg["type"] != "reply" for seg in group_sends[1]["message"])
    assert all(seg["type"] != "reply" for seg in group_sends[2]["message"])


@pytest.mark.asyncio
async def test_cross_channel_anti_repetition_and_continuity_without_dm_leak() -> None:
    router = _CaptureRouter()
    router.speaker_outputs = [
        "先别想太多啦\n早点躺下歇会儿",
        "刚还在摸鱼呢\n群里突然这么热闹",
    ]
    runtime, clock, storage, _ = _build_test_runtime(router)

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="user-01",
            primary_alias="01",
            platform_bindings={"snowluma:2445955246": "灵丶弈"},
            intimacy=0.9,
            updated_at=clock.now(),
        )
    )

    # 1. Turn 1 in DM with private/sensitive content
    dm_ev = UnifiedEvent(
        event_id="dm-1",
        platform="snowluma",
        channel_id="dm:2445955246",
        channel_type="dm",
        event_type=EventType.MESSAGE,
        text="我最近失眠有点焦虑",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "2445955246", "display_name": "灵丶弈"},
    )
    enriched_dm = await runtime._identity.enrich(dm_ev, display_name="灵丶弈")  # noqa: SLF001
    runtime._buffer.push(enriched_dm)  # noqa: SLF001
    assert await runtime.process_channel_now("dm:2445955246") == "speak"

    # Bot's own bubbles are recorded; user's DM message is NOT in anti-repetition buffer
    recent_own = runtime.get_recent_bot_bubbles(clock.now())
    assert recent_own == ["先别想太多啦", "早点躺下歇会儿"]
    assert all("失眠" not in b and "焦虑" not in b for b in recent_own)

    # 2. 2 minutes later, same person speaks in group
    clock.advance(minutes=2)
    grp_ev = UnifiedEvent(
        event_id="grp-1",
        platform="snowluma",
        channel_id="group:486135657",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆冒泡",
        timestamp=clock.now(),
        raw_meta={"platform_user_id": "2445955246", "display_name": "灵丶弈"},
    )
    enriched_grp = await runtime._identity.enrich(grp_ev, display_name="灵丶弈")  # noqa: SLF001
    runtime._buffer.push(enriched_grp)  # noqa: SLF001
    assert await runtime.process_channel_now("group:486135657") == "speak"

    # Verify cross-channel sanitized hint reached subconscious & speaker WITHOUT DM content
    sub_prompt = [r for r in router.requests if r.channel == BrainChannel.SUBCONSCIOUS][-1].user_prompt
    main_prompt = [r for r in router.requests if r.channel == BrainChannel.MAIN][-1].user_prompt
    assert "[跨频道近况提示]" in sub_prompt
    assert "2 分钟前刚在私聊找过你" in sub_prompt
    assert "严禁泄露私聊具体内容" in sub_prompt
    assert "失眠" not in sub_prompt and "焦虑" not in sub_prompt

    # Verify anti-repetition block injected into speaker prompt
    assert "[我刚才刚说过的话（禁止重复相同句式或高频词）]" in main_prompt
    assert "先别想太多啦" in main_prompt
    assert "早点躺下歇会儿" in main_prompt

    # 3. After > 15 minutes, both anti-repetition cache and continuity hint expire
    clock.advance(minutes=16)
    assert runtime.get_recent_bot_bubbles(clock.now()) == []
    expired_hint = build_cross_channel_hint(
        prev_channel_id="dm:2445955246",
        prev_channel_type="dm",
        prev_ts=clock.now() - timedelta(minutes=16),
        current_channel_id="group:486135657",
        now=clock.now(),
    )
    assert expired_hint == ""


@pytest.mark.asyncio
async def test_warm_highlights_dynamic_few_shot_recall_and_dm_privacy() -> None:
    router = _CaptureRouter()
    runtime, clock, storage, _ = _build_test_runtime(router)
    now = clock.now()

    # Empty store -> no highlight section injected
    assert await storage.list_warm_highlights(limit=3) == []

    # Seed 1 DM warm highlight, 3 group warm highlights, 1 cold feedback, 1 empty-bubble warm
    await storage.save_feedback(
        UtteranceFeedback(
            utterance_id="utt-dm-secret",
            channel_id="dm:2445955246",
            bot_bubbles=["私聊悄悄话绝对不能漏到群里"],
            inner_monologue="自然接一句",
            state_snapshot={"energy": 80.0},
            outcome=FeedbackOutcome.WARM,
            lesson_note="私聊安慰有效",
            created_at=now + timedelta(seconds=50),
            evaluated_at=now + timedelta(seconds=50),
        )
    )
    for i in range(1, 5):
        await storage.save_feedback(
            UtteranceFeedback(
                utterance_id=f"utt-grp-{i}",
                channel_id=f"group:{100 + i}",
                bot_bubbles=[f"高光接茬第{i}句"],
                inner_monologue="自然接一句",
            state_snapshot={"energy": 80.0},
            outcome=FeedbackOutcome.WARM,
                lesson_note=f"节奏松弛{i}",
                created_at=now + timedelta(seconds=i),
                evaluated_at=now + timedelta(seconds=i),
            )
        )
    await storage.save_feedback(
        UtteranceFeedback(
            utterance_id="utt-cold",
            channel_id="group:101",
            bot_bubbles=["冷场发言"],
            inner_monologue="随便接一句",
            state_snapshot={"energy": 70.0},
            outcome=FeedbackOutcome.COLD_IGNORED,
            created_at=now + timedelta(seconds=60),
            evaluated_at=now + timedelta(seconds=60),
        )
    )
    await storage.save_feedback(
        UtteranceFeedback(
            utterance_id="utt-empty",
            channel_id="group:101",
            bot_bubbles=[],
            inner_monologue="自然接一句",
            state_snapshot={"energy": 80.0},
            outcome=FeedbackOutcome.WARM,
            created_at=now + timedelta(seconds=70),
            evaluated_at=now + timedelta(seconds=70),
        )
    )

    # Cross-group recall returns latest 3 group warm highlights and NEVER leaks DM
    group_hl = await storage.list_warm_highlights("group:999", limit=3)
    assert [h.utterance_id for h in group_hl] == ["utt-grp-4", "utt-grp-3", "utt-grp-2"]

    global_hl = await storage.list_warm_highlights(limit=3)
    assert [h.utterance_id for h in global_hl] == ["utt-grp-4", "utt-grp-3", "utt-grp-2"]

    # Speaker injects warm highlights into group prompt without DM leak
    ev = UnifiedEvent(
        event_id="grp-hl-1",
        platform="snowluma",
        channel_id="group:999",
        channel_type="group",
        event_type=EventType.MESSAGE,
        text="呆呆来聊两句",
        timestamp=now + timedelta(minutes=2),
        raw_meta={"platform_user_id": "10001", "display_name": "阿远"},
    )
    runtime._buffer.push(ev)  # noqa: SLF001
    assert await runtime.process_channel_now("group:999") == "speak"

    main_prompt = [r for r in router.requests if r.channel == BrainChannel.MAIN][-1].user_prompt
    assert "[你最近接得最灵的几句（仅保持这种松弛语感，不要照抄内容）]" in main_prompt
    assert "高光接茬第4句" in main_prompt
    assert "私聊悄悄话绝对不能漏到群里" not in main_prompt
