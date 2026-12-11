"""Versioned, framework-independent contracts for manually trusted test plans."""

import math
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import Field, model_validator

from dna.testing.models import StrictModel


class ActionType(StrEnum):
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    SET_TEXT = "set_text"
    CLEAR = "clear"
    KEY_PRESS = "key_press"
    CHECK = "check"
    UNCHECK = "uncheck"
    SELECT = "select"
    READ_TEXT = "read_text"
    READ_PROPERTY = "read_property"
    READ_VALUE = "read_value"
    IS_VISIBLE = "is_visible"
    IS_ENABLED = "is_enabled"
    TABLE_CELL = "table_cell"
    WAIT_FOR = "wait_for"


class AssertionOperator(StrEnum):
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    TRUE = "true"
    FALSE = "false"
    GREATER_THAN = "greater_than"
    LESS_THAN = "less_than"
    RANGE = "range"
    CONTAINS = "contains"


class WidgetSelector(StrictModel):
    object_name: str | None = None
    widget_type: str | None = None
    parent_object_name: str | None = None
    window_title: str | None = None
    properties: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_selector(self) -> "WidgetSelector":
        if not any((self.object_name, self.widget_type, self.parent_object_name, self.properties)):
            raise ValueError("widget selector must contain at least one identifying field")
        return self


class ActionStep(StrictModel):
    action_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    action: ActionType
    target: WidgetSelector | None = None
    value: Any = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=5, gt=0, le=300)

    @model_validator(mode="after")
    def validate_target(self) -> "ActionStep":
        if self.target is None:
            raise ValueError(f"action {self.action.value} requires a widget selector")
        if self.target.object_name is None:
            raise ValueError("current Test IR adapter requires object_name selectors")
        if (
            self.action in {ActionType.SET_TEXT, ActionType.SELECT, ActionType.KEY_PRESS}
            and self.value is None
        ):
            raise ValueError(f"action {self.action.value} requires a value")
        if self.action in {
            ActionType.SET_TEXT,
            ActionType.SELECT,
            ActionType.KEY_PRESS,
        } and not isinstance(self.value, str):
            raise ValueError(f"action {self.action.value} value must be a string")
        allowed_parameters = {
            ActionType.WAIT_FOR: {"state"},
            ActionType.READ_PROPERTY: {"property"},
            ActionType.READ_TEXT: {"property"},
            ActionType.READ_VALUE: {"property"},
            ActionType.TABLE_CELL: {"row", "column"},
        }.get(self.action, set())
        if set(self.parameters) - allowed_parameters:
            raise ValueError(f"unsupported parameters for action {self.action.value}")
        if self.action == ActionType.WAIT_FOR and self.parameters.get("state", "visible") not in {
            "visible",
            "enabled",
        }:
            raise ValueError("wait_for state must be visible or enabled")
        if self.action == ActionType.TABLE_CELL:
            for coordinate in ("row", "column"):
                value = self.parameters.get(coordinate)
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    raise ValueError("table_cell row and column must be non-negative integers")
        if (
            self.action
            not in {
                ActionType.SET_TEXT,
                ActionType.SELECT,
                ActionType.KEY_PRESS,
            }
            and self.value is not None
        ):
            raise ValueError(f"action {self.action.value} does not accept a value")
        return self


class AssertionSpec(StrictModel):
    assertion_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    target: WidgetSelector
    property: str = Field(min_length=1)
    operator: AssertionOperator
    expected: Any = None
    tolerance: float | None = Field(default=None, ge=0)
    required: bool = True
    observation_id: str | None = None

    @model_validator(mode="after")
    def validate_contract(self) -> "AssertionSpec":
        if self.property not in {"text", "value", "visible", "enabled", "exists"}:
            raise ValueError(f"unsupported assertion property: {self.property}")
        if (
            self.operator not in {AssertionOperator.TRUE, AssertionOperator.FALSE}
            and self.expected is None
        ):
            raise ValueError("assertion requires an independently specified expected value")
        if self.tolerance is not None and self.operator != AssertionOperator.EQUALS:
            raise ValueError("tolerance is supported only for numeric equality assertions")
        if self.tolerance is not None and (
            not _is_number(self.expected) or not math.isfinite(self.tolerance)
        ):
            raise ValueError("numeric tolerance requires a finite numeric expected value")
        if self.operator in {
            AssertionOperator.GREATER_THAN,
            AssertionOperator.LESS_THAN,
        } and not _is_number(self.expected):
            raise ValueError("ordered comparisons require a numeric expected value")
        if self.operator == AssertionOperator.RANGE and (
            not isinstance(self.expected, (list, tuple))
            or len(self.expected) != 2
            or not all(_is_number(value) and math.isfinite(value) for value in self.expected)
            or self.expected[0] > self.expected[1]
        ):
            raise ValueError("range expected value must contain two ordered finite numbers")
        if self.property in {"visible", "enabled", "exists"} and self.operator not in {
            AssertionOperator.EQUALS,
            AssertionOperator.NOT_EQUALS,
            AssertionOperator.TRUE,
            AssertionOperator.FALSE,
        }:
            raise ValueError("boolean widget properties require a boolean assertion")
        if (
            self.property in {"visible", "enabled", "exists"}
            and self.operator
            in {
                AssertionOperator.EQUALS,
                AssertionOperator.NOT_EQUALS,
            }
            and not isinstance(self.expected, bool)
        ):
            raise ValueError("boolean widget properties require a boolean expected value")
        if self.property == "text" and self.operator in {
            AssertionOperator.GREATER_THAN,
            AssertionOperator.LESS_THAN,
            AssertionOperator.RANGE,
        }:
            raise ValueError("text properties do not support numeric assertions")
        if self.operator == AssertionOperator.CONTAINS and not isinstance(self.expected, str):
            raise ValueError("contains assertion expected value must be text")
        return self


