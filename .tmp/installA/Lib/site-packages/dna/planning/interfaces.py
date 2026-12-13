"""Stable planner boundary for deterministic and future model-based planners."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from dna.planning.planner import PlanningResult
from dna.requirements.loader import RequirementSet


@dataclass(frozen=True)
class PlanningScope:
    phase: str | None = None
    module: str | None = None
    requirement_ids: tuple[str, ...] = ()
    priority: str | None = None
    group: str | None = None


class TestPlanner(Protocol):
    """Candidate plans from any producer must pass the shared oracle and Test IR checks."""

    def plan(
        self, project: Path, requirements: RequirementSet, scope: PlanningScope
    ) -> PlanningResult: ...
