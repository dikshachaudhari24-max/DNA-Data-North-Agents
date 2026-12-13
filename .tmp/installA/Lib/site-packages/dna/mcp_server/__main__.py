"""Run the DNA stdio MCP server. Protocol output is reserved for MCP."""

import asyncio
import json
import os
import re
import sys
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from dna.core.config import load_settings
from dna.project.inspector import inspect_project
from dna.requirements.service import execute_requirements
from dna.security.path_guard import ensure_within

mcp = FastMCP(
    "dna-local-testing", instructions="Restricted local DNA Qt testing tools", log_level="ERROR"
)


def _context(run_id: str) -> tuple[Path, Path]:
    if not re.fullmatch(r"agent_[0-9a-f]{32}", run_id):
        raise ValueError("Unauthorized run identifier")
    if os.environ.get("DNA_MCP_RUN_ID") != run_id:
        raise ValueError("Tool authorization does not match this run")
    project_value = os.environ.get("DNA_MCP_PROJECT")
    requirements_value = os.environ.get("DNA_MCP_REQUIREMENTS")
    if not project_value or not requirements_value:
        raise ValueError("Approved run context is unavailable")
    raw_project = Path(project_value)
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
def inspect_application(run_id: str) -> dict[str, object]:
    """Inspect the application approved for the current run."""
    project, _ = _context(run_id)
    inventory = inspect_project(project)
    return inventory.to_dict()


@mcp.tool()
async def execute_requirement_batch(
    run_id: str,
    planner: str = "auto",
    module: str | None = None,
    phase: str | None = None,
) -> dict[str, object]:
    """Plan and execute one bounded requirement batch using DNA's protected services."""
    project, requirements = _context(run_id)
    if planner not in {"auto", "ai", "deterministic"}:
        raise ValueError("Unsupported planner mode")
    settings = load_settings()
    _emit_event("batch_execution", "started", "Requirement batch execution started")
    try:
        report = await asyncio.to_thread(
            execute_requirements,
            project,
            requirements,
            settings,
            planner=planner,
            module=module,
            phase=phase,
            event_callback=_emit_event,
        )
    except Exception as exc:
        _emit_event("batch_execution", "failed", f"Requirement batch failed ({type(exc).__name__})")
        raise
    _emit_event(
        "batch_execution",
        "completed",
        f"Requirement batch completed; tests={report.get('generated_tests', 0)}",
    )
    return report


if __name__ == "__main__":
    mcp.run(transport="stdio")
