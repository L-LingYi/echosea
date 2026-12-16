"""Stage 5.2 tests: hot-thread sleep deferral, acquaintance strong wakeup, auto-identity, instant alias refresh,
unicode emoji map, speak-cancel logging, lingering thoughts trigger, dreamer memes/proposals/identity updates, and soft memory decay.
"""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from echosea.app.runtime import EchoSeaRuntime
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import EpisodicMemory, IdentityProfile, LingeringThought
from echosea.domain.state import AgentState, CircadianConfig, GlobalState
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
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
        return str(2000 + len(self.sent_bubbles))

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


class ScriptedRouter(BrainRouter):
    def __init__(self, *, dream_json: dict | None = None, main_text: str = "嗯嗯收到了") -> None:
        self.calls: list[LLMRequest] = []
        self.dream_json = dream_json
        self.main_text = main_text

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        if req.channel == BrainChannel.SUBCONSCIOUS:
            return LLMResponse(
                text='{"monologue":"回一句","intent":"speak","reason":"test","urge_delta":5}',
                parsed_json={"monologue": "回一句", "intent": "speak", "reason": "test", "urge_delta": 5},
                model="mock",
            )
        if req.channel == BrainChannel.DREAM:
            payload = self.dream_json or {
                "episodes": [
                    {
                        "summary": "樱花澄清自己是男生，大家笑成一团",
                        "source_excerpt": "樱花：我都说了我是男的",
                        "mood_tags": ["搞笑"],
                        "importance": 0.65,
                    }
                ],
                "lingering_thoughts": [
                    {
                        "thought_text": "下次别再把樱花喊成小姐姐了",
                        "evidence_excerpt": "樱花：我都说了我是男的",
                        "mood_affinity": "relaxed",
                    }
                ],
                "dynamic_memes": [
                    {
                        "phrase": "赛博认亲",
                        "kind": "meme",
                        "meaning_and_vibe": "群里认错性别后互相调侃的梗",
                        "source_excerpt": "大型赛博认亲现场",
                    }
                ],
                "identity_updates": [
                    {
                        "target_alias": "樱花",
                        "fact_note": "男生，常被误认成女生",
                        "new_nickname": "花哥",
                        "source_excerpt": "樱花：我都说了我是男的",
                    }
                ],
                "core_proposal": {
                    "proposed_change": "记人时优先核对档案备注，别凭头像猜性别",
                    "rationale": "今天认错熟人性别闹了小尴尬",
                    "source_excerpt": "樱花：我都说了我是男的",
                },
            }
            return LLMResponse(text="", parsed_json=payload, model="gemini-4-argon")
        return LLMResponse(text=self.main_text, model="gemini-4-argon")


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
    router: ScriptedRouter | None = None,
) -> tuple[EchoSeaRuntime, ScriptedRouter, FakeGateway, InMemoryStorage, FakeRedisCache]:
    r = router or ScriptedRouter()
    gw = FakeGateway()
    rc = FakeRedisCache()
    storage = InMemoryStorage()
    prompts = PromptLoader(Path(__file__).resolve().parents[1] / "config" / "prompts")
    buf = SensoryBuffer()
    state = AgentState(
        circadian=CircadianConfig(),
        global_state=GlobalState(energy=75.0, last_updated_at=clock.now()),
    )
    sub = SubconsciousStream(router=r, storage=storage, clock=clock, prompts=prompts)
    spk = SpeakerEngine(
        router=r,
        storage=storage,
        gateway=gw,
        clock=clock,
        prompts=prompts,
        sensory_buffer=buf,
        typing_pause_fn=lambda _: __import__("asyncio").sleep(0),
    )
    fb = FeedbackObserver(router=r, storage=storage, clock=clock, prompts=prompts)
    dreamer = DreamConsolidator(router=r, storage=storage, clock=clock, prompts=prompts)
    rt = EchoSeaRuntime(
        gateway=gw,
        storage=storage,
        clock=clock,
        identity_resolver=IdentityResolver(storage=storage),
        sensory_buffer=buf,
        subconscious=sub,
        speaker=spk,
        feedback_observer=fb,
        dreamer=dreamer,
        state=state,
        router=r,
        redis_cache=rc,
        debounce_override=0.01,
    )
    return rt, r, gw, storage, rc


