"""Single request service for analysis, planning, execution, status and reports."""

import asyncio
import csv
import hashlib
import io
import json
import os
import re
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

from dna.analysis.analyzer import analyze_application, plan_roadmap
from dna.analysis.models import (
    ApplicationAnalysis,
    RequirementScope,
    TestingRequest,
    TestingRoadmap,
)
from dna.core.config import Settings
from dna.orchestration.events import event as make_event
from dna.orchestration.graph import AgentRun, run_agent
from dna.requirements.loader import RequirementSet, load_requirements
from dna.requirements.models import RequirementCategory
from dna.security.integrity import fingerprint
from dna.security.path_guard import ensure_within
from dna.testing.models import StrictModel


class OperationStatus(StrEnum):
    PENDING = "PENDING"
    STARTED = "STARTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"


class OperationRecord(StrictModel):
    operation_id: str
    kind: str
    status: OperationStatus
    started_at: datetime | None = None
    completed_at: datetime | None = None
    diagnostics: tuple[str, ...] = ()


class TestingRunResult(StrictModel):
    session_id: str
    run_id: str
    status: str
    application_fingerprint: str
    requirement_fingerprint: str | None = None
    selected_modules: tuple[str, ...] = ()
    analysis: ApplicationAnalysis
    roadmap: TestingRoadmap
    functional_report: dict[str, Any] | None = None
    requirement_results: tuple[dict[str, Any], ...] = ()
    diagnostics: tuple[str, ...] = ()
    events: tuple[dict[str, object], ...] = ()
    operations: tuple[OperationRecord, ...] = ()
    created_at: datetime
    artifact: Path


_active_sessions: set[str] = set()


def prepare_testing_run(
    request: TestingRequest, settings: Settings
) -> tuple[ApplicationAnalysis, TestingRoadmap, RequirementSet | None, tuple[str, ...]]:
    """Resolve request scope against discovered names; preserve all requirement oracles."""
    project = _authorized_path(request.application, directory=True)
    workspace = settings.workspace_dir.resolve()
    try:
        workspace.relative_to(project)
    except ValueError:
        pass
    else:
        raise ValueError("Testing workspace must be outside the authorized application tree")
    requirements = (
        load_requirements(_authorized_path(request.requirements, directory=False))
        if request.requirements
        else None
    )
    analysis = analyze_application(project, settings, requirements)
    module_names = {module.module_id for module in analysis.modules}
    mentioned = tuple(
        module for module in sorted(module_names) if _mentions(request.prompt, module)
    )
    selected = request.selected_modules or mentioned
    diagnostics: list[str] = []
    if request.selected_modules and mentioned and set(request.selected_modules) != set(mentioned):
        diagnostics.append(
            "Prompt module scope conflicts with selected_modules; clarification is required."
        )
    unknown = set(selected) - module_names
    if unknown:
        diagnostics.append(f"Requested modules are not present: {', '.join(sorted(unknown))}")
    if request.requirements is None and request.scope not in {
        RequirementScope.EXPLORATORY,
        RequirementScope.ANALYSIS_ONLY,
    }:
        diagnostics.append(
            "No independent requirement oracle was supplied; functional results remain unresolved."
        )
    roadmap = plan_roadmap(
        analysis,
        requirements,
        scope=(RequirementScope.MODULES if selected else request.scope),
        selected_modules=selected,
    )
    if diagnostics:
        roadmap = roadmap.model_copy(update={"diagnostics": (*roadmap.diagnostics, *diagnostics)})
    return analysis, roadmap, requirements, selected


def inspect_application(request: TestingRequest, settings: Settings) -> ApplicationAnalysis:
    """Public application analysis interface for non-CLI callers."""
    return prepare_testing_run(request, settings)[0]


def generate_testing_roadmap(request: TestingRequest, settings: Settings) -> TestingRoadmap:
    return prepare_testing_run(request, settings)[1]


