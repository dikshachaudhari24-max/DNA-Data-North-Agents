"""Stateful, deterministic-routing graph over DNA's existing services."""

import asyncio
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from dna.analysis.context import build_application_context
from dna.core.config import Settings
from dna.mcp_server.client import DNAClient
from dna.orchestration.events import event
from dna.orchestration.state import AgentState
from dna.planning.desktop import DesktopBatch, resolve
from dna.requirements.documents import load_oracle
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


def build_graph(
    settings: Settings, client: DNAClient, desktop_batch: DesktopBatch | None = None
) -> Any:
    """Compile the finite graph once for this settings/client configuration."""

    def drain_client_events() -> list[dict[str, object]]:
        drain = getattr(client, "drain_events", None)
        return drain() if callable(drain) else []

    async def preflight(state: AgentState) -> dict[str, Any]:
        started = event(
            state["run_id"],
            "PREFLIGHT_STARTED",
            "preflight",
            "Input validation started",
            status="started",
        )
        try:
            project = Path(state["project"]).resolve(strict=True)
            requirements = Path(state["requirements"]) if state["requirements"] else None
            if not project.is_dir() or project.is_symlink():
                raise ValueError("Invalid project")
            if desktop_batch:
                inputs = load_oracle(requirements, desktop_batch.typed)
            else:
                if not requirements or not requirements.is_file() or requirements.is_symlink():
                    raise ValueError("A regular requirements file is required")
                requirements = requirements.resolve(strict=True)
                inputs = load_requirements(requirements)
            if desktop_batch and (
                inputs.fingerprint != desktop_batch.review.oracle or inputs.diagnostics
            ):
                raise ValueError("Reviewed requirements changed")
            item = event(
                state["run_id"], "PREFLIGHT_COMPLETED", "preflight", "Input contracts validated"
            )
            return {
                "project": str(project),
                "requirements": str(requirements) if requirements else "",
                "stage": "inspection",
                "events": [*state["events"], started, item],
            }
        except Exception as exc:
            item = event(
                state["run_id"],
                "PREFLIGHT_FAILED",
                "preflight",
                f"Preflight failed ({type(exc).__name__})",
                status="failed",
            )
            return {
                "error": f"Preflight failed ({type(exc).__name__})",
                "error_stage": "preflight",
                "stage": "finalize",
                "events": [*state["events"], started, item],
            }

    async def inspect(state: AgentState) -> dict[str, Any]:
        if state.get("error"):
            return {"stage": "finalize"}
        started = event(
            state["run_id"],
            "INSPECTION_STARTED",
            "inspection",
            "MCP application inspection started",
            status="started",
        )
        try:
            inventory = await client.call(
                "inspect_application",
                {
                    "run_id": state["run_id"],
                    **(
                        {"process_id": desktop_batch.review.context_process_id}
                        if desktop_batch and desktop_batch.review.context_process_id
                        else {}
                    ),
                },
                settings.subprocess_timeout,
            )
            if inventory.get("classification") not in {
                "Qt Widgets",
                "Qt Quick/QML",
                "Qt Quick",
                "Mixed Qt project",
            }:
                raise ValueError("Project does not contain a supported Qt application")
            if "application_context" not in inventory:
                inventory["application_context"] = build_application_context(
                    Path(state["project"]), inventory
                )
            item = event(
                state["run_id"],
                "APPLICATION_INSPECTED",
                "inspection",
                "Qt project inventory collected",
            )
            return {
                "inspection": inventory,
                "stage": "planning",
                "events": [*state["events"], started, *drain_client_events(), item],
            }
        except Exception as exc:
            item = event(
                state["run_id"],
                "INSPECTION_FAILED",
                "inspection",
                f"MCP inspection failed ({type(exc).__name__})",
                status="failed",
            )
            return {
                "error": f"MCP inspection failed ({type(exc).__name__})",
                "error_stage": "inspection",
                "stage": "finalize",
                "events": [*state["events"], started, *drain_client_events(), item],
            }

    async def plan_route(state: AgentState) -> dict[str, Any]:
        if state.get("error"):
            return {"stage": "finalize"}
        if desktop_batch:
            try:
                reviewed = desktop_batch.review
                requirements = load_oracle(
                    Path(state["requirements"]) if state["requirements"] else None,
                    desktop_batch.typed,
                )
                items = resolve(reviewed, requirements, dict(state["inspection"]))
                selected = set(desktop_batch.selected) or set(items)
                if not selected <= items.keys():
                    raise ValueError("Unknown scope")
                ids = [key for key in items if key in selected]
                mode = "ai" if reviewed.proposals.keys() & selected else "deterministic"
                return {
                    "planner": mode,
                    "planned_ids": ids,
                    "stage": "execution",
                    "events": [
                        *state["events"],
                        event(
                            state["run_id"],
                            "PLAN_VALIDATED",
                            "planning",
                            f"Validated {len(ids)} reviewed rows ({mode})",
                        ),
                    ],
                }
            except Exception:
                return {
                    "error": "Plan no longer matches the oracle or inspection",
                    "error_stage": "planning",
                    "stage": "finalize",
                }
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
        if state.get("error"):
            return {"stage": "finalize"}
        operation_timeout = (
            settings.build_timeout_seconds
            + settings.test_timeout_seconds
            + settings.llm_timeout_seconds * settings.llm_max_calls_per_batch
            + 30
        )
        started = event(
            state["run_id"],
            "BATCH_EXECUTION_STARTED",
            "execution",
            "Requirement batch MCP call started",
            status="started",
        )
        try:
            report = await client.call(
                "execute_requirement_batch",
                {
                    "run_id": state["run_id"],
                    "planner": state["planner"],
                    "module": state.get("module"),
                    "phase": state.get("phase"),
                    **(
                        {"desktop_batch": desktop_batch.model_dump(mode="json")}
                        if desktop_batch
                        else {}
                    ),
                },
                min(operation_timeout, 90) if desktop_batch else operation_timeout,
            )
        except TimeoutError as exc:
            report = {
                "operation_status": "UNKNOWN_OUTCOME",
                "requirement_results": [],
                "diagnostics": [
                    "MCP batch timed out at "
                    f"{getattr(exc, 'stage', 'execute_requirement_batch')}; "
                    "operation was not retried."
                ],
            }
        except Exception as exc:
            report = {
                "operation_status": "UNKNOWN_OUTCOME",
                "requirement_results": [],
                "diagnostics": [
                    f"MCP batch failed at {getattr(exc, 'stage', 'execute_requirement_batch')} "
                    f"({type(exc).__name__}); outcome was not replayed."
                ],
            }
        batch_event = event(
            state["run_id"],
            "BATCH_EXECUTION_COMPLETED"
            if report.get("operation_status") != "UNKNOWN_OUTCOME"
            else "BATCH_EXECUTION_UNKNOWN",
            "execution",
            "Requirement batch response reconciled"
            if report.get("operation_status") != "UNKNOWN_OUTCOME"
            else "Requirement batch outcome is unknown; no retry was made",
            status="completed"
            if report.get("operation_status") != "UNKNOWN_OUTCOME"
            else "unknown",
        )
        if desktop_batch:
            return {
                "report": report,
                "stage": "finalize",
                "events": [*state["events"], started, batch_event],
            }
        item = event(
            state["run_id"],
            "REPORT_GENERATED",
            "execution",
            "Requirement batch execution and independent reporting completed",
            str(report.get("report_path") or ""),
        )
        return {
            "report": report,
            "stage": "finalize",
            "events": [*state["events"], started, *drain_client_events(), batch_event, item],
        }

    async def finalize(state: AgentState) -> dict[str, Any]:
        if desktop_batch:
            from dna.orchestration.desktop import reconcile

            return reconcile(state, desktop_batch)
        report = state.get("report")
        if report is None:
            status = "ERROR"
            if state.get("error"):
                final = event(
                    state["run_id"],
                    "RUN_COMPLETED",
                    "finalize",
                    "Run finished with status "
                    f"{status}; stage {state.get('error_stage', 'unknown')}",
                    status="failed",
                )
                return {"status": status, "stage": "done", "events": state["events"] + [final]}
            return {"status": status, "stage": "done"}
        rows = cast(list[dict[str, Any]], report.get("requirement_results", []))
        statuses = {str(row.get("status")) for row in rows}
        status = (
            "UNKNOWN_OUTCOME"
            if report.get("operation_status") == "UNKNOWN_OUTCOME"
            else "BLOCKED"
            if report.get("operation_status") == "BLOCKED"
            else "FAIL"
            if "FAIL" in statuses
            else "ERROR"
            if "ERROR" in statuses
            else "COMPLETED"
        )
        item = event(
            state["run_id"],
            "RUN_COMPLETED",
            "finalize",
            f"Run finished with status {status}",
            status="unknown" if status == "UNKNOWN_OUTCOME" else "completed",
        )
        return {"status": status, "stage": "done", "events": state["events"] + [item]}

    graph = StateGraph(AgentState)
    graph.add_node("preflight", preflight)
    graph.add_node("inspect", inspect)
    graph.add_node("route_planning", plan_route)
    graph.add_node("execute_batch", execute)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "preflight")

    def route(state: AgentState) -> str:
        return "failure" if state.get("error") else "continue"

    for source, target in (
        ("preflight", "inspect"),
        ("inspect", "route_planning"),
        ("route_planning", "execute_batch"),
    ):
        graph.add_conditional_edges(source, route, {"failure": "finalize", "continue": target})
    graph.add_edge("execute_batch", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=None if desktop_batch else MemorySaver())


