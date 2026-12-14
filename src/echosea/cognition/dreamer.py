"""Offline late-night dream consolidator with evidence grounding and meme pruning."""

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import UnifiedEvent
from echosea.domain.memory import (
    CorePersonaProposal,
    EpisodicMemory,
    LingeringThought,
)
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.cognition.dreamer")


@dataclass
class DreamReport:
    episodes_added: list[EpisodicMemory] = field(default_factory=list)
    thoughts_added: list[LingeringThought] = field(default_factory=list)
    pruned_memes: int = 0
    proposal_added: CorePersonaProposal | None = None


def _parse_dream_json(raw: str, parsed: dict | None) -> dict:
    data, _ = _parse_dream_json_checked(raw, parsed)
    return data


def _parse_dream_json_checked(raw: str, parsed: dict | None) -> tuple[dict, bool]:
    if parsed is not None:
        return parsed, True
    text = raw.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    if not text:
        return {}, False
    try:
        loaded = json.loads(text)
        return (loaded, True) if isinstance(loaded, dict) else ({}, False)
    except json.JSONDecodeError:
        return {}, False


class DreamConsolidator:
    """Runs during quiet late-night windows to consolidate memories and prune dead memes."""

    def __init__(
        self,
        *,
        router: BrainRouter,
        storage: StoragePort,
        clock: Clock,
        prompts: PromptLoader,
        persona_name: str = "小呆呆",
    ) -> None:
        self._router = router
        self._storage = storage
        self._clock = clock
        self._prompts = prompts
        self._persona_name = persona_name or "小呆呆"

    async def consolidate(
        self, *, channel_id: str, day_events: list[UnifiedEvent], day_summary: str = ""
    ) -> DreamReport:
        now = self._clock.now()
        report = DreamReport()

        # 1. Decay meme vitality over elapsed time & prune dead ones
        memes = await self._storage.list_active_memes(channel_id, min_vitality=0.0)
        for meme in memes:
            meme.apply_time_decay(now)
            await self._storage.upsert_meme(meme)
        report.pruned_memes = await self._storage.prune_dead_memes(threshold=0.0)

        if not day_events and not day_summary.strip():
            return report

        lessons = await self._storage.list_recent_lessons(channel_id, limit=5)
        def _fmt_sender(ev: UnifiedEvent) -> str:
            if str(ev.event_id or "").startswith("bot-") or (
                ev.sender is not None and ev.sender.canonical_id == "bot-daidai"
            ):
                return f"我({self._persona_name})"
            if ev.sender is not None:
                return ev.sender.primary_alias
            meta = ev.raw_meta or {}
            return str(meta.get("display_name") or meta.get("platform_user_id") or "系统")

        log_lines = "\n".join(
            f"- [{ev.timestamp.strftime('%H:%M')}] {_fmt_sender(ev)}: {ev.text}"
            for ev in day_events[-60:]
        )
        lesson_lines = "\n".join(
            f"- {f.lesson_note}" for f in lessons if f.lesson_note
        )
        summary_block = (
            f"[今日较早对话摘要]\n{day_summary.strip()}\n\n"
            if day_summary.strip()
            else ""
        )
        user_prompt = (
            f"{summary_block}"
            f"[今日对话记录]\n{log_lines or '无'}\n\n"
            f"[今日避坑反思]\n{lesson_lines or '无'}"
        )

        resp = await self._router.complete(
            LLMRequest(
                channel=BrainChannel.DREAM,
                system_prompt=self._prompts.load("dreamer"),
                user_prompt=user_prompt,
                max_tokens=4096,
                temperature=0.5,
                expect_json=True,
            )
        )
        data, parsed_ok = _parse_dream_json_checked(resp.text, resp.parsed_json)

        # 2. Save evidence-grounded episodic memories
        for ep in data.get("episodes", [])[:4]:
            summary = str(ep.get("summary", "")).strip()
            excerpt = str(ep.get("source_excerpt", "")).strip()
            if not summary or not excerpt:
                continue  # Reject ungrounded hallucinations
            memory = EpisodicMemory(
                memory_id=f"ep-{uuid.uuid4().hex[:8]}",
                channel_id=channel_id,
                summary=summary,
                source_excerpt=excerpt,
                mood_tags=list(ep.get("mood_tags", [])),
                importance=float(ep.get("importance", 0.5)),
                created_at=now,
            )
            await self._storage.add_episodic_memory(memory)
            report.episodes_added.append(memory)

        # 3. Save up to 2 lingering thoughts anchored to original excerpts
        for th in data.get("lingering_thoughts", [])[:2]:
            text = str(th.get("thought_text", "")).strip()
            excerpt = str(th.get("evidence_excerpt", "")).strip()
            if not text or not excerpt:
                continue
            thought = LingeringThought(
                thought_id=f"lt-{uuid.uuid4().hex[:8]}",
                channel_id=channel_id,
                thought_text=text,
                evidence_excerpt=excerpt,
                mood_affinity=str(th.get("mood_affinity", "neutral")),
                source="dream",
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            await self._storage.add_lingering_thought(thought)
            report.thoughts_added.append(thought)

        # 4. Optional bounded core persona proposal
        raw_prop = data.get("core_proposal")
        if isinstance(raw_prop, dict) and raw_prop.get("proposed_change"):
            proposal = CorePersonaProposal(
                proposal_id=f"cp-{uuid.uuid4().hex[:8]}",
                proposed_change=str(raw_prop["proposed_change"]).strip(),
                rationale=str(raw_prop.get("rationale", "")).strip(),
                created_at=now,
            )
            await self._storage.add_core_proposal(proposal)
            report.proposal_added = proposal

        if not parsed_ok or not data or len(report.episodes_added) == 0:
            raw_text = resp.text or ""
            tail = raw_text.strip()[-120:].replace("\n", "\\n")
            logger.warning(
                "Dream consolidation empty or truncated "
                "(channel=%s, model=%s, finish_reason=%s, text_len=%d, parsed_ok=%s, "
                "episodes_added=%d, day_events=%d, tail=%r)",
                channel_id,
                resp.model_used or "unknown",
                resp.finish_reason or "unknown",
                len(raw_text),
                parsed_ok,
                len(report.episodes_added),
                len(day_events),
                tail,
            )

        return report
