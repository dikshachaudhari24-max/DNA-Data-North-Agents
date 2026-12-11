import json
import shutil
from pathlib import Path

import pytest

from dna.cli import main

ROOT = Path(__file__).parents[2]
CASES = (
    ("qt_button_app_correct", 0, "completed", 2, 0),
    ("qt_button_app_defective", 1, "functional_failures", 1, 1),
    ("qt_button_app_compile_error", 3, "build_failed", 0, 0),
    ("qt_button_app_missing_widget", 1, "functional_failures", 1, 1),
)


@pytest.mark.real_qt
@pytest.mark.end_to_end
@pytest.mark.parametrize(("fixture", "exit_code", "status", "passed", "failed"), CASES)
def test_real_qt_pipeline(
    fixture: str,
    exit_code: int,
    status: str,
    passed: int,
    failed: int,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DNA_TEST_SUITE_DIR", str(ROOT / "tests" / "fixtures" / "native_suites"))
    project = ROOT / "tests" / "fixtures" / fixture
    actual_exit = main(["test", "--project", str(project), "--suite", "two_button", "--json"])
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert actual_exit == exit_code
    assert report["run_status"] == status
    assert report["summary"]["passed"] == passed
    assert report["summary"]["failed"] == failed
    assert report["source_integrity"] == "verified"
    assert report["suite_integrity"] == "verified"
    assert (
        Path(report["artifacts"]["xml"]).is_file()
        if report["artifacts"]["xml"]
        else status == "build_failed"
    )
    if fixture == "qt_button_app_defective":
        assert report["results"][1]["expected"] == "20"
        assert report["results"][1]["actual"] == "25"
    if fixture == "qt_button_app_missing_widget":
        assert "not found" in report["results"][1]["failure_message"].lower()


@pytest.mark.real_qt
@pytest.mark.end_to_end
def test_second_registered_application_uses_same_engine(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DNA_TEST_SUITE_DIR", str(ROOT / "tests" / "fixtures" / "native_suites"))
    project = ROOT / "tests" / "fixtures" / "qt_calculator_app"
    actual_exit = main(["test", "--project", str(project), "--suite", "calculator", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert actual_exit == 0
    assert report["run_status"] == "completed"
    assert report["summary"]["passed"] == 3
    assert [result["actual"] for result in report["results"]] == [
        "30",
        "-10",
        "Invalid input",
    ]


@pytest.mark.real_qt
@pytest.mark.end_to_end
def test_test_ir_plan_runs_by_module_with_dependencies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = ROOT / "tests" / "fixtures" / "qt_calculator_app"
    plan = ROOT / "tests" / "fixtures" / "test_plans" / "calculator_ir.json"
    actual_exit = main(
        ["test", "--project", str(project), "--plan", str(plan), "--module", "validation", "--json"]
    )
    report = json.loads(capsys.readouterr().out)
    assert actual_exit == 0
    assert report["suite_id"] == "calculator_ir"
    assert report["selected_module"] == "validation"
    assert report["summary"]["planned"] == 2
    assert report["summary"]["passed"] == 2
    assert report["oracle_integrity"] == "verified"


@pytest.mark.real_qt
@pytest.mark.end_to_end
def test_failed_plan_dependency_blocks_dependent_test(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = ROOT / "tests" / "fixtures" / "qt_calculator_app"
    plan = tmp_path / "defective_oracle.json"
    shutil.copy2(ROOT / "tests" / "fixtures" / "test_plans" / "calculator_ir.json", plan)
    value = json.loads(plan.read_text(encoding="utf-8"))
    value["tests"][0]["assertions"][0]["expected"] = "31"
    plan.write_text(json.dumps(value), encoding="utf-8")
    actual_exit = main(["test", "--project", str(project), "--plan", str(plan), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert actual_exit == 1
    assert report["results"][0]["status"] == "FAIL"
    assert report["results"][1]["status"] == "BLOCKED"


@pytest.mark.real_qt
@pytest.mark.end_to_end
@pytest.mark.parametrize(
    ("fixture", "plan_name", "expected"),
    [
        ("qt_login_app", "login_ir.json", ["Invalid credentials", "Welcome"]),
        ("qt_form_app", "form_ir.json", ["Enabled:Report"]),
        ("qt_multiwindow_app", "multiwindow_ir.json", ["Details ready"]),
        (
            "qt_temperature_app",
            "temperature_converter_ir.json",
            ["0.0 °C"],
        ),
        (
            "qt_runtime_actions_app",
            "runtime_actions_ir.json",
            ["double-clicked", "7"],
        ),
    ],
)
def test_generic_test_ir_actions_on_independent_applications(
    fixture: str,
    plan_name: str,
    expected: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = ROOT / "tests" / "fixtures" / fixture
    plan = ROOT / "tests" / "fixtures" / "test_plans" / plan_name
    actual_exit = main(["test", "--project", str(project), "--plan", str(plan), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert actual_exit == 0
    assert report["run_status"] == "completed"
    assert report["summary"]["passed"] == len(expected)
    assert [item["actual"] for item in report["results"]] == expected
    assert report["oracle_integrity"] == "verified"
    assert Path(report["artifacts"]["observations"]).is_file()


@pytest.mark.real_qt
@pytest.mark.end_to_end
@pytest.mark.parametrize(
    ("requirements_file", "exit_code", "status"),
    [
        ("temperature_requirements.csv", 0, "PASS"),
        ("temperature_requirements_wrong.csv", 1, "FAIL"),
    ],
)
def test_structured_requirements_use_generic_engine_on_unseen_app(
    requirements_file: str,
    exit_code: int,
    status: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The temperature fixture is selected by path and has no engine-specific planner."""
    project = ROOT / "tests" / "fixtures" / "qt_temperature_app"
    requirements = ROOT / "tests" / "fixtures" / "requirements" / requirements_file
    actual_exit = main(["test", "--project", str(project), "--requirements", str(requirements)])
    report = json.loads(capsys.readouterr().out)
    row = report["requirement_results"][0]
    assert actual_exit == exit_code
    assert row["status"] == status
    assert row["requirement_id"] in report["traceability"]
    assert len(row["actual_observations"]) == 2
    assert report["source_integrity"] == "verified"
    assert report["oracle_integrity"] == "verified"
    assert report["input_integrity"] == "verified"
    assert Path(row["evidence_reference"][0]).is_file()
    assert Path(report["report_path"]).is_file()
    artifact_workspace = Path(report["artifacts"]["workspace"])
    assert (
        artifact_workspace.joinpath("requirements", "original_requirements.csv").read_bytes()
        == requirements.read_bytes()
    )
    assert artifact_workspace.joinpath("planning", "protected_oracle.json").is_file()
    if status == "PASS":
        assert row["actual_observations"]
        main(["report", "--run-id", report["run_id"], "--requirements"])
        retrieved = json.loads(capsys.readouterr().out)
        assert retrieved["traceability"] == report["traceability"]
