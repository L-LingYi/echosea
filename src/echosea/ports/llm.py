"""Four-channel brain model router port."""

from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field


class BrainChannel(StrEnum):
    SUBCONSCIOUS = "subconscious"
    MAIN = "main"
    DREAM = "dream"
    MEDIA = "media"


class LLMRequest(BaseModel):
    channel: BrainChannel
    system_prompt: str
    user_prompt: str
    max_tokens: int = 256
    temperature: float = 0.7
    expect_json: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    text: str
    parsed_json: dict[str, Any] | None = None
    model_used: str = ""
    finish_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0


class BrainRouter(Protocol):
    async def complete(self, request: LLMRequest) -> LLMResponse: ...
