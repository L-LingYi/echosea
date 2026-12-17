"""Media channel adapters: Volcengine Doubao V3/V1 voice clone TTS (seed-icl-2.0), STT, and Vision."""

import asyncio
import base64
import json
import logging
import os
import re
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import yaml

from echosea.ports.media import STTResult, TTSResult, VisionResult

logger = logging.getLogger("echosea.media")

_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)
_SENTENCE_RE = re.compile(r"(?<=[。！？!?\n])")
_URL_RE = re.compile(r"(?:https?://\S+|www\.\S+)", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_FACE_TAG_RE = re.compile(r"\[表情:[^\[\]\n]{1,16}\]")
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


def _detect_image_mime(image_bytes: bytes) -> str:
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(image_bytes) >= 12 and image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _extract_json_object(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None


def sanitize_for_tts(text: str) -> str:
    """Clean chat text for natural TTS: strip URLs, Markdown, Emoji, kaomoji, and noisy punctuation."""
    s = (text or "").strip()
    if not s:
        return ""
    s = _FACE_TAG_RE.sub("", s)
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



def _strip_id3v2(data: bytes) -> bytes:
    """Strip leading ID3v2 tag header (including optional footer) from an MP3 chunk."""
    if len(data) < 10 or data[:3] != b"ID3":
        return data
    flags = data[5]
    # Synchsafe 28-bit integer in bytes 6..9
    size = (
        ((data[6] & 0x7F) << 21)
        | ((data[7] & 0x7F) << 14)
        | ((data[8] & 0x7F) << 7)
        | (data[9] & 0x7F)
    )
    end = 10 + size + (10 if (flags & 0x10) else 0)
    return data[end:] if end < len(data) else data


def _strip_id3v1(data: bytes) -> bytes:
    """Strip trailing 128-byte ID3v1 tag if present."""
    if len(data) > 128 and data[-128:-125] == b"TAG":
        return data[:-128]
    return data


def merge_mp3_chunks(chunks: list[bytes]) -> bytes:
    """Safely concatenate MP3 segments without duplicating ID3v2/ID3v1 headers."""
    non_empty = [c for c in chunks if c]
    if not non_empty:
        return b""
    if len(non_empty) == 1:
        return non_empty[0]
    out: list[bytes] = []
    last_idx = len(non_empty) - 1
    for idx, chunk in enumerate(non_empty):
        part = chunk
        if idx > 0:
            part = _strip_id3v2(part)
        if idx < last_idx:
            part = _strip_id3v1(part)
        out.append(part)
    return b"".join(out)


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

        is_v3 = "/api/v3/tts/" in self._endpoint
        seg_max_chars = 450 if is_v3 else 120
        segments = split_tts_segments(cleaned, max_chars=seg_max_chars)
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
            audio_bytes=merge_mp3_chunks(chunks),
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
    """Multimodal vision adapter reading channels.vision from models.yaml with hot-reload & fallback."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        *,
        model: str = "",
        fallback_model: str = "",
        timeout: float | None = None,
    ) -> None:
        if config_path is None:
            config_path = Path(__file__).resolve().parents[3] / "config" / "models.yaml"
        self._config_path = Path(config_path)
        self._override_model = model.strip()
        self._override_fallback = fallback_model.strip()
        self._override_timeout = timeout
        self._cfg: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        """Hot-reload vision channel & provider config from models.yaml."""
        try:
            if self._config_path.exists():
                loaded = yaml.safe_load(self._config_path.read_text(encoding="utf-8"))
                self._cfg = loaded if isinstance(loaded, dict) else {}
        except Exception as exc:
            logger.warning("Failed to reload vision config from %s: %s", self._config_path, exc)

    def _resolve_channel(
        self,
    ) -> tuple[str, str, dict[str, str], list[str], float, float, int, dict[str, Any]]:
        channels = self._cfg.get("channels") or {}
        ch_cfg = channels.get("vision") if isinstance(channels.get("vision"), dict) else {}
        provider_name = str(ch_cfg.get("provider") or "openai_compat").strip()
        providers = self._cfg.get("providers") or {}
        provider = providers.get(provider_name) if isinstance(providers.get(provider_name), dict) else {}

        base_env = str(provider.get("base_url_env") or "ECHOSEA_OPENAI_BASE_URL").strip()
        key_env = str(provider.get("api_key_env") or "ECHOSEA_OPENAI_API_KEY").strip()
        fallback_key_env = str(provider.get("fallback_api_key_env") or "").strip()

        base_url = (
            os.getenv("ECHOSEA_VISION_BASE_URL", "").strip()
            or os.getenv(base_env, "").strip()
            or str(provider.get("default_base_url") or "").strip()
        ).rstrip("/")
        api_key = (
            os.getenv("ECHOSEA_VISION_API_KEY", "").strip()
            or os.getenv(key_env, "").strip()
            or (os.getenv(fallback_key_env, "").strip() if fallback_key_env else "")
        )

        extra_headers: dict[str, str] = {}
        for src in (provider.get("extra_headers"), ch_cfg.get("extra_headers")):
            if isinstance(src, dict):
                for k, v in src.items():
                    extra_headers[str(k)] = str(v)

        primary = self._override_model or str(ch_cfg.get("model") or "glm-5.3-flash").strip()
        fallback = self._override_fallback or str(ch_cfg.get("fallback_model") or "").strip()
        models = [primary] if primary else ["glm-5.3-flash"]
        if fallback and fallback != models[0]:
            models.append(fallback)

        timeout = (
            float(self._override_timeout)
            if self._override_timeout is not None
            else float(ch_cfg.get("timeout_seconds", 20.0))
        )
        temperature = float(ch_cfg.get("temperature", 0.3))
        max_tokens = int(ch_cfg.get("max_tokens", 256))
        extra_body = ch_cfg.get("extra_body") if isinstance(ch_cfg.get("extra_body"), dict) else {}
        return base_url, api_key, extra_headers, models, timeout, temperature, max_tokens, extra_body

    async def analyze_image(
        self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False
    ) -> VisionResult:
        if not image_bytes:
            return VisionResult(description="", is_sticker=False)
        base_url, api_key, extra_headers, models, timeout, temperature, max_tokens, extra_body = (
            self._resolve_channel()
        )
        if not base_url or not api_key:
            logger.warning("[看图] 未配置 Vision 上游地址或 API Key，跳过看图")
            return VisionResult(description="", is_sticker=False)

        last_err: Exception | None = None
        for model_name in models:
            try:
                result = await asyncio.to_thread(
                    self._call_vision,
                    base_url=base_url,
                    api_key=api_key,
                    extra_headers=extra_headers,
                    model=model_name,
                    timeout=timeout,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body=extra_body,
                    image_bytes=image_bytes,
                    prompt=prompt,
                    for_sticker=for_sticker,
                )
                if result.description.strip() or (for_sticker and result.is_sticker):
                    return result
                logger.warning("[看图] 模型 %s 返回空描述，尝试回退", model_name)
            except Exception as exc:
                last_err = exc
                logger.warning("[看图] 模型 %s 调用失败：%s", model_name, exc)
        if last_err is not None:
            logger.warning("[看图] 全部视觉模型失败，放弃本张图片：%s", last_err)
        return VisionResult(description="", is_sticker=False)

    def _call_vision(
        self,
        *,
        base_url: str,
        api_key: str,
        extra_headers: dict[str, str],
        model: str,
        timeout: float,
        temperature: float,
        max_tokens: int,
        extra_body: dict[str, Any],
        image_bytes: bytes,
        prompt: str,
        for_sticker: bool,
    ) -> VisionResult:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        mime = _detect_image_mime(image_bytes)
        instruction = (
            "判断这是不是适合收藏的聊天表情包，返回严格 JSON: "
            '{"description":"画面简述","is_sticker":true/false,"emotion_tags":["标签"],"vibe_note":"使用语境"}'
            if for_sticker
            else (prompt or "用一句简洁自然的中文描述图片里的核心内容和情绪/笑点。")
        )
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": instruction},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        for k, v in extra_body.items():
            payload[k] = v

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": _UA,
        }
        headers.update(extra_headers)
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = str(body["choices"][0]["message"].get("content") or "").strip()
        if for_sticker:
            data = _extract_json_object(text)
            if data is not None:
                return VisionResult(
                    description=str(data.get("description", "")).strip(),
                    emotion_tags=[str(t).strip() for t in (data.get("emotion_tags") or []) if str(t).strip()],
                    vibe_note=str(data.get("vibe_note", "")).strip(),
                    is_sticker=bool(data.get("is_sticker", False)),
                )
        return VisionResult(description=text, is_sticker=False)


class OpenAICompatSTT:
    """Optional Whisper-compatible STT client (gracefully returns empty when unconfigured)."""

    def __init__(
        self,
        *,
        endpoint: str = "",
        api_key: str = "",
        model: str = "",
        timeout: float = 20.0,
    ) -> None:
        self._endpoint = (
            endpoint or os.getenv("STT_API_URL", "").strip()
        )
        self._api_key = (
            api_key or os.getenv("STT_API_KEY", "").strip()
        )
        self._model = model or os.getenv("STT_MODEL", "").strip() or "whisper-1"
        self._timeout = float(timeout)

    @property
    def is_configured(self) -> bool:
        return bool(self._endpoint and self._api_key)

    async def transcribe(self, audio_bytes: bytes, *, fmt: str = "mp3") -> STTResult:
        if not audio_bytes or not self.is_configured:
            return STTResult(text="", confidence=0.0)
        try:
            return await asyncio.to_thread(self._call_stt, audio_bytes, fmt)
        except Exception as exc:
            logger.warning("[语音识别] STT 转写失败，静默降级: %s", exc)
            return STTResult(text="", confidence=0.0)

    def _call_stt(self, audio_bytes: bytes, fmt: str) -> STTResult:
        boundary = f"----EchoSeaSTT{uuid.uuid4().hex}"
        safe_ext = (fmt or "mp3").lstrip(".").lower() or "mp3"
        parts = [
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n'
            f"{self._model}\r\n".encode("utf-8"),
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="voice.{safe_ext}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
            + audio_bytes
            + b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
        body = b"".join(parts)
        req = urllib.request.Request(
            self._endpoint,
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Authorization": f"Bearer {self._api_key}",
                "User-Agent": _UA,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = str(data.get("text") or "").strip()
        return STTResult(text=text, confidence=0.9 if text else 0.0)
