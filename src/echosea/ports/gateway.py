"""Protocol-agnostic outgoing gateway port and PlatformCapabilities negotiation."""

from typing import Protocol

from pydantic import BaseModel


class PlatformCapabilities(BaseModel):
    """Declared by each gateway adapter so cognition stays 100% platform-agnostic."""

    can_quote: bool = False
    can_react_emoji: bool = False
    can_poke: bool = False
    can_recall_own: bool = False
    can_send_sticker: bool = False
    can_steal_sticker: bool = False
    can_send_voice: bool = False
    can_qzone_post: bool = False
    can_qzone_browse: bool = False
    can_friend_manage: bool = False


class OutgoingBubble(BaseModel):
    channel_id: str
    text: str
    reply_to_event_id: str | None = None
    mention_user_id: str | None = None
    is_filler: bool = False
    is_fallback: bool = False


class GatewayPort(Protocol):
    @property
    def capabilities(self) -> PlatformCapabilities: ...

    async def send_bubble(self, bubble: OutgoingBubble) -> str: ...

    async def send_reaction(
        self, channel_id: str, target_event_id: str, emoji: str
    ) -> bool: ...

    async def send_sticker(self, channel_id: str, sticker_path: str) -> str: ...

    async def send_poke(self, channel_id: str, target_user_id: str) -> None: ...

    async def recall_message(self, message_id: str) -> bool: ...

    async def send_voice(self, channel_id: str, audio_bytes: bytes) -> str: ...
