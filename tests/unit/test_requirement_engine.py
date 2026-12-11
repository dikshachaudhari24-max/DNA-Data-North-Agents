import csv
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dna.cli import main
from dna.core.config import Settings
from dna.planning.action_catalog import action_catalog
from dna.planning.interfaces import PlanningScope
from dna.planning.planner import (
    _assertion,
    _resolve_target,
    _safe_id,
    _steps,
    _widgets,
    build_test_plan,
)
from dna.project.inspector import inspect_project
from dna.project.models import WidgetInfo
from dna.requirements.classifier import classify_requirement
from dna.requirements.loader import load_requirements
from dna.requirements.models import RequirementCategory, RequirementStatus
from dna.requirements.service import _requirement_status, execute_requirements, generate_plan
from dna.testing.models import TestResult as EngineResult
from dna.testing.models import TestStatus as EngineStatus

ROOT = Path(__file__).parents[1]


def test_csv_preserves_leading_zero_multiline_unicode_and_bom(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text(
        'req_id,description,expected_output\r\nR001,"First line\nΔοκιμή",0010\r\n',
        encoding="utf-8-sig",
        newline="",
    )
    loaded = load_requirements(source)
    row = loaded.requirements[0]
    assert row.requirement_id == "R001"
    assert row.description == "First line\nΔοκιμή"
    assert row.expected_behavior == "0010"
    assert row.raw["expected_output"] == "0010"
    assert row.status == RequirementStatus.INCOMPLETE
    assert len(loaded.fingerprint) == 64


def test_duplicate_and_missing_dependency_are_retained_as_invalid(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text(
        "requirement_id,description,expected,dependencies\n"
        "R1,First,yes,R2\nR1,Duplicate,yes,missing\n",
        encoding="utf-8",
    )
    rows = load_requirements(source).requirements
    assert rows[0].status == RequirementStatus.INVALID
    assert rows[1].status == RequirementStatus.INVALID
    assert "Duplicate" in " ".join(rows[1].diagnostics)
    assert "Unknown dependencies" in " ".join(rows[1].diagnostics)


def test_dependency_cycles_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text(
        "requirement_id,description,expected,dependencies\nR1,One,x,R2\nR2,Two,y,R1\n",
        encoding="utf-8",
    )
    assert all(
        row.status == RequirementStatus.INVALID for row in load_requirements(source).requirements
    )


def test_invalid_encoding_and_size_limit_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "bad.csv"
    source.write_bytes(b"requirement_id,description\n\xff")
    with pytest.raises(ValueError, match="UTF-8"):
        load_requirements(source)
    source.write_text("requirement_id,description\nR1,ok\n", encoding="utf-8")
    with pytest.raises(ValueError, match="byte limit"):
        load_requirements(source, max_bytes=2)


def test_empty_missing_columns_conflicts_and_bad_structured_rows(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty or has no header"):
        load_requirements(source)
    source.write_text("description,expected\nOnly text,Value\n", encoding="utf-8")
    with pytest.raises(ValueError, match="requirement_id column"):
        load_requirements(source)
    source.write_text(
        "requirement_id,req_id,description,priority,instructions,assertions\n"
        ',R2,"Cannot disambiguate",P0,not-json,\n',
        encoding="utf-8",
    )
    loaded = load_requirements(source)
    assert loaded.diagnostics
    row = loaded.requirements[0]
    assert row.requirement_id == "row_2"
    assert row.status == RequirementStatus.INVALID
    assert any("Unsupported priority" in item for item in row.diagnostics)
    assert any("Expecting value" in item for item in row.diagnostics)


def test_csv_simple_action_fields_malformed_shapes_and_missing_description(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    fields = [
        "requirement_id",
        "description",
        "action",
        "target",
        "value",
        "parameters",
        "timeout_seconds",
        "property",
        "expected",
        "assertions",
        "test_cases",
        "instructions",
    ]
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "requirement_id": "SIMPLE",
                "description": "Simple control",
                "action": "set_text",
                "target": "field",
                "value": "0010",
                "property": "text",
                "expected": "0010",
            }
        )
        writer.writerow(
            {
                "requirement_id": "SHAPE",
                "description": "Invalid array",
                "instructions": "not used",
                "action": "",
                "assertions": "{}",
            }
        )
        writer.writerow(
            {
                "requirement_id": "COMBO",
                "description": "Conflicting encodings",
                "action": "click",
                "target": "button",
                "property": "text",
                "expected": "Ready",
                "test_cases": "[]",
            }
        )
        writer.writerow({"requirement_id": "EMPTY", "action": "click", "target": "x"})
        writer.writerow(
            {
                "requirement_id": "UNSUPPORTED",
                "description": "Unsupported action",
                "instructions": json.dumps([{"action": "shell", "target": "x"}]),
                "assertions": json.dumps([{"target": "x", "expected": "value"}]),
            }
        )
    loaded = load_requirements(source)
    assert loaded.requirements[0].instructions[0]["value"] == "0010"
    assert loaded.requirements[1].status == RequirementStatus.INVALID
    assert loaded.requirements[2].status == RequirementStatus.INVALID
    assert loaded.requirements[3].status == RequirementStatus.INVALID
    assert loaded.requirements[4].status == RequirementStatus.UNSUPPORTED
    assert loaded.requirements[4].category == RequirementCategory.UNSUPPORTED


def test_structured_requirement_classification_is_operation_based() -> None:
    assert classify_requirement((), ()) == RequirementCategory.UNRESOLVED
    assert (
        classify_requirement(
            ({"action": "click", "target": "control"},),
            ({"target": "output", "expected": "ready"},),
        )
        == RequirementCategory.OUTPUT_VERIFICATION
    )
    assert (
        classify_requirement(
            ({"action": "set_text", "target": "field", "value": "x"},),
            ({"target": "output", "expected": "ready"},),
        )
        == RequirementCategory.INPUT_VALIDATION
    )
    assert (
        classify_requirement(
            ({"action": "read_value", "target": "amount"},),
            ({"target": "amount", "property": "value", "operator": "greater_than", "expected": 1},),
        )
        == RequirementCategory.NUMERIC_COMPARISON
    )


def test_invalid_test_case_shapes_are_reported(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text(
        "requirement_id,description,test_cases\nR1,Shape,[1]\nR2,Empty,[]\n",
        encoding="utf-8",
    )
    rows = load_requirements(source).requirements
    assert rows[0].status == RequirementStatus.INVALID
    assert rows[1].status == RequirementStatus.INCOMPLETE


def test_configured_column_mapping_is_explicit(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text("ticket,summary,oracle\n001,Check,0010\n", encoding="utf-8")
    loaded = load_requirements(
        source,
        column_mapping={
            "ticket": "requirement_id",
            "summary": "description",
            "oracle": "expected",
        },
    )
    assert loaded.requirements[0].requirement_id == "001"
    assert loaded.requirements[0].expected_behavior == "0010"


def test_plan_builder_generates_generic_multistep_test_ir() -> None:
    project = ROOT / "fixtures" / "qt_temperature_app"
    csv_path = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    loaded = load_requirements(csv_path)
    result = build_test_plan(project, loaded, phase="1", module="conversion")
    assert result.plan is not None
    scenario = result.plan.tests[0]
    assert scenario.requirement_id == "REQ_TEMP_001"
    assert [step.action.value for step in scenario.steps] == ["set_text", "click"]
    assert [item.expected for item in scenario.assertions] == ["0.0 °C", "32"]
    assert [item["expected"] for item in result.oracle["assertions"]] == ["0.0 °C", "32"]
    from dna.testing.test_ir import TestPlan

    assert TestPlan.model_validate_json(result.plan.model_dump_json()).tests


def test_natural_language_without_explicit_actions_remains_unresolved(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    source.write_text(
        "requirement_id,description,expected,phase\n"
        "R1,The user should be able to continue,Ready,1\n",
        encoding="utf-8",
    )
    result = build_test_plan(ROOT / "fixtures" / "qt_temperature_app", load_requirements(source))
    assert result.plan is None
    assert result.requirements[0].status == RequirementStatus.UNRESOLVED


def test_one_requirement_can_generate_multiple_traceable_tests(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    cases = [
        {
            "name": "First observation",
            "instructions": [{"action": "click", "target": "convertButton"}],
            "assertions": [
                {
                    "target": "temperatureOutput",
                    "property": "text",
                    "operator": "equals",
                    "expected": "Ready",
                }
            ],
        },
        {
            "name": "Second observation",
            "instructions": [{"action": "click", "target": "convertButton"}],
            "assertions": [
                {
                    "target": "temperatureInput",
                    "property": "text",
                    "operator": "equals",
                    "expected": "",
                }
            ],
        },
    ]
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["requirement_id", "description", "test_cases"])
        writer.writeheader()
        writer.writerow(
            {
                "requirement_id": "REQ_MULTI",
                "description": "Two required checks",
                "test_cases": json.dumps(cases),
            }
        )
    planned = build_test_plan(ROOT / "fixtures" / "qt_temperature_app", load_requirements(source))
    assert planned.plan is not None
    assert len(planned.plan.tests) == 2
    assert {case.requirement_id for case in planned.plan.tests} == {"REQ_MULTI"}
    assert len({case.test_id for case in planned.plan.tests}) == 2


def test_assertion_types_tolerance_and_invalid_values() -> None:
    typed = _assertion(
        {
            "target": "numericOutput",
            "property": "value",
            "operator": "equals",
            "expected": "2.5",
            "expected_type": "number",
            "tolerance": "0.1",
        },
        [],
        "R_NUM",
        1,
    )
    assert typed.expected == 2.5
    assert typed.tolerance == 0.1
    boolean = _assertion(
        {"target": "check", "property": "enabled", "operator": "equals", "expected": "true"},
        [],
        "R_BOOL",
        1,
    )
    assert boolean.expected is True
    with pytest.raises(ValueError, match="unsupported assertion fields"):
        _assertion({"target": "x", "expected": "y", "shell": "echo"}, [], "R", 1)
    with pytest.raises(ValueError, match="finite non-negative"):
        _assertion({"target": "x", "expected": 1, "tolerance": "nan"}, [], "R", 1)


def test_widget_resolution_is_exact_and_ambiguous_text_is_rejected() -> None:
    widgets = [
        WidgetInfo("first", "QPushButton", "Continue", None, "one.ui"),
        WidgetInfo("second", "QPushButton", "Continue", None, "two.ui"),
    ]
    assert _resolve_target("first", widgets) == "first"
    assert _resolve_target("lateCreated", widgets) == "lateCreated"
    with pytest.raises(ValueError, match="ambiguous displayed-text"):
        _resolve_target("Continue", widgets)
    with pytest.raises(ValueError, match="ambiguous widget selector"):
        _resolve_target("first", [widgets[0], widgets[0]])
    with pytest.raises(ValueError, match="explicit widget object name"):
        _resolve_target(None, widgets)


def test_unique_display_text_maps_to_ui_object_and_safe_ids_are_stable() -> None:
    project = ROOT / "fixtures" / "qt_button_app_correct"
    inventory = inspect_project(project)
    widgets = _widgets(project, inventory.files["ui"])
    assert _resolve_target("Button 1", widgets) == "pushButton"
    assert _safe_id("customer / profile") == "customer_profile"


def test_assertion_operators_and_step_parameter_validation() -> None:
    assert (
        _assertion(
            {"target": "output", "property": "value", "operator": "greater_than", "expected": "5"},
            [],
            "R",
            1,
        ).expected
        == 5
    )
    assert (
        _assertion(
            {"target": "output", "operator": "true"},
            [],
            "R",
            1,
        ).expected
        is None
    )
    with pytest.raises(ValueError, match="independent expected"):
        _assertion({"target": "output", "operator": "equals"}, [], "R", 1)
    with pytest.raises(ValueError, match="optional assertions"):
        _assertion({"target": "output", "expected": "x", "required": False}, [], "R", 1)
    with pytest.raises(ValueError, match="unsupported action fields"):
        _steps(({"action": "click", "target": "x", "command": "run"},), [], "R")
    with pytest.raises(ValueError, match="requires a value"):
        _steps(({"action": "set_text", "target": "x"},), [], "R")


def test_planner_rejects_invalid_typed_values_and_timeouts() -> None:
    invalid_assertions = [
        ({"target": "x", "expected": "maybe", "property": "enabled"}, "must be true or false"),
        ({"target": "x", "expected": "x", "expected_type": "object"}, "unsupported expected_type"),
        (
            {"target": "x", "expected": "NaN", "expected_type": "number", "tolerance": "1"},
            "numeric expected value",
        ),
        ({"target": "x", "expected": "NaN", "operator": "greater_than"}, "numeric expected data"),
        ({"target": "x", "expected": "not json", "operator": "range"}, "JSON pair"),
    ]
    for value, message in invalid_assertions:
        with pytest.raises(ValueError, match=message):
            _assertion(value, [], "R", 1)
    with pytest.raises(ValueError, match="action parameters"):
        _steps(({"action": "click", "target": "x", "parameters": []},), [], "R")
    with pytest.raises(ValueError):
        _steps(({"action": "click", "target": "x", "timeout_seconds": "bad"},), [], "R")
    assert _steps(({"action": "set_text", "target": "x", "value": 10},), [], "R")[0].value == "10"


def test_action_catalog_is_derived_from_test_ir_registry() -> None:
    values = action_catalog()
    assert {item["action_id"] for item in values} >= {"click", "set_text", "table_cell"}
    assert all(item["runtime_registered"] for item in values)


def test_requirement_result_status_precedence() -> None:
    requirement = SimpleNamespace(status=RequirementStatus.EXECUTABLE)
    assert _requirement_status(requirement, [], False) == "NOT_SELECTED"
    assert _requirement_status(requirement, [], True) == "NOT_RUN"
    assert (
        _requirement_status(SimpleNamespace(status=RequirementStatus.UNRESOLVED), [], True)
        == "UNRESOLVED"
    )
    assert (
        _requirement_status(requirement, [SimpleNamespace(status=EngineStatus.FAIL)], True)
        == "FAIL"
    )
    assert (
        _requirement_status(
            requirement,
            [
                SimpleNamespace(status=EngineStatus.PASS),
                SimpleNamespace(status=EngineStatus.BLOCKED),
            ],
            True,
        )
        == "BLOCKED"
    )
    assert (
        _requirement_status(requirement, [SimpleNamespace(status=EngineStatus.PASS)], True)
        == "PASS"
    )


def test_requirement_scope_and_dependency_order_are_deterministic(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    structured = json.dumps(
        [
            {
                "instructions": [{"action": "click", "target": "convertButton"}],
                "assertions": [{"target": "temperatureOutput", "expected": "Ready"}],
            }
        ]
    )
    columns = [
        "requirement_id",
        "description",
        "phase",
        "module",
        "priority",
        "group",
        "dependencies",
        "test_cases",
    ]
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerow(
            {
                "requirement_id": "DEP",
                "description": "Dependent",
                "phase": "2",
                "module": "b",
                "priority": "high",
                "group": "g",
                "dependencies": "PRE",
                "test_cases": structured,
            }
        )
        writer.writerow(
            {
                "requirement_id": "PRE",
                "description": "Prerequisite",
                "phase": "1",
                "module": "a",
                "priority": "medium",
                "group": "g",
                "test_cases": structured,
            }
        )
    planned = build_test_plan(
        ROOT / "fixtures" / "qt_temperature_app",
        load_requirements(source),
        phase="2",
        module="b",
        priority="high",
        group="g",
        requirement_ids=("DEP",),
    )
    assert planned.plan is not None
    assert [test.requirement_id for test in planned.plan.tests] == ["PRE", "DEP"]
    assert PlanningScope(phase="2", module="b", priority="high").phase == "2"


def test_unplannable_prerequisite_blocks_dependent_requirement(tmp_path: Path) -> None:
    source = tmp_path / "requirements.csv"
    instruction = json.dumps([{"action": "click", "target": "convertButton"}])
    assertion = json.dumps([{"target": "temperatureOutput", "expected": "Ready"}])
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "requirement_id",
                "description",
                "phase",
                "dependencies",
                "instructions",
                "assertions",
                "expected",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "requirement_id": "DEP",
                "description": "Dependent",
                "phase": "2",
                "dependencies": "PRE",
                "instructions": instruction,
                "assertions": assertion,
            }
        )
        writer.writerow(
            {
                "requirement_id": "PRE",
                "description": "Prerequisite",
                "phase": "1",
                "expected": "Ready",
            }
        )
    planned = build_test_plan(
        ROOT / "fixtures" / "qt_temperature_app", load_requirements(source), phase="2"
    )
    assert planned.plan is None
    statuses = {item.requirement_id: item.status for item in planned.requirements}
    assert statuses["DEP"] == RequirementStatus.UNRESOLVED
    assert statuses["PRE"] == RequirementStatus.UNRESOLVED


def test_unresolved_requirement_execution_writes_report(tmp_path: Path) -> None:
    requirements = tmp_path / "requirements.csv"
    requirements.write_text(
        "requirement_id,description,expected\nR1,Do a business workflow,Known\n",
        encoding="utf-8",
    )
    settings = Settings(workspace_dir=tmp_path / "workspaces")
    report = execute_requirements(ROOT / "fixtures" / "qt_temperature_app", requirements, settings)
    assert report["run_id"] is None
    assert report["requirement_results"][0]["status"] == "UNRESOLVED"
    assert Path(report["report_path"]).is_file()


def test_service_plan_generation_and_requirement_result_aggregation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requirements = tmp_path / "requirements.csv"
    requirements.write_bytes(
        (ROOT / "fixtures" / "requirements" / "temperature_requirements.csv").read_bytes()
    )
    settings = Settings(workspace_dir=tmp_path / "workspaces")
    generated = generate_plan(ROOT / "fixtures" / "qt_temperature_app", requirements, settings)
    assert generated["test_plan"] is not None

    class FakeEngine:
        mutate_input = False
        report_oracle_status = "verified"
        report_source_status = "verified"

        def __init__(self, _settings: Settings) -> None:
            pass

        def run_plan(self, _project: Path, plan_path: Path, module: str | None = None) -> object:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            scenario = plan["tests"][0]
            run_path = tmp_path / "fake_run"
            (run_path / "reports").mkdir(parents=True, exist_ok=True)
            if self.mutate_input:
                requirements.write_text("modified during execution", encoding="utf-8")
            result = EngineResult(
                test_id=scenario["test_id"],
                name="check",
                function="executeScenario",
                status=EngineStatus.PASS,
                actual="0.0 °C",
                actual_observations={
                    item["assertion_id"]: "observed" for item in scenario["assertions"]
                },
                evidence=str(run_path / "results.xml"),
            )
            extra_results = tuple(
                result.model_copy(
                    update={
                        "test_id": scenario["test_id"],
                        "actual_observations": {
                            item["assertion_id"]: "observed" for item in scenario["assertions"]
                        },
                    }
                )
                for scenario in plan["tests"][1:]
            )
            results = (result, *extra_results)
            return SimpleNamespace(
                run_id="run_fake",
                workspace=run_path,
                results=results,
                source_integrity=self.report_source_status,
                oracle_integrity=self.report_oracle_status,
                model_dump=lambda mode: {"summary": {"passed": len(results)}},
            )

    monkeypatch.setattr("dna.requirements.service.TestingEngine", FakeEngine)
    report = execute_requirements(ROOT / "fixtures" / "qt_temperature_app", requirements, settings)
    row = report["requirement_results"][0]
    assert row["status"] == "PASS"
    assert len(row["actual_observations"]) == 2
    assert row["test_ids"]
    original_csv = (
        ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    ).read_bytes()
    requirements.write_bytes(original_csv)
    FakeEngine.mutate_input = True
    changed = execute_requirements(ROOT / "fixtures" / "qt_temperature_app", requirements, settings)
    assert changed["input_integrity"] == "violation"
    assert changed["requirement_results"][0]["status"] == "ERROR"
    requirements.write_bytes(original_csv)
    FakeEngine.mutate_input = False
    FakeEngine.report_oracle_status = "violation"
    rejected_oracle = execute_requirements(
        ROOT / "fixtures" / "qt_temperature_app", requirements, settings
    )
    assert rejected_oracle["oracle_integrity"] == "violation"
    assert rejected_oracle["requirement_results"][0]["status"] == "ERROR"
    FakeEngine.report_oracle_status = "verified"
    many_source = tmp_path / "multiple.csv"
    many_cases = [
        {
            "instructions": [{"action": "click", "target": "convertButton"}],
            "assertions": [{"target": "temperatureOutput", "expected": "Ready"}],
        },
        {
            "instructions": [{"action": "click", "target": "convertButton"}],
            "assertions": [{"target": "temperatureInput", "expected": ""}],
        },
    ]
    with many_source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["requirement_id", "description", "test_cases"])
        writer.writeheader()
        writer.writerow(
            {
                "requirement_id": "REQ_MANY",
                "description": "Many checks",
                "test_cases": json.dumps(many_cases),
            }
        )
    many_report = execute_requirements(
        ROOT / "fixtures" / "qt_temperature_app", many_source, settings
    )
    many_row = many_report["requirement_results"][0]
    assert many_row["status"] == "PASS"
    assert len(many_row["test_ids"]) == 2


def test_requirement_cli_validate_and_generate_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DNA_WORKSPACE_DIR", str(tmp_path / "workspaces"))
    source = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    project = ROOT / "fixtures" / "qt_temperature_app"
    assert main(["requirements", "validate", "--file", str(source)]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["total"] == 1
    assert (
        main(
            [
                "plan",
                "generate",
                "--project",
                str(project),
                "--requirements",
                str(source),
                "--phase",
                "1",
                "--module",
                "conversion",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["test_plan"]["tests"][0]["requirement_id"] == "REQ_TEMP_001"
