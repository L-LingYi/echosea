"""Main speaker module with hardened JSON parsing, warm-highlight self-evolution, and barge-in."""

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBatch, SensoryBuffer
from echosea.cognition.subconscious import SubconsciousThought
from echosea.domain.constraints import HardConstraints, compile_constraints
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, UtteranceFeedback
from echosea.domain.post_filter import FilterReport, enforce_bubble_constraints
from echosea.domain.state import AgentState
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort, OutgoingBubble
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

BOT_SNAPSHOT = IdentitySnapshot(
    canonical_id="bot-daidai",
    display_name="小呆呆",
    primary_alias="小呆呆",
    known_aliases=["呆呆", "小肥鱼"],
    intimacy=1.0,
)


@dataclass
class SpeakResult:
    sent_bubbles: list[str] = field(default_factory=list)
    used_meme_ids: list[str] = field(default_factory=list)
    interrupted: bool = False
    dropped_by_barge_in: list[str] = field(default_factory=list)
    filter_report: FilterReport | None = None
    constraints: HardConstraints | None = None
    feedback_record: UtteranceFeedback | None = None
    raw_text: str = ""


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _parse_speaker_json(raw: str, parsed: dict | None) -> tuple[list[str], list[str]]:
    """Parse single JSON object, single JSON array, or multi-line JSON arrays/objects."""
    if isinstance(parsed, dict):
        bubbles = [str(b) for b in parsed.get("bubbles", []) if str(b).strip()]
        meme_ids = [str(m) for m in parsed.get("used_meme_ids", []) if str(m).strip()]
        return bubbles, meme_ids

    cleaned = _strip_code_fence(raw)
    if not cleaned:
        return [], []

    # 1) Try whole-payload JSON (dict or list)
    try:
        loaded = json.loads(cleaned)
        if isinstance(loaded, dict):
            return (
                [str(b) for b in loaded.get("bubbles", []) if str(b).strip()],
                [str(m) for m in loaded.get("used_meme_ids", []) if str(m).strip()],
            )
        if isinstance(loaded, list):
            return ([str(b) for b in loaded if str(b).strip()], [])
    except json.JSONDecodeError:
        pass

    # 2) Recover line-by-line JSON arrays/objects (e.g. '["a"]\n["b"]')
    recovered: list[str] = []
    meme_ids: list[str] = []
    for line in cleaned.splitlines():
        ln = line.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, list):
                recovered.extend(str(x) for x in obj if str(x).strip())
            elif isinstance(obj, dict):
                recovered.extend(str(x) for x in obj.get("bubbles", []) if str(x).strip())
                meme_ids.extend(str(m) for m in obj.get("used_meme_ids", []) if str(m).strip())
            elif isinstance(obj, str) and obj.strip():
                recovered.append(obj.strip())
        except json.JSONDecodeError:
            # Plain text line only if it does not look like broken JSON syntax
            if not (ln.startswith(("[", "{")) or ln.endswith(("]", "}"))):
                recovered.append(ln)
    return recovered, meme_ids


