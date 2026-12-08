"""SnowLuma OneBot v11 Gateway Adapter.

Supports:
- Reverse WebSocket (`/ws/onebot/v11`) where SnowLuma connects to Companion System.
- Forward WebSocket client where Companion System connects to SnowLuma (`ws://snowluma:3001/`).
- HTTP API fallback (`http://snowluma:3000/send_group_msg`, etc.).
- Message normalization (array segments & CQ codes), reply quote auto-expansion,
  group/friend recall interception, and Outbox delivery auditing.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
from fastapi import WebSocket
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_control import check_outbound_access, get_access_control
from app.models.db import ChatMessage, OutboxDelivery
from app.models.schemas import MessageEnvelope

logger = logging.getLogger(__name__)

CQ_AT_RE = re.compile(r"\[CQ:at,qq=(\d+|all)[^\]]*\]")
CQ_REPLY_RE = re.compile(r"\[CQ:reply,id=(-?\d+)[^\]]*\]")
CQ_IMAGE_RE = re.compile(r"\[CQ:image,[^\]]*url=([^,\]]+)[^\]]*\]")
CQ_ANY_RE = re.compile(r"\[CQ:[^\]]+\]")


class SnowLumaAdapter:
    """Decoupled OneBot v11 protocol adapter tailored for SnowLuma gateway."""

    def __init__(
        self,
        ws_url: str = "ws://snowluma:3001/",
        http_url: str = "http://snowluma:3000",
        access_token: str = "",
        bot_qq: int = 0,
        http_access_token: str = "",
        admin_qq: int = 0,
    ) -> None:
        self.ws_url = ws_url
        self.http_url = http_url.rstrip("/")
        self.access_token = access_token
        self.http_access_token = http_access_token
        self.bot_qq = bot_qq
        self.admin_qq = int(admin_qq or 0)

        self._reverse_ws: WebSocket | None = None
        self._forward_ws: Any = None
        self._connected_since: datetime | None = None
        self._last_heartbeat: datetime | None = None
        self._pending_echoes: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.sent_log: deque[dict[str, Any]] = deque(maxlen=200)
        self._dispatch_tasks: set[asyncio.Task[Any]] = set()
        self.capabilities: dict[str, bool] = {
            "send_group_msg": True,
            "send_private_msg": True,
            "group_poke": True,
            "friend_poke": True,
            "send_poke": True,
            "set_msg_emoji_like": True,
            "set_friend_add_request": True,
            "set_group_add_request": True,
            "get_group_member_list": True,
        }
        self.capabilities_probed: bool = False
        self.capability_details: dict[str, Any] = {}

    @property
    def is_connected(self) -> bool:
        return self._reverse_ws is not None or self._forward_ws is not None

    def status_snapshot(self) -> dict[str, Any]:
        return {
            "gateway": "SnowLuma (OneBot v11)",
            "connected": self.is_connected,
            "mode": "reverse_ws" if self._reverse_ws else ("forward_ws" if self._forward_ws else "disconnected"),
            "bot_qq": self.bot_qq,
            "connected_since": self._connected_since.isoformat() if self._connected_since else None,
            "last_heartbeat": self._last_heartbeat.isoformat() if self._last_heartbeat else None,
            "capabilities_probed": self.capabilities_probed,
            "capabilities": dict(self.capabilities),
            "capability_details": dict(self.capability_details),
        }

    def attach_reverse_ws(self, ws: WebSocket) -> None:
        self._reverse_ws = ws
        self._connected_since = datetime.now(timezone.utc)
        self._last_heartbeat = self._connected_since

    def detach_reverse_ws(self) -> None:
        self._reverse_ws = None

    def record_heartbeat(self) -> None:
        self._last_heartbeat = datetime.now(timezone.utc)

    def resolve_echo(self, data: dict[str, Any]) -> bool:
        echo = data.get("echo")
        if echo and echo in self._pending_echoes:
            fut = self._pending_echoes.pop(echo)
            if not fut.done():
                fut.set_result(data)
            return True
        return False

    async def _send_http(self, action: str, params: dict[str, Any]) -> str:
        headers = {"Authorization": f"Bearer {self.http_access_token or self.access_token}"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(f"{self.http_url}/{action}", headers=headers, json=params)
            response.raise_for_status()
            result = response.json()
        msg_id = (result.get("data") or {}).get("message_id")
        if result.get("retcode") != 0 or msg_id is None:
            raise RuntimeError(f"SnowLuma rejected {action}: retcode={result.get('retcode')}")
        msg_id_str = str(msg_id)
        logger.info("SnowLuma accepted %s: message_id=%s", action, msg_id_str)
        return msg_id_str

    async def _send_ws_and_wait(self, ws_sender: Callable[[str], Awaitable[Any]], frame: str, echo: str) -> tuple[str, str | None]:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_echoes[echo] = fut
        try:
            await ws_sender(frame)
            try:
                ack = await asyncio.wait_for(fut, timeout=1.5)
                msg_id = (ack.get("data") or {}).get("message_id")
                if ack.get("retcode") == 0 and msg_id is not None:
                    return "accepted", str(msg_id)
                return "submitted", (str(msg_id) if msg_id is not None else None)
            except asyncio.TimeoutError:
                return "submitted", None
        finally:
            self._pending_echoes.pop(echo, None)

    async def _call_action_raw(self, action: str, params: dict[str, Any], timeout: float = 4.0) -> dict[str, Any] | None:
        """Invoke any OneBot v11 action over HTTP or active WS and return the full response envelope."""
        if self.http_url and self.http_access_token:
            headers = {"Authorization": f"Bearer {self.http_access_token or self.access_token}"}
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(f"{self.http_url}/{action}", headers=headers, json=params)
                    resp.raise_for_status()
                    res = resp.json()
                    if isinstance(res, dict):
                        return res
            except Exception as exc:
                logger.debug("OneBot HTTP raw action %s failed: %s", action, exc)

        ws_sender = None
        if self._reverse_ws is not None:
            ws_sender = self._reverse_ws.send_text
        elif self._forward_ws is not None:
            ws_sender = self._forward_ws.send
        if ws_sender is not None:
            echo = f"act_{uuid.uuid4().hex[:12]}"
            frame = json.dumps({"action": action, "params": params, "echo": echo}, ensure_ascii=False)
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_echoes[echo] = fut
            try:
                await ws_sender(frame)
                ack = await asyncio.wait_for(fut, timeout=timeout)
                if isinstance(ack, dict):
                    return ack
            except Exception as exc:
                logger.debug("OneBot WS raw action %s failed: %s", action, exc)
            finally:
                self._pending_echoes.pop(echo, None)

        if self.http_url.startswith(("http://", "https://")) and not self.http_access_token:
            headers = {"Authorization": f"Bearer {self.access_token}"} if self.access_token else {}
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(f"{self.http_url}/{action}", headers=headers, json=params)
                    resp.raise_for_status()
                    res = resp.json()
                    if isinstance(res, dict):
                        return res
            except Exception as exc:
                logger.debug("OneBot HTTP fallback action %s failed: %s", action, exc)
        return None

    async def probe_capabilities(self) -> dict[str, bool]:
        """CapabilityProbe: detect supported OneBot v11 & extension actions on startup/connect."""
        ver = await self._call_action_raw("get_version_info", {}, timeout=3.0)
        if isinstance(ver, dict) and ver.get("retcode") == 0 and isinstance(ver.get("data"), dict):
            vdata = dict(ver["data"])
            self.capability_details["version"] = vdata
            app_name = str(vdata.get("app_name") or "").lower()
            unsupported = vdata.get("unsupported_actions")
            if isinstance(unsupported, list):
                for act in unsupported:
                    key = str(act or "").strip()
                    if key:
                        self.capabilities[key] = False
            elif app_name and not any(k in app_name for k in ("napcat", "lagrange", "llonebot", "snowluma")):
                # Unknown minimal OneBot implementation: verify extensions conservatively
                self.capabilities.setdefault("set_msg_emoji_like", False)

        # Optional capability endpoint some gateways expose
        login_info = await self._call_action_raw("get_login_info", {}, timeout=3.0)
        if isinstance(login_info, dict) and login_info.get("retcode") == 0 and isinstance(login_info.get("data"), dict):
            uid = int(login_info["data"].get("user_id") or 0)
            if uid > 0 and not self.bot_qq:
                self.bot_qq = uid
            self.capability_details["login_info"] = login_info["data"]

        self.capabilities_probed = True
        return dict(self.capabilities)

    @staticmethod
    def _is_unsupported_ret(res: dict[str, Any] | None) -> bool:
        if not isinstance(res, dict):
            return False
        retcode = res.get("retcode")
        msg = str(res.get("message") or res.get("wording") or res.get("msg") or "").lower()
        return retcode in (1404, 404, -1) or any(tok in msg for tok in ("unsupported", "not found", "不支持", "未知action"))

    async def _check_outbound_access(
        self,
        session: AsyncSession | None,
        scene: str,
        target_id: int,
        *,
        bypass_acl: bool = False,
    ) -> tuple[bool, str]:
        """Unified outbound access_control defense-in-depth before any OneBot send."""
        if bypass_acl or session is None or not hasattr(session, "execute"):
            return True, "bypass"
        cfg = await get_access_control(session)
        return check_outbound_access(cfg, scene=scene, target_id=int(target_id or 0), admin_qq=self.admin_qq)

    async def send_group_ping(
        self,
        session: AsyncSession,
        group_id: int,
        target_qq: int,
        text: str,
        request_id: str | None = None,
        bypass_acl: bool = False,
    ) -> OutboxDelivery:
        """Send an @target_qq group message and return persisted OutboxDelivery receipt."""
        echo = f"ping_{uuid.uuid4().hex[:12]}"
        clean_text = (text or "").strip() or "喊你一下"
        allowed, acl_reason = await self._check_outbound_access(
            session, "group", int(group_id), bypass_acl=bypass_acl
        )
        if not allowed:
            logger.warning(
                "SnowLuma outbound send_group_ping blocked by access_control: group_id=%s target_qq=%s reason=%s",
                group_id,
                target_qq,
                acl_reason,
            )
            delivery = OutboxDelivery(
                scene="group",
                target_id=int(group_id),
                payload_text=f"@{target_qq} {clean_text}",
                status="blocked",
                onebot_status="blocked",
                error_message=f"blocked_by_access_control:{acl_reason}",
                request_id=request_id,
                onebot_echo=echo,
                feedback_status="none",
            )
            session.add(delivery)
            self.sent_log.append(
                {
                    "scene": "group",
                    "target_id": int(group_id),
                    "ping_qq": int(target_qq),
                    "text": clean_text,
                    "status": "blocked",
                    "reason": acl_reason,
                    "message_id": None,
                }
            )
            await session.flush()
            return delivery

        delivery = OutboxDelivery(
            scene="group",
            target_id=int(group_id),
            payload_text=f"@{target_qq} {clean_text}",
            status="pending",
            request_id=request_id,
            onebot_echo=echo,
            feedback_status="none",
        )
        session.add(delivery)
        await session.flush()

        segments = [
            {"type": "at", "data": {"qq": str(int(target_qq))}},
            {"type": "text", "data": {"text": f" {clean_text}"}},
        ]
        try:
            delivery.onebot_status, delivery.onebot_message_id = await self._send(
                "send_group_msg", {"group_id": int(group_id), "message": segments}, echo
            )
            delivery.status = "sent"
            delivery.sent_at = datetime.now(timezone.utc)
        except Exception as exc:
            delivery.onebot_status = "failed"
            delivery.status = "failed"
            delivery.error_message = str(exc)
            logger.warning("SnowLuma send_group_ping failed: %s", exc)

        self.sent_log.append(
            {
                "scene": "group",
                "target_id": int(group_id),
                "ping_qq": int(target_qq),
                "text": clean_text,
                "status": delivery.status,
                "message_id": delivery.onebot_message_id,
            }
        )
        await session.flush()
        return delivery

    async def send_poke(self, group_id: int | None, target_qq: int) -> dict[str, Any]:
        """Execute group/private poke with OneBot v11 fallback & automatic unsupported capability disable."""
        uid = int(target_qq)
        attempts: list[tuple[str, dict[str, Any]]] = []
        if group_id:
            if self.capabilities.get("group_poke", True):
                attempts.append(("group_poke", {"group_id": int(group_id), "user_id": uid}))
            if self.capabilities.get("send_poke", True):
                attempts.append(("send_poke", {"group_id": int(group_id), "user_id": uid}))
        else:
            if self.capabilities.get("friend_poke", True):
                attempts.append(("friend_poke", {"user_id": uid}))
            if self.capabilities.get("send_poke", True):
                attempts.append(("send_poke", {"user_id": uid}))

        if not attempts:
            return {"ok": False, "unsupported": True, "error": "poke capability disabled"}

        last_err = "no_response"
        for action, params in attempts:
            res = await self._call_action_raw(action, params, timeout=4.0)
            if isinstance(res, dict) and res.get("retcode") == 0:
                self.sent_log.append({"type": "poke", "action": action, "group_id": group_id, "target_qq": uid, "status": "sent"})
                return {"ok": True, "action": action, "group_id": group_id, "target_qq": uid}
            if self._is_unsupported_ret(res):
                self.capabilities[action] = False
                last_err = str((res or {}).get("message") or (res or {}).get("wording") or f"{action} unsupported")
            elif isinstance(res, dict):
                last_err = str(res.get("message") or res.get("wording") or f"retcode={res.get('retcode')}")
        return {"ok": False, "unsupported": not any(self.capabilities.get(a, False) for a, _ in attempts), "error": last_err}

    async def set_msg_emoji_like(self, message_id: str, emoji_id: str = "128077") -> dict[str, Any]:
        """Attach an emoji reaction to a QQ message (`set_msg_emoji_like`)."""
        if not self.capabilities.get("set_msg_emoji_like", True):
            return {"ok": False, "unsupported": True, "error": "set_msg_emoji_like disabled"}
        mid: Any = int(message_id) if str(message_id).lstrip("-").isdigit() else str(message_id)
        res = await self._call_action_raw("set_msg_emoji_like", {"message_id": mid, "emoji_id": str(emoji_id)}, timeout=4.0)
        if isinstance(res, dict) and res.get("retcode") == 0:
            return {"ok": True, "message_id": str(message_id), "emoji_id": str(emoji_id)}
        if self._is_unsupported_ret(res):
            self.capabilities["set_msg_emoji_like"] = False
            return {"ok": False, "unsupported": True, "error": "unsupported"}
        return {"ok": False, "error": str((res or {}).get("message") or "set_msg_emoji_like_failed")}

    async def set_friend_add_request(self, flag: str, approve: bool, remark: str = "") -> dict[str, Any]:
        """Approve or reject an incoming OneBot v11 friend request."""
        params: dict[str, Any] = {"flag": str(flag), "approve": bool(approve)}
        if remark and approve:
            params["remark"] = remark[:32]
        res = await self._call_action_raw("set_friend_add_request", params, timeout=5.0)
        if isinstance(res, dict) and res.get("retcode") == 0:
            return {"ok": True, "flag": flag, "approve": approve}
        return {"ok": False, "error": str((res or {}).get("message") or (res or {}).get("wording") or "friend_request_failed")}

    async def set_group_add_request(self, flag: str, sub_type: str, approve: bool, reason: str = "") -> dict[str, Any]:
        """Approve or reject an incoming OneBot v11 group invite/add request."""
        params: dict[str, Any] = {"flag": str(flag), "sub_type": str(sub_type or "invite"), "approve": bool(approve)}
        if reason and not approve:
            params["reason"] = reason[:60]
        res = await self._call_action_raw("set_group_add_request", params, timeout=5.0)
        if isinstance(res, dict) and res.get("retcode") == 0:
            return {"ok": True, "flag": flag, "sub_type": sub_type, "approve": approve}
        return {"ok": False, "error": str((res or {}).get("message") or (res or {}).get("wording") or "group_request_failed")}

    async def get_group_member_list_ids(self, group_id: int) -> set[int]:
        """Best-effort fetch of live member QQ IDs for a group from OneBot."""
        data = await self._call_action_data("get_group_member_list", {"group_id": int(group_id)})
        if not isinstance(data, list):
            return set()
        out: set[int] = set()
        for item in data:
            if isinstance(item, dict) and item.get("user_id"):
                try:
                    out.add(int(item["user_id"]))
                except (TypeError, ValueError):
                    continue
        return out

    async def _call_action_data(self, action: str, params: dict[str, Any]) -> Any | None:
        """Invoke a OneBot read action (e.g. get_forward_msg, get_record) and return its `data` payload."""
        if self.http_url.startswith(("http://", "https://")):
            headers = {"Authorization": f"Bearer {self.http_access_token or self.access_token}"}
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.post(f"{self.http_url}/{action}", headers=headers, json=params)
                    resp.raise_for_status()
                    res = resp.json()
                    if isinstance(res, dict) and res.get("retcode") == 0:
                        return res.get("data")
            except Exception as exc:
                logger.debug("OneBot HTTP action %s failed: %s", action, exc)

        ws_sender = None
        if self._reverse_ws is not None:
            ws_sender = self._reverse_ws.send_text
        elif self._forward_ws is not None:
            ws_sender = self._forward_ws.send
        if ws_sender is None:
            return None

        echo = f"act_{uuid.uuid4().hex[:12]}"
        frame = json.dumps({"action": action, "params": params, "echo": echo}, ensure_ascii=False)
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_echoes[echo] = fut
        try:
            await ws_sender(frame)
            ack = await asyncio.wait_for(fut, timeout=4.0)
            if isinstance(ack, dict) and ack.get("retcode") == 0:
                return ack.get("data")
        except Exception as exc:
            logger.debug("OneBot WS action %s failed: %s", action, exc)
        finally:
            self._pending_echoes.pop(echo, None)
        return None

    async def get_forward_msg(
        self,
        forward_id: str,
        max_depth: int = 2,
        max_items: int = 8,
        _depth: int = 0,
    ) -> list[dict[str, str]]:
        """Recursively resolve OneBot merged forward nodes up to bounded depth and item count."""
        if not forward_id or _depth >= max_depth:
            return []
        data = await self._call_action_data("get_forward_msg", {"id": str(forward_id), "message_id": str(forward_id)})
        if not isinstance(data, dict):
            return []
        nodes = data.get("messages") or data.get("message") or []
        if not isinstance(nodes, list):
            return []
        results: list[dict[str, str]] = []
        for node in nodes:
            if len(results) >= max_items:
                break
            if not isinstance(node, dict):
                continue
            nd = node.get("data") if "data" in node and node.get("type") == "node" else node
            if not isinstance(nd, dict):
                continue
            sender_info = nd.get("sender") if isinstance(nd.get("sender"), dict) else {}
            sender_name = str(sender_info.get("nickname") or nd.get("name") or nd.get("nickname") or nd.get("user_id") or "群友")
            content = nd.get("content") if nd.get("content") is not None else nd.get("message")
            txt_bits: list[str] = []
            if isinstance(content, str):
                clean = CQ_ANY_RE.sub(lambda m: "[图片]" if "CQ:image" in m.group(0) else "", content).strip()
                if clean:
                    txt_bits.append(clean)
            elif isinstance(content, list):
                for seg in content:
                    if not isinstance(seg, dict):
                        continue
                    stype = seg.get("type")
                    sdata = seg.get("data") or {}
                    if stype == "text":
                        txt_bits.append(str(sdata.get("text") or ""))
                    elif stype == "image":
                        txt_bits.append("[图片]")
                    elif stype == "json":
                        card = self._parse_json_card(sdata.get("data"))
                        if card and card.get("summary"):
                            txt_bits.append(card["summary"])
                    elif stype == "forward" and sdata.get("id") and _depth + 1 < max_depth:
                        sub = await self.get_forward_msg(str(sdata["id"]), max_depth=max_depth, max_items=max(2, max_items - len(results)), _depth=_depth + 1)
                        for s_item in sub:
                            if len(results) < max_items:
                                results.append(s_item)
            joined = "".join(txt_bits).strip()
            if joined:
                results.append({"sender": sender_name[:30], "text": joined[:140]})
        return results[:max_items]

    async def get_record_url(self, file_ref: str) -> str | None:
        if not file_ref:
            return None
        data = await self._call_action_data("get_record", {"file": str(file_ref), "out_format": "mp3"})
        if isinstance(data, dict):
            url = str(data.get("url") or "").strip()
            return url or None
        return None

    @staticmethod
    def _parse_json_card(raw_json_str: Any) -> dict[str, Any] | None:
        """Decode QQ [CQ:json] / mini-program / link card payload into a concise summary dict."""
        if not raw_json_str:
            return None
        obj: Any = raw_json_str
        if isinstance(raw_json_str, str):
            try:
                obj = json.loads(raw_json_str)
                if isinstance(obj, str):
                    obj = json.loads(obj)
            except Exception:
                return None
        if not isinstance(obj, dict):
            return None
        prompt_txt = str(obj.get("prompt") or "").strip()
        title = ""
        desc = ""
        url = ""
        meta = obj.get("meta")
        if isinstance(meta, dict):
            for val in meta.values():
                if isinstance(val, dict):
                    title = title or str(val.get("title") or "").strip()
                    desc = desc or str(val.get("desc") or "").strip()
                    url = url or str(val.get("jumpUrl") or val.get("qqdocurl") or val.get("url") or "").strip()
        label = title or prompt_txt
        if not label and not desc:
            return None
        summary_body = f"{label} - {desc}".strip(" -") if (desc and desc != label) else label
        return {
            "type": "json_card",
            "title": label[:120],
            "desc": desc[:160],
            "url": url[:300],
            "summary": f"[分享卡片: {summary_body[:140]}]",
        }

    async def _send(self, action: str, params: dict[str, Any], echo: str) -> tuple[str, str | None]:
        frame = json.dumps({"action": action, "params": params, "echo": echo}, ensure_ascii=False)
        if self.http_url and self.http_access_token:
            msg_id = await self._send_http(action, params)
            return "accepted", msg_id
        if self._reverse_ws is not None:
            return await self._send_ws_and_wait(self._reverse_ws.send_text, frame, echo)
        if self._forward_ws is not None:
            return await self._send_ws_and_wait(self._forward_ws.send, frame, echo)
        if self.http_url.startswith(("http://", "https://")):
            msg_id = await self._send_http(action, params)
            return "accepted", msg_id
        return "unverified", None

    async def normalize_event(
        self,
        raw_event: dict[str, Any],
        session: AsyncSession | None = None,
    ) -> MessageEnvelope | None:
        """Convert SnowLuma OneBot v11 message event into canonical MessageEnvelope."""
        if raw_event.get("post_type") != "message":
            return None

        msg_type = raw_event.get("message_type")
        if msg_type not in ("group", "private"):
            return None

        self_qq = int(raw_event.get("self_id") or self.bot_qq or 0)
        if self_qq and not self.bot_qq:
            self.bot_qq = self_qq

        sender = raw_event.get("sender") or {}
        sender_qq = int(raw_event.get("user_id") or sender.get("user_id") or 0)
        if sender_qq == self_qq and self_qq > 0:
            return None  # Ignore self-echo messages

        message_id = str(raw_event.get("message_id") or uuid.uuid4().hex[:12])
        group_id = int(raw_event["group_id"]) if msg_type == "group" and raw_event.get("group_id") else None

        mentioned_qqs: list[int] = []
        mentions_all = False
        reply_to_msg_id: str | None = None
        media_meta: list[dict[str, Any]] = []
        text_parts: list[str] = []

        message_field = raw_event.get("message")
        if isinstance(message_field, list):
            for seg in message_field:
                seg_type = seg.get("type")
                seg_data = seg.get("data") or {}
                if seg_type == "text":
                    text_parts.append(str(seg_data.get("text", "")))
                elif seg_type == "at":
                    qq_val = str(seg_data.get("qq", ""))
                    if qq_val == "all":
                        mentions_all = True
                    elif qq_val.isdigit():
                        mentioned_qqs.append(int(qq_val))
                elif seg_type == "reply":
                    if seg_data.get("id") is not None:
                        reply_to_msg_id = str(seg_data["id"])
                elif seg_type in ("image", "mface", "face"):
                    media_meta.append({"type": seg_type, **seg_data})
                elif seg_type == "json":
                    card = self._parse_json_card(seg_data.get("data"))
                    if card is not None:
                        media_meta.append(card)
                        text_parts.append(f" {card['summary']} ")
                elif seg_type == "forward":
                    fwd_id = str(seg_data.get("id") or seg_data.get("resid") or "").strip()
                    if fwd_id:
                        media_meta.append({"type": "forward", "id": fwd_id})
                elif seg_type == "record":
                    media_meta.append(
                        {
                            "type": "record",
                            "file": str(seg_data.get("file") or ""),
                            "url": str(seg_data.get("url") or ""),
                        }
                    )
        else:
            raw_str = str(raw_event.get("raw_message") or message_field or "")
            for m in CQ_AT_RE.finditer(raw_str):
                if m.group(1) == "all":
                    mentions_all = True
                else:
                    mentioned_qqs.append(int(m.group(1)))
            rm = CQ_REPLY_RE.search(raw_str)
            if rm:
                reply_to_msg_id = rm.group(1)
            for im in CQ_IMAGE_RE.finditer(raw_str):
                media_meta.append({"type": "image", "url": im.group(1)})
            for fm in re.finditer(r"\[CQ:forward,[^\]]*id=([^,\]]+)[^\]]*\]", raw_str):
                media_meta.append({"type": "forward", "id": fm.group(1).strip()})
            for recm in re.finditer(r"\[CQ:record,([^\]]+)\]", raw_str):
                rec_attrs = recm.group(1)
                f_m = re.search(r"file=([^,\]]+)", rec_attrs)
                u_m = re.search(r"url=([^,\]]+)", rec_attrs)
                media_meta.append(
                    {
                        "type": "record",
                        "file": f_m.group(1).strip() if f_m else "",
                        "url": u_m.group(1).strip() if u_m else "",
                    }
                )
            for jm in re.finditer(r"\[CQ:json,[^\]]*data=([^\]]+)\]", raw_str):
                raw_json = jm.group(1).replace("&#44;", ",").replace("&#91;", "[").replace("&#93;", "]").replace("&amp;", "&")
                card = self._parse_json_card(raw_json)
                if card is not None:
                    media_meta.append(card)
                    text_parts.append(f" {card['summary']} ")
            clean = CQ_ANY_RE.sub("", raw_str)
            text_parts.append(clean)

        raw_text = "".join(text_parts).strip()

        # Auto-expand quoted message content from DB if reply_to_msg_id is present
        expanded_reply_text: str | None = None
        quoted_text: str | None = None
        quoted_sender_qq: int | None = None
        if reply_to_msg_id and session is not None:
            scope = (
                ChatMessage.group_id == group_id
                if msg_type == "group"
                else or_(ChatMessage.peer_qq == sender_qq, ChatMessage.sender_qq == sender_qq)
            )
            stmt = select(ChatMessage).where(
                ChatMessage.message_id == reply_to_msg_id,
                ChatMessage.scene == msg_type,
                ChatMessage.is_recalled.is_(False),
                scope,
            ).limit(1)
            quoted = (await session.execute(stmt)).scalar_one_or_none()
            if quoted is not None:
                quoted_text = quoted.raw_text
                quoted_sender_qq = quoted.sender_qq
                expanded_reply_text = f"{quoted.sender_display_name}: {quoted_text}"

        return MessageEnvelope(
            message_id=message_id,
            scene=msg_type,  # type: ignore[arg-type]
            group_id=group_id,
            sender_qq=sender_qq,
            sender_nickname=str(sender.get("nickname") or ""),
            sender_card=str(sender.get("card") or ""),
            raw_text=raw_text,
            reply_to_msg_id=reply_to_msg_id,
            expanded_reply_text=expanded_reply_text,
            quoted_text=quoted_text,
            quoted_sender_qq=quoted_sender_qq,
            mentioned_qqs=list(dict.fromkeys(mentioned_qqs)),
            mentions_all=mentions_all,
            media_meta=media_meta,
            self_qq=self_qq,
        )

    async def send_message(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        text: str,
        reply_to_msg_id: str | None = None,
        bypass_acl: bool = False,
    ) -> OutboxDelivery:
        """Send message via SnowLuma OneBot v11 WS/HTTP and record Outbox audit entry."""
        echo = f"out_{uuid.uuid4().hex[:12]}"
        allowed, acl_reason = await self._check_outbound_access(
            session, scene, int(target_id), bypass_acl=bypass_acl
        )
        if not allowed:
            logger.warning(
                "SnowLuma outbound send_message blocked by access_control: scene=%s target_id=%s reason=%s",
                scene,
                target_id,
                acl_reason,
            )
            delivery = OutboxDelivery(
                scene=scene,
                target_id=target_id,
                reply_to_msg_id=reply_to_msg_id,
                payload_text=text,
                status="blocked",
                onebot_status="blocked",
                error_message=f"blocked_by_access_control:{acl_reason}",
                onebot_echo=echo,
                feedback_status="none",
            )
            session.add(delivery)
            self.sent_log.append(
                {
                    "scene": scene,
                    "target_id": target_id,
                    "reply_to_msg_id": reply_to_msg_id,
                    "text": text,
                    "status": "blocked",
                    "reason": acl_reason,
                }
            )
            await session.flush()
            return delivery

        delivery = OutboxDelivery(
            scene=scene,
            target_id=target_id,
            reply_to_msg_id=reply_to_msg_id,
            payload_text=text,
            status="pending",
            onebot_echo=echo,
        )
        session.add(delivery)
        await session.flush()

        segments: list[dict[str, Any]] = []
        if reply_to_msg_id:
            segments.append({"type": "reply", "data": {"id": str(reply_to_msg_id)}})
        segments.append({"type": "text", "data": {"text": text}})

        action = "send_group_msg" if scene == "group" else "send_private_msg"
        params = (
            {"group_id": target_id, "message": segments}
            if scene == "group"
            else {"user_id": target_id, "message": segments}
        )
        try:
            delivery.onebot_status, delivery.onebot_message_id = await self._send(action, params, echo)
            delivery.status = "sent"
            delivery.sent_at = datetime.now(timezone.utc)
        except Exception as exc:
            delivery.onebot_status = "failed"
            delivery.status = "failed"
            delivery.error_message = str(exc)
            logger.warning("SnowLuma send_message failed: %s", exc)

        self.sent_log.append(
            {
                "scene": scene,
                "target_id": target_id,
                "reply_to_msg_id": reply_to_msg_id,
                "text": text,
                "status": delivery.status,
            }
        )
        await session.flush()
        return delivery

    async def run_forward_ws_loop(
        self,
        on_event: Callable[[dict[str, Any]], Awaitable[None]],
        stop_event: asyncio.Event,
    ) -> None:
        """Background reconnect loop when operating in Forward WS client mode against SnowLuma."""
        import websockets

        backoff = 2
        while not stop_event.is_set():
            try:
                headers = {}
                if self.access_token:
                    headers["Authorization"] = f"Bearer {self.access_token}"
                async with websockets.connect(self.ws_url, additional_headers=headers, ping_interval=20, ping_timeout=20) as ws:
                    self._forward_ws = ws
                    self._connected_since = datetime.now(timezone.utc)
                    self._last_heartbeat = self._connected_since
                    backoff = 2
                    logger.info("Connected to SnowLuma Forward WS at %s", self.ws_url)
                    probe_task = asyncio.create_task(self.probe_capabilities(), name="snowluma_capability_probe")
                    self._dispatch_tasks.add(probe_task)
                    probe_task.add_done_callback(self._dispatch_tasks.discard)
                    async for raw in ws:
                        if stop_event.is_set():
                            break
                        data = json.loads(raw)
                        if self.resolve_echo(data):
                            continue
                        if data.get("post_type") == "meta_event":
                            self.record_heartbeat()
                            continue
                        # Non-blocking dispatch so slow LLM/gatekeeper calls never stall WS keepalive or subsequent messages
                        task = asyncio.create_task(self._safe_dispatch(on_event, data), name="snowluma_forward_event")
                        self._dispatch_tasks.add(task)
                        task.add_done_callback(self._dispatch_tasks.discard)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("SnowLuma Forward WS disconnected (%s); retrying in %ss", exc, backoff)
                self._forward_ws = None
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                except asyncio.TimeoutError:
                    pass
                backoff = min(backoff * 2, 30)
        self._forward_ws = None


    async def send_voice(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        audio_b64: str,
        bypass_acl: bool = False,
    ) -> OutboxDelivery:
        """Send synthesized Doubao TTS audio as OneBot v11 record segment via SnowLuma."""
        echo = f"tts_{uuid.uuid4().hex[:12]}"
        allowed, acl_reason = await self._check_outbound_access(
            session, scene, int(target_id), bypass_acl=bypass_acl
        )
        if not allowed:
            logger.warning(
                "SnowLuma outbound send_voice blocked by access_control: scene=%s target_id=%s reason=%s",
                scene,
                target_id,
                acl_reason,
            )
            delivery = OutboxDelivery(
                scene=scene,
                target_id=target_id,
                payload_text="[voice:record]",
                status="blocked",
                onebot_status="blocked",
                error_message=f"blocked_by_access_control:{acl_reason}",
                onebot_echo=echo,
                feedback_status="none",
            )
            session.add(delivery)
            self.sent_log.append(
                {"scene": scene, "target_id": target_id, "type": "voice", "status": "blocked", "reason": acl_reason}
            )
            await session.flush()
            return delivery

        delivery = OutboxDelivery(
            scene=scene,
            target_id=target_id,
            payload_text="[voice:record]",
            status="pending",
            onebot_echo=echo,
        )
        session.add(delivery)
        await session.flush()

        segments = [{"type": "record", "data": {"file": f"base64://{audio_b64}"}}]
        action = "send_group_msg" if scene == "group" else "send_private_msg"
        params = (
            {"group_id": target_id, "message": segments}
            if scene == "group"
            else {"user_id": target_id, "message": segments}
        )
        try:
            delivery.onebot_status, delivery.onebot_message_id = await self._send(action, params, echo)
            delivery.status = "sent"
            delivery.sent_at = datetime.now(timezone.utc)
        except Exception as exc:
            delivery.onebot_status = "failed"
            delivery.status = "failed"
            delivery.error_message = str(exc)
        self.sent_log.append({"scene": scene, "target_id": target_id, "type": "voice", "status": delivery.status})
        await session.flush()
        return delivery

    @staticmethod
    def _prepare_sticker_file(sticker_url_or_path: str) -> str:
        """Convert local cached sticker files into base64:// payloads for cross-container SnowLuma delivery."""
        raw = (sticker_url_or_path or "").strip()
        if not raw or raw.startswith(("http://", "https://", "base64://", "file://")):
            return raw
        try:
            p = Path(raw)
            if p.is_file():
                encoded = base64.b64encode(p.read_bytes()).decode("ascii")
                return f"base64://{encoded}"
        except Exception as exc:
            logger.debug("Failed to base64-encode local sticker file %s: %s", raw, exc)
        return raw

    async def send_sticker(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        sticker_url_or_path: str,
        bypass_acl: bool = False,
    ) -> OutboxDelivery:
        """Send an image segment marked as a QQ sticker (sub_type=1) via SnowLuma OneBot v11."""
        echo = f"stk_{uuid.uuid4().hex[:12]}"
        allowed, acl_reason = await self._check_outbound_access(
            session, scene, int(target_id), bypass_acl=bypass_acl
        )
        if not allowed:
            logger.warning(
                "SnowLuma outbound send_sticker blocked by access_control: scene=%s target_id=%s reason=%s",
                scene,
                target_id,
                acl_reason,
            )
            delivery = OutboxDelivery(
                scene=scene,
                target_id=target_id,
                payload_text=f"[sticker:{sticker_url_or_path}]",
                status="blocked",
                onebot_status="blocked",
                error_message=f"blocked_by_access_control:{acl_reason}",
                onebot_echo=echo,
                feedback_status="none",
            )
            session.add(delivery)
            self.sent_log.append(
                {
                    "scene": scene,
                    "target_id": target_id,
                    "type": "sticker",
                    "file": sticker_url_or_path,
                    "status": "blocked",
                    "reason": acl_reason,
                }
            )
            await session.flush()
            return delivery

        delivery = OutboxDelivery(
            scene=scene,
            target_id=target_id,
            payload_text=f"[sticker:{sticker_url_or_path}]",
            status="pending",
            onebot_echo=echo,
        )
        session.add(delivery)
        await session.flush()

        file_payload = self._prepare_sticker_file(sticker_url_or_path)
        segments = [
            {
                "type": "image",
                "data": {
                    "file": file_payload,
                    "sub_type": 1,
                    "subType": 1,
                    "summary": "[动画表情]",
                },
            }
        ]
        action = "send_group_msg" if scene == "group" else "send_private_msg"
        params = (
            {"group_id": target_id, "message": segments}
            if scene == "group"
            else {"user_id": target_id, "message": segments}
        )
        try:
            delivery.onebot_status, delivery.onebot_message_id = await self._send(action, params, echo)
            delivery.status = "sent"
            delivery.sent_at = datetime.now(timezone.utc)
        except Exception as exc:
            delivery.onebot_status = "failed"
            delivery.status = "failed"
            delivery.error_message = str(exc)
        self.sent_log.append({"scene": scene, "target_id": target_id, "type": "sticker", "file": sticker_url_or_path, "status": delivery.status})
        await session.flush()
        return delivery


    @staticmethod
    async def _safe_dispatch(on_event: Callable[[dict[str, Any]], Awaitable[None]], data: dict[str, Any]) -> None:
        try:
            await on_event(data)
        except Exception as exc:
            logger.exception("Async SnowLuma event handler failed: %s", exc)


    async def drain_tasks(self, timeout: float = 5.0) -> None:
        """Await any active Forward WS event tasks during graceful shutdown."""
        pending = [t for t in self._dispatch_tasks if not t.done()]
        if not pending:
            return
        _, still_pending = await asyncio.wait(pending, timeout=max(0.1, timeout))
        for task in still_pending:
            task.cancel()
        if still_pending:
            await asyncio.gather(*still_pending, return_exceptions=True)
