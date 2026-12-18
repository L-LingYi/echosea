"""Standard OneBot v11 WebSocket/RPC adapter with LRU quote cache, shadow mode, and backoff reconnect."""

import asyncio
import json
import logging
import re
import urllib.request
from collections import OrderedDict, deque
from datetime import datetime
from collections.abc import Awaitable, Callable
from typing import Any

from echosea.domain.events import QuotedContext, UnifiedEvent
from echosea.infra.adapters.onebot_parser import (
    parse_message_content,
    parse_onebot_payload,
    split_text_and_face_segments,
)
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.ports.clock import Clock
from echosea.ports.gateway import OutgoingBubble, PlatformCapabilities

logger = logging.getLogger(__name__)
_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)


class OneBotV11Adapter:
    """Base OneBot v11 GatewayPort adapter (also base class for SnowLumaAdapter)."""

    platform_name = "onebot_v11"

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
        rpc_transport: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        msg_cache_size: int = 500,
        self_id: str = "",
        alias_resolver: Callable[[], Awaitable[dict[str, set[str]]]] | None = None,
    ) -> None:
        self._http_base = http_base_url.rstrip("/")
        self._ws_url = ws_url
        self._token = access_token
        self._http_token = http_access_token or access_token
        self._clock = clock
        self._guard = guard
        self.shadow_mode = shadow_mode
        self._rpc_override = rpc_transport
        self._msg_cache_size = msg_cache_size
        self._msg_cache: OrderedDict[str, QuotedContext] = OrderedDict()
        self._self_id: str = str(self_id or "").strip()
        self._alias_resolver = alias_resolver
        # group_id -> (fetched_at, list of {user_id, card, nickname})
        self._group_member_cache: dict[str, tuple[datetime, list[dict[str, str]]]] = {}
        self._group_member_ttl_seconds: float = 1800.0
        self.ws_connected: bool = False
        self._ws_has_connected_once: bool = False
        self.ws_reconnect_count: int = 0
        self._ws_reconnect_timestamps: deque[datetime] = deque(maxlen=20)
        self._capabilities = PlatformCapabilities(
            can_quote=True,
            can_recall_own=True,
            can_send_sticker=True,
            can_steal_sticker=True,
            can_send_voice=True,
            can_friend_manage=True,
        )

    @property
    def capabilities(self) -> PlatformCapabilities:
        return self._capabilities

    # --- Low-level RPC Transport ---
    async def call_rpc(
        self, action: str, params: dict[str, Any], *, timeout: float = 8.0
    ) -> Any:
        if self._rpc_override is not None:
            return await asyncio.wait_for(self._rpc_override(action, params), timeout=timeout)
        return await asyncio.wait_for(
            asyncio.to_thread(self._http_post_rpc, action, params, timeout),
            timeout=timeout + 1.0,
        )

    def _http_post_rpc(self, action: str, params: dict[str, Any], timeout: float) -> Any:
        headers = {"Content-Type": "application/json", "User-Agent": _UA}
        if self._http_token:
            headers["Authorization"] = f"Bearer {self._http_token}"
        req = urllib.request.Request(
            f"{self._http_base}/{action}",
            data=json.dumps(params).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if body.get("status") == "failed":
            raise RuntimeError(f"OneBot RPC {action} failed: {body}")
        data = body.get("data")
        return data if data is not None else {}

    # --- Channel Display Name Lookups (Display Layer Only) ---
    async def get_group_list(self, *, timeout: float = 4.0) -> dict[str, str]:
        try:
            data = await self.call_rpc("get_group_list", {}, timeout=timeout)
        except Exception as exc:
            logger.debug("OneBot get_group_list failed: %s", exc)
            return {}
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            data = data["data"]
        if not isinstance(data, list):
            return {}
        result: dict[str, str] = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            gid = str(item.get("group_id") or "").strip()
            name = str(item.get("group_name") or "").strip()
            if gid and name:
                result[gid] = name
        return result

    async def get_group_info(self, group_id: str, *, timeout: float = 3.0) -> str:
        try:
            data = await self.call_rpc(
                "get_group_info",
                {"group_id": int(group_id) if group_id.isdigit() else group_id},
                timeout=timeout,
            )
        except Exception as exc:
            logger.debug("OneBot get_group_info(%s) failed: %s", group_id, exc)
            return ""
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return str(data.get("group_name") or "").strip()
        return ""

    async def get_stranger_info(self, user_id: str, *, timeout: float = 3.0) -> str:
        try:
            data = await self.call_rpc(
                "get_stranger_info",
                {"user_id": int(user_id) if user_id.isdigit() else user_id},
                timeout=timeout,
            )
        except Exception as exc:
            logger.debug("OneBot get_stranger_info(%s) failed: %s", user_id, exc)
            return ""
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return str(data.get("nickname") or data.get("nick") or "").strip()
        return ""

    def set_alias_resolver(
        self, resolver: Callable[[], Awaitable[dict[str, set[str]]]] | None
    ) -> None:
        self._alias_resolver = resolver

    def invalidate_group_member_cache(self, group_id: str) -> None:
        gid = str(group_id or "").strip()
        if gid:
            self._group_member_cache.pop(gid, None)

    async def get_group_member_list(
        self,
        group_id: str,
        *,
        force_refresh: bool = False,
        timeout: float = 4.0,
    ) -> list[dict[str, str]]:
        gid = str(group_id or "").strip()
        if not gid:
            return []
        now = self._clock.now()
        cached = self._group_member_cache.get(gid)
        if (
            not force_refresh
            and cached is not None
            and (now - cached[0]).total_seconds() < self._group_member_ttl_seconds
        ):
            return cached[1]
        try:
            data = await self.call_rpc(
                "get_group_member_list",
                {"group_id": int(gid) if gid.isdigit() else gid},
                timeout=timeout,
            )
        except Exception as exc:
            logger.debug("OneBot get_group_member_list(%s) failed: %s", gid, exc)
            return cached[1] if cached is not None else []
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            data = data["data"]
        if not isinstance(data, list):
            return cached[1] if cached is not None else []
        members: list[dict[str, str]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            uid = str(item.get("user_id") or "").strip()
            if not uid:
                continue
            members.append(
                {
                    "user_id": uid,
                    "card": str(item.get("card") or "").strip(),
                    "nickname": str(item.get("nickname") or "").strip(),
                }
            )
        self._group_member_cache[gid] = (now, members)
        return members

    async def _collect_forward_entries(
        self,
        forward_id: str,
        *,
        self_id: str,
        depth: int,
        entries: list[str],
        max_depth: int = 2,
        max_items: int = 15,
    ) -> None:
        if depth >= max_depth or len(entries) >= max_items:
            return
        try:
            data = await self.call_rpc("get_forward_msg", {"id": forward_id}, timeout=3.5)
        except Exception:
            try:
                data = await self.call_rpc(
                    "get_forward_msg", {"message_id": forward_id}, timeout=3.5
                )
            except Exception as exc:
                logger.debug("OneBot get_forward_msg(%s) failed: %s", forward_id, exc)
                return
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        messages = data.get("messages") if isinstance(data, dict) else None
        if not isinstance(messages, list):
            return
        for node in messages:
            if len(entries) >= max_items:
                break
            if not isinstance(node, dict):
                continue
            node_data = node.get("data") if isinstance(node.get("data"), dict) else node
            sender_info = node_data.get("sender") if isinstance(node_data.get("sender"), dict) else {}
            sender_name = str(
                sender_info.get("card")
                or sender_info.get("nickname")
                or node_data.get("nickname")
                or node_data.get("name")
                or sender_info.get("user_id")
                or node_data.get("user_id")
                or "群友"
            ).strip()
            raw_content = (
                node_data.get("content")
                if "content" in node_data
                else node_data.get("message", "")
            )
            parsed = parse_message_content(raw_content, self_id=self_id)
            text_part = parsed.text.strip()
            if not text_part and parsed.attachments:
                att_types = [str(a.get("type", "")) for a in parsed.attachments]
                text_part = "[图片]" if "image" in att_types or "mface" in att_types else "[附件]"
            if text_part:
                entries.append(f"{sender_name}: {text_part}")
            for nested_fid in parsed.forward_ids:
                if len(entries) >= max_items:
                    break
                if depth + 1 < max_depth:
                    await self._collect_forward_entries(
                        nested_fid,
                        self_id=self_id,
                        depth=depth + 1,
                        entries=entries,
                        max_depth=max_depth,
                        max_items=max_items,
                    )
                else:
                    entries.append(f"{sender_name}: [嵌套合并聊天记录]")

    async def _expand_forward_msg(
        self, forward_id: str, *, self_id: str, max_chars: int = 1200
    ) -> str:
        entries: list[str] = []
        await self._collect_forward_entries(
            forward_id, self_id=self_id, depth=0, entries=entries
        )
        if not entries:
            return "[分享了一段合并聊天记录]"
        body = " | ".join(entries)
        prefix = "[合并转发聊天记录："
        suffix = "]"
        budget = max(40, max_chars - len(prefix) - len(suffix))
        if len(body) > budget:
            body = body[: budget - 1].rstrip(" |") + "…"
        return f"{prefix}{body}{suffix}"

    async def _build_group_text_segments(
        self,
        group_id: str,
        text: str,
        *,
        exclude_user_id: str = "",
    ) -> list[dict[str, Any]]:
        """Upgrade unique @alias mentions in group text into native OneBot `at` segments."""
        if "@" not in text:
            return [{"type": "text", "data": {"text": text}}]

        excluded: set[str] = set()
        if self._self_id:
            excluded.add(self._self_id)
        if exclude_user_id:
            excluded.add(exclude_user_id)

        # 1. Profiled identities (higher priority)
        profile_map: dict[str, set[str]] = {}
        if self._alias_resolver is not None:
            try:
                raw_map = await self._alias_resolver()
                for alias, uids in raw_map.items():
                    key = str(alias or "").strip().lower()
                    valid = {u for u in uids if u and u.isdigit() and u not in excluded}
                    if key and valid:
                        profile_map.setdefault(key, set()).update(valid)
            except Exception as exc:
                logger.debug("alias_resolver failed: %s", exc)

        # 2. Group member cache (card / nickname)
        member_map: dict[str, set[str]] = {}
        group_uids: set[str] = set()
        members = await self.get_group_member_list(group_id)
        for m in members:
            uid = m.get("user_id", "")
            if not uid or not uid.isdigit() or uid in excluded:
                continue
            group_uids.add(uid)
            for field_name in ("card", "nickname"):
                label = str(m.get(field_name) or "").strip().lower()
                if label:
                    member_map.setdefault(label, set()).add(uid)

        # Combine candidate keys sorted longest-first to avoid partial prefix matching
        all_keys = sorted(
            set(profile_map.keys()) | set(member_map.keys()),
            key=len,
            reverse=True,
        )
        if not all_keys:
            return [{"type": "text", "data": {"text": text}}]

        def _resolve_unique_uid(alias_lower: str) -> str | None:
            # Prefer profiled identities first
            p_uids = profile_map.get(alias_lower)
            if p_uids:
                if group_uids:
                    in_group = p_uids & group_uids
                    if len(in_group) == 1:
                        return next(iter(in_group))
                    if len(in_group) > 1:
                        return None
                if len(p_uids) == 1:
                    return next(iter(p_uids))
                return None
            m_uids = member_map.get(alias_lower)
            if m_uids and len(m_uids) == 1:
                return next(iter(m_uids))
            return None

        segments: list[dict[str, Any]] = []
        buf: list[str] = []
        i = 0
        n = len(text)
        while i < n:
            if text[i] == "@":
                rest_lower = text[i + 1 :].lower()
                matched_key = None
                for key in all_keys:
                    if rest_lower.startswith(key):
                        matched_key = key
                        break
                if matched_key is not None:
                    uid = _resolve_unique_uid(matched_key)
                    if uid is not None:
                        if buf:
                            segments.append({"type": "text", "data": {"text": "".join(buf)}})
                            buf = []
                        segments.append({"type": "at", "data": {"qq": uid}})
                        i += 1 + len(matched_key)
                        # Ensure a space follows `at` if next char is not whitespace
                        if i < n and not text[i].isspace():
                            buf.append(" ")
                        continue
            buf.append(text[i])
            i += 1

        if buf:
            segments.append({"type": "text", "data": {"text": "".join(buf)}})
        return segments or [{"type": "text", "data": {"text": text}}]

    # --- Inbound Handling + Quote Cache / get_msg Fallback ---
    @staticmethod
    def _describe_attachments_for_cache(
        attachments: list[dict[str, Any]], vision_desc: str = ""
    ) -> str:
        if vision_desc.strip():
            return f"[图片画面：{vision_desc.strip()}]"
        parts: list[str] = []
        for att in attachments or []:
            atype = str(att.get("type") or "").strip().lower()
            if atype == "mface":
                summary = str(att.get("summary") or "").strip().strip("[]【】")
                parts.append(f"[表情包：{summary}]" if summary else "[表情包]")
            elif atype == "image":
                parts.append("[图片]")
            elif atype == "record":
                parts.append("[语音消息]")
        return " ".join(parts).strip()

    def update_cached_message_text(self, event_id: str, new_text: str) -> None:
        eid = str(event_id or "").strip()
        txt = str(new_text or "").strip()
        if not eid or not txt:
            return
        existing = self._msg_cache.get(eid)
        if existing is not None:
            self._msg_cache[eid] = QuotedContext(
                message_id=eid, sender_label=existing.sender_label, text=txt
            )

    def _cache_message(self, event: UnifiedEvent) -> None:
        if not event.event_id or event.event_type.value == "recall":
            return
        vision_desc = str((event.raw_meta or {}).get("vision_desc") or "").strip()
        att_desc = self._describe_attachments_for_cache(event.attachments, vision_desc=vision_desc)
        summary = " ".join(p for p in [event.text.strip(), att_desc] if p).strip()
        if not summary:
            return
        label = str(event.raw_meta.get("display_name") or event.raw_meta.get("platform_user_id", ""))
        self._msg_cache[event.event_id] = QuotedContext(
            message_id=event.event_id, sender_label=label, text=summary
        )
        self._msg_cache.move_to_end(event.event_id)
        while len(self._msg_cache) > self._msg_cache_size:
            self._msg_cache.popitem(last=False)

    async def get_record_url(self, file_id: str, out_format: str = "mp3") -> str:
        fid = str(file_id or "").strip()
        if not fid:
            return ""
        try:
            data = await self.call_rpc(
                "get_record", {"file": fid, "out_format": out_format}, timeout=4.0
            )
        except Exception as exc:
            logger.debug("OneBot get_record(%s) failed: %s", fid[:40], exc)
            return ""
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return str(data.get("url") or data.get("file") or "").strip()
        return ""

    async def _resolve_quote(self, reply_msg_id: str, self_id: str) -> QuotedContext | None:
        cached = self._msg_cache.get(reply_msg_id)
        if cached is not None:
            return cached
        try:
            data = await self.call_rpc("get_msg", {"message_id": int(reply_msg_id)}, timeout=2.5)
        except Exception:
            try:
                data = await self.call_rpc("get_msg", {"message_id": reply_msg_id}, timeout=2.5)
            except Exception:
                return None
        sender = data.get("sender") or {}
        label = str(sender.get("card") or sender.get("nickname") or sender.get("user_id", ""))
        raw_msg = data.get("message") if "message" in data else data.get("raw_message", "")
        parsed = parse_message_content(raw_msg, self_id=self_id)
        parts: list[str] = []
        if parsed.text.strip():
            parts.append(parsed.text.strip())
        if parsed.forward_ids:
            for fid in parsed.forward_ids[:1]:
                parts.append(await self._expand_forward_msg(fid, self_id=self_id))
        att_desc = self._describe_attachments_for_cache(parsed.attachments)
        if att_desc:
            parts.append(att_desc)
        resolved_text = " ".join(p for p in parts if p).strip()
        if not resolved_text:
            return None
        q = QuotedContext(message_id=reply_msg_id, sender_label=label, text=resolved_text)
        self._msg_cache[reply_msg_id] = q
        return q

    async def handle_raw_payload(self, payload: dict[str, Any]) -> UnifiedEvent | None:
        raw_self_id = str(payload.get("self_id", "") or "").strip()
        if raw_self_id and not self._self_id:
            self._self_id = raw_self_id
        event, reply_id = parse_onebot_payload(
            payload, platform=self.platform_name, now=self._clock.now()
        )
        if event is None:
            return None
        forward_ids = list((event.raw_meta or {}).get("forward_ids") or [])
        if forward_ids:
            expanded_parts: list[str] = []
            for fid in forward_ids[:2]:
                expanded_parts.append(
                    await self._expand_forward_msg(fid, self_id=raw_self_id or self._self_id)
                )
            joined = " ".join(p for p in [event.text.strip(), *expanded_parts] if p).strip()
            event = event.model_copy(update={"text": joined})
        if reply_id:
            quote = await self._resolve_quote(reply_id, raw_self_id or self._self_id)
            if quote is not None:
                event = event.model_copy(update={"quoted": quote})
        meta = event.raw_meta or {}
        notice_type = str(meta.get("notice_type") or "")
        gid = str(meta.get("group_id") or "").strip()
        if notice_type in ("group_increase", "group_decrease") and gid:
            uid = str(meta.get("platform_user_id") or "").strip()
            cached = self._group_member_cache.get(gid)
            display_label = ""
            if cached is not None and uid:
                for m in cached[1]:
                    if m.get("user_id") == uid:
                        display_label = str(m.get("card") or m.get("nickname") or "").strip()
                        break
            if display_label:
                new_text = (
                    f"[新成员 {display_label} 加入了群聊]"
                    if notice_type == "group_increase"
                    else f"[群成员 {display_label} 退出了群聊]"
                )
                event = event.model_copy(
                    update={"text": new_text, "raw_meta": {**meta, "display_name": display_label}}
                )
            self.invalidate_group_member_cache(gid)
        elif event.event_type.value == "recall":
            recalled_id = str(meta.get("recalled_message_id") or "").strip()
            cached_recalled = self._msg_cache.get(recalled_id) if recalled_id else None
            if cached_recalled is not None and cached_recalled.text.strip():
                orig = cached_recalled.text.strip()[:120]
                event = event.model_copy(
                    update={
                        "text": f"撤回了一条消息（撤回前发的是：{orig}）",
                        "raw_meta": {**meta, "recalled_text": orig},
                    }
                )
            else:
                event = event.model_copy(update={"text": "撤回了一条消息"})
        elif (
            event.event_type.value == "poke"
            and meta.get("target_is_bot") is False
            and gid
        ):
            target_uid = str(meta.get("target_user_id") or "").strip()
            if target_uid:
                target_label = ""
                members = await self.get_group_member_list(gid)
                for m in members:
                    if m.get("user_id") == target_uid:
                        target_label = str(m.get("card") or m.get("nickname") or "").strip()
                        break
                if target_label:
                    event = event.model_copy(
                        update={
                            "text": f"戳了戳 {target_label}",
                            "raw_meta": {**meta, "target_display_name": target_label},
                        }
                    )
        self._cache_message(event)
        return event

    # --- Outbound GatewayPort Methods (Physically Gated by shadow_mode) ---
    @staticmethod
    def _parse_channel(channel_id: str) -> tuple[str, str]:
        if ":" in channel_id:
            kind, raw_id = channel_id.split(":", 1)
            return kind, raw_id
        return "group", channel_id

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        if self.shadow_mode:
            logger.info("[SHADOW] send_bubble(%s): %s", bubble.channel_id, bubble.text)
            return "shadow-blocked"

        kind, target = self._parse_channel(bubble.channel_id)
        segments: list[dict[str, Any]] = []
        reply_id = str(bubble.reply_to_event_id or "").strip()
        if reply_id and self._capabilities.can_quote and re.fullmatch(r"-?[1-9]\d*", reply_id):
            segments.append({"type": "reply", "data": {"id": reply_id}})
        mention_uid = str(getattr(bubble, "mention_user_id", "") or "").strip()
        if mention_uid and kind == "group" and mention_uid.isdigit() and mention_uid != self._self_id:
            segments.append({"type": "at", "data": {"qq": mention_uid}})
            raw_body_segs = await self._build_group_text_segments(
                target, f" {bubble.text}", exclude_user_id=mention_uid
            )
        elif kind == "group":
            raw_body_segs = await self._build_group_text_segments(target, bubble.text)
        else:
            raw_body_segs = [{"type": "text", "data": {"text": bubble.text}}]

        for seg in raw_body_segs:
            if seg.get("type") == "text":
                txt = str((seg.get("data") or {}).get("text", ""))
                segments.extend(split_text_and_face_segments(txt))
            else:
                segments.append(seg)

        action = "send_private_msg" if kind == "dm" else "send_group_msg"
        key = "user_id" if kind == "dm" else "group_id"
        data = await self.call_rpc(action, {key: int(target) if target.isdigit() else target, "message": segments})
        return str(data.get("message_id", ""))

    async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> bool:
        return False  # Implemented in SnowLumaAdapter subclass

    async def send_sticker(self, channel_id: str, sticker_path: str) -> str:
        if self.shadow_mode:
            logger.info("[SHADOW] send_sticker(%s): %s", channel_id, sticker_path)
            return "shadow-blocked"
        import base64
        from pathlib import Path

        path = Path(str(sticker_path or "").strip())
        if not str(sticker_path or "").strip() or not path.is_file():
            logger.warning("send_sticker skipped: missing sticker file %s", sticker_path)
            return ""
        try:
            raw_bytes = path.read_bytes()
        except OSError as exc:
            logger.warning("send_sticker skipped: unreadable sticker file %s (%s)", sticker_path, exc)
            return ""
        if not raw_bytes:
            logger.warning("send_sticker skipped: empty sticker file %s", sticker_path)
            return ""
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        kind, target = self._parse_channel(channel_id)
        action = "send_private_msg" if kind == "dm" else "send_group_msg"
        key = "user_id" if kind == "dm" else "group_id"
        seg = [{"type": "image", "data": {"file": f"base64://{b64}", "sub_type": 1, "summary": "[动画表情]"}}]
        data = await self.call_rpc(action, {key: int(target) if target.isdigit() else target, "message": seg})
        return str(data.get("message_id", ""))

    async def send_image_bytes(
        self, channel_id: str, image_bytes: bytes, *, sub_type: int = 0
    ) -> str:
        """Send raw image bytes as a standard OneBot image segment (sub_type=0 for web images)."""
        if self.shadow_mode:
            logger.info("[SHADOW] send_image_bytes(%s): %d bytes", channel_id, len(image_bytes))
            return "shadow-blocked"
        if not image_bytes:
            return ""
        import base64

        b64 = base64.b64encode(image_bytes).decode("ascii")
        kind, target = self._parse_channel(channel_id)
        action = "send_private_msg" if kind == "dm" else "send_group_msg"
        key = "user_id" if kind == "dm" else "group_id"
        seg = [{"type": "image", "data": {"file": f"base64://{b64}", "sub_type": int(sub_type)}}]
        data = await self.call_rpc(action, {key: int(target) if target.isdigit() else target, "message": seg})
        return str(data.get("message_id", ""))

    async def send_poke(self, channel_id: str, target_user_id: str) -> None:
        return None  # Implemented in SnowLumaAdapter subclass

    async def recall_message(self, message_id: str) -> bool:
        if self.shadow_mode or not self._capabilities.can_recall_own:
            return False
        if not await self._guard.acquire("recall_own", target=message_id):
            return False
        try:
            await self.call_rpc("delete_msg", {"message_id": int(message_id)})
            return True
        except Exception as exc:
            logger.warning("recall_message failed: %s", exc)
            return False

    async def send_voice(self, channel_id: str, audio_bytes: bytes) -> str:
        if self.shadow_mode or not audio_bytes:
            return "shadow-blocked" if self.shadow_mode else ""
        import base64

        kind, target = self._parse_channel(channel_id)
        action = "send_private_msg" if kind == "dm" else "send_group_msg"
        key = "user_id" if kind == "dm" else "group_id"
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        seg = [{"type": "record", "data": {"file": f"base64://{b64}"}}]
        data = await self.call_rpc(action, {key: int(target) if target.isdigit() else target, "message": seg})
        return str(data.get("message_id", ""))

    async def handle_friend_request(self, flag: str, *, approve: bool, remark: str = "") -> bool:
        if self.shadow_mode or not self._capabilities.can_friend_manage:
            return False
        if not await self._guard.acquire("friend_manage", target=flag):
            return False
        try:
            await self.call_rpc(
                "set_friend_add_request", {"flag": flag, "approve": approve, "remark": remark}
            )
            return True
        except Exception as exc:
            logger.warning("handle_friend_request failed: %s", exc)
            return False


    def recent_reconnects(
        self, now: datetime, window_seconds: float = 600.0
    ) -> tuple[int, float | None]:
        """Return (count_in_window, age_seconds_of_most_recent) for system_sense."""
        recent = [
            ts
            for ts in self._ws_reconnect_timestamps
            if 0.0 <= (now - ts).total_seconds() <= window_seconds
        ]
        if not recent:
            return 0, None
        latest_age = max(0.0, (now - recent[-1]).total_seconds())
        return len(recent), latest_age

    # --- Non-blocking WS Loop with Exponential Backoff ---
    async def listen_ws(
        self,
        on_event: Callable[[UnifiedEvent], Awaitable[None]],
        *,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """Connect to OneBot WS with exponential backoff and non-blocking event dispatch."""
        import websockets

        backoff = 1.0
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        while stop_event is None or not stop_event.is_set():
            try:
                async with websockets.connect(self._ws_url, additional_headers=headers) as ws:
                    if self._ws_has_connected_once:
                        self.ws_reconnect_count += 1
                        self._ws_reconnect_timestamps.append(self._clock.now())
                    self._ws_has_connected_once = True
                    self.ws_connected = True
                    logger.info("Connected to %s WS: %s", self.platform_name, self._ws_url)
                    backoff = 1.0
                    async for raw in ws:
                        try:
                            payload = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        asyncio.create_task(self._dispatch_nonblocking(payload, on_event))
            except Exception as exc:
                self.ws_connected = False
                logger.warning("%s WS disconnected (%s); retrying in %.1fs", self.platform_name, exc, backoff)
                await asyncio.sleep(backoff)
                backoff = min(60.0, backoff * 2.0)

    async def _dispatch_nonblocking(
        self,
        payload: dict[str, Any],
        on_event: Callable[[UnifiedEvent], Awaitable[None]],
    ) -> None:
        try:
            event = await self.handle_raw_payload(payload)
            if event is not None:
                await on_event(event)
        except Exception as exc:
            logger.exception("Error dispatching %s event: %s", self.platform_name, exc)
