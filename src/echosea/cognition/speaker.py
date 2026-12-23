"""Main speaker module with natural plain-text bubbles, anti-repetition, warm highlights, and barge-in."""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime

from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBatch, SensoryBuffer
from echosea.cognition.subconscious import SubconsciousThought
from echosea.domain.constraints import HardConstraints, compile_constraints
from echosea.domain.events import EventType, IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, UtteranceFeedback
from echosea.domain.post_filter import FilterReport, enforce_bubble_constraints
from echosea.domain.state import AgentState, ChannelState
from echosea.ports.clock import Clock
from echosea.ports.gateway import GatewayPort, OutgoingBubble
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

logger = logging.getLogger(__name__)

BOT_SNAPSHOT = IdentitySnapshot(
    canonical_id="bot-daidai",
    display_name="小呆呆",
    primary_alias="小呆呆",
    known_aliases=["呆呆", "小肥鱼"],
    intimacy=1.0,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•·]+|\d+[.)、])\s*")
_ACTION_DESC_RE = re.compile(
    r"(?:（[^（）]{1,24}）|\([^()]{1,24}\)|\*[^*\n]{1,24}\*)"
)
_WRAP_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'),
    ("'", "'"),
    ("“", "”"),
    ("‘", "’"),
    ("「", "」"),
    ("『", "』"),
)


@dataclass
class SpeakResult:
    sent_bubbles: list[str] = field(default_factory=list)
    planned_bubbles: list[str] = field(default_factory=list)
    used_meme_ids: list[str] = field(default_factory=list)
    interrupted: bool = False
    dropped_by_barge_in: list[str] = field(default_factory=list)
    filter_report: FilterReport | None = None
    constraints: HardConstraints | None = None
    feedback_record: UtteranceFeedback | None = None
    raw_text: str = ""
    voice_mode_active: bool = False
    send_error: str = ""


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _strip_wrapping_quotes(text: str) -> str:
    s = text.strip()
    changed = True
    while changed and len(s) >= 2:
        changed = False
        for left, right in _WRAP_QUOTE_PAIRS:
            if s.startswith(left) and s.endswith(right):
                s = s[len(left) : len(s) - len(right)].strip()
                changed = True
    return s


