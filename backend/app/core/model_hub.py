"""Unified Model Control Center (v1.3.4):
- 6 standard slots, Primary+Fallback failover, AES-GCM encrypted keys.
- Native TypeSafe AI Jev System One (`typesafe_systemone` -> POST /v1/systemone) using official `choice` & `noul` primitives.
- Smart Circuit-Breaker Cooldown & Half-Open Auto-Recovery: skips quota-exhausted (429/402) or failing primaries during cooldown
  with 0ms overhead, then automatically probes and restores primary once the cooldown or periodic reset window elapses.
- Separates UsageMetric `source` ('production' | 'probe' | 'reflection' | 'sandbox') so probes never pollute stats.
"""
from __future__ import annotations

import hashlib
import hmac
import inspect
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.alert_service import AlertService
from app.core.circuit_breaker import ProviderCircuitBreaker
from app.models.db import ModelProvider, UsageMetric
from app.security import decrypt_secret, encrypt_secret, mask_secret

logger = logging.getLogger(__name__)

VALID_GATEKEEPER_TARGETS = {"bot", "other_user", "third_person_about_bot", "group_open"}


@dataclass
class ChatCompletionResult:
    content: str
    provider_name: str
    model_name: str
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0
    ttft_ms: int = 0
    total_ms: int = 0
    used_fallback: bool = False
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw_message: dict[str, Any] = field(default_factory=dict)


