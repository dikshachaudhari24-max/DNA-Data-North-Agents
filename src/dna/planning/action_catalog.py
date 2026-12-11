"""Public action descriptions derived from the Phase 2 Test IR registry."""

from typing import Any

from dna.project.capabilities import QT_TEST_CAPABILITIES
from dna.testing.test_ir import ActionType, AssertionOperator

_PARAMETERS: dict[str, dict[str, str]] = {
    "set_text": {"value": "string"},
    "select": {"value": "string"},
    "key_press": {"value": "Qt key name"},
    "read_property": {"property": "string"},
    "read_text": {"property": "string (optional)"},
    "read_value": {"property": "string (optional)"},
    "table_cell": {"row": "non-negative integer", "column": "non-negative integer"},
    "wait_for": {"state": "visible|enabled (optional)"},
}
_WIDGETS: dict[str, tuple[str, ...]] = {
    "click": ("QAbstractButton",),
    "double_click": ("QAbstractButton",),
    "set_text": ("QLineEdit", "QTextEdit", "QPlainTextEdit"),
    "clear": ("QLineEdit", "QTextEdit", "QPlainTextEdit"),
    "check": ("QCheckBox", "QRadioButton"),
    "uncheck": ("QCheckBox", "QRadioButton"),
    "select": ("QComboBox",),
    "table_cell": ("QTableWidget",),
}


def action_catalog() -> list[dict[str, Any]]:
    """Describe runtime capabilities without implementing a second dispatcher."""
    actions = [item.value for item in ActionType]
    declared = set(QT_TEST_CAPABILITIES.actions) | {"clear"}
    return [
        {
            "action_id": name,
            "parameters": _PARAMETERS.get(name, {}),
            "supported_widget_types": list(_WIDGETS.get(name, ("QWidget or compatible subclass",))),
            "observations": ["text", "value", "visible", "enabled", "exists"],
            "runtime_registered": name in declared,
        }
        for name in actions
    ]


def supported_assertions() -> list[str]:
    return [item.value for item in AssertionOperator]
