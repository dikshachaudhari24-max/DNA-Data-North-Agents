import pytest

from dna.project.capabilities import detect_capabilities
from dna.project.inspector import inspect_project
from dna.project.profiler import profile_inventory
from dna.testing.test_ir import AssertionOperator, AssertionSpec, WidgetSelector
from dna.testing.test_ir import TestPlan as PlanModel
from dna.validation.assertion_engine import evaluate_assertion

ROOT = __import__("pathlib").Path(__file__).parents[2]


def test_profile_capability_and_assertion_failure_edges():
    profile = profile_inventory(inspect_project(ROOT / "tests/fixtures/qt_calculator_app"))
    assert detect_capabilities(profile)
    assert detect_capabilities(object()) == ()
    with pytest.raises(ValueError, match="entry_class and entry_header"):
        profile.model_copy(update={"entry_class": "MainWindow", "entry_header": None}).__class__(
            **{**profile.model_dump(), "entry_class": "MainWindow", "entry_header": None}
        )
    spec = AssertionSpec(
        assertion_id="A",
        target=WidgetSelector(object_name="x"),
        property="value",
        operator=AssertionOperator.RANGE,
        expected=[1, 2],
    )
    assert not evaluate_assertion(spec, "not numeric").passed


def test_test_ir_duplicate_and_invalid_assertions():
    source = (ROOT / "tests/fixtures/test_plans/calculator_ir.json").read_text(encoding="utf-8")
    import json

    raw = json.loads(source)
    raw["tests"][1]["assertions"][0]["assertion_id"] = raw["tests"][0]["assertions"][0][
        "assertion_id"
    ]
    with pytest.raises(ValueError, match="assertion identifiers"):
        PlanModel.model_validate(raw)
    raw = json.loads(source)
    raw["tests"][0]["depends_on"] = [raw["tests"][0]["test_id"]]
    with pytest.raises(ValueError, match="cannot depend on itself"):
        PlanModel.model_validate(raw)
    raw = json.loads(source)
    raw["tests"][0]["assertions"][0]["property"] = "unknown"
    with pytest.raises(ValueError, match="unsupported assertion property"):
        PlanModel.model_validate(raw)
