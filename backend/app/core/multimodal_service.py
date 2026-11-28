"""Multimodal Vision Service: Perceptual Hash (dHash) dedup cache & 3x3 GIF frame-extraction grid."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import httpx
from PIL import Image
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.web_perception_service import _is_public_http_url
from app.models.db import ImageVisionCache

logger = logging.getLogger(__name__)
MAX_VISION_IMAGE_BYTES = 5 * 1024 * 1024
_GENERIC_MEDIA_SUMMARIES = {"[图片]", "[动画表情]", "[表情]", "[表情包]"}
_VISION_HTTP_HEADERS = {
    "User-Agent": "EchoSea-Vision/1.6",
    "Accept": "image/*,*/*;q=0.8",
}


def is_sticker_media(item: Any) -> bool:
    """Return True when a media_meta entry represents a QQ sticker (mface, non-zero sub_type, sticker summary, or GIF)."""
    if not isinstance(item, dict) or item.get("type") not in ("image", "mface"):
        return False
    if item.get("type") == "mface":
        return True
    sub_type = item.get("sub_type", item.get("subType"))
    summary = str(item.get("summary") or "")
    fname = str(item.get("file") or "").lower()
    if sub_type is not None and str(sub_type).strip() != "":
        return str(sub_type).strip() != "0" or "表情" in summary or fname.endswith(".gif")
    return "表情" in summary or fname.endswith(".gif")


def _detect_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def deterministic_url_hash(url: str, prefix: str = "url") -> str:
    """Return a deterministic 16-hex SHA256 digest tag for URL fallback deduplication."""
    digest = hashlib.sha256((url or "").encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


async def download_image_bytes(
    url: str,
    timeout: float = 4.5,
    max_bytes: int = MAX_VISION_IMAGE_BYTES,
    fetcher: Callable[[str], Awaitable[bytes | None]] | None = None,
) -> bytes | None:
    """Fetch image bytes safely with SSRF validation, transient retry, strict timeout, and size cap."""
    clean_url = (url or "").strip()
    if not clean_url:
        return None
    if fetcher is not None:
        try:
            data = await fetcher(clean_url)
            if data and len(data) <= max_bytes:
                return data
        except Exception as exc:
            logger.debug("Custom image fetcher failed for %s: %s", clean_url, exc)
        return None
    if not _is_public_http_url(clean_url):
        logger.debug("Blocked non-public image URL: %s", clean_url)
        return None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                async with client.stream("GET", clean_url, headers=_VISION_HTTP_HEADERS) as resp:
                    if resp.status_code >= 400:
                        return None
                    cl = resp.headers.get("content-length")
                    if cl and cl.isdigit() and int(cl) > max_bytes:
                        return None
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes(65536):
                        total += len(chunk)
                        if total > max_bytes:
                            return None
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    return data or None
        except (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError) as exc:
            if attempt == 0:
                await asyncio.sleep(0.2)
                continue
            logger.debug("Image download failed after retry for %s [%s]: %s", clean_url, type(exc).__name__, exc)
            return None
        except Exception as exc:
            logger.debug("Image download failed for %s [%s]: %s", clean_url, type(exc).__name__, exc)
            return None
    return None


def _prepare_static_image_bytes(
    image_bytes: bytes,
    max_edge: int = 768,
    max_raw_bytes: int = 262144,
) -> tuple[bytes, str]:
    """Resize large screenshots/photos to reduce vision token/latency overhead while keeping small images intact."""
    raw_mime = _detect_image_mime(image_bytes)
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            w, h = img.size
            if max(w, h) <= max_edge and len(image_bytes) <= max_raw_bytes:
                return image_bytes, raw_mime
            work = img.copy()
            if max(w, h) > max_edge:
                work.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            if work.mode in ("RGBA", "LA") or (work.mode == "P" and "transparency" in work.info):
                rgba = work.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg
            else:
                rgb = work.convert("RGB")
            out = io.BytesIO()
            rgb.save(out, format="JPEG", quality=82, optimize=True)
            return out.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, raw_mime


async def resolve_image_phash(
    url: str,
    timeout: float = 3.0,
    fetcher: Callable[[str], Awaitable[bytes | None]] | None = None,
) -> tuple[str, bytes | None]:
    """Download image bytes safely and compute real dHash; fallback to deterministic SHA256 on failure."""
    data = await download_image_bytes(url, timeout=timeout, fetcher=fetcher)
    if data:
        try:
            return compute_dhash(data), data
        except Exception as exc:
            logger.debug("compute_dhash failed for %s: %s", url, exc)
    return deterministic_url_hash(url, prefix="url"), None


def compute_dhash(image_bytes: bytes, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash (dHash) hex string for perceptual deduplication."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
        pixels = list(gray.getdata())
        bits = 0
        for row in range(hash_size):
            row_start = row * (hash_size + 1)
            for col in range(hash_size):
                bits <<= 1
                if pixels[row_start + col] > pixels[row_start + col + 1]:
                    bits |= 1
        return f"{bits:0{hash_size * hash_size // 4}x}"


def hamming_distance(hash_a: str, hash_b: str) -> int:
    """Return Hamming distance between two hex dHashes."""
    if not hash_a or not hash_b or len(hash_a) != len(hash_b):
        return 64
    try:
        return (int(hash_a, 16) ^ int(hash_b, 16)).bit_count()
    except ValueError:
        return 64


def stitch_gif_3x3_grid(gif_bytes: bytes, tile_size: int = 160) -> tuple[bytes, int]:
    """Extract up to 9 evenly-spaced frames from an animated GIF and stitch into a 3x3 JPEG collage."""
    with Image.open(io.BytesIO(gif_bytes)) as img:
        n_frames = getattr(img, "n_frames", 1)
        if n_frames <= 1:
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=85)
            return buf.getvalue(), 1

        sample_count = min(9, n_frames)
        if sample_count == 1:
            indices = [0]
        else:
            indices = [round(i * (n_frames - 1) / (sample_count - 1)) for i in range(sample_count)]

        grid = Image.new("RGB", (tile_size * 3, tile_size * 3), (245, 245, 245))
        for idx, frame_no in enumerate(indices):
            img.seek(frame_no)
            frame = img.convert("RGB").resize((tile_size, tile_size), Image.Resampling.LANCZOS)
            row, col = divmod(idx, 3)
            grid.paste(frame, (col * tile_size, row * tile_size))

        out = io.BytesIO()
        grid.save(out, format="JPEG", quality=85)
        return out.getvalue(), sample_count


class MultimodalService:
    """Prepares images & 3x3 GIF collages for native multimodal LLMs with dHash vision caching."""

    def __init__(self, image_fetcher: Callable[[str], Awaitable[bytes | None]] | None = None) -> None:
        self.image_fetcher = image_fetcher

    async def lookup_or_prepare(
        self,
        session: AsyncSession,
        image_bytes: bytes,
        source_url: str = "",
        is_gif: bool = False,
        force_prepare: bool = False,
        max_edge: int = 768,
    ) -> dict[str, Any]:
        phash = compute_dhash(image_bytes)
        stmt = select(ImageVisionCache).where(ImageVisionCache.phash == phash)
        cached = (await session.execute(stmt)).scalar_one_or_none()
        if cached is None and not force_prepare:
            recent_rows = (
                await session.execute(
                    select(ImageVisionCache.id, ImageVisionCache.phash)
                    .where(ImageVisionCache.description != "")
                    .order_by(ImageVisionCache.last_used_at.desc())
                    .limit(500)
                )
            ).all()
            for row_id, row_phash in recent_rows:
                if hamming_distance(row_phash, phash) <= 4:
                    cached = await session.get(ImageVisionCache, row_id)
                    break

        if not force_prepare and cached is not None and cached.description:
            cached.hit_count += 1
            cached.last_used_at = datetime.now(timezone.utc)
            if source_url:
                cached.source_url = source_url
            await session.flush()
            return {
                "cache_hit": True,
                "phash": cached.phash or phash,
                "description": cached.description,
                "content_block": None,
            }

        frames_sampled = 1
        payload_bytes = image_bytes
        effective_gif = bool(is_gif) or image_bytes.startswith((b"GIF87a", b"GIF89a"))
        if effective_gif:
            payload_bytes, frames_sampled = stitch_gif_3x3_grid(image_bytes)
            mime_type = "image/jpeg"
        else:
            payload_bytes, mime_type = _prepare_static_image_bytes(image_bytes, max_edge=max_edge)

        b64 = base64.b64encode(payload_bytes).decode("ascii")
        if cached is None:
            now_utc = datetime.now(timezone.utc)
            bind = session.get_bind() if hasattr(session, "get_bind") else None
            dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
            is_grid_flag = effective_gif and frames_sampled > 1
            if dialect_name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert as pg_insert

                up_stmt = pg_insert(ImageVisionCache).values(
                    phash=phash,
                    source_url=source_url,
                    is_gif_grid=is_grid_flag,
                    description="",
                    hit_count=1,
                    created_at=now_utc,
                    last_used_at=now_utc,
                )
                set_clause: dict[str, Any] = {
                    "hit_count": ImageVisionCache.hit_count + 1,
                    "last_used_at": now_utc,
                }
                if source_url:
                    set_clause["source_url"] = source_url
                await session.execute(up_stmt.on_conflict_do_update(index_elements=["phash"], set_=set_clause))
                await session.flush()
                cached = (await session.execute(stmt)).scalar_one_or_none()
            else:
                from sqlalchemy.exc import IntegrityError

                try:
                    async with session.begin_nested():
                        cached = ImageVisionCache(
                            phash=phash,
                            source_url=source_url,
                            is_gif_grid=is_grid_flag,
                            description="",
                        )
                        session.add(cached)
                        await session.flush()
                except IntegrityError:
                    cached = (await session.execute(stmt)).scalar_one_or_none()
                    if cached is not None:
                        cached.hit_count += 1
                        cached.last_used_at = now_utc
                        if source_url:
                            cached.source_url = source_url
                        await session.flush()
        elif source_url and cached.source_url != source_url:
            cached.source_url = source_url
            await session.flush()

        return {
            "cache_hit": False,
            "phash": phash,
            "is_gif_grid": effective_gif and frames_sampled > 1,
            "frames_sampled": frames_sampled,
            "content_block": {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{b64}"},
            },
        }

    async def save_vision_description(self, session: AsyncSession, phash: str, description: str) -> None:
        stmt = select(ImageVisionCache).where(ImageVisionCache.phash == phash)
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is not None:
            row.description = description.strip()
            row.last_used_at = datetime.now(timezone.utc)
            await session.flush()

    @staticmethod
    async def resolve_media_hints_map(
        session: AsyncSession,
        media_lists: list[list[dict[str, Any]] | None],
    ) -> dict[str, str]:
        """Batch-lookup cached vision descriptions by source_url and phash for L1/Gatekeeper history."""
        urls: list[str] = []
        phashes: list[str] = []
        for items in media_lists:
            for m in items or []:
                if isinstance(m, dict) and m.get("type") in ("image", "mface"):
                    if m.get("url"):
                        urls.append(str(m["url"]))
                    if m.get("phash"):
                        phashes.append(str(m["phash"]))
        if not urls and not phashes:
            return {}
        unique_urls = list(dict.fromkeys(urls))
        unique_phashes = list(dict.fromkeys(phashes))
        conds = []
        if unique_urls:
            conds.append(ImageVisionCache.source_url.in_(unique_urls))
        if unique_phashes:
            conds.append(ImageVisionCache.phash.in_(unique_phashes))
        rows = (
            await session.execute(
                select(ImageVisionCache.source_url, ImageVisionCache.phash, ImageVisionCache.description).where(
                    or_(*conds)
                )
            )
        ).all()
        result: dict[str, str] = {}
        for u, ph, d in rows:
            desc = str(d or "").strip()
            if not desc:
                continue
            if u:
                result[str(u)] = desc
            if ph:
                result[f"phash:{ph}"] = desc
        return result

    @staticmethod
    def format_media_placeholder(
        media_meta: list[dict[str, Any]] | None,
        url_desc_map: dict[str, str] | None = None,
    ) -> str:
        """Render media_meta into concise text tags like '[表情包: ...]' or '[图片: ...]'."""
        if not media_meta:
            return ""
        parts: list[str] = []
        desc_map = url_desc_map or {}
        for m in media_meta[:3]:
            if not isinstance(m, dict):
                continue
            mtype = m.get("type")
            if mtype in ("image", "mface"):
                ph = str(m.get("phash") or "")
                url = str(m.get("url") or "")
                desc = (desc_map.get(f"phash:{ph}", "") if ph else "") or desc_map.get(url, "")
                desc = desc.strip()
                sticker = is_sticker_media(m)
                if desc:
                    label = "表情包" if sticker else "图片"
                    parts.append(f"[{label}: {desc[:48]}]")
                elif sticker:
                    summary = str(m.get("summary") or "").strip()
                    if summary and summary not in _GENERIC_MEDIA_SUMMARIES:
                        parts.append(f"[表情包 {summary}]")
                    else:
                        parts.append("[表情包]")
                else:
                    parts.append("[图片]")
            elif mtype == "face":
                parts.append("[QQ表情]")
        return " ".join(parts)
