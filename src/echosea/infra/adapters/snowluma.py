"""Thin SnowLuma adapter extending OneBotV11Adapter with graceful capability degradation."""

import logging
from typing import Any

from echosea.infra.adapters.onebot_v11 import OneBotV11Adapter
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.qzone_client import QzoneClient
from echosea.ports.clock import Clock
from echosea.ports.gateway import PlatformCapabilities

logger = logging.getLogger(__name__)

# Common Unicode emoji -> official QQ face / emoji_like numeric IDs
UNICODE_TO_QQ_EMOJI_ID: dict[str, str] = {
    "😂": "182",
    "🤣": "182",
    "😄": "14",
    "😃": "14",
    "😀": "14",
    "😊": "21",
    "😁": "13",
    "👍": "76",
    "❤️": "66",
    "❤": "66",
    "♥": "66",
    "😮": "0",
    "😲": "0",
    "😭": "5",
    "😢": "9",
    "🙏": "118",
    "😅": "27",
    "😓": "27",
    "🔥": "137",
    "👏": "99",
    "🤔": "32",
    "😎": "16",
    "😍": "2",
    "🥰": "66",
    "😴": "8",
    "🤯": "181",
    "😱": "18",
    "🎉": "144",
    "👌": "124",
    "💪": "146",
    "🙄": "22",
    "😑": "28",
    "😏": "20",
    "🤝": "78",
    "✨": "187",
    "💯": "76",
    "🐶": "277",
    "🌹": "63",
    "🍺": "89",
    "☕": "60",
}

# Common Chinese emotion words / QQ face names -> official QQ emoji_like numeric IDs
CHINESE_TO_QQ_EMOJI_ID: dict[str, str] = {
    "笑死": "182",
    "爆笑": "182",
    "大笑": "182",
    "哈哈": "182",
    "笑哭": "182",
    "流汗": "27",
    "汗": "27",
    "尴尬": "27",
    "无语": "22",
    "白眼": "22",
    "翻白眼": "22",
    "赞": "76",
    "点赞": "76",
    "牛": "76",
    "强": "76",
    "吃瓜": "277",
    "狗头": "277",
    "贴贴": "66",
    "比心": "66",
    "爱心": "66",
    "抱抱": "66",
    "哭": "5",
    "大哭": "5",
    "呜呜": "5",
    "流泪": "5",
    "惊讶": "0",
    "震惊": "0",
    "离谱": "0",
    "问号": "32",
    "疑惑": "32",
    "思考": "32",
    "疑问": "32",
    "捂脸": "264",
    "斜眼": "21",
    "滑稽": "21",
    "偷笑": "21",
    "鼓掌": "99",
    "火": "137",
    "牛逼": "137",
    "ok": "124",
    "好的": "124",
    "困": "8",
    "睡觉": "8",
    "睡": "8",
}

_CHINESE_EMOJI_KEYWORDS: tuple[tuple[str, str], ...] = tuple(
    sorted(CHINESE_TO_QQ_EMOJI_ID.items(), key=lambda kv: len(kv[0]), reverse=True)
)


