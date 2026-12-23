"""In-memory StoragePort implementation for Stage 1 testing, console tests, and CLI replay."""

from datetime import datetime
from typing import Literal, cast

from echosea.domain.memory import (
    MAX_CORE_PROPOSALS_PENDING,
    CorePersonaProposal,
    DailyMoodNote,
    ScheduledCommitment,
    DynamicMeme,
    EpisodicMemory,
    FeedbackOutcome,
    IdentityProfile,
    LingeringThought,
    UtteranceFeedback,
    WorldContextItem,
)
from echosea.domain.state import AgentState


class InMemoryStorage:
    """Zero-dependency StoragePort matching PostgreSQL semantics."""

    def __init__(self) -> None:
        self._identities: dict[str, IdentityProfile] = {}
        self._binding_index: dict[str, str] = {}  # "platform:uid" -> canonical_id
        self._episodes: list[EpisodicMemory] = []
        self._memes: dict[str, DynamicMeme] = {}
        self._feedbacks: dict[str, UtteranceFeedback] = {}
        self._thoughts: dict[str, LingeringThought] = {}
        self._world_items: dict[str, WorldContextItem] = {}
        self._proposals: list[CorePersonaProposal] = []
        self._commitments: list[ScheduledCommitment] = []
        self._daily_mood_notes: dict[tuple[str, str], DailyMoodNote] = {}
        self._state: AgentState | None = None

    # --- Identity Graph ---
    async def resolve_identity(
        self, platform: str, platform_user_id: str
    ) -> IdentityProfile | None:
        cid = self._binding_index.get(f"{platform}:{platform_user_id}")
        return self._identities.get(cid) if cid else None

    async def find_identities_by_text(self, text: str) -> list[IdentityProfile]:
        lowered = text.lower()
        hits: list[IdentityProfile] = []
        for profile in self._identities.values():
            aliases = [profile.primary_alias, *profile.nicknames]
            if any(a.strip() and a.strip().lower() in lowered for a in aliases):
                hits.append(profile)
        return hits

    async def list_identities(self) -> list[IdentityProfile]:
        items = list(self._identities.values())
        items.sort(key=lambda p: (p.intimacy, p.updated_at), reverse=True)
        return items

    async def get_identity(self, canonical_id: str) -> IdentityProfile | None:
        return self._identities.get(canonical_id)

    async def upsert_identity(self, profile: IdentityProfile) -> None:
        self._identities[profile.canonical_id] = profile
        for binding_key in profile.platform_bindings:
            self._binding_index[binding_key] = profile.canonical_id

    async def delete_identity(self, canonical_id: str) -> bool:
        removed = self._identities.pop(canonical_id, None)
        if removed is None:
            return False
        stale_keys = [k for k, cid in self._binding_index.items() if cid == canonical_id]
        for k in stale_keys:
            del self._binding_index[k]
        return True

    # --- Episodic Memories ---
    async def add_episodic_memory(self, memory: EpisodicMemory) -> None:
        self._episodes.append(memory)

    async def list_recent_episodes(
        self, channel_id: str, *, limit: int = 10, include_cross_channel: bool = True
    ) -> list[EpisodicMemory]:
        scoped = (
            list(self._episodes)
            if include_cross_channel
            else [e for e in self._episodes if e.channel_id == channel_id]
        )
        scoped.sort(
            key=lambda e: (e.channel_id == channel_id, e.created_at), reverse=True
        )
        return scoped[:limit]

    async def list_episodes_for_identity(
        self,
        canonical_id: str,
        *,
        limit: int = 50,
        profile: IdentityProfile | None = None,
        exclude_aliases: list[str] | None = None,
    ) -> list[EpisodicMemory]:
        from echosea.cognition.identity_resolver import filter_non_bot_aliases

        if profile is None or profile.canonical_id != canonical_id:
            profile = self._identities.get(canonical_id)
        raw_aliases = (
            [a.strip() for a in [profile.primary_alias, *profile.nicknames] if a.strip()]
            if profile is not None
            else []
        )
        aliases = [a.lower() for a in filter_non_bot_aliases(raw_aliases, exclude_aliases)]
        matched: list[EpisodicMemory] = []
        for ep in self._episodes:
            if canonical_id in ep.participant_ids:
                matched.append(ep)
                continue
            if not ep.participant_ids and aliases:
                haystack = f"{ep.summary} {ep.source_excerpt}".lower()
                if any(alias in haystack for alias in aliases):
                    matched.append(ep)
        matched.sort(key=lambda e: e.created_at, reverse=True)
        return matched[:limit]

    async def delete_episodic_memory(self, memory_id: str) -> bool:
        for idx, ep in enumerate(self._episodes):
            if ep.memory_id == memory_id:
                del self._episodes[idx]
                return True
        return False

    # --- Dynamic Meme Pool ---
    async def list_active_memes(
        self, channel_id: str, *, min_vitality: float = 10.0
    ) -> list[DynamicMeme]:
        scoped = [
            m
            for m in self._memes.values()
            if m.scope_channel_id in (channel_id, "global") and m.vitality >= min_vitality
        ]
        scoped.sort(key=lambda m: m.vitality, reverse=True)
        return scoped

    async def list_all_memes(self, *, min_vitality: float = 0.0) -> list[DynamicMeme]:
        scoped = [m for m in self._memes.values() if m.vitality >= min_vitality]
        scoped.sort(key=lambda m: (m.vitality, m.last_triggered_at), reverse=True)
        return scoped

    async def upsert_meme(self, meme: DynamicMeme) -> None:
        self._memes[meme.meme_id] = meme

    async def delete_meme(self, meme_id: str) -> bool:
        return self._memes.pop(meme_id, None) is not None

    async def prune_dead_memes(self, *, threshold: float = 0.0) -> int:
        dead_ids = [mid for mid, m in self._memes.items() if m.vitality <= threshold]
        for mid in dead_ids:
            del self._memes[mid]
        return len(dead_ids)

    # --- Utterance Feedback Loop ---
    async def save_feedback(self, feedback: UtteranceFeedback) -> None:
        self._feedbacks[feedback.utterance_id] = feedback

    async def list_recent_lessons(
        self, channel_id: str, *, limit: int = 5
    ) -> list[UtteranceFeedback]:
        bad = (FeedbackOutcome.COLD_IGNORED, FeedbackOutcome.AWKWARD_CORRECTION)
        lessons = [
            f
            for f in self._feedbacks.values()
            if f.channel_id == channel_id and f.outcome in bad and f.lesson_note
        ]
        lessons.sort(key=lambda f: f.evaluated_at or f.created_at, reverse=True)
        return lessons[:limit]

    async def list_warm_highlights(
        self, channel_id: str | None = None, *, limit: int = 3
    ) -> list[UtteranceFeedback]:
        is_dm_target = bool(channel_id and channel_id.startswith(("dm:", "private:")))
        warm: list[UtteranceFeedback] = []
        for f in self._feedbacks.values():
            if f.outcome != FeedbackOutcome.WARM or not f.bot_bubbles:
                continue
            f_is_dm = f.channel_id.startswith(("dm:", "private:"))
            if is_dm_target:
                if f_is_dm and f.channel_id != channel_id:
                    continue
            else:
                # Cross-group or global recall: never leak DM/private highlights
                if f_is_dm:
                    continue
            warm.append(f)
        warm.sort(key=lambda f: f.evaluated_at or f.created_at, reverse=True)
        return warm[:limit]

    # --- Lingering Thoughts & World Context ---
    async def add_lingering_thought(self, thought: LingeringThought) -> None:
        self._thoughts[thought.thought_id] = thought

    async def mark_thought_used(self, thought_id: str, used_at: datetime) -> None:
        thought = self._thoughts.get(thought_id)
        if thought is not None:
            thought.used_at = used_at

    async def list_active_thoughts(
        self, channel_id: str, now: datetime
    ) -> list[LingeringThought]:
        active = [
            t
            for t in self._thoughts.values()
            if t.channel_id == channel_id and t.is_active(now)
        ]
        active.sort(key=lambda t: t.created_at, reverse=True)
        return active

    async def list_all_active_thoughts(
        self, now: datetime, *, limit: int = 30
    ) -> list[LingeringThought]:
        active = [t for t in self._thoughts.values() if t.is_active(now)]
        active.sort(key=lambda t: t.created_at, reverse=True)
        return active[:limit]

    async def add_world_context(self, item: WorldContextItem) -> None:
        self._world_items[item.item_id] = item

    async def list_valid_world_context(
        self, now: datetime, *, limit: int = 8
    ) -> list[WorldContextItem]:
        valid = [w for w in self._world_items.values() if w.is_valid(now)]
        valid.sort(key=lambda w: w.created_at, reverse=True)
        return valid[:limit]

    # --- Bounded Core Persona Proposals (hard cap = 10) ---
    async def add_core_proposal(self, proposal: CorePersonaProposal) -> None:
        pending = [p for p in self._proposals if p.status == "pending"]
        if len(pending) >= MAX_CORE_PROPOSALS_PENDING:
            oldest = min(pending, key=lambda p: p.created_at)
            oldest.status = "evicted"
        self._proposals.append(proposal)

    async def list_pending_proposals(self) -> list[CorePersonaProposal]:
        return [p for p in self._proposals if p.status == "pending"]

    async def list_proposals(
        self, *, status: str | None = None
    ) -> list[CorePersonaProposal]:
        items = [p for p in self._proposals if status is None or p.status == status]
        items.sort(key=lambda p: p.created_at, reverse=True)
        return items

    async def update_proposal(
        self,
        proposal_id: str,
        *,
        status: str,
        proposed_change: str | None = None,
    ) -> CorePersonaProposal | None:
        for prop in self._proposals:
            if prop.proposal_id == proposal_id:
                prop.status = cast(Literal["pending", "approved", "rejected", "evicted"], status)
                if proposed_change is not None:
                    prop.proposed_change = proposed_change.strip()
                return prop
        return None

    # --- Agent State ---
    async def load_state(self) -> AgentState | None:
        return self._state

    async def save_state(self, state: AgentState) -> None:
        self._state = state

    # --- Personal Single-Shot Commitments ---
    async def add_commitment(self, commitment: ScheduledCommitment) -> bool:
        pending_in_ch = [
            c for c in self._commitments
            if c.channel_id == commitment.channel_id and c.status == "pending"
        ]
        if len(pending_in_ch) >= 2:
            return False
        default_max = 0 if commitment.recurrence == "daily" else max(1, int(commitment.max_runs))
        enforced = commitment.model_copy(
            update={"max_runs": default_max, "run_count": 0, "ignored_streak": 0, "status": "pending"}
        )
        self._commitments.append(enforced)
        return True

    async def list_commitments(
        self, *, channel_id: str | None = None, status: str | None = None
    ) -> list[ScheduledCommitment]:
        items = [
            c for c in self._commitments
            if (channel_id is None or c.channel_id == channel_id)
            and (status is None or c.status == status)
        ]
        items.sort(key=lambda c: c.due_at)
        return items

    async def update_commitment(
        self,
        commitment_id: str,
        *,
        status: str,
        run_count: int | None = None,
        executed_at: datetime | None = None,
        due_at: datetime | None = None,
        ignored_streak: int | None = None,
    ) -> ScheduledCommitment | None:
        for c in self._commitments:
            if c.id == commitment_id:
                c.status = cast(Literal["pending", "done", "cancelled", "expired"], status)
                if run_count is not None:
                    c.run_count = int(run_count)
                if executed_at is not None:
                    c.executed_at = executed_at
                if due_at is not None:
                    c.due_at = due_at
                if ignored_streak is not None:
                    c.ignored_streak = int(ignored_streak)
                return c
        return None

    # --- Dreamer Bedtime Mood Notes ---
    async def upsert_daily_mood_note(self, note: DailyMoodNote) -> None:
        self._daily_mood_notes[(note.note_date, note.channel_id)] = note

    async def get_latest_daily_mood_note(self, channel_id: str = "") -> DailyMoodNote | None:
        candidates = [
            n for n in self._daily_mood_notes.values() if n.channel_id == channel_id
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda n: n.created_at)
