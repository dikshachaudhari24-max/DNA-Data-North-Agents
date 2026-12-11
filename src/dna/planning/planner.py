"""Map explicit requirement instructions onto the shared Phase 2 Test IR."""

import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from dna.planning.action_catalog import action_catalog
from dna.project.inspector import inspect_project
from dna.project.models import WidgetInfo
from dna.project.profiler import profile_inventory
from dna.project.ui_parser import parse_ui
from dna.requirements.loader import RequirementSet
from dna.requirements.models import Requirement, RequirementStatus
from dna.testing.test_ir import (
    ActionStep,
    ActionType,
    AssertionOperator,
    AssertionSpec,
    TestPlan,
    TestScenario,
    WidgetSelector,
)


@dataclass(frozen=True)
class PlanningResult:
    plan: TestPlan | None
    requirements: tuple[Requirement, ...]
    context: dict[str, object]
    oracle: dict[str, object]
    diagnostics: tuple[str, ...]


def _widgets(project: Path, ui_files: list[str]) -> list[WidgetInfo]:
    found: list[WidgetInfo] = []
    for relative in ui_files:
        found.extend(parse_ui(project / relative).widgets)
    return found


def _resolve_target(value: object, widgets: list[WidgetInfo]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("instruction target must be an explicit widget object name")
    target = value.strip()
    if widgets:
        matches = [item for item in widgets if item.object_name == target]
        if len(matches) == 1:
            return target
        if len(matches) > 1:
            raise ValueError(f"ambiguous widget selector: {target}")
        text_matches = [item for item in widgets if item.text == target]
        if len(text_matches) == 1:
            return text_matches[0].object_name
        if len(text_matches) > 1:
            raise ValueError(f"ambiguous displayed-text selector: {target}")
        # Explicit object names may be created after startup; Phase 2 performs runtime resolution.
        return target
    # Source-only projects may create widgets dynamically. Qt resolves explicit names at runtime.
    return target


def _boolean(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    raise ValueError("expected boolean must be true or false")


def _assertion(
    raw: dict[str, object], widgets: list[WidgetInfo], prefix: str, index: int
) -> AssertionSpec:
    allowed = {
        "target",
        "property",
        "operator",
        "expected",
        "expected_type",
        "tolerance",
        "required",
    }
    if set(raw) - allowed:
        raise ValueError(f"unsupported assertion fields: {sorted(set(raw) - allowed)}")
    if raw.get("required", True) is not True:
        raise ValueError("optional assertions are not supported by the current Qt adapter")
    target = _resolve_target(raw.get("target"), widgets)
    prop = str(raw.get("property", "text"))
    op = str(raw.get("operator", "equals"))
    expected = raw.get("expected")
    if expected is None and op not in {"true", "false"}:
        raise ValueError("assertion is missing an independent expected value")
    if prop in {"visible", "enabled", "exists"} and isinstance(expected, str):
        if expected.lower() not in {"true", "false"}:
            raise ValueError(f"{prop} expected value must be true or false")
        expected = expected.lower() == "true"
    expected_type = raw.get("expected_type")
    if expected_type is not None:
        converters: dict[str, Callable[[object], object]] = {
            "string": lambda value: str(value),
            "integer": lambda value: int(str(value)),
            "number": lambda value: float(str(value)),
            "boolean": _boolean,
            "json": lambda value: json.loads(str(value)) if isinstance(value, str) else value,
        }
        if expected_type not in converters:
            raise ValueError(f"unsupported expected_type: {expected_type}")
        try:
            expected = converters[expected_type](expected)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"expected value does not match expected_type {expected_type}"
            ) from exc
    tolerance = raw.get("tolerance")
    if tolerance not in (None, ""):
        try:
            tolerance = float(str(tolerance))
        except (TypeError, ValueError) as exc:
            raise ValueError("tolerance must be numeric") from exc
    else:
        tolerance = None
    if tolerance is not None:
        if not math.isfinite(tolerance) or tolerance < 0:
            raise ValueError("tolerance must be a finite non-negative number")
        try:
            expected = float(str(expected))
        except (TypeError, ValueError) as exc:
            raise ValueError("tolerance requires a numeric expected value") from exc
        if not math.isfinite(expected):
            raise ValueError("numeric expected value must be finite")
    # The immutable oracle stores values exactly as supplied unless comparison requires a number.
    if op in {"greater_than", "less_than"}:
        try:
            expected = float(str(expected)) if "." in str(expected) else int(str(expected))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"operator {op} requires numeric expected data") from exc
        if not math.isfinite(float(expected)):
            raise ValueError(f"operator {op} requires finite expected data")
    elif op == "range" and isinstance(expected, str):
        try:
            expected = json.loads(expected)
        except json.JSONDecodeError as exc:
            raise ValueError("range expected value must be a JSON pair") from exc
    return AssertionSpec(
        assertion_id=(
            f"{prefix}_assert_{index}_"
            f"{hashlib.sha1(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()[:6]}"
        ),
        target=WidgetSelector(object_name=target),
        property=prop,
        operator=AssertionOperator(op),
        expected=expected,
        tolerance=tolerance,
    )


