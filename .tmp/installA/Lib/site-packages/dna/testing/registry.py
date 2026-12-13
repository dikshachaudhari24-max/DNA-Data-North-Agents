from dna.core.exceptions import DNAError
from dna.testing.interfaces import TestingAdapter


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, TestingAdapter] = {}

    def register(self, adapter: TestingAdapter) -> None:
        if adapter.adapter_id in self._adapters:
            raise DNAError(f"Testing adapter already registered: {adapter.adapter_id}")
        self._adapters[adapter.adapter_id] = adapter

    def get(self, adapter_id: str) -> TestingAdapter:
        try:
            return self._adapters[adapter_id]
        except KeyError as exc:
            raise DNAError(f"No testing adapter registered as {adapter_id}") from exc

    def list_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))
