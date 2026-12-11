from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ProjectInventory:
    root: str
    classification: str
    files: dict[str, list[str]]
    build_systems: list[str]
    entry_points: list[str]
    warnings: list[str] = field(default_factory=list)
    inspected_directories: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WidgetInfo:
    object_name: str
    class_name: str
    text: str | None
    parent: str | None
    ui_file: str
    properties: dict[str, str] = field(default_factory=dict)


@dataclass
class UIInventory:
    widgets: list[WidgetInfo]
    connections: list[dict[str, str]]
