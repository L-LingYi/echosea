"""Personal sticker library with 5MB cap, sha256 pre-Vision dedup, and 300-item vitality pruning."""

import hashlib
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from echosea.infra.adapters.qq_guard import QQGuard
from echosea.ports.clock import Clock
from echosea.ports.media import VisionPort

MAX_STICKER_BYTES = 5 * 1024 * 1024  # 5 MB hard limit
DEFAULT_LIBRARY_CAP = 300


class StickerEntry(BaseModel):
    sticker_id: str
    sha256: str
    local_path: str
    emotion_tags: list[str] = Field(default_factory=list)
    vibe_note: str = ""
    vitality: float = Field(default=50.0, ge=0.0, le=100.0)
    created_at: datetime
    last_used_at: datetime | None = None


class StickerRepo:
    """Manages stolen stickers with strict cost/disk guards (dedup before Vision, cap=300)."""

    def __init__(
        self,
        *,
        storage_dir: Path | str,
        vision: VisionPort,
        guard: QQGuard,
        clock: Clock,
        max_items: int = DEFAULT_LIBRARY_CAP,
        max_bytes: int = MAX_STICKER_BYTES,
    ) -> None:
        self._dir = Path(storage_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._vision = vision
        self._guard = guard
        self._clock = clock
        self._max_items = max_items
        self._max_bytes = max_bytes
        self._by_hash: dict[str, StickerEntry] = {}

    def count(self) -> int:
        return len(self._by_hash)

    def get_by_hash(self, sha256: str) -> StickerEntry | None:
        return self._by_hash.get(sha256)

    def find_by_emotion(self, tag: str) -> list[StickerEntry]:
        lowered = tag.strip().lower()
        matches = [
            s
            for s in self._by_hash.values()
            if any(lowered in t.lower() for t in s.emotion_tags) or lowered in s.vibe_note.lower()
        ]
        matches.sort(key=lambda s: s.vitality, reverse=True)
        return matches

    async def ingest_sticker(
        self,
        image_bytes: bytes,
        *,
        ext: str = "jpg",
    ) -> StickerEntry | None:
        """Validate size -> sha256 dedup -> QQGuard budget -> Vision tag -> save & prune."""
        if not image_bytes or len(image_bytes) > self._max_bytes:
            return None

        digest = hashlib.sha256(image_bytes).hexdigest()
        existing = self._by_hash.get(digest)
        if existing is not None:
            # Duplicate: boost vitality slightly without spending Vision quota!
            existing.vitality = min(100.0, existing.vitality + 3.0)
            return existing

        # Check hourly sticker-steal budget BEFORE calling paid Vision API
        if not await self._guard.acquire("sticker_steal", apply_jitter=False):
            return None

        try:
            vision_res = await self._vision.analyze_image(image_bytes, for_sticker=True)
        except Exception:
            return None

        if not vision_res.is_sticker:
            return None

        # Enforce capacity limit by evicting lowest-vitality entry & deleting disk file
        while len(self._by_hash) >= self._max_items:
            victim = min(self._by_hash.values(), key=lambda s: (s.vitality, s.created_at))
            self._evict(victim)

        safe_ext = ext.lstrip(".").lower() or "jpg"
        file_path = self._dir / f"{digest[:16]}.{safe_ext}"
        file_path.write_bytes(image_bytes)

        entry = StickerEntry(
            sticker_id=f"stk-{uuid.uuid4().hex[:8]}",
            sha256=digest,
            local_path=str(file_path),
            emotion_tags=list(vision_res.emotion_tags),
            vibe_note=vision_res.vibe_note or vision_res.description,
            vitality=50.0,
            created_at=self._clock.now(),
        )
        self._by_hash[digest] = entry
        return entry

    def _evict(self, entry: StickerEntry) -> None:
        self._by_hash.pop(entry.sha256, None)
        path = Path(entry.local_path)
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
