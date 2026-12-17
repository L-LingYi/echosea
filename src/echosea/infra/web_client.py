"""Live WebSensePort client supporting Tavily, DeepSeek Official Search, SearXNG, RSS/JSON feeds, and page summary."""

import asyncio
import html
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

from echosea.ports.web import FeedItem, WebSearchItem, WebSummary

logger = logging.getLogger("echosea.web")

VALID_SEARCH_STRATEGIES = (
    "tavily_first",
    "deepseek_first",
    "tavily_only",
    "deepseek_only",
    "searxng_only",
)

_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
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


def parse_json_feed(raw_text: str, *, source: str = "", limit: int = 5) -> list[FeedItem]:
    """Parse first-party JSON hot lists (Weibo, Bilibili, Douyin, Tieba, Zhihu Daily) and JSON Feed 1.1."""
    items: list[FeedItem] = []
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return items
    if not isinstance(data, dict):
        return items

    # 1. Weibo Hot Search: {"data": {"realtime": [{"word": ..., "note": ..., "is_ad": ...}]}}
    inner = data.get("data")
    if isinstance(inner, dict) and isinstance(inner.get("realtime"), list):
        for entry in inner["realtime"]:
            if not isinstance(entry, dict) or entry.get("is_ad"):
                continue
            word = str(entry.get("word") or entry.get("note") or "").strip()
            if not word:
                continue
            cat = str(entry.get("category") or entry.get("label_name") or "").strip()
            num = entry.get("num")
            summary = f"微博热搜{f' · {cat}' if cat else ''}{f' · 热度 {num}' if num else ''}"
            url = f"https://s.weibo.com/weibo?q={urllib.parse.quote(word)}"
            items.append(FeedItem(title=word, summary=summary[:280], url=url, source=source))
            if len(items) >= limit:
                return items
        return items

    # 2. Bilibili Popular / Trending: {"data": {"list": [...]}} or {"data": {"trending": {"list": [...]}}}
    bili_list = None
    if isinstance(inner, dict):
        if isinstance(inner.get("list"), list):
            bili_list = inner["list"]
        elif isinstance(inner.get("trending"), dict) and isinstance(inner["trending"].get("list"), list):
            bili_list = inner["trending"]["list"]
    if bili_list is not None:
        for entry in bili_list:
            if not isinstance(entry, dict):
                continue
            title = str(
                entry.get("title")
                or entry.get("show_name")
                or entry.get("keyword")
                or ""
            ).strip()
            if not title:
                continue
            owner = entry.get("owner") if isinstance(entry.get("owner"), dict) else {}
            author = str(owner.get("name") or "").strip()
            rcmd = entry.get("rcmd_reason") if isinstance(entry.get("rcmd_reason"), dict) else {}
            reason = str(rcmd.get("content") or entry.get("desc") or "").strip()
            summary_parts = [p for p in (f"UP主: {author}" if author else "", reason) if p]
            summary = " | ".join(summary_parts) or "B站热门"
            bvid = str(entry.get("bvid") or "").strip()
            url = str(entry.get("short_link_v2") or "").strip() or (
                f"https://www.bilibili.com/video/{bvid}"
                if bvid
                else f"https://search.bilibili.com/all?keyword={urllib.parse.quote(title)}"
            )
            items.append(FeedItem(title=title, summary=_strip_html(summary)[:280], url=url, source=source))
            if len(items) >= limit:
                return items
        return items

    # 3. Douyin Hot Search: {"word_list": [{"word": ..., "hot_value": ...}]}
    if isinstance(data.get("word_list"), list):
        for entry in data["word_list"]:
            if not isinstance(entry, dict):
                continue
            word = str(entry.get("word") or "").strip()
            if not word:
                continue
            hot = entry.get("hot_value")
            summary = f"抖音热搜{f' · 热度 {hot}' if hot else ''}"
            url = f"https://www.douyin.com/search/{urllib.parse.quote(word)}"
            items.append(FeedItem(title=word, summary=summary[:280], url=url, source=source))
            if len(items) >= limit:
                return items
        return items

    # 4. Baidu Tieba Hot Topics: {"data": {"bang_topic": {"topic_list": [...]}}}
    if isinstance(inner, dict) and isinstance(inner.get("bang_topic"), dict):
        tlist = inner["bang_topic"].get("topic_list")
        if isinstance(tlist, list):
            for entry in tlist:
                if not isinstance(entry, dict):
                    continue
                title = str(entry.get("topic_name") or "").strip()
                if not title:
                    continue
                desc = _strip_html(str(entry.get("topic_desc") or ""))
                discuss = entry.get("discuss_num")
                summary = desc or (f"贴吧热议 · {discuss} 讨论" if discuss else "贴吧热议")
                url = str(entry.get("topic_url") or "").strip() or (
                    f"https://tieba.baidu.com/hottopic/browse/hottopic?topic_name={urllib.parse.quote(title)}"
                )
                items.append(FeedItem(title=title, summary=summary[:280], url=url, source=source))
                if len(items) >= limit:
                    return items
            return items

    # 5. Zhihu Daily: {"stories": [{"title": ..., "hint": ..., "url": ...}]}
    if isinstance(data.get("stories"), list):
        for entry in data["stories"]:
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title") or "").strip()
            if not title:
                continue
            hint = str(entry.get("hint") or "").strip()
            url = str(entry.get("url") or "").strip()
            items.append(FeedItem(title=title, summary=(hint or "知乎日报")[:280], url=url, source=source))
            if len(items) >= limit:
                return items
        return items

    # 6. Generic JSON Feed 1.1: {"items": [{"title": ..., "summary": ..., "url": ...}]}
    if isinstance(data.get("items"), list):
        for entry in data["items"]:
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title") or "").strip()
            if not title:
                continue
            summary = _strip_html(
                str(entry.get("summary") or entry.get("content_text") or entry.get("content_html") or "")
            )
            url = str(entry.get("url") or entry.get("external_url") or "").strip()
            items.append(FeedItem(title=title, summary=summary[:280], url=url, source=source))
            if len(items) >= limit:
                return items
    return items


