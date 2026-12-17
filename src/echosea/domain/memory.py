"""Living memory, identity graph, vitality meme pool, feedback, and world context models."""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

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


MAX_PORTRAIT_TAGS = 12
MAX_PORTRAIT_RECENT_FOCUS = 6
MAX_PORTRAIT_TRAIT_EVIDENCE = 20
PORTRAIT_FOCUS_TTL_DAYS = 21
MAX_PROFILE_SUMMARY_CHARS = 120


def _parse_iso_dt(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def normalize_portrait(
    raw: dict[str, Any] | None,
    *,
    now: datetime | None = None,
    focus_ttl_days: int = PORTRAIT_FOCUS_TTL_DAYS,
) -> dict[str, Any]:
    """Normalize structured portrait_json with soft caps and 21-day recent_focus decay."""
    data = raw if isinstance(raw, dict) else {}

    # 1. tags: deduped (case-insensitive), max 12
    tags: list[str] = []
    seen_tags: set[str] = set()
    for t in data.get("tags") or []:
        ts = str(t or "").strip()
        low = ts.lower()
        if ts and low not in seen_tags:
            seen_tags.add(low)
            tags.append(ts)
    if len(tags) > MAX_PORTRAIT_TAGS:
        tags = tags[-MAX_PORTRAIT_TAGS:]

    # 2. recent_focus: [{topic, updated_at}], expire > focus_ttl_days, max 6
    focus_items: list[dict[str, str]] = []
    seen_topics: dict[str, int] = {}
    ref_now = (
        (now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc))
        if now is not None
        else None
    )
    for item in data.get("recent_focus") or []:
        if isinstance(item, str):
            topic = item.strip()
            upd = ref_now.isoformat() if ref_now is not None else ""
        elif isinstance(item, dict):
            topic = str(item.get("topic") or "").strip()
            upd = str(item.get("updated_at") or "").strip()
        else:
            continue
        if not topic:
            continue
        if ref_now is not None and upd:
            dt = _parse_iso_dt(upd)
            if dt is not None and (ref_now - dt).total_seconds() > focus_ttl_days * 86400.0:
                continue
        key = topic.lower()
        entry = {"topic": topic, "updated_at": upd}
        if key in seen_topics:
            focus_items[seen_topics[key]] = entry
        else:
            seen_topics[key] = len(focus_items)
            focus_items.append(entry)
    focus_items.sort(key=lambda x: x.get("updated_at") or "")
    if len(focus_items) > MAX_PORTRAIT_RECENT_FOCUS:
        focus_items = focus_items[-MAX_PORTRAIT_RECENT_FOCUS:]

    # 3. trait_evidence: [{fact, source_excerpt, episode_id, channel_id, recorded_at}], max 20
    evidences: list[dict[str, str]] = []
    seen_ev: set[tuple[str, str]] = set()
    for item in data.get("trait_evidence") or []:
        if not isinstance(item, dict):
            continue
        fact = str(item.get("fact") or "").strip()
        excerpt = str(item.get("source_excerpt") or "").strip()
        if not fact:
            continue
        ekey = (fact.lower(), excerpt.lower())
        if ekey in seen_ev:
            continue
        seen_ev.add(ekey)
        evidences.append(
            {
                "fact": fact,
                "source_excerpt": excerpt,
                "episode_id": str(item.get("episode_id") or "").strip(),
                "channel_id": str(item.get("channel_id") or "").strip(),
                "recorded_at": str(item.get("recorded_at") or "").strip(),
            }
        )
    evidences.sort(key=lambda x: x.get("recorded_at") or "")
    if len(evidences) > MAX_PORTRAIT_TRAIT_EVIDENCE:
        evidences = evidences[-MAX_PORTRAIT_TRAIT_EVIDENCE:]

    if not tags and not focus_items and not evidences:
        return {}
    return {
        "tags": tags,
        "recent_focus": focus_items,
        "trait_evidence": evidences,
    }


def merge_identity_portrait(
    existing_raw: dict[str, Any] | None,
    *,
    add_tags: list[str] | None = None,
    recent_focus: list[str] | None = None,
    fact: str = "",
    source_excerpt: str = "",
    episode_id: str = "",
    channel_id: str = "",
    now: datetime,
) -> dict[str, Any]:
    """Merge incremental structured portrait fields into portrait_json cleanly."""
    base = normalize_portrait(existing_raw, now=now)
    tags = list(base.get("tags") or [])
    focus = list(base.get("recent_focus") or [])
    evidences = list(base.get("trait_evidence") or [])

    for t in add_tags or []:
        ts = str(t or "").strip()
        if ts:
            tags.append(ts)

    now_iso = now.isoformat()
    for rf in recent_focus or []:
        if isinstance(rf, dict):
            topic = str(rf.get("topic") or "").strip()
        else:
            topic = str(rf or "").strip()
        if topic:
            focus.append({"topic": topic, "updated_at": now_iso})

    fact_clean = str(fact or "").strip()
    excerpt_clean = str(source_excerpt or "").strip()
    if fact_clean:
        evidences.append(
            {
                "fact": fact_clean,
                "source_excerpt": excerpt_clean,
                "episode_id": str(episode_id or "").strip(),
                "channel_id": str(channel_id or "").strip(),
                "recorded_at": now_iso,
            }
        )

    return normalize_portrait(
        {"tags": tags, "recent_focus": focus, "trait_evidence": evidences},
        now=now,
    )


def compact_profile_summary(
    prev_summary: str,
    portrait: dict[str, Any] | None,
    *,
    fact_note: str = "",
    max_chars: int = MAX_PROFILE_SUMMARY_CHARS,
) -> str:
    """Distill profile_summary within max_chars (<=120) without endless paragraph concatenation."""
    pieces: list[str] = []
    seen: set[str] = set()

    def _add(seg: str) -> None:
        s = seg.strip(" ；;，,。")
        if not s:
            return
        low = s.lower()
        if low in seen or any(low in ex for ex in seen):
            return
        seen.add(low)
        pieces.append(s)

    p = portrait if isinstance(portrait, dict) else {}
    tags = [str(t).strip() for t in (p.get("tags") or []) if str(t).strip()]
    if tags:
        _add("、".join(tags[:6]))
    if fact_note.strip():
        _add(fact_note.strip())
    for seg in (prev_summary or "").replace(";", "；").split("；"):
        if seg.strip():
            _add(seg.strip())

    out = ""
    for piece in pieces:
        cand = f"{out}；{piece}" if out else piece
        if len(cand) <= max_chars:
            out = cand
        elif not out:
            out = piece[: max_chars - 1].rstrip(" ；;，,。") + "…"
            break
    return out


class IdentityProfile(BaseModel):
    """Canonical identity anchor preventing speaker mix-ups and alias amnesia."""

    canonical_id: str
    primary_alias: str
    nicknames: list[str] = Field(default_factory=list)
    platform_bindings: dict[str, str] = Field(default_factory=dict)  # "platform:uid" -> display
    intimacy: float = Field(default=0.3, ge=0.0, le=1.0)
    interaction_style: str = ""
    profile_summary: str = ""
    portrait_json: dict[str, Any] = Field(default_factory=dict)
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
