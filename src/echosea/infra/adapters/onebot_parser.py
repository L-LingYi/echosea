"""OneBot v11 / SnowLuma inbound payload parser (Array segments + CQ-code string)."""

import html
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from echosea.domain.events import EventType, UnifiedEvent

_CQ_RE = re.compile(r"\[CQ:([a-zA-Z0-9_\-]+)((?:,[^\]=]+=[^\],]*)*)\]")


@dataclass
class ParsedMessageBody:
    text: str = ""
    mentioned_bot: bool = False
    reply_msg_id: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    at_user_ids: list[str] = field(default_factory=list)


def _unescape_cq(value: str) -> str:
    return (
        html.unescape(value)
        .replace("&#91;", "[")
        .replace("&#93;", "]")
        .replace("&#44;", ",")
    )


def parse_message_content(raw_message: Any, *, self_id: str) -> ParsedMessageBody:
    """Parse either OneBot Array segments or CQ-code string into unified fields."""
    if isinstance(raw_message, list):
        return _parse_array_segments(raw_message, self_id=self_id)
    if isinstance(raw_message, str):
        return _parse_cq_string(raw_message, self_id=self_id)
    return ParsedMessageBody(text=str(raw_message or "").strip())


def _parse_array_segments(segments: list[dict[str, Any]], *, self_id: str) -> ParsedMessageBody:
    out = ParsedMessageBody()
    texts: list[str] = []
    for seg in segments:
        seg_type = str(seg.get("type", ""))
        data = seg.get("data") or {}
        if seg_type == "text":
            texts.append(str(data.get("text", "")))
        elif seg_type == "at":
            qq = str(data.get("qq", "")).strip()
            if qq == self_id or qq == "all":
                out.mentioned_bot = True
            elif qq:
                out.at_user_ids.append(qq)
                at_name = str(data.get("name") or "").strip().lstrip("@")
                label = at_name if at_name else qq
                texts.append(f"[@{label}]")
        elif seg_type == "reply":
            rid = str(data.get("id", "")).strip()
            if rid:
                out.reply_msg_id = rid
        elif seg_type in ("image", "record", "mface"):
            out.attachments.append({"type": seg_type, **data})
    out.text = "".join(texts).strip()
    return out


def _parse_cq_string(raw: str, *, self_id: str) -> ParsedMessageBody:
    out = ParsedMessageBody()
    parts: list[str] = []
    last_end = 0

    for match in _CQ_RE.finditer(raw):
        parts.append(_unescape_cq(raw[last_end : match.start()]))
        last_end = match.end()
        cq_type = match.group(1)
        param_str = match.group(2) or ""
        params: dict[str, str] = {}
        for item in param_str.split(","):
            if "=" in item:
                k, v = item.split("=", 1)
                params[k.strip()] = _unescape_cq(v.strip())

        if cq_type == "at":
            qq = params.get("qq", "").strip()
            if qq == self_id or qq == "all":
                out.mentioned_bot = True
            elif qq:
                out.at_user_ids.append(qq)
                at_name = str(params.get("name") or "").strip().lstrip("@")
                label = at_name if at_name else qq
                parts.append(f"[@{label}]")
        elif cq_type == "reply":
            rid = params.get("id", "").strip()
            if rid:
                out.reply_msg_id = rid
        elif cq_type in ("image", "record", "mface"):
            out.attachments.append({"type": cq_type, **params})

    parts.append(_unescape_cq(raw[last_end:]))
    out.text = "".join(parts).strip()
    return out


def parse_onebot_payload(
    payload: dict[str, Any],
    *,
    platform: str,
    now: datetime,
) -> tuple[UnifiedEvent | None, str | None]:
    """Convert raw OneBot v11/SnowLuma WS event into (UnifiedEvent, reply_msg_id).

    Strictly drops self-echoes (`message_sent` or `user_id == self_id`).
    """
    post_type = str(payload.get("post_type", ""))
    self_id = str(payload.get("self_id", ""))

    # 1. Hard loop prevention: drop message_sent & own messages
    if post_type == "message_sent":
        return None, None

    if post_type == "message":
        user_id = str(payload.get("user_id", ""))
        if user_id and user_id == self_id:
            return None, None

        msg_type = str(payload.get("message_type", "group"))
        channel_type = "dm" if msg_type == "private" else "group"
        channel_id = (
            f"dm:{user_id}"
            if channel_type == "dm"
            else f"group:{payload.get('group_id', '')}"
        )
        raw_msg = payload.get("message") if "message" in payload else payload.get("raw_message", "")
        parsed = parse_message_content(raw_msg, self_id=self_id)

        ev_type = EventType.MENTION if parsed.mentioned_bot else EventType.MESSAGE
        if any(a.get("type") == "record" for a in parsed.attachments) and not parsed.text:
            ev_type = EventType.VOICE

        sender_meta = payload.get("sender") or {}
        display_name = str(
            sender_meta.get("card") or sender_meta.get("nickname") or user_id
        )
        event = UnifiedEvent(
            event_id=str(payload.get("message_id", "")),
            event_type=ev_type,
            platform=platform,
            channel_id=channel_id,
            channel_type=channel_type,
            timestamp=now,
            text=parsed.text,
            attachments=parsed.attachments,
            raw_meta={
                "platform_user_id": user_id,
                "display_name": display_name,
                "group_id": str(payload.get("group_id", "")),
                "at_user_ids": list(parsed.at_user_ids),
                "at_others": bool(parsed.at_user_ids),
            },
        )
        return event, parsed.reply_msg_id

    if post_type == "notice":
        notice_type = str(payload.get("notice_type", ""))
        sub_type = str(payload.get("sub_type", ""))
        if notice_type == "notify" and sub_type == "poke":
            target_id = str(payload.get("target_id", ""))
            user_id = str(payload.get("user_id", ""))
            if target_id != self_id or user_id == self_id:
                return None, None
            gid = payload.get("group_id")
            channel_id = f"group:{gid}" if gid else f"dm:{user_id}"
            return (
                UnifiedEvent(
                    event_id=f"poke-{user_id}-{int(now.timestamp())}",
                    event_type=EventType.POKE,
                    platform=platform,
                    channel_id=channel_id,
                    channel_type="group" if gid else "dm",
                    timestamp=now,
                    text="戳了戳你",
                    raw_meta={"platform_user_id": user_id, "group_id": str(gid or "")},
                ),
                None,
            )
        if notice_type in ("group_recall", "friend_recall"):
            gid = payload.get("group_id")
            uid = str(payload.get("user_id", ""))
            return (
                UnifiedEvent(
                    event_id=f"recall-{payload.get('message_id', '')}",
                    event_type=EventType.RECALL,
                    platform=platform,
                    channel_id=f"group:{gid}" if gid else f"dm:{uid}",
                    channel_type="group" if gid else "dm",
                    timestamp=now,
                    text="",
                    raw_meta={
                        "platform_user_id": uid,
                        "recalled_message_id": str(payload.get("message_id", "")),
                    },
                ),
                None,
            )

    if post_type == "request" and payload.get("request_type") == "friend":
        uid = str(payload.get("user_id", ""))
        return (
            UnifiedEvent(
                event_id=f"freq-{uid}-{int(now.timestamp())}",
                event_type=EventType.FRIEND_REQUEST,
                platform=platform,
                channel_id=f"dm:{uid}",
                channel_type="dm",
                timestamp=now,
                text=str(payload.get("comment", "")),
                raw_meta={
                    "platform_user_id": uid,
                    "flag": str(payload.get("flag", "")),
                },
            ),
            None,
        )

    return None, None
