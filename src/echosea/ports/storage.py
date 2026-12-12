"""Unified storage port for identities, living memories, feedback, and state."""

from datetime import datetime
from typing import Protocol

from echosea.domain.memory import (
    CorePersonaProposal,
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

    async def upsert_identity(self, profile: IdentityProfile) -> None: ...

    # --- Episodic Memories ---
    async def add_episodic_memory(self, memory: EpisodicMemory) -> None: ...

    async def list_recent_episodes(
        self, channel_id: str, *, limit: int = 10, include_cross_channel: bool = True
    ) -> list[EpisodicMemory]: ...

    # --- Dynamic Meme Pool ---
    async def list_active_memes(
        self, channel_id: str, *, min_vitality: float = 10.0
    ) -> list[DynamicMeme]: ...

    async def upsert_meme(self, meme: DynamicMeme) -> None: ...

    async def prune_dead_memes(self, *, threshold: float = 0.0) -> int: ...

    # --- Utterance Feedback Loop ---
    async def save_feedback(self, feedback: UtteranceFeedback) -> None: ...

    async def list_recent_lessons(
        self, channel_id: str, *, limit: int = 5
    ) -> list[UtteranceFeedback]: ...

    async def list_warm_highlights(
        self, channel_id: str, *, limit: int = 3
    ) -> list[UtteranceFeedback]: ...

    # --- Lingering Thoughts & World Context ---
    async def add_lingering_thought(self, thought: LingeringThought) -> None: ...

    async def list_active_thoughts(
        self, channel_id: str, now: datetime
    ) -> list[LingeringThought]: ...

    async def add_world_context(self, item: WorldContextItem) -> None: ...

    async def list_valid_world_context(
        self, now: datetime, *, limit: int = 8
    ) -> list[WorldContextItem]: ...

    # --- Bounded Core Persona Proposals ---
    async def add_core_proposal(self, proposal: CorePersonaProposal) -> None: ...

    async def list_pending_proposals(self) -> list[CorePersonaProposal]: ...

    # --- Agent State ---
    async def load_state(self) -> AgentState | None: ...

    async def save_state(self, state: AgentState) -> None: ...
