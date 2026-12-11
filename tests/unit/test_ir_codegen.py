from pathlib import Path

import pytest

from dna.core.exceptions import ProjectInspectionError
from dna.project.profiler import profile_project
from dna.testing.ir_codegen import generate_qt_test_source, plan_suite
from dna.testing.test_ir import TestPlan as PlanModel

ROOT = Path(__file__).parents[2]
PLAN = PlanModel.model_validate_json(
    (ROOT / "tests/fixtures/test_plans/calculator_ir.json").read_bytes()
)
PROFILE = profile_project(ROOT / "tests/fixtures/qt_calculator_app")


def test_plan_is_json_data_and_bootstrap_contains_no_scenario_logic():
    bootstrap = generate_qt_test_source(PLAN, PROFILE)
    assert "dnaCreateApplication" in bootstrap
    assert "CalculatorWindow" in bootstrap
    assert "PLAN_ADD_001" not in bootstrap
    assert "QTest::mouseClick" not in bootstrap
    suite = plan_suite(PLAN, "generated", "generated_plan.cpp")
    assert suite.execution_mode == "test_ir_runtime"
    assert {case.data_row_id for case in suite.test_cases} == {
        scenario.test_id for scenario in PLAN.tests
    }
    assert {case.function for case in suite.test_cases} == {"executeScenario"}


def test_plan_bootstrap_rejects_unsupported_profile_details():
    with pytest.raises(ProjectInspectionError, match="entry_class"):
        generate_qt_test_source(
            PLAN, PROFILE.model_copy(update={"entry_class": None, "entry_header": None})
        )
    with pytest.raises(ProjectInspectionError, match="Qt Widgets"):
        generate_qt_test_source(PLAN, PROFILE.model_copy(update={"classification": "Qt Quick"}))
    with pytest.raises(ProjectInspectionError, match="entry_header"):
        generate_qt_test_source(PLAN, PROFILE.model_copy(update={"entry_header": "../escape.h"}))
    with pytest.raises(ProjectInspectionError, match="initialization"):
        generate_qt_test_source(
            PLAN,
            PROFILE.model_copy(update={"initialization_requirements": ("load config",)}),
        )
