"""Local CLI replay runner for EchoSea v3 Stage 1 (--mock / --live)."""

import argparse
import asyncio
import sys
from datetime import timedelta

from echosea.cli.interactive import run_interactive
from echosea.cli.mock_brain import MockBrainRouter
from echosea.cli.reporter import CaptureGateway, ScenarioOutcome, print_report
from echosea.cli.scenarios import (
    ReplayScenario,
    ScenarioEventSpec,
    build_gaokao_scenarios,
    seed_identities,
)
from echosea.cognition import (
    FeedbackObserver,
    IdentityResolver,
    PromptLoader,
    SensoryBuffer,
    SpeakerEngine,
    SubconsciousStream,
    ToolResponseSession,
    WorldSenseEngine,
)
from echosea.cognition.speaker import BOT_SNAPSHOT
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, UtteranceFeedback
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.mock_web import MockWebSense
from echosea.infra.router import OpenAICompatRouter
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import BrainRouter
from echosea.ports.web import FeedItem, WebSearchItem


async def _noop_pause(_text: str) -> None:
    return None


async def _run_special_scenario(
    sc: ReplayScenario,
    *,
    clock: VirtualClock,
    storage: InMemoryStorage,
    gw: CaptureGateway,
    world: WorldSenseEngine,
    observer: FeedbackObserver,
    state: AgentState,
) -> ScenarioOutcome | None:
    ch = state.get_channel(sc.channel_id, clock.now())

    if sc.expected_intent == "fallback":
        async def _timeout_tool() -> list[str]:
            await asyncio.sleep(0.2)
            return []

        async with ToolResponseSession(gateway=gw, channel_id=sc.channel_id) as sess:
            await sess.send_filler("等我翻翻最近的游戏单子")
            await sess.run_tool(_timeout_tool(), timeout_seconds=0.02)

        texts = [b.text for b in gw.bubbles]
        passed = sess.result.filler_sent and sess.result.fallback_sent and len(texts) == 2
        return ScenarioOutcome(
            sc.id,
            sc.title,
            passed,
            monologue="去搜一下游戏单子，结果卡超时了",
            state_summary=f"energy={state.global_state.energy:.0f} | mode=tool_two_phase",
            bubbles=texts,
            feedback_summary=f"error={sess.result.error_reason}, fallback_sent={sess.result.fallback_sent}",
        )

    if sc.expected_intent == "surf":
        items = await world.idle_surf(
            channel_id=sc.channel_id, global_state=state.global_state, sources=["steam"]
        )
        thoughts = await storage.list_active_thoughts(sc.channel_id, clock.now())
        passed = len(items) == 1 and len(gw.bubbles) == 0
        return ScenarioOutcome(
            sc.id,
            sc.title,
            passed,
            monologue=items[0].subjective_take if items else "(无感跳过)",
            state_summary=f"energy={state.global_state.energy:.0f} | mode=idle_surf",
            bubbles=[],
            feedback_summary=f"world_items={len(items)}, lingering_thoughts={len(thoughts)}, broadcast=0",
        )

    if sc.expected_intent == "neutral_end":
        utt = UtteranceFeedback(
            utterance_id="utt-gn",
            channel_id=sc.channel_id,
            bot_bubbles=["晚安，快睡吧"],
            inner_monologue="大家都散了，我也撤",
            state_snapshot={"energy": sc.initial_energy, "social_battery": sc.initial_battery},
            created_at=clock.now(),
        )
        clock.advance(minutes=10)
        graded = await observer.evaluate(utterance=utt, follow_up_events=[], state=state)
        passed = graded.outcome == FeedbackOutcome.NEUTRAL_END and graded.delta_battery == 0.0
        return ScenarioOutcome(
            sc.id,
            sc.title,
            passed,
            monologue=utt.inner_monologue,
            state_summary=f"energy={state.global_state.energy:.0f} | battery={ch.social_battery:.0f}",
            bubbles=utt.bot_bubbles,
            feedback_summary=f"outcome={graded.outcome.value}, delta_battery={graded.delta_battery:+.0f}",
        )
    return None