def interpret_testing_request(request: TestingRequest, settings: Settings) -> dict[str, Any]:
    analysis, roadmap, requirements, selected = prepare_testing_run(request, settings)
    return {
        "scope": request.scope.value,
        "mode": request.mode,
        "selected_modules": list(selected),
        "conflicts": [item for item in roadmap.diagnostics if "conflict" in item.lower()],
        "requirements_loaded": len(requirements.requirements) if requirements else 0,
        "complexity": roadmap.complexity,
        "phase_ids": [phase.phase_id for phase in roadmap.phases],
        "application": analysis.application_id,
    }


def create_testing_run(request: TestingRequest, settings: Settings) -> TestingRunResult:
    """Persist a preflighted, not-yet-executed run for backend/dashboard workflows."""
    analysis, roadmap, requirements, selected = prepare_testing_run(request, settings)
    root = (settings.workspace_dir / "agent_requests").resolve()
    root.mkdir(parents=True, exist_ok=True)
    artifact = ensure_within(root / f"{request.session_id}.json", root)
    files = fingerprint(analysis.root, settings.inspection_exclusions)
    fingerprint_value = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    requirement_fingerprint = requirements.fingerprint if requirements else None
    if artifact.exists():
        existing = cast(dict[str, Any], json.loads(artifact.read_text(encoding="utf-8")))
        same_inputs = (
            existing.get("application_fingerprint") == fingerprint_value
            and existing.get("requirement_fingerprint") == requirement_fingerprint
        )
        if existing.get("status") == "NOT_RUN" and same_inputs:
            return TestingRunResult.model_validate(existing)
        raise ValueError("Session identifier is already bound to another request")
    output = TestingRunResult(
        session_id=request.session_id,
        run_id=f"session_{request.session_id}",
        status="NOT_RUN",
        application_fingerprint=fingerprint_value,
        requirement_fingerprint=requirements.fingerprint if requirements else None,
        selected_modules=selected,
        analysis=analysis,
        roadmap=roadmap,
        diagnostics=roadmap.diagnostics,
        events=(make_event(request.session_id, "RUN_STARTED", "preflight", "Run created"),),
        created_at=datetime.now(UTC),
        artifact=artifact,
    )
    _atomic_json(artifact, output.model_dump(mode="json"))
    return output


