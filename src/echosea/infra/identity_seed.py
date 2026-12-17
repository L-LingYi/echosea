"""Idempotent Day-1 close-friend identity seeder from config/identities.yaml."""

import logging
from pathlib import Path
from typing import Any

import yaml

from echosea.domain.memory import IdentityProfile
from echosea.ports.clock import Clock
from echosea.ports.storage import StoragePort

logger = logging.getLogger(__name__)


async def seed_identities_from_yaml(
    storage: StoragePort,
    clock: Clock,
    config_path: Path | str | None = None,
) -> int:
    """Insert missing Day-1 identities without overwriting existing database records."""
    if config_path is None:
        config_path = Path(__file__).resolve().parents[3] / "config" / "identities.yaml"
    path = Path(config_path)
    if not path.exists():
        return 0

    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = data.get("identities", [])
    now = clock.now()
    count = 0

    for item in entries:
        uid = str(item.get("platform_user_id", "")).strip()
        if not uid or uid.startswith("REPLACE_WITH_"):
            continue
        canonical_id = str(item["canonical_id"]).strip()
        existing = await storage.get_identity(canonical_id)
        if existing is not None:
            logger.debug(
                "[身份种子] canonical_id=%s 已存在，保留数据库记录并跳过覆盖",
                canonical_id,
            )
            continue

        platform = str(item.get("platform", "snowluma")).strip()
        display = str(item.get("display_name") or item.get("primary_alias", "")).strip()
        profile = IdentityProfile(
            canonical_id=canonical_id,
            primary_alias=str(item["primary_alias"]).strip(),
            nicknames=[str(n).strip() for n in item.get("nicknames", []) if str(n).strip()],
            platform_bindings={f"{platform}:{uid}": display},
            intimacy=float(item.get("intimacy", 0.5)),
            interaction_style=str(item.get("interaction_style", "")).strip(),
            updated_at=now,
        )
        await storage.upsert_identity(profile)
        count += 1
    return count
