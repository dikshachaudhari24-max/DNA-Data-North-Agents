import json
import shutil
from pathlib import Path

import pytest

from dna.build.diagnostics import classify_build_failure
from dna.build.mingw_adapter import tool_environment
from dna.build.qmake_adapter import read_safe_build_options
from dna.cli import main as cli_main
from dna.core.config import Settings
from dna.core.exceptions import (
    CommandTimeoutError,
    PathValidationError,
    ProjectInspectionError,
    UIParsingError,
)
from dna.pipeline.scheduler import topological_modules
from dna.pipeline.states import PipelineState, validate_transition
from dna.project.inspector import inspect_project
from dna.project.profiler import profile_project
from dna.project.ui_parser import parse_ui
from dna.project.widget_resolver import WidgetResolutionError, resolve_static_widget
from dna.reporting.console_reporter import render_console
from dna.reporting.json_reporter import write_json_report
from dna.results.aggregator import aggregate
from dna.results.qt_xml_parser import parse_qt_xml
from dna.results.validator import validate_results
from dna.testing.adapters.qt_test import QtTestAdapter
from dna.testing.engine import TestingEngine as EngineUnderTest
from dna.testing.models import BuildResult, BuildStatus, RunStatus
from dna.testing.models import TestStatus as Outcome
from dna.testing.registry import AdapterRegistry
from dna.testing.suite_loader import SuiteLoadError, list_suites, load_suite
from dna.testing.test_ir import (
    AssertionOperator,
    AssertionSpec,
    WidgetSelector,
)
from dna.testing.test_ir import TestPlan as ValidatedPlan
from dna.validation.assertion_engine import evaluate_assertion
from dna.validation.oracle import oracle_fingerprint

ROOT = Path(__file__).parents[2]
SUITES = ROOT / "tests" / "fixtures" / "native_suites"
SAMPLE = ROOT / "tests" / "fixtures" / "qt_button_app_correct"
XML_SAMPLES = ROOT / "tests" / "fixtures" / "qt_test_xml_samples"
CALCULATOR = ROOT / "tests" / "fixtures" / "qt_calculator_app"
CALCULATOR_PLAN = ROOT / "tests" / "fixtures" / "test_plans" / "calculator_ir.json"


def test_suite_registry_and_integrity() -> None:
    assert list_suites(SUITES) == ["calculator", "two_button"]
    suite = load_suite("two_button", SUITES)
    assert suite.manifest.test_cases[1].expected == "20"
    assert len(suite.fingerprints["tst_buttonapp.cpp"]) == 64


def test_absent_optional_native_suite_registry_is_empty(tmp_path: Path) -> None:
    assert list_suites(tmp_path / "not-configured") == []


def test_qt_xml_limit_is_enforced_by_adapter(tmp_path: Path) -> None:
    settings = Settings(max_qt_xml_bytes=1)
    adapter = QtTestAdapter(settings)
    xml = tmp_path / "large.xml"
    xml.write_text("<TestCase />", encoding="utf-8")
    suite = load_suite("two_button", SUITES).manifest
    with pytest.raises(ProjectInspectionError, match="configured limit"):
        adapter.parse(xml, suite, "", "")


def test_suite_loader_rejects_traversal_and_unknown_suite() -> None:
    with pytest.raises(SuiteLoadError):
        load_suite("../two_button", SUITES)
    with pytest.raises(SuiteLoadError):
        load_suite("not-registered", SUITES)


