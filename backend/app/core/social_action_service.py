"""EchoSea Autonomous QQ Social Actions, Elastic Anti-Harassment Engine, HITL Approvals & Audit Ledger."""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import func as sql_func
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.config import local_now
from app.core.access_control import check_inbound_access, check_outbound_access, get_access_control
from app.core.redis_store import StateStore
from app.core.safety_guard import sanitize_untrusted_text
from app.core.snowluma_adapter import SnowLumaAdapter
from app.models.db import (
    ActionAuditLog,
    ChatMessage,
    PendingAdminApproval,
    QQIdentity,
    SystemConfig,
)

logger = logging.getLogger(__name__)

SOCIAL_AUTONOMY_SCOPE = ("global", "social_autonomy")

DEFAULT_SOCIAL_AUTONOMY: dict[str, Any] = {
    "enabled": True,
    "base_cooldown_minutes": 15.0,
    "min_cooldown_minutes": 2.0,
    "max_cooldown_minutes": 360.0,
    "quiet_hours_start": "00:00",
    "quiet_hours_end": "07:30",
    "max_group_pings_per_hour": 4,
    "recall_tease_enabled": True,
    "recall_tease_max_per_day": 2,
    "recall_tease_prob": 0.18,
    "poke_debounce_seconds": 9.0,
    "auto_approve_acquaintance_friend": True,
    "auto_approve_admin_group_invite": True,
}

NEGATIVE_BOUNDARY_CUES = (
    "别闹",
    "别烦",
    "烦死了",
    "退下",
    "别戳",
    "忙着呢",
    "很忙",
    "别叫我",
    "别喊我",
    "别打扰",
    "别艾特",
    "少叫我",
)

SPAM_FRIEND_CUES = (
    "加v",
    "加微",
    "兼职",
    "刷单",
    "日结",
    "贷款",
    "代理",
    "推广",
    "代刷",
    "发卡",
    "买号",
    "租号",
    "包赔",
    "稳赚",
    "色情",
    "约炮",
    "裸聊",
)

FAKE_ACTION_PATTERNS = (
    re.compile(r"我(?:刚|已经|刚刚|这就)?(?:去|在)?群里?(?:帮你|替你|给你)?(?:喊|叫|艾特|@|转告|带话|说了一声|通知)了"),
    re.compile(r"(?:已经|刚刚|刚才)(?:帮你|替你|去)?(?:喊了|叫了|艾特了|戳了|戳过|拍了)"),
    re.compile(r"(?:刚|刚刚|刚才)(?:去)?戳了(?:一下|一戳|ta|他|她)"),
    re.compile(r"已在群里(?:喊|叫|通知|转告|艾特)"),
    re.compile(r"帮你去群里叫人了"),
)

ADMIN_APPROVAL_RE = re.compile(
    r"^(?P<verb>同意加|同意进|同意|通过|加吧|进吧|准了|批准|可以|行吧|拒了|拒绝|不加|不进|算了|否决|驳回)"
    r"(?:\s*#?(?P<code>[A-Za-z0-9_-]{2,12}))?[。！!~～\s]*$"
)

APPROVE_VERBS = frozenset({"同意", "通过", "加吧", "进吧", "准了", "批准", "可以", "行吧", "同意加", "同意进"})
REJECT_VERBS = frozenset({"拒了", "拒绝", "不加", "不进", "算了", "否决", "驳回"})

RECALL_TEASE_LINES = (
    "哟，手速挺快嘛，刚发啥呢撤回得这么麻溜",
    "我都看见气泡闪了一下，藏啥呢这是",
    "刚闪现了一句就被你收回去，是不是心虚了",
    "手滑了还是趁我没看清偷偷撤回呀",
)

SOCIAL_TOOL_NAMES = frozenset({"ping_group_member", "send_poke", "peek_group_recent", "set_msg_emoji_like", "lookup_group_member"})


def normalize_social_autonomy(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    return {
        "enabled": bool(data.get("enabled", True)),
        "base_cooldown_minutes": max(1.0, min(120.0, float(data.get("base_cooldown_minutes", 15.0) or 15.0))),
        "min_cooldown_minutes": max(0.5, min(30.0, float(data.get("min_cooldown_minutes", 2.0) or 2.0))),
        "max_cooldown_minutes": max(30.0, min(1440.0, float(data.get("max_cooldown_minutes", 360.0) or 360.0))),
        "quiet_hours_start": str(data.get("quiet_hours_start") or "00:00")[:5],
        "quiet_hours_end": str(data.get("quiet_hours_end") or "07:30")[:5],
        "max_group_pings_per_hour": max(1, min(30, int(data.get("max_group_pings_per_hour", 4) or 4))),
        "recall_tease_enabled": bool(data.get("recall_tease_enabled", True)),
        "recall_tease_max_per_day": max(0, min(10, int(data.get("recall_tease_max_per_day", 2) or 2))),
        "recall_tease_prob": max(0.0, min(1.0, float(data.get("recall_tease_prob", 0.18) or 0.18))),
        "poke_debounce_seconds": max(0.0, min(30.0, float(data.get("poke_debounce_seconds", 9.0)))),
        "auto_approve_acquaintance_friend": bool(data.get("auto_approve_acquaintance_friend", True)),
        "auto_approve_admin_group_invite": bool(data.get("auto_approve_admin_group_invite", True)),
    }


async def get_social_autonomy_config(session: AsyncSession) -> dict[str, Any]:
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == SOCIAL_AUTONOMY_SCOPE[0],
                SystemConfig.scope_id == SOCIAL_AUTONOMY_SCOPE[1],
            )
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.config_json, dict):
        return dict(DEFAULT_SOCIAL_AUTONOMY)
    return normalize_social_autonomy(row.config_json)


async def save_social_autonomy_config(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_social_autonomy(payload)
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == SOCIAL_AUTONOMY_SCOPE[0],
                SystemConfig.scope_id == SOCIAL_AUTONOMY_SCOPE[1],
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            SystemConfig(
                scope_type=SOCIAL_AUTONOMY_SCOPE[0],
                scope_id=SOCIAL_AUTONOMY_SCOPE[1],
                config_json=normalized,
            )
        )
    else:
        row.config_json = normalized
        flag_modified(row, "config_json")
    await session.flush()
    return normalized


def detect_fake_action_claim(text: str) -> str | None:
    """Detect whether model reply falsely claims to have executed a QQ action without tool receipt."""
    clean = (text or "").strip()
    if not clean:
        return None
    for pat in FAKE_ACTION_PATTERNS:
        m = pat.search(clean)
        if m:
            return m.group(0)
    return None


def parse_admin_approval_command(text: str) -> tuple[str, str | None] | None:
    """Parse short natural-language approval/rejection reply from ADMIN_QQ."""
    m = ADMIN_APPROVAL_RE.match((text or "").strip())
    if not m:
        return None
    verb = m.group("verb")
    code = m.group("code")
    if verb in APPROVE_VERBS:
        return "approve", code
    if verb in REJECT_VERBS:
        return "reject", code
    return None


