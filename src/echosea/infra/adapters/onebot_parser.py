"""OneBot v11 / SnowLuma inbound payload parser (Array segments + CQ-code string)."""

import html
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from echosea.domain.events import EventType, UnifiedEvent

_CQ_RE = re.compile(r"\[CQ:([a-zA-Z0-9_\-]+)((?:,[^\]=]+=[^\],]*)*)\]")

# Common QQ native face_id -> Chinese semantic label
QQ_FACE_MAP: dict[str, str] = {
    "0": "惊讶",
    "1": "撇嘴",
    "2": "色",
    "3": "发呆",
    "4": "得意",
    "5": "流泪",
    "6": "害羞",
    "7": "闭嘴",
    "8": "睡",
    "9": "大哭",
    "10": "尴尬",
    "11": "发怒",
    "12": "调皮",
    "13": "呲牙",
    "14": "微笑",
    "15": "难过",
    "16": "酷",
    "18": "抓狂",
    "19": "吐",
    "20": "偷笑",
    "21": "可爱",
    "22": "白眼",
    "23": "傲慢",
    "24": "饥饿",
    "25": "困",
    "26": "惊恐",
    "27": "流汗",
    "28": "憨笑",
    "29": "悠闲",
    "30": "奋斗",
    "31": "咒骂",
    "32": "疑问",
    "33": "嘘",
    "34": "晕",
    "36": "衰",
    "37": "骷髅",
    "38": "敲打",
    "39": "再见",
    "41": "发抖",
    "42": "爱情",
    "43": "跳跳",
    "46": "猪头",
    "49": "拥抱",
    "53": "蛋糕",
    "54": "闪电",
    "55": "炸弹",
    "56": "刀",
    "59": "便便",
    "60": "咖啡",
    "63": "玫瑰",
    "64": "凋谢",
    "66": "爱心",
    "67": "心碎",
    "74": "太阳",
    "75": "月亮",
    "76": "赞",
    "77": "踩",
    "78": "握手",
    "79": "胜利",
    "85": "飞吻",
    "89": "西瓜",
    "96": "冷汗",
    "97": "擦汗",
    "98": "抠鼻",
    "99": "鼓掌",
    "100": "糗大了",
    "101": "坏笑",
    "102": "左哼哼",
    "103": "右哼哼",
    "104": "哈欠",
    "105": "鄙视",
    "106": "委屈",
    "107": "快哭了",
    "108": "阴险",
    "109": "亲亲",
    "110": "吓",
    "111": "可怜",
    "112": "菜刀",
    "113": "啤酒",
    "116": "示爱",
    "118": "抱拳",
    "119": "勾引",
    "120": "拳头",
    "121": "差劲",
    "123": "NO",
    "124": "OK",
    "144": "喝彩",
    "147": "棒棒糖",
    "171": "茶",
    "172": "眨眼睛",
    "173": "泪奔",
    "174": "无奈",
    "175": "卖萌",
    "176": "小纠结",
    "177": "喷血",
    "178": "斜眼笑",
    "179": "doge",
    "180": "惊喜",
    "181": "骚扰",
    "182": "笑哭",
    "183": "我最美",
    "201": "点赞",
    "212": "托腮",
    "262": "脑阔疼",
    "263": "沧桑",
    "264": "捂脸",
    "265": "辣眼睛",
    "266": "哦哟",
    "267": "头秃",
    "268": "问号脸",
    "269": "暗中观察",
    "270": "emm",
    "271": "吃瓜",
    "272": "呵呵哒",
    "273": "我酸了",
    "277": "汪汪",
    "281": "无眼笑",
    "282": "敬礼",
    "283": "狂笑",
    "284": "面无表情",
    "285": "摸鱼",
    "286": "魔鬼笑",
    "287": "哦",
    "289": "睁眼",
    "293": "摸锦鲤",
    "294": "期待",
    "297": "拜谢",
    "298": "元宝",
    "299": "牛啊",
    "305": "右亲亲",
    "306": "牛气冲天",
    "307": "喵喵",
    "311": "打call",
    "312": "变形",
    "314": "仔细分析",
    "315": "加油",
    "318": "崇拜",
    "319": "比心",
    "320": "庆祝",
    "322": "拒绝",
    "324": "吃糖",
    "325": "惊吓",
    "326": "生气",
    "332": "举牌",
    "333": "烟花",
    "334": "虎虎生威",
    "336": "豹富",
    "337": "花朵脸",
    "338": "我想开了",
    "339": "舔屏",
    "341": "打招呼",
    "342": "酸Q",
    "343": "我方了",
    "344": "大怨种",
    "345": "红包多多",
    "346": "你真棒棒",
    "347": "大展宏兔",
    "350": "贴贴",
    "351": "敲敲",
    "352": "咦",
    "353": "拜托",
    "354": "尊嘟假嘟",
    "355": "耶",
    "356": "666",
    "357": "裂开",
    "392": "破防",
    "393": "叹气",
    "394": "旺柴",
}

