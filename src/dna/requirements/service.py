"""Public Phase 3 service operations shared by CLI and future orchestrators."""

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from dna.core.config import Settings
from dna.intelligence.planner import AIRequirementPlanner
from dna.planning.interfaces import PlanningScope
from dna.planning.planner import PlanningResult, build_test_plan
from dna.requirements.loader import RequirementSet, load_requirements
from dna.testing.engine import TestingEngine
from dna.testing.test_ir import TestPlan
from dna.workspace.manager import WorkspaceManager


def prepare_plan(
    project: Path,
    requirement_file: Path,
    settings: Settings,
    *,
    phase: str | None = None,
    module: str | None = None,
    requirement_ids: tuple[str, ...] = (),
    priority: str | None = None,
    group: str | None = None,
    column_mapping: dict[str, str] | None = None,
    planner: str = "deterministic",
) -> tuple[RequirementSet, PlanningResult, Path]:
    requirements = load_requirements(requirement_file, column_mapping=column_mapping)
    planning = build_test_plan(
        project,
        requirements,
        phase=phase,
        module=module,
        requirement_ids=requirement_ids,
        priority=priority,
        group=group,
    )
    if planner not in {"deterministic", "auto", "ai"}:
        raise ValueError("planner must be deterministic, auto, or ai")
    model_status: dict[str, Any] = {
        "planner": planner,
        "provider": "ollama",
        "model": settings.llm_model,
        "model_calls": 0,
        "local_only": True,
        "cloud_fallback": False,
    }
    ai_candidate_artifacts: list[dict[str, Any]] = []
    ai_inference_evidence: list[dict[str, Any]] = []
    if planner in {"auto", "ai"}:
        ai_planner = AIRequirementPlanner(settings)
        planning = ai_planner.plan(
            project,
            requirements,
            PlanningScope(
                phase=phase,
                module=module,
                requirement_ids=requirement_ids,
                priority=priority,
                group=group,
            ),
            deterministic=planning,
        )
        model_status["model_calls"] = ai_planner.gateway.calls_made
        model_status["used"] = ai_planner.gateway.calls_made > 0
        ai_candidate_artifacts = ai_planner.candidate_artifacts
        ai_inference_evidence = ai_planner.inference_evidence
        health = ai_planner.gateway.status()
        model_status["health_at_planning"] = {
            "server_available": health.server_available,
            "sdk_available": health.sdk_available,
            "sdk_reachable": health.sdk_reachable,
            "exact_model_installed": health.exact_model_installed,
            "model_loaded": health.model_loaded,
            "loaded_context_length": health.loaded_context_length,
            "gpu_memory_bytes": health.gpu_memory_bytes,
            "runtime_backend": health.runtime_backend,
            "dna_cloud_routes_disabled": health.dna_cloud_routes_disabled,
            "parameter_size": health.parameter_size,
            "quantization": health.quantization,
            "warning": health.warning,
        }
        model_status["actual_planning_mode"] = planner
        model_status["inference_evidence"] = ai_inference_evidence
        model_status["correction_attempts"] = sum(
            1 for event in ai_inference_evidence if event.get("attempt", 1) > 1
        )
        model_status["total_inference_ms"] = sum(
            event["elapsed_ms"]
            for event in ai_inference_evidence
            if isinstance(event.get("elapsed_ms"), (int, float))
        )
        model_status["prompt_tokens"] = sum(
            event["prompt_tokens"]
            for event in ai_inference_evidence
            if isinstance(event.get("prompt_tokens"), int)
        )
        model_status["generated_tokens"] = sum(
            event["generated_tokens"]
            for event in ai_inference_evidence
            if isinstance(event.get("generated_tokens"), int)
        )
    workspace = WorkspaceManager(settings.workspace_dir).create()
    requirement_dir = workspace.path / "requirements"
    planning_dir = workspace.path / "planning"
    requirement_dir.mkdir()
    planning_dir.mkdir()
    (requirement_dir / "normalized_requirements.json").write_text(
        json.dumps(
            [item.model_dump(mode="json") for item in planning.requirements],
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (requirement_dir / "source_fingerprint.json").write_text(
        json.dumps(
            {"sha256": requirements.fingerprint, "source": str(requirements.source)}, indent=2
        ),
        encoding="utf-8",
    )
    (planning_dir / "application_context.json").write_text(
        json.dumps(planning.context, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (planning_dir / "protected_oracle.json").write_text(
        json.dumps(planning.oracle, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (planning_dir / "planning_diagnostics.json").write_text(
        json.dumps(list(planning.diagnostics), indent=2), encoding="utf-8"
    )
    (planning_dir / "inference.json").write_text(
        json.dumps(model_status, indent=2), encoding="utf-8"
    )
    (planning_dir / "candidate_plan.json").write_text(
        json.dumps(ai_candidate_artifacts, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    unresolved = [
        item.model_dump(mode="json")
        for item in planning.requirements
        if item.status.value in {"UNRESOLVED", "INCOMPLETE", "UNSUPPORTED", "INVALID"}
        and "Not selected by scope" not in item.diagnostics
    ]
    (planning_dir / "unresolved_requirements.json").write_text(
        json.dumps(unresolved, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    if planning.plan:
        (planning_dir / "test_plan.json").write_text(
            planning.plan.model_dump_json(indent=2), encoding="utf-8"
        )
    return requirements, planning, workspace.path


def generate_plan(
    project: Path,
    requirement_file: Path,
    settings: Settings,
    *,
    phase: str | None = None,
    module: str | None = None,
    requirement_ids: tuple[str, ...] = (),
    priority: str | None = None,
    group: str | None = None,
    column_mapping: dict[str, str] | None = None,
    planner: str = "deterministic",
) -> dict[str, Any]:
    requirements, planning, workspace = prepare_plan(
        project,
        requirement_file,
        settings,
        phase=phase,
        module=module,
        requirement_ids=requirement_ids,
        priority=priority,
        group=group,
        column_mapping=column_mapping,
        planner=planner,
    )
    return {
        "workspace": str(workspace),
        "requirement_fingerprint": requirements.fingerprint,
        "test_plan": planning.plan.model_dump(mode="json") if planning.plan else None,
        "requirements": [item.model_dump(mode="json") for item in planning.requirements],
        "diagnostics": list(planning.diagnostics),
        "planning_mode": planner,
    }


def _requirement_status(requirement: Any, results: list[Any], selected: bool) -> str:
    if not selected:
        return "NOT_SELECTED"
    if requirement.status.value in {"INVALID", "UNSUPPORTED"}:
        return "UNRESOLVED"
    if requirement.status.value in {"UNRESOLVED", "INCOMPLETE"}:
        return "UNRESOLVED"
    if not results:
        return "NOT_RUN"
    observed_statuses = {result.status.value for result in results}
    for status in ("FAIL", "ERROR", "BLOCKED", "NOT_RUN"):
        if status in observed_statuses:
            return status
    return "PASS" if observed_statuses == {"PASS"} else "INCONCLUSIVE"


def execute_requirements(
    project: Path,
    requirement_file: Path,
    settings: Settings,
    *,
    phase: str | None = None,
    module: str | None = None,
    requirement_ids: tuple[str, ...] = (),
    priority: str | None = None,
    group: str | None = None,
    column_mapping: dict[str, str] | None = None,
    planner: str = "deterministic",
    event_callback: Callable[[str, str, str], None] | None = None,
) -> dict[str, Any]:
    requirements, planning, workspace = prepare_plan(
        project,
        requirement_file,
        settings,
        phase=phase,
        module=module,
        requirement_ids=requirement_ids,
        priority=priority,
        group=group,
        column_mapping=column_mapping,
        planner=planner,
    )
    if planning.plan is None:
        statuses = {
            item.requirement_id: _requirement_status(
                item, [], "Not selected by scope" not in item.diagnostics
            )
            for item in planning.requirements
        }
        report = _report(
            requirements,
            planning,
            project,
            None,
            statuses,
            {
                "phase": phase,
                "module": module,
                "priority": priority,
                "group": group,
                "requirement_ids": list(requirement_ids),
            },
            workspace,
        )
        destination = workspace / "reports" / "requirement_report.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        report["report_path"] = str(destination)
        destination.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    plan_path = workspace / "planning" / "test_plan.json"
    oracle_path = workspace / "planning" / "protected_oracle.json"
    if requirements.source is None:
        raise ValueError("File-backed requirements required")
    reviewed_hash = hashlib.sha256(requirements.source.read_bytes()).hexdigest()
    if reviewed_hash != requirements.fingerprint:
        raise ValueError("Requirements changed before execution")
    oracle_bytes = oracle_path.read_bytes()
    plan_bytes = plan_path.read_bytes()
    plan_before = TestPlan.model_validate_json(plan_bytes)
    oracle = json.loads(oracle_bytes)
    protected_fields = (
        "assertion_id",
        "requirement_id",
        "operator",
        "property",
        "expected",
        "tolerance",
        "target",
        "required",
        "preconditions",
    )
    contract = {
        item["assertion_id"]: {key: item.get(key) for key in protected_fields}
        for item in oracle["assertions"]
    }
    plan_contract = {
        assertion.assertion_id: {
            "assertion_id": assertion.assertion_id,
            "requirement_id": scenario.requirement_id,
            "operator": assertion.operator.value,
            "property": assertion.property,
            "expected": assertion.expected,
            "tolerance": assertion.tolerance,
            "target": assertion.target.object_name,
            "required": assertion.required,
            "preconditions": list(scenario.preconditions),
        }
        for scenario in plan_before.tests
        for assertion in scenario.assertions
    }
    if contract != plan_contract:
        raise ValueError("Generated Test IR does not match the protected requirement oracle")
    engine = (
        TestingEngine(settings, event_callback=event_callback)
        if event_callback
        else TestingEngine(settings)
    )
    run = engine.run_plan(project, plan_path, module=None)
    shutil.copytree(workspace / "requirements", run.workspace / "requirements", dirs_exist_ok=True)
    shutil.copytree(workspace / "planning", run.workspace / "planning", dirs_exist_ok=True)
    current_source_hash = hashlib.sha256(requirements.source.read_bytes()).hexdigest()
    oracle_unchanged = (
        hashlib.sha256((run.workspace / "planning" / "protected_oracle.json").read_bytes()).digest()
        == hashlib.sha256(oracle_bytes).digest()
        and hashlib.sha256((run.workspace / "planning" / "test_plan.json").read_bytes()).digest()
        == hashlib.sha256(plan_bytes).digest()
    )
    input_unchanged = current_source_hash == requirements.fingerprint == reviewed_hash
    mapping = {item.requirement_id: item for item in planning.requirements}
    test_to_requirement = {item.test_id: item.requirement_id for item in planning.plan.tests}
    results_by_requirement: dict[str, list[Any]] = {}
    for result in run.results:
        requirement_id = test_to_requirement.get(result.test_id)
        if requirement_id:
            results_by_requirement.setdefault(requirement_id, []).append(result)
    selected_ids = {
        item.requirement_id
        for item in planning.requirements
        if "Not selected by scope" not in item.diagnostics
    }
    statuses = {
        key: _requirement_status(item, results_by_requirement.get(key, []), key in selected_ids)
        for key, item in mapping.items()
    }
    report = _report(
        requirements,
        planning,
        project,
        run,
        statuses,
        {
            "phase": phase,
            "module": module,
            "priority": priority,
            "group": group,
            "requirement_ids": list(requirement_ids),
        },
        run.workspace,
    )
    report["input_integrity"] = "verified" if input_unchanged else "violation"
    report["oracle_integrity"] = (
        "verified" if oracle_unchanged and run.oracle_integrity == "verified" else "violation"
    )
    if not input_unchanged or run.source_integrity != "verified":
        for row in report["requirement_results"]:
            if row["status"] == "PASS":
                row["status"] = "ERROR"
                row["diagnostics"].append(
                    "Application source or requirement input integrity verification failed"
                )
    if not oracle_unchanged or run.oracle_integrity != "verified":
        for row in report["requirement_results"]:
            if row["status"] == "PASS":
                row["status"] = "ERROR"
                row["diagnostics"].append("Protected oracle snapshot changed during execution")
    WorkspaceManager(settings.workspace_dir).cleanup(workspace.name)
    report_path = run.workspace / "reports" / "requirement_report.json"
    report["report_path"] = str(report_path)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def _report(
    requirements: RequirementSet,
    planning: PlanningResult,
    project: Path,
    run: Any,
    statuses: dict[str, str],
    scope: dict[str, Any],
    workspace_path: Path,
) -> dict[str, Any]:
    inference_path = workspace_path / "planning" / "inference.json"
    try:
        inference = json.loads(inference_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        inference = {"local_only": True, "status": "not-recorded"}
    test_to_requirement = (
        {item.test_id: item.requirement_id for item in planning.plan.tests} if planning.plan else {}
    )
    result_by_req: dict[str, list[Any]] = {}
    if run:
        for result in run.results:
            requirement_id = test_to_requirement.get(result.test_id)
            if requirement_id:
                result_by_req.setdefault(requirement_id, []).append(result)
    requirement_rows = []
    for req in planning.requirements:
        results = result_by_req.get(req.requirement_id, [])
        expected = [item.get("expected") for item in req.assertions]
        expected.extend(
            assertion.get("expected")
            for case in req.test_cases
            for assertion in case.get("assertions", [])
            if isinstance(assertion, dict)
        )
        actual_observations = {
            assertion_id: actual
            for result in results
            for assertion_id, actual in result.actual_observations.items()
        }
        requirement_rows.append(
            {
                "requirement_id": req.requirement_id,
                "source_row": req.source_row,
                "phase": req.phase,
                "module": req.module,
                "category": req.category.value,
                "status": statuses.get(req.requirement_id, "NOT_SELECTED"),
                "test_ids": [result.test_id for result in results],
                "expected": req.expected_behavior or (expected if expected else None),
                "actual": results[0].actual if len(results) == 1 else None,
                "actual_observations": actual_observations,
                "evidence_reference": [result.evidence for result in results if result.evidence],
                "diagnostics": list(req.diagnostics),
            }
        )
    module_results: dict[str, list[str]] = {}
    phase_results: dict[str, list[str]] = {}
    for row in requirement_rows:
        module_results.setdefault(str(row["module"]), []).append(str(row["status"]))
        phase_results.setdefault(str(row["phase"] or "unspecified"), []).append(str(row["status"]))
    return {
        "run_id": run.run_id if run else None,
        "project": str(project.resolve()),
        "requirement_source": str(requirements.source),
        "requirement_fingerprint": requirements.fingerprint,
        "scope": scope,
        "total_requirements": len(requirements.requirements),
        "valid_requirements": sum(
            req.status.value != "INVALID" for req in requirements.requirements
        ),
        "invalid_requirements": sum(
            req.status.value == "INVALID" for req in requirements.requirements
        ),
        "selected_requirements": sum(status != "NOT_SELECTED" for status in statuses.values()),
        "unselected_requirements": sum(status == "NOT_SELECTED" for status in statuses.values()),
        "generated_tests": len(planning.plan.tests) if planning.plan else 0,
        "functional_tests": run.model_dump(mode="json")["summary"] if run else None,
        "source_integrity": run.source_integrity if run else "not_executed",
        "oracle_integrity": "verified"
        if run and run.oracle_integrity == "verified"
        else ("protected_snapshot_created" if run is None else run.oracle_integrity),
        "requirement_results": requirement_rows,
        "planning_diagnostics": list(planning.diagnostics),
        "local_inference": inference,
        "module_results": module_results,
        "phase_results": phase_results,
        "traceability": {row["requirement_id"]: row["test_ids"] for row in requirement_rows},
        "artifacts": {
            "workspace": str(run.workspace if run else workspace_path),
            "oracle": "planning/protected_oracle.json",
        },
    }


def validate_requirement_plan(plan: TestPlan) -> str:
    """Expose the same Test IR contract used by Phase 2 to future planners."""
    return plan.model_dump_json(indent=2)
