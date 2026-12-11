"""Typed, bounded contracts for local inference."""

from typing import Any
from uuid import uuid4

from pydantic import Field

from dna.testing.models import StrictModel


class ModelRequest(StrictModel):
    request_id: str = Field(default_factory=lambda: uuid4().hex)
    task: str = Field(min_length=1, max_length=80)
    prompt_version: str = Field(min_length=1, max_length=40)
    system_prompt: str = Field(min_length=1, max_length=8000)
    user_context: str = Field(min_length=1, max_length=100_000)
    output_schema: dict[str, Any]
    context_budget: int = Field(ge=256, le=8192)
    output_budget: int = Field(ge=32, le=2048)
    thinking: bool = False
    timeout_seconds: float = Field(gt=0, le=600)


class ModelResponse(StrictModel):
    request_id: str
    provider: str = "ollama"
    model: str
    content: str
    complete: bool
    finish_reason: str | None = None
    prompt_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    diagnostics: tuple[str, ...] = ()


class ModelStatus(StrictModel):
    server_available: bool
    model_available: bool
    provider: str
    endpoint: str
    configured_model: str
    installed_models: tuple[str, ...] = ()
    parameter_size: str | None = None
    quantization: str | None = None
    context_length: int | None = None
    loaded_context_length: int | None = None
    gpu_memory_bytes: int | None = None
    runtime_backend: str | None = None
    thinking_supported: bool | None = None
    local_only: bool
    cloud_disabled: bool | None = None
    sdk_available: bool
    warning: str | None = None