async def execute_testing_run(
    request: TestingRequest,
    settings: Settings,
    *,
    progress_callback: Callable[[dict[str, object]], None] | None = None,
) -> TestingRunResult:
    """Run one authorized request; unsupported modes stay visible and never pass."""
    try:
        analysis, roadmap, requirements, selected_modules = prepare_testing_run(request, settings)
    except Exception as exc:
        try:
            existing = _read_run(settings, request.session_id)
        except FileNotFoundError:
            raise
        if existing.get("status") != "NOT_RUN":
            raise
        message = f"Testing request preflight failed ({type(exc).__name__}): {exc}"
        existing["status"] = "ERROR"
        existing["diagnostics"] = [*existing.get("diagnostics", []), message]
        existing["events"] = [
            *existing.get("events", []),
            make_event(
                request.session_id,
                "PREFLIGHT_FAILED",
                "preflight",
                message,
                status="failed",
            ),
        ]
        _atomic_json(Path(str(existing["artifact"])), existing)
        return TestingRunResult.model_validate(existing)
    workspace_root = ensure_within(
        settings.workspace_dir.resolve(), settings.workspace_dir.resolve()
    )
    session_root = workspace_root / "agent_requests"
    session_root.mkdir(parents=True, exist_ok=True)
    session_file = ensure_within(session_root / f"{request.session_id}.json", session_root)
    application_files = fingerprint(analysis.root, settings.inspection_exclusions)
    application_fingerprint = hashlib.sha256(
        json.dumps(application_files, sort_keys=True).encode()
    ).hexdigest()
    requirement_fingerprint = requirements.fingerprint if requirements else None
    if session_file.exists():
        existing = cast(dict[str, Any], json.loads(session_file.read_text(encoding="utf-8")))
        same_inputs = (
            existing.get("application_fingerprint") == application_fingerprint
            and existing.get("requirement_fingerprint") == requirement_fingerprint
        )
        if not same_inputs:
            raise ValueError("Session identifier is already bound to different inputs")
        if existing.get("status") not in {"NOT_RUN", "RUNNING"}:
            return TestingRunResult.model_validate(existing)
        if request.session_id in _active_sessions:
            return TestingRunResult.model_validate(existing)
        previous_operations = existing.get("operations", [])
        if any(item.get("status") == OperationStatus.STARTED.value for item in previous_operations):
            existing["status"] = "UNKNOWN_OUTCOME"
            for item in previous_operations:
                if item.get("status") == OperationStatus.STARTED.value:
                    item["status"] = OperationStatus.UNKNOWN_OUTCOME.value
                    item["diagnostics"] = [
                        "Process ended during external operation; automatic replay is prohibited."
                    ]
            _atomic_json(session_file, existing)
            return TestingRunResult.model_validate(existing)
        if existing.get("status") == "RUNNING":
            existing["status"] = "UNKNOWN_OUTCOME"
            existing["diagnostics"] = [
                "Previous process ended before an operation record could be reconciled."
            ]
            _atomic_json(session_file, existing)
            return TestingRunResult.model_validate(existing)
    diagnostics = list(roadmap.diagnostics)
    events: list[dict[str, object]] = [
        make_event(request.session_id, "RUN_STARTED", "preflight", "Testing request accepted")
    ]
    report: dict[str, Any] | None = None
    requirement_results: list[dict[str, Any]] = []
    run_id = f"session_{request.session_id}"
    status = "UNRESOLVED"
    operations: list[OperationRecord] = []

    fatal_scope = any(
        "conflicts" in diagnostic or "not present" in diagnostic for diagnostic in diagnostics
    )
    if fatal_scope:
        status = "BLOCKED"
    elif request.mode == "analysis" or request.scope == RequirementScope.ANALYSIS_ONLY:
        status = "NOT_RUN"
    elif not request.security.trusted_application:
        status = "BLOCKED"
        diagnostics.append(
            "Native Qt execution requires explicit trusted_application authorization; "
            "no OS sandbox is available."
        )
    elif request.requirements is None:
        status = "INCONCLUSIVE" if request.scope == RequirementScope.EXPLORATORY else "UNRESOLVED"
        diagnostics.append(
            "Exploratory runtime execution is not available without a validated Test IR "
            "and independent oracle."
        )
    elif analysis.unsupported_reasons:
        status = "BLOCKED"
    elif len(selected_modules) > 1:
        status = "BLOCKED"
        diagnostics.append(
            "Multi-module phase execution is not yet supported by the current "
            "single-batch graph contract."
        )
    else:
        if requirements is None:
            raise AssertionError("Requirements are required for functional execution")
        events.append(
            make_event(
                request.session_id,
                "APPLICATION_ANALYSIS_COMPLETED",
                "analysis",
                "Static analysis completed",
            )
        )
        events.append(
            make_event(
                request.session_id,
                "ROADMAP_GENERATED",
                "planning",
                "Validated application roadmap generated",
            )
        )
        if requirements.source is None:
            raise ValueError("This file-based operation requires a CSV")
        execution_requirements = requirements.source
        blocked_ids = _unapproved_resource_ids(requirements, analysis)
        if blocked_ids:
            execution_requirements = _write_software_only_snapshot(
                requirements, blocked_ids, session_root / "requirements"
            )
        if blocked_ids and len(blocked_ids) == len(requirements.requirements):
            status = "BLOCKED"
            diagnostics.append(
                "All selected requirements require external resources that are not authorized; "
                "no hardware or external service was accessed."
            )
            requirement_results.extend(
                {
                    "requirement_id": item,
                    "status": "BLOCKED",
                    "diagnostics": ["External resource not authorized"],
                }
                for item in sorted(blocked_ids)
            )
            execution_result: AgentRun | None = None
        else:
            events.append(
                make_event(
                    request.session_id,
                    "EXECUTION_STARTED",
                    "execution",
                    "Authorized software-only testing batch started",
                )
            )
            operation_id = str(uuid5(NAMESPACE_URL, f"dna:{request.session_id}:batch"))
            started_at = datetime.now(UTC)
            operations.append(
                OperationRecord(
                    operation_id=operation_id,
                    kind="requirement_batch",
                    status=OperationStatus.STARTED,
                    started_at=started_at,
                )
            )
            journal = TestingRunResult(
                session_id=request.session_id,
                run_id=run_id,
                status="RUNNING",
                application_fingerprint=application_fingerprint,
                requirement_fingerprint=requirement_fingerprint,
                selected_modules=selected_modules,
                analysis=analysis,
                roadmap=roadmap,
                diagnostics=tuple(diagnostics),
                events=tuple(events),
                operations=tuple(operations),
                created_at=datetime.now(UTC),
                artifact=session_file,
            )
            _atomic_json(session_file, journal.model_dump(mode="json"))
            _active_sessions.add(request.session_id)

            def persist_progress(item: dict[str, object]) -> None:
                event_id = str(item.get("event_id", ""))
                if event_id and any(
                    str(existing.get("event_id", "")) == event_id for existing in events
                ):
                    return
                events.append(dict(item))
                running = journal.model_copy(update={"events": tuple(events)})
                try:
                    _atomic_json(session_file, running.model_dump(mode="json"))
                except OSError:
                    pass
                if progress_callback is not None:
                    try:
                        progress_callback(dict(item))
                    except Exception:
                        pass

            try:
                run_kwargs: dict[str, Any] = {
                    "planner": "auto",
                    "module": selected_modules[0] if selected_modules else None,
                }
                if progress_callback is not None:
                    run_kwargs["progress_callback"] = persist_progress
                execution_result = await run_agent(
                    analysis.root,
                    execution_requirements,
                    settings,
                    **run_kwargs,
                )
            except asyncio.CancelledError:
                operations[-1] = operations[-1].model_copy(
                    update={
                        "status": OperationStatus.UNKNOWN_OUTCOME,
                        "diagnostics": (
                            "Execution was cancelled after the operation journal was started; "
                            "automatic replay is prohibited.",
                        ),
                    }
                )
                diagnostics.append(
                    "Operation outcome is unknown after cancellation; automatic retry is "
                    "prohibited."
                )
                status = "UNKNOWN_OUTCOME"
                execution_result = None
                events.append(
                    make_event(
                        request.session_id,
                        "EXECUTION_CANCELLED",
                        "execution",
                        "External batch outcome is unknown; no retry was made",
                        status="unknown",
                    )
                )
            except Exception as exc:
                operations[-1] = operations[-1].model_copy(
                    update={
                        "status": OperationStatus.UNKNOWN_OUTCOME,
                        "diagnostics": (f"Execution ended without a reconciled result: {exc}",),
                    }
                )
                diagnostics.append(
                    "Operation outcome is unknown; automatic retry is prohibited "
                    f"({type(exc).__name__})."
                )
                status = "UNKNOWN_OUTCOME"
                execution_result = None
            finally:
                _active_sessions.discard(request.session_id)
        # The user prompt cannot replace the requirement CSV or alter its oracle.
        if execution_result is not None:
            run_id = str(execution_result["run_id"])
            report_value = execution_result.get("report")
            report = report_value if isinstance(report_value, dict) else None
            status = str(execution_result.get("status", "ERROR"))
            if report and report.get("operation_status") == OperationStatus.UNKNOWN_OUTCOME.value:
                operations[-1] = operations[-1].model_copy(
                    update={
                        "status": OperationStatus.UNKNOWN_OUTCOME,
                        "diagnostics": tuple(str(item) for item in report.get("diagnostics", []))
                        or ("Batch outcome was not reconciled; automatic replay is prohibited.",),
                    }
                )
                status = "UNKNOWN_OUTCOME"
                requirement_results = []
            elif status == "UNKNOWN_OUTCOME":
                operations[-1] = operations[-1].model_copy(
                    update={
                        "status": OperationStatus.UNKNOWN_OUTCOME,
                        "diagnostics": (
                            str(
                                execution_result.get("error") or "Batch outcome was not reconciled."
                            ),
                        ),
                    }
                )
                requirement_results = []
            elif status == "CANCELLED":
                operations[-1] = operations[-1].model_copy(
                    update={"status": OperationStatus.CANCELLED}
                )
                requirement_results = []
            elif status == "ERROR" and report is None:
                operations[-1] = operations[-1].model_copy(
                    update={
                        "status": OperationStatus.FAILED,
                        "diagnostics": (
                            str(
                                execution_result.get("error") or "Graph failed before batch result."
                            ),
                        ),
                        "completed_at": datetime.now(UTC),
                    }
                )
                requirement_results = []
            else:
                operations[-1] = operations[-1].model_copy(
                    update={
                        "status": OperationStatus.COMPLETED,
                        "completed_at": datetime.now(UTC),
                    }
                )
                requirement_results = (
                    [dict(item) for item in report.get("requirement_results", [])] if report else []
                )
            diagnostics.extend(str(item) for item in execution_result.get("diagnostics", []))
            if execution_result.get("error"):
                diagnostics.append(str(execution_result["error"]))
            existing_event_ids = {
                str(item.get("event_id", "")) for item in events if item.get("event_id")
            }
            events.extend(
                dict(item)
                for item in execution_result.get("events", [])
                if isinstance(item, dict)
                and str(item.get("event_id", "")) not in existing_event_ids
            )
        for req_id in sorted(blocked_ids):
            requirement_results.append(
                {
                    "requirement_id": req_id,
                    "status": "BLOCKED",
                    "diagnostics": [
                        "External resource prerequisite is unverified and unauthorized"
                    ],
                }
            )
        if blocked_ids and status == "COMPLETED":
            status = "BLOCKED"

    events.append(
        make_event(
            request.session_id,
            "RUN_COMPLETED",
            "finalize",
            f"Request finished with status {status}",
        )
    )

    output = TestingRunResult(
        session_id=request.session_id,
        run_id=run_id,
        status=status,
        application_fingerprint=application_fingerprint,
        requirement_fingerprint=requirement_fingerprint,
        selected_modules=selected_modules,
        analysis=analysis,
        roadmap=roadmap,
        functional_report=report,
        requirement_results=tuple(requirement_results),
        diagnostics=tuple(diagnostics),
        events=tuple(events),
        operations=tuple(operations),
        created_at=datetime.now(UTC),
        artifact=session_file,
    )
    _atomic_json(session_file, output.model_dump(mode="json"))
    return output