def parse_feed_payload(raw_text: str, *, source: str = "", limit: int = 5) -> list[FeedItem]:
    """Auto-detect JSON hot-list/feed vs RSS 2.0/Atom XML and parse into FeedItems."""
    stripped = (raw_text or "").lstrip()
    if stripped.startswith(("{", "[")):
        return parse_json_feed(stripped, source=source, limit=limit)
    return parse_rss_or_atom(stripped, source=source, limit=limit)


def get_search_engine_status() -> dict[str, bool]:
    """Return boolean readiness flags for configured web search engines (never exposing keys)."""
    return {
        "tavily_configured": bool(os.getenv("TAVILY_API_KEY", "").strip()),
        "deepseek_configured": bool(
            (os.getenv("DEEPSEEK_SEARCH_API_KEY", "") or os.getenv("DEEPSEEK_API_KEY", "")).strip()
        ),
        "searxng_configured": bool(os.getenv("SEARXNG_BASE_URL", "").strip()),
    }


class LiveWebSense:
    """Production WebSensePort with dual Tavily + DeepSeek Search fallback, SearXNG, and feeds."""

    def __init__(
        self,
        *,
        feed_urls: dict[str, str] | None = None,
        search_timeout: float = 5.0,
        search_strategy: str = "tavily_first",
    ) -> None:
        self._feed_urls = feed_urls or {}
        self._search_timeout = search_timeout
        self._search_strategy = (
            search_strategy if search_strategy in VALID_SEARCH_STRATEGIES else "tavily_first"
        )

    @property
    def search_strategy(self) -> str:
        return self._search_strategy

    def update_search_strategy(self, strategy: str) -> None:
        """Hot-update search engine routing strategy."""
        cleaned = (strategy or "").strip()
        if cleaned in VALID_SEARCH_STRATEGIES:
            self._search_strategy = cleaned

    def update_feeds(self, feed_urls: dict[str, str]) -> None:
        """Hot-update RSS/Atom/JSON feed list."""
        self._feed_urls = dict(feed_urls)

    def _resolve_engine_order(self, strategy: str | None = None) -> list[str]:
        s = strategy or self._search_strategy
        if s == "deepseek_first":
            return ["deepseek", "tavily", "searxng"]
        if s == "tavily_only":
            return ["tavily"]
        if s == "deepseek_only":
            return ["deepseek"]
        if s == "searxng_only":
            return ["searxng"]
        return ["tavily", "deepseek", "searxng"]

    async def search(self, query: str, *, limit: int = 3) -> list[WebSearchItem]:
        cleaned = query.strip()
        if not cleaned:
            return []
        try:
            _, items, _ = await asyncio.wait_for(
                asyncio.to_thread(self._search_sync_with_meta, cleaned, limit, self._search_strategy),
                timeout=max(self._search_timeout + 2.0, 7.0),
            )
            return items
        except Exception:
            return []

    async def test_search(
        self, query: str, *, limit: int = 3, strategy_override: str | None = None
    ) -> dict[str, Any]:
        """Run a live search probe and return engine name, latency, and top results."""
        cleaned = query.strip()
        effective = (
            strategy_override
            if strategy_override in VALID_SEARCH_STRATEGIES
            else self._search_strategy
        )
        if not cleaned:
            return {
                "ok": False,
                "query": "",
                "strategy": effective,
                "engine": "none",
                "elapsed_ms": 0,
                "items": [],
                "errors": ["查询词不能为空"],
            }
        t0 = time.perf_counter()
        try:
            engine, items, errors = await asyncio.wait_for(
                asyncio.to_thread(self._search_sync_with_meta, cleaned, limit, effective),
                timeout=max(self._search_timeout * 2.0, 10.0),
            )
        except Exception as exc:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            return {
                "ok": False,
                "query": cleaned,
                "strategy": effective,
                "engine": "none",
                "elapsed_ms": elapsed_ms,
                "items": [],
                "errors": [f"搜索超时或异常: {exc}"],
            }
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return {
            "ok": bool(items),
            "query": cleaned,
            "strategy": effective,
            "engine": engine,
            "elapsed_ms": elapsed_ms,
            "items": [
                {
                    "title": it.title,
                    "url": it.url,
                    "snippet": it.snippet,
                    "source": it.source,
                }
                for it in items[:limit]
            ],
            "errors": errors,
        }

    def _search_sync(self, query: str, limit: int) -> list[WebSearchItem]:
        _, items, _ = self._search_sync_with_meta(query, limit, self._search_strategy)
        return items

    def _search_sync_with_meta(
        self, query: str, limit: int, strategy: str
    ) -> tuple[str, list[WebSearchItem], list[str]]:
        errors: list[str] = []
        for engine in self._resolve_engine_order(strategy):
            if engine == "tavily":
                tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
                if not tavily_key:
                    continue
                try:
                    items = self._search_tavily(query, limit, tavily_key)
                    if items:
                        return "tavily", items, errors
                    errors.append("tavily: 未返回结果")
                except Exception as exc:
                    logger.warning("[搜索] Tavily 搜索失败，尝试降级: %s", exc)
                    errors.append(f"tavily: {exc}")
            elif engine == "deepseek":
                ds_key = (
                    os.getenv("DEEPSEEK_SEARCH_API_KEY", "") or os.getenv("DEEPSEEK_API_KEY", "")
                ).strip()
                if not ds_key:
                    continue
                try:
                    items = self._search_deepseek(query, limit, ds_key)
                    if items:
                        return "deepseek", items, errors
                    errors.append("deepseek: 未返回结果")
                except Exception as exc:
                    logger.warning("[搜索] DeepSeek 搜索失败，尝试降级: %s", exc)
                    errors.append(f"deepseek: {exc}")
            elif engine == "searxng":
                searx_url = os.getenv("SEARXNG_BASE_URL", "").strip().rstrip("/")
                if not searx_url:
                    continue
                try:
                    items = self._search_searxng(query, limit, searx_url)
                    if items:
                        return "searxng", items, errors
                    errors.append("searxng: 未返回结果")
                except Exception as exc:
                    logger.warning("[搜索] SearXNG 搜索失败: %s", exc)
                    errors.append(f"searxng: {exc}")
        return "none", [], errors


    def search_web_images(self, query: str, max_results: int = 5) -> list[str]:
        """Search web image URLs via existing Tavily API config (include_images=True)."""
        cleaned = str(query or "").strip()
        if not cleaned:
            return []
        api_key = os.getenv("TAVILY_API_KEY", "").strip()
        if not api_key:
            return []
        payload = {
            "api_key": api_key,
            "query": cleaned,
            "max_results": max(1, min(10, int(max_results))),
            "include_images": True,
        }
        req = urllib.request.Request(
            "https://api.tavily.com/search",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": _UA},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self._search_timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            logger.warning("[搜图] Tavily 搜图失败: %s", exc)
            return []
        urls: list[str] = []
        seen: set[str] = set()
        for item in body.get("images") or []:
            raw_url = item.get("url") if isinstance(item, dict) else item
            u = str(raw_url or "").strip()
            if u.startswith(("http://", "https://")) and u not in seen:
                seen.add(u)
                urls.append(u)
                if len(urls) >= max_results:
                    break
        return urls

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

    def _search_deepseek(self, query: str, limit: int, api_key: str) -> list[WebSearchItem]:
        payload = {
            "query": query[:128],
            "count": max(1, int(limit)),
            "need_content": False,
        }
        req = urllib.request.Request(
            "https://api.deepseek.com/v1/tools/search",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._search_timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        raw_results = body.get("results") or body.get("data") or []
        out: list[WebSearchItem] = []
        for r in raw_results[:limit]:
            if not isinstance(r, dict):
                continue
            title = str(r.get("title") or "").strip()
            url = str(r.get("url") or "").strip()
            snippet = str(r.get("summary") or r.get("snippet") or r.get("content") or "").strip()[:320]
            if title or snippet:
                out.append(WebSearchItem(title=title, snippet=snippet, url=url, source="deepseek"))
        return out

    def _fetch_deepseek_url(self, url: str, api_key: str) -> WebSummary | None:
        req = urllib.request.Request(
            "https://api.deepseek.com/v1/tools/fetch",
            data=json.dumps({"url": url}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=max(self._search_timeout, 8.0)) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        title = str(body.get("title") or url).strip()
        content = str(body.get("content") or body.get("markdown") or body.get("summary") or "").strip()
        if not content:
            return None
        return WebSummary(url=url, title=title, summary=content[:1500])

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
        target_urls = [
            (src, self._feed_urls[src]) for src in sources if src in self._feed_urls
        ]
        if not target_urls:
            return []
        per_source = max(2, (limit + len(target_urls) - 1) // len(target_urls))
        buckets: list[list[FeedItem]] = []
        for src, url in target_urls:
            try:
                raw_text = await asyncio.to_thread(self._get_text, url, 6.0)
                parsed = parse_feed_payload(raw_text, source=src, limit=per_source)
                if parsed:
                    buckets.append(parsed)
            except Exception:
                continue
        # Round-robin interleave so every active feed gets represented fairly
        results: list[FeedItem] = []
        idx = 0
        while len(results) < limit:
            added = False
            for bucket in buckets:
                if idx < len(bucket):
                    results.append(bucket[idx])
                    added = True
                    if len(results) >= limit:
                        break
            if not added:
                break
            idx += 1
        return results

    async def fetch_summary(self, url: str) -> WebSummary | None:
        if not url.startswith(("http://", "https://")):
            return None
        try:
            raw_html = await asyncio.to_thread(self._get_text, url, 6.0)
            title_match = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
            title = _strip_html(title_match.group(1)) if title_match else url
            text = _strip_html(raw_html)[:1500]
            if len(text) >= 40:
                return WebSummary(url=url, title=title, summary=text)
        except Exception:
            pass

        ds_key = (
            os.getenv("DEEPSEEK_SEARCH_API_KEY", "") or os.getenv("DEEPSEEK_API_KEY", "")
        ).strip()
        if ds_key:
            try:
                return await asyncio.to_thread(self._fetch_deepseek_url, url, ds_key)
            except Exception as exc:
                logger.warning("[网页抓取] DeepSeek fetch 回退失败: %s", exc)
        return None

    @staticmethod
    def _get_text(url: str, timeout: float) -> str:
        headers = {"User-Agent": _UA}
        low = url.lower()
        if "weibo.com" in low:
            headers = {"User-Agent": _BROWSER_UA, "Referer": "https://weibo.com/"}
        elif "bilibili.com" in low:
            headers = {"User-Agent": _BROWSER_UA, "Referer": "https://www.bilibili.com/"}
        elif "iesdouyin.com" in low or "douyin.com" in low:
            headers = {"User-Agent": _BROWSER_UA, "Referer": "https://www.douyin.com/"}
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")


def download_valid_web_image(
    url: str,
    *,
    timeout: float = 8.0,
    min_bytes: int = 5 * 1024,
    max_bytes: int = 4 * 1024 * 1024,
) -> tuple[bytes, str] | None:
    """Download a candidate web image and validate HTTP 200, image Content-Type, and 5KB-4MB size."""
    import hashlib

    clean_url = str(url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        return None
    req = urllib.request.Request(clean_url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=min(8.0, float(timeout))) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                return None
            ctype = str(resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype not in ("image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif"):
                return None
            data = resp.read(max_bytes + 1)
    except Exception as exc:
        logger.debug("[搜图下载] 下载候选图失败 | url=%s | err=%s", clean_url[:100], exc)
        return None
    if len(data) < min_bytes or len(data) > max_bytes:
        return None
    return data, hashlib.sha256(data).hexdigest()
