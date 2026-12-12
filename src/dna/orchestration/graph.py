"""Stateful, deterministic-routing graph over DNA's existing services."""

import asyncio
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from dna.core.config import Settings
from dna.mcp_server.client import DNAClient
from dna.orchestration.events import event
from dna.orchestration.state import AgentState
from dna.requirements.loader import load_requirements
from dna.security.integrity import fingerprint
from dna.security.path_guard import ensure_within


class AgentRun(dict[str, Any]):
    """Result mapping returned with durable manifest location."""


PlannerMode = Literal["auto", "ai", "deterministic"]


def select_planner(
    requirements: Any, requested: PlannerMode, module: str | None = None
) -> PlannerMode:
    """Prefer deterministic planning when selected records contain complete Test IR."""
    selected = [
        item for item in requirements.requirements if module is None or item.module == module
    ]
    structured = bool(selected) and all(
        item.instructions and item.assertions and item.status.value == "EXECUTABLE"
        for item in selected
    )
    return "deterministic" if structured or requested == "deterministic" else requested


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".agent-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def build_graph(settings: Settings, client: DNAClient) -> Any:
    """Compile the finite graph once for this settings/client configuration."""

    async def preflight(state: AgentState) -> dict[str, Any]:
        project = Path(state["project"]).resolve(strict=True)
        requirements = Path(state["requirements"]).resolve(strict=True)
        if not project.is_dir() or not requirements.is_file():
            raise ValueError("Project and requirements file must exist")
        if project.is_symlink() or requirements.is_symlink():
            raise ValueError("Symlinked project or requirements inputs are not allowed")
        load_requirements(requirements)
        item = event(
            state["run_id"], "PREFLIGHT_COMPLETED", "preflight", "Input contracts validated"
        )
        return {
            "project": str(project),
            "requirements": str(requirements),
            "stage": "inspection",
            "events": state["events"] + [item],
        }

    async def inspect(state: AgentState) -> dict[str, Any]:
        inventory = await client.call(
            "inspect_application", {"run_id": state["run_id"]}, settings.subprocess_timeout
        )
        if inventory.get("classification") not in {
            "Qt Widgets",
            "Qt Quick/QML",
            "Mixed Qt project",
        }:
            raise ValueError("Project does not contain a supported Qt application")
        item = event(
            state["run_id"], "APPLICATION_INSPECTED", "inspection", "Qt project inventory collected"
        )
        return {
            "inspection": inventory,
            "stage": "planning",
            "events": state["events"] + [item],
        }

    async def plan_route(state: AgentState) -> dict[str, Any]:
        requirements = load_requirements(Path(state["requirements"]))
        # Explicit, complete Test IR instructions need no model. Prose/incomplete
        # records are delegated to the existing bounded AI requirement planner.
        planner = select_planner(requirements, state["planner"], state.get("module"))
        route = (
            "DETERMINISTIC_PLANNING_STARTED"
            if planner == "deterministic"
            else "AI_PLANNING_STARTED"
        )
        item = event(state["run_id"], route, "planning", f"Planning mode selected: {planner}")
        return {"planner": planner, "stage": "execution", "events": state["events"] + [item]}

    async def execute(state: AgentState) -> dict[str, Any]:
        operation_timeout = (
            settings.build_timeout_seconds
            + settings.test_timeout_seconds
            + settings.llm_timeout_seconds * settings.llm_max_calls_per_batch
            + 30
        )
        try:
            report = await client.call(
                "execute_requirement_batch",
                {
                    "run_id": state["run_id"],
                    "planner": state["planner"],
                    "module": state.get("module"),
                    "phase": state.get("phase"),
                },
                operation_timeout,
            )
        except TimeoutError as exc:
            report = {
                "operation_status": "UNKNOWN_OUTCOME",
                "requirement_results": [],
                "diagnostics": [f"MCP batch timed out; operation was not retried: {exc}"],
            }
        item = event(
            state["run_id"],
            "REPORT_GENERATED",
            "execution",
            "Requirement batch execution and independent reporting completed",
            str(report.get("report_path") or ""),
        )
        return {"report": report, "stage": "finalize", "events": state["events"] + [item]}

    async def finalize(state: AgentState) -> dict[str, Any]:
        report = state.get("report")
        if report is None:
            return {"status": "ERROR", "stage": "done"}
        rows = cast(list[dict[str, Any]], report.get("requirement_results", []))
        statuses = {str(row.get("status")) for row in rows}
        status = (
            "ERROR"
            if report.get("operation_status") == "UNKNOWN_OUTCOME"
            else "FAIL"
            if "FAIL" in statuses
            else "ERROR"
            if "ERROR" in statuses
            else "COMPLETED"
        )
        item = event(
            state["run_id"], "RUN_COMPLETED", "finalize", f"Run finished with status {status}"
        )
        return {"status": status, "stage": "done", "events": state["events"] + [item]}

    graph = StateGraph(AgentState)
    graph.add_node("preflight", preflight)
    graph.add_node("inspect", inspect)
    graph.add_node("route_planning", plan_route)
    graph.add_node("execute_batch", execute)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "preflight")
    graph.add_edge("preflight", "inspect")
    graph.add_edge("inspect", "route_planning")
    graph.add_edge("route_planning", "execute_batch")
    graph.add_edge("execute_batch", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=MemorySaver())