def get_run_status(settings: Settings, session_id: str) -> dict[str, Any]:
    return _read_run(settings, session_id)


def get_phase_status(settings: Settings, session_id: str) -> tuple[dict[str, Any], ...]:
    record = _read_run(settings, session_id)
    return tuple(record["roadmap"]["phases"])


def get_test_results(settings: Settings, session_id: str) -> tuple[dict[str, Any], ...]:
    report = _read_run(settings, session_id).get("functional_report") or {}
    return tuple(report.get("test_results", []))


def get_requirement_results(settings: Settings, session_id: str) -> tuple[dict[str, Any], ...]:
    return tuple(_read_run(settings, session_id).get("requirement_results", []))


def get_hardware_warnings(settings: Settings, session_id: str) -> tuple[str, ...]:
    record = _read_run(settings, session_id)
    return tuple(
        resource["warning"]
        for resource in record["analysis"]["resources"]
        if resource.get("requires_authorization") or resource["status"] == "unsupported"
    )


def get_report_data(settings: Settings, session_id: str) -> dict[str, Any]:
    return _read_run(settings, session_id)


def get_run_events(settings: Settings, session_id: str) -> tuple[dict[str, Any], ...]:
    return tuple(_read_run(settings, session_id).get("events", []))


def get_recovery_history(settings: Settings, session_id: str) -> tuple[dict[str, Any], ...]:
    return tuple(_read_run(settings, session_id).get("recovery_history", []))


