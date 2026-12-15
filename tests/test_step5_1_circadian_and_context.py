"""Stage 5.1 tests: prod hotfixes, intra-day cumulative context, group block folding, and full circadian loop."""

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.context_formatter import format_main_context, format_subconscious_context
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import BOT_SNAPSHOT, SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.state import AgentState, ChannelState, CircadianConfig, GlobalState
from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.media_clients import OpenAICompatVision
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort, OutgoingBubble, PlatformCapabilities
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest, LLMResponse

TZ = timezone(timedelta(hours=8))


class MutableClock(Clock):
    def __init__(self, initial: datetime) -> None:
        self._now = initial

    def now(self) -> datetime:
        return self._now

    def set_time(self, dt: datetime) -> None:
        self._now = dt

    def advance(self, **kwargs: Any) -> None:
        self._now = self._now + timedelta(**kwargs)


class FakeGateway(GatewayPort):
    platform_name = "snowluma"

    def __init__(self) -> None:
        self._caps = PlatformCapabilities(
            can_quote=True,
            can_react_emoji=True,
            can_poke=True,
            can_send_sticker=True,
            can_send_voice=False,
        )
        self.sent_bubbles: list[OutgoingBubble] = []

    @property
    def capabilities(self) -> PlatformCapabilities:
        return self._caps

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        self.sent_bubbles.append(bubble)
        return str(1000 + len(self.sent_bubbles))

    async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> None:
        return None

    async def send_sticker(self, channel_id: str, sticker_path: str) -> str:
        return "sticker-1"

    async def send_poke(self, channel_id: str, target_user_id: str) -> None:
        return None

    async def send_voice(self, channel_id: str, audio_bytes: bytes) -> str:
        return ""

    async def recall_message(self, message_id: str) -> bool:
        return True


class RecordingRouter(BrainRouter):
    def __init__(self) -> None:
        self.calls: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        if req.channel == BrainChannel.SUBCONSCIOUS:
            if not req.expect_json:
                return LLMResponse(text="上午大家聊了游戏和午饭，气氛轻松。", model="mock")
            return LLMResponse(
                text='{"monologue":"回一句","intent":"speak","reason":"test","urge_delta":5}',
                parsed_json={"monologue": "回一句", "intent": "speak", "reason": "test", "urge_delta": 5},
                model="mock",
            )
        if req.channel == BrainChannel.DREAM:
            return LLMResponse(
                text='{"episodes":[{"summary":"今天聊得很开心","source_excerpt":"早安","mood_tags":["开心"],"importance":0.6}],"lingering_thoughts":[]}',
                parsed_json={
                    "episodes": [
                        {
                            "summary": "今天聊得很开心",
                            "source_excerpt": "早安",
                            "mood_tags": ["开心"],
                            "importance": 0.6,
                        }
                    ],
                    "lingering_thoughts": [],
                },
                model="mock",
            )
        return LLMResponse(text="刚醒，收到啦", model="mock")


class FakeRedisCache:
    def __init__(self) -> None:
        self.day_events: dict[str, list[UnifiedEvent]] = {}
        self.day_summaries: dict[str, str] = {}
        self.sleep_unread: dict[str, list[UnifiedEvent]] = {}

    async def append_day_event(self, channel_id: str, event: UnifiedEvent, **_: Any) -> None:
        self.day_events.setdefault(channel_id, []).append(event)

    async def replace_day_events(self, channel_id: str, events: list[UnifiedEvent], **_: Any) -> None:
        self.day_events[channel_id] = list(events)

    async def load_all_day_events(self) -> dict[str, list[UnifiedEvent]]:
        return {k: list(v) for k, v in self.day_events.items()}

    async def clear_day_events(self, channel_id: str) -> None:
        self.day_events.pop(channel_id, None)

    async def save_day_summary(self, channel_id: str, summary: str, **_: Any) -> None:
        self.day_summaries[channel_id] = summary

    async def load_all_day_summaries(self) -> dict[str, str]:
        return dict(self.day_summaries)

    async def clear_day_summary(self, channel_id: str) -> None:
        self.day_summaries.pop(channel_id, None)

    async def append_sleep_unread(self, channel_id: str, event: UnifiedEvent, **_: Any) -> None:
        self.sleep_unread.setdefault(channel_id, []).append(event)

    async def load_all_sleep_unread(self) -> dict[str, list[UnifiedEvent]]:
        return {k: list(v) for k, v in self.sleep_unread.items()}

    async def clear_sleep_unread(self, channel_id: str) -> None:
        self.sleep_unread.pop(channel_id, None)


