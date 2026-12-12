"""Mock WebSensePort for Stage 1 deterministic surfing and silent curiosity tests."""

from echosea.ports.web import FeedItem, WebSearchItem, WebSummary


class MockWebSense:
    """In-memory web fixture provider without external network noise."""

    def __init__(
        self,
        *,
        search_fixtures: dict[str, list[WebSearchItem]] | None = None,
        feed_fixtures: list[FeedItem] | None = None,
        summaries: dict[str, WebSummary] | None = None,
    ) -> None:
        self._search_fixtures = search_fixtures or {}
        self._feed_fixtures = feed_fixtures or []
        self._summaries = summaries or {}
        self.search_calls: list[str] = []

    async def search(self, query: str, *, limit: int = 3) -> list[WebSearchItem]:
        self.search_calls.append(query)
        lowered = query.lower()
        for key, items in self._search_fixtures.items():
            if key.lower() in lowered or lowered in key.lower():
                return items[:limit]
        return []

    async def fetch_feeds(
        self, sources: list[str], *, limit: int = 5
    ) -> list[FeedItem]:
        if not sources:
            return self._feed_fixtures[:limit]
        matched = [
            f
            for f in self._feed_fixtures
            if f.source in sources or any(s in f.tags for s in sources)
        ]
        return (matched or self._feed_fixtures)[:limit]

    async def fetch_summary(self, url: str) -> WebSummary | None:
        return self._summaries.get(url)
