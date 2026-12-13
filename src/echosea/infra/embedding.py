"""OpenAI-compatible Embedding client with graceful None fallback when unconfigured."""

import asyncio
import json
import logging
import os
import urllib.request
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger("echosea.infra.embedding")

_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


class OpenAICompatEmbedding:
    """Implements EmbeddingPort (e.g. qwen3-embedding-8b). Returns None if unconfigured."""

    def __init__(self, config_path: Path | str | None = None) -> None:
        if config_path is None:
            config_path = Path(__file__).resolve().parents[3] / "config" / "models.yaml"
        cfg: dict[str, Any] = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        emb_cfg = cfg.get("channels", {}).get("embedding", {})
        provider = cfg.get("providers", {}).get(emb_cfg.get("provider", "embedding_compat"), {})

        self._base_url_env = str(provider.get("base_url_env", "ECHOSEA_EMBED_BASE_URL"))
        self._default_base_url = str(provider.get("default_base_url") or "").strip()
        self._api_key_env = str(provider.get("api_key_env", "ECHOSEA_EMBED_API_KEY"))
        self._fallback_api_key_env = str(provider.get("fallback_api_key_env") or "").strip()
        self._extra_headers: dict[str, str] = {
            str(k): str(v)
            for k, v in (provider.get("extra_headers") or {}).items()
            if str(k).strip()
        }
        self._model = str(emb_cfg.get("model", "bge-m3"))
        self._dimensions = int(emb_cfg.get("dimensions", 1024))
        self._timeout = float(emb_cfg.get("timeout_seconds", 8.0))

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _resolve_base_url(self) -> str:
        return (os.getenv(self._base_url_env) or self._default_base_url).strip().rstrip("/")

    def _resolve_api_key(self) -> str:
        key = os.getenv(self._api_key_env, "").strip()
        if not key and self._fallback_api_key_env:
            key = os.getenv(self._fallback_api_key_env, "").strip()
        return key

    def is_configured(self) -> bool:
        return bool(self._resolve_base_url() and self._resolve_api_key())

    async def embed(self, text: str) -> list[float] | None:
        if not text.strip() or not self.is_configured():
            return None
        try:
            return await asyncio.to_thread(self._post_embed, text)
        except Exception as exc:
            logger.warning(
                "Embedding request failed (model=%s, base_url=%s): %s",
                self._model,
                self._resolve_base_url(),
                exc,
            )
            return None

    def _post_embed(self, text: str) -> list[float] | None:
        base_url = self._resolve_base_url()
        api_key = self._resolve_api_key()
        payload: dict[str, Any] = {"model": self._model, "input": text}
        if self._dimensions > 0:
            payload["dimensions"] = self._dimensions
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": _UA,
        }
        headers.update(self._extra_headers)
        req = urllib.request.Request(
            f"{base_url}/embeddings",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        data = body.get("data", [])
        if not data:
            return None
        vec = data[0].get("embedding")
        return [float(x) for x in vec] if isinstance(vec, list) else None
