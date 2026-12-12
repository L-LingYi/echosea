"""Local interactive group-chat sandbox with virtual clock, /as, /advance, /state, /surf, /dream."""

import re
from datetime import datetime, timedelta, timezone

from echosea.cli.reporter import CaptureGateway
from echosea.cli.scenarios import seed_identities
from echosea.cognition import (
    DreamConsolidator,
    FeedbackObserver,
    IdentityResolver,
    PromptLoader,
    SensoryBuffer,
    SpeakerEngine,
    SubconsciousStream,
    WorldSenseEngine,
)
from echosea.domain.constraints import compile_constraints
from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import IdentityProfile, UtteranceFeedback
from echosea.domain.state import AgentState, GlobalState
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.mock_web import MockWebSense
from echosea.ports.clock import VirtualClock
from echosea.ports.llm import BrainRouter
from echosea.ports.web import FeedItem, WebSearchItem

TZ_CN = timezone(timedelta(hours=8))
_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$", re.IGNORECASE)


def parse_duration(spec: str) -> timedelta:
    """Parse durations like '35m', '6h', '90s', '2d', or bare minutes '15'."""
    match = _DURATION_RE.match(spec)
    if not match:
        raise ValueError(f"无法解析时长 '{spec}'，示例：35m / 6h / 90s")
    val = float(match.group(1))
    unit = (match.group(2) or "m").lower()
    scale = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return timedelta(seconds=val * scale)


def resolve_speaker_choice(
    token: str, profiles: list[IdentityProfile]
) -> tuple[str, str]:
    """Match speaker by primary alias, nickname, or platform uid."""
    cleaned = token.strip()
    for p in profiles:
        if p.matches_alias(cleaned):
            for bind_key in p.platform_bindings:
                if bind_key.startswith("cli:"):
                    return bind_key.split(":", 1)[1], p.primary_alias
        for bind_key in p.platform_bindings:
            if bind_key == f"cli:{cleaned}":
                return cleaned, p.primary_alias
    return f"uid_{cleaned}", cleaned


async def _noop_pause(_text: str) -> None:
    return None