def _make_runtime(
    clock: MutableClock,
    *,
    router: RecordingRouter | None = None,
    gateway: FakeGateway | None = None,
    redis_cache: FakeRedisCache | None = None,
) -> tuple[EchoSeaRuntime, RecordingRouter, FakeGateway, FakeRedisCache]:
    r = router or RecordingRouter()
    gw = gateway or FakeGateway()
    rc = redis_cache or FakeRedisCache()
    storage = InMemoryStorage()
    prompts = PromptLoader(Path(__file__).resolve().parents[1] / "config" / "prompts")
    buf = SensoryBuffer()
    state = AgentState(
        circadian=CircadianConfig(),
        global_state=GlobalState(energy=75.0, last_updated_at=clock.now()),
    )
    sub = SubconsciousStream(router=r, storage=storage, clock=clock, prompts=prompts)
    spk = SpeakerEngine(
        router=r, storage=storage, gateway=gw, clock=clock, prompts=prompts, sensory_buffer=buf, typing_pause_fn=lambda _: __import__("asyncio").sleep(0)
    )
    dreamer = DreamConsolidator(router=r, storage=storage, clock=clock, prompts=prompts)
    rt = EchoSeaRuntime(
        gateway=gw,
        storage=storage,
        clock=clock,
        identity_resolver=IdentityResolver(storage=storage),
        sensory_buffer=buf,
        subconscious=sub,
        speaker=spk,
        feedback_observer=FeedbackObserver(router=r, storage=storage, clock=clock, prompts=prompts),
        dreamer=dreamer,
        router=r,
        redis_cache=rc,
        debounce_override=0.01,
    )
    return rt, r, gw, rc


# --- Part I: Prod Hotfixes ---
@pytest.mark.asyncio
async def test_send_sticker_uses_base64_and_handles_missing_file(tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append((action, params))
        return {"message_id": 777}

    clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=TZ))
    adapter = OneBotV11Adapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=fake_rpc,
    )

    # Missing file -> returns "" without raising or calling RPC
    missing_res = await adapter.send_sticker("group:1001", str(tmp_path / "nope.png"))
    assert missing_res == ""
    assert len(calls) == 0

    # Valid file -> sends base64://...
    img_path = tmp_path / "cat.png"
    raw = b"\x89PNG\r\n\x1a\nfake-sticker-bytes"
    img_path.write_bytes(raw)
    ok_res = await adapter.send_sticker("group:1001", str(img_path))
    assert ok_res == "777"
    assert len(calls) == 1
    action, params = calls[0]
    assert action == "send_group_msg"
    assert params["message"][0]["type"] == "image"
    assert params["message"][0]["data"]["file"] == f"base64://{base64.b64encode(raw).decode('ascii')}"


@pytest.mark.asyncio
async def test_snowluma_reaction_guards_non_digit_and_preserves_capability_on_oidb() -> None:
    mode = {"error": "OIDB error 51: invalid emoji"}
    rpc_count = {"n": 0}

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        rpc_count["n"] += 1
        raise RuntimeError(mode["error"])

    clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=TZ))
    adapter = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=fake_rpc,
    )

    # Non-numeric emoji_id is skipped before RPC
    await adapter.send_reaction("group:1001", "12345", "unmapped_emoji")
    assert rpc_count["n"] == 0
    assert adapter.capabilities.can_react_emoji is True

    # OIDB error 51 skips without permanently disabling can_react_emoji
    await adapter.send_reaction("group:1001", "12345", "999999")
    assert rpc_count["n"] == 1
    assert adapter.capabilities.can_react_emoji is True

    # Unsupported API error degrades can_react_emoji
    mode["error"] = "404 unknown action set_msg_emoji_like"
    await adapter.send_reaction("group:1001", "12345", "128")
    assert adapter.capabilities.can_react_emoji is False


def test_vision_default_timeout_is_20s(tmp_path: Path) -> None:
    empty_yaml = tmp_path / "models.yaml"
    empty_yaml.write_text("providers: {}\nchannels: {vision: {}}\n", encoding="utf-8")
    client = OpenAICompatVision(config_path=empty_yaml)
    _, _, _, _, timeout, _, _, _ = client._resolve_channel()  # noqa: SLF001
    assert timeout == 20.0


def test_bot_self_label_distinguishes_same_name_member() -> None:
    now = datetime(2026, 12, 15, 11, 0, tzinfo=TZ)
    gs = GlobalState(energy=80.0, last_updated_at=now)
    cs = ChannelState(channel_id="group:1001", last_updated_at=now)

    member_ev = UnifiedEvent(
        event_id="msg-1",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:1001",
        channel_type="group",
        timestamp=now - timedelta(minutes=2),
        sender=IdentitySnapshot(
            canonical_id="user-daidai-human",
            display_name="呆呆",
            primary_alias="呆呆",
            intimacy=0.5,
        ),
        text="我才是人类群友呆呆",
    )
    bot_ev = UnifiedEvent(
        event_id="bot-abc12345",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:1001",
        channel_type="group",
        timestamp=now - timedelta(minutes=1),
        sender=BOT_SNAPSHOT,
        text="哈哈撞名了",
    )

    sub_ctx = format_subconscious_context(
        now=now,
        global_state=gs,
        channel_state=cs,
        latest_events=[member_ev],
        recent_history=[member_ev, bot_ev],
        lessons=[],
        memes=[],
        world_items=[],
        persona_name="小呆呆",
    )
    assert "我(小呆呆): 哈哈撞名了" in sub_ctx
    assert "呆呆: 我才是人类群友呆呆" in sub_ctx


