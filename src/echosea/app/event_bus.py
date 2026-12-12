"""Lightweight in-memory SSE event broadcaster retaining the latest 100 cognitive events."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_HISTORY_LIMIT = 100
SUBSCRIBER_QUEUE_MAXSIZE = 64

EventKind = Literal["turn", "feedback", "state", "surf", "sticker", "error"]


class ConsoleEvent(BaseModel):
    """Structured event pushed over SSE and buffered for late-joining console clients."""

    event_id: str
    kind: EventKind
    channel_id: str = ""
    channel_name: str = ""
    turn_id: str | None = None
    timestamp: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class EventBus:
    """Bounded in-memory pub/sub bus with turn_id feedback re-attachment for SSE streaming."""

    def __init__(self, *, maxlen: int = DEFAULT_HISTORY_LIMIT) -> None:
        self._history: deque[ConsoleEvent] = deque(maxlen=maxlen)
        self._subscribers: set[asyncio.Queue[ConsoleEvent]] = set()
        self._seq: int = 0

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(
        self,
        *,
        kind: EventKind,
        payload: dict[str, Any],
        channel_id: str = "",
        channel_name: str = "",
        turn_id: str | None = None,
        timestamp: datetime | None = None,
    ) -> ConsoleEvent:
        self._seq += 1
        event = ConsoleEvent(
            event_id=f"evt-{self._seq}",
            kind=kind,
            channel_id=channel_id,
            channel_name=channel_name or channel_id,
            turn_id=turn_id,
            timestamp=timestamp or datetime.now(timezone.utc),
            payload=dict(payload),
        )
        self._history.append(event)
        self._fanout(event)
        return event

    def attach_feedback(
        self,
        turn_id: str,
        feedback_payload: dict[str, Any],
        *,
        channel_id: str = "",
        channel_name: str = "",
        timestamp: datetime | None = None,
    ) -> ConsoleEvent:
        """Patch the buffered turn card in-place and broadcast a live feedback event."""
        for existing in reversed(self._history):
            if existing.kind == "turn" and existing.turn_id == turn_id:
                existing.payload["feedback"] = dict(feedback_payload)
                if not channel_id:
                    channel_id = existing.channel_id
                if not channel_name:
                    channel_name = existing.channel_name
                break
        return self.publish(
            kind="feedback",
            payload=dict(feedback_payload),
            channel_id=channel_id,
            channel_name=channel_name,
            turn_id=turn_id,
            timestamp=timestamp,
        )

    def history(self, *, since_event_id: str | None = None) -> list[ConsoleEvent]:
        items = list(self._history)
        if not since_event_id:
            return items
        for idx, ev in enumerate(items):
            if ev.event_id == since_event_id:
                return items[idx + 1 :]
        return items

    def register_queue(self) -> asyncio.Queue[ConsoleEvent]:
        """Register a dedicated subscriber queue for long-lived SSE streaming."""
        queue: asyncio.Queue[ConsoleEvent] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAXSIZE)
        self._subscribers.add(queue)
        return queue

    def unregister_queue(self, queue: asyncio.Queue[ConsoleEvent]) -> None:
        """Remove a previously registered subscriber queue."""
        self._subscribers.discard(queue)

    def _fanout(self, event: ConsoleEvent) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(self) -> AsyncIterator[ConsoleEvent]:
        queue = self.register_queue()
        try:
            while True:
                event = await queue.get()
                yield event
        finally:
            self.unregister_queue(queue)