async def run_agent(
    project: Path,
    requirements: Path,
    settings: Settings,
    *,
    planner: PlannerMode = "auto",
    module: str | None = None,
    phase: str | None = None,
    progress_callback: Callable[[dict[str, object]], None] | None = None,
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
    client = DNAClient(project, requirements, run_id, settings=settings)

    def drain_client_events() -> list[dict[str, object]]:
        drain = getattr(client, "drain_events", None)
        return drain() if callable(drain) else []

    def current_client_stage() -> str:
        return str(getattr(client, "current_stage", "mcp_startup"))

    state: AgentState = {
        "run_id": run_id,
        "project": str(project),
        "requirements": str(requirements),
        "workspace": str(settings.workspace_dir.resolve()),
        "module": module,
        "phase": phase,
        "planner": planner,
        "stage": "mcp_startup",
        "status": "RUNNING",
        "events": [event(run_id, "RUN_STARTED", "mcp_startup", "Agent run started")],
    }
    result: dict[str, Any] = cast(dict[str, Any], state)
    cancelled = False
    outer_timeout = settings.agent_run_timeout_seconds + settings.mcp_cleanup_timeout_seconds
    published_event_ids: set[str] = set()

    def publish_progress(items: object) -> None:
        if progress_callback is None or not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            event_id = str(item.get("event_id", ""))
            if not event_id or event_id in published_event_ids:
                continue
            published_event_ids.add(event_id)
            try:
                progress_callback(cast(dict[str, object], item))
            except Exception:
                # A dashboard write must not interrupt or replay native testing.
                continue

    try:
        async with asyncio.timeout(outer_timeout):
            async with client:
                state["events"] = [*state["events"], *drain_client_events()]
                publish_progress(state["events"])
                graph = build_graph(settings, client)
                state["stage"] = "preflight"
                config = {"configurable": {"thread_id": run_id}, "recursion_limit": 12}
                result = cast(dict[str, Any], state)
                if settings.agent_event_streaming_enabled:
                    async for value in graph.astream(state, config=config, stream_mode="values"):
                        result = value
                        publish_progress(value.get("events"))
                else:
                    result = await graph.ainvoke(state, config=config)
                    publish_progress(result.get("events"))
    except asyncio.CancelledError:
        cancelled = True
        unknown = current_client_stage() == "mcp_call:execute_requirement_batch"
        result = {
            **result,
            "status": "UNKNOWN_OUTCOME" if unknown else "CANCELLED",
            "stage": current_client_stage(),
            "error": "Agent execution cancelled; no automatic replay was attempted",
        }
        result["events"] = [
            *cast(list[dict[str, object]], result.get("events", [])),
            *drain_client_events(),
            event(
                run_id,
                "RUN_CANCELLED",
                current_client_stage(),
                "Execution cancelled; native outcome may be unknown"
                if unknown
                else "Execution cancelled before native batch execution",
                status="unknown" if unknown else "cancelled",
            ),
        ]
    except TimeoutError as exc:
        unknown = current_client_stage() == "mcp_call:execute_requirement_batch"
        result = {
            **result,
            "status": "UNKNOWN_OUTCOME" if unknown else "ERROR",
            "stage": current_client_stage(),
            "error": f"Agent timed out at {current_client_stage()}; no replay was attempted",
            "report": (
                {
                    "operation_status": "UNKNOWN_OUTCOME",
                    "requirement_results": [],
                    "diagnostics": ["Graph timeout; the native batch outcome was not reconciled."],
                }
                if unknown
                else None
            ),
        }
        result["events"] = [
            *cast(list[dict[str, object]], result.get("events", [])),
            *drain_client_events(),
            event(
                run_id,
                "GRAPH_TIMED_OUT",
                current_client_stage(),
                f"Agent graph timed out ({type(exc).__name__})",
                status="timed_out",
            ),
        ]
    except Exception as exc:
        unknown = current_client_stage() == "mcp_call:execute_requirement_batch"
        result = {
            **result,
            "status": "UNKNOWN_OUTCOME" if unknown else "ERROR",
            "stage": current_client_stage(),
            "error": f"Agent failed at {current_client_stage()} ({type(exc).__name__})",
            "report": (
                {
                    "operation_status": "UNKNOWN_OUTCOME",
                    "requirement_results": [],
                    "diagnostics": ["MCP execution did not return a reconciled batch result."],
                }
                if unknown
                else None
            ),
        }
        result["events"] = [
            *cast(list[dict[str, object]], result.get("events", [])),
            *drain_client_events(),
            event(
                run_id,
                "RUN_FAILED",
                current_client_stage(),
                f"Agent failed ({type(exc).__name__})",
                status="unknown" if unknown else "failed",
            ),
        ]
    result["events"] = [
        *cast(list[dict[str, object]], result.get("events", [])),
        *drain_client_events(),
    ]
    publish_progress(result.get("events"))
    if any(
        item.get("type") == "MCP_CLEANUP_FAILED"
        for item in cast(list[dict[str, object]], result.get("events", []))
    ):
        result["status"] = "ERROR"
        result["error"] = "MCP child cleanup failed"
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
        "error": result.get("error"),
        "error_stage": result.get("error_stage"),
        "report": result.get("report"),
        "inspection": result.get("inspection"),
        "events": result.get("events", []),
        "checkpoint_durability": (
            "atomic local JSON terminal checkpoint; active graph recovery is not supported"
        ),
    }
    if settings.agent_checkpoint_enabled:
        _atomic_json(checkpoint, payload)
    final = AgentRun(
        payload | {"checkpoint": str(checkpoint) if settings.agent_checkpoint_enabled else None}
    )
    if cancelled:
        raise asyncio.CancelledError
    return final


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
        unresolved_unknown = (
            payload.get("status") == "UNKNOWN_OUTCOME"
            and report.get("operation_status") == "UNKNOWN_OUTCOME"
            and not report.get("requirement_results")
        )
        if unresolved_unknown:
            return payload
        raise ValueError("Checkpoint oracle integrity is not verified")
    return payload


def run_agent_sync(*args: Any, **kwargs: Any) -> AgentRun:
    return asyncio.run(run_agent(*args, **kwargs))
