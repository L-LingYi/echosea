"""Cloud Lightweight ASR Service (zero local ML footprint) for inbound QQ voice records."""
from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db import ModelProvider, UsageMetric
from app.security import decrypt_secret

logger = logging.getLogger(__name__)


class CloudASRService:
    """Transcribes QQ `[CQ:record]` audio clips via cloud OpenAI-compatible `/audio/transcriptions`."""

    def __init__(
        self,
        model_hub: Any,
        audio_fetcher: Callable[[str], Awaitable[bytes | None]] | None = None,
        transcriber: Callable[[ModelProvider, str, bytes, str], Awaitable[str]] | None = None,
        max_bytes: int = 5 * 1024 * 1024,
    ) -> None:
        self.model_hub = model_hub
        self._audio_fetcher = audio_fetcher
        self._transcriber = transcriber
        self.max_bytes = max_bytes

    async def _download_audio(self, url: str) -> bytes | None:
        if self._audio_fetcher is not None:
            return await self._audio_fetcher(url)
        clean = (url or "").strip()
        if not clean.startswith(("http://", "https://")):
            return None
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
                resp = await client.get(clean)
                resp.raise_for_status()
                if len(resp.content) > self.max_bytes:
                    logger.warning("Inbound audio skipped (size=%d > %d)", len(resp.content), self.max_bytes)
                    return None
                return resp.content
        except Exception as exc:
            logger.debug("Audio download failed for %s: %s", clean, exc)
            return None

    async def transcribe_url(
        self,
        session: AsyncSession,
        url: str,
        filename: str = "voice.mp3",
        request_id: str | None = None,
    ) -> str | None:
        """Fetch audio and call enabled `asr` provider slot; returns None cleanly if unconfigured/failed."""
        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == "asr", ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        providers = list((await session.execute(stmt)).scalars().all())
        if not providers and self._transcriber is None:
            return None

        audio_bytes = await self._download_audio(url)
        if not audio_bytes:
            return None

        if not providers and self._transcriber is not None:
            dummy = ModelProvider(
                slot="asr",
                role="primary",
                name="stub-asr",
                protocol="openai_compatible",
                base_url="https://asr.local",
                model_name="whisper-1",
                api_key_enc="",
            )
            txt = await self._transcriber(dummy, "", audio_bytes, filename)
            return (txt or "").strip()[:300] or None

        ordered = self.model_hub._order_providers_with_cooldown(providers)
        for provider in ordered:
            t0 = time.perf_counter()
            api_key = decrypt_secret(provider.api_key_enc, self.model_hub.master_key) if provider.api_key_enc else ""
            try:
                if self._transcriber is not None:
                    text_out = await self._transcriber(provider, api_key, audio_bytes, filename)
                else:
                    endpoint = f"{provider.base_url.rstrip('/')}/audio/transcriptions"
                    headers = {}
                    if api_key:
                        headers["Authorization"] = f"Bearer {api_key}"
                    files = {"file": (filename or "voice.mp3", audio_bytes, "audio/mpeg")}
                    data = {"model": provider.model_name}
                    resp = await self.model_hub._http_client.post(
                        endpoint,
                        headers=headers,
                        data=data,
                        files=files,
                        timeout=min(15.0, float(provider.timeout_seconds)),
                    )
                    resp.raise_for_status()
                    text_out = str((resp.json() or {}).get("text") or "")

                cleaned = (text_out or "").strip()[:300]
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                if provider.id is not None:
                    self.model_hub.clear_cooldown(provider.id)
                    provider.last_health_status = "healthy"
                    provider.last_health_ms = elapsed_ms
                session.add(
                    UsageMetric(
                        slot="asr",
                        provider_name=provider.name,
                        model_name=provider.model_name,
                        total_ms=elapsed_ms,
                        source="production",
                        request_id=request_id,
                        success=True,
                    )
                )
                await session.flush()
                if cleaned:
                    return cleaned
            except Exception as exc:
                logger.warning("ASR provider '%s' failed [%s]: %s", provider.name, type(exc).__name__, exc)
                if provider.id is not None:
                    await self.model_hub._record_provider_failure(
                        session, provider, exc, has_alternative=(len(providers) > 1)
                    )
                session.add(
                    UsageMetric(
                        slot="asr",
                        provider_name=provider.name,
                        model_name=provider.model_name,
                        total_ms=int((time.perf_counter() - t0) * 1000),
                        source="production",
                        request_id=request_id,
                        success=False,
                    )
                )
                await session.flush()
        return None
