"""OpenAI-compatible BrainRouter reading config/models.yaml with custom headers, extra_body, and fallback."""

import asyncio
import json
from collections import deque
import os
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse

_DEFAULT_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


def _extract_json(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


class OpenAICompatRouter:
    """Routes each BrainChannel to its configured model + fallback via OpenAI-compat API."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        *,
        on_usage: Callable[[BrainChannel, LLMResponse], None] | None = None,
    ) -> None:
        if config_path is None:
            config_path = Path(__file__).resolve().parents[3] / "config" / "models.yaml"
        self._config_path = Path(config_path)
        self._cfg: dict[str, Any] = yaml.safe_load(
            self._config_path.read_text(encoding="utf-8")
        )
        self._on_usage: Callable[[BrainChannel, LLMResponse], None] | None = on_usage
        # (monotonic_ts, latency_ms, is_timeout, is_fallback)
        self._call_telemetry: deque[tuple[float, float, bool, bool]] = deque(maxlen=24)

    def set_usage_hook(
        self, hook: Callable[[BrainChannel, LLMResponse], None] | None
    ) -> None:
        self._on_usage = hook

    @property
    def config_path(self) -> Path:
        return self._config_path

    def reload(self) -> None:
        """Hot-reload models.yaml without restarting the cognitive loop."""
        self._cfg = yaml.safe_load(self._config_path.read_text(encoding="utf-8"))

    def channel_config(self, channel: BrainChannel) -> dict[str, Any]:
        channels = self._cfg.get("channels", {})
        if channel.value not in channels:
            raise KeyError(f"Channel '{channel.value}' not found in {self._config_path}")
        return channels[channel.value]

    def _resolve_provider(self, provider_name: str) -> tuple[str, str, dict[str, str]]:
        provider = self._cfg.get("providers", {}).get(provider_name, {})
        base_env = provider.get("base_url_env", "ECHOSEA_OPENAI_BASE_URL")
        key_env = provider.get("api_key_env", "ECHOSEA_OPENAI_API_KEY")
        fallback_key_env = provider.get("fallback_api_key_env", "")

        base_url = (os.getenv(base_env) or provider.get("default_base_url", "")).rstrip("/")
        api_key = os.getenv(key_env, "") or (os.getenv(fallback_key_env, "") if fallback_key_env else "")
        if not base_url or not api_key:
            raise RuntimeError(
                f"Missing credentials for '{provider_name}': set {key_env}"
                + (f" (or {fallback_key_env})" if fallback_key_env else "")
            )
        raw_headers = provider.get("extra_headers") or {}
        extra_headers = {str(k): str(v) for k, v in raw_headers.items()}
        return base_url, api_key, extra_headers

    async def complete(self, request: LLMRequest) -> LLMResponse:
        ch_cfg = self.channel_config(request.channel)
        provider_name = str(ch_cfg.get("provider", "openai_compat"))
        base_url, api_key, extra_headers = self._resolve_provider(provider_name)
        ch_headers = ch_cfg.get("extra_headers") or {}
        for k, v in ch_headers.items():
            extra_headers[str(k)] = str(v)

        extra_body = ch_cfg.get("extra_body") if isinstance(ch_cfg.get("extra_body"), dict) else {}
        cfg_max_tokens = ch_cfg.get("max_tokens")
        effective_max_tokens = (
            int(cfg_max_tokens)
            if cfg_max_tokens is not None
            else request.max_tokens
        )
        cfg_temp = ch_cfg.get("temperature")
        effective_temp = (
            float(cfg_temp)
            if cfg_temp is not None
            else request.temperature
        )

        timeout = float(ch_cfg.get("timeout_seconds", 30.0))
        models = [str(ch_cfg["model"])]
        fb = ch_cfg.get("fallback_model")
        if fb and str(fb) != models[0]:
            models.append(str(fb))

        last_err: Exception | None = None
        for idx, model_name in enumerate(models):
            t0 = time.monotonic()
            try:
                resp = await asyncio.to_thread(
                    self._post_chat,
                    base_url=base_url,
                    api_key=api_key,
                    model=model_name,
                    request=request,
                    max_tokens=effective_max_tokens,
                    temperature=effective_temp,
                    timeout=timeout,
                    extra_headers=extra_headers,
                    extra_body=extra_body,
                )
                latency_ms = (time.monotonic() - t0) * 1000.0
                self._call_telemetry.append((time.monotonic(), latency_ms, False, idx > 0))
                if self._on_usage is not None:
                    try:
                        self._on_usage(request.channel, resp)
                    except Exception:
                        pass
                return resp
            except Exception as exc:
                latency_ms = (time.monotonic() - t0) * 1000.0
                low_err = str(exc).lower()
                is_timeout = isinstance(exc, TimeoutError) or "timed out" in low_err or "timeout" in low_err
                self._call_telemetry.append((time.monotonic(), latency_ms, is_timeout, idx > 0))
                last_err = exc
        raise RuntimeError(f"All models failed for {request.channel.value}: {last_err}")


    def recent_health_metrics(self, window_seconds: float = 600.0) -> dict[str, Any]:
        """Return recent LLM call latency, timeout, and fallback counts for system_sense."""
        cutoff = time.monotonic() - max(10.0, float(window_seconds))
        recent = [row for row in self._call_telemetry if row[0] >= cutoff]
        if not recent:
            return {"avg_latency_ms": 0.0, "timeouts": 0, "fallbacks": 0, "samples": 0}
        avg_ms = sum(r[1] for r in recent) / len(recent)
        timeouts = sum(1 for r in recent if r[2])
        fallbacks = sum(1 for r in recent if r[3])
        return {
            "avg_latency_ms": round(avg_ms, 1),
            "timeouts": timeouts,
            "fallbacks": fallbacks,
            "samples": len(recent),
        }

    def _post_chat(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        request: LLMRequest,
        max_tokens: int,
        temperature: float,
        timeout: float,
        extra_headers: dict[str, str],
        extra_body: dict[str, Any] | None = None,
    ) -> LLMResponse:
        endpoint = f"{base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if request.expect_json:
            payload["response_format"] = {"type": "json_object"}
        if extra_body:
            for k, v in extra_body.items():
                if k not in {"model", "messages"}:
                    payload[str(k)] = v

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": _DEFAULT_UA,
        }
        headers.update(extra_headers)

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))

        choice0 = body["choices"][0]
        content = choice0["message"]["content"] or ""
        finish_reason = str(choice0.get("finish_reason") or "")
        usage = body.get("usage") or {}
        prompt_details = usage.get("prompt_tokens_details") or {}
        opencode_tokens = (usage.get("opencode") or {}).get("tokens") or {}
        cached_tokens = int(
            prompt_details.get("cached_tokens")
            or usage.get("prompt_cache_hit_tokens")
            or opencode_tokens.get("cache_read")
            or 0
        )
        return LLMResponse(
            text=content,
            parsed_json=_extract_json(content) if request.expect_json else None,
            model_used=model,
            finish_reason=finish_reason,
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
            cached_tokens=cached_tokens,
        )