async def run_scenario(sc: ReplayScenario, router: BrainRouter) -> ScenarioOutcome:
    clock = VirtualClock(sc.start_time)
    storage = InMemoryStorage()
    for profile in seed_identities(clock.now()):
        await storage.upsert_identity(profile)
    for ep in sc.seed_episodes:
        await storage.add_episodic_memory(ep)

    web = MockWebSense(
        search_fixtures={
            "冷气回潮补丁": [
                WebSearchItem(
                    title="冷气回潮补丁热修事故",
                    snippet="昨晚某联机游戏紧急热修，修完后全服角色待机都会原地发抖打喷嚏的离谱Bug",
                )
            ]
        },
        feed_fixtures=[
            FeedItem(title="新游戏优化翻车", summary="PC版帧率跌到20", source="steam"),
            FeedItem(title="季度财报汇总", summary="常规财务数据", source="news"),
        ],
    )
    prompts, buf, gw = PromptLoader(), SensoryBuffer(), CaptureGateway()
    resolver = IdentityResolver(storage)
    world = WorldSenseEngine(web=web, router=router, storage=storage, clock=clock, prompts=prompts)
    sub = SubconsciousStream(router=router, storage=storage, clock=clock, prompts=prompts, world_sense=world)
    speaker = SpeakerEngine(
        router=router, gateway=gw, storage=storage, sensory_buffer=buf,
        clock=clock, prompts=prompts, typing_pause_fn=_noop_pause,
    )
    observer = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)

    state = AgentState(global_state=GlobalState(energy=sc.initial_energy, last_updated_at=clock.now()))
    ch = state.get_channel(sc.channel_id, clock.now())
    ch.social_battery = sc.initial_battery

    special = await _run_special_scenario(
        sc, clock=clock, storage=storage, gw=gw, world=world, observer=observer, state=state
    )
    if special is not None:
        return special

    async def _make_event(spec: ScenarioEventSpec, idx: int) -> UnifiedEvent:
        ev_time = sc.start_time + timedelta(minutes=spec.offset_minutes)
        clock.set(ev_time)
        if spec.is_bot:
            ch.mark_active_thread(ev_time, window_seconds=180)
            return UnifiedEvent(
                event_id=f"{sc.id}-p{idx}", event_type=EventType.MESSAGE, platform="cli",
                channel_id=sc.channel_id, channel_type=sc.channel_type, timestamp=ev_time,
                sender=BOT_SNAPSHOT, text=spec.text,
            )
        raw = UnifiedEvent(
            event_id=f"{sc.id}-e{idx}", event_type=spec.event_type, platform="cli",
            channel_id=sc.channel_id, channel_type=sc.channel_type, timestamp=ev_time,
            text=spec.text, raw_meta={"platform_user_id": spec.platform_user_id},
        )
        return await resolver.enrich(raw, display_name=spec.display_name)

    for i, pre in enumerate(sc.prelude_events):
        ev = await _make_event(pre, i)
        if pre.is_bot:
            buf.record_bot_utterance(ev)
        else:
            buf.push(ev)
            buf.drain(sc.channel_id)

    assert sc.trigger_event is not None
    trig = await _make_event(sc.trigger_event, 99)
    buf.push(trig)
    batch = buf.drain(sc.channel_id)
    assert batch is not None

    thought, ctx = await sub.process(batch, state)
    ch_now = state.get_channel(sc.channel_id, clock.now())
    constraints = compile_constraints(
        state.global_state, ch_now, is_direct_to_bot=trig.is_direct_to_bot()
    )

    sent_bubbles: list[str] = []
    fb_summary = "未发言（无反馈周期）"
    mistake_graded = None
    if sc.evaluate_prelude_as_mistake and sc.prelude_events:
        prior = UtteranceFeedback(
            utterance_id=f"utt-pre-{sc.id}", channel_id=sc.channel_id,
            bot_bubbles=[sc.prelude_events[-1].text], inner_monologue="顺口提一句",
            state_snapshot={"energy": sc.initial_energy}, created_at=sc.start_time,
        )
        mistake_graded = await observer.evaluate(utterance=prior, follow_up_events=[trig], state=state)
        fb_summary = f"outcome={mistake_graded.outcome.value}, delta_battery={mistake_graded.delta_battery:+.0f}, lesson={mistake_graded.lesson_note}"

    if thought.intent == "speak":
        res = await speaker.speak(batch=batch, thought=thought, formatted_context=ctx, state=state)
        sent_bubbles = res.sent_bubbles
        if res.feedback_record is not None and mistake_graded is None:
            follow_ups = [await _make_event(f, 200 + j) for j, f in enumerate(sc.follow_up_events)]
            clock.advance(minutes=4)
            graded = await observer.evaluate(
                utterance=res.feedback_record, follow_up_events=follow_ups, state=state
            )
            fb_summary = f"outcome={graded.outcome.value}, delta_battery={graded.delta_battery:+.0f}"

    joined_out = "".join(sent_bubbles)
    joined_all = thought.monologue + " " + joined_out
    passed = (thought.intent in ("speak", "silent")) if sc.expected_intent == "speak_or_silent" else (thought.intent == sc.expected_intent)
    if sc.expected_intent == "speak":
        passed = passed and bool(sent_bubbles)
    if sc.require_silent_search:
        passed = passed and len(web.search_calls) >= 1
        fb_summary = f"silent_search={web.search_calls} | " + fb_summary
    if sc.evaluate_prelude_as_mistake:
        passed = passed and mistake_graded is not None and mistake_graded.outcome == FeedbackOutcome.AWKWARD_CORRECTION and bool(mistake_graded.lesson_note)
    if sc.must_mention_any:
        passed = passed and any(k in joined_all for k in sc.must_mention_any)
    if sc.must_not_mention:
        passed = passed and all(k not in joined_out for k in sc.must_not_mention)

    state_summary = (
        f"energy={state.global_state.energy:.0f} | mood={ch_now.mood:+.2f} | "
        f"battery={ch_now.social_battery:.0f} | vibe={constraints.vibe.value}"
    )
    return ScenarioOutcome(
        sc.id, sc.title, passed, thought.monologue, state_summary,
        sent_bubbles, fb_summary, f"intent={thought.intent}, reason={thought.reason}",
    )


async def run_suite(router: BrainRouter) -> list[ScenarioOutcome]:
    return [await run_scenario(sc, router) for sc in build_gaokao_scenarios()]


def main() -> int:
    parser = argparse.ArgumentParser(description="EchoSea v3 Stage 1 Replay CLI")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="Offline MockBrainRouter (default)")
    mode.add_argument("--live", action="store_true", help="Live OpenAI-compat API via config/models.yaml")
    parser.add_argument("--interactive", action="store_true", help="Launch local interactive chat REPL")
    args = parser.parse_args()

    if args.interactive:
        use_live = not args.mock
        router = OpenAICompatRouter() if use_live else MockBrainRouter()
        asyncio.run(run_interactive(router, mode_label="live" if use_live else "mock"))
        return 0
    router: BrainRouter = OpenAICompatRouter() if args.live else MockBrainRouter()
    outcomes = asyncio.run(run_suite(router))
    print_report(outcomes)
    return 0 if all(o.passed for o in outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
