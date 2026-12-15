"""Offline late-night dream consolidator with evidence grounding, meme extraction, identity updates, and soft decay."""

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.events import UnifiedEvent
from echosea.domain.memory import (
    CorePersonaProposal,
    DynamicMeme,
    EpisodicMemory,
    LingeringThought,
    MemeKind,
)
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.cognition.dreamer")

_EXACT_DETAIL_RE = re.compile(
    r"(?:\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{1,2}:\d{2}|\d{2,}(?:\.\d+)?(?:元|块|分|秒|小时|天|个|次|%|岁))"
)


@dataclass
class DreamReport:
    episodes_added: list[EpisodicMemory] = field(default_factory=list)
    thoughts_added: list[LingeringThought] = field(default_factory=list)
    memes_added: list[DynamicMeme] = field(default_factory=list)
    identity_updates_applied: list[str] = field(default_factory=list)
    decayed_memories: int = 0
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


def _soft_blur_summary(summary: str, mood_tags: list[str]) -> str:
    """Softly blur exact numbers/timestamps into a human-like hazy impression while keeping mood."""
    cleaned = summary.strip()
    if cleaned.startswith("模糊印象："):
        return cleaned
    blurred = _EXACT_DETAIL_RE.sub("大概", cleaned)
    blurred = re.sub(r"(?:大概){2,}", "大概", blurred)
    if len(blurred) > 48:
        blurred = blurred[:46].rstrip("，。；、 ") + "…"
    mood_prefix = f"（{'/'.join(mood_tags[:2])}）" if mood_tags else ""
    return f"模糊印象：{mood_prefix}{blurred}"


class DreamConsolidator:
    """Runs during quiet late-night windows to consolidate memories, memes, identity facts, and soft decay."""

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

    async def _soft_decay_old_memories(self, channel_id: str, now: datetime) -> int:
        """Softly blur >14-day old non-milestone episodic memories that haven't been recalled recently."""
        episodes = await self._storage.list_recent_episodes(
            channel_id, limit=50, include_cross_channel=False
        )
        decayed = 0
        for ep in episodes:
            if ep.importance >= 0.8:
                continue  # Exempt high-importance milestone memories
            if ep.summary.strip().startswith("模糊印象："):
                continue
            age_days = (now - ep.created_at).total_seconds() / 86400.0
            if age_days < 14.0:
                continue
            if ep.last_recalled_at is not None:
                recall_gap = (now - ep.last_recalled_at).total_seconds() / 86400.0
                if recall_gap < 14.0:
                    continue
            blurred_summary = _soft_blur_summary(ep.summary, ep.mood_tags)
            updated = ep.model_copy(
                update={
                    "summary": blurred_summary,
                    "source_excerpt": ep.source_excerpt[:24],
                }
            )
            await self._storage.add_episodic_memory(updated)
            decayed += 1
        return decayed

    async def _apply_identity_updates(
        self, raw_updates: list[dict], now: datetime
    ) -> list[str]:
        """Incrementally write verified stable facts & nicknames back into existing IdentityProfiles."""
        if not raw_updates:
            return []
        identities = await self._storage.list_identities()
        if not identities:
            return []

        applied: list[str] = []
        for item in raw_updates[:4]:
            if not isinstance(item, dict):
                continue
            target = str(item.get("target_alias") or "").strip()
            fact_note = str(item.get("fact_note") or "").strip()
            new_nick = str(item.get("new_nickname") or "").strip()
            if not target or (not fact_note and not new_nick):
                continue

            matched = None
            for prof in identities:
                if prof.matches_alias(target) or prof.canonical_id == target:
                    matched = prof
                    break
            if matched is None:
                continue

            changed = False
            if fact_note and fact_note not in (matched.profile_summary or ""):
                prev = (matched.profile_summary or "").strip()
                merged = f"{prev}；{fact_note}" if prev else fact_note
                if len(merged) > 400:
                    merged = merged[-400:]
                matched.profile_summary = merged
                changed = True
            if (
                new_nick
                and new_nick != matched.primary_alias
                and new_nick not in matched.nicknames
            ):
                matched.nicknames.append(new_nick)
                changed = True

            if changed:
                matched.updated_at = now
                await self._storage.upsert_identity(matched)
                desc = f"{matched.primary_alias}: {fact_note or new_nick}"
                applied.append(desc)
                logger.info("[做梦回写档案] %s", desc)
        return applied

    async def consolidate(
        self, *, channel_id: str, day_events: list[UnifiedEvent], day_summary: str = ""
    ) -> DreamReport:
        now = self._clock.now()
        report = DreamReport()

        # 1. Decay meme vitality over elapsed time & prune dead ones
        existing_memes = await self._storage.list_active_memes(channel_id, min_vitality=0.0)
        for meme in existing_memes:
            meme.apply_time_decay(now)
            await self._storage.upsert_meme(meme)
        report.pruned_memes = await self._storage.prune_dead_memes(threshold=0.0)

        # 1b. Anthropomorphic soft decay for >14-day old un-recalled ordinary memories
        report.decayed_memories = await self._soft_decay_old_memories(channel_id, now)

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
            if not isinstance(ep, dict):
                continue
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
            if not isinstance(th, dict):
                continue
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

        # 4. Extract & upsert dynamic memes (up to 3 per dream pass)
        by_phrase = {m.phrase.strip().lower(): m for m in existing_memes}
        raw_memes = data.get("dynamic_memes") or data.get("memes") or []
        for item in raw_memes[:3]:
            if not isinstance(item, dict):
                continue
            phrase = str(item.get("phrase", "")).strip()
            meaning = str(item.get("meaning_and_vibe") or item.get("meaning") or "").strip()
            if not phrase or not meaning:
                continue
            kind_raw = str(item.get("kind", "meme")).strip().lower()
            try:
                kind = MemeKind(kind_raw)
            except ValueError:
                kind = MemeKind.MEME
            key = phrase.lower()
            if key in by_phrase:
                existing = by_phrase[key]
                existing.vitality = min(100.0, existing.vitality + 12.0)
                existing.hit_count += 1
                existing.last_triggered_at = now
                await self._storage.upsert_meme(existing)
                report.memes_added.append(existing)
            else:
                meme = DynamicMeme(
                    meme_id=f"mm-{uuid.uuid4().hex[:8]}",
                    scope_channel_id=channel_id,
                    kind=kind,
                    phrase=phrase,
                    meaning_and_vibe=meaning,
                    vitality=55.0,
                    hit_count=1,
                    last_triggered_at=now,
                    created_at=now,
                )
                await self._storage.upsert_meme(meme)
                by_phrase[key] = meme
                report.memes_added.append(meme)

        # 5. Apply incremental verified identity fact updates
        raw_id_updates = data.get("identity_updates") or []
        if isinstance(raw_id_updates, list) and raw_id_updates:
            report.identity_updates_applied = await self._apply_identity_updates(
                raw_id_updates, now
            )

        # 6. Optional bounded core persona proposal (supports dict or list fallback)
        raw_prop = data.get("core_proposal")
        if raw_prop is None and isinstance(data.get("core_proposals"), list) and data["core_proposals"]:
            raw_prop = data["core_proposals"][0]
        if isinstance(raw_prop, dict) and str(raw_prop.get("proposed_change") or "").strip():
            proposal = CorePersonaProposal(
                proposal_id=f"cp-{uuid.uuid4().hex[:8]}",
                proposed_change=str(raw_prop["proposed_change"]).strip(),
                rationale=str(raw_prop.get("rationale", "")).strip(),
                source_excerpt=str(raw_prop.get("source_excerpt", "")).strip(),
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