class PokeDebouncer:
    """Coalesce rapid consecutive poke notices from the same user over an 8-10s window."""

    def __init__(self, window_seconds: float = 9.0) -> None:
        self.window_seconds = max(0.0, float(window_seconds))
        self._counts: dict[str, int] = defaultdict(int)
        self._latest_event: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._in_flight: set[asyncio.Task[None]] = set()

    async def push(
        self,
        key: str,
        raw_event: dict[str, Any],
        callback: Callable[[dict[str, Any], int], Awaitable[Any]],
        window_override: float | None = None,
    ) -> int:
        delay = self.window_seconds if window_override is None else max(0.0, float(window_override))
        self._counts[key] += 1
        self._latest_event[key] = raw_event
        if delay <= 0.0:
            cnt = self._counts.pop(key, 1)
            ev = self._latest_event.pop(key, raw_event)
            await callback(ev, cnt)
            return cnt

        old_task = self._tasks.pop(key, None)
        if old_task and not old_task.done():
            old_task.cancel()

        async def _flush() -> None:
            try:
                await asyncio.sleep(delay)
                cnt = self._counts.pop(key, 1)
                ev = self._latest_event.pop(key, raw_event)
                self._tasks.pop(key, None)
                await callback(ev, cnt)
            except asyncio.CancelledError:
                return

        t = asyncio.create_task(_flush(), name=f"poke_debounce:{key}")
        self._tasks[key] = t
        self._in_flight.add(t)
        t.add_done_callback(self._in_flight.discard)
        return self._counts[key]

    async def drain(self, timeout: float = 2.0) -> None:
        for t in list(self._tasks.values()):
            if not t.done():
                t.cancel()
        self._tasks.clear()
        self._counts.clear()
        self._latest_event.clear()
        pending = [t for t in self._in_flight if not t.done()]
        if pending:
            await asyncio.wait(pending, timeout=max(0.1, timeout))


