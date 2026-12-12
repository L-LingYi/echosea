"""Idempotent Day-1 close-friend identity seeder from config/identities.yaml."""

from pathlib import Path
from typing import Any

import yaml

from echosea.domain.memory import IdentityProfile
from echosea.ports.clock import Clock
from echosea.ports.storage import StoragePort


async def seed_identities_from_yaml(
    storage: StoragePort,
    clock: Clock,
    config_path: Path | str | None = None,
) -> int:
    """Idempotently upsert close-friend identities without migrating legacy v2 data."""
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
        platform = str(item.get("platform", "snowluma")).strip()
        display = str(item.get("display_name") or item.get("primary_alias", "")).strip()
        profile = IdentityProfile(
            canonical_id=str(item["canonical_id"]).strip(),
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