# Reverse lookup sharing the exact same canonical table (first ID wins)
QQ_FACE_NAME_TO_ID: dict[str, str] = {}
for _fid, _label in QQ_FACE_MAP.items():
    QQ_FACE_NAME_TO_ID.setdefault(_label.lower(), _fid)

_FACE_TAG_RE = re.compile(r"\[表情:([^\[\]\n]{1,16})\]")


def split_text_and_face_segments(text: str) -> list[dict[str, Any]]:
    """Convert [表情:名称] tags into OneBot face segments; strip unknown tags safely."""
    if "[表情:" not in text:
        return [{"type": "text", "data": {"text": text}}] if text else []
    segments: list[dict[str, Any]] = []
    last = 0
    for m in _FACE_TAG_RE.finditer(text):
        if m.start() > last:
            chunk = text[last : m.start()]
            if chunk:
                segments.append({"type": "text", "data": {"text": chunk}})
        name = m.group(1).strip().lower()
        fid = QQ_FACE_NAME_TO_ID.get(name)
        if fid is not None:
            segments.append({"type": "face", "data": {"id": fid}})
        last = m.end()
    if last < len(text):
        tail = text[last:]
        if tail:
            segments.append({"type": "text", "data": {"text": tail}})
    return segments


@dataclass
class ParsedMessageBody:
    text: str = ""
    mentioned_bot: bool = False
    reply_msg_id: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    at_user_ids: list[str] = field(default_factory=list)
    forward_ids: list[str] = field(default_factory=list)


def _unescape_cq(value: str) -> str:
    return (
        html.unescape(value)
        .replace("&#91;", "[")
        .replace("&#93;", "]")
        .replace("&#44;", ",")
    )


def format_ban_duration(seconds: int) -> str:
    """Format ban duration seconds into natural Chinese duration text."""
    sec = max(0, int(seconds or 0))
    if sec <= 0:
        return "0秒"
    if sec < 60:
        return f"{sec}秒"
    if sec < 3600:
        mins, rem = divmod(sec, 60)
        return f"{mins}分{rem}秒" if rem else f"{mins}分钟"
    if sec < 86400:
        hours, rem = divmod(sec, 3600)
        mins = rem // 60
        return f"{hours}小时{mins}分钟" if mins else f"{hours}小时"
    days, rem = divmod(sec, 86400)
    hours = rem // 3600
    return f"{days}天{hours}小时" if hours else f"{days}天"


def _render_face(face_id: Any) -> str:
    fid = str(face_id or "").strip()
    label = QQ_FACE_MAP.get(fid)
    return f"[表情:{label}]" if label else "[QQ表情]"


def _clean_short_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            path = parsed.path.rstrip("/")
            if len(path) > 32:
                path = path[:32] + "…"
            return f"{parsed.netloc}{path}" if path else parsed.netloc
    except Exception:
        pass
    return ""


def _parse_json_card(raw_data: Any) -> str:
    obj: Any = raw_data
    if isinstance(raw_data, str):
        text = raw_data.strip()
        if not text:
            return "[分享了一个卡片链接]"
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return "[分享了一个卡片链接]"
    if not isinstance(obj, dict):
        return "[分享了一个卡片链接]"

    title = ""
    desc = ""
    url = ""
    prompt = str(obj.get("prompt") or "").strip()

    meta = obj.get("meta")
    if isinstance(meta, dict):
        for card in meta.values():
            if not isinstance(card, dict):
                continue
            title = str(
                card.get("title")
                or card.get("tag")
                or card.get("appName")
                or title
            ).strip()
            desc = str(
                card.get("desc")
                or card.get("summary")
                or card.get("preview_text")
                or desc
            ).strip()
            url = str(
                card.get("jumpUrl")
                or card.get("qqdocurl")
                or card.get("url")
                or card.get("musicUrl")
                or url
            ).strip()
            if title or desc:
                break

    if not title and prompt:
        title = prompt.strip("[]【】 ")
    if not desc and prompt and prompt != title:
        desc = prompt

    short_url = _clean_short_url(url)
    title = title[:60].strip()
    desc = desc[:90].strip()
    if title and desc and desc != title:
        suffix = f" ({short_url})" if short_url else ""
        return f"[分享卡片：《{title}》- {desc}{suffix}]"
    if title:
        suffix = f" ({short_url})" if short_url else ""
        return f"[分享卡片：《{title}》{suffix}]"
    if desc:
        suffix = f" ({short_url})" if short_url else ""
        return f"[分享卡片：{desc}{suffix}]"
    return "[分享了一个卡片链接]"


