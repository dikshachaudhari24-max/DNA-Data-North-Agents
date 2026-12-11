"""Strict JSON contract for model-proposed planning instructions."""

from typing import Literal

from pydantic import Field

from dna.testing.models import StrictModel
from dna.testing.test_ir import ActionType


class CandidateStep(StrictModel):
    action: ActionType
    target_ref: str = Field(pattern=r"^W[0-9]{3}$")
    value: str | None = None
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)


class CandidateRequirement(StrictModel):
    requirement_id: str = Field(min_length=1, max_length=120)
    status: Literal["ready", "unresolved"]
    interpretation: str = Field(default="", max_length=500)
    missing_information: tuple[str, ...] = Field(default=(), max_length=12)
    steps: tuple[CandidateStep, ...] = Field(default=(), min_length=0, max_length=32)
    assertion_refs: tuple[str, ...] = Field(default=(), max_length=32)


class CandidateResponse(StrictModel):
    application_observations: tuple[str, ...] = Field(default=(), max_length=8)
    requirements: tuple[CandidateRequirement, ...] = Field(min_length=1, max_length=3)


class InferenceCheck(StrictModel):
    ok: bool
