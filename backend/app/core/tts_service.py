"""Doubao (Volcengine) TTS Voice Pipeline (v1.1):
- Separates `synthesis_status` (synthesized / fallback_text) from `onebot_status` (pending / accepted / failed).
- Correlates with unified `request_id` and OneBot `onebot_echo` receipt.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import resolve_timezone
from app.models.db import ModelProvider, TTSDelivery
from app.security import decrypt_secret

logger = logging.getLogger(__name__)

EMOTION_SPEED_MAP = {
    "excited": 1.15,
    "happy": 1.08,
    "happy_excited": 1.12,
    "playful": 1.06,
    "sweet": 1.02,
    "tsundere_pout": 1.04,
    "relaxed": 1.0,
    "neutral": 1.0,
    "sleepy": 0.88,
    "sad": 0.9,
    "angry": 1.12,
}

EMOTION_CONTEXT_MAP = {
    "excited": "用兴奋激动、语速略快的语气说",
    "happy": "用轻快开心、带点笑意的语气说",
    "happy_excited": "用非常开心雀跃、带笑意的语气说",
    "playful": "用俏皮调侃、轻松活络的语气说",
    "sweet": "用温柔亲切、自然带笑的语气说",
    "tsundere_pout": "用一点小傲娇、嘴硬心软的语气说",
    "relaxed": "用轻松随和、像平时聊天的语气说",
    "sleepy": "用慵懒轻柔、稍微慢一点的语气说",
    "sad": "用低落委屈、轻声慢语的语气说",
    "angry": "用有点气鼓鼓、带点吐槽感的语气说",
    "neutral": "",
}

_V1_EMOTION_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("兴奋", "激动", "热血", "燃", "惊喜", "惊叹"), "excited"),
    (("开心", "高兴", "偷笑", "轻快", "俏皮", "调侃", "笑", "欢快", "打趣", "得意", "撒娇", "害羞"), "happy"),
    (("委屈", "难过", "伤心", "失落", "叹气", "心疼", "低落", "哭"), "sad"),
    (("生气", "气鼓鼓", "愤怒", "无语", "吐槽", "嫌弃", "傲娇", "怒"), "angry"),
    (("困", "慵懒", "迷糊", "慢", "犯困"), "sleepy"),
    (("温柔", "轻松", "平静", "随和", "安慰", "软", "乖"), "relaxed"),
]

TTS_EMOTION_TAG_RE = re.compile(r"\[([^\[\]]{1,24})\]")

URL_RE = re.compile(r"https?://\S+")
PAREN_ACTION_RE = re.compile(r"[（(][^）)]{1,24}[）)]|\[[^\]]{1,24}\]")
MD_RE = re.compile(r"[*_`#~>]+")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")
CLAUSE_SPLIT_RE = re.compile(r"(?<=[，,、：:—…\s])")

FORCE_TEXT_KEYWORDS = ("别发语音", "不要发语音", "用文字", "打字说", "别用语音")
READ_QUOTE_KEYWORDS = ("用语音", "读一下", "读一遍", "念一下", "念一遍", "朗读", "朗诵")
ANSWER_VOICE_KEYWORDS = (
    "用语音",
    "发语音",
    "语音说",
    "语音回复",
    "语音读",
    "语音念",
    "语音背",
    "发条语音",
    "来段语音",
    "说段语音",
    "读一下",
    "读一遍",
    "再读一遍",
    "念一下",
    "念一遍",
    "再念一遍",
    "朗读",
    "朗诵",
    "念出来",
    "读出来",
    "背给我听",
    "念给我听",
    "读给我听",
)


def detect_voice_intent(text: str, has_reply_quote: bool = False) -> str:
    """Classify user's explicit voice instruction into: force_text | read_quote | answer_voice | default."""
    t = text.strip()
    if any(k in t for k in FORCE_TEXT_KEYWORDS):
        return "force_text"
    if has_reply_quote and any(k in t for k in READ_QUOTE_KEYWORDS):
        return "read_quote"
    if any(k in t for k in ANSWER_VOICE_KEYWORDS):
        return "answer_voice"
    return "default"


def _is_non_emotion_bracket_tag(inner: str) -> bool:
    low = inner.strip().lower()
    return not low or low.startswith(("sticker:", "表情:", "cq:", "分享卡片", "链接预览", "发送表情包"))