def _parse_xml_card(raw_xml: Any) -> str:
    text = str(raw_xml or "").strip()
    if not text:
        return "[分享了一个卡片链接]"
    title_m = re.search(r"<title>(.*?)</title>", text, re.DOTALL | re.IGNORECASE)
    desc_m = re.search(r"<summary>(.*?)</summary>", text, re.DOTALL | re.IGNORECASE)
    brief_m = re.search(r'brief="([^"]+)"', text, re.IGNORECASE)
    url_m = re.search(r'url="([^"]+)"', text, re.IGNORECASE)
    title = html.unescape(title_m.group(1)).strip() if title_m else ""
    desc = html.unescape(desc_m.group(1)).strip() if desc_m else ""
    if not title and brief_m:
        title = html.unescape(brief_m.group(1)).strip("[]【】 ")
    short_url = _clean_short_url(html.unescape(url_m.group(1))) if url_m else ""
    title = title[:60].strip()
    desc = desc[:90].strip()
    if title and desc and desc != title:
        suffix = f" ({short_url})" if short_url else ""
        return f"[分享卡片：《{title}》- {desc}{suffix}]"
    if title:
        suffix = f" ({short_url})" if short_url else ""
        return f"[分享卡片：《{title}》{suffix}]"
    return "[分享了一个卡片链接]"


