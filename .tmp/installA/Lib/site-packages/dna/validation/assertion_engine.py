from dataclasses import dataclass
from typing import Any

from dna.testing.test_ir import AssertionOperator, AssertionSpec


@dataclass(frozen=True)
class AssertionOutcome:
    assertion_id: str
    passed: bool
    expected: Any
    actual: Any
    diagnostic: str | None = None


def evaluate_assertion(spec: AssertionSpec, actual: Any) -> AssertionOutcome:
    """Evaluate without coercing string/number types or loosening the oracle."""
    expected = spec.expected
    op = spec.operator
    try:
        if op == AssertionOperator.EQUALS:
            if spec.tolerance is not None:
                passed = (
                    _number(actual)
                    and _number(expected)
                    and abs(actual - expected) <= spec.tolerance
                )
            else:
                passed = type(actual) is type(expected) and actual == expected
        elif op == AssertionOperator.NOT_EQUALS:
            passed = type(actual) is type(expected) and actual != expected
        elif op == AssertionOperator.TRUE:
            passed = actual is True
        elif op == AssertionOperator.FALSE:
            passed = actual is False
        elif op == AssertionOperator.GREATER_THAN:
            passed = _number(actual) and _number(expected) and actual > expected
        elif op == AssertionOperator.LESS_THAN:
            passed = _number(actual) and _number(expected) and actual < expected
        elif op == AssertionOperator.RANGE:
            bounds = expected
            passed = (
                isinstance(bounds, (list, tuple))
                and len(bounds) == 2
                and _number(actual)
                and _number(bounds[0])
                and _number(bounds[1])
                and bounds[0] <= actual <= bounds[1]
            )
        elif op == AssertionOperator.CONTAINS:
            passed = type(actual) is type(expected) and expected in actual
        else:
            passed = False
    except (TypeError, ValueError):
        passed = False
    return AssertionOutcome(
        spec.assertion_id,
        bool(passed),
        expected,
        actual,
        None if passed else f"{op.value} assertion did not match the observed value",
    )


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