def resolve_v1_emotion(tag_or_mood: str | None, fallback: str = "neutral") -> str:
    """Map a Chinese style tag or mood label into a canonical Doubao V1 emotion keyword."""
    raw = (tag_or_mood or "").strip()
    low = raw.lower()
    if low in ("excited", "happy", "relaxed", "neutral", "sleepy", "sad", "angry"):
        return low
    if low in ("happy_excited", "playful", "sweet"):
        return "happy"
    if low == "tsundere_pout":
        return "angry"
    for kws, mapped in _V1_EMOTION_KEYWORDS:
        if any(k in raw for k in kws):
            return mapped
    fb = (fallback or "neutral").strip().lower()
    return fb if fb in ("excited", "happy", "relaxed", "neutral", "sleepy", "sad", "angry") else "neutral"


def resolve_v3_context_text(style_tag: str | None, emotion: str = "neutral") -> str:
    """Build a natural-language Chinese context_texts instruction for Doubao V3 / Seed-ICL 2.0."""
    tag = (style_tag or "").strip()
    if tag and tag.lower() not in EMOTION_CONTEXT_MAP:
        if any(k in tag for k in ("语气", "口吻", "声线", "风格")):
            return tag
        return f"用「{tag}」的语气自然说出来"
    key = (tag or emotion or "neutral").strip().lower()
    return EMOTION_CONTEXT_MAP.get(key, "")


def strip_tts_emotion_tags(text: str) -> str:
    """Remove inline [emotion/style] tags while keeping normal text clean for display or fallback."""
    def _repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        return m.group(0) if _is_non_emotion_bracket_tag(inner) else ""
    out = TTS_EMOTION_TAG_RE.sub(_repl, text or "")
    return re.sub(r"\s+", " ", out).strip()


def parse_tts_emotion_segments(text: str, default_emotion: str = "neutral") -> list[tuple[str | None, str]]:
    """Parse inline '[语气标签]文本' segments BEFORE cleaning strips brackets.
    Returns list of (style_tag_or_None, segment_text).
    """
    raw = (text or "").strip()
    if not raw:
        return []
    matches = [m for m in TTS_EMOTION_TAG_RE.finditer(raw) if not _is_non_emotion_bracket_tag(m.group(1))]
    if not matches:
        return [(None, raw)]

    segments: list[tuple[str | None, str]] = []
    first_start = matches[0].start()
    if first_start > 0:
        prefix = raw[:first_start].strip()
        if prefix:
            segments.append((None, prefix))
    for idx, m in enumerate(matches):
        tag = m.group(1).strip()
        seg_start = m.end()
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        seg_text = raw[seg_start:seg_end].strip()
        if seg_text:
            segments.append((tag, seg_text))
    return segments or [(None, raw)]


def clean_text_for_tts(text: str) -> str:
    """Strip Markdown, links, and parenthetical stage directions before voice synthesis."""
    cleaned = URL_RE.sub("", text)
    cleaned = PAREN_ACTION_RE.sub("", cleaned)
    cleaned = MD_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def max_chars_for_tts(max_duration_seconds: float, speed: float) -> int:
    """Compute the largest character count whose estimated duration never exceeds max_duration_seconds."""
    safe_speed = max(0.1, float(speed))
    limit = max(1, int(max_duration_seconds * 4.2 * safe_speed))
    while limit > 1 and round(max(1.0, limit / (4.2 * safe_speed)), 2) > max_duration_seconds:
        limit -= 1
    return limit


