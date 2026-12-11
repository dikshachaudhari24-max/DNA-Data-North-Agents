"""Deterministic-first, bounded Qwen planning compiled into the shared Test IR."""

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from dna.context.builder import build_context
from dna.core.config import Settings
from dna.intelligence.models import CandidateRequirement, CandidateResponse, InferenceCheck
from dna.llm.exceptions import ModelError, ModelResponseError
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelRequest
from dna.planning.planner import PlanningResult, _assertion, build_test_plan
from dna.project.inspector import inspect_project
from dna.project.models import WidgetInfo
from dna.project.ui_parser import parse_ui
from dna.requirements.loader import RequirementSet
from dna.requirements.models import Requirement, RequirementStatus
from dna.security.path_guard import ensure_within
from dna.testing.test_ir import ActionStep, ActionType, TestPlan, TestScenario, WidgetSelector

_PROMPT_VERSION = "dna.qt-test-planning.v1"


class AIRequirementPlanner:
    """Ask Qwen only for prose work left unresolved by the deterministic planner."""

    def __init__(self, settings: Settings, gateway: ModelGateway | None = None) -> None:
        self.settings = settings
        self.gateway = gateway or ModelGateway(settings)
        self.candidate_artifacts: list[dict[str, Any]] = []

    def plan(
        self,
        project: Path,
        requirements: RequirementSet,
        scope: Any | None = None,
        deterministic: PlanningResult | None = None,
    ) -> PlanningResult:
        base = deterministic or build_test_plan(
            project,
            requirements,
            phase=getattr(scope, "phase", None),
            module=getattr(scope, "module", None),
            requirement_ids=getattr(scope, "requirement_ids", ()),
            priority=getattr(scope, "priority", None),
            group=getattr(scope, "group", None),
        )
        eligible = [
            item
            for item in base.requirements
            if item.status in {RequirementStatus.UNRESOLVED, RequirementStatus.INCOMPLETE}
            and "Not selected by scope" not in item.diagnostics
            and _protected_assertions(item)
        ]
        if not eligible:
            return base
        inventory = inspect_project(project, self.settings.inspection_exclusions)
        widgets = [
            widget
            for relative in inventory.files.get("ui", [])
            for widget in parse_ui(
                ensure_within(Path(inventory.root) / relative, Path(inventory.root))
            ).widgets
        ]
        context = build_context(project, self.settings, " ".join(i.description for i in eligible))
        known_widget_names = {widget.object_name for widget in widgets}
        for row in context["widgets"]:
            if row["object_name"] not in known_widget_names:
                widgets.append(
                    WidgetInfo(
                        row["object_name"],
                        row["class"],
                        row.get("text"),
                        row.get("parent"),
                        row.get("source", ""),
                    )
                )
                known_widget_names.add(row["object_name"])
        context_without_private = {
            key: value for key, value in context.items() if key != "widget_objects"
        }
        prompt_path = Path(__file__).parents[1] / "prompts" / "test_planning.txt"
        system_prompt = prompt_path.read_text(encoding="utf-8")
        oracle_by_requirement: dict[str, tuple[Any, ...]] = {}
        identifiers_by_requirement: dict[str, tuple[str, ...]] = {}
        for requirement in eligible:
            protected = _protected_assertions(requirement)
            prefix = _safe(requirement.requirement_id)
            assertions = tuple(
                _assertion(row, widgets, prefix, index) for index, row in enumerate(protected, 1)
            )
            oracle_by_requirement[requirement.requirement_id] = assertions
            identifiers_by_requirement[requirement.requirement_id] = tuple(
                assertion.assertion_id for assertion in assertions
            )
        accepted: list[TestScenario] = []
        application_observations: list[str] = []
        accepted_requirements: set[str] = set()
        interpretations: dict[str, str] = {}
        diagnostics = list(base.diagnostics)
        failures = 0
        self.gateway.reset_batch()
        for requirement in eligible:
            refs = identifiers_by_requirement[requirement.requirement_id]
            selected_context = dict(context_without_private)
            target_names = {
                str(row.get("target", ""))
                for row in _protected_assertions(requirement)
                if row.get("target")
            }
            target_names.update(
                name
                for name in context["widget_objects"].values()
                if name in requirement.description
            )
            if target_names and target_names.issubset(set(context["widget_objects"].values())):
                selected_context["source_snippets"] = []
            essential = {
                "requirement": {
                    "id": requirement.requirement_id,
                    "description": requirement.description,
                    "expected_behavior": requirement.expected_behavior,
                    "preconditions": list(requirement.preconditions),
                    "source_values": _source_values(requirement),
                },
                "protected_assertions": [
                    {
                        "assertion_ref": assertion.assertion_id,
                        "target_object": assertion.target.object_name,
                        "property": assertion.property,
                        "operator": assertion.operator.value,
                        "expected": assertion.expected,
                        "tolerance": assertion.tolerance,
                    }
                    for assertion in oracle_by_requirement[requirement.requirement_id]
                ],
                "application_context": selected_context,
            }
            user_context = json.dumps(essential, ensure_ascii=False, separators=(",", ":"))
            # Never trim requirements or oracle references; unresolved is safer than losing them.
            safe_chars = max(256, self.settings.llm_context_length * 3)
            if len(user_context) > safe_chars:
                diagnostics.append(f"{requirement.requirement_id}: context exceeds request budget")
                failures += 1
                continue
            correction = ""
            last_error = ""
            candidate: CandidateRequirement | None = None
            for attempt in range(self.settings.llm_max_plan_corrections + 1):
                payload = {
                    "request": user_context,
                    "correction_diagnostics": correction,
                    "constraints": [
                        "return exactly one requirement object in the requirements array",
                        "return all protected assertions by reference, unchanged",
                    ],
                }
                request = ModelRequest(
                    task="dynamic_test_plan",
                    prompt_version=_PROMPT_VERSION,
                    system_prompt=system_prompt,
                    user_context=json.dumps(payload, ensure_ascii=False),
                    output_schema=self.gateway.json_schema(CandidateResponse),
                    context_budget=self.settings.llm_context_length,
                    output_budget=self.settings.llm_max_output_tokens,
                    thinking=self.settings.llm_thinking_enabled,
                    timeout_seconds=self.settings.llm_timeout_seconds,
                )
                try:
                    _, response = self.gateway.generate(request, CandidateResponse)
                    self.candidate_artifacts.append(response.model_dump(mode="json"))
                    if len(response.requirements) != 1:
                        raise ModelResponseError("Candidate must contain exactly one requirement")
                    application_observations.extend(response.application_observations)
                    candidate = response.requirements[0]
                    scenario, problem = _compile_candidate(
                        candidate,
                        requirement,
                        refs,
                        context["widget_objects"],
                        oracle_by_requirement[requirement.requirement_id],
                        widgets,
                    )
                    if problem:
                        raise ModelResponseError(problem)
                    if scenario is None:
                        raise ModelResponseError("Candidate marked requirement unresolved")
                    accepted.append(scenario)
                    accepted_requirements.add(requirement.requirement_id)
                    interpretations[requirement.requirement_id] = candidate.interpretation
                    break
                except ModelError as exc:
                    last_error = str(exc)
                except (ValueError, TypeError, KeyError) as exc:
                    last_error = f"Candidate validation failed: {exc}"
                if attempt < self.settings.llm_max_plan_corrections:
                    correction = last_error[:1200]
            if requirement.requirement_id not in accepted_requirements:
                failures += 1
                diagnostics.append(
                    f"{requirement.requirement_id}: unresolved by local planner: {last_error}"
                )
        if not accepted:
            return replace(base, diagnostics=tuple(diagnostics))
        existing = list(base.plan.tests) if base.plan else []
        scenario_by_req: dict[str, list[str]] = {}
        for scenario in [*existing, *accepted]:
            if scenario.requirement_id:
                scenario_by_req.setdefault(scenario.requirement_id, []).append(scenario.test_id)
        ready = []
        for scenario in accepted:
            source = next(
                item for item in eligible if item.requirement_id == scenario.requirement_id
            )
            missing = [dep for dep in source.dependencies if dep not in scenario_by_req]
            if missing:
                accepted_requirements.discard(source.requirement_id)
                diagnostics.append(
                    f"{source.requirement_id}: prerequisites lack an executable plan: "
                    f"{', '.join(missing)}"
                )
            else:
                ready.append(scenario)
        accepted = ready
        if not accepted:
            return replace(base, diagnostics=tuple(diagnostics))
        accepted = [
            item.model_copy(
                update={
                    "depends_on": tuple(
                        test_id
                        for dep in next(
                            req.dependencies
                            for req in eligible
                            if req.requirement_id == item.requirement_id
                        )
                        for test_id in scenario_by_req.get(dep, ())
                    )
                }
            )
            for item in accepted
        ]
        all_scenarios = tuple([*existing, *accepted])
        plan = TestPlan(
            plan_id=f"ai_requirements_{requirements.fingerprint[:12]}",
            version="1.0",
            oracle_provenance="Independent requirement values; model generated actions only",
            tests=all_scenarios,
        )
        req_rows = tuple(
            item.model_copy(
                update={
                    "status": RequirementStatus.EXECUTABLE,
                    "diagnostics": (),
                }
            )
            if item.requirement_id in accepted_requirements
            else item
            for item in base.requirements
        )
        current_oracle = base.oracle.get("assertions", [])
        oracle_rows = list(current_oracle) if isinstance(current_oracle, list) else []
        oracle_rows.extend(
            _oracle_row(assertion, requirement)
            for requirement in eligible
            if requirement.requirement_id in accepted_requirements
            for assertion in oracle_by_requirement[requirement.requirement_id]
        )
        merged_oracle = {**base.oracle, "assertions": oracle_rows}
        diagnostics.extend(
            f"AI interpretation {key}: {value}" for key, value in interpretations.items() if value
        )
        diagnostics.extend(
            f"AI application inference (unverified): {value}"
            for value in dict.fromkeys(application_observations)
        )
        if failures:
            diagnostics.append(f"{failures} selected requirement(s) remain unresolved")
        return replace(
            base,
            plan=plan,
            requirements=req_rows,
            oracle=merged_oracle,
            diagnostics=tuple(diagnostics),
        )

    def test_inference(self) -> dict[str, Any]:
        class InferenceSchema(InferenceCheck):
            pass

        request = ModelRequest(
            task="local_model_healthcheck",
            prompt_version="dna.model-healthcheck.v1",
            system_prompt="Return only JSON matching the supplied schema.",
            user_context=json.dumps(
                {"instruction": "Return ok as true if this request was received."}
            ),
            output_schema=self.gateway.json_schema(InferenceSchema),
            context_budget=256,
            output_budget=64,
            thinking=False,
            timeout_seconds=self.settings.llm_timeout_seconds,
        )
        response, parsed = self.gateway.generate(request, InferenceSchema)
        if not parsed.ok:
            raise ModelResponseError(
                "Model inference response did not match the health-check contract"
            )
        return {
            "provider": response.provider,
            "model": self.settings.llm_model,
            "valid_json": True,
        }