def test_suite_loader_rejects_duplicate_id_and_missing_assertion(tmp_path: Path) -> None:
    source = tmp_path / "registry" / "broken"
    source.mkdir(parents=True)
    manifest = json.loads((SUITES / "two_button" / "suite.json").read_text(encoding="utf-8"))
    manifest["suite_id"] = "broken"
    manifest["test_cases"][1]["test_id"] = manifest["test_cases"][0]["test_id"]
    (source / "suite.json").write_text(json.dumps(manifest), encoding="utf-8")
    shutil.copy2(SUITES / "two_button" / "tst_buttonapp.cpp", source / "tst_buttonapp.cpp")
    with pytest.raises(SuiteLoadError, match="duplicate"):
        load_suite("broken", tmp_path / "registry")
    manifest["test_cases"][1]["test_id"] = "TC002"
    manifest["test_cases"][1]["expected"] = "999"
    (source / "suite.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SuiteLoadError, match="Expected value"):
        load_suite("broken", tmp_path / "registry")


def test_suite_loader_rejects_unsupported_source_and_missing_function(tmp_path: Path) -> None:
    registry = tmp_path / "registry"
    suite_root = registry / "broken"
    suite_root.mkdir(parents=True)
    manifest = json.loads((SUITES / "two_button" / "suite.json").read_text(encoding="utf-8"))
    manifest["suite_id"] = "broken"
    manifest["test_source"] = "tst_buttonapp.txt"
    (suite_root / "suite.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SuiteLoadError, match="C\\+\\+ .cpp"):
        load_suite("broken", registry)

    manifest["test_source"] = "tst_buttonapp.cpp"
    manifest["test_cases"][0]["function"] = "missingFunction"
    (suite_root / "suite.json").write_text(json.dumps(manifest), encoding="utf-8")
    shutil.copy2(SUITES / "two_button" / "tst_buttonapp.cpp", suite_root / "tst_buttonapp.cpp")
    with pytest.raises(SuiteLoadError, match="undefined test functions"):
        load_suite("broken", registry)


def test_qt_xml_parser_pass_fail_lifecycle_and_observations() -> None:
    suite = load_suite("two_button", SUITES).manifest
    passed = parse_qt_xml(XML_SAMPLES / "pass_qt515.xml", suite)
    assert passed.completed
    assert [item.status for item in passed.functions] == [Outcome.PASS, Outcome.PASS]
    assert [item.actual for item in passed.functions] == ["10", "20"]
    failed = parse_qt_xml(XML_SAMPLES / "fail_qt515.xml", suite)
    assert [item.status for item in failed.functions] == [Outcome.PASS, Outcome.FAIL]
    assert failed.functions[1].actual == "25"
    assert len(failed.functions) == 2  # init/cleanup lifecycle entries are excluded


def test_qt_xml_parser_recovers_complete_records_from_crash(tmp_path: Path) -> None:
    suite = load_suite("two_button", SUITES).manifest
    path = tmp_path / "partial.xml"
    path.write_text(
        '<TestCase name="TestButtonApp"><TestFunction name="initTestCase">'
        '<Incident type="pass"/></TestFunction><TestFunction name="testButton1">'
        '<Incident type="pass"/></TestFunction><TestFunction name="testButton2">',
        encoding="utf-8",
    )
    parsed = parse_qt_xml(path, suite)
    assert not parsed.completed
    results, _ = validate_results(suite, parsed, str(path), execution_error="process crashed")
    assert [result.status for result in results] == [Outcome.INCONCLUSIVE, Outcome.ERROR]


def test_qt_xml_parser_rejects_empty_and_malformed(tmp_path: Path) -> None:
    suite = load_suite("two_button", SUITES).manifest
    path = tmp_path / "bad.xml"
    path.write_text("<TestCase>", encoding="utf-8")
    with pytest.raises(UIParsingError, match="Unable to parse Qt Test XML"):
        parse_qt_xml(path, suite)


def test_result_validation_and_aggregation_are_reconciled() -> None:
    suite = load_suite("two_button", SUITES).manifest
    parsed = parse_qt_xml(XML_SAMPLES / "fail_qt515.xml", suite)
    results, _ = validate_results(suite, parsed, "evidence.xml")
    summary = aggregate(results)
    assert summary.planned == 2
    assert summary.attempted == 2
    assert summary.passed == summary.failed == 1
    assert summary.pass_rate == 0.5
    missing, _ = validate_results(suite, None, None)
    assert all(result.status == Outcome.NOT_RUN for result in missing)
    assert aggregate(missing).pass_rate is None


def test_missing_observation_is_inconclusive_not_pass(tmp_path: Path) -> None:
    suite = load_suite("two_button", SUITES).manifest
    path = tmp_path / "pass_without_observation.xml"
    path.write_text(
        '<TestCase name="TestButtonApp">'
        '<TestFunction name="initTestCase"><Incident type="pass"/></TestFunction>'
        '<TestFunction name="testButton1"><Incident type="pass"/></TestFunction>'
        '<TestFunction name="testButton2"><Incident type="pass"/></TestFunction>'
        '<TestFunction name="cleanupTestCase"><Incident type="pass"/></TestFunction>'
        "</TestCase>",
        encoding="utf-8",
    )
    parsed = parse_qt_xml(path, suite)
    results, _ = validate_results(suite, parsed, str(path))
    assert all(result.status == Outcome.INCONCLUSIVE for result in results)
    assert aggregate(results).inconclusive == 2


def test_build_diagnostic_categories_are_deterministic() -> None:
    assert classify_build_failure("g++: error: bad source", stage="compile") == "compiler_error"
    assert (
        classify_build_failure("moc.exe: error: invalid header", stage="compile") == "moc_failure"
    )
    assert classify_build_failure("", stage="compile", timed_out=True) == "build_timeout"


def test_child_tool_environment_does_not_mutate_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    old_path = "preserve-me"
    monkeypatch.setenv("PATH", old_path)
    env = tool_environment(
        Path("D:/Qt/kit/bin/qmake.exe"),
        Path("D:/Qt/Tools/g++/g++.exe"),
        Path("D:/Qt/Tools/make.exe"),
    )
    assert env["PATH"].startswith("D:\\Qt\\kit\\bin")
    assert env["QT_QPA_PLATFORM_PLUGIN_PATH"].endswith("plugins\\platforms")
    assert __import__("os").environ["PATH"] == old_path


def test_qt_adapter_prepares_standalone_project_and_excludes_entry_point(tmp_path: Path) -> None:
    suite = load_suite("two_button", SUITES)
    inventory = inspect_project(SAMPLE)
    workspace = tmp_path / "run_test"
    workspace.mkdir()
    adapter = QtTestAdapter(Settings())
    adapter.validate_compatibility(inventory, suite.manifest)
    project_file = adapter.prepare(SAMPLE, inventory, suite, workspace)
    generated = project_file.read_text(encoding="utf-8")
    assert generated.startswith("QT += core gui testlib widgets")
    assert "mainwindow.cpp" in generated
    assert "main.cpp" not in generated
    assert "tst_buttonapp.cpp" in generated
    assert (workspace / "application_snapshot" / "mainwindow.ui").is_file()


def test_qmake_settings_are_preserved_and_unsupported_libs_blocked(tmp_path: Path) -> None:
    suite = load_suite("two_button", SUITES)
    inventory = inspect_project(SAMPLE)
    options = read_safe_build_options(SAMPLE, inventory, suite)
    assert "widgets" in options.qt_modules
    assert options.cxx_standard == 17
    unsupported = tmp_path / "unsupported"
    shutil.copytree(SAMPLE, unsupported)
    pro = unsupported / "QTAutoTest.pro"
    pro.write_text(pro.read_text(encoding="utf-8") + "\nLIBS += -lcustom\n", encoding="utf-8")
    unsupported_inventory = inspect_project(unsupported)
    adapter = QtTestAdapter(Settings())
    with pytest.raises(PathValidationError, match="Unsupported qmake instruction"):
        adapter.prepare(unsupported, unsupported_inventory, suite, tmp_path / "run")


class _FaultAdapter:
    adapter_id = "qt_test"

    def __init__(self, mode: str) -> None:
        self.mode = mode

    def validate_compatibility(self, inventory, suite) -> None:
        return None

    def prepare(self, project, inventory, suite, workspace) -> Path:
        (workspace / "application_snapshot").mkdir(exist_ok=True)
        generated = workspace / "generated"
        generated.mkdir(exist_ok=True)
        shutil.copy2(suite.source_path, generated / suite.source_path.name)
        shutil.copy2(suite.root / "suite.json", generated / "suite.json")
        build = workspace / "build"
        build.mkdir(exist_ok=True)
        (build / "stub.exe").write_bytes(b"test-double")
        return generated / "stub.pro"

    def build(self, project_file, workspace) -> BuildResult:
        return BuildResult(
            status=BuildStatus.SUCCESS,
            stage="complete",
            working_directory=workspace / "build",
            executable=workspace / "build" / "stub.exe",
        )

    def execute(
        self, executable, workspace, result_xml, timeout, test_functions=(), extra_environment=None
    ):
        if self.mode == "timeout":
            raise CommandTimeoutError("controlled Qt test timeout")
        result_xml.write_text(
            '<TestCase name="TestButtonApp"><TestFunction name="initTestCase">'
            '<Incident type="pass"/></TestFunction><TestFunction name="testButton1">'
            '<Incident type="pass"/></TestFunction><TestFunction name="testButton2">',
            encoding="utf-8",
        )
        return -1073741819, "", "controlled process crash", 0.1

    def parse(self, xml_path, suite, stdout, stderr):
        return parse_qt_xml(xml_path, suite, stdout, stderr)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("timeout", RunStatus.EXECUTION_FAILED), ("crash", RunStatus.EXECUTION_FAILED)],
)
def test_engine_never_fabricates_passes_for_timeout_or_crash(
    tmp_path: Path, mode: str, expected: RunStatus
) -> None:
    settings = Settings(workspace_dir=tmp_path / "workspaces", test_suite_dir=SUITES)
    registry = AdapterRegistry()
    registry.register(_FaultAdapter(mode))  # type: ignore[arg-type]
    run = EngineUnderTest(settings, adapters=registry).run(SAMPLE, "two_button")
    assert run.run_status == expected
    assert run.source_integrity == "verified"
    assert run.suite_integrity == "verified"
    if mode == "crash":
        assert [result.status for result in run.results] == [Outcome.INCONCLUSIVE, Outcome.ERROR]
    else:
        assert all(result.status == Outcome.ERROR for result in run.results)
    assert Path(run.artifacts["report_json"]).is_file()


