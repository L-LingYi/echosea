"""Group & Private Whitelist/Blacklist Access Control (Inbound + Unified Outbound Guard) + Action Blacklist."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.db import SystemConfig

ACCESS_CONTROL_SCOPE = ("global", "access_control")
VALID_MODES = ("blacklist", "whitelist", "disabled")

DEFAULT_ACCESS_CONTROL: dict[str, Any] = {
    "group_mode": "blacklist",
    "group_whitelist": [],
    "group_blacklist": [],
    "private_mode": "blacklist",
    "private_whitelist": [],
    "private_blacklist": [],
    "exempt_admin_qq": True,
    "action_blacklist": [],
}


def parse_id_list(raw: Any) -> list[int]:
    """Normalize a list, string, or scalar into deduplicated positive integer QQ/group IDs."""
    items: list[Any]
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    elif isinstance(raw, (int, float)):
        items = [int(raw)]
    elif isinstance(raw, str):
        items = [tok for tok in re.split(r"[\s,;，；|]+", raw.strip()) if tok]
    else:
        return []

    out: list[int] = []
    seen: set[int] = set()
    for item in items:
        try:
            val = int(str(item).strip())
        except (TypeError, ValueError):
            continue
        if val > 0 and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def normalize_access_control(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return a clean, bounded access control configuration dictionary."""
    data = raw if isinstance(raw, dict) else {}
    group_mode = str(data.get("group_mode") or "blacklist").strip().lower()
    if group_mode not in VALID_MODES:
        group_mode = "blacklist"
    private_mode = str(data.get("private_mode") or "blacklist").strip().lower()
    if private_mode not in VALID_MODES:
        private_mode = "blacklist"
    return {
        "group_mode": group_mode,
        "group_whitelist": parse_id_list(data.get("group_whitelist")),
        "group_blacklist": parse_id_list(data.get("group_blacklist")),
        "private_mode": private_mode,
        "private_whitelist": parse_id_list(data.get("private_whitelist")),
        "private_blacklist": parse_id_list(data.get("private_blacklist")),
        "exempt_admin_qq": bool(data.get("exempt_admin_qq", True)),
        "action_blacklist": parse_id_list(data.get("action_blacklist")),
    }


async def get_access_control(session: AsyncSession) -> dict[str, Any]:
    """Load global access control policy from SystemConfig."""
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == ACCESS_CONTROL_SCOPE[0],
                SystemConfig.scope_id == ACCESS_CONTROL_SCOPE[1],
            )
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.config_json, dict):
        return dict(DEFAULT_ACCESS_CONTROL)
    return normalize_access_control(row.config_json)


async def save_access_control(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist normalized global access control policy into SystemConfig."""
    normalized = normalize_access_control(payload)
    row = (
        await session.execute(
            select(SystemConfig).where(
                SystemConfig.scope_type == ACCESS_CONTROL_SCOPE[0],
                SystemConfig.scope_id == ACCESS_CONTROL_SCOPE[1],
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            SystemConfig(
                scope_type=ACCESS_CONTROL_SCOPE[0],
                scope_id=ACCESS_CONTROL_SCOPE[1],
                config_json=normalized,
            )
        )
    else:
        row.config_json = normalized
        flag_modified(row, "config_json")
    await session.flush()
    return normalized


async def update_action_blacklist(session: AsyncSession, qq_id: int, *, add: bool) -> dict[str, Any]:
    """Add or remove a QQ ID from the errand/action blacklist without blocking normal chat."""
    cfg = await get_access_control(session)
    cur = list(cfg.get("action_blacklist") or [])
    qq = int(qq_id)
    if qq > 0:
        if add and qq not in cur:
            cur.append(qq)
        elif not add:
            cur = [x for x in cur if x != qq]
    cfg["action_blacklist"] = cur
    return await save_access_control(session, cfg)


def check_inbound_access(
    cfg: dict[str, Any],
    *,
    scene: str,
    group_id: int | None,
    sender_qq: int | None,
    admin_qq: int = 0,
) -> tuple[bool, str]:
    """Evaluate whether an inbound event is allowed or completely intercepted (dropped).

    - Group chats check `group_mode`, `group_whitelist`, `group_blacklist`, plus sender `private_blacklist` if blacklisted explicitly.
    - Private chats honor `exempt_admin_qq` when `sender_qq == admin_qq > 0`, then check `private_mode`, `private_whitelist`, `private_blacklist`.
    """
    uid = int(sender_qq or 0)
    gid = int(group_id or 0)
    if scene == "group":
        mode = str(cfg.get("group_mode") or "blacklist")
        if mode == "disabled":
            return False, "group_disabled"
        if mode == "whitelist":
            if gid <= 0 or gid not in set(cfg.get("group_whitelist") or []):
                return False, "group_not_in_whitelist"
        elif gid > 0 and gid in set(cfg.get("group_blacklist") or []):
            return False, "group_blacklisted"

        # Also block individual private-blacklisted spammers inside groups if not admin exempt
        if uid > 0 and not (bool(cfg.get("exempt_admin_qq", True)) and admin_qq > 0 and uid == int(admin_qq)):
            if uid in set(cfg.get("private_blacklist") or []):
                return False, "sender_blacklisted"
        return True, "ok"

    # Private chat
    if bool(cfg.get("exempt_admin_qq", True)) and admin_qq > 0 and uid == int(admin_qq):
        return True, "admin_exempt"
    mode = str(cfg.get("private_mode") or "blacklist")
    if mode == "disabled":
        return False, "private_disabled"
    if mode == "whitelist":
        if uid <= 0 or uid not in set(cfg.get("private_whitelist") or []):
            return False, "private_not_in_whitelist"
    elif uid > 0 and uid in set(cfg.get("private_blacklist") or []):
        return False, "private_blacklisted"
    return True, "ok"


def check_outbound_access(
    cfg: dict[str, Any],
    *,
    scene: str,
    target_id: int | None,
    admin_qq: int = 0,
) -> tuple[bool, str]:
    """Evaluate whether an outbound message/action to `scene:target_id` is allowed by access_control.

    - Group chats strictly enforce `group_mode`:
      - `disabled` -> always blocked (`group_disabled`)
      - `whitelist` -> only allowed when `target_id` is in `group_whitelist` (`group_not_in_whitelist`)
      - `blacklist` -> blocked when `target_id` is in `group_blacklist` (`group_blacklisted`)
    - Private chats honor `exempt_admin_qq` when `target_id == admin_qq > 0`, then enforce `private_mode`.
    """
    tid = int(target_id or 0)
    if scene == "group":
        mode = str(cfg.get("group_mode") or "blacklist")
        if mode == "disabled":
            return False, "group_disabled"
        if mode == "whitelist":
            if tid <= 0 or tid not in set(cfg.get("group_whitelist") or []):
                return False, "group_not_in_whitelist"
        elif tid > 0 and tid in set(cfg.get("group_blacklist") or []):
            return False, "group_blacklisted"
        return True, "ok"

    # Private chat
    if bool(cfg.get("exempt_admin_qq", True)) and admin_qq > 0 and tid == int(admin_qq):
        return True, "admin_exempt"
    mode = str(cfg.get("private_mode") or "blacklist")
    if mode == "disabled":
        return False, "private_disabled"
    if mode == "whitelist":
        if tid <= 0 or tid not in set(cfg.get("private_whitelist") or []):
            return False, "private_not_in_whitelist"
    elif tid > 0 and tid in set(cfg.get("private_blacklist") or []):
        return False, "private_blacklisted"
    return True, "ok"
