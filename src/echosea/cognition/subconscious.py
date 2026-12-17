"""Subconscious stream replacing numeric-threshold gatekeepers."""

import json
from typing import Literal

from pydantic import BaseModel, Field

from echosea.cognition.context_formatter import format_subconscious_context
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBatch
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.domain.state import AgentState
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort


class SubconsciousThought(BaseModel):
    monologue: str = ""
    urge_delta: float = Field(default=0.0, ge=-40.0, le=40.0)
    intent: Literal["silent", "react_emoji", "poke_back", "send_sticker", "speak"] = "silent"
    emoji: str = ""
    sticker_tag: str = ""
    poke_target_id: str = ""
    voice_accent: bool = False
    voice_tone: str = ""
    curiosity_query: str = ""
    image_search_query: str = ""
    reply_target_id: str = ""
    reason: str = ""
    curiosity_notes: str = ""
    commitment_candidate: bool = False
    cancel_commitment_ids: list[str] = Field(default_factory=list)


def _parse_thought(raw_text: str, parsed_json: dict | None) -> SubconsciousThought:
    data = parsed_json
    if data is None:
        text = raw_text.strip()
        if text.startswith("```"):
            lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
            text = "\n".join(lines).strip()
        try:
            loaded = json.loads(text)
            data = loaded if isinstance(loaded, dict) else {}
        except json.JSONDecodeError:
            data = {"monologue": raw_text[:40], "intent": "silent", "reason": "json_fallback"}
    try:
        return SubconsciousThought.model_validate(data)
    except Exception:
        return SubconsciousThought(monologue="刚才走神了", intent="silent", reason="validation_fallback")


class SubconsciousStream:
    """Continuously reads buffered chat, updates monologue/urge, and decides intent."""

    def __init__(
        self,
        *,
        router: BrainRouter,
        storage: StoragePort,
        clock: Clock,
        prompts: PromptLoader,
        world_sense: WorldSenseEngine | None = None,
        persona_name: str = "小呆呆",
        self_aliases: list[str] | None = None,
        persona_anchors: list[str] | None = None,
    ) -> None:
        self._router = router
        self._storage = storage
        self._clock = clock
        self._prompts = prompts
        self._world_sense = world_sense
        self._persona_name = persona_name
        self._self_aliases = list(self_aliases) if self_aliases is not None else ["小呆呆", "呆呆"]
        self._persona_anchors = list(persona_anchors or [])

    def update_persona(
        self,
        *,
        persona_name: str,
        self_aliases: list[str],
        persona_anchors: list[str],
    ) -> None:
        """Hot-update persona identity fields without restarting."""
        self._persona_name = persona_name
        self._self_aliases = list(self_aliases)
        self._persona_anchors = list(persona_anchors)

    async def process(
        self,
        batch: SensoryBatch,
        state: AgentState,
        *,
        cross_channel_hint: str = "",
    ) -> tuple[SubconsciousThought, str]:
        now = self._clock.now()
        ch_state = state.get_channel(batch.channel_id, now)
        lessons = await self._storage.list_recent_lessons(batch.channel_id, limit=4)
        memes = await self._storage.list_active_memes(batch.channel_id, min_vitality=10.0)
        world_items = await self._storage.list_valid_world_context(now, limit=6)
        episodes = await self._storage.list_recent_episodes(batch.channel_id, limit=5)
        active_commitments = await self._storage.list_commitments(channel_id=batch.channel_id, status="pending")
        alias_map: dict[str, str] = {}
        identity_profiles: dict[str, object] = {}
        try:
            for prof in await self._storage.list_identities():
                alias_map[prof.canonical_id] = prof.primary_alias
                identity_profiles[prof.canonical_id] = prof
                for bkey in prof.platform_bindings:
                    alias_map[bkey] = prof.primary_alias
        except Exception:
            pass

        system_prompt = self._prompts.load("subconscious")
        ctx = format_subconscious_context(
            now=now,
            global_state=state.global_state,
            channel_state=ch_state,
            latest_events=batch.events,
            recent_history=batch.recent_history,
            lessons=lessons,
            memes=memes,
            world_items=world_items,
            episodes=episodes,
            persona_name=self._persona_name,
            self_aliases=self._self_aliases,
            persona_anchors=self._persona_anchors,
            cross_channel_hint=cross_channel_hint,
            alias_map=alias_map,
            active_commitments=active_commitments,
            identity_profiles=identity_profiles,  # type: ignore[arg-type]
        )

        thought = await self._invoke(system_prompt, ctx)

        # Optional one-shot silent curiosity lookup before finalizing decision
        if thought.curiosity_query and self._world_sense is not None:
            notes = await self._world_sense.silent_lookup(thought.curiosity_query)
            if notes:
                ctx = format_subconscious_context(
                    now=now,
                    global_state=state.global_state,
                    channel_state=ch_state,
                    latest_events=batch.events,
                    recent_history=batch.recent_history,
                    lessons=lessons,
                    memes=memes,
                    world_items=world_items,
                    episodes=episodes,
                    curiosity_notes=notes,
                    persona_name=self._persona_name,
                    self_aliases=self._self_aliases,
                    persona_anchors=self._persona_anchors,
                    alias_map=alias_map,
                    active_commitments=active_commitments,
                    identity_profiles=identity_profiles,  # type: ignore[arg-type]
                )
                thought = await self._invoke(system_prompt, ctx)
                thought.curiosity_notes = notes

        ch_state.apply_interaction(urge_delta=thought.urge_delta, now=now)
        return thought, ctx

    async def _invoke(self, system_prompt: str, user_prompt: str) -> SubconsciousThought:
        resp = await self._router.complete(
            LLMRequest(
                channel=BrainChannel.SUBCONSCIOUS,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=2048,
                temperature=0.6,
                expect_json=True,
            )
        )
        return _parse_thought(resp.text, resp.parsed_json)