# --- 1. Hot-thread sleep deferral & layered acquaintance wakeup ---
@pytest.mark.asyncio
async def test_hot_thread_defers_sleep_and_enters_after_quiet() -> None:
    clock = MutableClock(datetime(2026, 12, 16, 2, 30, tzinfo=TZ))
    rt, _, _, _, _ = _make_runtime(clock)
    ch = rt.state.get_channel("group:100", clock.now())
    ch.mark_active_thread(clock.now(), window_seconds=180)

    # At 02:30 with active hot thread -> defer sleep instead of cutting off
    t1 = await rt.tick_circadian(force_wake_jitter=8)
    assert t1["action"] == "defer_sleep"
    assert t1["sleep_state"] == "awake"
    assert rt.state.global_state.sleep_defer_until is not None

    # Still within 12-min quiet buffer -> stay awake
    clock.advance(minutes=10)
    t2 = await rt.tick_circadian(force_wake_jitter=8)
    assert t2["action"] == "defer_sleep"
    assert t2["sleep_state"] == "awake"

    # Past active_thread + 12m quiet buffer -> enter sleep cleanly
    clock.advance(minutes=10)
    t3 = await rt.tick_circadian(force_wake_jitter=8)
    assert t3["action"] == "enter_sleep"
    assert t3["sleep_state"] == "sleeping"


@pytest.mark.asyncio
async def test_sleep_stranger_ignored_vs_acquaintance_strong_wakeup() -> None:
    clock = MutableClock(datetime(2026, 12, 16, 3, 15, tzinfo=TZ))
    rt, router, gw, storage, _ = _make_runtime(clock)

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-sakura",
            primary_alias="樱花",
            platform_bindings={"snowluma:55501": "樱花"},
            intimacy=0.65,
            updated_at=clock.now(),
        )
    )
    await rt.tick_circadian(force_wake_jitter=10)
    assert rt.state.global_state.sleep_state == "sleeping"

    # Unprofiled stranger @ing during sleep -> sleeps through (buffered, 0 replies)
    await rt.on_event(
        UnifiedEvent(
            event_id="stranger-at",
            event_type=EventType.MENTION,
            platform="snowluma",
            channel_id="group:100",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"platform_user_id": "99999", "display_name": "路人甲"},
            text="小呆呆帮我写周报",
        )
    )
    assert len(rt._sleep_unread.get("group:100", [])) == 1
    assert len(router.calls) == 0

    # Profiled acquaintance @ing during sleep -> breaks sleep with groggy vibe & late-night mark!
    await rt.on_event(
        UnifiedEvent(
            event_id="acq-at",
            event_type=EventType.MENTION,
            platform="snowluma",
            channel_id="group:100",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"platform_user_id": "55501", "display_name": "樱花"},
            text="小呆呆睡没睡呀",
        )
    )
    assert rt.state.global_state.is_sleep_interrupted(clock.now()) is True
    assert rt.state.global_state.had_late_night_today(clock.now()) is True
    cs = rt.state.get_channel("group:100", clock.now())
    vibe = compile_constraints(rt.state.global_state, cs, is_direct_to_bot=True, now=clock.now()).vibe_guidance()
    assert "半梦半醒" in vibe

    outcome = await rt.process_channel_now("group:100")
    assert outcome == "speak"
    assert len(gw.sent_bubbles) == 1


