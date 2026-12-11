"""Single bounded inference entry point shared by all planning services."""

import json
import threading
from typing import Any, TypeVar

from pydantic import TypeAdapter, ValidationError

from dna.core.config import Settings
from dna.llm.exceptions import ModelLimitError, ModelResponseError, ModelUnavailableError
from dna.llm.interfaces import LLMProvider
from dna.llm.models import ModelRequest, ModelResponse
from dna.llm.providers.ollama import OllamaProvider

T = TypeVar("T")


class ModelGateway:
    def __init__(self, settings: Settings, provider: LLMProvider | None = None) -> None:
        self.settings = settings
        self.provider = provider or OllamaProvider(settings)
        self._lock = threading.BoundedSemaphore(settings.llm_max_concurrent_requests)
        self._calls = 0
        self._calls_lock = threading.Lock()

    def status(self) -> Any:
        return self.provider.healthcheck()

    def reset_batch(self) -> None:
        with self._calls_lock:
            self._calls = 0

    @property
    def calls_made(self) -> int:
        with self._calls_lock:
            return self._calls

    def generate(self, request: ModelRequest, schema: type[T]) -> tuple[ModelResponse, T]:
        if not self.settings.llm_enabled:
            raise ModelUnavailableError("Local model planning is disabled by configuration")
        with self._calls_lock:
            if self._calls >= self.settings.llm_max_calls_per_batch:
                raise ModelLimitError("Configured local inference request budget exhausted")
            self._calls += 1
        with self._lock:
            response = self.provider.generate_structured(request)
        try:
            parsed = TypeAdapter(schema).validate_json(response.content, strict=True)
        except (ValidationError, ValueError) as exc:
            raise ModelResponseError(f"Structured model response failed validation: {exc}") from exc
        if not response.complete:
            raise ModelResponseError("Model response was marked incomplete")
        return response, parsed

    @staticmethod
    def json_schema(schema: type[Any]) -> dict[str, Any]:
        return TypeAdapter(schema).json_schema()

    @staticmethod
    def canonical_json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
