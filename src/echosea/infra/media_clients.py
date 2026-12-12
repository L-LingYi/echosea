"""Media channel adapters: Volcengine Doubao V3/V1 voice clone TTS (seed-icl-2.0), STT, and Vision."""

import asyncio
import base64
import json
import os
import re
import urllib.request
import uuid
from typing import Any

from echosea.ports.media import STTResult, TTSResult, VisionResult

_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)
_SENTENCE_RE = re.compile(r"(?<=[。！？!?\n])")
_URL_RE = re.compile(r"(?:https?://\S+|www\.\S+)", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_SYNTAX_RE = re.compile(r"[*_~`#>]+")
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0000200D\U0001F1E6-\U0001F1FF]+"
)
_KAOMOJI_PAREN_RE = re.compile(
    r"[（(][^()（）\u4e00-\u9fffA-Za-z0-9]{2,}[)）]"
)
_KAOMOJI_INLINE_RE = re.compile(
    r"(?:>_<|T_T|=_=|\^[_oO\-\.]\^|QAQ|qwq|QwQ|orz|OTZ|XD|:D|:-?\)|:-?\()",
    re.IGNORECASE,
)
_KAOMOJI_SYMBOLS_RE = re.compile(r"[\u2500-\u257F\u25A0-\u25FF°▽ωдД∀◡﹏ಥ╯︵┻━]+")
_REPEAT_PUNCT_RE = re.compile(r"([~～!！?？。.,，…·\-])\1{1,}")
_HAS_SPEAKABLE_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


