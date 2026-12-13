"""Proactive world perception: idle surfing and silent curiosity lookup.

Architecturally forbidden from holding GatewayPort — cannot broadcast news directly.
"""

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from echosea.cognition.prompt_loader import PromptLoader
from echosea.domain.memory import LingeringThought, WorldContextItem
from echosea.domain.state import CircadianConfig, GlobalState
from echosea.ports.clock import Clock
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest
from echosea.ports.storage import StoragePort
from echosea.ports.web import WebSensePort

_NORM_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def _normalize_title(title: str) -> str:
    return _NORM_RE.sub("", (title or "").strip().lower())


def _surf_dedup_hashes(url: str, title: str) -> list[str]:
    keys: list[str] = []
    clean_url = (url or "").strip()
    if clean_url:
        keys.append(hashlib.sha256(f"url:{clean_url}".encode("utf-8")).hexdigest()[:24])
    norm_title = _normalize_title(title)
    if norm_title:
        keys.append(hashlib.sha256(f"title:{norm_title}".encode("utf-8")).hexdigest()[:24])
    return keys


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
        redis_cache: Any = None,
        seen_ttl_hours: int = 24,
    ) -> None:
        self._web = web
        self._router = router
        self._storage = storage
        self._clock = clock
        self._prompts = prompts
        self._circadian = circadian or CircadianConfig()
        self._redis_cache = redis_cache
        self._seen_ttl_hours = max(24, int(seen_ttl_hours))
        self._seen_items: dict[str, datetime] = {}

    async def _is_already_seen(
        self,
        *,
        url: str,
        title: str,
        now: datetime,
        existing_urls: set[str],
        existing_titles: set[str],
    ) -> bool:
        clean_url = (url or "").strip()
        norm_title = _normalize_title(title)
        if clean_url and clean_url in existing_urls:
            return True
        if norm_title and norm_title in existing_titles:
            return True

        # Prune expired in-memory seen keys
        expired = [k for k, exp in self._seen_items.items() if exp <= now]
        for k in expired:
            self._seen_items.pop(k, None)

        hashes = _surf_dedup_hashes(url, title)
        for h in hashes:
            if h in self._seen_items:
                return True
        if self._redis_cache is not None and hasattr(self._redis_cache, "is_surf_item_seen"):
            for h in hashes:
                try:
                    if await self._redis_cache.is_surf_item_seen(h):
                        self._seen_items[h] = now + timedelta(hours=self._seen_ttl_hours)
                        return True
                except Exception:
                    continue
        return False

    async def _mark_seen(self, *, url: str, title: str, now: datetime) -> None:
        exp = now + timedelta(hours=self._seen_ttl_hours)
        ttl_sec = self._seen_ttl_hours * 3600
        for h in _surf_dedup_hashes(url, title):
            self._seen_items[h] = exp
            if self._redis_cache is not None and hasattr(self._redis_cache, "mark_surf_item_seen"):
                try:
                    await self._redis_cache.mark_surf_item_seen(h, ttl_seconds=ttl_sec)
                except Exception:
                    continue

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

        existing_items = await self._storage.list_valid_world_context(now, limit=100)
        existing_urls = {w.source_url.strip() for w in existing_items if w.source_url}
        existing_titles = {_normalize_title(w.topic) for w in existing_items if w.topic}

        system_prompt = self._prompts.load("world_sense")
        saved: list[WorldContextItem] = []

        for item in feeds:
            if await self._is_already_seen(
                url=item.url,
                title=item.title,
                now=now,
                existing_urls=existing_urls,
                existing_titles=existing_titles,
            ):
                continue

            await self._mark_seen(url=item.url, title=item.title, now=now)

            user_prompt = f"标题：{item.title}\n来源：{item.source}\n摘要：{item.summary}"
            resp = await self._router.complete(
                LLMRequest(
                    channel=BrainChannel.SUBCONSCIOUS,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=768,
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
            if item.url.strip():
                existing_urls.add(item.url.strip())
            norm_topic = _normalize_title(topic)
            if norm_topic:
                existing_titles.add(norm_topic)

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