# --- 2. Progressive auto-identity & instant alias refresh ---
@pytest.mark.asyncio
async def test_progressive_auto_identity_and_instant_alias_refresh() -> None:
    clock = MutableClock(datetime(2026, 12, 16, 14, 0, tzinfo=TZ))
    rt, _, _, storage, rc = _make_runtime(clock)

    # First 4 valid messages from stranger -> still unprofiled
    for i in range(4):
        clock.advance(minutes=1)
        await rt.on_event(
            UnifiedEvent(
                event_id=f"u-{i}",
                event_type=EventType.MESSAGE,
                platform="snowluma",
                channel_id="group:200",
                channel_type="group",
                timestamp=clock.now(),
                raw_meta={"platform_user_id": "88001", "display_name": "新群友阿明"},
                text=f"大家好啊第{i+1}句",
            )
        )
    assert await storage.resolve_identity("snowluma", "88001") is None

    # 5th valid message -> auto-creates low-intimacy profile (intimacy=0.25)
    clock.advance(minutes=1)
    await rt.on_event(
        UnifiedEvent(
            event_id="u-4",
            event_type=EventType.MESSAGE,
            platform="snowluma",
            channel_id="group:200",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"platform_user_id": "88001", "display_name": "新群友阿明"},
            text="第五句混个脸熟",
        )
    )
    prof = await storage.resolve_identity("snowluma", "88001")
    assert prof is not None
    assert prof.primary_alias == "新群友阿明"
    assert prof.intimacy == 0.25

    # Edit primary_alias & refresh -> immediately reflected in memory, Redis, and main context!
    prof.primary_alias = "明明"
    await storage.upsert_identity(prof)
    updated_cnt = await rt.refresh_identity_alias_in_history(prof)
    assert updated_cnt >= 5
    assert all(
        ev.sender is not None and ev.sender.primary_alias == "明明"
        for ev in rt._day_events["group:200"]
    )
    assert all(
        ev.sender is not None and ev.sender.primary_alias == "明明"
        for ev in rc.day_events["group:200"]
    )


# --- 3. Unicode emoji -> QQ numeric ID mapping ---
@pytest.mark.asyncio
async def test_unicode_emoji_mapped_to_qq_numeric_id() -> None:
    sent: list[dict[str, Any]] = []

    async def fake_rpc(action: str, params: dict[str, Any]) -> dict[str, Any]:
        sent.append(params)
        return {}

    clock = MutableClock(datetime(2026, 12, 16, 15, 0, tzinfo=TZ))
    adapter = SnowLumaAdapter(
        http_base_url="http://127.0.0.1:3000",
        clock=clock,
        guard=QQGuard(clock=clock),
        rpc_transport=fake_rpc,
    )

    await adapter.send_reaction("group:100", "1001", "😂")
    await adapter.send_reaction("group:100", "1002", "😄")
    await adapter.send_reaction("group:100", "1003", "❤️")
    assert [p["emoji_id"] for p in sent] == ["182", "14", "66"]


# --- 4. Speak cancellation observability ---
@pytest.mark.asyncio
async def test_speak_cancel_logs_explicit_reason(caplog: pytest.LogCaptureFixture) -> None:
    clock = MutableClock(datetime(2026, 12, 16, 16, 0, tzinfo=TZ))
    rt, _, _, _, _ = _make_runtime(clock, router=ScriptedRouter(main_text=""))
    caplog.set_level(logging.INFO, logger="echosea.runtime")

    await rt.on_event(
        UnifiedEvent(
            event_id="cancel-1",
            event_type=EventType.MENTION,
            platform="snowluma",
            channel_id="group:300",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"platform_user_id": "10001", "display_name": "测试员"},
            text="小呆呆说句话",
        )
    )
    await rt.process_channel_now("group:300")
    assert any("[发言取消]" in rec.message and "empty_model_output" in rec.message for rec in caplog.records)


