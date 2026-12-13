"""Unit tests for Step 2.1 infrastructure: sanitizer, PG fallback, Redis es3:, web, and TTS."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from echosea.domain.events import EventType, UnifiedEvent
from echosea.domain.memory import EpisodicMemory
from echosea.infra.db.pg_store import PostgresStorage
from echosea.infra.db.redis_state import RedisSensoryCache
from echosea.infra.embedding import OpenAICompatEmbedding
from echosea.infra.media_clients import DoubaoSeedICLTTS, split_tts_segments
from echosea.infra.sanitizer import sanitize_credentials
from echosea.infra.web_client import parse_rss_or_atom

TZ_CN = timezone(timedelta(hours=8))


def test_sanitizer_masks_secrets_but_preserves_normal_chat_numbers() -> None:
    # Ordinary numbers, prices, years, QQ numbers, frame rates MUST survive untouched
    normal = "家里鸡死了需要50块钱油葬，2026年20帧卖298，我QQ号是123456789"
    assert sanitize_credentials(normal) == normal

    # Literal secrets and context-anchored verification codes/passwords MUST be masked
    secret_text = (
        "我的key是 sk-abcdef1234567890abcd，"
        "验证码：482910，密码是 MyP@ss99，手机号13812345678"
    )
    cleaned = sanitize_credentials(secret_text)
    assert "sk-abcdef" not in cleaned
    assert "482910" not in cleaned
    assert "MyP@ss99" not in cleaned
    assert "13812345678" not in cleaned
    assert cleaned.count("[已脱敏凭据]") == 4


@pytest.mark.asyncio
async def test_embedding_gracefully_returns_none_when_unconfigured(monkeypatch) -> None:
    monkeypatch.delenv("ECHOSEA_EMBED_BASE_URL", raising=False)
    monkeypatch.delenv("ECHOSEA_EMBED_API_KEY", raising=False)
    monkeypatch.delenv("ECHOSEA_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    emb = OpenAICompatEmbedding()
    assert emb.dimensions == 1024
    assert not emb.is_configured()
    assert await emb.embed("测试一下") is None


@pytest.mark.asyncio
async def test_pg_storage_fallback_without_embedding_and_sanitizes_writes() -> None:
    executed: list[tuple[str, Any]] = []

    class FakeCursor:
        async def fetchall(self):
            return []

        async def fetchone(self):
            return None

    class FakeConn:
        async def execute(self, sql: str, params: Any = None):
            executed.append((sql, params))
            return FakeCursor()

    class FakePool:
        def connection(self):
            class _Ctx:
                async def __aenter__(self):
                    return FakeConn()

                async def __aexit__(self, *a):
                    return None

            return _Ctx()

    store = PostgresStorage(FakePool(), embedder=None)
    now = datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN)
    await store.add_episodic_memory(
        EpisodicMemory(
            memory_id="ep-1",
            channel_id="dm-01",
            source_label="与 01 的私聊",
            summary="他发了验证码：889900让我别外传",
            source_excerpt="验证码：889900",
            created_at=now,
        )
    )
    # Credential scrubbed before SQL insert, and embedding param is None
    insert_sql, insert_params = executed[0]
    assert "INSERT INTO episodic_memories" in insert_sql
    assert "889900" not in insert_params[3]
    assert "[已脱敏凭据]" in insert_params[3]
    assert insert_params[8] is None

    # Fallback query without embedding uses ILIKE + cross-channel ordering cleanly
    await store.list_recent_episodes("group-1", query="爬山", include_cross_channel=True)
    recall_sql, recall_params = executed[1]
    assert "ILIKE" in recall_sql
    assert "embedding <=>" not in recall_sql
    assert recall_params[0] == "%爬山%"


@pytest.mark.asyncio
async def test_redis_cache_strictly_isolates_with_es3_prefix() -> None:
    keys_seen: list[str] = []

    class FakeRedis:
        def __init__(self) -> None:
            self.kv: dict[str, Any] = {}
            self.lists: dict[str, list[str]] = {}
            self.zsets: dict[str, dict[str, float]] = {}

        async def rpush(self, k: str, v: str):
            keys_seen.append(k)
            self.lists.setdefault(k, []).append(v)

        async def expire(self, k: str, _ttl: int):
            keys_seen.append(k)

        async def incr(self, k: str) -> int:
            keys_seen.append(k)
            self.kv[k] = int(self.kv.get(k, 0)) + 1
            return self.kv[k]

        async def get(self, k: str):
            keys_seen.append(k)
            return self.kv.get(k)

        async def zremrangebyscore(self, k: str, _min: Any, max_v: float):
            keys_seen.append(k)
            z = self.zsets.setdefault(k, {})
            for m in [m for m, s in z.items() if s <= max_v]:
                del z[m]

        async def zcard(self, k: str) -> int:
            return len(self.zsets.get(k, {}))

        async def zadd(self, k: str, mapping: dict[str, float]):
            keys_seen.append(k)
            self.zsets.setdefault(k, {}).update(mapping)

    cache = RedisSensoryCache(FakeRedis(), prefix="es3:")
    ev = UnifiedEvent(
        event_id="e-1",
        event_type=EventType.MESSAGE,
        platform="snowluma",
        channel_id="g-100",
        channel_type="group",
        timestamp=datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN),
        text="hi",
    )
    epoch = await cache.push_event(ev)
    assert epoch == 1
    assert await cache.check_and_record_budget(
        platform="qq", action="poke", max_count=1, window_seconds=3600, now_ts=1000.0
    )
    # Second poke within window is blocked
    assert not await cache.check_and_record_budget(
        platform="qq", action="poke", max_count=1, window_seconds=3600, now_ts=1005.0
    )
    assert keys_seen and all(k.startswith("es3:") for k in keys_seen)


def test_rss_atom_parser_and_tts_lossless_splitting() -> None:
    rss = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>独立游戏发售</title><description>&lt;p&gt;好评如潮&lt;/p&gt;</description><link>https://example.com/1</link></item>
    </channel></rss>"""
    items = parse_rss_or_atom(rss, source="steam")
    assert len(items) == 1
    assert items[0].title == "独立游戏发售"
    assert items[0].summary == "好评如潮"

    long_text = "第一句话挺长的。" * 20
    segs = split_tts_segments(long_text, max_chars=50)
    assert len(segs) > 1
    assert "".join(segs) == long_text
    assert DoubaoSeedICLTTS().voice_mode == "accent_only"
