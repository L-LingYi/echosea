"""Living memory, identity graph, vitality meme pool, feedback, and world context models."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


MAX_CORE_PROPOSALS_PENDING = 10


class MemeKind(StrEnum):
    MEME = "meme"
    SLANG = "slang"
    HABIT = "habit"
    ALIAS_HINT = "alias_hint"


class FeedbackOutcome(StrEnum):
    PENDING = "pending"
    WARM = "warm"
    NEUTRAL_END = "neutral_end"
    COLD_IGNORED = "cold_ignored"
    AWKWARD_CORRECTION = "awkward_correction"


class IdentityProfile(BaseModel):
    """Canonical identity anchor preventing speaker mix-ups and alias amnesia."""

    canonical_id: str
    primary_alias: str
    nicknames: list[str] = Field(default_factory=list)
    platform_bindings: dict[str, str] = Field(default_factory=dict)  # "platform:uid" -> display
    intimacy: float = Field(default=0.3, ge=0.0, le=1.0)
    interaction_style: str = ""
    profile_summary: str = ""
    updated_at: datetime

    def matches_alias(self, token: str) -> bool:
        lowered = token.strip().lower()
        if not lowered:
            return False
        candidates = [self.primary_alias, *self.nicknames]
        return any(c.strip().lower() == lowered for c in candidates)


class EpisodicMemory(BaseModel):
    """Emotion-tagged episodic impression anchored to an original excerpt."""

    memory_id: str
    channel_id: str
    source_label: str = ""
    summary: str
    source_excerpt: str
    mood_tags: list[str] = Field(default_factory=list)
    participant_ids: list[str] = Field(default_factory=list)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    created_at: datetime
    last_recalled_at: datetime | None = None


class DynamicMeme(BaseModel):
    """Self-evolving group meme or habit governed by natural-selection vitality."""

    meme_id: str
    scope_channel_id: str
    kind: MemeKind
    phrase: str
    meaning_and_vibe: str
    vitality: float = Field(default=50.0, ge=0.0, le=100.0)
    hit_count: int = 1
    positive_hits: int = 0
    negative_hits: int = 0
    last_triggered_at: datetime
    created_at: datetime

    def apply_feedback(self, outcome: FeedbackOutcome, now: datetime) -> None:
        if outcome == FeedbackOutcome.WARM:
            self.vitality = min(100.0, self.vitality + 8.0)
            self.positive_hits += 1
        elif outcome == FeedbackOutcome.COLD_IGNORED:
            self.vitality = max(0.0, self.vitality - 10.0)
            self.negative_hits += 1
        elif outcome == FeedbackOutcome.AWKWARD_CORRECTION:
            self.vitality = max(0.0, self.vitality - 25.0)
            self.negative_hits += 1
        self.last_triggered_at = now

    def apply_time_decay(self, now: datetime, daily_decay: float = 4.0) -> None:
        elapsed_days = max(0.0, (now - self.last_triggered_at).total_seconds() / 86400.0)
        self.vitality = max(0.0, self.vitality - elapsed_days * daily_decay)


class UtteranceFeedback(BaseModel):
    """Closed-loop record written after each bot utterance and graded 3-5m later."""

    utterance_id: str
    channel_id: str
    bot_bubbles: list[str]
    used_meme_ids: list[str] = Field(default_factory=list)
    inner_monologue: str
    state_snapshot: dict[str, float]
    outcome: FeedbackOutcome = FeedbackOutcome.PENDING
    delta_battery: float = 0.0
    lesson_note: str | None = None
    created_at: datetime
    evaluated_at: datetime | None = None


class LingeringThought(BaseModel):
    """Unforced personal afterthought from dreaming or world_sense (never task-checking)."""

    thought_id: str
    channel_id: str
    thought_text: str
    evidence_excerpt: str
    mood_affinity: str = "neutral"
    source: Literal["dream", "world_sense"] = "dream"
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None

    def is_active(self, now: datetime) -> bool:
        return self.used_at is None and now < self.expires_at


class WorldContextItem(BaseModel):
    """Short-term subjective impression from idle surfing or silent curiosity."""

    item_id: str
    topic: str
    subjective_take: str
    source_url: str = ""
    related_aliases: list[str] = Field(default_factory=list)
    created_at: datetime
    expires_at: datetime

    def is_valid(self, now: datetime) -> bool:
        return now < self.expires_at


class CorePersonaProposal(BaseModel):
    """Bounded human-review queue reserved strictly for core persona shifts."""

    proposal_id: str
    proposed_change: str
    rationale: str
    source_excerpt: str = ""
    status: Literal["pending", "approved", "rejected", "evicted"] = "pending"
    created_at: datetime


class ScheduledCommitment(BaseModel):
    """Semantic-driven personal commitment (once or daily, circadian-safe)."""

    id: str
    channel_id: str
    channel_type: str = "group"
    instigator_id: str = ""
    instigator_alias: str = ""
    target_user_id: str = ""
    target_alias: str = ""
    action_summary: str
    due_at: datetime
    recurrence: Literal["once", "daily"] = "once"
    max_runs: int = 1
    run_count: int = 0
    ignored_streak: int = 0
    status: Literal["pending", "done", "cancelled", "expired"] = "pending"
    created_at: datetime
    executed_at: datetime | None = None


class DailyMoodNote(BaseModel):
    """Short first-person bedtime reflection produced by Dreamer for next-day continuity."""

    note_date: str
    note_text: str
    mood_tag: str = ""
    created_at: datetime
    channel_id: str = ""
