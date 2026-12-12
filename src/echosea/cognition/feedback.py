"""Four-state Feedback Observer driving cold-silence pain and meme natural selection."""

import json

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import UnifiedEvent
from echosea.domain.memory import FeedbackOutcome, UtteranceFeedback
from echosea.domain.state import AgentState
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

_OUTCOME_DELTAS: dict[FeedbackOutcome, tuple[float, float]] = {
    # outcome -> (mood_delta, battery_delta)
    FeedbackOutcome.WARM: (0.12, 5.0),
    FeedbackOutcome.NEUTRAL_END: (0.0, 0.0),
    FeedbackOutcome.COLD_IGNORED: (-0.10, -12.0),
    FeedbackOutcome.AWKWARD_CORRECTION: (-0.22, -22.0),
}


def _parse_grade(raw: str, parsed: dict | None) -> tuple[FeedbackOutcome, str | None]:
    data = parsed
    if data is None:
        text = raw.strip()
        if text.startswith("```"):
            lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
            text = "\n".join(lines).strip()
        try:
            loaded = json.loads(text)
            data = loaded if isinstance(loaded, dict) else {}
        except json.JSONDecodeError:
            return FeedbackOutcome.NEUTRAL_END, None
    try:
        outcome = FeedbackOutcome(str(data.get("outcome", "neutral_end")).strip())
    except ValueError:
        outcome = FeedbackOutcome.NEUTRAL_END
    lesson = str(data.get("lesson_note", "")).strip() or None
    return outcome, lesson


class FeedbackObserver:
    """Grades bot utterances 3-5 minutes later and updates channel state & meme vitality."""

    def __init__(
        self,
        *,
        router: BrainRouter,
        storage: StoragePort,
        clock: Clock,
        prompts: PromptLoader,
    ) -> None:
        self._router = router
        self._storage = storage
        self._clock = clock
        self._prompts = prompts

    async def evaluate(
        self,
        *,
        utterance: UtteranceFeedback,
        follow_up_events: list[UnifiedEvent],
        state: AgentState,
    ) -> UtteranceFeedback:
        now = self._clock.now()
        system_prompt = self._prompts.load("feedback")

        bot_lines = "\n".join(f"- 小呆呆: {b}" for b in utterance.bot_bubbles)
        after_lines = (
            "\n".join(
                f"- [{ev.timestamp.strftime('%H:%M')}] "
                f"{ev.sender.primary_alias if ev.sender else '系统'}: {ev.text}"
                for ev in follow_up_events
            )
            if follow_up_events
            else "（随后 4 分钟内群里无新消息）"
        )
        user_prompt = (
            f"[小呆呆发出的内容]\n{bot_lines}\n\n"
            f"[发言前内心独白]\n{utterance.inner_monologue}\n\n"
            f"[随后 3~5 分钟群聊走向]\n{after_lines}"
        )

        resp = await self._router.complete(
            LLMRequest(
                channel=BrainChannel.SUBCONSCIOUS,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=768,
                temperature=0.2,
                expect_json=True,
            )
        )
        outcome, lesson = _parse_grade(resp.text, resp.parsed_json)
        mood_delta, battery_delta = _OUTCOME_DELTAS.get(outcome, (0.0, 0.0))

        ch_state = state.get_channel(utterance.channel_id, now)
        ch_state.apply_interaction(
            mood_delta=mood_delta, battery_delta=battery_delta, now=now
        )

        # Update vitality of any memes used in this utterance
        if utterance.used_meme_ids:
            active_memes = await self._storage.list_active_memes(
                utterance.channel_id, min_vitality=0.0
            )
            meme_map = {m.meme_id: m for m in active_memes}
            for mid in utterance.used_meme_ids:
                meme = meme_map.get(mid)
                if meme is not None:
                    meme.apply_feedback(outcome, now)
                    await self._storage.upsert_meme(meme)

        updated = utterance.model_copy(
            update={
                "outcome": outcome,
                "delta_battery": battery_delta,
                "lesson_note": lesson,
                "evaluated_at": now,
            }
        )
        await self._storage.save_feedback(updated)
        return updated
