"""Unit tests for OpenAICompatEmbedding (default_base_url, extra_headers, dimensions, warning log)."""

import io
import json
import logging
from pathlib import Path
from typing import Any
from urllib.error import URLError

import pytest
import yaml

from echosea.infra.embedding import OpenAICompatEmbedding


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


def _write_cfg(tmp_path: Path, *, dimensions: int = 1024) -> Path:
    cfg = {
        "providers": {
            "openai_compat": {
                "base_url_env": "TEST_EMB_BASE_URL",
                "default_base_url": "https://opencode.ai/inference/go/openai/v1",
                "api_key_env": "TEST_EMB_API_KEY",
                "extra_headers": {
                    "User-Agent": "AstrBot/4.29.4",
                    "x-opencode-session": "astrbot-test-session",
                },
            }
        },
        "channels": {
            "embedding": {
                "provider": "openai_compat",
                "model": "qwen3-embedding-8b",
                "dimensions": dimensions,
                "timeout_seconds": 10.0,
            }
        },
    }
    p = tmp_path / "models.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return p


@pytest.mark.asyncio
async def test_embedding_uses_default_base_url_extra_headers_and_dimensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = _write_cfg(tmp_path, dimensions=1024)
    monkeypatch.delenv("TEST_EMB_BASE_URL", raising=False)
    monkeypatch.setenv("TEST_EMB_API_KEY", "test-key-123")

    captured: dict[str, Any] = {}

    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        return _FakeHTTPResponse({"data": [{"embedding": [0.1] * 1024}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    emb = OpenAICompatEmbedding(config_path=cfg_path)
    assert emb.is_configured() is True
    vec = await emb.embed("测试记忆检索")
    assert vec is not None and len(vec) == 1024
    assert captured["url"] == "https://opencode.ai/inference/go/openai/v1/embeddings"
    assert captured["headers"]["user-agent"] == "AstrBot/4.29.4"
    assert captured["headers"]["x-opencode-session"] == "astrbot-test-session"
    assert captured["body"] == {
        "model": "qwen3-embedding-8b",
        "input": "测试记忆检索",
        "dimensions": 1024,
    }


@pytest.mark.asyncio
async def test_embedding_omits_dimensions_when_zero_and_logs_warning_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cfg_path = _write_cfg(tmp_path, dimensions=0)
    monkeypatch.setenv("TEST_EMB_API_KEY", "test-key-123")

    captured_body: dict[str, Any] = {}

    def fake_urlopen_ok(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        captured_body.update(json.loads(req.data.decode("utf-8")))
        return _FakeHTTPResponse({"data": [{"embedding": [0.5, 0.25]}]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen_ok)
    emb = OpenAICompatEmbedding(config_path=cfg_path)
    vec = await emb.embed("无维度参数测试")
    assert vec == [0.5, 0.25]
    assert "dimensions" not in captured_body

    def fake_urlopen_err(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        raise URLError("network down")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen_err)
    with caplog.at_level(logging.WARNING, logger="echosea.infra.embedding"):
        failed = await emb.embed("触发失败日志")
    assert failed is None
    assert any("Embedding request failed" in rec.message for rec in caplog.records)