def _render_file_segment(data: dict[str, Any]) -> str:
    name = str(data.get("name") or data.get("file") or data.get("filename") or "").strip()
    if name:
        # Strip path prefixes if any
        name = name.replace("\\", "/").rsplit("/", 1)[-1][:80]
        return f"[发了文件：{name}]"
    return "[发了一个文件]"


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
        if not isinstance(seg, dict):
            continue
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
        elif seg_type == "face":
            texts.append(_render_face(data.get("id")))
        elif seg_type == "json":
            texts.append(_parse_json_card(data.get("data")))
        elif seg_type == "xml":
            texts.append(_parse_xml_card(data.get("data")))
        elif seg_type == "video":
            texts.append("[发了一段视频]")
        elif seg_type == "file":
            texts.append(_render_file_segment(data))
        elif seg_type == "forward":
            fid = str(data.get("id") or data.get("resid") or "").strip()
            if fid:
                out.forward_ids.append(fid)
            else:
                texts.append("[分享了一段合并聊天记录]")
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
        elif cq_type == "face":
            parts.append(_render_face(params.get("id")))
        elif cq_type == "json":
            parts.append(_parse_json_card(params.get("data")))
        elif cq_type == "xml":
            parts.append(_parse_xml_card(params.get("data")))
        elif cq_type == "video":
            parts.append("[发了一段视频]")
        elif cq_type == "file":
            parts.append(_render_file_segment(params))
        elif cq_type == "forward":
            fid = str(params.get("id") or params.get("resid") or "").strip()
            if fid:
                out.forward_ids.append(fid)
            else:
                parts.append("[分享了一段合并聊天记录]")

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
                "forward_ids": list(parsed.forward_ids),
            },
        )
        return event, parsed.reply_msg_id

    if post_type == "notice":
        notice_type = str(payload.get("notice_type", ""))
        sub_type = str(payload.get("sub_type", ""))
        if notice_type == "notify" and sub_type == "poke":
            target_id = str(payload.get("target_id", ""))
            user_id = str(payload.get("user_id", ""))
            if user_id and user_id == self_id:
                return None, None
            gid = payload.get("group_id")
            target_is_bot = bool(self_id and target_id == self_id)
            if not target_is_bot and not gid:
                return None, None
            channel_id = f"group:{gid}" if gid else f"dm:{user_id}"
            short_target = target_id[-4:] if len(target_id) > 6 else target_id
            text = "戳了戳你" if target_is_bot else f"戳了戳 {short_target}"
            return (
                UnifiedEvent(
                    event_id=f"poke-{user_id}-{target_id}-{int(now.timestamp())}",
                    event_type=EventType.POKE,
                    platform=platform,
                    channel_id=channel_id,
                    channel_type="group" if gid else "dm",
                    timestamp=now,
                    text=text,
                    raw_meta={
                        "platform_user_id": user_id,
                        "group_id": str(gid or ""),
                        "target_user_id": target_id,
                        "target_is_bot": target_is_bot,
                        "is_direct_to_bot": target_is_bot,
                    },
                ),
                None,
            )
        if notice_type == "group_ban":
            gid = payload.get("group_id")
            if not gid:
                return None, None
            ban_sub = sub_type.strip().lower()
            if ban_sub not in ("ban", "lift_ban"):
                return None, None
            raw_uid = payload.get("user_id")
            target_uid = str(raw_uid if raw_uid is not None else "").strip()
            raw_op = payload.get("operator_id")
            operator_id = str(raw_op if raw_op is not None else "").strip()
            try:
                duration = max(0, int(payload.get("duration") or 0))
            except (TypeError, ValueError):
                duration = 0
            if ban_sub == "lift_ban":
                duration = 0
            is_whole_ban = target_uid in ("", "0")
            is_self_ban = bool((self_id and target_uid == self_id) or is_whole_ban)
            short_op = (
                operator_id[-4:]
                if len(operator_id) > 6
                else (operator_id or "管理员")
            )
            short_target = (
                target_uid[-4:]
                if len(target_uid) > 6
                else (target_uid or "群友")
            )
            if is_whole_ban:
                text = (
                    f"[系统：{short_op} 开启了全员禁言]"
                    if ban_sub == "ban"
                    else f"[系统：{short_op} 解除了全员禁言]"
                )
            elif is_self_ban:
                text = (
                    f"[系统：你被 {short_op} 禁言了 {format_ban_duration(duration)}]"
                    if ban_sub == "ban"
                    else f"[系统：{short_op} 解除了你的禁言]"
                )
            else:
                text = (
                    f"[系统：{short_target} 被 {short_op} 禁言了 {format_ban_duration(duration)}]"
                    if ban_sub == "ban"
                    else f"[系统：{short_op} 解除了 {short_target} 的禁言]"
                )
            return (
                UnifiedEvent(
                    event_id=f"group_ban-{gid}-{ban_sub}-{target_uid or 'all'}-{int(now.timestamp())}",
                    event_type=EventType.SYSTEM,
                    platform=platform,
                    channel_id=f"group:{gid}",
                    channel_type="group",
                    timestamp=now,
                    text=text,
                    raw_meta={
                        "notice_type": "group_ban",
                        "sub_type": ban_sub,
                        "group_id": str(gid),
                        "target_user_id": target_uid,
                        "operator_id": operator_id,
                        "platform_user_id": operator_id,
                        "duration": duration,
                        "is_whole_ban": is_whole_ban,
                        "is_self_ban": is_self_ban,
                        "is_direct_to_bot": is_self_ban,
                    },
                ),
                None,
            )
        if notice_type in ("group_increase", "group_decrease"):
            gid = payload.get("group_id")
            uid = str(payload.get("user_id", "") or "")
            operator_id = str(payload.get("operator_id", "") or "")
            if not gid or not uid:
                return None, None
            short_uid = uid[-4:] if len(uid) > 6 else uid
            text = (
                f"[新成员 {short_uid} 加入了群聊]"
                if notice_type == "group_increase"
                else f"[群成员 {short_uid} 退出了群聊]"
            )
            return (
                UnifiedEvent(
                    event_id=f"{notice_type}-{gid}-{uid}-{int(now.timestamp())}",
                    event_type=EventType.SYSTEM,
                    platform=platform,
                    channel_id=f"group:{gid}",
                    channel_type="group",
                    timestamp=now,
                    text=text,
                    raw_meta={
                        "notice_type": notice_type,
                        "sub_type": sub_type,
                        "platform_user_id": uid,
                        "operator_id": operator_id,
                        "group_id": str(gid),
                        "is_direct_to_bot": False,
                    },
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
                    text="撤回了一条消息",
                    raw_meta={
                        "platform_user_id": uid,
                        "group_id": str(gid or ""),
                        "recalled_message_id": str(payload.get("message_id", "")),
                        "is_direct_to_bot": False,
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
