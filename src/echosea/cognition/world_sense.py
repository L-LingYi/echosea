"""Proactive world perception: idle surfing and silent curiosity lookup.

Architecturally forbidden from holding GatewayPort — cannot broadcast news directly.
"""

import json
import uuid
from datetime import timedelta

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.memory import LingeringThought, WorldContextItem
from echosea.domain.state import CircadianConfig, GlobalState
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort
from echosea.ports.web import WebSensePort


def _parse_json_safe(raw: str, parsed: dict | None) -> dict:
    if parsed is not None:
        return parsed
    text = raw.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


class WorldSenseEngine:
    """Internalizes external internet context without turning into a news broadcaster."""

    def __init__(
        self,
        *,
        web: WebSensePort,
        router: BrainRouter,
        storage: StoragePort,
        clock: Clock,
        prompts: PromptLoader,
        circadian: CircadianConfig | None = None,
    ) -> None:
        self._web = web
        self._router = router
        self._storage = storage
        self._clock = clock
        self._prompts = prompts
        self._circadian = circadian or CircadianConfig()

    async def idle_surf(
        self,
        *,
        channel_id: str,
        global_state: GlobalState,
        sources: list[str],
        ttl_hours: int = 8,
    ) -> list[WorldContextItem]:
        """Low-frequency idle surfing gated by circadian sleep window and global energy."""
        now = self._clock.now()
        if self._circadian.is_sleep_window(now.hour) or global_state.energy < 35.0:
            return []

        feeds = await self._web.fetch_feeds(sources, limit=4)
        if not feeds:
            return []

        system_prompt = self._prompts.load("world_sense")
        saved: list[WorldContextItem] = []

        for item in feeds:
            user_prompt = f"标题：{item.title}\n来源：{item.source}\n摘要：{item.summary}"
            resp = await self._router.complete(
                LLMRequest(
                    channel=BrainChannel.SUBCONSCIOUS,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=220,
                    temperature=0.5,
                    expect_json=True,
                )
            )
            data = _parse_json_safe(resp.text, resp.parsed_json)
            if not data.get("interesting"):
                continue

            take = str(data.get("subjective_take", "")).strip()
            topic = str(data.get("topic", item.title)).strip()
            if not take:
                continue

            world_item = WorldContextItem(
                item_id=f"wc-{uuid.uuid4().hex[:8]}",
                topic=topic,
                subjective_take=take,
                source_url=item.url,
                related_aliases=list(data.get("related_aliases", [])),
                created_at=now,
                expires_at=now + timedelta(hours=ttl_hours),
            )
            await self._storage.add_world_context(world_item)
            saved.append(world_item)

            if data.get("promote_to_thought") and data.get("thought_text"):
                thought = LingeringThought(
                    thought_id=f"lt-{uuid.uuid4().hex[:8]}",
                    channel_id=channel_id,
                    thought_text=str(data["thought_text"]).strip(),
                    evidence_excerpt=item.title,
                    mood_affinity="curious",
                    source="world_sense",
                    created_at=now,
                    expires_at=now + timedelta(hours=18),
                )
                await self._storage.add_lingering_thought(thought)

        return saved

    async def silent_lookup(self, query: str) -> str:
        """Background low-latency meme/term lookup with zero filler bubble."""
        cleaned = query.strip()
        if not cleaned:
            return ""
        items = await self._web.search(cleaned, limit=2)
        if not items:
            return ""
        return "\n".join(f"- {it.title}: {it.snippet}" for it in items)