def test_json_report_roundtrip(tmp_path: Path) -> None:
    settings = Settings(workspace_dir=tmp_path / "workspaces", test_suite_dir=SUITES)
    registry = AdapterRegistry()
    registry.register(_FaultAdapter("timeout"))  # type: ignore[arg-type]
    run = EngineUnderTest(settings, adapters=registry).run(SAMPLE, "two_button")
    report = write_json_report(run, run.workspace)
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["summary"]["planned"] == 2
    assert data["run_status"] == RunStatus.EXECUTION_FAILED.value
    assert "Diagnostics:" in render_console(run)
    assert "Report:" in render_console(run)


def test_application_profile_and_capability_detection() -> None:
    profile = profile_project(CALCULATOR)
    assert profile.classification == "Qt Widgets"
    assert profile.framework_families == ("QtWidgets",)
    assert profile.supported_strategies == ("qt_test",)
    assert profile.entry_class == "CalculatorWindow"
    assert profile.entry_header == "calculatorwindow.h"
    assert profile.confirmed_fields and profile.inferred_fields


def test_test_ir_validation_oracle_and_dependency_cycles() -> None:
    plan = ValidatedPlan.model_validate_json(CALCULATOR_PLAN.read_bytes())
    assert plan.topological_order() == ("PLAN_ADD_001", "PLAN_INVALID_001")
    assert len(oracle_fingerprint(plan)) == 64
    raw = plan.model_dump(mode="json")
    raw["tests"][0]["depends_on"] = ["PLAN_INVALID_001"]
    with pytest.raises(ValueError, match="cycle"):
        ValidatedPlan.model_validate(raw)
    raw = plan.model_dump(mode="json")
    raw["tests"][0]["steps"][0]["action"] = "run_shell"
    with pytest.raises(ValueError):
        ValidatedPlan.model_validate(raw)


