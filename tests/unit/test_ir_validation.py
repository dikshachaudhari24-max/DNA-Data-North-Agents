import json
from pathlib import Path

import pytest

from dna.core.exceptions import ProjectInspectionError
from dna.testing.test_ir import (
    ActionStep,
    ActionType,
    AssertionOperator,
    AssertionSpec,
    WidgetSelector,
    load_test_plan,
)
from dna.testing.test_ir import TestPlan as PlanModel
from dna.validation.assertion_engine import evaluate_assertion
from dna.validation.oracle import load_protected_plan, verify_protected_plan

ROOT = Path(__file__).parents[2]
PLAN_PATH = ROOT / "tests/fixtures/test_plans/calculator_ir.json"


def _assertion(operator, expected=None, property_name="value", **kwargs):
    return AssertionSpec(
        assertion_id="A1",
        target=WidgetSelector(object_name="target"),
        property=property_name,
        operator=operator,
        expected=expected,
        **kwargs,
    )


@pytest.mark.parametrize(
    ("operator", "expected", "actual", "passed"),
    [
        (AssertionOperator.NOT_EQUALS, 2, 3, True),
        (AssertionOperator.TRUE, None, True, True),
        (AssertionOperator.FALSE, None, False, True),
        (AssertionOperator.GREATER_THAN, 2, 3, True),
        (AssertionOperator.LESS_THAN, 4, 3, True),
        (AssertionOperator.RANGE, [1, 4], 3, True),
        (AssertionOperator.CONTAINS, "ell", "hello", True),
        (AssertionOperator.EQUALS, 2, "2", False),
        (AssertionOperator.GREATER_THAN, 2, True, False),
        (AssertionOperator.CONTAINS, "z", "hello", False),
    ],
)
def test_assertion_engine_typed_and_negative_paths(operator, expected, actual, passed):
    spec = _assertion(
        operator, expected, "text" if operator == AssertionOperator.CONTAINS else "value"
    )
    result = evaluate_assertion(spec, actual)
    assert result.passed is passed
    assert (result.diagnostic is None) is passed


def test_oracle_protects_plan_and_reports_invalid_files(tmp_path: Path):
    plan_file = tmp_path / "plan.json"
    plan_file.write_bytes(PLAN_PATH.read_bytes())
    _plan, digest, inventory = load_protected_plan(plan_file)
    assert len(digest) == 64 and "plan.json" in inventory
    assert verify_protected_plan(plan_file, digest)
    plan_file.write_text("{}", encoding="utf-8")
    assert not verify_protected_plan(plan_file, digest)
    with pytest.raises(ProjectInspectionError, match="Unable to load"):
        load_protected_plan(plan_file)


def test_test_ir_rejects_invalid_contracts():
    raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    raw["schema_version"] = "2.0"
    with pytest.raises(ValueError, match="schema version"):
        PlanModel.model_validate(raw)
    raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    raw["tests"][0]["steps"][0].setdefault("parameters", {})["unknown"] = True
    with pytest.raises(ValueError, match="unsupported parameters"):
        PlanModel.model_validate(raw)
    raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    raw["tests"][0]["depends_on"] = ["missing"]
    with pytest.raises(ValueError, match="unknown dependencies"):
        PlanModel.model_validate(raw)
    raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    raw["tests"][0]["preconditions"] = ["database_ready"]
    with pytest.raises(ValueError, match="precondition"):
        PlanModel.model_validate(raw)
    raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    raw["tests"][0]["assertions"][0]["required"] = False
    with pytest.raises(ValueError, match="optional assertions"):
        PlanModel.model_validate(raw)
    raw = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    raw["tests"][0]["assertions"][0]["observation_id"] = "output"
    with pytest.raises(ValueError, match="observation_id"):
        PlanModel.model_validate(raw)
    with pytest.raises(ValueError, match="object_name"):
        ActionStep(action_id="x", action=ActionType.CLICK, target={"widget_type": "QPushButton"})


def test_test_ir_loader_size_limit(tmp_path: Path):
    oversized = tmp_path / "oversized.json"
    oversized.write_bytes(b" " * 1_000_001)
    with pytest.raises(ValueError, match="byte limit"):
        load_test_plan(oversized)