def _pack_pieces(pieces: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if not piece:
            continue
        if len(piece) > max_chars:
            if current.strip():
                chunks.append(current.strip())
                current = ""
            for i in range(0, len(piece), max_chars):
                sub = piece[i : i + max_chars].strip()
                if sub:
                    chunks.append(sub)
            continue
        candidate = f"{current}{piece}"
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current.strip():
                chunks.append(current.strip())
            current = piece.lstrip()
    if current.strip():
        chunks.append(current.strip())
    return chunks


def split_text_for_tts(text: str, max_chars: int) -> list[str]:
    """Split text into sentence-aligned chunks, each within max_chars."""
    stripped = text.strip()
    if not stripped:
        return []
    safe_max = max(1, int(max_chars))
    if len(stripped) <= safe_max:
        return [stripped]

    sentences = [s for s in SENTENCE_SPLIT_RE.split(stripped) if s]
    expanded_pieces: list[str] = []
    for sent in sentences:
        if len(sent) <= safe_max:
            expanded_pieces.append(sent)
        else:
            clauses = [c for c in CLAUSE_SPLIT_RE.split(sent) if c]
            expanded_pieces.extend(clauses)
    return _pack_pieces(expanded_pieces, safe_max)


class DoubaoTTSService:
    """Synthesizes speech via Doubao TTS slot in Model Control Center with automatic text fallback."""

    def __init__(
        self,
        master_key: str,
        max_duration_seconds: float = 45.0,
        max_segments: int = 3,
        synthesizer: Callable[[str, dict[str, Any], float], Awaitable[tuple[bytes, float]]] | None = None,
        daily_char_limit: int = 5000,
        timezone_name: str = "Asia/Shanghai",
    ) -> None:
        self.master_key = master_key
        self.max_duration_seconds = max_duration_seconds
        self.max_segments = max(1, int(max_segments))
        self._synthesizer = synthesizer
        self.daily_char_limit = int(daily_char_limit)
        self.timezone_name = timezone_name

    async def get_today_synthesized_chars(self, session: AsyncSession) -> int:
        tz = resolve_timezone(self.timezone_name)
        now_local = datetime.now(timezone.utc).astimezone(tz)
        start_utc = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        total = (
            await session.execute(
                select(func.coalesce(func.sum(func.length(TTSDelivery.cleaned_text)), 0)).where(
                    TTSDelivery.created_at >= start_utc,
                    TTSDelivery.synthesis_status == "synthesized",
                )
            )
        ).scalar_one()
        return int(total or 0)

    async def synthesize_and_record(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        text: str,
        intent: str = "answer_voice",
        emotion: str = "neutral",
        request_id: str | None = None,
        style_tag: str | None = None,
    ) -> dict[str, Any]:
        resolved_tag = (style_tag or "").strip() or None
        if resolved_tag is None:
            parsed = parse_tts_emotion_segments(text, default_emotion=emotion)
            if parsed and parsed[0][0]:
                resolved_tag = parsed[0][0]
        v1_emotion = resolve_v1_emotion(resolved_tag or emotion, fallback=emotion)
        context_text = resolve_v3_context_text(resolved_tag, emotion=emotion)
        display_fallback = strip_tts_emotion_tags(text) or text
        cleaned = clean_text_for_tts(text)
        speed = EMOTION_SPEED_MAP.get((resolved_tag or "").lower(), EMOTION_SPEED_MAP.get(v1_emotion, EMOTION_SPEED_MAP.get(emotion, 1.0)))
        est_duration = round(max(1.0, len(cleaned) / (4.2 * speed)), 2)
        recorded_emotion = (resolved_tag or emotion or "neutral")[:32]

        delivery = TTSDelivery(
            request_id=request_id,
            scene=scene,
            target_id=target_id,
            intent=intent,
            cleaned_text=cleaned,
            emotion=recorded_emotion,
            speed_ratio=speed,
            duration_seconds=est_duration,
            synthesis_status="pending",
            onebot_status="pending",
            status="pending",
        )
        session.add(delivery)
        await session.flush()

        if not cleaned or est_duration > self.max_duration_seconds:
            delivery.synthesis_status = "fallback_text"
            delivery.onebot_status = "skipped"
            delivery.status = "fallback_text"
            delivery.fallback_reason = (
                "empty_cleaned_text" if not cleaned else f"exceeded_max_duration_{self.max_duration_seconds}s"
            )
            await session.flush()
            return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": delivery.fallback_reason}

        if self.daily_char_limit > 0:
            today_chars = await self.get_today_synthesized_chars(session)
            if today_chars + len(cleaned) > self.daily_char_limit:
                delivery.synthesis_status = "blocked_limit"
                delivery.onebot_status = "skipped"
                delivery.status = "fallback_text"
                delivery.fallback_reason = "tts_daily_char_limit_exceeded"
                await session.flush()
                return {
                    "ok": False,
                    "delivery_id": delivery.id,
                    "fallback_text": display_fallback,
                    "reason": delivery.fallback_reason,
                    "today_chars": today_chars,
                    "limit": self.daily_char_limit,
                }

        stmt = (
            select(ModelProvider)
            .where(ModelProvider.slot == "tts", ModelProvider.is_enabled.is_(True))
            .order_by(ModelProvider.role.desc())
        )
        provider = (await session.execute(stmt)).scalars().first()
        if provider is None and self._synthesizer is None:
            delivery.synthesis_status = "fallback_text"
            delivery.onebot_status = "skipped"
            delivery.status = "fallback_text"
            delivery.fallback_reason = "tts_provider_not_configured"
            await session.flush()
            return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": delivery.fallback_reason}

        t0 = time.perf_counter()
        try:
            if self._synthesizer is not None:
                audio_bytes, actual_duration = await self._synthesizer(cleaned, {"emotion": v1_emotion, "style_tag": resolved_tag, "context_text": context_text}, speed)
            else:
                assert provider is not None
                token = decrypt_secret(provider.api_key_enc, self.master_key)
                audio_bytes, actual_duration = await self._call_doubao_api(provider, token, cleaned, v1_emotion, speed, context_text=context_text)
            if provider is not None:
                provider.last_health_status = "healthy"
                provider.last_health_ms = int((time.perf_counter() - t0) * 1000)
                provider.last_checked_at = datetime.now(timezone.utc)

            if actual_duration > self.max_duration_seconds:
                delivery.synthesis_status = "fallback_text"
                delivery.onebot_status = "skipped"
                delivery.status = "fallback_text"
                delivery.fallback_reason = f"audio_too_long_{actual_duration:.1f}s"
                await session.flush()
                return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": delivery.fallback_reason}

            delivery.duration_seconds = actual_duration
            delivery.synthesis_status = "synthesized"
            delivery.onebot_status = "pending"
            delivery.status = "synthesized"
            await session.flush()
            return {
                "ok": True,
                "delivery_id": delivery.id,
                "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
                "duration_seconds": actual_duration,
                "cleaned_text": cleaned,
                "synthesis_status": "synthesized",
                "style_tag": resolved_tag,
                "context_text": context_text,
            }
        except Exception as exc:
            if provider is not None:
                provider.last_health_status = "error"
                provider.last_health_ms = int((time.perf_counter() - t0) * 1000)
                provider.last_checked_at = datetime.now(timezone.utc)
            logger.warning("Doubao TTS failed, falling back to text: %s (%s)", type(exc).__name__, str(exc)[:120])
            delivery.synthesis_status = "failed"
            delivery.onebot_status = "skipped"
            delivery.status = "fallback_text"
            delivery.fallback_reason = str(exc)
            await session.flush()
            return {"ok": False, "delivery_id": delivery.id, "fallback_text": display_fallback, "reason": str(exc)}

    async def synthesize_segments_and_record(
        self,
        session: AsyncSession,
        scene: str,
        target_id: int,
        text: str,
        intent: str = "answer_voice",
        emotion: str = "neutral",
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Synthesize text into 1..max_segments emotion-aware, sentence-aligned voice chunks with atomic fallback."""
        display_fallback = strip_tts_emotion_tags(text) or text
        cleaned = clean_text_for_tts(text)
        if not cleaned:
            res = await self.synthesize_and_record(
                session=session,
                scene=scene,
                target_id=target_id,
                text=text,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
            )
            return {**res, "segments": [], "segment_count": 0}

        tagged_parts = parse_tts_emotion_segments(text, default_emotion=emotion)
        speed = EMOTION_SPEED_MAP.get(emotion, 1.0)
        chunk_max_chars = max_chars_for_tts(self.max_duration_seconds, speed)

        tagged_chunks: list[tuple[str | None, str]] = []
        for seg_tag, seg_raw in tagged_parts:
            seg_clean = clean_text_for_tts(seg_raw)
            if not seg_clean:
                continue
            seg_v1 = resolve_v1_emotion(seg_tag or emotion, fallback=emotion)
            seg_speed = EMOTION_SPEED_MAP.get(seg_v1, speed)
            seg_max_chars = max_chars_for_tts(self.max_duration_seconds, seg_speed)
            for sub in split_text_for_tts(seg_clean, seg_max_chars):
                tagged_chunks.append((seg_tag, sub))

        # If explicit multi-tag splits slightly exceed max_segments, coalesce trailing same-budget chunks cleanly
        if len(tagged_parts) > 1 and len(tagged_chunks) > self.max_segments:
            merged: list[tuple[str | None, str]] = []
            for t_tag, t_txt in tagged_chunks:
                if len(merged) >= self.max_segments and len(merged[-1][1]) + len(t_txt) <= chunk_max_chars:
                    merged[-1] = (merged[-1][0], f"{merged[-1][1]} {t_txt}".strip())
                else:
                    merged.append((t_tag, t_txt))
            tagged_chunks = merged

        chunks = [c for _, c in tagged_chunks]
        if len(tagged_chunks) <= 1:
            single_tag = tagged_chunks[0][0] if tagged_chunks else None
            res = await self.synthesize_and_record(
                session=session,
                scene=scene,
                target_id=target_id,
                text=text,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
                style_tag=single_tag,
            )
            return {
                **res,
                "segments": [res] if res.get("ok") else [],
                "segment_count": 1,
            }

        if len(chunks) > self.max_segments:
            est_total = round(max(1.0, len(cleaned) / (4.2 * speed)), 2)
            reason = f"exceeded_max_segments_{self.max_segments}({len(chunks)}_segments)"
            delivery = TTSDelivery(
                request_id=request_id,
                scene=scene,
                target_id=target_id,
                intent=intent,
                cleaned_text=cleaned,
                emotion=emotion,
                speed_ratio=speed,
                duration_seconds=est_total,
                synthesis_status="fallback_text",
                onebot_status="skipped",
                status="fallback_text",
                fallback_reason=reason,
            )
            session.add(delivery)
            await session.flush()
            logger.warning("TTS fallback before synthesis: %s (chars=%d)", reason, len(cleaned))
            return {
                "ok": False,
                "delivery_id": delivery.id,
                "fallback_text": display_fallback,
                "reason": reason,
                "segments": [],
                "segment_count": len(chunks),
            }

        if self.daily_char_limit > 0:
            today_chars = await self.get_today_synthesized_chars(session)
            total_batch_chars = sum(len(c) for c in chunks)
            if today_chars + total_batch_chars > self.daily_char_limit:
                est_total = round(max(1.0, len(cleaned) / (4.2 * speed)), 2)
                delivery = TTSDelivery(
                    request_id=request_id,
                    scene=scene,
                    target_id=target_id,
                    intent=intent,
                    cleaned_text=cleaned,
                    emotion=emotion,
                    speed_ratio=speed,
                    duration_seconds=est_total,
                    synthesis_status="blocked_limit",
                    onebot_status="skipped",
                    status="fallback_text",
                    fallback_reason="tts_daily_char_limit_exceeded",
                )
                session.add(delivery)
                await session.flush()
                logger.warning(
                    "TTS blocked by daily char limit: today=%d batch=%d limit=%d",
                    today_chars,
                    total_batch_chars,
                    self.daily_char_limit,
                )
                return {
                    "ok": False,
                    "delivery_id": delivery.id,
                    "fallback_text": display_fallback,
                    "reason": "tts_daily_char_limit_exceeded",
                    "today_chars": today_chars,
                    "limit": self.daily_char_limit,
                    "segments": [],
                    "segment_count": len(chunks),
                }

        segments: list[dict[str, Any]] = []
        for seg_tag, chunk in tagged_chunks:
            seg_res = await self.synthesize_and_record(
                session=session,
                scene=scene,
                target_id=target_id,
                text=chunk,
                intent=intent,
                emotion=emotion,
                request_id=request_id,
                style_tag=seg_tag,
            )
            if not seg_res.get("ok"):
                for prev in segments:
                    prev_row = await session.get(TTSDelivery, prev["delivery_id"])
                    if prev_row is not None:
                        prev_row.onebot_status = "skipped"
                        prev_row.status = "fallback_text"
                await session.flush()
                return {
                    "ok": False,
                    "delivery_id": seg_res["delivery_id"],
                    "fallback_text": display_fallback,
                    "reason": seg_res.get("reason", "segment_synthesis_failed"),
                    "segments": [],
                    "segment_count": len(chunks),
                }
            segments.append(seg_res)

        return {
            "ok": True,
            "delivery_id": segments[0]["delivery_id"],
            "delivery_ids": [s["delivery_id"] for s in segments],
            "audio_b64": segments[0]["audio_b64"],
            "duration_seconds": round(sum(float(s["duration_seconds"]) for s in segments), 2),
            "cleaned_text": cleaned,
            "synthesis_status": "synthesized",
            "segments": segments,
            "segment_count": len(segments),
        }

    async def mark_onebot_receipt(
        self,
        session: AsyncSession,
        delivery_id: int,
        onebot_echo: str | None,
        onebot_status: str,
    ) -> None:
        """Record OneBot acceptance status separately from TTS synthesis status."""
        row = await session.get(TTSDelivery, delivery_id)
        if row is not None:
            row.onebot_echo = onebot_echo
            row.onebot_status = onebot_status
            row.status = "failed" if onebot_status == "failed" else "sent"
            await session.flush()

    @staticmethod
    async def _call_doubao_api(
        provider: ModelProvider,
        api_key: str,
        cleaned_text: str,
        emotion: str,
        speed: float,
        context_text: str = "",
    ) -> tuple[bytes, float]:
        extra = provider.extra_config or {}
        if "/api/v3/tts/" in provider.base_url:
            resource_id = str(extra.get("cluster", "seed-icl-2.0"))
            headers = {
                "X-Api-Key": api_key,
                "X-Api-Resource-Id": resource_id,
                "X-Api-Request-Id": str(uuid.uuid4()),
            }
            eff_speed = float(extra["speed_ratio"]) if extra.get("speed_ratio") is not None else float(speed)
            req_params: dict[str, Any] = {
                "text": cleaned_text,
                "speaker": provider.model_name,
                "audio_params": {
                    "format": "mp3",
                    "sample_rate": 24000,
                    "loudness_rate": int(extra.get("loudness_rate", 0)),
                    "speech_rate": max(-50, min(100, round((eff_speed - 1.0) * 100))),
                },
            }
            additions_obj: dict[str, Any] = {}
            if isinstance(extra.get("additions"), dict):
                additions_obj.update(extra["additions"])
            is_clone_v2 = resource_id == "seed-icl-2.0" or str(provider.model_name or "").startswith("S_")
            if is_clone_v2 and extra.get("enable_clone_v2_model_type", True):
                additions_obj.setdefault("model_type", 4)
            ctx_hint = (context_text or "").strip() or str(extra.get("default_context_text") or "").strip()
            if ctx_hint:
                additions_obj["context_texts"] = [ctx_hint]
            if additions_obj:
                req_params["additions"] = json.dumps(additions_obj, ensure_ascii=False)
            payload = {
                "user": {"uid": "companion_bot"},
                "req_params": req_params,
            }
            audio = bytearray()
            async with httpx.AsyncClient(timeout=provider.timeout_seconds) as client:
                async with client.stream("POST", provider.base_url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        line = line.strip().removeprefix("data:").strip()
                        if line == "[DONE]":
                            break
                        if not line or line.startswith(("event:", ":")):
                            continue
                        chunk = json.loads(line)
                        if chunk.get("code", 0) not in (0, 20000000):
                            raise RuntimeError(f"Volcengine V3 TTS returned code {chunk['code']}")
                        if chunk.get("data"):
                            audio.extend(base64.b64decode(chunk["data"], validate=True))
            if not audio:
                raise RuntimeError("Volcengine V3 TTS returned no audio")
            return bytes(audio), len(cleaned_text) / (4.2 * speed)

        payload = {
            "app": {
                "appid": extra.get("appid", ""),
                "token": api_key,
                "cluster": extra.get("cluster", "volcano_tts"),
            },
            "user": {"uid": "companion_bot"},
            "audio": {
                "voice_type": provider.model_name or extra.get("voice_type", "BV700_V2_streaming"),
                "encoding": "mp3",
                "speed_ratio": speed,
                "emotion": emotion,
            },
            "request": {
                "reqid": uuid.uuid4().hex,
                "text": cleaned_text,
                "operation": "query",
            },
        }
        headers = {"Authorization": f"Bearer;{api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=provider.timeout_seconds) as client:
            resp = await client.post(provider.base_url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            audio_b64 = data.get("data", "")
            if not audio_b64:
                raise RuntimeError(f"Doubao TTS returned no audio data: {data.get('message', 'unknown')}")
            audio_bytes = base64.b64decode(audio_b64)
            duration = float(data.get("addition", {}).get("duration", 0)) / 1000.0
            if duration <= 0:
                duration = round(max(1.0, len(cleaned_text) / (4.2 * speed)), 2)
            return audio_bytes, duration
