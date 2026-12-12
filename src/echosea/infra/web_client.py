"""Live WebSensePort client supporting Tavily/SearXNG search, RSS/Atom feeds, and page summary."""

import asyncio
import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from echosea.ports.web import FeedItem, WebSearchItem, WebSummary

_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


def parse_rss_or_atom(xml_text: str, *, source: str = "", limit: int = 5) -> list[FeedItem]:
    """Parse standard RSS 2.0 or Atom XML feeds cleanly without external libraries."""
    items: list[FeedItem] = []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return items

    # RSS 2.0: <rss><channel><item>
    for node in root.findall(".//item")[:limit]:
        title = (node.findtext("title") or "").strip()
        desc = _strip_html(node.findtext("description") or "")
        link = (node.findtext("link") or "").strip()
        if title:
            items.append(FeedItem(title=title, summary=desc[:280], url=link, source=source))

    if items:
        return items

    # Atom: <feed xmlns="..."><entry>
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall(".//atom:entry", ns) or root.findall(".//entry")
    for entry in entries[:limit]:
        title = (entry.findtext("atom:title", namespaces=ns) or entry.findtext("title") or "").strip()
        summary_raw = (
            entry.findtext("atom:summary", namespaces=ns)
            or entry.findtext("summary")
            or entry.findtext("atom:content", namespaces=ns)
            or ""
        )
        link_el = entry.find("atom:link", ns)
        if link_el is None:
            link_el = entry.find("link")
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
        if title:
            items.append(
                FeedItem(title=title, summary=_strip_html(summary_raw)[:280], url=link, source=source)
            )
    return items


def _strip_html(raw: str) -> str:
    no_scripts = _SCRIPT_STYLE_RE.sub(" ", raw)
    no_tags = _TAG_RE.sub(" ", no_scripts)
    return _SPACE_RE.sub(" ", html.unescape(no_tags)).strip()


class LiveWebSense:
    """Production WebSensePort with 4s silent-search timeout and RSS/Atom feed fetching."""

    def __init__(
        self,
        *,
        feed_urls: dict[str, str] | None = None,
        search_timeout: float = 4.0,
    ) -> None:
        self._feed_urls = feed_urls or {}
        self._search_timeout = search_timeout

    def update_feeds(self, feed_urls: dict[str, str]) -> None:
        """Hot-update RSS/Atom feed list."""
        self._feed_urls = dict(feed_urls)

    async def search(self, query: str, *, limit: int = 3) -> list[WebSearchItem]:
        cleaned = query.strip()
        if not cleaned:
            return []
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._search_sync, cleaned, limit),
                timeout=self._search_timeout,
            )
        except Exception:
            return []

    def _search_sync(self, query: str, limit: int) -> list[WebSearchItem]:
        tavily_key = os.getenv("TAVILY_API_KEY", "")
        if tavily_key:
            return self._search_tavily(query, limit, tavily_key)

        searx_url = os.getenv("SEARXNG_BASE_URL", "").rstrip("/")
        if searx_url:
            return self._search_searxng(query, limit, searx_url)
        return []

    def _search_tavily(self, query: str, limit: int, api_key: str) -> list[WebSearchItem]:
        req = urllib.request.Request(
            "https://api.tavily.com/search",
            data=json.dumps({"api_key": api_key, "query": query, "max_results": limit}).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": _UA},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._search_timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return [
            WebSearchItem(
                title=str(r.get("title", "")),
                snippet=str(r.get("content", ""))[:300],
                url=str(r.get("url", "")),
                source="tavily",
            )
            for r in body.get("results", [])[:limit]
        ]

    def _search_searxng(self, query: str, limit: int, base_url: str) -> list[WebSearchItem]:
        qs = urllib.parse.urlencode({"q": query, "format": "json"})
        req = urllib.request.Request(
            f"{base_url}/search?{qs}", headers={"User-Agent": _UA}
        )
        with urllib.request.urlopen(req, timeout=self._search_timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return [
            WebSearchItem(
                title=str(r.get("title", "")),
                snippet=str(r.get("content", ""))[:300],
                url=str(r.get("url", "")),
                source="searxng",
            )
            for r in body.get("results", [])[:limit]
        ]

    async def fetch_feeds(self, sources: list[str], *, limit: int = 5) -> list[FeedItem]:
        results: list[FeedItem] = []
        target_urls = [
            (src, self._feed_urls[src]) for src in sources if src in self._feed_urls
        ]
        for src, url in target_urls:
            try:
                xml_text = await asyncio.to_thread(self._get_text, url, 6.0)
                results.extend(parse_rss_or_atom(xml_text, source=src, limit=limit))
            except Exception:
                continue
        return results[:limit]

    async def fetch_summary(self, url: str) -> WebSummary | None:
        if not url.startswith(("http://", "https://")):
            return None
        try:
            raw_html = await asyncio.to_thread(self._get_text, url, 6.0)
        except Exception:
            return None
        title_match = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
        title = _strip_html(title_match.group(1)) if title_match else url
        text = _strip_html(raw_html)[:1500]
        return WebSummary(url=url, title=title, summary=text)

    @staticmethod
    def _get_text(url: str, timeout: float) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