def sanitize_for_tts(text: str) -> str:
    """Clean chat text for natural TTS: strip URLs, Markdown, Emoji, kaomoji, and noisy punctuation."""
    s = (text or "").strip()
    if not s:
        return ""
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub("", s)
    s = _EMOJI_RE.sub("", s)
    s = _KAOMOJI_PAREN_RE.sub("", s)
    s = _KAOMOJI_INLINE_RE.sub("", s)
    s = _KAOMOJI_SYMBOLS_RE.sub("", s)
    s = _MD_SYNTAX_RE.sub("", s)
    # Turn multi-newlines into a natural spoken pause
    s = re.sub(r"\s*\n+\s*", "，", s)
    # Normalize repeated weird punctuation
    s = _REPEAT_PUNCT_RE.sub(r"\1", s)
    s = re.sub(r"[~～]+", "，", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("，,、;；:：~～-—· ")
    if not _HAS_SPEAKABLE_RE.search(s):
        return ""
    return s


def split_tts_segments(text: str, *, max_chars: int = 120) -> list[str]:
    """Losslessly split long text at natural sentence boundaries for TTS synthesis."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    parts = [p for p in _SENTENCE_RE.split(cleaned) if p]
    segments: list[str] = []
    buf = ""
    for part in parts:
        if len(buf) + len(part) <= max_chars:
            buf += part
        else:
            if buf.strip():
                segments.append(buf.strip())
            if len(part) <= max_chars:
                buf = part
            else:
                for i in range(0, len(part), max_chars):
                    chunk = part[i : i + max_chars].strip()
                    if chunk:
                        segments.append(chunk)
                buf = ""
    if buf.strip():
        segments.append(buf.strip())
    return segments


class DoubaoSeedICLTTS:
    """Volcengine Doubao voice-clone TTS (`seed-icl-2.0`), supporting V3 unidirectional and V1 APIs."""

    def __init__(
        self,
        *,
        endpoint: str = "",
        resource_id: str = "seed-icl-2.0",
        voice_mode: str = "accent_only",
        timeout: float = 30.0,
    ) -> None:
        self._endpoint = (
            endpoint
            or os.getenv("DOUBAO_TTS_ENDPOINT", "").strip()
            or "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
        )
        self._resource_id = os.getenv("DOUBAO_TTS_RESOURCE_ID", "").strip() or resource_id
        self.voice_mode = voice_mode
        self._timeout = timeout
        self.total_chars: int = 0  # Usage tracking in chars only (never dollars)

    async def synthesize(
        self, text: str, *, tone: str = "", speech_rate: int = 0
    ) -> TTSResult:
        cleaned = sanitize_for_tts(text)
        if not cleaned:
            return TTSResult(audio_bytes=b"", char_count=0, segments=0)

        segments = split_tts_segments(cleaned, max_chars=120)
        if not segments:
            return TTSResult(audio_bytes=b"", char_count=0, segments=0)

        clamped_rate = max(-50, min(100, int(speech_rate)))
        clean_tone = (tone or "").strip()

        chunks: list[bytes] = []
        for idx, seg in enumerate(segments):
            # context_texts only applies to the first sentence of a request
            seg_tone = clean_tone if idx == 0 else ""
            audio = await asyncio.to_thread(
                self._call_segment,
                seg,
                tone=seg_tone,
                speech_rate=clamped_rate,
            )
            chunks.append(audio)

        chars = sum(len(s) for s in segments)
        self.total_chars += chars
        return TTSResult(
            audio_bytes=b"".join(chunks),
            audio_format="mp3",
            char_count=chars,
            segments=len(segments),
        )

    def _call_segment(
        self, text: str, *, tone: str = "", speech_rate: int = 0
    ) -> bytes:
        api_key = (os.getenv("DOUBAO_TTS_API_KEY", "") or os.getenv("DOUBAO_TTS_TOKEN", "")).strip()
        voice_type = os.getenv("DOUBAO_TTS_VOICE_TYPE", "").strip()
        app_id = os.getenv("DOUBAO_TTS_APP_ID", "").strip()

        if "/api/v3/tts/" in self._endpoint:
            if not (api_key and voice_type):
                raise RuntimeError("Missing DOUBAO_TTS_API_KEY (or DOUBAO_TTS_TOKEN) / DOUBAO_TTS_VOICE_TYPE")
            return self._call_v3_unidirectional(
                text,
                api_key=api_key,
                speaker=voice_type,
                app_id=app_id,
                tone=tone,
                speech_rate=speech_rate,
            )

        if not (app_id and api_key and voice_type):
            raise RuntimeError("Missing DOUBAO_TTS_APP_ID / DOUBAO_TTS_TOKEN / DOUBAO_TTS_VOICE_TYPE")
        payload: dict[str, Any] = {
            "app": {"appid": app_id, "token": api_key, "cluster": self._resource_id},
            "user": {"uid": "echosea-v3"},
            "audio": {"voice_type": voice_type, "encoding": "mp3", "speed_ratio": 1.0},
            "request": {"reqid": uuid.uuid4().hex, "text": text, "operation": "query"},
        }
        req = urllib.request.Request(
            self._endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer;{api_key}",
                "User-Agent": _UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if int(body.get("code", -1)) != 3000 or not body.get("data"):
            raise RuntimeError(f"Doubao TTS failed: {body.get('message', body)}")
        return base64.b64decode(body["data"])

    def _call_v3_unidirectional(
        self,
        text: str,
        *,
        api_key: str,
        speaker: str,
        app_id: str = "",
        tone: str = "",
        speech_rate: int = 0,
    ) -> bytes:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "X-Api-Resource-Id": self._resource_id,
            "X-Api-Request-Id": str(uuid.uuid4()),
            "User-Agent": _UA,
        }
        if app_id:
            headers["X-Api-App-Key"] = app_id
            headers["X-Api-Access-Key"] = api_key
        else:
            headers["X-Api-Key"] = api_key

        req_params: dict[str, Any] = {
            "text": text,
            "speaker": speaker,
            "audio_params": {
                "format": "mp3",
                "sample_rate": 24000,
                "loudness_rate": 0,
                "speech_rate": int(speech_rate),
            },
        }
        if self._resource_id == "seed-icl-2.0" or speaker.startswith("S_"):
            additions: dict[str, Any] = {"model_type": 4}
            if tone.strip():
                additions["context_texts"] = [tone.strip()]
            req_params["additions"] = json.dumps(additions, ensure_ascii=False)

        payload = {"user": {"uid": "echosea-v3"}, "req_params": req_params}
        req = urllib.request.Request(
            self._endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        audio = bytearray()
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if line.startswith("data:"):
                    line = line[5:].strip()
                if not line or line == "[DONE]" or line.startswith(("event:", ":")):
                    continue
                chunk = json.loads(line)
                code = int(chunk.get("code", 0))
                if code not in (0, 20000000):
                    raise RuntimeError(f"Volcengine V3 TTS error code {code}: {chunk.get('message', '')}")
                if chunk.get("data"):
                    audio.extend(base64.b64decode(chunk["data"]))
        if not audio:
            raise RuntimeError("Volcengine V3 TTS returned empty audio")
        return bytes(audio)


class OpenAICompatVision:
    """Multimodal vision adapter for group image reading and sticker emotion tagging."""

    def __init__(self, *, model: str = "gpt-4o-mini", timeout: float = 15.0) -> None:
        self._model = model
        self._timeout = timeout

    async def analyze_image(
        self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False
    ) -> VisionResult:
        base_url = (os.getenv("ECHOSEA_VISION_BASE_URL") or os.getenv("ECHOSEA_OPENAI_BASE_URL", "")).rstrip("/")
        api_key = os.getenv("ECHOSEA_VISION_API_KEY") or os.getenv("ECHOSEA_OPENAI_API_KEY", "")
        if not base_url or not api_key:
            return VisionResult(description="", is_sticker=False)
        return await asyncio.to_thread(
            self._call_vision, base_url, api_key, image_bytes, prompt, for_sticker
        )

    def _call_vision(
        self, base_url: str, api_key: str, image_bytes: bytes, prompt: str, for_sticker: bool
    ) -> VisionResult:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        instruction = (
            "判断这是不是适合收藏的聊天表情包，返回严格 JSON: "
            '{"description":"画面简述","is_sticker":true/false,"emotion_tags":["标签"],"vibe_note":"使用语境"}'
            if for_sticker
            else (prompt or "用一句话描述图片里的核心内容。")
        )
        payload = {
            "model": self._model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": instruction},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
            "max_tokens": 180,
        }
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": _UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["choices"][0]["message"]["content"] or ""
        if for_sticker:
            try:
                data = json.loads(text.strip().strip("`").removeprefix("json").strip())
                return VisionResult(
                    description=str(data.get("description", "")),
                    emotion_tags=list(data.get("emotion_tags", [])),
                    vibe_note=str(data.get("vibe_note", "")),
                    is_sticker=bool(data.get("is_sticker", False)),
                )
            except Exception:
                pass
        return VisionResult(description=text.strip(), is_sticker=False)


class OpenAICompatSTT:
    """Placeholder Whisper-compatible STT port."""

    async def transcribe(self, audio_bytes: bytes, *, fmt: str = "amr") -> STTResult:
        return STTResult(text="", confidence=0.0)
