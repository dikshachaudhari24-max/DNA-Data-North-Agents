from pydantic import BaseModel, ConfigDict


class CapabilitySet(BaseModel):
    """Explicit, machine-readable adapter capability declaration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    adapter_version: str = "1.0"
    adapter_id: str
    frameworks: tuple[str, ...]
    qt_versions: tuple[str, ...]
    operating_systems: tuple[str, ...]
    build_systems: tuple[str, ...]
    actions: tuple[str, ...]
    observations: tuple[str, ...]
    assertions: tuple[str, ...]
    requires_source: bool
    requires_runtime_gui: bool
    external_dependencies: tuple[str, ...] = ()
    status: str = "implemented"


QT_TEST_CAPABILITIES = CapabilitySet(
    adapter_id="qt_test",
    frameworks=("QtWidgets",),
    qt_versions=("5.x",),
    operating_systems=("Windows",),
    build_systems=("qmake",),
    actions=(
        "click",
        "double_click",
        "set_text",
        "clear_text",
        "key_press",
        "check",
        "uncheck",
        "select",
        "read_text",
        "read_property",
        "read_value",
        "is_visible",
        "is_enabled",
        "table_cell",
        "wait_for",
        "trusted_native_suite",
    ),
    observations=("qt_test_xml", "qinfo_message", "widget_property"),
    assertions=("equals", "not_equals", "contains", "range", "true", "false"),
    requires_source=True,
    requires_runtime_gui=True,
    status="operational",
)


def detect_capabilities(profile: object) -> tuple[str, ...]:
    """Return supported strategies without pretending unsupported ones work."""
    classification = getattr(profile, "classification", "")
    build_systems = set(getattr(profile, "build_systems", ()))
    if classification == "Qt Widgets" and "qmake" in build_systems:
        return ("qt_test",)
    return ()