def _steps(
    raw_steps: tuple[dict[str, object], ...], widgets: list[WidgetInfo], prefix: str
) -> tuple[ActionStep, ...]:
    result: list[ActionStep] = []
    for index, raw in enumerate(raw_steps, 1):
        allowed = {"action", "target", "value", "parameters", "timeout_seconds"}
        if set(raw) - allowed:
            raise ValueError(f"unsupported action fields: {sorted(set(raw) - allowed)}")
        action = str(raw.get("action", ""))
        target = _resolve_target(raw.get("target"), widgets)
        value = raw.get("value")
        if value is not None and not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        parameters = raw.get("parameters", {})
        if not isinstance(parameters, dict):
            raise ValueError("action parameters must be a JSON object")
        timeout = raw.get("timeout_seconds", 5)
        result.append(
            ActionStep(
                action_id=f"{prefix}_step_{index}",
                action=ActionType(action),
                target=WidgetSelector(object_name=target),
                value=value,
                parameters=parameters,
                timeout_seconds=float(str(timeout)),
            )
        )
    return tuple(result)


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_.-")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"req_{cleaned}"
    return cleaned[:55]


def _test_id(value: str) -> str:
    suffix = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
    return f"T_{_safe_id(value)[:45]}_{suffix}"


def build_test_plan(
    project: Path,
    requirement_set: RequirementSet,
    *,
    phase: str | None = None,
    module: str | None = None,
    requirement_ids: tuple[str, ...] = (),
    priority: str | None = None,
    group: str | None = None,
) -> PlanningResult:
    """Plan only explicit, structurally complete requirements; keep others visible."""
    root = project.resolve(strict=True)
    inventory = inspect_project(root)
    profile = profile_inventory(inventory)
    widgets = _widgets(root, inventory.files["ui"])
    selected = list(requirement_set.requirements)
    if phase is not None:
        selected = [item for item in selected if item.phase == str(phase)]
    if module is not None:
        selected = [item for item in selected if item.module == module]
    if priority is not None:
        selected = [item for item in selected if item.priority == priority.lower()]
    if group is not None:
        selected = [item for item in selected if item.group == group]
    if requirement_ids:
        wanted = set(requirement_ids)
        selected = [item for item in selected if item.requirement_id in wanted]
    by_req = {item.requirement_id: item for item in selected}
    # Pull selected prerequisites into scope in deterministic topological order.
    pending = [dependency for item in selected for dependency in item.dependencies]
    while pending:
        dependency = pending.pop()
        if dependency not in by_req:
            original = next(
                (
                    item
                    for item in requirement_set.requirements
                    if item.requirement_id == dependency
                ),
                None,
            )
            if original is not None:
                by_req[dependency] = original
                pending.extend(original.dependencies)
    diagnostics: list[str] = []
    cases: list[TestScenario] = []
    planned: list[Requirement] = []
    test_ids: dict[str, tuple[str, ...]] = {}
    for req_id, requirement in by_req.items():
        case_count = len(requirement.test_cases) or 1
        test_ids[req_id] = tuple(
            _test_id(req_id) if case_count == 1 else _test_id(f"{req_id}:{index}")
            for index in range(1, case_count + 1)
        )
    oracle_assertions: list[dict[str, object]] = []
    for item in requirement_set.requirements:
        if item.requirement_id not in by_req:
            planned.append(
                item.model_copy(
                    update={
                        "status": RequirementStatus.INCOMPLETE,
                        "diagnostics": (*item.diagnostics, "Not selected by scope"),
                    }
                )
            )
            continue
        if item.status in {RequirementStatus.INVALID, RequirementStatus.UNSUPPORTED}:
            planned.append(item)
            continue
        definitions = item.test_cases or (
            {"instructions": item.instructions, "assertions": item.assertions},
        )
        if not definitions or any(
            not isinstance(case.get("instructions"), list | tuple)
            or not isinstance(case.get("assertions"), list | tuple)
            or not case.get("instructions")
            or not case.get("assertions")
            for case in definitions
        ):
            planned.append(
                item.model_copy(
                    update={
                        "status": RequirementStatus.UNRESOLVED,
                        "diagnostics": (
                            *item.diagnostics,
                            "Explicit actions/assertions are required; prose planning is deferred",
                        ),
                    }
                )
            )
            continue
        try:
            planned_scenarios: list[TestScenario] = []
            planned_oracle: list[dict[str, object]] = []
            for case_index, definition in enumerate(definitions):
                unsupported_case_fields = set(definition) - {"name", "instructions", "assertions"}
                if unsupported_case_fields:
                    raise ValueError(
                        f"unsupported test_cases fields: {sorted(unsupported_case_fields)}"
                    )
                scenario_id = test_ids[item.requirement_id][case_index]
                raw_steps = tuple(definition["instructions"])
                raw_assertions = tuple(definition["assertions"])
                steps = _steps(raw_steps, widgets, scenario_id)
                assertions = tuple(
                    _assertion(raw, widgets, scenario_id, index)
                    for index, raw in enumerate(raw_assertions, 1)
                )
                dependencies = tuple(
                    dependency_test
                    for dependency in item.dependencies
                    for dependency_test in test_ids.get(dependency, ())
                )
                planned_scenarios.append(
                    TestScenario(
                        test_id=scenario_id,
                        name=(
                            str(definition.get("name"))
                            if definition.get("name")
                            else f"{item.description or item.requirement_id} [{case_index + 1}]"
                            if len(definitions) > 1
                            else item.description or item.requirement_id
                        ),
                        module=item.module,
                        requirement_id=item.requirement_id,
                        preconditions=item.preconditions,
                        steps=steps,
                        assertions=assertions,
                        depends_on=dependencies,
                    )
                )
                planned_oracle.extend(
                    {
                        "assertion_id": assertion.assertion_id,
                        "requirement_id": item.requirement_id,
                        "operator": assertion.operator.value,
                        "property": assertion.property,
                        "expected": assertion.expected,
                        "tolerance": assertion.tolerance,
                        "target": assertion.target.object_name,
                        "required": assertion.required,
                        "preconditions": list(item.preconditions),
                        "provenance": item.oracle_provenance,
                        "source_row": item.source_row,
                    }
                    for assertion in assertions
                )
            cases.extend(planned_scenarios)
            oracle_assertions.extend(planned_oracle)
            planned.append(
                item.model_copy(update={"status": RequirementStatus.EXECUTABLE, "diagnostics": ()})
            )
        except (ValueError, TypeError) as exc:
            diagnostics.append(f"{item.requirement_id}: {exc}")
            planned.append(
                item.model_copy(
                    update={
                        "status": RequirementStatus.UNRESOLVED,
                        "diagnostics": (*item.diagnostics, str(exc)),
                    }
                )
            )
    valid_case_ids = {case.test_id for case in cases}
    blocked: set[str] = set()
    while True:
        newly_blocked = {
            case.test_id for case in cases if set(case.depends_on) - (valid_case_ids - blocked)
        }
        if newly_blocked <= blocked:
            break
        blocked.update(newly_blocked)
    if blocked:
        cases = [case for case in cases if case.test_id not in blocked]
        updated_requirements: list[Requirement] = []
        by_test = {
            test_id: req_id for req_id, test_id_list in test_ids.items() for test_id in test_id_list
        }
        for item in planned:
            if set(test_ids.get(item.requirement_id, ())) & blocked:
                item = item.model_copy(
                    update={
                        "status": RequirementStatus.UNRESOLVED,
                        "diagnostics": (
                            *item.diagnostics,
                            "A declared prerequisite has no executable plan",
                        ),
                    }
                )
            updated_requirements.append(item)
        planned = updated_requirements
        oracle_assertions = [
            item
            for item in oracle_assertions
            if item["requirement_id"] not in {by_test[test_id] for test_id in blocked}
        ]
    by_test_id = {case.test_id: case for case in cases}
    ordered_cases: list[TestScenario] = []
    visited: set[str] = set()

    def visit_test(test_id: str) -> None:
        if test_id in visited:
            return
        for dependency in by_test_id[test_id].depends_on:
            visit_test(dependency)
        visited.add(test_id)
        ordered_cases.append(by_test_id[test_id])

    for case in cases:
        visit_test(case.test_id)
    cases = ordered_cases
    plan: TestPlan | None = None
    if cases:
        digest = requirement_set.fingerprint[:12]
        plan = TestPlan(
            plan_id=f"requirements_{digest}",
            version="1.0",
            oracle_provenance=(
                "Immutable requirement CSV snapshot; expected values retained from source rows"
            ),
            tests=tuple(cases),
        )
    context: dict[str, object] = {
        "project_fingerprint": hashlib.sha256(
            json.dumps(profile.fingerprints, sort_keys=True).encode()
        ).hexdigest(),
        "framework_families": list(profile.framework_families),
        "build_systems": list(profile.build_systems),
        "source_files": list(profile.source_files),
        "ui_files": list(profile.ui_files),
        "widgets": [
            {
                "object_name": w.object_name,
                "class_name": w.class_name,
                "text": w.text,
                "parent": w.parent,
            }
            for w in widgets
        ],
        "dynamic_widget_resolution": "Qt runtime object lookup by explicit object_name (Phase 2)",
        "actions": action_catalog(),
    }
    oracle: dict[str, object] = {
        "requirement_fingerprint": requirement_set.fingerprint,
        "assertions": oracle_assertions,
    }
    return PlanningResult(plan, tuple(planned), context, oracle, tuple(diagnostics))
