"""Provider interface intentionally isolated from testing-engine contracts."""

from typing import Protocol

from dna.llm.models import ModelRequest, ModelResponse, ModelStatus


class LLMProvider(Protocol):
    def healthcheck(self) -> ModelStatus: ...

    def generate_structured(self, request: ModelRequest) -> ModelResponse: ...
