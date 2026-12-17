"""Per-channel sensory buffer with burst aggregation and barge-in epoch tracking."""

from collections import deque
from dataclasses import dataclass

from echosea.domain.events import UnifiedEvent


@dataclass(frozen=True)
class SensoryBatch:
    channel_id: str
    epoch: int
    events: list[UnifiedEvent]
    recent_history: list[UnifiedEvent]


class SensoryBuffer:
    """Aggregates rapid multi-message bursts and tracks channel epochs for barge-in."""

    def __init__(self, *, history_limit: int = 20) -> None:
        self._history_limit = history_limit
        self._pending: dict[str, list[UnifiedEvent]] = {}
        self._history: dict[str, deque[UnifiedEvent]] = {}
        self._epochs: dict[str, int] = {}

    def push(self, event: UnifiedEvent) -> int:
        """Record an incoming event and advance the channel's barge-in epoch."""
        cid = event.channel_id
        self._epochs[cid] = self._epochs.get(cid, 0) + 1
        self._pending.setdefault(cid, []).append(event)
        hist = self._history.setdefault(cid, deque(maxlen=self._history_limit))
        hist.append(event)
        return self._epochs[cid]

    def current_epoch(self, channel_id: str) -> int:
        return self._epochs.get(channel_id, 0)

    def has_pending(self, channel_id: str) -> bool:
        return bool(self._pending.get(channel_id))

    def debounce_seconds(
        self,
        channel_id: str,
        *,
        in_active_thread: bool = False,
    ) -> float:
        """Merge rapid same-sender multi-bubble bursts smoothly while keeping DM snappy."""
        pending = self._pending.get(channel_id, [])
        is_group = channel_id.startswith("group:") or any(
            e.channel_type == "group" for e in pending
        )
        if any(e.is_direct_to_bot() for e in pending) or in_active_thread:
            # In group chat, wait ~2.0s so a user splitting 2-3 short lines merges cleanly
            return 2.0 if is_group else 1.2
        return 3.0

    def drain(self, channel_id: str) -> SensoryBatch | None:
        """Atomically pop pending events for cognitive processing."""
        pending = self._pending.pop(channel_id, [])
        if not pending:
            return None
        history = list(self._history.get(channel_id, ()))
        return SensoryBatch(
            channel_id=channel_id,
            epoch=self._epochs.get(channel_id, 0),
            events=pending,
            recent_history=history,
        )

    def record_bot_utterance(self, event: UnifiedEvent) -> None:
        """Append bot's own sent bubble into history without bumping user barge-in epoch."""
        hist = self._history.setdefault(
            event.channel_id, deque(maxlen=self._history_limit)
        )
        hist.append(event)

    def recent_history(self, channel_id: str) -> list[UnifiedEvent]:
        return list(self._history.get(channel_id, ()))