def get_runtime_logs(settings: Settings, session_id: str) -> dict[str, str]:
    """Read only known log artifacts under the completed run's workspace."""
    record = _read_run(settings, session_id)
    report = record.get("functional_report") or {}
    workspace = report.get("artifacts", {}).get("workspace")
    if not workspace:
        return {}
    base = ensure_within(
        Path(str(workspace)).resolve(strict=True), settings.workspace_dir.resolve()
    )
    output: dict[str, str] = {}
    for name in ("qt-test.stdout.log", "qt-test.stderr.log", "build.log", "qmake.log"):
        path = ensure_within(base / "logs" / name, base)
        if not path.is_file():
            continue
        data = path.read_text(encoding="utf-8", errors="replace")[: settings.max_output_bytes]
        output[name] = _redact_log(data)
    return output


def _read_run(settings: Settings, session_id: str) -> dict[str, Any]:
    if not session_id or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
        for c in session_id
    ):
        raise ValueError("Invalid session identifier")
    root = (settings.workspace_dir / "agent_requests").resolve()
    path = ensure_within(root / f"{session_id}.json", root)
    if not path.is_file():
        raise FileNotFoundError(f"Unknown testing session: {session_id}")
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def _authorized_path(path: Path | None, *, directory: bool) -> Path:
    if path is None:
        raise ValueError("Required path was not supplied")
    absolute = path.absolute()
    canonical = ensure_within(absolute, absolute.parent).resolve(strict=True)
    if directory and not canonical.is_dir():
        raise ValueError("Authorized application path is not a directory")
    if not directory and not canonical.is_file():
        raise ValueError("Authorized requirements path is not a file")
    return canonical


