"""Internet Hot-Topic & External Perception Dual-Channel Service:
- Slow Channel: Scheduled RSS/JSON feed ingestion -> distilled into character's '今日刷网简报'
  injected as background context in chat (NEVER broadcast/spammed to groups).
- Fast Channel: LLM-autonomous web search & webpage reading with 3-tier zero-config fallback:
  1) Configured 'web_search' slot provider (Tavily/Serper/Bocha/SearXNG/custom)
  2) Local/Docker SearXNG JSON endpoint (no API key required)
  3) Built-in pure-httpx free search fallback (Bing / DuckDuckGo HTML)
"""
from __future__ import annotations

import html
import ipaddress
import logging
import re
import time
import socket
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import local_now
from app.models.db import DailyBriefing, HotTopicSource, ModelProvider
from app.security import decrypt_secret

logger = logging.getLogger(__name__)

FAST_SEARCH_TRIGGERS = (
    "什么梗",
    "啥梗",
    "热搜",
    "最新消息",
    "发生什么事",
    "发生了啥",
    "帮我查",
    "搜一下",
    "今天新闻",
    "刚发布",
)

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


WEB_SEARCH_PRESET_MODELS: list[dict[str, str]] = [
    {
        "id": "deepseek-search",
        "label": "DeepSeek 官方搜索 (/v1/tools/search · 推荐)",
        "base_url": "https://api.deepseek.com/v1/tools/search",
        "meta": "deepseek_search",
    },
    {
        "id": "tavily-search",
        "label": "Tavily Search API",
        "base_url": "https://api.tavily.com/search",
        "meta": "tavily",
    },
    {
        "id": "searxng",
        "label": "自建 SearXNG JSON 搜索",
        "base_url": "http://searxng:8080/search",
        "meta": "searxng",
    },
]


def build_deepseek_search_url(base_url: str) -> str:
    """Normalize DeepSeek official Search API URL to .../v1/tools/search."""
    clean = (base_url or "https://api.deepseek.com/v1/tools/search").strip().rstrip("/")
    if clean.endswith("/tools/search"):
        return clean
    if clean.endswith("/v1"):
        return f"{clean}/tools/search"
    return f"{clean}/v1/tools/search"


def is_deepseek_search_provider(provider: Any) -> bool:
    """Detect whether a configured ModelProvider targets DeepSeek's native /v1/tools/search API."""
    proto = str(getattr(provider, "protocol", "") or "").strip().lower()
    url = str(getattr(provider, "base_url", "") or "").strip().lower()
    slot = str(getattr(provider, "slot", "") or "").strip().lower()
    if proto == "deepseek_search":
        return True
    return "/tools/search" in url or (slot == "web_search" and "api.deepseek.com" in url)


def needs_fast_web_search(text: str) -> bool:
    """Legacy keyword heuristic kept for backward compatibility."""
    return any(cue in text for cue in FAST_SEARCH_TRIGGERS)


class _BingHTMLParser(HTMLParser):
    """Extract search result titles, URLs, and snippets from Bing SERP HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_algo = False
        self._algo_depth = 0
        self._in_title_link = False
        self._in_snippet = False
        self._title_parts: list[str] = []
        self._snippet_parts: list[str] = []
        self._current_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if tag == "li" and "b_algo" in cls.split():
            self._in_algo = True
            self._algo_depth = 1
            self._title_parts = []
            self._snippet_parts = []
            self._current_url = ""
            return
        if not self._in_algo:
            return
        if tag == "li":
            self._algo_depth += 1
        elif tag == "a" and not self._current_url and (attr_map.get("href") or "").startswith("http"):
            self._current_url = str(attr_map["href"])
            self._in_title_link = True
        elif tag in ("p", "div") and ("b_caption" in cls or "b_lineclamp" in cls or "b_algoSlug" in cls):
            self._in_snippet = True

    def handle_endtag(self, tag: str) -> None:
        if not self._in_algo:
            return
        if tag == "a" and self._in_title_link:
            self._in_title_link = False
        elif tag in ("p", "div") and self._in_snippet:
            self._in_snippet = False
        elif tag == "li":
            self._algo_depth -= 1
            if self._algo_depth <= 0:
                title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
                snippet = re.sub(r"\s+", " ", "".join(self._snippet_parts)).strip()
                if title and self._current_url:
                    self.results.append(
                        {"title": title, "url": self._current_url, "snippet": snippet}
                    )
                self._in_algo = False

    def handle_data(self, data: str) -> None:
        if not self._in_algo:
            return
        if self._in_title_link:
            self._title_parts.append(data)
        elif self._in_snippet:
            self._snippet_parts.append(data)


class _DDGHTMLParser(HTMLParser):
    """Extract search results from DuckDuckGo HTML endpoint."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []
        self._cur_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = (attr_map.get("class") or "").split()
        if tag == "a" and "result__a" in cls:
            raw_href = str(attr_map.get("href") or "")
            if "uddg=" in raw_href:
                qs = parse_qs(urlparse(raw_href).query)
                raw_href = unquote(qs.get("uddg", [raw_href])[0])
            self._cur_url = raw_href
            self._cur_title = []
            self._cur_snippet = []
            self._in_title = True
        elif tag in ("a", "div", "span") and "result__snippet" in cls:
            self._in_snippet = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
        elif self._in_snippet and tag in ("a", "div", "span"):
            self._in_snippet = False
            title = re.sub(r"\s+", " ", "".join(self._cur_title)).strip()
            snippet = re.sub(r"\s+", " ", "".join(self._cur_snippet)).strip()
            if title and self._cur_url:
                self.results.append({"title": title, "url": self._cur_url, "snippet": snippet})
            self._cur_url = ""

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