class SpeakerEngine:
    """Generates natural multi-bubble speech with safety guards and barge-in."""

    def __init__(
        self,
        *,
        router: BrainRouter,
        gateway: GatewayPort,
        storage: StoragePort,
        sensory_buffer: SensoryBuffer,
        clock: Clock,
        prompts: PromptLoader,
        typing_pause_fn: Callable[[str], Awaitable[None]] | None = None,
        persona_name: str = "小呆呆",
        self_aliases: list[str] | None = None,
    ) -> None:
        self._router = router
        self._gateway = gateway
        self._storage = storage
        self._buffer = sensory_buffer
        self._clock = clock
        self._prompts = prompts
        self._typing_pause = typing_pause_fn or self._default_pause
        aliases = [a for a in (self_aliases or ["呆呆"]) if a != persona_name]
        self._bot_snapshot = IdentitySnapshot(
            canonical_id="bot-daidai",
            display_name=persona_name,
            primary_alias=persona_name,
            known_aliases=aliases,
            intimacy=1.0,
        )

    async def _default_pause(self, bubble: str) -> None:
        await asyncio.sleep(min(1.8, 0.35 + len(bubble) * 0.04))

    async def speak(
        self,
        *,
        batch: SensoryBatch,
        thought: SubconsciousThought,
        formatted_context: str,
        state: AgentState,
    ) -> SpeakResult:
        now = self._clock.now()
        ch_state = state.get_channel(batch.channel_id, now)
        is_direct = any(e.is_direct_to_bot() for e in batch.events)
        constraints = compile_constraints(
            state.global_state, ch_state, is_direct_to_bot=is_direct
        )

        system_prompt = self._prompts.load(
            "speaker", vibe_guidance=constraints.vibe_guidance()
        )
        highlights = await self._storage.list_warm_highlights(batch.channel_id, limit=3)
        hl_block = ""
        if highlights:
            samples = "\n".join(f"- {' / '.join(h.bot_bubbles)}" for h in highlights)
            hl_block = f"\n\n[近期高光语感（群里反响不错的自然说法）]\n{samples}"

        user_prompt = f"[此刻内心独白]\n{thought.monologue}{hl_block}\n\n{formatted_context}"

        resp = await self._router.complete(
            LLMRequest(
                channel=BrainChannel.MAIN,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=constraints.max_json_tokens,
                temperature=0.85,
                expect_json=True,
            )
        )
        raw_bubbles, meme_ids = _parse_speaker_json(resp.text, resp.parsed_json)
        report = enforce_bubble_constraints(raw_bubbles, constraints)

        sent: list[str] = []
        dropped_barge: list[str] = []
        interrupted = False
        reply_id = thought.reply_target_id or None

        for idx, text in enumerate(report.bubbles):
            if idx > 0:
                await self._typing_pause(text)
            if self._buffer.current_epoch(batch.channel_id) != batch.epoch:
                interrupted = True
                dropped_barge = report.bubbles[idx:]
                break
            await self._gateway.send_bubble(
                OutgoingBubble(
                    channel_id=batch.channel_id,
                    text=text,
                    reply_to_event_id=reply_id if idx == 0 else None,
                )
            )
            sent.append(text)
            self._buffer.record_bot_utterance(
                UnifiedEvent(
                    event_id=f"bot-{uuid.uuid4().hex[:8]}",
                    event_type=EventType.MESSAGE,
                    platform=batch.events[-1].platform,
                    channel_id=batch.channel_id,
                    channel_type=batch.events[-1].channel_type,
                    timestamp=self._clock.now(),
                    sender=self._bot_snapshot,
                    text=text,
                )
            )

        feedback: UtteranceFeedback | None = None
        if sent:
            now_after = self._clock.now()
            state.global_state.spend_energy(1.5)
            ch_state.apply_interaction(battery_delta=-2.0, urge_delta=-18.0, now=now_after)
            ch_state.mark_active_thread(now_after, window_seconds=180)
            feedback = UtteranceFeedback(
                utterance_id=f"utt-{uuid.uuid4().hex[:8]}",
                channel_id=batch.channel_id,
                bot_bubbles=sent,
                used_meme_ids=meme_ids,
                inner_monologue=thought.monologue,
                state_snapshot={
                    "energy": state.global_state.energy,
                    "mood": ch_state.mood,
                    "social_battery": ch_state.social_battery,
                },
                outcome=FeedbackOutcome.PENDING,
                created_at=now_after,
            )
            await self._storage.save_feedback(feedback)

        return SpeakResult(
            sent_bubbles=sent,
            used_meme_ids=meme_ids,
            interrupted=interrupted,
            dropped_by_barge_in=dropped_barge,
            filter_report=report,
            constraints=constraints,
            feedback_record=feedback,
            raw_text=resp.text,
        )