async def run_interactive(router: BrainRouter, *, mode_label: str = "live") -> None:
    """Interactive local group chat sandbox for hands-on persona & cadence tuning."""
    clock = VirtualClock(datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN))
    storage = InMemoryStorage()
    profiles = seed_identities(clock.now())
    for profile in profiles:
        await storage.upsert_identity(profile)

    web = MockWebSense(
        search_fixtures={
            "赛博木鱼": [WebSearchItem(title="赛博木鱼", snippet="敲电子木鱼攒赛博功德的梗")]
        },
        feed_fixtures=[
            FeedItem(title="新游戏优化翻车", summary="PC版帧率跌到20还卖298", source="steam"),
            FeedItem(title="常规季度财报", summary="营收符合预期", source="news"),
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
    dreamer = DreamConsolidator(router=router, storage=storage, clock=clock, prompts=prompts)

    channel_id = "group-main"
    state = AgentState(global_state=GlobalState(energy=80.0, last_updated_at=clock.now()))
    current_uid, current_name = "uid_01", "01"
    msg_seq = 0
    last_monologue = "(尚未产生)"
    last_feedback_str = "(尚未复盘)"
    pending_utterance: UtteranceFeedback | None = None
    follow_ups: list[UnifiedEvent] = []
    session_events: list[UnifiedEvent] = []

    print(f"\n=== EchoSea v3 本地交互沙盒 ({mode_label}) ===")
    print("命令: /as <人名> | /advance <35m|6h> | /state | /surf | /dream | /quit\n")

    while True:
        try:
            line = input(f"[{clock.now().strftime('%H:%M')} | {current_name}] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n退出交互沙盒。")
            return
        if not line:
            continue
        if line == "/quit":
            return
        if line.startswith("/as "):
            current_uid, current_name = resolve_speaker_choice(line[4:], profiles)
            print(f"  -> 切换发言人：{current_name} ({current_uid})")
            continue
        if line.startswith("/advance "):
            try:
                delta = parse_duration(line[9:])
            except ValueError as err:
                print(f"  -> {err}")
                continue
            clock.advance(seconds=delta.total_seconds())
            ch = state.get_channel(channel_id, clock.now())
            if pending_utterance is not None and (clock.now() - pending_utterance.created_at) >= timedelta(minutes=3):
                graded = await observer.evaluate(
                    utterance=pending_utterance, follow_up_events=follow_ups, state=state
                )
                last_feedback_str = f"{graded.outcome.value} (battery {graded.delta_battery:+.0f})"
                pending_utterance, follow_ups = None, []
            hot = "热聊中" if ch.is_in_active_thread(clock.now()) else "已冷却"
            print(
                f"  -> 时间推进至 {clock.now().strftime('%m-%d %H:%M')} | "
                f"energy={state.global_state.energy:.0f}, battery={ch.social_battery:.0f}, "
                f"热聊窗口={hot} | 最近反馈={last_feedback_str}"
            )
            continue
        if line == "/state":
            ch = state.get_channel(channel_id, clock.now())
            c = compile_constraints(state.global_state, ch, is_direct_to_bot=False)
            hot = "是" if ch.is_in_active_thread(clock.now()) else "否"
            print(
                f"  -> energy={state.global_state.energy:.0f} | mood={ch.mood:+.2f} | "
                f"battery={ch.social_battery:.0f} | 热聊窗口={hot} | vibe={c.vibe.value} ({c.vibe_guidance()})\n"
                f"     最近独白: {last_monologue}\n"
                f"     最近反馈: {last_feedback_str}"
            )
            continue
        if line == "/surf":
            items = await world.idle_surf(channel_id=channel_id, global_state=state.global_state, sources=["steam"])
            thoughts = await storage.list_active_thoughts(channel_id, clock.now())
            print(f"  -> 冲浪完成：新增世界印象 {len(items)} 条，当前余韵念头 {len(thoughts)} 条")
            for it in items:
                print(f"     [见闻] {it.topic}: {it.subjective_take}")
            for th in thoughts[:2]:
                print(f"     [念头] {th.thought_text}")
            continue
        if line == "/dream":
            rep = await dreamer.consolidate(channel_id=channel_id, day_events=session_events)
            print(f"  -> 做梦完成：情景印象 +{len(rep.episodes_added)}，余韵念头 +{len(rep.thoughts_added)}，清理死梗 {rep.pruned_memes}")
            for ep in rep.episodes_added:
                print(f"     [印象] {ep.summary} (证据: {ep.source_excerpt})")
            for th in rep.thoughts_added:
                print(f"     [念头] {th.thought_text}")
            continue

        msg_seq += 1
        raw = UnifiedEvent(
            event_id=f"repl-{msg_seq}", event_type=EventType.MESSAGE, platform="cli",
            channel_id=channel_id, channel_type="group", timestamp=clock.now(),
            text=line, raw_meta={"platform_user_id": current_uid},
        )
        enriched = await resolver.enrich(raw, display_name=current_name)
        session_events.append(enriched)
        if pending_utterance is not None:
            follow_ups.append(enriched)
        buf.push(enriched)
        batch = buf.drain(channel_id)
        assert batch is not None

        thought, ctx = await sub.process(batch, state)
        last_monologue = f"{thought.monologue} (intent={thought.intent})"
        print(f"  [内心独白] {last_monologue}")
        if thought.intent == "speak":
            res = await speaker.speak(batch=batch, thought=thought, formatted_context=ctx, state=state)
            pending_utterance, follow_ups = res.feedback_record, []
            for b in res.sent_bubbles:
                print(f"  [小呆呆] {b}")
        else:
            print("  [小呆呆] (保持沉默)")
