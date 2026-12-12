"""Media (TTS voice clone, STT, Vision) and Embedding port protocols."""

from typing import Protocol

from pydantic import BaseModel, Field


class TTSResult(BaseModel):
    audio_bytes: bytes
    audio_format: str = "mp3"
    char_count: int = 0  # Tracked for usage metrics only (never dollars)
    segments: int = 1


class STTResult(BaseModel):
    text: str
    language: str = "zh"
    duration_seconds: float = 0.0


class VisionResult(BaseModel):
    description: str
    emotion_tags: list[str] = Field(default_factory=list)
    vibe_note: str = ""
    is_sticker: bool = False


class TTSPort(Protocol):
    async def synthesize(
        self, text: str, *, tone: str = "", speech_rate: int = 0
    ) -> TTSResult: ...


class STTPort(Protocol):
    async def transcribe(self, audio_bytes: bytes, *, filename: str = "voice.ogg") -> STTResult: ...


class VisionPort(Protocol):
    async def analyze_image(
        self, image_bytes: bytes, *, prompt: str = "", for_sticker: bool = False
    ) -> VisionResult: ...


class EmbeddingPort(Protocol):
    """Optional embedding provider; returns None when unconfigured for graceful fallback."""

    @property
    def dimensions(self) -> int: ...

    async def embed(self, text: str) -> list[float] | None: ...