class SocialActionService:
    """Elastic Anti-Harassment Engine, QQ Social Tool Executor, Fake-Claim Guard & Admin HITL."""

    def __init__(
        self,
        store: StateStore,
        adapter: SnowLumaAdapter,
        admin_qq: int = 0,
        timezone_name: str = "Asia/Shanghai",
    ) -> None:
        self.store = store
        self.adapter = adapter
        self.admin_qq = int(admin_qq or 0)
        self.timezone_name = timezone_name
        self.poke_debouncer = PokeDebouncer(window_seconds=9.0)

    # ------------------------------------------------------------------
    # Audit ledger helpers
    # ------------------------------------------------------------------
    @staticmethod
    async def log_audit(
        session: AsyncSession,
        *,
        action_type: str,
        actor_qq: int | None = None,
        target_qq: int | None = None,
        group_id: int | None = None,
        decision_source: str = "auto",
        status: str = "ok",
        summary: str = "",
        receipt: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> ActionAuditLog:
        row = ActionAuditLog(
            request_id=request_id,
            action_type=action_type,
            actor_qq=int(actor_qq) if actor_qq else None,
            target_qq=int(target_qq) if target_qq else None,
            group_id=int(group_id) if group_id else None,
            decision_source=decision_source,
            status=status,
            summary=summary[:500],
            receipt_json=receipt or {},
        )
        session.add(row)
        await session.flush()
        return row

    # ------------------------------------------------------------------
    # Elastic Anti-Harassment State Machine (social_budget:{scope}:{target_qq})
    # ------------------------------------------------------------------
    @staticmethod
    def _budget_key(scope: str, target_qq: int) -> str:
        return f"social_budget:{scope}:{int(target_qq)}"

    @staticmethod
    def _relation_factor(relationship_level: int) -> float:
        if relationship_level >= 15:
            return 0.7
        if relationship_level >= 4:
            return 1.0
        return 1.5

    @staticmethod
    def _parse_hhmm(val: str, fallback: tuple[int, int]) -> int:
        try:
            hh, mm = val.strip().split(":", 1)
            return int(hh) * 60 + int(mm)
        except Exception:
            return fallback[0] * 60 + fallback[1]

    def is_quiet_hours(self, cfg: dict[str, Any], now_dt: datetime | None = None) -> bool:
        dt = now_dt or local_now(self.timezone_name)
        cur_min = dt.hour * 60 + dt.minute
        start_min = self._parse_hhmm(str(cfg.get("quiet_hours_start", "00:00")), (0, 0))
        end_min = self._parse_hhmm(str(cfg.get("quiet_hours_end", "07:30")), (7, 30))
        if start_min <= end_min:
            return start_min <= cur_min < end_min
        return cur_min >= start_min or cur_min < end_min

    async def get_budget_state(self, scope: str, target_qq: int) -> dict[str, Any]:
        raw = await self.store.get_json(self._budget_key(scope, target_qq))
        if isinstance(raw, dict):
            return raw
        return {
            "multiplier": 1.0,
            "last_action_ts": 0.0,
            "pending_outcome_ts": None,
            "circuit_open_until": 0.0,
            "positive_streak": 0,
            "cold_drop_streak": 0,
        }

    async def save_budget_state(self, scope: str, target_qq: int, state: dict[str, Any]) -> None:
        await self.store.set_json(self._budget_key(scope, target_qq), state, ttl_seconds=48 * 3600)

    def compute_effective_cooldown_seconds(
        self,
        *,
        cfg: dict[str, Any],
        multiplier: float,
        relationship_level: int,
    ) -> float:
        base_s = float(cfg.get("base_cooldown_minutes", 15.0)) * 60.0
        min_s = float(cfg.get("min_cooldown_minutes", 2.0)) * 60.0
        max_s = float(cfg.get("max_cooldown_minutes", 360.0)) * 60.0
        raw_cd = base_s * float(multiplier) * self._relation_factor(relationship_level)
        return max(min_s, min(max_s, raw_cd))

    async def check_elastic_budget(
        self,
        *,
        scope: str,
        target_qq: int,
        cfg: dict[str, Any],
        relationship_level: int = 4,
        now_ts: float | None = None,
    ) -> tuple[bool, float, str]:
        """Evaluate cooldown + auto cold-drop decay + 24h circuit-breaker."""
        now = time.time() if now_ts is None else float(now_ts)
        state = await self.get_budget_state(scope, target_qq)

        circuit_until = float(state.get("circuit_open_until") or 0.0)
        if circuit_until > now:
            return False, circuit_until - now, "circuit_breaker_24h"

        # Auto-apply cold drop if an earlier active action had no response after 10 minutes
        pending_ts = state.get("pending_outcome_ts")
        if pending_ts is not None and (now - float(pending_ts)) >= 600.0:
            state["multiplier"] = min(24.0, round(float(state.get("multiplier", 1.0)) * 2.2, 4))
            state["cold_drop_streak"] = int(state.get("cold_drop_streak", 0)) + 1
            state["positive_streak"] = 0
            state["pending_outcome_ts"] = None
            await self.save_budget_state(scope, target_qq, state)

        last_ts = float(state.get("last_action_ts") or 0.0)
        if last_ts <= 0.0:
            return True, 0.0, "ok"

        eff_cd = self.compute_effective_cooldown_seconds(
            cfg=cfg,
            multiplier=float(state.get("multiplier", 1.0)),
            relationship_level=relationship_level,
        )
        elapsed = max(0.0, now - last_ts)
        if elapsed < eff_cd:
            return False, eff_cd - elapsed, f"cooldown:{int(eff_cd - elapsed)}s"
        return True, 0.0, "ok"

    async def mark_action_dispatched(self, scope: str, target_qq: int, now_ts: float | None = None) -> dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        state = await self.get_budget_state(scope, target_qq)
        state["last_action_ts"] = now
        state["pending_outcome_ts"] = now
        await self.save_budget_state(scope, target_qq, state)
        return state

    async def record_positive_reaction(
        self,
        scope: str,
        target_qq: int,
        cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        state = await self.get_budget_state(scope, target_qq)
        min_mult = (
            float((cfg or DEFAULT_SOCIAL_AUTONOMY).get("min_cooldown_minutes", 2.0))
            / max(1.0, float((cfg or DEFAULT_SOCIAL_AUTONOMY).get("base_cooldown_minutes", 15.0)))
        )
        cur = float(state.get("multiplier", 1.0))
        state["multiplier"] = max(round(min_mult, 4), round(cur * 0.55, 4))
        state["pending_outcome_ts"] = None
        state["cold_drop_streak"] = 0
        state["positive_streak"] = int(state.get("positive_streak", 0)) + 1
        await self.save_budget_state(scope, target_qq, state)
        return state

    async def record_cold_drop(self, scope: str, target_qq: int) -> dict[str, Any]:
        state = await self.get_budget_state(scope, target_qq)
        cur = float(state.get("multiplier", 1.0))
        state["multiplier"] = min(24.0, round(cur * 2.2, 4))
        state["pending_outcome_ts"] = None
        state["positive_streak"] = 0
        state["cold_drop_streak"] = int(state.get("cold_drop_streak", 0)) + 1
        await self.save_budget_state(scope, target_qq, state)
        return state

    async def record_negative_circuit_break(
        self,
        scope: str,
        target_qq: int,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        state = await self.get_budget_state(scope, target_qq)
        state["multiplier"] = max(float(state.get("multiplier", 1.0)), 12.0)
        state["circuit_open_until"] = now + 86400.0
        state["pending_outcome_ts"] = None
        state["positive_streak"] = 0
        await self.save_budget_state(scope, target_qq, state)
        return state

    async def observe_inbound_reaction(self, *, scene: str, group_id: int | None, sender_qq: int, text: str) -> str | None:
        """Adjust elastic anti-harassment state from user's inbound reply or negative cue."""
        scope = f"group:{group_id}" if (scene == "group" and group_id) else f"private:{sender_qq}"
        clean = (text or "").strip()
        if clean and any(cue in clean for cue in NEGATIVE_BOUNDARY_CUES):
            await self.record_negative_circuit_break(scope, sender_qq)
            return "circuit_breaker_24h"
        state = await self.get_budget_state(scope, sender_qq)
        if state.get("pending_outcome_ts") is not None:
            await self.record_positive_reaction(scope, sender_qq)
            return "positive_engaged"
        return None

    # ------------------------------------------------------------------
    # Tool schema generation (strictly gated by CapabilityProbe)
    # ------------------------------------------------------------------
    def build_active_social_tools(self, *, scene: str) -> list[dict[str, Any]]:
        caps = self.adapter.capabilities
        tools: list[dict[str, Any]] = []
        if caps.get("send_group_msg", True):
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": "ping_group_member",
                        "description": "在指定 QQ 群里真实发送 @某群友 的喊人/搭话/逗趣消息。在当前群聊中可自然点名活跃群友，跨群代喊需受权限与冷却保护；必须以返回的真实回执决定回答，严禁未调用却假装已喊。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "group_id": {"type": "integer", "description": "目标 QQ 群号"},
                                "target_qq": {"type": "integer", "description": "要 @ 的群友 QQ 号"},
                                "message": {"type": "string", "description": "群内自然喊话正文（10-50字口语）"},
                            },
                            "required": ["target_qq", "message"],
                        },
                    },
                }
            )

        poke_supported = (
            (caps.get("group_poke", True) or caps.get("send_poke", True))
            if scene == "group"
            else (caps.get("friend_poke", True) or caps.get("group_poke", True) or caps.get("send_poke", True))
        )
        if poke_supported:
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": "send_poke",
                        "description": "向某位 QQ 好友或群友真实发送一次“戳一戳”（在群里跟熟人轻互动、提醒或被连戳反击时可自然调用，受防打扰冷却控制）。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "target_qq": {"type": "integer", "description": "目标 QQ 号"},
                                "group_id": {"type": "integer", "description": "可选：群内戳一戳时填写群号"},
                            },
                            "required": ["target_qq"],
                        },
                    },
                }
            )

        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "lookup_group_member",
                    "description": "按群友昵称、外号/别称、群名片或QQ号反查其 QQ 号及所在活跃群号（只读，不发消息）。私聊中需要跨群找人但不知道群号或对方QQ号时，先调用此工具。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "要查找的群友外号、昵称、群名片关键词或QQ号"},
                            "group_id": {"type": "integer", "description": "可选：限定在某个 QQ 群内查找"},
                        },
                        "required": ["query"],
                    },
                },
            }
        )

        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "peek_group_recent",
                    "description": "只读查看提问者所在群最近 5-8 条公开聊天记录，以便回答“群里刚才在聊啥”（不发任何消息）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "group_id": {"type": "integer", "description": "要查看的 QQ 群号"},
                            "limit": {"type": "integer", "description": "读取条数，默认 6（1-8）"},
                        },
                        "required": ["group_id"],
                    },
                },
            }
        )

        if scene == "group" and caps.get("set_msg_emoji_like", True):
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": "set_msg_emoji_like",
                        "description": "给群内某条消息贴一个轻量表情回应（如点赞/笑哭），适合不想打字刷屏时低打扰互动。",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "message_id": {"type": "string", "description": "目标消息 ID"},
                                "emoji_id": {"type": "string", "description": "QQ 表情 ID，默认 128077（点赞）"},
                            },
                            "required": ["message_id"],
                        },
                    },
                }
            )
        return tools

    # ------------------------------------------------------------------
    # Group membership & tool execution helpers
    # ------------------------------------------------------------------
    async def _is_member_of_group(self, session: AsyncSession, qq_id: int, group_id: int) -> bool:
        ident = await session.get(QQIdentity, int(qq_id))
        if ident is not None and isinstance(ident.group_cards, dict) and str(group_id) in ident.group_cards:
            return True
        msg_exists = (
            await session.execute(
                select(ChatMessage.id)
                .where(
                    ChatMessage.scene == "group",
                    ChatMessage.group_id == int(group_id),
                    ChatMessage.sender_qq == int(qq_id),
                    ChatMessage.is_recalled.is_(False),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if msg_exists is not None:
            return True
        live_members = await self.adapter.get_group_member_list_ids(int(group_id))
        return int(qq_id) in live_members

    @staticmethod
    def _new_approval_code() -> str:
        return uuid.uuid4().hex[:6].upper()

    async def create_admin_approval(
        self,
        session: AsyncSession,
        *,
        event_type: str,
        requester_qq: int,
        requester_name: str = "",
        group_id: int | None = None,
        flag: str = "",
        sub_type: str = "",
        comment: str = "",
        payload: dict[str, Any] | None = None,
        expire_hours: int = 24,
    ) -> PendingAdminApproval:
        code = self._new_approval_code()
        now_utc = datetime.now(timezone.utc)
        row = PendingAdminApproval(
            approval_code=code,
            event_type=event_type,
            flag=flag,
            sub_type=sub_type,
            requester_qq=int(requester_qq),
            requester_name=requester_name[:128],
            group_id=int(group_id) if group_id else None,
            comment=comment[:500],
            payload_json=payload or {},
            status="pending",
            expires_at=now_utc + timedelta(hours=max(1, expire_hours)),
        )
        session.add(row)
        await session.flush()
        return row

    async def _notify_admin(self, session: AsyncSession, text: str) -> None:
        if self.admin_qq <= 0:
            return
        try:
            await self.adapter.send_message(session, "private", self.admin_qq, text)
        except Exception as exc:
            logger.warning("Failed notifying ADMIN_QQ %s: %s", self.admin_qq, exc)

    async def list_known_active_groups(
        self,
        session: AsyncSession,
        acl: dict[str, Any] | None = None,
        limit: int = 6,
    ) -> list[int]:
        """Return known allowed group IDs from ACL whitelist and recent group chat history."""
        acl_cfg = acl if acl is not None else await get_access_control(session)
        candidates: list[int] = []
        seen: set[int] = set()
        for gid in acl_cfg.get("group_whitelist") or []:
            ig = int(gid)
            if ig > 0 and ig not in seen:
                ok_g, _ = check_outbound_access(acl_cfg, scene="group", target_id=ig, admin_qq=self.admin_qq)
                if ok_g:
                    seen.add(ig)
                    candidates.append(ig)
        recent_rows = (
            await session.execute(
                select(ChatMessage.group_id)
                .where(ChatMessage.scene == "group", ChatMessage.group_id.is_not(None), ChatMessage.is_recalled.is_(False))
                .order_by(ChatMessage.created_at.desc())
                .limit(40)
            )
        ).scalars().all()
        for gid in recent_rows:
            if gid is None:
                continue
            ig = int(gid)
            if ig > 0 and ig not in seen:
                ok_g, _ = check_outbound_access(acl_cfg, scene="group", target_id=ig, admin_qq=self.admin_qq)
                if ok_g:
                    seen.add(ig)
                    candidates.append(ig)
            if len(candidates) >= limit:
                break
        return candidates[:limit]

    async def lookup_group_member(
        self,
        session: AsyncSession,
        *,
        query: str,
        group_id: int | None = None,
        acl: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve a member's QQ ID and group(s) from aliases, nicknames, group cards, and profiles."""
        q = (query or "").strip()
        q_lower = q.lower()
        acl_cfg = acl if acl is not None else await get_access_control(session)
        known_groups = await self.list_known_active_groups(session, acl_cfg)
        if not q_lower:
            return {"ok": True, "matches": [], "known_groups": known_groups}

        identities = list((await session.execute(select(QQIdentity).limit(300))).scalars().all())
        matches: list[dict[str, Any]] = []
        for ident in identities:
            qq_str = str(ident.qq_id)
            aliases = [str(a).strip() for a in (ident.known_names or []) if str(a).strip()]
            cards = ident.group_cards if isinstance(ident.group_cards, dict) else {}
            pub = ident.public_profile if isinstance(ident.public_profile, dict) else {}
            priv = ident.private_profile if isinstance(ident.private_profile, dict) else {}
            pref_addrs = [
                str((prof.get("relationship") or {}).get("preferred_address") or "").strip()
                for prof in (pub, priv)
                if isinstance(prof, dict)
            ]
            searchable = [qq_str, str(ident.nickname or ""), *aliases, *[str(v) for v in cards.values()], *pref_addrs]
            score = 0
            for token in searchable:
                t = token.strip().lower()
                if not t:
                    continue
                if t == q_lower:
                    score = max(score, 100)
                elif q_lower in t or (len(t) >= 2 and t in q_lower):
                    score = max(score, 70)
            if score <= 0:
                continue
            member_groups = [int(k) for k in cards.keys() if str(k).isdigit()]
            if group_id and int(group_id) not in member_groups:
                if await self._is_member_of_group(session, ident.qq_id, int(group_id)):
                    member_groups.append(int(group_id))
                else:
                    continue
            if not member_groups and len(known_groups) == 1:
                if await self._is_member_of_group(session, ident.qq_id, known_groups[0]):
                    member_groups.append(known_groups[0])
            matches.append(
                {
                    "qq_id": int(ident.qq_id),
                    "display_name": ident.nickname,
                    "aliases": aliases[:5],
                    "group_ids": member_groups,
                    "score": score,
                }
            )
        matches.sort(key=lambda x: (-x["score"], x["qq_id"]))
        return {"ok": True, "matches": matches[:5], "known_groups": known_groups}

    async def execute_tool_call(
        self,
        session: AsyncSession,
        *,
        fn_name: str,
        args: dict[str, Any],
        actor_qq: int,
        actor_name: str,
        origin_scene: str,
        origin_group_id: int | None,
        origin_message_id: str,
        request_id: str,
        bot_name: str = "小呆呆",
        now_local: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Execute a social QQ tool with strict permissions, elastic cooldown, audit log & real receipt."""
        acl = await get_access_control(session)
        action_blacklist = set(acl.get("action_blacklist") or [])
        if int(actor_qq) in action_blacklist and fn_name not in ("peek_group_recent", "lookup_group_member"):
            res = {"ok": False, "status": "action_blacklisted", "error": "发起人已被加入动作黑名单，拒绝代跑腿动作"}
            await self.log_audit(
                session,
                action_type=fn_name,
                actor_qq=actor_qq,
                target_qq=args.get("target_qq"),
                group_id=args.get("group_id") or origin_group_id,
                decision_source="blocked",
                status="action_blacklisted",
                summary=f"QQ {actor_qq} 处于动作黑名单，拒绝执行 {fn_name}",
                receipt=res,
                request_id=request_id,
            )
            return False, res

        autonomy = await get_social_autonomy_config(session)
        is_admin = self.admin_qq > 0 and int(actor_qq) == self.admin_qq

        if fn_name == "lookup_group_member":
            query = str(args.get("query") or "").strip()
            gid_arg = int(args.get("group_id") or origin_group_id or 0) or None
            res = await self.lookup_group_member(session, query=query, group_id=gid_arg, acl=acl)
            return True, res

        if fn_name == "ping_group_member":
            gid = int(args.get("group_id") or origin_group_id or 0)
            if gid <= 0:
                known_g = await self.list_known_active_groups(session, acl)
                if len(known_g) == 1:
                    gid = known_g[0]
            target_qq = int(args.get("target_qq") or 0)
            text = str(args.get("message") or "").strip() or "喊你一下"
            if gid <= 0 or target_qq <= 0:
                return False, {"ok": False, "error": "缺少有效的 group_id 或 target_qq"}

            allowed_grp, acl_reason = check_inbound_access(acl, scene="group", group_id=gid, sender_qq=actor_qq, admin_qq=self.admin_qq)
            if not allowed_grp:
                res = {"ok": False, "status": "group_blocked", "error": f"目标群 {gid} 当前被黑白名单拦截 ({acl_reason})"}
                await self.log_audit(
                    session, action_type="ping_group_member", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="blocked", status="acl_blocked", summary=res["error"], receipt=res, request_id=request_id,
                )
                return False, res

            actor_ident = await session.get(QQIdentity, int(actor_qq))
            actor_rel = int(actor_ident.relationship_level or 0) if actor_ident else 0
            target_ident = await session.get(QQIdentity, target_qq)
            target_rel = int(target_ident.relationship_level or 0) if target_ident else 0

            is_same_group = (origin_scene == "group" and origin_group_id is not None and int(origin_group_id) == gid)
            is_target_active_now = False
            if is_same_group:
                if target_qq == actor_qq:
                    is_target_active_now = True
                else:
                    recent_active_cutoff = datetime.now(timezone.utc) - timedelta(minutes=30)
                    recent_hit = (
                        await session.execute(
                            select(ChatMessage.id)
                            .where(
                                ChatMessage.scene == "group",
                                ChatMessage.group_id == gid,
                                ChatMessage.sender_qq == target_qq,
                                ChatMessage.is_recalled.is_(False),
                                ChatMessage.created_at >= recent_active_cutoff,
                            )
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    is_target_active_now = recent_hit is not None

            actor_in_grp = is_admin or await self._is_member_of_group(session, actor_qq, gid)
            target_in_grp = await self._is_member_of_group(session, target_qq, gid)
            if not is_admin and (not actor_in_grp or not target_in_grp or (actor_rel < 2 and not (is_same_group and is_target_active_now))):
                res = {"ok": False, "status": "permission_denied", "error": "仅限管理员或同群熟人发起代喊"}
                await self.log_audit(
                    session, action_type="ping_group_member", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="blocked", status="permission_denied", summary=res["error"], receipt=res, request_id=request_id,
                )
                return False, res

            # Borderline HITL escalation (quiet hours or weak familiarity on cross-group ping)
            quiet = self.is_quiet_hours(autonomy, now_local)
            is_borderline = False if (is_same_group and is_target_active_now) else (not is_admin and (quiet or actor_rel < 4 or target_rel < 2))
            if is_borderline:
                pending = await self.create_admin_approval(
                    session,
                    event_type="cross_group_action",
                    requester_qq=actor_qq,
                    requester_name=actor_name,
                    group_id=gid,
                    comment=f"请求代喊 QQ {target_qq}: {text[:120]}",
                    payload={
                        "action": "ping_group_member",
                        "group_id": gid,
                        "target_qq": target_qq,
                        "message": text,
                        "origin_scene": origin_scene,
                        "origin_group_id": origin_group_id,
                    },
                )
                await self.log_audit(
                    session, action_type="ping_group_member", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="hitl_pending", status="pending_admin_approval",
                    summary=f"临界跨群代喊已请示管理员 #{pending.approval_code}",
                    receipt={"approval_code": pending.approval_code}, request_id=request_id,
                )
                await self._notify_admin(
                    session,
                    f"主人，{actor_name}(QQ:{actor_qq}) 想让我在{'夜间静音时段' if quiet else '群里'}代喊 QQ:{target_qq} 到群 {gid}，内容：「{text[:80]}」 [#{pending.approval_code}]\n回复「同意」或「拒了」即可处理。",
                )
                return False, {
                    "ok": False,
                    "status": "pending_admin_approval",
                    "approval_code": pending.approval_code,
                    "instruction": "请自然告诉对方这事你拿不准，已经去问主人了，等同意后再帮忙喊。",
                }

            # Global hourly cap & elastic anti-harassment budget
            hr_ok = await self.store.check_rate_limit(
                f"social_ping_hr:{gid}", int(autonomy.get("max_group_pings_per_hour", 4)), window_seconds=3600
            )
            if not hr_ok:
                res = {"ok": False, "status": "hourly_cap", "error": "本小时该群跨群喊人次数已达上限，休息一会再喊"}
                await self.log_audit(
                    session, action_type="ping_group_member", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="blocked", status="hourly_cap", summary=res["error"], receipt=res, request_id=request_id,
                )
                return False, res

            budget_ok, wait_s, reason = await self.check_elastic_budget(
                scope=f"group:{gid}", target_qq=target_qq, cfg=autonomy, relationship_level=target_rel
            )
            if not budget_ok and not is_admin:
                res = {"ok": False, "status": "cooldown", "wait_seconds": int(wait_s), "error": f"对方处于防打扰冷却 ({reason})"}
                await self.log_audit(
                    session, action_type="ping_group_member", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="blocked", status=reason, summary=res["error"], receipt=res, request_id=request_id,
                )
                return False, res

            ok_ping, ping_receipt = await self._perform_ping_group_member(
                session=session,
                group_id=gid,
                target_qq=target_qq,
                text=text,
                actor_qq=actor_qq,
                decision_source="auto",
                request_id=request_id,
                bot_name=bot_name,
            )
            if ok_ping and is_same_group:
                ping_receipt["instruction"] = "你已在当前群里真实发出了这条 @ 消息，不必再重复说一遍相同内容，简短收尾即可。"
            return ok_ping, ping_receipt

        if fn_name == "send_poke":
            target_qq = int(args.get("target_qq") or 0)
            gid = int(args["group_id"]) if args.get("group_id") else origin_group_id
            if target_qq <= 0:
                return False, {"ok": False, "error": "缺少有效 target_qq"}
            if gid:
                allowed_grp, acl_reason = check_outbound_access(
                    acl, scene="group", target_id=int(gid), admin_qq=self.admin_qq
                )
                if not allowed_grp:
                    return False, {"ok": False, "error": f"目标群不在允许范围内 ({acl_reason})"}
            else:
                allowed_dm, acl_reason = check_outbound_access(
                    acl, scene="private", target_id=int(target_qq), admin_qq=self.admin_qq
                )
                if not allowed_dm:
                    return False, {"ok": False, "error": f"目标私聊不在允许范围内 ({acl_reason})"}
            scope = f"group:{gid}" if gid else f"private:{target_qq}"
            target_ident = await session.get(QQIdentity, target_qq)
            target_rel = int(target_ident.relationship_level or 0) if target_ident else 0
            budget_ok, wait_s, reason = await self.check_elastic_budget(
                scope=scope, target_qq=target_qq, cfg=autonomy, relationship_level=target_rel
            )
            if not budget_ok and not is_admin:
                res = {"ok": False, "status": "cooldown", "wait_seconds": int(wait_s), "error": f"戳一戳冷却中 ({reason})"}
                await self.log_audit(
                    session, action_type="send_poke", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="blocked", status=reason, summary=res["error"], receipt=res, request_id=request_id,
                )
                return False, res
            poke_res = await self.adapter.send_poke(gid, target_qq)
            if poke_res.get("ok"):
                await self.mark_action_dispatched(scope, target_qq)
                await self.log_audit(
                    session, action_type="send_poke", actor_qq=actor_qq, target_qq=target_qq,
                    group_id=gid, decision_source="auto", status="ok", summary=f"戳了 QQ {target_qq}", receipt=poke_res, request_id=request_id,
                )
                return True, poke_res
            await self.log_audit(
                session, action_type="send_poke", actor_qq=actor_qq, target_qq=target_qq,
                group_id=gid, decision_source="auto", status="failed", summary=str(poke_res.get("error") or "poke_failed"), receipt=poke_res, request_id=request_id,
            )
            return False, poke_res

        if fn_name == "peek_group_recent":
            gid = int(args.get("group_id") or origin_group_id or 0)
            lim = max(1, min(8, int(args.get("limit") or 6)))
            if gid <= 0:
                return False, {"ok": False, "error": "缺少 group_id"}
            allowed_grp, acl_reason = check_inbound_access(acl, scene="group", group_id=gid, sender_qq=actor_qq, admin_qq=self.admin_qq)
            if not allowed_grp:
                return False, {"ok": False, "error": f"该群未开放查看 ({acl_reason})"}
            if not is_admin and not await self._is_member_of_group(session, actor_qq, gid):
                return False, {"ok": False, "error": "你似乎不在这个群里，没法帮你看群消息"}
            rows = list(
                reversed(
                    (
                        await session.execute(
                            select(ChatMessage)
                            .where(
                                ChatMessage.scene == "group",
                                ChatMessage.group_id == gid,
                                ChatMessage.is_recalled.is_(False),
                            )
                            .order_by(ChatMessage.id.desc())
                            .limit(lim)
                        )
                    )
                    .scalars()
                    .all()
                )
            )
            items = [
                {
                    "sender": sanitize_untrusted_text(r.sender_display_name or str(r.sender_qq), 30),
                    "qq": r.sender_qq,
                    "text": sanitize_untrusted_text(r.raw_text, 140),
                }
                for r in rows
                if (r.raw_text or "").strip()
            ]
            receipt = {"ok": True, "group_id": gid, "count": len(items), "messages": items}
            await self.log_audit(
                session, action_type="peek_group_recent", actor_qq=actor_qq, group_id=gid,
                decision_source="auto", status="ok", summary=f"只读查看群 {gid} 最近 {len(items)} 条消息",
                receipt={"group_id": gid, "count": len(items)}, request_id=request_id,
            )
            return True, receipt

        if fn_name == "set_msg_emoji_like":
            mid = str(args.get("message_id") or origin_message_id or "").strip()
            emoji_id = str(args.get("emoji_id") or "128077").strip()
            if not mid:
                return False, {"ok": False, "error": "缺少 message_id"}
            res = await self.adapter.set_msg_emoji_like(mid, emoji_id=emoji_id)
            await self.log_audit(
                session, action_type="set_msg_emoji_like", actor_qq=actor_qq, group_id=origin_group_id,
                decision_source="auto", status="ok" if res.get("ok") else "failed",
                summary=f"给消息 {mid} 贴表情 {emoji_id}", receipt=res, request_id=request_id,
            )
            return bool(res.get("ok")), res

        return False, {"ok": False, "error": f"未知社交工具: {fn_name}"}

    async def _perform_ping_group_member(
        self,
        *,
        session: AsyncSession,
        group_id: int,
        target_qq: int,
        text: str,
        actor_qq: int,
        decision_source: str,
        request_id: str,
        bot_name: str = "小呆呆",
    ) -> tuple[bool, dict[str, Any]]:
        delivery = await self.adapter.send_group_ping(
            session=session,
            group_id=group_id,
            target_qq=target_qq,
            text=text,
            request_id=request_id,
        )
        ok = delivery.status == "sent"
        receipt = {
            "ok": ok,
            "group_id": group_id,
            "target_qq": target_qq,
            "message_id": delivery.onebot_message_id or f"ping_{request_id}",
            "onebot_status": delivery.onebot_status,
            "sent_text": delivery.payload_text,
            "error": delivery.error_message,
        }
        if ok:
            await self.mark_action_dispatched(f"group:{group_id}", target_qq)
            bot_qq = int(self.adapter.bot_qq or 0)
            if bot_qq > 0:
                if await session.get(QQIdentity, bot_qq) is None:
                    session.add(QQIdentity(qq_id=bot_qq, nickname=bot_name))
                    await session.flush()
                session.add(
                    ChatMessage(
                        message_id=str(delivery.onebot_message_id or f"bot_{request_id}_ping"),
                        request_id=request_id,
                        scene="group",
                        group_id=group_id,
                        peer_qq=None,
                        sender_qq=bot_qq,
                        sender_display_name=bot_name,
                        raw_text=delivery.payload_text,
                        mentioned_qqs=[target_qq],
                        gatekeeper_decision="bot_reply",
                        gatekeeper_score=1.0,
                        is_recalled=False,
                        is_ambient_only=False,
                    )
                )
        await self.log_audit(
            session,
            action_type="ping_group_member",
            actor_qq=actor_qq,
            target_qq=target_qq,
            group_id=group_id,
            decision_source=decision_source,
            status="ok" if ok else "failed",
            summary=f"群 {group_id} @QQ {target_qq}: {text[:80]}",
            receipt=receipt,
            request_id=request_id,
        )
        await session.flush()
        return ok, receipt

    # ------------------------------------------------------------------
    # Account Autonomy & HITL (`request.friend`, `request.group`, Admin DM replies)
    # ------------------------------------------------------------------
    async def handle_onebot_request(
        self,
        session: AsyncSession,
        raw_event: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        req_type = str(raw_event.get("request_type") or "").strip().lower()
        user_qq = int(raw_event.get("user_id") or 0)
        flag = str(raw_event.get("flag") or "").strip()
        comment = str(raw_event.get("comment") or "").strip()
        acl = await get_access_control(session)
        autonomy = await get_social_autonomy_config(session)

        if req_type == "friend":
            comment_lower = comment.lower()
            is_blacklisted = user_qq in set(acl.get("private_blacklist") or []) or user_qq in set(acl.get("action_blacklist") or [])
            is_spam = bool(comment_lower and any(cue in comment_lower for cue in SPAM_FRIEND_CUES))
            if is_blacklisted or is_spam:
                cb = await self.adapter.set_friend_add_request(flag, approve=False)
                await self.log_audit(
                    session, action_type="friend_request", actor_qq=user_qq, target_qq=self.adapter.bot_qq,
                    decision_source="auto", status="rejected_spam" if is_spam else "rejected_blacklist",
                    summary=f"静默拒绝好友申请 QQ {user_qq}", receipt=cb, request_id=request_id,
                )
                return {"handled": "friend_request_rejected", "request_id": request_id, "user_qq": user_qq}

            surge_blocked = not await self.store.check_rate_limit("friend_req_24h", 8, window_seconds=86400)
            # Check if applicant is an acquaintance in an allowed active group
            msg_cnt = int(
                (
                    await session.execute(
                        select(sql_func.count(ChatMessage.id)).where(
                            ChatMessage.scene == "group",
                            ChatMessage.sender_qq == user_qq,
                            ChatMessage.is_recalled.is_(False),
                        )
                    )
                ).scalar_one()
                or 0
            )
            group_msg = (
                await session.execute(
                    select(ChatMessage.group_id)
                    .where(ChatMessage.scene == "group", ChatMessage.sender_qq == user_qq, ChatMessage.group_id.is_not(None))
                    .order_by(ChatMessage.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            group_ok = False
            if group_msg:
                group_ok, _ = check_inbound_access(acl, scene="group", group_id=int(group_msg), sender_qq=user_qq, admin_qq=self.admin_qq)

            if (
                autonomy.get("auto_approve_acquaintance_friend", True)
                and not surge_blocked
                and not is_spam
                and group_ok
                and msg_cnt >= 2
            ):
                cb = await self.adapter.set_friend_add_request(flag, approve=True)
                await self.log_audit(
                    session, action_type="friend_request", actor_qq=user_qq, group_id=int(group_msg) if group_msg else None,
                    decision_source="auto", status="approved",
                    summary=f"同群熟人自动通过好友申请 QQ {user_qq} (群 {group_msg})", receipt=cb, request_id=request_id,
                )
                return {"handled": "friend_request_auto_approved", "request_id": request_id, "user_qq": user_qq}

            pending = await self.create_admin_approval(
                session,
                event_type="friend_request",
                requester_qq=user_qq,
                flag=flag,
                sub_type="friend",
                comment=comment,
                payload={"user_id": user_qq, "comment": comment, "flag": flag},
            )
            await self.log_audit(
                session, action_type="friend_request", actor_qq=user_qq, decision_source="hitl_pending",
                status="pending_admin_approval", summary=f"陌生好友申请挂起 #{pending.approval_code}",
                receipt={"approval_code": pending.approval_code}, request_id=request_id,
            )
            await self._notify_admin(
                session,
                f"主人，有个陌生人加我好友 [#{pending.approval_code}]\nQQ: {user_qq}\n验证备注: {comment or '(空)'}\n回复「同意」「加吧」或「拒了」（24小时内有效，未回复默认不通过）。",
            )
            return {"handled": "friend_request_pending_admin", "request_id": request_id, "approval_code": pending.approval_code}

        if req_type == "group":
            gid = int(raw_event.get("group_id") or 0)
            sub_type = str(raw_event.get("sub_type") or "invite").strip()
            if gid in set(acl.get("group_blacklist") or []) or user_qq in set(acl.get("private_blacklist") or []):
                cb = await self.adapter.set_group_add_request(flag, sub_type, approve=False, reason="blocked")
                await self.log_audit(
                    session, action_type="group_request", actor_qq=user_qq, group_id=gid,
                    decision_source="blocked", status="rejected_blacklist", summary=f"静默拒绝拉群 {gid}", receipt=cb, request_id=request_id,
                )
                return {"handled": "group_request_rejected", "request_id": request_id, "group_id": gid}

            if (
                sub_type == "invite"
                and self.admin_qq > 0
                and user_qq == self.admin_qq
                and autonomy.get("auto_approve_admin_group_invite", True)
            ):
                cb = await self.adapter.set_group_add_request(flag, sub_type, approve=True)
                await self.log_audit(
                    session, action_type="group_request", actor_qq=user_qq, group_id=gid,
                    decision_source="auto", status="approved", summary=f"管理员邀请自动进群 {gid}", receipt=cb, request_id=request_id,
                )
                return {"handled": "group_request_auto_approved", "request_id": request_id, "group_id": gid}

            ident = await session.get(QQIdentity, user_qq)
            inviter_label = (ident.nickname if ident and ident.nickname else str(user_qq))
            inviter_rel = int(ident.relationship_level or 0) if ident else 0
            pending = await self.create_admin_approval(
                session,
                event_type="group_request",
                requester_qq=user_qq,
                requester_name=inviter_label,
                group_id=gid,
                flag=flag,
                sub_type=sub_type,
                comment=comment,
                payload={"group_id": gid, "user_id": user_qq, "sub_type": sub_type, "flag": flag, "comment": comment},
            )
            await self.log_audit(
                session, action_type="group_request", actor_qq=user_qq, group_id=gid,
                decision_source="hitl_pending", status="pending_admin_approval",
                summary=f"拉群请求挂起 #{pending.approval_code} (群 {gid})", receipt={"approval_code": pending.approval_code}, request_id=request_id,
            )
            await self._notify_admin(
                session,
                f"主人，{inviter_label}(QQ:{user_qq}，熟度:{inviter_rel}) 拉我进群 {gid} ({sub_type}) [#{pending.approval_code}]\n回复「进吧」或「拒了」；若通过将默认开启仅观察静默模式。",
            )
            return {"handled": "group_request_pending_admin", "request_id": request_id, "approval_code": pending.approval_code}

        return {"handled": "request_ignored", "request_id": request_id}

    async def expire_stale_approvals(self, session: AsyncSession, now_utc: datetime | None = None) -> int:
        now = now_utc or datetime.now(timezone.utc)
        rows = list(
            (
                await session.execute(
                    select(PendingAdminApproval).where(
                        PendingAdminApproval.status == "pending",
                        PendingAdminApproval.expires_at <= now,
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            row.status = "expired"
            row.resolved_at = now
            row.resolution_note = "24h 未审批自动超时保持不通过"
        if rows:
            await session.flush()
        return len(rows)

    async def _ensure_group_observation_mode(self, session: AsyncSession, group_id: int | None) -> None:
        if not group_id:
            return
        row = (
            await session.execute(
                select(SystemConfig).where(SystemConfig.scope_type == "group", SystemConfig.scope_id == str(group_id))
            )
        ).scalar_one_or_none()
        if row is None:
            session.add(
                SystemConfig(
                    scope_type="group",
                    scope_id=str(group_id),
                    config_json={"enabled": False, "observation_mode": True},
                )
            )
        elif isinstance(row.config_json, dict) and "enabled" not in row.config_json:
            cfg = dict(row.config_json)
            cfg["enabled"] = False
            cfg["observation_mode"] = True
            row.config_json = cfg
            flag_modified(row, "config_json")
        await session.flush()

    async def resolve_pending_approval(
        self,
        session: AsyncSession,
        *,
        approval: PendingAdminApproval,
        decision: str,
        resolved_by: int | None = None,
        request_id: str = "manual",
        bot_name: str = "小呆呆",
    ) -> dict[str, Any]:
        approve = decision == "approve"
        now_utc = datetime.now(timezone.utc)
        exp = approval.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= now_utc:
            approval.status = "expired"
            approval.resolved_at = now_utc
            await session.flush()
            return {"ok": False, "status": "expired", "approval_code": approval.approval_code}

        receipt: dict[str, Any] = {}
        ok = False
        if approval.event_type == "friend_request":
            receipt = await self.adapter.set_friend_add_request(approval.flag, approve=approve)
            ok = bool(receipt.get("ok"))
        elif approval.event_type == "group_request":
            receipt = await self.adapter.set_group_add_request(
                approval.flag, approval.sub_type or "invite", approve=approve, reason="" if approve else "管理员未批准"
            )
            ok = bool(receipt.get("ok"))
            if ok and approve:
                await self._ensure_group_observation_mode(session, approval.group_id)
        elif approval.event_type == "cross_group_action":
            payload = approval.payload_json or {}
            if approve:
                ok, receipt = await self._perform_ping_group_member(
                    session=session,
                    group_id=int(payload.get("group_id") or approval.group_id or 0),
                    target_qq=int(payload.get("target_qq") or 0),
                    text=str(payload.get("message") or "喊你一下"),
                    actor_qq=approval.requester_qq,
                    decision_source="admin_approved",
                    request_id=request_id,
                    bot_name=bot_name,
                )
                if ok and payload.get("origin_scene") == "private" and approval.requester_qq:
                    await self.adapter.send_message(
                        session,
                        "private",
                        approval.requester_qq,
                        f"主人点头啦，我刚去群 {payload.get('group_id')} 帮你 @ 了一下（消息ID: {receipt.get('message_id')}）",
                    )
            else:
                ok = True
                receipt = {"ok": True, "rejected": True}
                if payload.get("origin_scene") == "private" and approval.requester_qq:
                    await self.adapter.send_message(session, "private", approval.requester_qq, "主人说先不打扰群里啦，这次我就不去喊了哈")

        approval.status = ("approved" if approve else "rejected") if ok else "failed"
        approval.resolved_by = resolved_by or self.admin_qq or None
        approval.resolved_at = now_utc
        approval.resolution_note = json.dumps(receipt, ensure_ascii=False)[:300]
        await self.log_audit(
            session,
            action_type=approval.event_type,
            actor_qq=approval.requester_qq,
            group_id=approval.group_id,
            decision_source="admin_approved" if approve else "admin_rejected",
            status=approval.status,
            summary=f"管理员{'同意' if approve else '拒绝'}待办 #{approval.approval_code}",
            receipt=receipt,
            request_id=request_id,
        )
        await session.flush()
        return {"ok": ok, "status": approval.status, "approval_code": approval.approval_code, "receipt": receipt}

    async def try_handle_admin_dm_approval(
        self,
        session: AsyncSession,
        *,
        sender_qq: int,
        raw_text: str,
        request_id: str,
        bot_name: str = "小呆呆",
    ) -> dict[str, Any] | None:
        if self.admin_qq <= 0 or int(sender_qq) != self.admin_qq:
            return None
        parsed = parse_admin_approval_command(raw_text)
        if parsed is None:
            return None

        await self.expire_stale_approvals(session)
        decision, code = parsed
        stmt = select(PendingAdminApproval).where(PendingAdminApproval.status == "pending")
        if code:
            stmt = stmt.where(PendingAdminApproval.approval_code == code.upper())
        stmt = stmt.order_by(PendingAdminApproval.created_at.desc()).limit(1)
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            reply_msg = "当前没有待处理的过期前审批单啦" if not code else f"没找到有效待办 #{code.upper()}（可能已处理或满24小时过期了）"
            await self.adapter.send_message(session, "private", self.admin_qq, reply_msg)
            return {"handled": "admin_approval_not_found", "request_id": request_id}

        res = await self.resolve_pending_approval(
            session, approval=row, decision=decision, resolved_by=sender_qq, request_id=request_id, bot_name=bot_name
        )
        ack_txt = (
            f"好嘞，已处理 #{row.approval_code}（{row.event_type} -> {res['status']}）"
            + ("，新群已默认开启静默观察模式，需要我说话再去控制台点开就行" if (decision == "approve" and row.event_type == "group_request") else "")
        )
        await self.adapter.send_message(session, "private", self.admin_qq, ack_txt)
        return {"handled": "admin_approval_resolved", "request_id": request_id, **res}

    # ------------------------------------------------------------------
    # Recall lightweight teasing (notice.group_recall)
    # ------------------------------------------------------------------
    async def maybe_tease_group_recall(
        self,
        session: AsyncSession,
        *,
        group_id: int,
        user_qq: int,
        operator_qq: int,
        message_id: str,
        request_id: str,
        roll_override: float | None = None,
    ) -> dict[str, Any] | None:
        """With low probability (capped/day), tease an acquaintance's quick self-recall without repeating recalled text."""
        autonomy = await get_social_autonomy_config(session)
        if not autonomy.get("recall_tease_enabled", True):
            return None
        bot_qq = int(self.adapter.bot_qq or 0)
        if user_qq <= 0 or (bot_qq and user_qq == bot_qq) or (operator_qq and operator_qq != user_qq):
            return None

        acl = await get_access_control(session)
        grp_ok, grp_reason = check_outbound_access(
            acl, scene="group", target_id=int(group_id), admin_qq=self.admin_qq
        )
        if not grp_ok:
            logger.info(
                "Skipping recall tease for group %s due to access_control (%s)",
                group_id,
                grp_reason,
            )
            return None
        if int(user_qq) in set(acl.get("action_blacklist") or []):
            return None

        msg_row = (
            await session.execute(
                select(ChatMessage)
                .where(ChatMessage.message_id == str(message_id), ChatMessage.group_id == int(group_id))
                .order_by(ChatMessage.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if msg_row is None:
            return None
        created_at = msg_row.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        age_s = (datetime.now(timezone.utc) - created_at).total_seconds()
        if age_s > 30.0:
            return None

        ident = await session.get(QQIdentity, int(user_qq))
        if ident is None or int(ident.relationship_level or 0) < 4:
            return None

        day_key = local_now(self.timezone_name).date().isoformat()
        cnt_key = f"recall_tease_cnt:{group_id}:{day_key}"
        used_today = int((await self.store.get_json(cnt_key)) or 0)
        max_per_day = int(autonomy.get("recall_tease_max_per_day", 2))
        if used_today >= max_per_day:
            return None

        roll = random.random() if roll_override is None else float(roll_override)
        if roll >= float(autonomy.get("recall_tease_prob", 0.18)):
            return None

        line = random.choice(RECALL_TEASE_LINES)
        delivery = await self.adapter.send_message(session, "group", int(group_id), line)
        await self.store.set_json(cnt_key, used_today + 1, ttl_seconds=90000)
        await self.log_audit(
            session, action_type="recall_tease", actor_qq=bot_qq, target_qq=user_qq, group_id=group_id,
            decision_source="auto", status="ok" if delivery.status == "sent" else "failed",
            summary=f"群 {group_id} 对 QQ {user_qq} 秒撤回轻调侃（绝不复述原文）",
            receipt={"message_id": delivery.onebot_message_id, "line": line}, request_id=request_id,
        )
        return {"teased": True, "line": line, "delivery_status": delivery.status}