class _ReadableTextParser(HTMLParser):
    """Extract readable text from HTML while ignoring script/style/noscript tags."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in ("script", "style", "noscript", "svg"):
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style", "noscript", "svg") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag.lower() in ("p", "div", "li", "h1", "h2", "h3", "br", "tr"):
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def text(self) -> str:
        joined = "".join(self._chunks)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in joined.splitlines()]
        return "\n".join(ln for ln in lines if ln)


_PRIVATE_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)
_PROXY_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_fake_ip: bool) -> bool:
    if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
        return True
    if any(ip_obj in net for net in _PRIVATE_NETS):
        return True
    if not allow_fake_ip and ip_obj in _PROXY_FAKE_IP_NET:
        return True
    return False


def _is_public_http_url(url: str) -> bool:
    """Block non-HTTP(S) schemes and private/loopback/link-local hosts to prevent SSRF."""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        return not _is_forbidden_ip(ip_obj, allow_fake_ip=False)
    except ValueError:
        pass
    if "." not in host:
        return False
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        for info in infos:
            addr = info[4][0]
            ip_obj = ipaddress.ip_address(addr.split("%")[0])
            if _is_forbidden_ip(ip_obj, allow_fake_ip=True):
                return False
    except Exception:
        return True
    return True


class WebPerceptionService:
    """Dual-channel external awareness (Slow Daily Briefing + Fast On-Demand / Autonomous Search)."""

    def __init__(
        self,
        master_key: str,
        feed_fetcher: Callable[[str], Awaitable[str]] | None = None,
        search_caller: Callable[[str], Awaitable[list[dict[str, str]]]] | None = None,
        searxng_url: str = "",
        default_free_search_enabled: bool = True,
        search_timeout_seconds: float = 8.0,
        webpage_fetch_enabled: bool = True,
        timezone_name: str = "Asia/Shanghai",
    ) -> None:
        self.master_key = master_key
        self._feed_fetcher = feed_fetcher
        self._search_caller = search_caller
        self.searxng_url = searxng_url.strip().rstrip("/")
        self.default_free_search_enabled = default_free_search_enabled
        self.search_timeout_seconds = search_timeout_seconds
        self.webpage_fetch_enabled = webpage_fetch_enabled
        self.timezone_name = timezone_name
        self._link_preview_cache: dict[str, tuple[float, str]] = {}

    async def refresh_daily_briefing(self, session: AsyncSession) -> DailyBriefing | None:
        """Slow channel: fetch enabled RSS/Atom/JSON sources and distill today's background briefing."""
        stmt = select(HotTopicSource).where(HotTopicSource.is_enabled.is_(True))
        sources = list((await session.execute(stmt)).scalars().all())
        if not sources:
            return None

        per_source_buckets: list[list[dict[str, Any]]] = []
        for src in sources:
            try:
                raw = await self._fetch_feed(src.feed_url)
                titles = self._parse_feed_titles(raw)[:5]
                bucket = [{"source": src.name, "category": src.category, "title": t} for t in titles]
                if bucket:
                    per_source_buckets.append(bucket)
            except Exception as exc:
                logger.warning("Hot topic feed '%s' failed: %s", src.name, exc)

        # Round-robin interleave across enabled sources so every source gets fair coverage (cap 15)
        collected: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        max_depth = max((len(b) for b in per_source_buckets), default=0)
        for idx in range(max_depth):
            for bucket in per_source_buckets:
                if idx >= len(bucket):
                    continue
                item = bucket[idx]
                norm_title = item["title"].strip().lower()
                if norm_title in seen_titles:
                    continue
                seen_titles.add(norm_title)
                collected.append(item)
                if len(collected) >= 20:
                    break
            if len(collected) >= 20:
                break

        if not collected:
            return None

        digest_lines = [f"· [{item['category']}/{item['source']}] {item['title']}" for item in collected]
        digest_text = "今日刷网简报（仅供聊天背景常识，绝不主动群发播报）：\n" + "\n".join(digest_lines)

        briefing = DailyBriefing(
            briefing_date=local_now(self.timezone_name).date(),
            category="daily",
            digest_text=digest_text,
            source_items=collected,
        )
        session.add(briefing)
        await session.flush()
        return briefing

    async def get_latest_briefing_text(self, session: AsyncSession) -> str:
        stmt = select(DailyBriefing).order_by(DailyBriefing.created_at.desc()).limit(1)
        row = (await session.execute(stmt)).scalar_one_or_none()
        return row.digest_text if row else ""

    @staticmethod
    def _format_search_items(items: list[dict[str, Any]], max_results: int = 5) -> str:
        lines: list[str] = []
        for idx, it in enumerate(items[:max_results], start=1):
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or "").strip()
            snippet = str(it.get("summary") or it.get("content") or it.get("snippet") or "").strip()
            url = str(it.get("url") or "").strip()
            date_str = str(it.get("date") or "").strip()
            site_name = str(it.get("site_name") or "").strip()
            if not (title or snippet):
                continue
            meta_bits = [b for b in (site_name, date_str) if b]
            meta_prefix = f"[{' · '.join(meta_bits)}] " if meta_bits else ""
            row = f"{idx}. {meta_prefix}{title}: {snippet}" if snippet else f"{idx}. {meta_prefix}{title}"
            if url:
                row += f" ({url})"
            lines.append(row)
        return "\n".join(lines)

    @staticmethod
    async def query_deepseek_search(
        base_url: str,
        api_key: str,
        query: str,
        *,
        max_results: int = 5,
        headers: dict[str, str] | None = None,
        extra_body: dict[str, Any] | None = None,
        timeout: float = 8.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, str]]:
        """Call DeepSeek official Search API (POST /v1/tools/search) and normalize results."""
        search_url = build_deepseek_search_url(base_url)
        req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        if api_key:
            req_headers["Authorization"] = f"Bearer {api_key}"
        clamped_max = max(1, min(10, int(max_results or 5)))
        payload: dict[str, Any] = {"query": query, "max_results": clamped_max}
        if isinstance(extra_body, dict):
            payload.update(extra_body)
        t_val = max(2.0, float(timeout or 8.0))
        req_timeout = httpx.Timeout(t_val, connect=min(3.0, t_val))
        if http_client is not None:
            resp = await http_client.post(search_url, headers=req_headers, json=payload, timeout=req_timeout)
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=req_timeout) as client:
                resp = await client.post(search_url, headers=req_headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        raw_items = data.get("results") or data.get("data") or []
        results: list[dict[str, str]] = []
        for r in raw_items[:clamped_max]:
            if not isinstance(r, dict):
                continue
            results.append(
                {
                    "title": str(r.get("title") or "").strip(),
                    "url": str(r.get("url") or "").strip(),
                    "summary": str(r.get("summary") or r.get("content") or r.get("snippet") or "").strip(),
                    "date": str(r.get("date") or "").strip(),
                    "site_name": str(r.get("site_name") or "").strip(),
                }
            )
        return results

    async def _query_searxng(
        self,
        base_url: str,
        query: str,
        max_results: int = 5,
        headers: dict[str, str] | None = None,
        timeout: float = 3.0,
    ) -> list[dict[str, str]]:
        search_url = base_url if base_url.rstrip("/").endswith("/search") else f"{base_url.rstrip('/')}/search"
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=1.5), follow_redirects=True) as client:
            resp = await client.get(
                search_url,
                params={"q": query, "format": "json", "language": "zh-CN"},
                headers=headers or {},
            )
            resp.raise_for_status()
            data = resp.json()
        raw_items = data.get("results") or data.get("data") or []
        return [
            {
                "title": str(r.get("title") or ""),
                "url": str(r.get("url") or ""),
                "snippet": str(r.get("content") or r.get("snippet") or ""),
            }
            for r in raw_items[:max_results]
            if isinstance(r, dict)
        ]

    async def _free_web_search(self, query: str, max_results: int = 5) -> list[dict[str, str]]:
        """Zero-API-key built-in search fallback (Bing CN HTML -> DuckDuckGo HTML)."""
        encoded = quote_plus(query)
        attempt_timeout = min(float(self.search_timeout_seconds), 4.5)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(attempt_timeout, connect=min(2.5, attempt_timeout)),
            follow_redirects=True,
            headers=_BROWSER_HEADERS,
        ) as client:
            # 1. Bing (works reliably across CN & global networks without API key)
            for bing_url in (
                f"https://cn.bing.com/search?q={encoded}&setlang=zh-hans",
                f"https://www.bing.com/search?q={encoded}",
            ):
                try:
                    resp = await client.get(bing_url)
                    if resp.status_code == 200 and resp.text:
                        parser = _BingHTMLParser()
                        parser.feed(resp.text)
                        if parser.results:
                            return parser.results[:max_results]
                except Exception as exc:
                    logger.debug("Free Bing search attempt failed (%s): %s", bing_url, exc)

            # 2. DuckDuckGo HTML fallback (global networks)
            try:
                resp = await client.get(f"https://html.duckduckgo.com/html/?q={encoded}")
                if resp.status_code == 200 and resp.text:
                    parser = _DDGHTMLParser()
                    parser.feed(resp.text)
                    if parser.results:
                        return parser.results[:max_results]
            except Exception as exc:
                logger.debug("Free DDG HTML search failed: %s", exc)
        return []

    async def fast_search(self, session: AsyncSession, query: str, max_results: int = 5) -> str:
        """Execute search across configured slot -> SearXNG -> zero-API built-in fallback."""
        query = (query or "").strip()
        if not query:
            return ""

        if self._search_caller is not None:
            items = await self._search_caller(query)
            return self._format_search_items(items or [], max_results=max_results)

        # Tier 1: Configured 'web_search' slot in Model Control Center
        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == "web_search", ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        providers = list((await session.execute(stmt)).scalars().all())
        for provider in providers:
            api_key = decrypt_secret(provider.api_key_enc, self.master_key)
            extra = provider.extra_config or {}
            headers = {"Content-Type": "application/json"}
            if isinstance(extra.get("extra_headers"), dict):
                headers.update({str(k): str(v) for k, v in extra["extra_headers"].items()})
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            req_max_results = max_results
            if extra.get("max_results") is not None:
                try:
                    req_max_results = max(1, min(10, int(extra["max_results"])))
                except (TypeError, ValueError):
                    req_max_results = max_results
            req_timeout = max(2.0, float(provider.timeout_seconds or self.search_timeout_seconds))
            t0 = time.perf_counter()
            try:
                if is_deepseek_search_provider(provider):
                    items = await self.query_deepseek_search(
                        provider.base_url,
                        api_key,
                        query,
                        max_results=req_max_results,
                        headers=headers,
                        extra_body=extra.get("extra_body") if isinstance(extra.get("extra_body"), dict) else None,
                        timeout=req_timeout,
                    )
                else:
                    is_get = (
                        str(extra.get("method", "")).upper() == "GET"
                        or provider.protocol == "searxng"
                        or "searx" in provider.name.lower()
                        or "searx" in provider.base_url.lower()
                        or (provider.base_url.rstrip("/").endswith("/search") and not api_key)
                    )
                    if is_get:
                        items = await self._query_searxng(
                            provider.base_url,
                            query,
                            max_results=req_max_results,
                            headers=headers,
                            timeout=req_timeout,
                        )
                    else:
                        payload_body: dict[str, Any] = {"query": query, "max_results": req_max_results}
                        if isinstance(extra.get("extra_body"), dict):
                            payload_body.update(extra["extra_body"])
                        async with httpx.AsyncClient(timeout=httpx.Timeout(req_timeout, connect=min(3.0, req_timeout))) as client:
                            resp = await client.post(
                                provider.base_url,
                                headers=headers,
                                json=payload_body,
                            )
                            resp.raise_for_status()
                            data = resp.json()
                            items = data.get("results") or data.get("data") or []
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                provider.last_health_status = "healthy"
                provider.last_health_ms = elapsed_ms
                provider.last_checked_at = datetime.now(timezone.utc)
                formatted = self._format_search_items(items, max_results=req_max_results)
                if formatted:
                    return formatted
            except Exception as exc:
                provider.last_health_status = "error"
                provider.last_health_ms = int((time.perf_counter() - t0) * 1000)
                provider.last_checked_at = datetime.now(timezone.utc)
                logger.warning("Configured web_search provider '%s' failed for '%s': [%s] %s", provider.name, query, type(exc).__name__, exc)

        # Tier 2: Bundled / local SearXNG container (no API key required)
        if self.searxng_url:
            try:
                items = await self._query_searxng(self.searxng_url, query, max_results=max_results, timeout=4.0)
                formatted = self._format_search_items(items, max_results=max_results)
                if formatted:
                    return formatted
            except Exception as exc:
                logger.debug("SearXNG endpoint '%s' unavailable: %s", self.searxng_url, exc)

        # Tier 3: Zero-config pure-httpx free search fallback
        if self.default_free_search_enabled:
            items = await self._free_web_search(query, max_results=max_results)
            return self._format_search_items(items, max_results=max_results)

        return ""

    async def fetch_webpage(self, url: str, max_chars: int = 2800, max_redirects: int = 5) -> str:
        """Fetch and extract clean plain text from a public HTTP(S) webpage (hop-by-hop SSRF-protected)."""
        if not self.webpage_fetch_enabled:
            return "网页正文读取功能当前已关闭。"
        url = (url or "").strip()
        if not _is_public_http_url(url):
            return "无法访问该地址（仅支持公网 HTTP/HTTPS 页面）。"
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.search_timeout_seconds, connect=3.0),
                follow_redirects=False,
                headers=_BROWSER_HEADERS,
            ) as client:
                current_url = url
                resp: httpx.Response | None = None
                for hop in range(max_redirects + 1):
                    resp = await client.get(current_url)
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = (resp.headers.get("location") or "").strip()
                        if not location:
                            return "网页抓取失败: EmptyRedirectLocation"
                        if hop >= max_redirects:
                            return "网页抓取失败: TooManyRedirects"
                        next_url = urljoin(current_url, location)
                        if not _is_public_http_url(next_url):
                            logger.warning("Blocked unsafe redirect from '%s' -> '%s'", current_url, next_url)
                            return "无法访问该地址（重定向目标非公网安全地址）。"
                        current_url = next_url
                        continue
                    break
                assert resp is not None
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                if "json" in ctype or "text/plain" in ctype:
                    return re.sub(r"\s+", " ", resp.text).strip()[:max_chars]
                parser = _ReadableTextParser()
                parser.feed(resp.text)
                text = parser.text()
                return text[:max_chars] if text else "页面正文为空或需要登录查看。"
        except Exception as exc:
            logger.warning("Webpage fetch failed for '%s': %s", url, exc)
            return f"网页抓取失败: {type(exc).__name__}"

    async def _fetch_feed(self, url: str) -> str:
        if self._feed_fetcher is not None:
            return await self._feed_fetcher(url)
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=_BROWSER_HEADERS) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.text

    @staticmethod
    def _parse_feed_titles(raw: str) -> list[str]:
        raw = raw.strip()
        if not raw:
            return []
        if raw.startswith("{") or raw.startswith("["):
            import json

            try:
                data = json.loads(raw)
            except ValueError:
                return []

            items: list[Any] = []
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                for key in ("items", "list", "news", "data"):
                    cand = data.get(key)
                    if isinstance(cand, list):
                        items = cand
                        break
                if not items and isinstance(data.get("data"), dict):
                    nested = data["data"]
                    for key in ("items", "list", "news"):
                        cand = nested.get(key)
                        if isinstance(cand, list):
                            items = cand
                            break

            titles: list[str] = []
            for it in items:
                if isinstance(it, str):
                    t = it.strip()
                    if t:
                        titles.append(t)
                elif isinstance(it, dict):
                    for field in ("title", "show_name", "keyword", "name"):
                        val = it.get(field)
                        if isinstance(val, str) and val.strip():
                            titles.append(val.strip())
                            break
            return titles

        clean_xml = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
        root: ET.Element | None = None
        try:
            root = ET.fromstring(clean_xml)
        except ET.ParseError:
            fixed_xml = re.sub(
                r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)",
                "&amp;",
                clean_xml,
            )
            try:
                root = ET.fromstring(fixed_xml)
            except ET.ParseError:
                root = None

        titles: list[str] = []
        if root is not None:
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if tag in ("item", "entry"):
                    for child in elem:
                        if child.tag.split("}")[-1] == "title" and child.text:
                            t = html.unescape(child.text.strip())
                            if t:
                                titles.append(t)
                            break
            return titles

        # Regex fallback for malformed real-world RSS/Atom feeds
        for block in re.findall(r"<(?:item|entry)\b[^>]*>(.*?)</(?:item|entry)>", clean_xml, flags=re.DOTALL | re.IGNORECASE):
            m = re.search(r"<title\b[^>]*>(.*?)</title>", block, flags=re.DOTALL | re.IGNORECASE)
            if not m:
                continue
            title_raw = m.group(1).strip()
            cdata = re.match(r"^<!\[CDATA\[(.*?)\]\]>$", title_raw, flags=re.DOTALL)
            if cdata:
                title_raw = cdata.group(1)
            title_clean = html.unescape(re.sub(r"<[^>]+>", "", title_raw)).strip()
            if title_clean:
                titles.append(title_clean)
        return titles

    @staticmethod
    def extract_urls_and_cards(text: str, media_meta: list[dict[str, Any]] | None = None) -> tuple[list[str], list[str]]:
        """Extract public HTTP(S) URLs and QQ share-card hints from a message."""
        urls: list[str] = []
        seen: set[str] = set()
        card_hints: list[str] = []
        for raw_url in re.findall(r"https?://[^\s<>\"'\]）】》]+", text or ""):
            cleaned = raw_url.rstrip(".,;:!?。，；：！？)")
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                urls.append(cleaned)
        for m in media_meta or []:
            if not isinstance(m, dict):
                continue
            mtype = str(m.get("type") or "").lower()
            if mtype in ("json", "share", "card"):
                title = str(m.get("title") or m.get("prompt") or "").strip()
                desc = str(m.get("desc") or m.get("summary") or "").strip()
                url = str(m.get("url") or m.get("jumpUrl") or "").strip()
                if title or desc:
                    card_hints.append(f"{title} — {desc}".strip(" —"))
                if url and url.startswith(("http://", "https://")) and url not in seen:
                    seen.add(url)
                    urls.append(url)
        return urls, card_hints

    async def preview_links(
        self,
        text: str,
        media_meta: list[dict[str, Any]] | None = None,
        *,
        max_links: int = 2,
        timeout_seconds: float = 3.0,
    ) -> list[str]:
        """Fetch compact <title> + meta description previews for shared links/cards (SSRF-safe, cached 10m)."""
        urls, card_hints = self.extract_urls_and_cards(text, media_meta)
        previews: list[str] = [f"[分享卡片] {h[:180]}" for h in card_hints[:max_links]]
        if not self.webpage_fetch_enabled or not urls:
            return previews

        now = time.monotonic()
        for url in urls[:max_links]:
            cached = self._link_preview_cache.get(url)
            if cached and cached[0] > now:
                if cached[1]:
                    previews.append(cached[1])
                continue
            if not _is_public_http_url(url):
                self._link_preview_cache[url] = (now + 600.0, "")
                continue
            summary = ""
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(timeout_seconds, connect=1.8),
                    follow_redirects=True,
                    headers=_BROWSER_HEADERS,
                ) as client:
                    resp = await client.get(url)
                    if resp.status_code < 400 and _is_public_http_url(str(resp.url)):
                        body = resp.text[:32000]
                        t_m = re.search(r"<title[^>]*>(.*?)</title>", body, flags=re.IGNORECASE | re.DOTALL)
                        title = html.unescape(re.sub(r"\s+", " ", t_m.group(1)).strip()) if t_m else ""
                        d_m = re.search(
                            r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+content=["\']([^"\']+)["\']',
                            body,
                            flags=re.IGNORECASE,
                        )
                        desc = html.unescape(re.sub(r"\s+", " ", d_m.group(1)).strip()) if d_m else ""
                        if title or desc:
                            host = urlparse(str(resp.url)).hostname or urlparse(url).hostname or ""
                            piece = f"{title}：{desc}" if (title and desc and desc not in title) else (title or desc)
                            summary = f"[链接预览 {host}] {piece[:180]}"
            except Exception as exc:
                logger.debug("Link preview skipped for '%s': %s", url, type(exc).__name__)
            self._link_preview_cache[url] = (now + 600.0, summary)
            if summary:
                previews.append(summary)
        return previews