def _resolve_qq_emoji_id(emoji: str) -> str | None:
    """Resolve numeric ID, Unicode emoji, or Chinese emotion/face label to QQ emoji_id."""
    raw = str(emoji or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return raw
    normalized = raw.replace("️", "")
    hit = UNICODE_TO_QQ_EMOJI_ID.get(raw) or UNICODE_TO_QQ_EMOJI_ID.get(normalized)
    if hit:
        return hit

    # Strip outer brackets ([...], 【...】) and optional 表情: prefix
    cleaned = normalized
    if (cleaned.startswith("[") and cleaned.endswith("]")) or (
        cleaned.startswith("【") and cleaned.endswith("】")
    ):
        cleaned = cleaned[1:-1].strip()
    for prefix in ("表情:", "表情：", "qq表情:", "qq表情："):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            break
    if not cleaned:
        return None
    if cleaned.isdigit():
        return cleaned
    hit = UNICODE_TO_QQ_EMOJI_ID.get(cleaned)
    if hit:
        return hit

    low = cleaned.lower()
    if low in CHINESE_TO_QQ_EMOJI_ID:
        return CHINESE_TO_QQ_EMOJI_ID[low]
    for kw, eid in _CHINESE_EMOJI_KEYWORDS:
        if kw in low:
            return eid

    # Non-empty unmapped text falls back to default QQ reaction ID instead of silent drop
    return "128"


class SnowLumaAdapter(OneBotV11Adapter):
    """Production QQ adapter reusing running SnowLuma container without touching login state."""

    platform_name = "snowluma"

    def __init__(
        self,
        *,
        http_base_url: str,
        ws_url: str = "",
        access_token: str = "",
        http_access_token: str = "",
        clock: Clock,
        guard: QQGuard,
        shadow_mode: bool = False,
        qzone_enabled: bool = False,
        rpc_transport: Any = None,
    ) -> None:
        super().__init__(
            http_base_url=http_base_url,
            ws_url=ws_url,
            access_token=access_token,
            http_access_token=http_access_token,
            clock=clock,
            guard=guard,
            shadow_mode=shadow_mode,
            rpc_transport=rpc_transport,
        )
        self._capabilities = PlatformCapabilities(
            can_quote=True,
            can_react_emoji=True,
            can_poke=True,
            can_recall_own=True,
            can_send_sticker=True,
            can_steal_sticker=True,
            can_send_voice=True,
            can_qzone_post=qzone_enabled,
            can_qzone_browse=qzone_enabled,
            can_friend_manage=True,
        )
        self.qzone = QzoneClient(
            rpc_call=self.call_rpc,
            guard=guard,
            enabled=qzone_enabled,
            shadow_mode=shadow_mode,
        )

    @staticmethod
    def _is_unsupported_api_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        # Per-message / parameter errors must NOT permanently disable react_emoji
        per_msg_markers = (
            "message not found",
            "msg not found",
            "not exist",
            "invalid message",
            "'retcode': 100",
            '"retcode": 100',
            "retcode=100",
            "retcode: 100",
            "参数错误",
        )
        if any(m in msg for m in per_msg_markers):
            return False
        markers = (
            "unsupported",
            "action not found",
            "api not found",
            "unknown action",
            "unknown api",
            "not implemented",
            "no such action",
            "404",
        )
        return any(m in msg for m in markers)

    async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> bool:
        if self.shadow_mode or not self._capabilities.can_react_emoji:
            return False
        emoji_str = _resolve_qq_emoji_id(emoji)
        if not emoji_str:
            logger.warning("SnowLuma send_reaction skipped: empty emoji_id=%r", emoji)
            return False
        if not await self._guard.acquire("react_emoji", target=channel_id):
            return False
        try:
            msg_id: int | str = int(str(target_event_id).strip())
        except (TypeError, ValueError):
            msg_id = target_event_id
        try:
            await self.call_rpc(
                "set_msg_emoji_like",
                {
                    "message_id": msg_id,
                    "emoji_id": emoji_str,
                },
            )
            return True
        except Exception as exc:
            if self._is_unsupported_api_error(exc):
                logger.warning(
                    "SnowLuma set_msg_emoji_like unsupported (%s); degrading can_react_emoji",
                    exc,
                )
                self._capabilities.can_react_emoji = False
            else:
                logger.warning(
                    "SnowLuma set_msg_emoji_like failed for emoji_id=%s (%s); skipping without degrading",
                    emoji_str,
                    exc,
                )
            return False

    async def send_poke(self, channel_id: str, target_user_id: str) -> None:
        if self.shadow_mode or not self._capabilities.can_poke:
            return
        if not await self._guard.acquire("poke", target=target_user_id):
            return
        kind, target = self._parse_channel(channel_id)
        try:
            if kind == "group":
                await self.call_rpc(
                    "group_poke",
                    {
                        "group_id": int(target) if target.isdigit() else target,
                        "user_id": int(target_user_id) if target_user_id.isdigit() else target_user_id,
                    },
                )
            else:
                await self.call_rpc(
                    "friend_poke",
                    {"user_id": int(target_user_id) if target_user_id.isdigit() else target_user_id},
                )
        except Exception as exc:
            logger.warning("SnowLuma poke unsupported/failed (%s); degrading can_poke", exc)
            self._capabilities.can_poke = False
