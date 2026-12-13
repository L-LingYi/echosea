"""Tests for IdentityResolver, SensoryBuffer, SubconsciousStream, silent curiosity, and Speaker."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from echosea.cognition import (
    IdentityResolver,
    PromptLoader,
    SensoryBuffer,
    SpeakerEngine,
    SubconsciousStream,
    WorldSenseEngine,
)
from echosea.domain.events import EventType, QuotedContext, UnifiedEvent
from echosea.domain.memory import IdentityProfile
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.mock_web import MockWebSense
from echosea.ports.clock import VirtualClock
from echosea.ports.gateway import OutgoingBubble
from echosea.ports.llm import LLMRequest, LLMResponse
from echosea.ports.web import WebSearchItem

TZ_CN = timezone(timedelta(hours=8))


class ScriptedRouter:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        payload = self._responses.pop(0)
        return LLMResponse(text="", parsed_json=payload, model_used="mock")


class FakeGateway:
    def __init__(self) -> None:
        self.bubbles: list[OutgoingBubble] = []

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        self.bubbles.append(bubble)
        return f"msg-{len(self.bubbles)}"

    async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> None:
        pass


@pytest.mark.asyncio
async def test_identity_binding_silent_curiosity_and_speaker_loop() -> None:
    clock = VirtualClock(datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    prompts = PromptLoader()
    buf = SensoryBuffer()
    gw = FakeGateway()

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-01",
            primary_alias="01",
            nicknames=["灵弈"],
            platform_bindings={"cli:uid_01": "灵丶弈"},
            intimacy=0.95,
            interaction_style="老熟人，可以随便互损",
            updated_at=clock.now(),
        )
    )
    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-friend",
            primary_alias="阿蓝",
            nicknames=["蓝蓝"],
            platform_bindings={"cli:uid_alan": "阿蓝本蓝"},
            intimacy=0.75,
            interaction_style="爱鸽游戏",
            updated_at=clock.now(),
        )
    )

    web = MockWebSense(
        search_fixtures={
            "赛博木鱼": [
                WebSearchItem(
                    title="赛博木鱼梗百科",
                    snippet="网友调侃敲电子木鱼攒赛博功德的抽象梗",
                )
            ]
        }
    )
    router = ScriptedRouter(
        [
            # 1st subconscious pass: sees unfamiliar term -> requests silent lookup
            {
                "monologue": "赛博木鱼是啥新整活？先偷偷瞄一眼",
                "urge_delta": 5,
                "intent": "silent",
                "curiosity_query": "赛博木鱼",
                "reason": "need_context",
            },
            # 2nd subconscious pass after silent lookup -> decides to speak
            {
                "monologue": "笑死，阿蓝又在攒赛博功德了",
                "urge_delta": 20,
                "intent": "speak",
                "curiosity_query": "",
                "reply_target_id": "e-1",
                "reason": "funny_banter",
            },
            # Main speaker pass
            {
                "bubbles": [
                    "阿蓝这波功德都快敲穿地板了",
                    "你认真的？",
                ],
                "used_meme_ids": [],
            },
        ]
    )

    resolver = IdentityResolver(storage)
    world = WorldSenseEngine(
        web=web, router=router, storage=storage, clock=clock, prompts=prompts
    )
    sub = SubconsciousStream(
        router=router, storage=storage, clock=clock, prompts=prompts, world_sense=world
    )
    speaker = SpeakerEngine(
        router=router,
        gateway=gw,
        storage=storage,
        sensory_buffer=buf,
        clock=clock,
        prompts=prompts,
        typing_pause_fn=lambda _: _noop(),
    )

    raw_event = UnifiedEvent(
        event_id="e-1",
        event_type=EventType.MESSAGE,
        platform="cli",
        channel_id="group-1",
        channel_type="group",
        timestamp=clock.now(),
        text="蓝蓝刚才又在群里狂敲赛博木鱼",
        quoted=QuotedContext(message_id="e-0", sender_label="阿蓝", text="功德+1"),
        raw_meta={"platform_user_id": "uid_01"},
    )
    enriched = await resolver.enrich(raw_event, display_name="灵丶弈")
    assert enriched.sender is not None and enriched.sender.primary_alias == "01"
    assert [m.primary_alias for m in enriched.mentioned_entities] == ["阿蓝"]

    buf.push(enriched)
    batch = buf.drain("group-1")
    assert batch is not None

    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=clock.now()))
    thought, ctx = await sub.process(batch, state)

    # Silent lookup happened without any filler bubble
    assert web.search_calls == ["赛博木鱼"]
    assert "[当前发言人档案]" in ctx and "01" in ctx
    assert "[文中提及的已知人物]" in ctx and "阿蓝" in ctx
    assert "[静默查梗补充]" in ctx
    assert thought.intent == "speak"
    assert len(gw.bubbles) == 0

    result = await speaker.speak(
        batch=batch, thought=thought, formatted_context=ctx, state=state
    )
    assert not result.interrupted
    # Teasing question preserved while polite service tail stripped
    assert result.sent_bubbles == ["阿蓝这波功德都快敲穿地板了", "你认真的？"]
    ch = state.get_channel("group-1", clock.now())
    assert not ch.is_in_active_thread(clock.now())
    assert ch.unanswered_chime_in is True


async def _noop() -> None:
    return None


def test_cognition_has_no_direct_datetime_now_calls() -> None:
    cog_dir = Path(__file__).resolve().parents[1] / "src" / "echosea" / "cognition"
    for py_file in cog_dir.glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "datetime.now(" not in content, f"Direct datetime.now() in {py_file.name}"
