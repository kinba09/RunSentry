from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Message(StrictModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str


class GenerationRequest(StrictModel):
    model: str
    messages: tuple[Message, ...]
    temperature: float = Field(default=0, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1)
    response_schema: dict[str, Any] | None = None
    timeout_seconds: float = Field(default=60, ge=1, le=600)


class GenerationResponse(StrictModel):
    text: str
    model: str
    response_id: str | None = None
    finish_reason: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)


class ProviderError(RuntimeError):
    pass


class ModelProvider(Protocol):
    async def generate(self, request: GenerationRequest) -> GenerationResponse: ...

    async def embed(self, texts: list[str], model: str) -> list[list[float]]: ...