@pytest.mark.parametrize(
    ("expected", "actual", "operator", "passed"),
    [
        ("30", "30", AssertionOperator.EQUALS, True),
        (30, "30", AssertionOperator.EQUALS, False),
        (100.0, 101.5, AssertionOperator.EQUALS, True),
        ([1, 5], 5, AssertionOperator.RANGE, True),
        ([1, 5], 5.1, AssertionOperator.RANGE, False),
        ("ok", "not ok", AssertionOperator.CONTAINS, True),
    ],
)
def test_assertion_engine_uses_fixed_typed_oracle(expected, actual, operator, passed) -> None:
    spec = AssertionSpec(
        assertion_id="A1",
        target=WidgetSelector(object_name="outputLabel"),
        property=(
            "value"
            if isinstance(expected, (int, float)) or operator == AssertionOperator.RANGE
            else "text"
        ),
        operator=operator,
        expected=expected,
        tolerance=2
        if operator == AssertionOperator.EQUALS and isinstance(expected, float)
        else None,
    )
    assert evaluate_assertion(spec, actual).passed is passed


def test_static_widget_resolution_is_exact_and_ambiguity_safe() -> None:
    inventory = inspect_project(CALCULATOR)
    ui = parse_ui(CALCULATOR / inventory.files["ui"][0])
    resolved = resolve_static_widget(
        WidgetSelector(object_name="addButton", widget_type="QPushButton"), ui
    )
    assert resolved.text == "Add"
    with pytest.raises(WidgetResolutionError, match="ambiguous"):
        resolve_static_widget(WidgetSelector(widget_type="QPushButton"), ui)


def test_dependency_scheduler_pipeline_state_and_verified_cache(tmp_path: Path) -> None:
    assert topological_modules(("auth", "report"), {"report": ("auth",), "auth": ()}) == (
        "auth",
        "report",
    )
    with pytest.raises(ValueError, match="cycle"):
        topological_modules(("a", "b"), {"a": ("b",), "b": ("a",)})
    validate_transition(PipelineState.CREATED, PipelineState.PREFLIGHT)
    with pytest.raises(ValueError, match="Invalid pipeline"):
        validate_transition(PipelineState.CREATED, PipelineState.COMPLETED)


