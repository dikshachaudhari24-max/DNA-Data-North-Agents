"""Conservative classifier for explicitly structured testing operations."""

from typing import Any

from dna.requirements.models import RequirementCategory
from dna.testing.test_ir import ActionType, AssertionOperator


def classify_requirement(
    instructions: tuple[dict[str, Any], ...],
    assertions: tuple[dict[str, Any], ...],
    test_cases: tuple[dict[str, Any], ...] = (),
) -> RequirementCategory:
    """Classify only explicit action/property/operator metadata, never app-specific prose."""
    cases = test_cases or ({"instructions": instructions, "assertions": assertions},)
    all_steps = [step for case in cases for step in case.get("instructions", [])]
    all_assertions = [item for case in cases for item in case.get("assertions", [])]
    if not all_steps and not all_assertions:
        return RequirementCategory.UNRESOLVED
    if any(
        not isinstance(step, dict) or step.get("action") not in {item.value for item in ActionType}
        for step in all_steps
    ):
        return RequirementCategory.UNSUPPORTED
    if any(
        not isinstance(item, dict)
        or item.get("operator", "equals") not in {op.value for op in AssertionOperator}
        for item in all_assertions
    ):
        return RequirementCategory.UNSUPPORTED
    properties = {
        str(item.get("property", "text")) for item in all_assertions if isinstance(item, dict)
    }
    operators = {
        str(item.get("operator", "equals")) for item in all_assertions if isinstance(item, dict)
    }
    actions = {str(item.get("action", "")) for item in all_steps if isinstance(item, dict)}
    if operators & {"greater_than", "less_than", "range"}:
        return RequirementCategory.NUMERIC_COMPARISON
    if properties & {"visible", "enabled", "exists"}:
        return RequirementCategory.STATE_VERIFICATION
    if actions & {"set_text", "clear", "key_press", "select", "check", "uncheck"}:
        return RequirementCategory.INPUT_VALIDATION
    if any(action.startswith("read_") or action == "table_cell" for action in actions):
        return RequirementCategory.DATA_VERIFICATION
    if all_assertions:
        return RequirementCategory.OUTPUT_VERIFICATION
    if actions:
        return RequirementCategory.UI_INTERACTION
    return RequirementCategory.UNRESOLVED
