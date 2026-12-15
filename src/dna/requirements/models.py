"""Validated requirement contracts with preserved CSV source values."""

from enum import StrEnum
from typing import Any

from pydantic import Field

from dna.services.state import StatePolicy
from dna.testing.models import StrictModel


class RequirementStatus(StrEnum):
    INVALID = "INVALID"
    INCOMPLETE = "INCOMPLETE"
    UNSUPPORTED = "UNSUPPORTED"
    UNRESOLVED = "UNRESOLVED"
    EXECUTABLE = "EXECUTABLE"


class RequirementCategory(StrEnum):
    UI_INTERACTION = "UI_INTERACTION"
    INPUT_VALIDATION = "INPUT_VALIDATION"
    OUTPUT_VERIFICATION = "OUTPUT_VERIFICATION"
    STATE_VERIFICATION = "STATE_VERIFICATION"
    NUMERIC_COMPARISON = "NUMERIC_COMPARISON"
    DATA_VERIFICATION = "DATA_VERIFICATION"
    EXTERNAL_INTEGRATION = "EXTERNAL_INTEGRATION"
    UNSUPPORTED = "UNSUPPORTED"
    UNRESOLVED = "UNRESOLVED"


class Requirement(StrictModel):
    requirement_id: str
    description: str
    source_file: str
    source_row: int = Field(ge=2)
    phase: str | None = None
    module: str = "default"
    group: str | None = None
    priority: str | None = None
    preconditions: tuple[str, ...] = ()
    state_policy: StatePolicy | None = None
    dependencies: tuple[str, ...] = ()
    expected_behavior: str | None = None
    instructions: tuple[dict[str, Any], ...] = ()
    assertions: tuple[dict[str, Any], ...] = ()
    test_cases: tuple[dict[str, Any], ...] = ()
    status: RequirementStatus
    category: RequirementCategory = RequirementCategory.UNRESOLVED
    diagnostics: tuple[str, ...] = ()
    oracle_provenance: str = "user_requirement_csv"
    raw: dict[str, str] = Field(default_factory=dict)