class TestScenario(StrictModel):
    test_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    name: str
    module: str = "default"
    requirement_id: str | None = None
    preconditions: tuple[str, ...] = ()
    steps: tuple[ActionStep, ...] = Field(min_length=1)
    assertions: tuple[AssertionSpec, ...] = Field(min_length=1)
    depends_on: tuple[str, ...] = ()
    timeout_seconds: float = Field(default=30, gt=0, le=3600)
    cleanup: tuple[ActionStep, ...] = ()
    evidence_required: bool = True

    @model_validator(mode="after")
    def unique_local_ids(self) -> "TestScenario":
        step_ids = [step.action_id for step in (*self.steps, *self.cleanup)]
        assertion_ids = [item.assertion_id for item in self.assertions]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("action identifiers must be unique within a test")
        if len(assertion_ids) != len(set(assertion_ids)):
            raise ValueError("assertion identifiers must be unique within a test")
        if set(self.preconditions) - {"application_ready"}:
            raise ValueError("unsupported Test IR precondition")
        if any(not assertion.required for assertion in self.assertions):
            raise ValueError("optional assertions are not supported by the current executor")
        if any(assertion.observation_id for assertion in self.assertions):
            raise ValueError(
                "explicit observation_id mapping is not supported by the current executor"
            )
        return self


class TestPlan(StrictModel):
    schema_version: str = "1.0"
    plan_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    version: str
    oracle_provenance: str = Field(min_length=1)
    tests: tuple[TestScenario, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_ids_and_dependencies(self) -> "TestPlan":
        ids = [test.test_id for test in self.tests]
        if len(ids) != len(set(ids)):
            raise ValueError("test identifiers must be unique")
        assertion_ids = [
            assertion.assertion_id for test in self.tests for assertion in test.assertions
        ]
        if len(assertion_ids) != len(set(assertion_ids)):
            raise ValueError("assertion identifiers must be unique across the plan")
        valid = set(ids)
        graph = {test.test_id: test.depends_on for test in self.tests}
        for test_id, dependencies in graph.items():
            if len(dependencies) != len(set(dependencies)):
                raise ValueError(f"duplicate dependency in {test_id}")
            missing = set(dependencies) - valid
            if missing:
                raise ValueError(f"unknown dependencies in {test_id}: {sorted(missing)}")
            if test_id in dependencies:
                raise ValueError(f"test cannot depend on itself: {test_id}")
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str) -> None:
            if node in visiting:
                raise ValueError("test dependency cycle detected")
            if node in visited:
                return
            visiting.add(node)
            for dependency in graph[node]:
                visit(dependency)
            visiting.remove(node)
            visited.add(node)

        for node in ids:
            visit(node)
        if self.schema_version != "1.0":
            raise ValueError(f"unsupported Test IR schema version: {self.schema_version}")
        return self

    def topological_order(self) -> tuple[str, ...]:
        by_id = {test.test_id: test for test in self.tests}
        result: list[str] = []
        visited: set[str] = set()

        def visit(node: str) -> None:
            if node in visited:
                return
            for dependency in by_id[node].depends_on:
                visit(dependency)
            visited.add(node)
            result.append(node)

        for test in self.tests:
            visit(test.test_id)
        return tuple(result)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


MAX_TEST_PLAN_BYTES = 1_000_000


def load_test_plan(path: Path) -> TestPlan:
    if path.stat().st_size > MAX_TEST_PLAN_BYTES:
        raise ValueError(f"Test IR exceeds the {MAX_TEST_PLAN_BYTES} byte limit")
    return TestPlan.model_validate_json(path.read_bytes())