# --- 5. Lingering thoughts stimulus trigger + Dreamer memes/proposals/identity updates + soft decay ---
@pytest.mark.asyncio
async def test_lingering_thought_trigger_and_dreamer_full_evolution() -> None:
    clock = MutableClock(datetime(2026, 12, 16, 17, 0, tzinfo=TZ))
    rt, router, gw, storage, _ = _make_runtime(clock)

    await storage.upsert_identity(
        IdentityProfile(
            canonical_id="u-sakura",
            primary_alias="樱花",
            platform_bindings={"snowluma:55501": "樱花"},
            intimacy=0.70,
            profile_summary="老群友",
            updated_at=clock.now(),
        )
    )

    # Seed an active lingering thought about 樱花
    th = LingeringThought(
        thought_id="lt-sakura-1",
        channel_id="group:400",
        thought_text="想起樱花上次说想买的新键盘",
        evidence_excerpt="樱花：最近看上一把客制化键盘",
        created_at=clock.now() - timedelta(hours=4),
        expires_at=clock.now() + timedelta(hours=20),
    )
    await storage.add_lingering_thought(th)

    # Message mentions 键盘 -> injects lingering thought into main prompt & marks used_at after send
    await rt.on_event(
        UnifiedEvent(
            event_id="trig-1",
            event_type=EventType.MESSAGE,
            platform="snowluma",
            channel_id="group:400",
            channel_type="group",
            timestamp=clock.now(),
            raw_meta={"platform_user_id": "55501", "display_name": "樱花"},
            text="新键盘终于发货了",
        )
    )
    await rt.process_channel_now("group:400")
    main_calls = [c for c in router.calls if c.channel == BrainChannel.MAIN]
    assert len(main_calls) == 1
    assert "想起樱花上次说想买的新键盘" in main_calls[0].user_prompt
    # Marked used_at so it won't fire again
    active_after = await storage.list_active_thoughts("group:400", clock.now())
    assert len(active_after) == 0

    # Seed two >14-day old memories: 1 ordinary (importance=0.5) & 1 milestone (importance=0.9)
    old_ts = clock.now() - timedelta(days=20)
    await storage.add_episodic_memory(
        EpisodicMemory(
            memory_id="ep-old-normal",
            channel_id="group:400",
            summary="2026-11-26 18:30 大家聊到花了299元买键盘很值",
            source_excerpt="花了299元买键盘很值",
            mood_tags=["开心"],
            importance=0.5,
            created_at=old_ts,
        )
    )
    await storage.add_episodic_memory(
        EpisodicMemory(
            memory_id="ep-old-milestone",
            channel_id="group:400",
            summary="群主生日大家一起合唱生日歌",
            source_excerpt="生日快乐！",
            mood_tags=["温暖"],
            importance=0.9,
            created_at=old_ts,
        )
    )

    # Trigger Dreamer -> verify dynamic_memes, core_proposal, identity_updates, and soft decay!
    res = await rt.trigger_dream_now("group:400")
    assert res["episodes_added"] == 1
    assert res["memes_added"] == 1
    assert res["proposals_added"] == 1
    assert res["identity_updates_applied"] == 1
    assert res["decayed_memories"] == 1

    memes = await storage.list_active_memes("group:400", min_vitality=0.0)
    assert any(m.phrase == "赛博认亲" for m in memes)

    props = await storage.list_proposals(status="approved")
    assert len(props) == 1
    assert "核对档案备注" in props[0].proposed_change

    sakura = await storage.get_identity("u-sakura")
    assert sakura is not None
    assert "男生，常被误认成女生" in sakura.profile_summary
    assert "花哥" in sakura.nicknames
    assert sakura.primary_alias == "樱花"  # Never overwritten!
    assert sakura.intimacy == 0.70  # Never overwritten!

    eps = await storage.list_recent_episodes("group:400", limit=10, include_cross_channel=False)
    by_id = {e.memory_id: e for e in eps}
    assert by_id["ep-old-normal"].summary.startswith("模糊印象：")
    assert "299元" not in by_id["ep-old-normal"].summary
    assert by_id["ep-old-milestone"].summary == "群主生日大家一起合唱生日歌"  # Milestone exempted!
