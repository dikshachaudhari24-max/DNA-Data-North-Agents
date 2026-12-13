from dna.project.models import UIInventory, WidgetInfo
from dna.testing.test_ir import WidgetSelector


class WidgetResolutionError(ValueError):
    """A selector is absent, ambiguous, or does not match the expected widget type."""


def resolve_static_widget(selector: WidgetSelector, inventory: UIInventory) -> WidgetInfo:
    """Resolve Designer metadata deterministically; runtime-only widgets need a live adapter."""
    matches = []
    for widget in inventory.widgets:
        if selector.object_name and widget.object_name != selector.object_name:
            continue
        if selector.widget_type and widget.class_name != selector.widget_type:
            continue
        if selector.parent_object_name and widget.parent != selector.parent_object_name:
            continue
        if any(widget.properties.get(key) != value for key, value in selector.properties.items()):
            continue
        matches.append(widget)
    if not matches:
        raise WidgetResolutionError("No statically declared widget matches the selector")
    if len(matches) != 1:
        raise WidgetResolutionError(f"Widget selector is ambiguous ({len(matches)} matches)")
    return matches[0]
