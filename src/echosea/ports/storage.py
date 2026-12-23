"""Unified storage port for identities, living memories, feedback, and state."""

from datetime import datetime
from typing import Protocol

from echosea.domain.memory import (
    CorePersonaProposal,
    DailyMoodNote,
    ScheduledCommitment,
    DynamicMeme,
    EpisodicMemory,
    IdentityProfile,
    LingeringThought,
    UtteranceFeedback,
    WorldContextItem,
)
from echosea.domain.state import AgentState


class StoragePort(Protocol):
    # --- Identity Graph ---
    async def resolve_identity(
        self, platform: str, platform_user_id: str
    ) -> IdentityProfile | None: ...

    async def find_identities_by_text(self, text: str) -> list[IdentityProfile]: ...

    async def list_identities(self) -> list[IdentityProfile]: ...

    async def get_identity(self, canonical_id: str) -> IdentityProfile | None: ...

    async def upsert_identity(self, profile: IdentityProfile) -> None: ...

    async def delete_identity(self, canonical_id: str) -> bool: ...

    # --- Episodic Memories ---
    async def add_episodic_memory(self, memory: EpisodicMemory) -> None: ...

    async def list_recent_episodes(
        self, channel_id: str, *, limit: int = 10, include_cross_channel: bool = True
    ) -> list[EpisodicMemory]: ...

    async def list_episodes_for_identity(
        self,
        canonical_id: str,
        *,
        limit: int = 50,
        profile: IdentityProfile | None = None,
        exclude_aliases: list[str] | None = None,
    ) -> list[EpisodicMemory]: ...

    async def delete_episodic_memory(self, memory_id: str) -> bool: ...

    # --- Dynamic Meme Pool ---
    async def list_active_memes(
        self, channel_id: str, *, min_vitality: float = 10.0
    ) -> list[DynamicMeme]: ...

    async def list_all_memes(self, *, min_vitality: float = 0.0) -> list[DynamicMeme]: ...

    async def upsert_meme(self, meme: DynamicMeme) -> None: ...

    async def delete_meme(self, meme_id: str) -> bool: ...

    async def prune_dead_memes(self, *, threshold: float = 0.0) -> int: ...

    # --- Utterance Feedback Loop ---
    async def save_feedback(self, feedback: UtteranceFeedback) -> None: ...

    async def list_recent_lessons(
        self, channel_id: str, *, limit: int = 5
    ) -> list[UtteranceFeedback]: ...

    async def list_warm_highlights(
        self, channel_id: str | None = None, *, limit: int = 3
    ) -> list[UtteranceFeedback]: ...

    # --- Lingering Thoughts & World Context ---
    async def add_lingering_thought(self, thought: LingeringThought) -> None: ...

    async def mark_thought_used(self, thought_id: str, used_at: datetime) -> None: ...

    async def list_active_thoughts(
        self, channel_id: str, now: datetime
    ) -> list[LingeringThought]: ...

    async def list_all_active_thoughts(
        self, now: datetime, *, limit: int = 30
    ) -> list[LingeringThought]: ...

    async def add_world_context(self, item: WorldContextItem) -> None: ...

    async def list_valid_world_context(
        self, now: datetime, *, limit: int = 8
    ) -> list[WorldContextItem]: ...

    # --- Bounded Core Persona Proposals ---
    async def add_core_proposal(self, proposal: CorePersonaProposal) -> None: ...

    async def list_pending_proposals(self) -> list[CorePersonaProposal]: ...

    async def list_proposals(
        self, *, status: str | None = None
    ) -> list[CorePersonaProposal]: ...

    async def update_proposal(
        self,
        proposal_id: str,
        *,
        status: str,
        proposed_change: str | None = None,
    ) -> CorePersonaProposal | None: ...

    # --- Agent State ---
    async def load_state(self) -> AgentState | None: ...

    async def save_state(self, state: AgentState) -> None: ...

    # --- Personal Single-Shot Commitments ---
    async def add_commitment(self, commitment: ScheduledCommitment) -> bool: ...

    async def list_commitments(
        self, *, channel_id: str | None = None, status: str | None = None
    ) -> list[ScheduledCommitment]: ...

    async def update_commitment(
        self,
        commitment_id: str,
        *,
        status: str,
        run_count: int | None = None,
        executed_at: datetime | None = None,
        due_at: datetime | None = None,
        ignored_streak: int | None = None,
    ) -> ScheduledCommitment | None: ...

    # --- Dreamer Bedtime Mood Notes ---
    async def upsert_daily_mood_note(self, note: DailyMoodNote) -> None: ...

    async def get_latest_daily_mood_note(self, channel_id: str = "") -> DailyMoodNote | None: ...
