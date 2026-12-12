"""Proactive world-sense & silent curiosity web port (mockable in Stage 1)."""

from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field


class WebSearchItem(BaseModel):
    title: str
    snippet: str
    url: str = ""
    source: str = ""
    published_at: datetime | None = None


class FeedItem(BaseModel):
    title: str
    summary: str
    url: str = ""
    source: str = ""
    tags: list[str] = Field(default_factory=list)
    published_at: datetime | None = None


class WebSummary(BaseModel):
    url: str
    title: str
    summary: str
    key_points: list[str] = Field(default_factory=list)


class WebSensePort(Protocol):
    async def search(self, query: str, *, limit: int = 3) -> list[WebSearchItem]: ...

    async def fetch_feeds(
        self, sources: list[str], *, limit: int = 5
    ) -> list[FeedItem]: ...

    async def fetch_summary(self, url: str) -> WebSummary | None: ...