class ModelHubService:
    """Central registry and execution router for all 7 external capability slots."""

    VALID_SLOTS = ("main_brain", "gatekeeper", "reflection", "embedding", "tts", "web_search", "asr")

    def __init__(
        self,
        master_key: str,
        alert_service: AlertService,
        daily_budget_usd: float = 5.0,
        budget_alert_ratio: float = 0.8,
        http_caller: Callable[[ModelProvider, str, list[dict[str, Any]], float, int], Awaitable[dict[str, Any]]]
        | None = None,
        systemone_caller: Callable[[ModelProvider, str, str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.master_key = master_key
        self.alert_service = alert_service
        self.daily_budget_usd = daily_budget_usd
        self.budget_alert_ratio = budget_alert_ratio
        self._http_caller = http_caller
        self._systemone_caller = systemone_caller
        self._clock = clock or time.time
        self._consecutive_failures: dict[str, int] = {}
        self._cb = ProviderCircuitBreaker(alert_service=alert_service, clock=self._clock)
        self._provider_failures = self._cb.provider_failures
        self._cooldowns = self._cb.cooldowns
        # Persistent HTTP client for connection-pool reuse across requests
        self._http_client: httpx.AsyncClient = httpx.AsyncClient()

    async def aclose(self) -> None:
        """Close the persistent HTTP client. Called during application shutdown."""
        await self._http_client.aclose()

    # ------------------------------------------------------------------
    # Smart Cooldown / Circuit-Breaker & Half-Open Auto-Recovery (delegated)
    # ------------------------------------------------------------------
    def _now(self) -> float:
        return self._cb.now()

    def get_cooldown_state(self, provider_id: int) -> dict[str, Any]:
        return self._cb.get_cooldown_state(provider_id)

    def clear_cooldown(self, provider_id: int) -> bool:
        return self._cb.clear_cooldown(provider_id)

    @staticmethod
    def _classify_provider_error(exc: Exception) -> tuple[str, int | None, str]:
        return ProviderCircuitBreaker.classify_provider_error(exc)

    def _compute_cooldown_seconds(
        self,
        provider: ModelProvider,
        kind: str,
        strike_count: int,
        retry_after: int | None,
    ) -> int:
        return self._cb.compute_cooldown_seconds(provider, kind, strike_count, retry_after)

    async def _record_provider_failure(
        self,
        session: AsyncSession,
        provider: ModelProvider,
        exc: Exception,
        has_alternative: bool,
    ) -> None:
        await self._cb.record_failure(session, provider, exc, has_alternative)

    def _order_providers_with_cooldown(self, providers: list[ModelProvider]) -> list[ModelProvider]:
        return self._cb.order_providers(providers)

    async def upsert_provider(self, session: AsyncSession, data: dict[str, Any]) -> ModelProvider:
        stmt = select(ModelProvider).where(
            ModelProvider.slot == data["slot"],
            ModelProvider.role == data["role"],
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()
        raw_key = data.get("api_key", "")

        from app.core.tts_service import normalize_tts_extra_config

        if existing is None:
            proto = data.get("protocol", "openai_compatible")
            norm_extra = normalize_tts_extra_config(data["slot"], proto, data.get("extra_config") or {})
            provider = ModelProvider(
                slot=data["slot"],
                role=data["role"],
                name=data["name"],
                protocol=proto,
                base_url=data["base_url"].rstrip("/"),
                model_name=data["model_name"],
                api_key_enc=encrypt_secret(raw_key, self.master_key),
                extra_config=norm_extra,
                rate_limit_rpm=data.get("rate_limit_rpm", 60),
                timeout_seconds=data.get("timeout_seconds", 30),
                price_input_per_1m=data.get("price_input_per_1m", 0.0),
                price_output_per_1m=data.get("price_output_per_1m", 0.0),
                is_enabled=data.get("is_enabled", True),
            )
            session.add(provider)
            await session.flush()
            return provider

        existing.name = data["name"]
        existing.protocol = data.get("protocol", existing.protocol)
        existing.base_url = data["base_url"].rstrip("/")
        existing.model_name = data["model_name"]
        if raw_key:
            existing.api_key_enc = encrypt_secret(raw_key, self.master_key)
        if data.get("extra_config") is not None:
            existing.extra_config = normalize_tts_extra_config(
                existing.slot, existing.protocol, data["extra_config"]
            )
            flag_modified(existing, "extra_config")
        existing.rate_limit_rpm = data.get("rate_limit_rpm", existing.rate_limit_rpm)
        existing.timeout_seconds = data.get("timeout_seconds", existing.timeout_seconds)
        existing.price_input_per_1m = data.get("price_input_per_1m", existing.price_input_per_1m)
        existing.price_output_per_1m = data.get("price_output_per_1m", existing.price_output_per_1m)
        existing.is_enabled = data.get("is_enabled", existing.is_enabled)
        self.clear_cooldown(existing.id)
        await session.flush()
        return existing

    def to_safe_view(self, provider: ModelProvider) -> dict[str, Any]:
        plain = ""
        try:
            plain = decrypt_secret(provider.api_key_enc, self.master_key)
        except Exception:
            plain = ""
        cd = self.get_cooldown_state(provider.id)
        view = {
            "id": provider.id,
            "slot": provider.slot,
            "role": provider.role,
            "name": provider.name,
            "protocol": provider.protocol,
            "base_url": provider.base_url,
            "model_name": provider.model_name,
            "api_key_masked": mask_secret(plain),
            "extra_config": provider.extra_config,
            "rate_limit_rpm": provider.rate_limit_rpm,
            "timeout_seconds": provider.timeout_seconds,
            "price_input_per_1m": provider.price_input_per_1m,
            "price_output_per_1m": provider.price_output_per_1m,
            "is_enabled": provider.is_enabled,
            "last_health_status": "cooldown" if cd["cooldown_active"] else provider.last_health_status,
            "last_health_ms": provider.last_health_ms,
            "last_checked_at": provider.last_checked_at,
            **cd,
        }
        if provider.slot == "tts" or provider.protocol == "doubao_tts":
            from app.core.tts_service import resolve_tts_language_capabilities

            caps = resolve_tts_language_capabilities(provider)
            view["supported_languages"] = caps["supported_languages"]
            view["supported_language_labels"] = caps["supported_language_labels"]
            view["language_capability_source"] = caps["source"]
        return view

    async def get_today_spend_usd(self, session: AsyncSession, start_of_day: datetime | None = None) -> float:
        if start_of_day is None:
            now = datetime.now(timezone.utc)
            start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        stmt = select(func.coalesce(func.sum(UsageMetric.estimated_cost_usd), 0.0)).where(
            UsageMetric.created_at >= start_of_day,
            UsageMetric.source != "probe",
        )
        total = (await session.execute(stmt)).scalar_one()
        return float(total or 0.0)

    async def is_budget_fuse_active(self, session: AsyncSession) -> bool:
        if self.daily_budget_usd <= 0:
            return False
        spend = await self.get_today_spend_usd(session)
        return spend >= self.daily_budget_usd

    @staticmethod
    async def _invoke_http_caller(
        caller: Callable[..., Awaitable[dict[str, Any]]],
        provider: ModelProvider,
        api_key: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        session_scope: str | None = None,
        frequency_penalty: float | None = None,
        presence_penalty: float | None = None,
        disable_thinking: bool = False,
    ) -> dict[str, Any]:
        """Call injected test/custom http_caller while preserving 5-arg backwards compatibility."""
        try:
            sig = inspect.signature(caller)
            params = sig.parameters
            accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            extra: dict[str, Any] = {}
            if accepts_kwargs or "tools" in params:
                extra["tools"] = tools
            if accepts_kwargs or "tool_choice" in params:
                extra["tool_choice"] = tool_choice
            if accepts_kwargs or "session_scope" in params:
                extra["session_scope"] = session_scope
            if (accepts_kwargs or "frequency_penalty" in params) and frequency_penalty is not None:
                extra["frequency_penalty"] = frequency_penalty
            if (accepts_kwargs or "presence_penalty" in params) and presence_penalty is not None:
                extra["presence_penalty"] = presence_penalty
            if (accepts_kwargs or "disable_thinking" in params) and disable_thinking:
                extra["disable_thinking"] = disable_thinking
            return await caller(provider, api_key, messages, temperature, max_tokens, **extra)
        except (ValueError, TypeError):
            return await caller(provider, api_key, messages, temperature, max_tokens)

    async def chat_complete(
        self,
        session: AsyncSession,
        slot: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 400,
        source: str = "production",
        request_id: str | None = None,
        session_scope: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        disable_thinking: bool = False,
        frequency_penalty: float | None = None,
        presence_penalty: float | None = None,
    ) -> ChatCompletionResult:
        """Invoke primary provider for slot; seamlessly failover & skip cooling primaries until recovery."""
        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == slot, ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        providers = list((await session.execute(stmt)).scalars().all())
        if not providers:
            raise RuntimeError(f"No enabled model provider configured for slot '{slot}'")

        ordered = self._order_providers_with_cooldown(providers)
        last_err: Exception | None = None
        for idx, provider in enumerate(ordered):
            api_key = decrypt_secret(provider.api_key_enc, self.master_key)
            t0 = time.perf_counter()
            try:
                if self._http_caller is not None:
                        raw = await self._invoke_http_caller(
                            self._http_caller,
                            provider,
                            api_key,
                            messages,
                            temperature,
                            max_tokens,
                            tools=tools,
                            tool_choice=tool_choice,
                            session_scope=session_scope,
                            frequency_penalty=frequency_penalty,
                            presence_penalty=presence_penalty,
                            disable_thinking=disable_thinking,
                        )
                else:
                    try:
                        raw = await self._call_openai_compatible(
                            provider,
                            api_key,
                            messages,
                            temperature,
                            max_tokens,
                            session_scope=session_scope,
                            tools=tools,
                            tool_choice=tool_choice,
                            disable_thinking=disable_thinking,
                            frequency_penalty=frequency_penalty,
                            presence_penalty=presence_penalty,
                        )
                    except httpx.HTTPStatusError as exc:
                        if (tools or frequency_penalty is not None or presence_penalty is not None) and exc.response is not None and exc.response.status_code in (400, 422):
                            logger.warning(
                                "Provider '%s' rejected optional payload (HTTP %s); retrying cleanly",
                                provider.name,
                                exc.response.status_code,
                            )
                            raw = await self._call_openai_compatible(
                                provider,
                                api_key,
                                messages,
                                temperature,
                                max_tokens,
                                session_scope=session_scope,
                                disable_thinking=disable_thinking,
                            )
                        else:
                            raise

                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                usage = raw.get("usage", {})
                prompt_tokens = int(usage.get("prompt_tokens", 0))
                completion_tokens = int(usage.get("completion_tokens", 0))
                cached_tokens = int(
                    usage.get("prompt_tokens_details", {}).get("cached_tokens", usage.get("cached_tokens", 0))
                )
                cost = (
                    (prompt_tokens / 1_000_000.0) * provider.price_input_per_1m
                    + (completion_tokens / 1_000_000.0) * provider.price_output_per_1m
                )

                content = ""
                tool_calls: list[dict[str, Any]] = []
                raw_message: dict[str, Any] = {}
                choices = raw.get("choices", [])
                if choices:
                    msg = choices[0].get("message", {}) or {}
                    raw_message = dict(msg)
                    content = msg.get("content") or ""
                    finish_reason = str(choices[0].get("finish_reason") or "").lower()
                    if isinstance(msg.get("tool_calls"), list):
                        tool_calls = [tc for tc in msg["tool_calls"] if isinstance(tc, dict)]
                    empty_due_to_thinking = bool(
                        not content.strip() and not tool_calls and msg.get("reasoning_content")
                    )
                    truncated_due_to_length = bool(
                        finish_reason == "length"
                        and not tool_calls
                        and (msg.get("reasoning_content") or (len(content.strip()) < 100 and max_tokens < 600))
                    )
                    if empty_due_to_thinking or truncated_due_to_length:
                        logger.warning(
                            "Provider '%s' returned %s (finish_reason=%s, max_tokens=%d, completion_tokens=%d); retrying with thinking disabled",
                            provider.name,
                            "empty content" if empty_due_to_thinking else "truncated length output",
                            finish_reason or "unknown",
                            max_tokens,
                            completion_tokens,
                        )
                        try:
                            retry_max_tokens = max(max_tokens, 360)
                            if self._http_caller is not None:
                                retry_raw = await self._invoke_http_caller(
                                    self._http_caller,
                                    provider,
                                    api_key,
                                    messages,
                                    temperature,
                                    retry_max_tokens,
                                    tools=tools,
                                    tool_choice=tool_choice,
                                    session_scope=session_scope,
                                    frequency_penalty=frequency_penalty,
                                    presence_penalty=presence_penalty,
                                    disable_thinking=True,
                                )
                            else:
                                retry_raw = await self._call_openai_compatible(
                                    provider,
                                    api_key,
                                    messages,
                                    temperature,
                                    retry_max_tokens,
                                    session_scope=session_scope,
                                    tools=tools,
                                    tool_choice=tool_choice,
                                    disable_thinking=True,
                                    frequency_penalty=frequency_penalty,
                                    presence_penalty=presence_penalty,
                                )
                            rc = retry_raw.get("choices", [])
                            if rc:
                                rm = rc[0].get("message", {}) or {}
                                if (rm.get("content") or "").strip():
                                    raw, raw_message, content = retry_raw, dict(rm), rm.get("content") or ""
                                    if isinstance(rm.get("tool_calls"), list):
                                        tool_calls = [tc for tc in rm["tool_calls"] if isinstance(tc, dict)]
                                    usage = raw.get("usage", {})
                                    prompt_tokens = int(usage.get("prompt_tokens", prompt_tokens))
                                    completion_tokens = int(usage.get("completion_tokens", completion_tokens))
                        except Exception as retry_exc:
                            logger.warning("Thinking-disabled retry for '%s' failed: %s", provider.name, retry_exc)

                # Auto-clear cooldown & refresh health on live success
                was_cooling = self.clear_cooldown(provider.id)
                if was_cooling:
                    logger.info("Provider '%s' (%s/%s) recovered from cooldown!", provider.name, slot, provider.role)
                provider.last_health_status = "healthy"
                provider.last_health_ms = elapsed_ms
                provider.last_checked_at = datetime.now(timezone.utc)

                metric = UsageMetric(
                    slot=slot,
                    provider_name=provider.name,
                    model_name=provider.model_name,
                    prompt_tokens=prompt_tokens,
                    cached_tokens=cached_tokens,
                    completion_tokens=completion_tokens,
                    estimated_cost_usd=cost,
                    ttft_ms=elapsed_ms,
                    total_ms=elapsed_ms,
                    source=source,
                    request_id=request_id,
                    success=True,
                )
                session.add(metric)
                await session.flush()

                self._consecutive_failures[slot] = 0
                if source == "production":
                    await self._check_budget_alerts(session)

                return ChatCompletionResult(
                    content=content.strip(),
                    provider_name=provider.name,
                    model_name=provider.model_name,
                    prompt_tokens=prompt_tokens,
                    cached_tokens=cached_tokens,
                    completion_tokens=completion_tokens,
                    estimated_cost_usd=cost,
                    ttft_ms=elapsed_ms,
                    total_ms=elapsed_ms,
                    used_fallback=(idx > 0 or provider.role == "fallback"),
                    tool_calls=tool_calls,
                    raw_message=raw_message,
                )
            except Exception as exc:
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                last_err = exc
                logger.warning("Provider '%s' (%s/%s) failed: %s", provider.name, slot, provider.role, exc)
                await self._record_provider_failure(session, provider, exc, has_alternative=(len(providers) > 1))
                session.add(
                    UsageMetric(
                        slot=slot,
                        provider_name=provider.name,
                        model_name=provider.model_name,
                        total_ms=elapsed_ms,
                        source=source,
                        request_id=request_id,
                        success=False,
                    )
                )
                await session.flush()

        self._consecutive_failures[slot] = self._consecutive_failures.get(slot, 0) + 1
        if self._consecutive_failures[slot] >= 3:
            await self.alert_service.notify(
                session,
                severity="critical",
                category="model_api_failure",
                title=f"模型槽位 {slot} 连续报错",
                detail=f"主备路由均不可用，最近错误：{last_err}",
            )
        raise RuntimeError(f"All providers failed for slot '{slot}': {last_err}")

    async def evaluate_gatekeeper_slot(
        self,
        session: AsyncSession,
        state_text: str,
        default_target: str,
        request_id: str | None = None,
        session_scope: str | None = None,
        timeout_override: float | None = None,
    ) -> dict[str, Any] | None:
        """Invoke configured 'gatekeeper' slot: natively supports TypeSafe AI Jev (`typesafe_systemone`)
        with official `choice` & `noul` primitives, or `openai_compatible` fallback, with smart cooldown routing.
        """
        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == "gatekeeper", ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        providers = list((await session.execute(stmt)).scalars().all())
        if not providers:
            return None

        # Official TypeSafe AI System One schema: `choice` (with `criteria` dict) + `noul`
        questions = {
            "target": {
                "type": "choice",
                "instructions": (
                    "Using the recent group chat context, classify who the latest message is addressed to. "
                    "If the pronoun '你' refers to another group member who just spoke, choose 'other_user'."
                ),
                "criteria": {
                    "bot": "Directly addressing, questioning, or replying to the companion bot.",
                    "other_user": "Addressing another group member (e.g., '你' refers to a member who just spoke, or peer-to-peer banter).",
                    "third_person_about_bot": "Talking ABOUT the bot in the third person rather than speaking directly to it.",
                    "group_open": "Open remark, joke, or question addressed to the whole group.",
                },
            },
            "should_chime_in": {
                "type": "noul",
                "instructions": (
                    "Would a brief witty reply or banter from the companion bot feel natural and non-intrusive here? "
                    "Return false for isolated contextless fragments (like '不到啊'/'不知道') with no clear referent in recent chat, "
                    "and true when the same member who just interacted with the bot sends a direct emotional/second-person follow-up (like '因为我想你了')."
                ),
                "criteria": {
                    "true": "A short, natural reply or banter from the bot fits the moment well.",
                    "false": "The bot should stay quiet because members are talking to each other, the message is a contextless fragment, or chiming in would feel awkward.",
                },
            },
            "intent_mode": {
                "type": "choice",
                "instructions": (
                    "Classify the communicative intent of the latest message. "
                    "CRITICAL: If the user sends or quotes an image/screenshot/link/chat snippet and asks '评价一下/怎么看', "
                    "choose 'comment_content' (NOT 'roast_person'). Only choose 'roast_person' when explicitly asking to evaluate a specific person or group members."
                ),
                "criteria": {
                    "casual_chat": "Normal banter, greetings, jokes, or casual chat.",
                    "comment_content": "Asking to comment on, rate, or react to an attached/quoted image, screenshot, link, game, or topic (not roasting a person).",
                    "roast_person": "Explicitly asking to evaluate, describe, or playfully roast a specific person, themselves ('评价我'), or group members ('评价群友').",
                    "serious_advice": "Asking for genuine advice, relationship/emotional discussion, or substantive opinion.",
                },
            },
        }

        ordered = self._order_providers_with_cooldown(providers)
        for provider in ordered:
            api_key = decrypt_secret(provider.api_key_enc, self.master_key)
            t0 = time.perf_counter()
            try:
                if provider.protocol == "typesafe_systemone":
                    if self._systemone_caller is not None:
                        raw = await self._systemone_caller(provider, api_key, state_text, questions)
                    else:
                        raw = await self._call_typesafe_systemone(provider, api_key, state_text, questions, timeout_override=timeout_override)
                    parsed = self._parse_jev_response(raw, default_target)
                    usage = raw.get("usage") or {}
                    p_tok = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
                    c_tok = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
                else:
                    import json as _json
                    messages = [
                        {
                            "role": "system",
                            "content": '你是群聊归属门卫。务必结合最近几条群聊上下文判断最新消息里的“你”是在对刚发言的群友说话(other_user)还是对机器人说话(bot/group_open)。若明显是群友间互聊，必须判 target="other_user" 且 score<=0.2；若群聊沉寂已久且最新消息是缺乏上下文指代的孤立极短残句（如“不到啊”“差不多”），判 score<=0.25；若同一群友刚和机器人互动完并紧接发出带“你”的承接/情感句（如“因为我想你了”），判 target="bot" 且给高分。仅输出 JSON：{"target":"bot|other_user|third_person_about_bot|group_open","score":0.0-1.0,"intent_mode":"casual_chat|comment_content|roast_person|serious_advice","reason":"简短原因"}（发图/引用内容求评价选comment_content，明确评某人/评群友才选roast_person）',
                        },
                        {"role": "user", "content": state_text},
                    ]
                    if self._http_caller is not None:
                        raw = await self._http_caller(provider, api_key, messages, 0.1, 100)
                    else:
                        raw = await self._call_openai_compatible(
                            provider, api_key, messages, 0.1, 160,
                            session_scope=session_scope, gatekeeper_json=True,
                            timeout_override=timeout_override, disable_thinking=True,
                        )
                    txt = raw.get("choices", [{}])[0].get("message", {}).get("content", "{}")
                    parsed = _json.loads(txt)
                    usage = raw.get("usage") or {}
                    p_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
                    c_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)

                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                was_cooling = self.clear_cooldown(provider.id)
                if was_cooling:
                    logger.info("Gatekeeper provider '%s' recovered from cooldown!", provider.name)
                provider.last_health_status = "healthy"
                provider.last_health_ms = elapsed_ms
                provider.last_checked_at = datetime.now(timezone.utc)
                cost = (p_tok / 1_000_000.0) * provider.price_input_per_1m + (c_tok / 1_000_000.0) * provider.price_output_per_1m
                session.add(
                    UsageMetric(
                        slot="gatekeeper",
                        provider_name=provider.name,
                        model_name=provider.model_name,
                        prompt_tokens=p_tok,
                        completion_tokens=c_tok,
                        estimated_cost_usd=cost,
                        ttft_ms=elapsed_ms,
                        total_ms=elapsed_ms,
                        source="production",
                        request_id=request_id,
                        success=True,
                    )
                )
                await session.flush()
                return parsed
            except Exception as exc:
                logger.warning("Gatekeeper provider '%s' (%s) failed [%s]: %s", provider.name, provider.protocol, type(exc).__name__, exc)
                await self._record_provider_failure(session, provider, exc, has_alternative=(len(providers) > 1))
                session.add(UsageMetric(slot="gatekeeper", provider_name=provider.name, model_name=provider.model_name, total_ms=int((time.perf_counter()-t0)*1000), source="production", request_id=request_id, success=False))
                await session.flush()
                continue
        return None

    @staticmethod
    def _parse_jev_response(raw: dict[str, Any], default_target: str) -> dict[str, Any]:
        """Extract calibrated target (`choice`) and chime-in probability (`noul`) from TypeSafe System One response.

        Official response shape:
        {
          "answers": {
            "target": {"type": "choice", "choice": "other_user", "confidence": 0.94, "probabilities": {...}},
            "should_chime_in": {"type": "noul", "noul": 0.87}
          }
        }
        Also retains backward compatibility with legacy mock/custom payloads (`value` / `probabilities`).
        """
        answers = raw.get("answers") or raw.get("results") or raw
        target_ans = answers.get("target")
        chime_ans = answers.get("should_chime_in")

        target = default_target
        target_conf: float | None = None
        if isinstance(target_ans, dict):
            raw_choice = target_ans.get("choice")
            if raw_choice is None:
                raw_choice = target_ans.get("value")
            if raw_choice is not None:
                candidate = str(raw_choice).strip()
                if candidate in VALID_GATEKEEPER_TARGETS:
                    target = candidate
            if "confidence" in target_ans and target_ans["confidence"] is not None:
                try:
                    target_conf = float(target_ans["confidence"])
                except Exception:
                    target_conf = None
        elif isinstance(target_ans, str) and target_ans.strip() in VALID_GATEKEEPER_TARGETS:
            target = target_ans.strip()

        score = 0.35
        if isinstance(chime_ans, dict):
            if "noul" in chime_ans and chime_ans["noul"] is not None:
                score = float(chime_ans["noul"])
            else:
                val = chime_ans.get("value")
                probs = chime_ans.get("probabilities") or {}
                if "true" in probs or True in probs:
                    score = float(probs.get("true", probs.get(True, 0.5)))
                elif "confidence" in chime_ans and chime_ans["confidence"] is not None:
                    conf = float(chime_ans["confidence"])
                    score = conf if val else (1.0 - conf)
                elif val is not None:
                    score = 0.85 if val else 0.2
        elif isinstance(chime_ans, (int, float)) and not isinstance(chime_ans, bool):
            score = float(chime_ans)
        elif isinstance(chime_ans, bool):
            score = 0.85 if chime_ans else 0.2

        clamped_score = round(max(0.0, min(1.0, score)), 3)
        conf_part = f", conf={target_conf:.2f}" if target_conf is not None else ""
        intent_ans = answers.get("intent_mode")
        intent_mode: str | None = None
        if isinstance(intent_ans, dict):
            raw_im = intent_ans.get("choice") or intent_ans.get("value")
            if isinstance(raw_im, str) and raw_im.strip() in ("casual_chat", "comment_content", "roast_person", "serious_advice"):
                intent_mode = raw_im.strip()
        elif isinstance(intent_ans, str) and intent_ans.strip() in ("casual_chat", "comment_content", "roast_person", "serious_advice"):
            intent_mode = intent_ans.strip()
        res_dict = {
            "target": target,
            "score": clamped_score,
            "reason": f"Jev System One (target={target}{conf_part}, noul={clamped_score:.2f})",
        }
        if intent_mode is not None:
            res_dict["intent_mode"] = intent_mode
        return res_dict

    async def embed_text(self, session: AsyncSession, text: str) -> list[float] | None:
        """Optionally compute a semantic embedding using the 'embedding' slot; returns None if unconfigured."""
        clean = (text or "").strip()
        if not clean:
            return None
        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == "embedding", ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        providers = list((await session.execute(stmt)).scalars().all())
        if not providers:
            return None
        for provider in self._order_providers_with_cooldown(providers):
            t0 = time.perf_counter()
            try:
                api_key = decrypt_secret(provider.api_key_enc, self.master_key)
                url = f"{provider.base_url.rstrip('/')}/embeddings"
                headers = {"Content-Type": "application/json"}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                resp = await self._http_client.post(
                    url,
                    headers=headers,
                    json={"model": provider.model_name, "input": clean[:1500]},
                    timeout=min(10.0, float(provider.timeout_seconds)),
                )
                resp.raise_for_status()
                data = resp.json()
                emb = ((data.get("data") or [{}])[0]).get("embedding")
                if isinstance(emb, list) and emb:
                    ms = int((time.perf_counter() - t0) * 1000)
                    self.clear_cooldown(provider.id)
                    provider.last_health_status = "healthy"
                    provider.last_health_ms = ms
                    provider.last_checked_at = datetime.now(timezone.utc)
                    await session.flush()
                    return [float(x) for x in emb]
            except Exception as exc:
                logger.debug("Embedding call skipped/failed for %s: %s", provider.name, exc)
        return None

    async def probe_provider(self, session: AsyncSession, provider_id: int) -> dict[str, Any]:
        """One-click live health check tagged with source='probe' (excluded from prod stats).
        A successful probe also clears any active cooldown on the provider.
        """
        provider = await session.get(ModelProvider, provider_id)
        if provider is None:
            raise ValueError("Provider not found")

        api_key = decrypt_secret(provider.api_key_enc, self.master_key)
        t0 = time.perf_counter()
        probe_extra_payload: dict[str, Any] = {}
        try:
            if provider.protocol == "typesafe_systemone":
                q = {"is_ping": {"type": "noul", "instructions": "Is this a ping health check?"}}
                if self._systemone_caller is not None:
                    res = await self._systemone_caller(provider, api_key, "ping", q)
                else:
                    res = await self._call_typesafe_systemone(provider, api_key, "ping", q)
                reply = str(res.get("answers", res))[:80]
            elif provider.slot == "embedding":
                url = f"{provider.base_url.rstrip('/')}/embeddings"
                headers = {"Content-Type": "application/json"}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                resp = await self._http_client.post(
                    url,
                    headers=headers,
                    json={"model": provider.model_name, "input": "ping"},
                    timeout=min(10.0, float(provider.timeout_seconds)),
                )
                resp.raise_for_status()
                emb = ((resp.json().get("data") or [{}])[0]).get("embedding") or []
                if not isinstance(emb, list) or not emb:
                    raise RuntimeError("Embedding probe returned empty vector")
                reply = f"embedding_dim={len(emb)}"
            elif provider.slot == "asr":
                url = f"{provider.base_url.rstrip('/')}/models"
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                resp = await self._http_client.get(url, headers=headers, timeout=min(10.0, float(provider.timeout_seconds)))
                if resp.status_code >= 500:
                    resp.raise_for_status()
                reply = f"asr_ready({provider.model_name}, http={resp.status_code})"
            elif provider.slot == "tts" or provider.protocol == "doubao_tts":
                from app.core.tts_service import (
                    DoubaoTTSService,
                    _is_volcengine_tts_provider,
                    normalize_supported_languages,
                    resolve_tts_language_capabilities,
                )

                extra_cur = dict(provider.extra_config or {})
                cap_info = await DoubaoTTSService.discover_language_capabilities(
                    provider,
                    api_key,
                    http_client=self._http_client,
                )
                if _is_volcengine_tts_provider(provider) or cap_info["source"] != "api":
                    audio_bytes, dur = await DoubaoTTSService._call_doubao_api(
                        provider,
                        api_key,
                        "你好",
                        "neutral",
                        1.0,
                        http_client=self._http_client,
                    )
                    reply = f"tts_ready({provider.model_name}, {dur:.1f}s, {len(audio_bytes)}B)"
                else:
                    reply = f"tts_ready({provider.model_name}, langs={','.join(cap_info['supported_languages'][:6])})"

                # Persist discovered/default language capabilities unless admin manually overrode them
                existing_langs = normalize_supported_languages(extra_cur.get("supported_languages"))
                existing_src = str(extra_cur.get("language_capability_source") or "").strip().lower()
                is_manual = bool(existing_langs) and existing_src not in ("api", "provider_default")
                if not is_manual:
                    extra_cur["supported_languages"] = cap_info["supported_languages"]
                    extra_cur["language_capability_source"] = cap_info["source"]
                    extra_cur["language_capability_updated_at"] = datetime.now(timezone.utc).isoformat()
                    provider.extra_config = extra_cur
                    flag_modified(provider, "extra_config")
                effective_caps = resolve_tts_language_capabilities(provider)
                probe_extra_payload = {
                    "supported_languages": effective_caps["supported_languages"],
                    "supported_language_labels": effective_caps["supported_language_labels"],
                    "language_capability_source": effective_caps["source"],
                }
            elif provider.slot == "web_search" or provider.protocol in ("deepseek_search", "tavily", "searxng"):
                from app.core.web_perception_service import WebPerceptionService, is_deepseek_search_provider

                extra = provider.extra_config or {}
                req_headers = {"Content-Type": "application/json"}
                if isinstance(extra.get("extra_headers"), dict):
                    req_headers.update({str(k): str(v) for k, v in extra["extra_headers"].items()})
                if api_key:
                    req_headers["Authorization"] = f"Bearer {api_key}"
                probe_timeout = min(10.0, max(2.0, float(provider.timeout_seconds or 10)))
                if is_deepseek_search_provider(provider):
                    items = await WebPerceptionService.query_deepseek_search(
                        provider.base_url,
                        api_key,
                        "DeepSeek",
                        max_results=1,
                        headers=req_headers,
                        extra_body=extra.get("extra_body") if isinstance(extra.get("extra_body"), dict) else None,
                        timeout=probe_timeout,
                        http_client=self._http_client,
                    )
                elif (
                    str(extra.get("method", "")).upper() == "GET"
                    or provider.protocol == "searxng"
                    or "searx" in provider.name.lower()
                    or "searx" in provider.base_url.lower()
                ):
                    s_url = (
                        provider.base_url
                        if provider.base_url.rstrip("/").endswith("/search")
                        else f"{provider.base_url.rstrip('/')}/search"
                    )
                    resp = await self._http_client.get(
                        s_url,
                        params={"q": "DeepSeek", "format": "json", "language": "zh-CN"},
                        headers=req_headers,
                        timeout=probe_timeout,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    items = data.get("results") or data.get("data") or []
                else:
                    payload_search: dict[str, Any] = {"query": "DeepSeek", "max_results": 1}
                    if isinstance(extra.get("extra_body"), dict):
                        payload_search.update(extra["extra_body"])
                    resp = await self._http_client.post(
                        provider.base_url,
                        headers=req_headers,
                        json=payload_search,
                        timeout=probe_timeout,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    items = data.get("results") or data.get("data") or []
                first_title = (
                    str((items[0] or {}).get("title") or "").strip()[:36]
                    if items and isinstance(items[0], dict)
                    else ""
                )
                reply = f"search_ready({len(items)} results{': ' + first_title if first_title else ''})"
            elif self._http_caller is not None:
                res = await self._http_caller(provider, api_key, [{"role": "user", "content": "ping"}], 0.0, 16)
                reply = res.get("choices", [{}])[0].get("message", {}).get("content", "ok")
            else:
                res = await self._call_openai_compatible(
                    provider, api_key, [{"role": "user", "content": "Reply OK"}], 0.0, 16, disable_thinking=True
                )
                reply = res.get("choices", [{}])[0].get("message", {}).get("content", "OK")

            ms = int((time.perf_counter() - t0) * 1000)
            self.clear_cooldown(provider.id)
            provider.last_health_status = "healthy"
            provider.last_health_ms = ms
            provider.last_checked_at = datetime.now(timezone.utc)
            session.add(
                UsageMetric(
                    slot=provider.slot,
                    provider_name=provider.name,
                    model_name=provider.model_name,
                    ttft_ms=ms,
                    total_ms=ms,
                    source="probe",
                    success=True,
                )
            )
            await session.flush()
            return {"ok": True, "latency_ms": ms, "sample_reply": str(reply)[:80], **probe_extra_payload}
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            provider.last_health_status = "error"
            provider.last_health_ms = ms
            provider.last_checked_at = datetime.now(timezone.utc)
            session.add(
                UsageMetric(
                    slot=provider.slot,
                    provider_name=provider.name,
                    model_name=provider.model_name,
                    total_ms=ms,
                    source="probe",
                    success=False,
                )
            )
            await session.flush()
            return {"ok": False, "latency_ms": ms, "error": str(exc)}

    async def discover_models(
        self,
        session: AsyncSession,
        *,
        slot: str,
        protocol: str,
        base_url: str,
        api_key: str = "",
        provider_id: int | None = None,
        extra_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Fetch available model IDs from an OpenAI-compatible /models endpoint or return Doubao TTS 3.0 presets."""
        key = (api_key or "").strip()
        if not key and provider_id is not None:
            provider = await session.get(ModelProvider, provider_id)
            if provider is not None and provider.api_key_enc:
                key = decrypt_secret(provider.api_key_enc, self.master_key)

        url = (base_url or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ValueError("请先填写有效的 Base URL（含 http:// 或 https://）")

        low_url = url.lower()
        is_volc_tts = (slot == "tts" or protocol == "doubao_tts") and any(
            marker in low_url
            for marker in (
                "openspeech.bytedance.com",
                "bytepluses.com",
                "volces.com",
                "/api/v3/text-to-speech",
                "/api/v3/tts",
                "/api/v1/tts",
            )
        )
        if is_volc_tts:
            from app.core.tts_service import DOUBAO_TTS_PRESET_VOICES

            return {
                "ok": True,
                "source": "preset",
                "message": "豆包语音合成 3.0（doubao-seed-tts-3.0）请使用 https://voice.cn-beijing.volces.com/api/v3/text-to-speech 与 multi_*_v3_uranus_bigtts 音色；下方已列出官方推荐音色（声音复刻可填 S_ 开头音色 ID）",
                "models": DOUBAO_TTS_PRESET_VOICES,
            }

        if slot == "web_search" or protocol in ("deepseek_search", "tavily", "searxng"):
            from app.core.web_perception_service import WEB_SEARCH_PRESET_MODELS

            return {
                "ok": True,
                "source": "preset",
                "message": "推荐使用 DeepSeek 官方搜索（POST https://api.deepseek.com/v1/tools/search，协议选 deepseek_search），填写 DeepSeek API Key 即可热生效",
                "models": WEB_SEARCH_PRESET_MODELS,
            }

        models_url = url
        for suffix in ("/chat/completions", "/embeddings", "/audio/transcriptions", "/audio/speech", "/systemone"):
            if models_url.endswith(suffix):
                models_url = models_url[: -len(suffix)]
                break
        if not models_url.endswith("/models"):
            models_url = f"{models_url}/models"

        headers: dict[str, str] = {"Accept": "application/json"}
        if isinstance((extra_config or {}).get("extra_headers"), dict):
            headers.update({str(k): str(v) for k, v in (extra_config or {})["extra_headers"].items()})
        if key:
            headers["Authorization"] = f"Bearer {key}"

        resp = await self._http_client.get(models_url, headers=headers, timeout=15.0)
        resp.raise_for_status()
        data = resp.json()

        raw_list: list[Any] = []
        if isinstance(data, dict):
            if isinstance(data.get("data"), list):
                raw_list = data["data"]
            elif isinstance(data.get("models"), list):
                raw_list = data["models"]
        elif isinstance(data, list):
            raw_list = data

        seen: set[str] = set()
        items: list[dict[str, str]] = []
        for entry in raw_list:
            if isinstance(entry, str):
                mid = entry.strip()
                meta = ""
            elif isinstance(entry, dict):
                mid = str(entry.get("id") or entry.get("name") or entry.get("model") or "").strip()
                meta = str(entry.get("owned_by") or entry.get("type") or "").strip()
            else:
                continue
            if not mid or mid in seen:
                continue
            seen.add(mid)
            items.append({"id": mid, "label": mid, "meta": meta})

        items.sort(key=lambda x: x["id"])
        return {
            "ok": True,
            "source": "remote",
            "message": f"已从 {models_url} 获取 {len(items)} 个可用模型",
            "models": items,
        }

    async def _check_budget_alerts(self, session: AsyncSession) -> None:
        if self.daily_budget_usd <= 0:
            return
        spend = await self.get_today_spend_usd(session)
        ratio = spend / self.daily_budget_usd
        if ratio >= 1.0:
            await self.alert_service.notify(
                session,
                severity="critical",
                category="budget_fuse",
                title="日预算已达 100%，自动熔断已触发",
                detail=f"今日预估费用 ${spend:.4f} / 上限 ${self.daily_budget_usd:.2f}。系统已进入保护模式（仅响应管理员与明确 @）。",
            )
        elif ratio >= self.budget_alert_ratio:
            await self.alert_service.notify(
                session,
                severity="warning",
                category="budget_warning",
                title=f"日预算消耗已达 {ratio * 100:.0f}%",
                detail=f"今日预估费用 ${spend:.4f} / 上限 ${self.daily_budget_usd:.2f}，请留意群聊活跃度与模型路由。",
            )

    async def _call_openai_compatible(
        self,
        provider: ModelProvider,
        api_key: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        *,
        session_scope: str | None = None,
        gatekeeper_json: bool = False,
        timeout_override: float | None = None,
        disable_thinking: bool = False,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        frequency_penalty: float | None = None,
        presence_penalty: float | None = None,
    ) -> dict[str, Any]:
        url = f"{provider.base_url.rstrip('/')}/chat/completions"
        extra = provider.extra_config or {}
        headers = {"Content-Type": "application/json"}
        if isinstance(extra.get("extra_headers"), dict):
            headers.update({str(k): str(v) for k, v in extra["extra_headers"].items()})
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": provider.model_name,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if frequency_penalty is not None:
            payload["frequency_penalty"] = float(frequency_penalty)
        if presence_penalty is not None:
            payload["presence_penalty"] = float(presence_penalty)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"
        if isinstance(extra.get("extra_body"), dict):
            payload.update(extra["extra_body"])
        auto_disable_short = (max_tokens <= 200 and provider.slot != "reflection")
        if (disable_thinking or auto_disable_short) and "thinking" not in payload and "reasoning_effort" not in payload:
            if "deepseek" in provider.model_name.lower() or "qwen" in provider.model_name.lower():
                payload["thinking"] = {"type": "disabled"}
                payload["reasoning_effort"] = "none"

        endpoint = urlsplit(url)
        if endpoint.scheme == "https" and endpoint.hostname == "opencode.ai" and endpoint.path.startswith(
            ("/zen/go/", "/inference/go/")
        ):
            scope = session_scope or uuid.uuid4().hex
            digest = hmac.new(self.master_key.encode(), f"{provider.slot}:{scope}".encode(), hashlib.sha256).hexdigest()
            headers["x-opencode-session"] = f"ses_{digest[:32]}"
            headers["User-Agent"] = "CompanionSystem/1.3"
            if provider.slot == "gatekeeper" and provider.model_name == "deepseek-v4.1-flash":
                payload.setdefault("thinking", {"type": "disabled"})
                payload.setdefault("reasoning_effort", "none")
                if gatekeeper_json:
                    payload.setdefault("response_format", {"type": "json_object"})

        timeout_val = min(float(provider.timeout_seconds), float(timeout_override)) if timeout_override else float(provider.timeout_seconds)
        resp = await self._http_client.post(url, headers=headers, json=payload, timeout=timeout_val)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _build_systemone_url(base_url: str) -> str:
        base = base_url.rstrip("/")
        if base.endswith("/systemone"):
            return base
        if base.endswith("/v1"):
            return f"{base}/systemone"
        return f"{base}/v1/systemone"

    async def _call_typesafe_systemone(
        self,
        provider: ModelProvider,
        api_key: str,
        state_text: str,
        questions: dict[str, Any],
        timeout_override: float | None = None,
    ) -> dict[str, Any]:
        """Native TypeSafe AI System One endpoint: POST /v1/systemone (or OpenCode /zen/v1/systemone)."""
        url = self._build_systemone_url(provider.base_url)
        extra = provider.extra_config or {}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if isinstance(extra.get("extra_headers"), dict):
            headers.update({str(k): str(v) for k, v in extra["extra_headers"].items()})
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": provider.model_name,
            "state": state_text,
            "questions": questions,
        }
        if isinstance(extra.get("extra_body"), dict):
            payload.update(extra["extra_body"])
        timeout_val = min(float(provider.timeout_seconds), float(timeout_override)) if timeout_override else float(provider.timeout_seconds)
        resp = await self._http_client.post(url, headers=headers, json=payload, timeout=timeout_val)
        resp.raise_for_status()
        return resp.json()
