"""Personal sticker library with 5MB cap, sha256 pre-Vision dedup, pinned protection, and vitality pruning."""

import asyncio
import hashlib
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from echosea.infra.adapters.qq_guard import QQGuard
from echosea.ports.clock import Clock
from echosea.ports.media import VisionPort

logger = logging.getLogger(__name__)

MAX_STICKER_BYTES = 5 * 1024 * 1024  # 5 MB hard limit
DEFAULT_LIBRARY_CAP = 300


class StickerEntry(BaseModel):
    sticker_id: str
    sha256: str
    local_path: str
    emotion_tags: list[str] = Field(default_factory=list)
    vibe_note: str = ""
    vitality: float = Field(default=50.0, ge=0.0, le=100.0)
    pinned: bool = False
    created_at: datetime
    last_used_at: datetime | None = None


STICKER_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("笑死", "搞笑", "大笑", "滑稽", "乐", "爆笑", "笑哭", "哈哈", "乐死"),
    ("无语", "汗", "流汗", "尴尬", "擦汗", "翻白眼", "白眼", "黑线"),
    ("委屈", "可怜", "哭", "大哭", "流泪", "快哭了", "难过", "泪奔", "emo"),
    ("抱抱", "拥抱", "贴贴", "蹭蹭", "摸摸", "安慰"),
    ("震惊", "惊讶", "惊吓", "吓", "惊恐", "瞳孔地震"),
    ("生气", "发怒", "气死", "哼", "炸毛", "拳头", "揍"),
    ("晚安", "睡觉", "困", "睡", "哈欠", "打瞌睡", "摸鱼"),
    ("呆萌", "可爱", "卖萌", "萌", "比心", "害羞", "脸红"),
    ("吃瓜", "围观", "暗中观察", "看戏"),
    ("点赞", "赞", "牛", "牛啊", "666", "夸夸", "棒", "敬礼"),
    ("疑问", "问号", "问号脸", "疑惑", "懵", "发呆"),
    ("拒绝", "达咩", "不听", "no", "爬"),
    ("再见", "拜拜", "溜了", "跑路"),
)


def _expand_emotion_tags(tag: str) -> list[str]:
    lowered = tag.strip().lower()
    if not lowered:
        return []
    expanded: list[str] = [lowered]
    seen = {lowered}
    for group in STICKER_SYNONYM_GROUPS:
        g_lower = [g.lower() for g in group]
        if any(lowered == g or lowered in g or g in lowered for g in g_lower):
            for item in g_lower:
                if item not in seen:
                    seen.add(item)
                    expanded.append(item)
    return expanded