# --- Part II: Intra-Day Cumulative Context, KV Prefix Cache & Group Block Folding ---
@pytest.mark.asyncio
async def test_main_context_kv_prefix_stability_and_group_block_folding_and_dream_clear() -> None:
    clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=TZ))
    rt, _, _, rc = _make_runtime(clock)
    rt._group_fold_max_events = 10  # Low threshold for fast test

    # Push 12 group messages -> triggers half-block fold (6 folded -> 6 kept)
    for i in range(12):
        clock.advance(minutes=1)
        await rt.on_event(
            UnifiedEvent(
                event_id=f"g-{i}",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="group:2001",
                channel_type="group",
                timestamp=clock.now(),
                raw_meta={"display_name": f"群友{i % 3}"},
                text=f"聊天内容第{i}句",
            )
        )

    folded = await rt._maybe_fold_group_day_events("group:2001")
    assert folded is True
    assert len(rt._day_events["group:2001"]) == 6
    assert "group:2001" in rt._day_summaries
    assert len(rc.day_events["group:2001"]) == 6
    assert rc.day_summaries["group:2001"] == rt._day_summaries["group:2001"]

    # Verify KV prefix cache stability: appending 1 new event preserves exact prefix up to previous line
    gs = rt.state.global_state
    cs = rt.state.get_channel("group:2001", clock.now())
    evs_before = list(rt._day_events["group:2001"])
    ctx1 = format_main_context(
        now=clock.now(),
        global_state=gs,
        channel_state=cs,
        latest_events=[evs_before[-1]],
        day_events=evs_before,
        lessons=[],
        memes=[],
        world_items=[],
        day_summary=rt._day_summaries["group:2001"],
        persona_name="小呆呆",
    )
    clock.advance(minutes=5)
    new_ev = UnifiedEvent(
        event_id="g-12",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="group:2001",
        channel_type="group",
        timestamp=clock.now(),
        raw_meta={"display_name": "群友0"},
        text="追加新的一句",
    )
    evs_after = [*evs_before, new_ev]
    ctx2 = format_main_context(
        now=clock.now(),
        global_state=gs,
        channel_state=cs,
        latest_events=[new_ev],
        day_events=evs_after,
        lessons=[],
        memes=[],
        world_items=[],
        day_summary=rt._day_summaries["group:2001"],
        persona_name="小呆呆",
    )
    # Static persona + summary + earlier stream lines are strictly identical byte-for-byte
    prefix_anchor = "聊天内容第11句"
    assert ctx1.index(prefix_anchor) == ctx2.index(prefix_anchor)
    assert ctx1[: ctx1.index(prefix_anchor)] == ctx2[: ctx2.index(prefix_anchor)]
    assert ctx1.index("[今日较早对话摘要]") < ctx1.index("[今日完整对话流]") < ctx1.index("[当前时间与状态]")

    # Dreamer clears both day_events and day_summary in memory & Redis
    res = await rt.trigger_dream_now("group:2001")
    assert res["episodes_added"] == 1
    assert len(rt._day_events["group:2001"]) == 0
    assert "group:2001" not in rt._day_summaries
    assert "group:2001" not in rc.day_events
    assert "group:2001" not in rc.day_summaries