def _protected_assertions(requirement: Requirement) -> tuple[dict[str, Any], ...]:
    if requirement.assertions:
        return tuple(requirement.assertions)
    if requirement.test_cases:
        rows = tuple(
            assertion
            for case in requirement.test_cases
            for assertion in case.get("assertions", [])
            if isinstance(assertion, dict)
        )
        return rows
    return ()


def _source_values(requirement: Requirement) -> list[str]:
    values: list[str] = []
    fields = [requirement.description]
    fields.extend(
        str(value)
        for key, value in requirement.raw.items()
        if any(marker in key.lower() for marker in ("input", "test_data", "test_value"))
    )
    for value in fields:
        for token in re.findall(r"(?:\"[^\"]+\"|'[^']+'|\b\d+(?:\.\d+)?\b)", value):
            values.append(token.strip("\"'"))
    for match in re.finditer(
        r"(?i)\b(?:type|enter|input|set)\s+(.+?)\s+(?:into|in|for|as)\s+[A-Za-z_][A-Za-z0-9_]*\b",
        requirement.description,
    ):
        values.append(match.group(1).strip().strip(".,;:!?\"'"))
    return list(dict.fromkeys(values))[:40]


def _safe(value: str) -> str:
    return "R_" + hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]


def _compile_candidate(
    candidate: CandidateRequirement,
    requirement: Requirement,
    assertion_refs: tuple[str, ...],
    widget_objects: Any,
    assertions: tuple[Any, ...],
    widgets: list[Any],
) -> tuple[TestScenario | None, str | None]:
    if candidate.requirement_id != requirement.requirement_id:
        return None, "Candidate requirement identifier was changed or invented"
    if candidate.status != "ready":
        details = "; ".join(candidate.missing_information)
        return (
            None,
            f"Model marked this requirement unresolved: "
            f"{details or candidate.interpretation or 'no reason supplied'}",
        )
    if set(candidate.assertion_refs) != set(assertion_refs) or len(candidate.assertion_refs) != len(
        assertion_refs
    ):
        return None, "Candidate removed, duplicated or invented a protected assertion reference"
    if not candidate.steps:
        return None, "Executable candidate must contain at least one action"
    if not isinstance(widget_objects, dict):
        return None, "Application widget context is invalid"
    widget_types = {widget.object_name: widget.class_name for widget in widgets}
    step_values: dict[int, str | None] = {}
    for index, step in enumerate(candidate.steps):
        parameters = dict(step.parameters)
        value = step.value
        if step.action in {ActionType.SET_TEXT, ActionType.SELECT, ActionType.KEY_PRESS}:
            if value is None and "value" in parameters:
                value = str(parameters.pop("value"))
            elif "value" in parameters:
                return None, "Candidate supplied an action value twice"
        step_values[index] = value
        if value is not None and value not in _source_values(requirement):
            return None, "Candidate invented an input value absent from the supplied requirement"
    steps: list[ActionStep] = []
    for index, step in enumerate(candidate.steps, 1):
        object_name = widget_objects.get(step.target_ref)
        if not object_name:
            return None, f"Unknown selector reference: {step.target_ref}"
        if not _action_matches(step.action, widget_types.get(object_name, "")):
            return None, f"Action {step.action.value} is unsupported for the selected widget type"
        parameters = dict(step.parameters)
        value = step_values[index - 1]
        if step.action in {ActionType.SET_TEXT, ActionType.SELECT, ActionType.KEY_PRESS}:
            parameters.pop("value", None)
        if step.action == ActionType.TABLE_CELL and any(
            str(parameters.get(key)) not in _source_values(requirement) for key in ("row", "column")
        ):
            return None, "Table coordinates must be explicit in the supplied requirement"
        steps.append(
            ActionStep(
                action_id=f"AI_{hashlib.sha1(requirement.requirement_id.encode()).hexdigest()[:8]}_{index}",
                action=step.action,
                target=WidgetSelector(object_name=object_name),
                value=value,
                parameters=parameters,
            )
        )
    target_set = {assertion.target.object_name for assertion in assertions}
    if not target_set.issubset(set(widget_objects.values())):
        return None, "Protected assertion target is not present in the inspected UI context"
    test_id = "AI_" + hashlib.sha1(requirement.requirement_id.encode("utf-8")).hexdigest()[:14]
    return (
        TestScenario(
            test_id=test_id,
            name=requirement.description[:160] or requirement.requirement_id,
            module=requirement.module,
            requirement_id=requirement.requirement_id,
            preconditions=requirement.preconditions,
            steps=tuple(steps),
            assertions=assertions,
        ),
        None,
    )


