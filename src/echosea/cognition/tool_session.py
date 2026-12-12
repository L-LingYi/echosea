"""Two-Phase Response Commit session guaranteeing no orphaned filler bubbles."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from echosea.ports.gateway import GatewayPort, OutgoingBubble

T = TypeVar("T")


@dataclass
class ToolSessionResult:
    filler_sent: bool = False
    final_sent: bool = False
    fallback_sent: bool = False
    error_reason: str | None = None


class ToolResponseSession:
    """Guarantees a natural closing bubble if a filler bubble was already emitted."""

    def __init__(
        self,
        *,
        gateway: GatewayPort,
        channel_id: str,
        reply_to_event_id: str | None = None,
        fallback_builder: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        self._gateway = gateway
        self._channel_id = channel_id
        self._reply_to_event_id = reply_to_event_id
        self._fallback_builder = fallback_builder
        self.result = ToolSessionResult()

    async def send_filler(self, text: str) -> None:
        await self._gateway.send_bubble(
            OutgoingBubble(
                channel_id=self._channel_id,
                text=text,
                reply_to_event_id=self._reply_to_event_id,
                is_filler=True,
            )
        )
        self.result.filler_sent = True

    async def run_tool(
        self, coro: Awaitable[T], *, timeout_seconds: float = 12.0
    ) -> T | None:
        try:
            value = await asyncio.wait_for(coro, timeout=timeout_seconds)
            if not value:
                self.result.error_reason = "empty_result"
                return None
            return value
        except asyncio.TimeoutError:
            self.result.error_reason = "timeout"
            return None
        except Exception as exc:
            self.result.error_reason = f"error:{type(exc).__name__}"
            return None

    async def send_final(self, text: str) -> None:
        await self._gateway.send_bubble(
            OutgoingBubble(
                channel_id=self._channel_id,
                text=text,
                reply_to_event_id=self._reply_to_event_id,
            )
        )
        self.result.final_sent = True

    async def __aenter__(self) -> "ToolResponseSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None and not self.result.error_reason:
            self.result.error_reason = f"exception:{exc_type.__name__}"

        if self.result.filler_sent and not self.result.final_sent:
            reason = self.result.error_reason or "unavailable"
            if self._fallback_builder is not None:
                fallback_text = await self._fallback_builder(reason)
            else:
                fallback_text = "刚翻半天没刷出来，网好像卡了，先不管它了"
            await self._gateway.send_bubble(
                OutgoingBubble(
                    channel_id=self._channel_id,
                    text=fallback_text,
                    reply_to_event_id=self._reply_to_event_id,
                    is_fallback=True,
                )
            )
            self.result.fallback_sent = True