# --- Part III: True Sleep, Emergency Wakeup, Wake Catch-Up & Elastic Nap ---
@pytest.mark.asyncio
async def test_true_sleep_unread_and_morning_catchup_no_group_necropost() -> None:
    clock = MutableClock(datetime(2026, 12, 15, 2, 30, tzinfo=TZ))
    rt, router, gw, rc = _make_runtime(clock)

    tick1 = await rt.tick_circadian(force_wake_jitter=10)
    assert tick1["sleep_state"] == "sleeping"
    assert tick1["action"] == "enter_sleep"

    # 1) Unrelated group chatter during sleep
    await rt.on_event(
        UnifiedEvent(
            event_id="night-g-1",
            event_type=EventType.MESSAGE,
            platform="snowluma",
            channel_id="group:quiet",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"display_name": "夜猫A"},
            text="半夜吃泡面好香",
        )
    )
    # 2) Group message explicitly @ing bot during sleep
    await rt.on_event(
        UnifiedEvent(
            event_id="night-g-2",
            event_type=EventType.MENTION,
            platform="snowluma",
            channel_id="group:mentioned",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"display_name": "熟人B"},
            text="小呆呆明早记得看消息",
        )
    )
    # 3) Two DM messages during sleep (normal, non-emergency)
    for idx in range(2):
        await rt.on_event(
            UnifiedEvent(
                event_id=f"night-dm-{idx}",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="dm:9001",
                channel_type="dm",
                timestamp=clock.now(),
                raw_meta={"display_name": "老朋友"},
                text=f"睡了吗第{idx + 1}句",
            )
        )

    # Zero LLM calls & zero outbound bubbles while sleeping!
    assert len(router.calls) == 0
    assert len(gw.sent_bubbles) == 0
    assert len(rt._sleep_unread["group:quiet"]) == 1
    assert len(rt._sleep_unread["dm:9001"]) == 2
    assert len(rt._day_events["group:quiet"]) == 1

    # Advance clock to 08:45 (past 08:30 + 10m jitter) -> Morning wake-up catch-up!
    clock.set_time(datetime(2026, 12, 15, 8, 45, tzinfo=TZ))
    tick2 = await rt.tick_circadian()
    assert tick2["sleep_state"] == "awake"
    assert tick2["action"] == "morning_wake"
    assert "dm:9001" in tick2["caught_up_channels"]
    assert "group:mentioned" in tick2["caught_up_channels"]
    # Unrelated group chatter MUST NOT be necroposted!
    assert "group:quiet" not in tick2["caught_up_channels"]
    replied_cids = {b.channel_id for b in gw.sent_bubbles}
    assert replied_cids == {"dm:9001", "group:mentioned"}
    # Unread queue is cleared, while group:quiet remains in day_events for context
    assert len(rt._sleep_unread) == 0
    assert len(rt._day_events["group:quiet"]) == 1


@pytest.mark.asyncio
async def test_emergency_wakeup_high_intimacy_dm_burst() -> None:
    clock = MutableClock(datetime(2026, 12, 15, 2, 45, tzinfo=TZ))
    rt, _, _, _ = _make_runtime(clock)
    await rt.tick_circadian(force_wake_jitter=10)
    assert rt.state.global_state.sleep_state == "sleeping"

    close_friend = IdentitySnapshot(
        canonical_id="bestie-1",
        display_name="死党",
        primary_alias="死党",
        intimacy=0.85,
    )
    for i in range(3):
        clock.advance(seconds=20)
        await rt.on_event(
            UnifiedEvent(
                event_id=f"burst-{i}",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="dm:777",
                channel_type="dm",
                timestamp=clock.now(),
                sender=close_friend,
                text=f"醒醒啊{i}",
            )
        )
    # 3rd message within 2 minutes breaks sleep!
    assert rt.state.global_state.sleep_state == "awake"
    assert rt.state.global_state.had_late_night_today(clock.now()) is True


@pytest.mark.asyncio
async def test_elastic_nap_skip_when_energetic_and_trigger_when_tired() -> None:
    # Case 1: Energetic at 13:15 -> skip nap
    clock = MutableClock(datetime(2026, 12, 15, 13, 15, tzinfo=TZ))
    rt, _, _, _ = _make_runtime(clock)
    rt.state.global_state.energy = 82.0
    t_skip = await rt.tick_circadian(force_nap_minutes=45)
    assert t_skip["sleep_state"] == "awake"
    assert t_skip["action"] == "steady"

    # Case 2: Tired (energy < 55) + 24 morning group events -> enter 45m nap & micro-fold
    for i in range(24):
        rt._day_events.setdefault("group:morning", __import__("collections").deque(maxlen=500)).append(
            UnifiedEvent(
                event_id=f"m-{i}",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="group:morning",
                channel_type="group",
                timestamp=clock.now() - timedelta(minutes=60 - i),
                raw_meta={"display_name": "早起群友"},
                text=f"上午闲聊{i}",
            )
        )
    rt.state.global_state.energy = 45.0
    t_nap = await rt.tick_circadian(force_nap_minutes=45)
    assert t_nap["sleep_state"] == "napping"
    assert t_nap["action"] == "enter_nap"
    assert "group:morning" in t_nap["folded_channels"]
    assert len(rt._day_events["group:morning"]) == 12
    assert "group:morning" in rt._day_summaries

    # Advance 46 minutes -> wake up with groggy post-nap vibe
    clock.advance(minutes=46)
    t_wake = await rt.tick_circadian()
    assert t_wake["sleep_state"] == "awake"
    assert t_wake["action"] == "nap_wake"
    assert rt.state.global_state.is_just_woke_from_nap(clock.now()) is True
    cs = rt.state.get_channel("group:morning", clock.now())
    constraints = compile_constraints(rt.state.global_state, cs, is_direct_to_bot=True, now=clock.now())
    assert "刚午睡醒有点懵" in constraints.vibe_guidance()






