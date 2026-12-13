"""Pre-cognition identity binder preventing speaker mix-ups and alias amnesia."""

from echosea.domain.events import IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import IdentityProfile
from echosea.ports.storage import StoragePort


def _to_snapshot(profile: IdentityProfile, display_name: str = "") -> IdentitySnapshot:
    return IdentitySnapshot(
        canonical_id=profile.canonical_id,
        display_name=display_name or profile.primary_alias,
        primary_alias=profile.primary_alias,
        known_aliases=list(profile.nicknames),
        intimacy=profile.intimacy,
        interaction_style=profile.interaction_style,
    )


class IdentityResolver:
    """Binds canonical sender and mentioned-entity profiles before cognition runs."""

    def __init__(self, storage: StoragePort) -> None:
        self._storage = storage

    async def enrich(
        self,
        event: UnifiedEvent,
        *,
        platform_user_id: str | None = None,
        display_name: str = "",
    ) -> UnifiedEvent:
        sender_snapshot = event.sender
        uid = platform_user_id or str(event.raw_meta.get("platform_user_id", ""))

        if uid:
            profile = await self._storage.resolve_identity(event.platform, uid)
            if profile is not None:
                sender_snapshot = _to_snapshot(profile, display_name or uid)

        # Scan text for any known nicknames/aliases (e.g., group regulars)
        mentioned = list(event.mentioned_entities)
        seen_ids = {m.canonical_id for m in mentioned}
        if sender_snapshot is not None:
            seen_ids.add(sender_snapshot.canonical_id)

        updated_text = event.text
        at_user_ids = [
            str(x).strip()
            for x in (event.raw_meta.get("at_user_ids") or [])
            if str(x).strip()
        ]
        for at_uid in at_user_ids:
            at_profile = await self._storage.resolve_identity(event.platform, at_uid)
            if at_profile is not None:
                if at_profile.canonical_id not in seen_ids:
                    mentioned.append(_to_snapshot(at_profile))
                    seen_ids.add(at_profile.canonical_id)
                replacement = f"[@{at_profile.primary_alias}]"
            else:
                short_id = at_uid[-4:] if len(at_uid) > 6 else at_uid
                replacement = f"[@{short_id}]"
            updated_text = updated_text.replace(f"[@{at_uid}]", replacement)
            updated_text = updated_text.replace(f"@{at_uid}", replacement)

        if updated_text:
            matched_profiles = await self._storage.find_identities_by_text(updated_text)
            for profile in matched_profiles:
                if profile.canonical_id not in seen_ids:
                    mentioned.append(_to_snapshot(profile))
                    seen_ids.add(profile.canonical_id)

        return event.model_copy(
            update={
                "sender": sender_snapshot,
                "text": updated_text,
                "mentioned_entities": mentioned,
            }
        )
