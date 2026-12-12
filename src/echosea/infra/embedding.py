"""OpenAI-compatible Embedding client with graceful None fallback when unconfigured."""

import asyncio
import json
import os
import urllib.request
from pathlib import Path
from typing import Any

import yaml

_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


class OpenAICompatEmbedding:
    """Implements EmbeddingPort (e.g. bge-m3). Returns None if env vars are unset."""

    def __init__(self, config_path: Path | str | None = None) -> None:
        if config_path is None:
            config_path = Path(__file__).resolve().parents[3] / "config" / "models.yaml"
        cfg: dict[str, Any] = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        emb_cfg = cfg.get("channels", {}).get("embedding", {})
        provider = cfg.get("providers", {}).get(emb_cfg.get("provider", "embedding_compat"), {})

        self._base_url_env = str(provider.get("base_url_env", "ECHOSEA_EMBED_BASE_URL"))
        self._api_key_env = str(provider.get("api_key_env", "ECHOSEA_EMBED_API_KEY"))
        self._model = str(emb_cfg.get("model", "bge-m3"))
        self._dimensions = int(emb_cfg.get("dimensions", 1024))
        self._timeout = float(emb_cfg.get("timeout_seconds", 8.0))

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def is_configured(self) -> bool:
        return bool(os.getenv(self._base_url_env) and os.getenv(self._api_key_env))

    async def embed(self, text: str) -> list[float] | None:
        if not text.strip() or not self.is_configured():
            return None
        try:
            return await asyncio.to_thread(self._post_embed, text)
        except Exception:
            return None

    def _post_embed(self, text: str) -> list[float] | None:
        base_url = os.getenv(self._base_url_env, "").rstrip("/")
        api_key = os.getenv(self._api_key_env, "")
        req = urllib.request.Request(
            f"{base_url}/embeddings",
            data=json.dumps({"model": self._model, "input": text}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        data = body.get("data", [])
        if not data:
            return None
        vec = data[0].get("embedding")
        return [float(x) for x in vec] if isinstance(vec, list) else None
