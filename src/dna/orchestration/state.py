"""Compact serializable orchestration state and event contracts."""

from datetime import datetime
from typing import Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict


class AgentState(TypedDict):
    run_id: str
    project: str
    requirements: str
    workspace: str
    module: NotRequired[str | None]
    phase: NotRequired[str | None]
    planner: Literal["auto", "ai", "deterministic"]
    stage: str
    status: str
    inspection: NotRequired[dict[str, object]]
    report: NotRequired[dict[str, object]]
    events: list[dict[str, object]]
    planned_ids: NotRequired[list[str]]
    error: NotRequired[str]
    error_stage: NotRequired[str]


class ProgressEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: str
    run_id: str
    type: str
    stage: str
    status: str
    timestamp: datetime
    message: str
    artifact_ref: str | None = None