def _clean_bubble_line(line: str) -> str:
    text = line.strip()
    if not text or text == "[SPLIT]":
        return ""
    text = _BULLET_PREFIX_RE.sub("", text).strip()
    text = _ACTION_DESC_RE.sub("", text).strip()
    text = _strip_wrapping_quotes(text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def _parse_speaker_json(raw: str, parsed: dict | None) -> tuple[list[str], list[str]]:
    """Legacy JSON bubble parser retained for backward compatibility with structured mocks."""
    if isinstance(parsed, dict):
        bubbles = [str(b) for b in parsed.get("bubbles", []) if str(b).strip()]
        meme_ids = [str(m) for m in parsed.get("used_meme_ids", []) if str(m).strip()]
        return bubbles, meme_ids

    cleaned = _strip_code_fence(raw)
    if not cleaned:
        return [], []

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
            if not (ln.startswith(("[", "{")) or ln.endswith(("]", "}"))):
                recovered.append(ln)
    return recovered, meme_ids


def _is_json_fragment_line(line: str) -> bool:
    """Skip pure JSON structural residue without dropping natural text containing [表情:xxx]."""
    s = line.strip()
    if not s:
        return False
    if s in ("{", "}", "[", "]", "{},", "[],", "},", "],"):
        return True
    if re.match(r'^"[^"]+"\s*:', s):
        return True
    if s.startswith("{") and (s.endswith("}") or s.endswith("},") or '"' in s):
        return True
    if s.startswith("[") and (s.endswith("]") or s.endswith("],")):
        if s.startswith("[表情:"):
            return False
        if re.fullmatch(r"\[\s*\],?", s) or '"' in s or s.startswith("[{"):
            return True
        try:
            if isinstance(json.loads(s.rstrip(",")), list):
                return True
        except json.JSONDecodeError:
            return False
    return False


def parse_plain_text_bubbles(
    raw: str,
    parsed: dict | None = None,
    *,
    max_bubbles: int = 3,
) -> tuple[list[str], list[str]]:
    """Parse natural newline-delimited speaker text into up to max_bubbles clean short bubbles."""
    if isinstance(parsed, dict) and "bubbles" in parsed:
        raw_list, meme_ids = _parse_speaker_json(raw, parsed)
        cleaned = [_clean_bubble_line(b) for b in raw_list]
        return [b for b in cleaned if b][:max_bubbles], meme_ids

    stripped = _THINK_BLOCK_RE.sub("", raw or "")
    stripped = _strip_code_fence(stripped).strip()
    if not stripped:
        return [], []

    # Backward-compatible recovery if a model or stub still emits a JSON object/array
    if stripped.startswith(("{", "[")):
        try:
            loaded = json.loads(stripped)
            if isinstance(loaded, (dict, list)):
                raw_list, meme_ids = _parse_speaker_json(stripped, None)
                cleaned = [_clean_bubble_line(b) for b in raw_list]
                return [b for b in cleaned if b][:max_bubbles], meme_ids
        except json.JSONDecodeError:
            pass

    bubbles: list[str] = []
    for chunk in stripped.replace("[SPLIT]", "\n").splitlines():
        raw_ln = chunk.strip()
        if _is_json_fragment_line(raw_ln):
            continue
        item = _clean_bubble_line(chunk)
        if not item:
            continue
        bubbles.append(item)
        if len(bubbles) >= max_bubbles:
            break
    return bubbles, []


class SpeakerEngine:
    """Generates natural plain-text multi-bubble speech with safety guards and barge-in."""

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

    def update_persona(
        self,
        *,
        persona_name: str,
        self_aliases: list[str],
    ) -> None:
        """Hot-update speaker self identity snapshot."""
        aliases = [a for a in self_aliases if a != persona_name]
        self._bot_snapshot = IdentitySnapshot(
            canonical_id="bot-daidai",
            display_name=persona_name,
            primary_alias=persona_name,
            known_aliases=aliases,
            intimacy=1.0,
        )
        self.last_send_error: str = ""

    async def _default_pause(self, bubble: str) -> None:
        await asyncio.sleep(min(1.8, 0.35 + len(bubble) * 0.04))

    async def speak(
        self,
        *,
        batch: SensoryBatch,
        thought: SubconsciousThought,
        formatted_context: str,
        state: AgentState,
        recent_bot_bubbles: list[str] | None = None,
        voice_mode_active: bool = False,
        defer_send: bool = False,
    ) -> SpeakResult:
        now = self._clock.now()
        ch_state = state.get_channel(batch.channel_id, now)
        is_direct = any(e.is_direct_to_bot() for e in batch.events)
        constraints = compile_constraints(
            state.global_state, ch_state, is_direct_to_bot=is_direct, now=now
        )

        system_prompt = self._prompts.load("speaker")

        # Dynamic warm-highlight few-shot tone cues (privacy-safe across channels)
        highlights = await self._storage.list_warm_highlights(batch.channel_id, limit=3)
        hl_block = ""
        if highlights:
            lines: list[str] = []
            for h in highlights:
                bubbles_str = " / ".join(h.bot_bubbles)
                cue = (h.lesson_note or "").strip()
                if cue:
                    lines.append(f"- {bubbles_str}（语感：{cue[:40]}）")
                else:
                    lines.append(f"- {bubbles_str}")
            hl_block = (
                "\n\n[你最近接得最灵的几句（仅保持这种松弛语感，不要照抄内容）]\n"
                + "\n".join(lines)
            )

        # Cross-channel self-repetition guard (only bot's own recent bubbles)
        anti_repeat_block = ""
        if recent_bot_bubbles:
            dedup_lines = "\n".join(f"- {b}" for b in recent_bot_bubbles[-6:])
            anti_repeat_block = (
                "\n\n[我刚才刚说过的话（禁止重复相同句式或高频词）]\n"
                + dedup_lines
            )

        voice_block = ""
        if voice_mode_active:
            constraints = replace(
                constraints,
                safety_max_chars=max(constraints.safety_max_chars, 450),
                safety_max_bubbles=max(constraints.safety_max_bubbles, 6),
            )
            tone_hint = f"\n参考语气：{thought.voice_tone.strip()}" if getattr(thought, "voice_tone", "").strip() else ""
            voice_block = (
                "\n\n[本轮输出方式：语音点缀]\n"
                "本轮你将直接发一条口语语音（不会再重复发文字气泡），请直接用自然口语说出来；"
                "平时随口捎几句就停，若你决定接下熟人的语音睡前故事请求就顺着语感一口气讲完，"
                "不要写“明天再发语音”“懒得发语音”之类的矛盾话，也不要夹带颜文字、Emoji 或链接。"
                f"{tone_hint}"
            )

        vibe_block = f"\n\n[当前体感]\n{constraints.vibe_guidance()}"
        user_prompt = (
            f"{formatted_context}"
            f"{hl_block}"
            f"{anti_repeat_block}"
            f"{vibe_block}"
            f"{voice_block}\n\n"
            f"[此刻内心独白（顺着这股口语劲儿直接脱口而出，别润色成书面语，也别逐字照抄）]\n"
            f"{thought.monologue}"
        )

        resp = await self._router.complete(
            LLMRequest(
                channel=BrainChannel.MAIN,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=constraints.max_json_tokens,
                temperature=0.72,
                expect_json=False,
            )
        )
        raw_bubbles, meme_ids = parse_plain_text_bubbles(
            resp.text, resp.parsed_json, max_bubbles=6 if voice_mode_active else 3
        )
        inbound_texts = [
            e.text
            for e in (*batch.recent_history, *batch.events)
            if e.text and not str(e.event_id or '').startswith('bot-')
        ]
        pname = self._bot_snapshot.primary_alias
        self_labels = [f'我({pname})', pname, *self._bot_snapshot.known_aliases]
        report = enforce_bubble_constraints(
            raw_bubbles,
            constraints,
            inbound_texts=inbound_texts,
            self_labels=self_labels,
        )
        planned = list(report.bubbles)

        if defer_send:
            return SpeakResult(
                sent_bubbles=[],
                planned_bubbles=planned,
                used_meme_ids=meme_ids,
                interrupted=False,
                dropped_by_barge_in=[],
                filter_report=report,
                constraints=constraints,
                feedback_record=None,
                raw_text=resp.text,
                voice_mode_active=voice_mode_active,
            )

        sent, interrupted, dropped_barge, feedback = await self.deliver_text_bubbles(
            batch=batch,
            thought=thought,
            state=state,
            bubbles=planned,
            meme_ids=meme_ids,
        )

        return SpeakResult(
            sent_bubbles=sent,
            planned_bubbles=planned,
            used_meme_ids=meme_ids,
            interrupted=interrupted,
            dropped_by_barge_in=dropped_barge,
            filter_report=report,
            constraints=constraints,
            feedback_record=feedback,
            raw_text=resp.text,
            voice_mode_active=voice_mode_active,
            send_error=self.last_send_error,
        )

    async def deliver_text_bubbles(
        self,
        *,
        batch: SensoryBatch,
        thought: SubconsciousThought,
        state: AgentState,
        bubbles: list[str],
        meme_ids: list[str] | None = None,
    ) -> tuple[list[str], bool, list[str], UtteranceFeedback | None]:
        """Send text bubbles with typing pause and barge-in, then commit state & feedback."""
        sent: list[str] = []
        dropped_barge: list[str] = []
        interrupted = False
        self.last_send_error = ""
        valid_reply_ids = {
            e.event_id
            for e in (*batch.recent_history, *batch.events)
            if e.event_id and not e.event_id.startswith("bot-")
        }
        raw_reply = (thought.reply_target_id or "").strip()
        reply_id = raw_reply if raw_reply in valid_reply_ids else None

        for idx, text in enumerate(bubbles):
            if idx > 0:
                await self._typing_pause(text)
            if self._buffer.current_epoch(batch.channel_id) != batch.epoch:
                interrupted = True
                dropped_barge = bubbles[idx:]
                break
            try:
                await self._gateway.send_bubble(
                    OutgoingBubble(
                        channel_id=batch.channel_id,
                        text=text,
                        reply_to_event_id=reply_id if idx == 0 else None,
                    )
                )
            except Exception as exc:
                self.last_send_error = str(exc)
                logger.warning("send_bubble failed on %s (idx=%d): %s", batch.channel_id, idx, exc)
                break
            sent.append(text)

        feedback = await self.commit_utterance(
            batch=batch,
            thought=thought,
            state=state,
            sent_bubbles=sent,
            meme_ids=meme_ids or [],
        )
        return sent, interrupted, dropped_barge, feedback

    def _is_batch_addressed_to_bot(
        self, batch: SensoryBatch, ch_state: ChannelState, now: datetime
    ) -> bool:
        if not batch.events:
            return False
        if any(e.is_direct_to_bot() for e in batch.events):
            return True
        raw_aliases = [self._bot_snapshot.primary_alias, *(self._bot_snapshot.known_aliases or [])]
        aliases = [a.strip().lower() for a in raw_aliases if a and a.strip()]
        for ev in batch.events:
            if ev.quoted is not None:
                q_cid = (ev.quoted.sender_canonical_id or "").strip()
                q_lbl = (ev.quoted.sender_label or "").strip().lower()
                if q_cid == "bot_self" or (q_lbl and q_lbl in aliases):
                    return True
            low_text = (ev.text or "").lower()
            if any(a in low_text for a in aliases):
                return True
        # Continuing an already-active thread only counts if the incoming message isn't @ing someone else
        if ch_state.is_in_active_thread(now) and not any(
            bool((e.raw_meta or {}).get("at_others")) for e in batch.events
        ):
            return True
        return False

    async def commit_utterance(
        self,
        *,
        batch: SensoryBatch,
        thought: SubconsciousThought,
        state: AgentState,
        sent_bubbles: list[str],
        meme_ids: list[str] | None = None,
    ) -> UtteranceFeedback | None:
        """Record bot utterances (text or voice) into buffer, state, and pending feedback."""
        if not sent_bubbles:
            return None
        for text in sent_bubbles:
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
        now_after = self._clock.now()
        ch_state = state.get_channel(batch.channel_id, now_after)
        addressed = self._is_batch_addressed_to_bot(batch, ch_state, now_after)
        state.global_state.spend_energy(1.5)
        state.global_state.mark_late_night_activity(now_after)
        ch_state.apply_interaction(battery_delta=-2.0, urge_delta=-18.0, now=now_after)
        if addressed:
            ch_state.mark_active_thread(now_after, window_seconds=180)
        else:
            ch_state.mark_unsolicited_chime_in()
        feedback = UtteranceFeedback(
            utterance_id=f"utt-{uuid.uuid4().hex[:8]}",
            channel_id=batch.channel_id,
            bot_bubbles=list(sent_bubbles),
            used_meme_ids=list(meme_ids or []),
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
        return feedback