async def run_agent(
    project: Path,
    requirements: Path,
    settings: Settings,
    *,
    planner: PlannerMode = "auto",
    module: str | None = None,
    phase: str | None = None,
) -> AgentRun:
    """Run the supported graph through one persistent, run-authorized MCP client."""
    if planner not in {"auto", "ai", "deterministic"}:
        raise ValueError("planner must be auto, ai, or deterministic")
    if not settings.mcp_enabled or settings.mcp_transport != "stdio":
        raise ValueError("The approved local stdio MCP service is disabled")
    project = ensure_within(project, project.absolute().parent).resolve(strict=True)
    requirements = ensure_within(requirements, requirements.absolute().parent).resolve(strict=True)
    run_id = f"agent_{uuid4().hex}"
    checkpoint = settings.workspace_dir / "agent_checkpoints" / f"{run_id}.json"
    async with DNAClient(project, requirements, run_id) as client:
        graph = build_graph(settings, client)
        state: AgentState = {
            "run_id": run_id,
            "project": str(project),
            "requirements": str(requirements),
            "workspace": str(settings.workspace_dir.resolve()),
            "module": module,
            "phase": phase,
            "planner": planner,
            "stage": "start",
            "status": "RUNNING",
            "events": [event(run_id, "RUN_STARTED", "preflight", "Agent run started")],
        }
        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 12}
        result: dict[str, Any] = cast(dict[str, Any], state)
        # LangGraph's real value stream is consumed by the agent runner. The
        # persisted typed event list is produced inside completed nodes only.
        if settings.agent_event_streaming_enabled:
            async for value in graph.astream(state, config=config, stream_mode="values"):
                result = value
        else:
            result = await graph.ainvoke(state, config=config)
    project_fp = hashlib.sha256(
        json.dumps(fingerprint(project, settings.inspection_exclusions), sort_keys=True).encode()
    ).hexdigest()
    payload = {
        "run_id": run_id,
        "status": result.get("status", "ERROR"),
        "stage": result.get("stage", "unknown"),
        "project": str(project),
        "project_fingerprint": project_fp,
        "requirements": str(requirements),
        "requirements_fingerprint": _fingerprint(requirements),
        "planner": result.get("planner", planner),
        "report": result.get("report"),
        "inspection": result.get("inspection"),
        "events": result.get("events", []),
        "checkpoint_durability": (
            "atomic local JSON terminal checkpoint; active graph recovery is not supported"
        ),
    }
    if settings.agent_checkpoint_enabled:
        _atomic_json(checkpoint, payload)
    return AgentRun(
        payload | {"checkpoint": str(checkpoint) if settings.agent_checkpoint_enabled else None}
    )


def load_checkpoint(settings: Settings, run_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"agent_[0-9a-f]{32}", run_id):
        raise ValueError("Invalid agent run id")
    path = settings.workspace_dir / "agent_checkpoints" / f"{run_id}.json"
    if path.is_symlink():
        raise ValueError("Checkpoint symlinks are not authorized")
    root = (settings.workspace_dir / "agent_checkpoints").resolve()
    resolved = path.resolve(strict=True)
    if root not in resolved.parents:
        raise ValueError("Checkpoint path is unauthorized")
    return cast(dict[str, Any], json.loads(resolved.read_text(encoding="utf-8")))


def verify_checkpoint(settings: Settings, run_id: str) -> dict[str, Any]:
    """Verify an existing terminal result without replaying any GUI side effects."""
    payload = load_checkpoint(settings, run_id)
    project = Path(str(payload["project"])).resolve(strict=True)
    requirements = Path(str(payload["requirements"])).resolve(strict=True)
    project_fp = hashlib.sha256(
        json.dumps(fingerprint(project, settings.inspection_exclusions), sort_keys=True).encode()
    ).hexdigest()
    if project_fp != payload["project_fingerprint"]:
        raise ValueError("Checkpoint source fingerprint no longer matches")
    if _fingerprint(requirements) != payload["requirements_fingerprint"]:
        raise ValueError("Checkpoint requirement fingerprint no longer matches")
    report = payload.get("report")
    if report and report.get("oracle_integrity") != "verified":
        raise ValueError("Checkpoint oracle integrity is not verified")
    return payload


def run_agent_sync(*args: Any, **kwargs: Any) -> AgentRun:
    return asyncio.run(run_agent(*args, **kwargs))
