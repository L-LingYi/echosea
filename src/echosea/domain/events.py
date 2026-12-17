"""Protocol-agnostic Unified Event Envelope definitions."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class EventType(StrEnum):
    MESSAGE = "message"
    MENTION = "mention"
    VOICE = "voice"
    RECALL = "recall"
    POKE = "poke"
    FRIEND_REQUEST = "friend_request"
    SYSTEM = "system"


class IdentitySnapshot(BaseModel):
    """Canonical speaker snapshot attached before cognition sees the message."""

    canonical_id: str
    display_name: str
    primary_alias: str
    known_aliases: list[str] = Field(default_factory=list)
    intimacy: float = Field(default=0.3, ge=0.0, le=1.0)
    interaction_style: str = ""


class QuotedContext(BaseModel):
    """Explicitly separated quoted/replied message to avoid text pollution."""

    message_id: str
    sender_canonical_id: str | None = None
    sender_label: str
    text: str


class UnifiedEvent(BaseModel):
    """Standard internal event emitted by all thin gateway adapters."""

    event_id: str
    event_type: EventType
    platform: str
    channel_id: str
    channel_type: Literal["group", "dm"]
    timestamp: datetime
    sender: IdentitySnapshot | None = None
    text: str = ""
    quoted: QuotedContext | None = None
    mentioned_entities: list[IdentitySnapshot] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    raw_meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("timestamp")
    @classmethod
    def _require_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("UnifiedEvent.timestamp must be timezone-aware")
        return value

    def is_direct_to_bot(self) -> bool:
        """True when the event is a DM, explicit mention, or direct poke."""
        if self.raw_meta.get("is_direct_to_bot") is False:
            return False
        return self.channel_type == "dm" or self.event_type in (
            EventType.MENTION,
            EventType.POKE,
        )
