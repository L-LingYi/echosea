"""Multimodal vision cache, rich-media expansion, and background image captioning mixin for CompanionPipeline."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.multimodal_service import compute_dhash, is_sticker_media, resolve_image_phash
from app.models.db import ChatMessage, ImageVisionCache, StickerAsset
from app.models.schemas import GatekeeperDecision, MessageEnvelope

logger = logging.getLogger(__name__)


class BrainMediaMixin:
    """Handles inbound image/sticker/forward/ASR media enrichment and background vision captioning."""

    async def _collect_vision_context(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        decision: GatekeeperDecision,
        prefetched_out: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], list[str], list[str], int]:
        """On-demand vision: decode/cache up to 2 images on direct_pass, stickers/pure-media/attention soft_entry, quoted image, hot sticker, or cache hit."""
        if self.multimodal_service is None:
            return [], [], [], 0

        candidate_items: list[tuple[dict[str, Any], bool]] = [
            (m, False) for m in (envelope.media_meta or []) if m.get("type") in ("image", "mface") and m.get("url")
        ]
        # Include quoted message's image if user replied to an image message
        if envelope.reply_to_msg_id and len(candidate_items) < 2:
            q_stmt = (
                select(ChatMessage.media_meta)
                .where(
                    ChatMessage.message_id == envelope.reply_to_msg_id,
                    ChatMessage.scene == envelope.scene,
                    ChatMessage.is_recalled.is_(False),
                )
                .limit(1)
            )
            q_media = (await session.execute(q_stmt)).scalar_one_or_none() or []
            for m in q_media:
                if isinstance(m, dict) and m.get("type") in ("image", "mface") and m.get("url"):
                    candidate_items.append((m, True))

        candidate_items = candidate_items[:2]
        if not candidate_items:
            return [], [], [], 0

        image_blocks: list[dict[str, Any]] = []
        vision_hints: list[str] = []
        pending_phashes: list[str] = []
        cache_hits = 0
        fetcher = getattr(self.multimodal_service, "image_fetcher", None)
        is_pure_media = not (envelope.raw_text or "").strip()

        for item, is_quoted in candidate_items:
            url = str(item["url"])
            # Check URL match in vision cache first to avoid unnecessary downloads
            cached_by_url = (
                await session.execute(select(ImageVisionCache).where(ImageVisionCache.source_url == url).limit(1))
            ).scalar_one_or_none()
            if cached_by_url is not None and cached_by_url.description:
                if not is_quoted and cached_by_url.phash:
                    item["phash"] = cached_by_url.phash
                vision_hints.append(cached_by_url.description)
                cache_hits += 1
                continue

            allow_decode = decision.action == "direct_pass" or (
                decision.action == "soft_entry"
                and (
                    is_quoted
                    or is_pure_media
                    or is_sticker_media(item)
                    or decision.target == "bot"
                )
            )
            if not allow_decode and decision.action == "soft_entry":
                hot_sticker = (
                    await session.execute(
                        select(StickerAsset)
                        .where(
                            StickerAsset.source_url == url,
                            or_(StickerAsset.appearance_count >= 2, StickerAsset.positive_reactions >= 1),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if hot_sticker is not None or (cached_by_url is not None and cached_by_url.hit_count >= 2):
                    allow_decode = True

            if not allow_decode:
                continue

            phash, img_bytes = await resolve_image_phash(url, timeout=3.0, fetcher=fetcher)
            if img_bytes is not None:
                is_gif = url.lower().endswith(".gif") or img_bytes.startswith((b"GIF87a", b"GIF89a"))
                res = await self.multimodal_service.lookup_or_prepare(session, img_bytes, source_url=url, is_gif=is_gif)
                resolved_phash = str(res.get("phash") or phash)
                if not is_quoted and resolved_phash:
                    item["phash"] = resolved_phash
                if res.get("cache_hit") and res.get("description"):
                    desc_str = str(res["description"])
                    vision_hints.append(desc_str)
                    cache_hits += 1
                    if prefetched_out is not None and desc_str.startswith("图意("):
                        prefetched_out.append({"type": item.get("type", "image"), "url": url, "_prefetched_bytes": img_bytes})
                elif res.get("content_block"):
                    image_blocks.append(res["content_block"])
                    pending_phashes.append(resolved_phash)
                    if prefetched_out is not None:
                        prefetched_out.append({"type": item.get("type", "image"), "url": url, "_prefetched_bytes": img_bytes})
            else:
                cached_by_hash = (
                    await session.execute(select(ImageVisionCache).where(ImageVisionCache.phash == phash).limit(1))
                ).scalar_one_or_none()
                if cached_by_hash is not None and cached_by_hash.description:
                    if not is_quoted:
                        item["phash"] = phash
                    vision_hints.append(cached_by_hash.description)
                    cache_hits += 1

        return image_blocks, vision_hints, pending_phashes, cache_hits

    async def _expand_inbound_rich_media(
        self,
        session: AsyncSession,
        envelope: MessageEnvelope,
        request_id: str | None = None,
    ) -> None:
        """Decode merged forward messages (`forward`) & inbound voice records (`record`) into raw_text/media_meta."""
        if not envelope.media_meta:
            return
        extra_bits: list[str] = []
        for item in envelope.media_meta:
            if not isinstance(item, dict):
                continue
            mtype = item.get("type")
            if mtype == "forward" and item.get("id") and not item.get("resolved"):
                try:
                    nodes = await self.adapter.get_forward_msg(str(item["id"]), max_depth=2, max_items=6)
                    item["resolved"] = True
                    if nodes:
                        item["nodes"] = nodes
                        preview = " | ".join(f"{n['sender']}: {n['text']}" for n in nodes[:5])
                        extra_bits.append(f"[合并转发 {len(nodes)}条: {preview[:260]}]")
                    else:
                        extra_bits.append("[合并转发消息]")
                except Exception as exc:
                    logger.debug("Forward expand skipped: %s", exc)
            elif mtype == "record" and not item.get("transcript"):
                rec_url = str(item.get("url") or "").strip()
                if not rec_url and item.get("file"):
                    try:
                        rec_url = (await self.adapter.get_record_url(str(item["file"]))) or ""
                        if rec_url:
                            item["url"] = rec_url
                    except Exception:
                        rec_url = ""
                transcript: str | None = None
                if rec_url and self.asr_service is not None:
                    try:
                        transcript = await self.asr_service.transcribe_url(
                            session, rec_url, filename=str(item.get("file") or "voice.mp3"), request_id=request_id
                        )
                    except Exception as exc:
                        logger.debug("Cloud ASR failed: %s", exc)
                if transcript:
                    item["transcript"] = transcript
                    extra_bits.append(f"[语音内容: {transcript}]")
                else:
                    extra_bits.append("[发来一条语音消息]")
        if extra_bits:
            prefix = (envelope.raw_text or "").strip()
            envelope.raw_text = f"{prefix} {' '.join(extra_bits)}".strip()

    def _schedule_background_image_caption(
        self,
        img_items: list[dict[str, Any]],
        overwrite_fallback: bool = False,
    ) -> None:
        if self._session_factory is None or self.multimodal_service is None:
            return
        task = asyncio.create_task(
            self.caption_image_items(img_items, overwrite_fallback=overwrite_fallback),
            name="bg_image_caption",
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def caption_image_items(
        self,
        img_items: list[dict[str, Any]],
        session: AsyncSession | None = None,
        overwrite_fallback: bool = False,
    ) -> int:
        """Download and generate concise 15-30 char captions into ImageVisionCache (dHash deduped)."""
        if self.multimodal_service is None:
            return 0
        if session is None and self._session_factory is None:
            return 0

        async def _run(s: AsyncSession) -> int:
            fetcher = getattr(self.multimodal_service, "image_fetcher", None)
            captioned = 0
            for item in img_items[:2]:
                url = str(item.get("url") or "").strip()
                prefetched = item.get("_prefetched_bytes")
                if not url and not isinstance(prefetched, (bytes, bytearray)):
                    continue
                if url:
                    existing = (
                        await s.execute(select(ImageVisionCache).where(ImageVisionCache.source_url == url).limit(1))
                    ).scalar_one_or_none()
                    if existing is not None and existing.description:
                        if not overwrite_fallback or not existing.description.startswith("图意("):
                            continue
                if isinstance(prefetched, (bytes, bytearray)) and prefetched:
                    img_bytes: bytes | None = bytes(prefetched)
                    try:
                        ph_check = compute_dhash(img_bytes)
                    except Exception:
                        ph_check = ""
                else:
                    ph_check, img_bytes = await resolve_image_phash(url, timeout=3.0, fetcher=fetcher)
                if img_bytes is None:
                    continue
                if ph_check:
                    existing_ph = (
                        await s.execute(select(ImageVisionCache).where(ImageVisionCache.phash == ph_check).limit(1))
                    ).scalar_one_or_none()
                    if existing_ph is not None and existing_ph.description:
                        if url and existing_ph.source_url != url:
                            existing_ph.source_url = url
                            await s.flush()
                        if not overwrite_fallback or not existing_ph.description.startswith("图意("):
                            continue
                is_gif = url.lower().endswith(".gif") or img_bytes.startswith((b"GIF87a", b"GIF89a"))
                prep = await self.multimodal_service.lookup_or_prepare(
                    s, img_bytes, source_url=url, is_gif=is_gif, force_prepare=overwrite_fallback, max_edge=640
                )
                if prep.get("cache_hit") and prep.get("description"):
                    if not overwrite_fallback or not str(prep["description"]).startswith("图意("):
                        continue
                block = prep.get("content_block")
                if not block:
                    continue
                caption_sys_prompt = (
                    "你是动态表情包摘要助手。这张3×3拼接图是同一个动态GIF按时间抽取的多帧，不是九宫格拼图。请用15-30字概括角色动作、表情情绪与配文，只输出一句话，不要提九宫格或拼接。"
                    if prep.get("is_gif_grid")
                    else "你是图片摘要助手。用15-30字客观概括图片内容（如游戏界面、聊天截图、表情包等），只输出一句话摘要，不要多余解释。"
                )
                try:
                    comp = await self.model_hub.chat_complete(
                        session=s,
                        slot="main_brain",
                        messages=[
                            {
                                "role": "system",
                                "content": caption_sys_prompt,
                            },
                            {"role": "user", "content": [block]},
                        ],
                        temperature=0.2,
                        max_tokens=120,
                        source="vision_caption",
                        disable_thinking=True,
                    )
                    summary = ((comp.content or "").strip().splitlines() or [""])[0][:80]
                    if summary:
                        await self.multimodal_service.save_vision_description(s, str(prep["phash"]), summary)
                        captioned += 1
                except Exception as exc:
                    logger.debug("Background image caption failed for %s: %s", url, exc)
            return captioned

        async with self._bg_caption_sem:
            try:
                if session is not None:
                    return await _run(session)
                async with self._session_factory() as bg_session:
                    count = await _run(bg_session)
                    await bg_session.commit()
                    return count
            except Exception as exc:
                logger.debug("Background image caption task failed: %s", exc)
                return 0