def test_plan_oracle_mutation_during_run_is_reported_as_integrity_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan_path = tmp_path / "protected-plan.json"
    shutil.copy2(CALCULATOR_PLAN, plan_path)
    suite_dir = tmp_path / "suites"
    suite_dir.mkdir()
    settings = Settings(workspace_dir=tmp_path / "workspaces", test_suite_dir=suite_dir)
    registry = AdapterRegistry()
    registry.register(_FaultAdapter("timeout"))  # type: ignore[arg-type]
    engine = EngineUnderTest(settings, adapters=registry)
    original_run = engine.run

    def mutate_after_run(project: Path, suite_id: str, module: str | None = None, **kwargs):
        result = original_run(project, suite_id, module, **kwargs)
        raw = json.loads(plan_path.read_text(encoding="utf-8"))
        raw["tests"][0]["assertions"][0]["expected"] = "31"
        plan_path.write_text(json.dumps(raw), encoding="utf-8")
        return result

    monkeypatch.setattr(engine, "run", mutate_after_run)
    result = engine.run_plan(CALCULATOR, plan_path)
    assert result.run_status == RunStatus.INTEGRITY_VIOLATION
    assert result.oracle_integrity == "violation"
    assert any("Test IR changed" in item for item in result.diagnostics)


def test_cli_suite_list_inspect_and_report(tmp_path: Path, monkeypatch, capsys) -> None:
    import dna.cli as cli

    settings = Settings(workspace_dir=tmp_path / "workspaces", test_suite_dir=SUITES)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli_main(["suites", "list"]) == 0
    assert "two_button" in capsys.readouterr().out
    assert cli_main(["suites", "inspect", "--suite", "two_button"]) == 0
    assert "TC001" in capsys.readouterr().out

    registry = AdapterRegistry()
    registry.register(_FaultAdapter("timeout"))  # type: ignore[arg-type]
    run = EngineUnderTest(settings, adapters=registry).run(SAMPLE, "two_button")
    assert cli_main(["report", "--run-id", run.run_id]) == 0
    assert '"suite_id": "two_button"' in capsys.readouterr().out
    assert cli_main(["report", "--run-id", run.run_id, "--build"]) == 0
    assert '"build"' in capsys.readouterr().out


def test_cli_suite_and_report_errors_are_controlled(tmp_path: Path, monkeypatch, capsys) -> None:
    import dna.cli as cli

    settings = Settings(workspace_dir=tmp_path / "workspaces", test_suite_dir=SUITES)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli_main(["suites", "inspect", "--suite", "missing"]) == 2
    assert "dna:" in capsys.readouterr().err
    assert cli_main(["report", "--run-id", "../outside"]) == 2
    assert "dna:" in capsys.readouterr().err


def test_cli_text_views_and_test_report(tmp_path: Path, monkeypatch, capsys) -> None:
    import dna.cli as cli

    settings = Settings(workspace_dir=tmp_path / "workspaces", test_suite_dir=SUITES)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli_main(["inspect", "--project", str(SAMPLE)]) == 0
    assert "Qt Widgets:" in capsys.readouterr().out
    assert cli_main(["widgets", "--project", str(SAMPLE)]) == 0
    assert "pushButton" in capsys.readouterr().out
    assert cli_main(["widgets", "--project", str(SAMPLE), "--json"]) == 0
    assert '"object_name": "pushButton"' in capsys.readouterr().out

    registry = AdapterRegistry()
    registry.register(_FaultAdapter("timeout"))  # type: ignore[arg-type]
    run = EngineUnderTest(settings, adapters=registry).run(SAMPLE, "two_button")

    class StubEngine:
        def __init__(self, _settings) -> None:
            pass

        def run(self, _project, _suite, _module=None):
            return run

    monkeypatch.setattr(cli, "TestingEngine", StubEngine)
    assert cli_main(["test", "--project", str(SAMPLE), "--suite", "two_button"]) == 3
    assert "Run " in capsys.readouterr().out
    assert cli_main(["test", "--project", str(SAMPLE), "--suite", "two_button", "--json"]) == 3
    assert '"run_status": "execution_failed"' in capsys.readouterr().out
    run = run.model_copy(update={"run_status": RunStatus.FUNCTIONAL_FAILURES})
    assert cli_main(["test", "--project", str(SAMPLE), "--suite", "two_button"]) == 1
    capsys.readouterr()
    run = run.model_copy(update={"run_status": RunStatus.INTEGRITY_VIOLATION})
    assert cli_main(["test", "--project", str(SAMPLE), "--suite", "two_button"]) == 4
    capsys.readouterr()
    run = run.model_copy(update={"run_status": RunStatus.COMPLETED})
    assert cli_main(["test", "--project", str(SAMPLE), "--suite", "two_button"]) == 0
