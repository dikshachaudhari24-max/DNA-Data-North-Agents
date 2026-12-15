"""Run the DNA stdio MCP server. Protocol output is reserved for MCP."""

import asyncio
import hmac
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from dna.planning.desktop import DesktopBatch
from dna.project.inspector import inspect_project
from dna.security.path_guard import ensure_within
from dna.services import desktop

mcp = FastMCP(
    "dna-local-testing", instructions="Restricted local DNA Qt testing tools", log_level="ERROR"
)


def _context(run_id: str) -> tuple[Path, Path | None]:
    if not re.fullmatch(r"agent_[0-9a-f]{32}", run_id):
        raise ValueError("Unauthorized run identifier")
    if os.environ.get("DNA_MCP_RUN_ID") != run_id:
        raise ValueError("Tool authorization does not match this run")
    project_value = os.environ.get("DNA_MCP_PROJECT")
    requirements_value = os.environ.get("DNA_MCP_REQUIREMENTS")
    if not project_value or (not requirements_value and not os.environ.get("DNA_DESKTOP_AUTH")):
        raise ValueError("Approved run context is unavailable")
    raw_project = Path(project_value)
    if not requirements_value:
        if not raw_project.is_absolute() or raw_project.is_symlink() or not raw_project.is_dir():
            raise ValueError("Invalid project")
        return ensure_within(raw_project, raw_project.parent).resolve(strict=True), None
    raw_requirements = Path(requirements_value)
    if not raw_project.is_absolute() or not raw_requirements.is_absolute():
        raise ValueError("Approved paths must be absolute")
    if raw_project.is_symlink() or raw_requirements.is_symlink():
        raise ValueError("Symlinked run inputs are not authorized")
    project = ensure_within(raw_project, raw_project.parent).resolve(strict=True)
    requirements = ensure_within(raw_requirements, raw_requirements.parent).resolve(strict=True)
    if not project.is_dir() or not requirements.is_file():
        raise ValueError("Approved project or requirements input is invalid")
    return project, requirements


def _emit_event(stage: str, status: str, message: str) -> None:
    """Write one bounded, non-sensitive trace event on stderr only."""
    print(
        "DNA_EVENT "
        + json.dumps(
            {"stage": stage, "status": status, "message": message[:300]},
            separators=(",", ":"),
        ),
        file=sys.stderr,
        flush=True,
    )


@mcp.tool()
def inspect_application(run_id: str, process_id: int | None = None) -> dict[str, object]:
    """Inspect the application approved for the current run."""
    project, _ = _context(run_id)
    if "DNA_DESKTOP_AUTH" in os.environ:
        facts = desktop.capabilities(project)
        if process_id is not None:
            from dna.analysis.context import build_application_context

            runtime = desktop.inspect_project_runtime(project, process_id)
            facts["application_context"] = build_application_context(project, facts, runtime)
        return facts
    if process_id is not None:
        raise ValueError("Runtime inspection requires an approved desktop review")
    inventory = inspect_project(project)
    return inventory.to_dict()


@mcp.tool()
async def execute_requirement_batch(
    run_id: str,
    planner: str = "auto",
    module: str | None = None,
    phase: str | None = None,
    desktop_batch: dict[str, Any] | None = None,
) -> dict[str, object]:
    """Plan and execute one bounded requirement batch using DNA's protected services."""
    project, requirements = _context(run_id)
    if planner not in {"auto", "ai", "deterministic"}:
        raise ValueError("Unsupported planner mode")
    if desktop_batch is None:
        return {
            "operation_status": "BLOCKED",
            "requirement_results": [],
            "diagnostics": [
                "Desktop execution requires a reviewed dashboard run. Source staging is disabled."
            ],
        }
    batch = DesktopBatch.model_validate(desktop_batch, strict=True)
    expected = os.environ.get("DNA_DESKTOP_AUTH", "")
    if (
        not hmac.compare_digest(expected, batch.authorization())
        or module
        or phase
        or os.environ.get("DNA_DESKTOP_USED") == run_id
    ):
        raise ValueError("Unauthorized or previously consumed desktop operation")
    os.environ["DNA_DESKTOP_USED"] = run_id
    facts = desktop.capabilities(project)
    if not facts["supported"] or facts["source_fingerprint"] != batch.review.source:
        return {"operation_status": "INVALID", "requirement_results": []}
    record = {
        "session_id": batch.session,
        "approval_binding": batch.authorization(),
        "state_authorized": batch.state_confirmed,
        "analysis": {
            "classification": facts["classification"],
            "qt_majors": facts.get("qt_majors", []),
            "source_fingerprint": batch.review.source,
        },
        "selected_ids": batch.selected,
    }

    def progress(update: dict[str, Any]) -> None:
        _emit_event("desktop", "started", update["events"][-1]["message"])

    try:
        result = await asyncio.to_thread(
            desktop.execute,
            record,
            project,
            requirements,
            batch.review.oracle,
            batch.pid,
            progress,
            review=batch.review,
            typed=batch.typed,
        )
    except desktop.InvalidInput:
        return {"operation_status": "INVALID", "requirement_results": []}
    return {**result, "operation_status": result["status"]}


if __name__ == "__main__":
    mcp.run(transport="stdio")