def _action_matches(action: ActionType, widget_class: str) -> bool:
    kind = widget_class.removeprefix("Q")
    required = {
        ActionType.CLICK: ("AbstractButton", "PushButton", "ToolButton", "RadioButton", "CheckBox"),
        ActionType.DOUBLE_CLICK: (
            "AbstractButton",
            "PushButton",
            "ToolButton",
            "RadioButton",
            "CheckBox",
        ),
        ActionType.SET_TEXT: ("LineEdit", "TextEdit", "PlainTextEdit"),
        ActionType.CLEAR: ("LineEdit", "TextEdit", "PlainTextEdit"),
        ActionType.CHECK: ("CheckBox", "RadioButton"),
        ActionType.UNCHECK: ("CheckBox", "RadioButton"),
        ActionType.SELECT: ("ComboBox",),
        ActionType.TABLE_CELL: ("TableWidget",),
    }.get(action)
    return not required or any(kind == item or kind.endswith(item) for item in required)


def _oracle_row(assertion: Any, requirement: Requirement) -> dict[str, Any]:
    return {
        "assertion_id": assertion.assertion_id,
        "requirement_id": requirement.requirement_id,
        "operator": assertion.operator.value,
        "property": assertion.property,
        "expected": assertion.expected,
        "tolerance": assertion.tolerance,
        "target": assertion.target.object_name,
        "required": assertion.required,
        "preconditions": list(requirement.preconditions),
        "provenance": requirement.oracle_provenance,
        "source_row": requirement.source_row,
    }