class StickerRepo:
    """Manages stolen stickers with strict cost/disk guards (dedup before Vision, cap=300, pin lock)."""

    def __init__(
        self,
        *,
        storage_dir: Path | str,
        vision: VisionPort,
        guard: QQGuard,
        clock: Clock,
        max_items: int = DEFAULT_LIBRARY_CAP,
        max_bytes: int = MAX_STICKER_BYTES,
        storage: Any = None,
    ) -> None:
        self._dir = Path(storage_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._vision = vision
        self._guard = guard
        self._clock = clock
        self._max_items = max_items
        self._max_bytes = max_bytes
        self._storage = storage
        self._by_hash: dict[str, StickerEntry] = {}

    async def load_from_storage(self) -> int:
        if self._storage is None or not hasattr(self._storage, "list_stickers_db"):
            return 0
        try:
            rows = await self._storage.list_stickers_db()
        except Exception as exc:
            logger.warning("Failed to load sticker_library from storage: %s", exc)
            return 0
        loaded = 0
        for row in rows:
            try:
                entry = StickerEntry(**row)
                if Path(entry.local_path).is_file():
                    self._by_hash[entry.sha256] = entry
                    loaded += 1
            except Exception:
                continue
        return loaded

    async def _sync_upsert(self, entry: StickerEntry) -> None:
        if self._storage is None or not hasattr(self._storage, "upsert_sticker"):
            return
        try:
            await self._storage.upsert_sticker(entry)
        except Exception as exc:
            logger.warning("Failed to persist sticker %s to storage: %s", entry.sticker_id, exc)

    def _schedule_upsert(self, entry: StickerEntry) -> None:
        if self._storage is None or not hasattr(self._storage, "upsert_sticker"):
            return
        try:
            asyncio.get_running_loop().create_task(self._sync_upsert(entry))
        except RuntimeError:
            pass

    def _schedule_delete(self, sticker_id: str) -> None:
        if self._storage is None or not hasattr(self._storage, "delete_sticker_db"):
            return
        async def _del() -> None:
            try:
                await self._storage.delete_sticker_db(sticker_id)
            except Exception as exc:
                logger.warning("Failed to delete sticker %s from storage: %s", sticker_id, exc)
        try:
            asyncio.get_running_loop().create_task(_del())
        except RuntimeError:
            pass

    @property
    def max_items(self) -> int:
        return self._max_items

    @property
    def storage_dir(self) -> Path:
        return self._dir

    def count(self) -> int:
        return len(self._by_hash)

    def get_by_hash(self, sha256: str) -> StickerEntry | None:
        return self._by_hash.get(sha256)

    def get_by_id(self, sticker_id: str) -> StickerEntry | None:
        for entry in self._by_hash.values():
            if entry.sticker_id == sticker_id:
                return entry
        return None

    def list_stickers(self, *, query: str = "", tag: str = "") -> list[StickerEntry]:
        q = query.strip().lower()
        t = tag.strip().lower()
        items = list(self._by_hash.values())
        if q:
            items = [
                s
                for s in items
                if q in s.vibe_note.lower()
                or any(q in et.lower() for et in s.emotion_tags)
                or q in s.sticker_id.lower()
            ]
        if t:
            items = [s for s in items if any(t == et.lower() or t in et.lower() for et in s.emotion_tags)]
        items.sort(key=lambda s: (s.pinned, s.vitality, s.created_at), reverse=True)
        return items

    def update_sticker(
        self,
        sticker_id: str,
        *,
        vibe_note: str | None = None,
        emotion_tags: list[str] | None = None,
        pinned: bool | None = None,
    ) -> StickerEntry | None:
        entry = self.get_by_id(sticker_id)
        if entry is None:
            return None
        if vibe_note is not None:
            entry.vibe_note = vibe_note.strip()
        if emotion_tags is not None:
            entry.emotion_tags = [tag.strip() for tag in emotion_tags if tag.strip()]
        if pinned is not None:
            entry.pinned = bool(pinned)
        self._schedule_upsert(entry)
        return entry

    def delete_sticker(self, sticker_id: str) -> bool:
        entry = self.get_by_id(sticker_id)
        if entry is None:
            return False
        self._evict(entry)
        return True

    def find_by_emotion(self, tag: str) -> list[StickerEntry]:
        lowered = tag.strip().lower()
        if not lowered:
            return []
        matches = [
            s
            for s in self._by_hash.values()
            if any(lowered in t.lower() for t in s.emotion_tags) or lowered in s.vibe_note.lower()
        ]
        if not matches:
            synonyms = _expand_emotion_tags(lowered)
            if len(synonyms) > 1:
                matches = [
                    s
                    for s in self._by_hash.values()
                    if any(
                        syn in t.lower() for syn in synonyms for t in s.emotion_tags
                    )
                    or any(syn in s.vibe_note.lower() for syn in synonyms)
                ]
        matches.sort(key=lambda s: (s.pinned, s.vitality), reverse=True)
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
            await self._sync_upsert(existing)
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

        # Enforce capacity limit by evicting lowest-vitality UNPINNED entry & deleting disk file
        while len(self._by_hash) >= self._max_items:
            evictable = [s for s in self._by_hash.values() if not s.pinned]
            if not evictable:
                return None  # All slots pinned; do not evict locked stickers
            victim = min(evictable, key=lambda s: (s.vitality, s.created_at))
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
            pinned=False,
            created_at=self._clock.now(),
        )
        self._by_hash[digest] = entry
        await self._sync_upsert(entry)
        return entry

    def _evict(self, entry: StickerEntry) -> None:
        self._by_hash.pop(entry.sha256, None)
        self._schedule_delete(entry.sticker_id)
        path = Path(entry.local_path)
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
