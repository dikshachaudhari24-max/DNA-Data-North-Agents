from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from dna.testing.models import StrictModel
from dna.testing.test_ir import WidgetSelector


class Observation(StrictModel):
    observation_id: str
    run_id: str
    test_id: str
    action_id: str
    selector: WidgetSelector
    property: str
    actual: Any
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    adapter_id: str
    diagnostics: tuple[str, ...] = ()
    evidence_ref: str | None = None
