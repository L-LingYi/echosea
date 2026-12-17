"""Tests ensuring identity seeding only inserts missing canonical IDs."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from echosea.domain.memory import IdentityProfile
from echosea.infra.identity_seed import seed_identities_from_yaml
from echosea.infra.memory_store import InMemoryStorage
from echosea.ports.clock import VirtualClock

TZ_SH = timezone(timedelta(hours=8))


@pytest.mark.asyncio
async def test_seed_identities_does_not_overwrite_existing_and_inserts_new(tmp_path: Path) -> None:
    now = datetime(2026, 12, 17, 9, 0, tzinfo=TZ_SH)
    clock = VirtualClock(now)
    storage = InMemoryStorage()

    # Pre-populate a manually edited + Dreamer-enriched profile for u-sakura
    edited = IdentityProfile(
        canonical_id="u-sakura",
        primary_alias="樱酱",
        nicknames=["小樱", "夜猫子"],
        platform_bindings={"snowluma:10002": "Sakura"},
        intimacy=0.92,
        interaction_style="熟人损友风，嘴硬心软",
        profile_summary="最近在备考，喜欢深夜听歌",
        updated_at=now,
    )
    await storage.upsert_identity(edited)

    yaml_path = tmp_path / "identities.yaml"
    yaml_path.write_text(
        """identities:
  - canonical_id: u-sakura
    primary_alias: 旧称呼Sakura
    nicknames:
      - 旧外号
    platform: snowluma
    platform_user_id: "10002"
    display_name: OldSakura
    intimacy: 0.45
    interaction_style: 旧基调
  - canonical_id: u-new-friend
    primary_alias: 新朋友
    nicknames:
      - 阿新
    platform: snowluma
    platform_user_id: "10009"
    display_name: NewFriend
    intimacy: 0.70
    interaction_style: 轻松吐槽
  - canonical_id: u-placeholder
    primary_alias: 占位
    platform: snowluma
    platform_user_id: REPLACE_WITH_REAL_UID
    intimacy: 0.50
""",
        encoding="utf-8",
    )

    inserted = await seed_identities_from_yaml(storage, clock, config_path=yaml_path)
    assert inserted == 1

    # Existing u-sakura must remain untouched
    after_sakura = await storage.get_identity("u-sakura")
    assert after_sakura is not None
    assert after_sakura.primary_alias == "樱酱"
    assert after_sakura.nicknames == ["小樱", "夜猫子"]
    assert after_sakura.intimacy == 0.92
    assert after_sakura.interaction_style == "熟人损友风，嘴硬心软"
    assert after_sakura.profile_summary == "最近在备考，喜欢深夜听歌"

    # New u-new-friend must be seeded normally
    new_friend = await storage.get_identity("u-new-friend")
    assert new_friend is not None
    assert new_friend.primary_alias == "新朋友"
    assert new_friend.nicknames == ["阿新"]
    assert new_friend.intimacy == 0.70
    assert new_friend.platform_bindings == {"snowluma:10009": "NewFriend"}

    # Placeholder must be skipped
    assert await storage.get_identity("u-placeholder") is None
