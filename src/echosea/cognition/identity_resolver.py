"""Pre-cognition identity binder preventing speaker mix-ups and alias amnesia."""

import re

from echosea.domain.events import IdentitySnapshot, UnifiedEvent
from echosea.domain.memory import IdentityProfile
from echosea.ports.storage import StoragePort

DEFAULT_BOT_SELF_ALIASES: tuple[str, ...] = ("小呆呆", "呆呆", "小肥鱼")


def _to_snapshot(profile: IdentityProfile, display_name: str = "") -> IdentitySnapshot:
    return IdentitySnapshot(
        canonical_id=profile.canonical_id,
        display_name=display_name or profile.primary_alias,
        primary_alias=profile.primary_alias,
        known_aliases=list(profile.nicknames),
        intimacy=profile.intimacy,
        interaction_style=profile.interaction_style,
    )


def _normalize_aliases(aliases: list[str] | tuple[str, ...] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in aliases or ():
        s = str(raw or "").strip()
        low = s.lower()
        if s and low not in seen:
            seen.add(low)
            out.append(s)
    return out


def filter_non_bot_aliases(
    aliases: list[str],
    bot_self_aliases: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    """Filter out aliases that equal or overlap (substring either way) with bot self-aliases."""
    excluded = [a.lower() for a in _normalize_aliases(bot_self_aliases or DEFAULT_BOT_SELF_ALIASES)]
    result: list[str] = []
    for raw in aliases:
        s = str(raw or "").strip()
        low = s.lower()
        if not low:
            continue
        if any(low == ex or low in ex or ex in low for ex in excluded):
            continue
        result.append(s)
    return result


def mask_bot_self_mentions(
    text: str,
    bot_self_aliases: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Strip bot self-mentions (e.g. 我(小呆呆), @小呆呆, 小呆呆) before alias text scanning."""
    if not text:
        return ""
    aliases = sorted(
        _normalize_aliases(bot_self_aliases or DEFAULT_BOT_SELF_ALIASES),
        key=len,
        reverse=True,
    )
    masked = text
    for alias in aliases:
        esc = re.escape(alias)
        masked = re.sub(rf"我\(\s*{esc}\s*\)", " ", masked, flags=re.IGNORECASE)
        masked = re.sub(rf"@\s*{esc}", " ", masked, flags=re.IGNORECASE)
        masked = re.sub(esc, " ", masked, flags=re.IGNORECASE)
    return masked.strip()


class IdentityResolver:
    """Binds canonical sender and mentioned-entity profiles before cognition runs."""

    def __init__(
        self,
        storage: StoragePort,
        *,
        self_aliases: list[str] | None = None,
    ) -> None:
        self._storage = storage
        self._self_aliases: list[str] = _normalize_aliases(
            self_aliases if self_aliases is not None else DEFAULT_BOT_SELF_ALIASES
        )

    def update_self_aliases(
        self,
        *,
        persona_name: str = "",
        self_aliases: list[str] | None = None,
    ) -> None:
        combined: list[str] = []
        if persona_name.strip():
            combined.append(persona_name.strip())
        if self_aliases:
            combined.extend(self_aliases)
        if combined:
            self._self_aliases = _normalize_aliases(combined)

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
            masked_text = mask_bot_self_mentions(updated_text, self._self_aliases)
            if masked_text:
                masked_lower = masked_text.lower()
                matched_profiles = await self._storage.find_identities_by_text(masked_text)
                for profile in matched_profiles:
                    if profile.canonical_id in seen_ids:
                        continue
                    safe_aliases = filter_non_bot_aliases(
                        [profile.primary_alias, *profile.nicknames],
                        self._self_aliases,
                    )
                    if not safe_aliases:
                        continue
                    if any(a.lower() in masked_lower for a in safe_aliases):
                        mentioned.append(_to_snapshot(profile))
                        seen_ids.add(profile.canonical_id)

        return event.model_copy(
            update={
                "sender": sender_snapshot,
                "text": updated_text,
                "mentioned_entities": mentioned,
            }
        )