def _mentions(prompt: str, module: str) -> bool:
    return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(module)}(?![A-Za-z0-9_])", prompt, re.I))


def _unapproved_resource_ids(
    requirements: RequirementSet, analysis: ApplicationAnalysis
) -> set[str]:
    restricted = {
        requirement_id
        for resource in analysis.resources
        if resource.requires_authorization or resource.status.value == "unsupported"
        for requirement_id in resource.affected_requirements
    }
    return {
        req.requirement_id
        for req in requirements.requirements
        if req.requirement_id in restricted
        or req.category == RequirementCategory.EXTERNAL_INTEGRATION
    }


def _write_software_only_snapshot(
    requirements: RequirementSet, blocked_ids: set[str], output_dir: Path
) -> Path:
    if requirements.source is None:
        raise ValueError("This file-based operation requires a CSV")
    original = requirements.source.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(original, newline=""))
    if not reader.fieldnames:
        raise ValueError("Requirement CSV header is missing")
    id_column = requirements.column_mapping["requirement_id"]
    rows = [row for row in reader if row.get(id_column) not in blocked_ids]
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / "software_requirements.csv"
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=reader.fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return output.resolve(strict=True)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".dna-run-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(payload, output, indent=2, ensure_ascii=False)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _redact_log(text: str) -> str:
    patterns = (
        re.compile(r"(?i)(password|token|api[_-]?key|secret)(\s*[:=]\s*)[^\s,;]+"),
        re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._~+/-]+=*"),
    )
    result = text
    for pattern in patterns:
        result = pattern.sub(r"\1\2[REDACTED]" if pattern.groups >= 2 else r"\1[REDACTED]", result)
    return result
