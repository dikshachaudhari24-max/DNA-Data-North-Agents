"""Structured event construction used by executed graph nodes."""

from datetime import UTC, datetime
from uuid import uuid4

from dna.orchestration.state import ProgressEvent


def event(
    run_id: str,
    event_type: str,
    stage: str,
    message: str,
    ref: str | None = None,
    *,
    status: str = "completed",
) -> dict[str, object]:
    return ProgressEvent(
        event_id=f"evt_{uuid4().hex}",
        run_id=run_id,
        type=event_type,
        stage=stage,
        status=status,
        timestamp=datetime.now(UTC),
        message=message,
        artifact_ref=ref,
    ).model_dump(mode="json")
