import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from dna.core.exceptions import ProjectInspectionError
from dna.project.capabilities import detect_capabilities
from dna.project.inspector import inspect_project
from dna.project.models import ProjectInventory
from dna.security.integrity import fingerprint


class ApplicationProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = "1.0"
    application_id: str
    root: Path
    classification: str
    framework_families: tuple[str, ...]
    qt_version: str | None = None
    build_systems: tuple[str, ...]
    source_files: tuple[str, ...]
    headers: tuple[str, ...]
    ui_files: tuple[str, ...]
    qml_files: tuple[str, ...]
    resource_files: tuple[str, ...]
    external_dependencies: tuple[str, ...] = ()
    entry_points: tuple[str, ...]
    modules: tuple[str, ...] = ()
    initialization_requirements: tuple[str, ...] = ()
    entry_class: str | None = None
    entry_header: str | None = None
    supported_strategies: tuple[str, ...] = ()
    fingerprints: dict[str, str] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    confirmed_fields: tuple[str, ...] = ()
    inferred_fields: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_entry_override(self) -> "ApplicationProfile":
        if (self.entry_class is None) != (self.entry_header is None):
            raise ValueError("entry_class and entry_header must be specified together")
        return self


def _profile_override(root: Path, override: Path | None) -> dict[str, Any]:
    path = override or root / "dna-profile.json"
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectInspectionError(f"Invalid application profile override {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProjectInspectionError("Application profile override must be a JSON object")
    return value


def profile_project(project: Path, override_path: Path | None = None) -> ApplicationProfile:
    root = project.resolve(strict=True)
    inventory = inspect_project(root)
    return profile_inventory(inventory, _profile_override(root, override_path))


def profile_inventory(
    inventory: ProjectInventory, override: dict[str, Any] | None = None
) -> ApplicationProfile:
    root = Path(inventory.root).resolve(strict=True)
    overrides = override or {}
    if set(overrides) - {
        "application_id",
        "qt_version",
        "external_dependencies",
        "modules",
        "initialization_requirements",
        "entry_class",
        "entry_header",
    }:
        raise ProjectInspectionError("Profile override contains unsupported fields")
    entry_class = overrides.get("entry_class")
    entry_header = overrides.get("entry_header")
    inferred_entry = False
    if entry_class is None and entry_header is None:
        entry_class, entry_header = _infer_default_entry(root, inventory)
        inferred_entry = entry_class is not None
    if entry_class is not None and (
        not isinstance(entry_class, str) or not re.fullmatch(r"[A-Za-z_]\w*", entry_class)
    ):
        raise ProjectInspectionError("Profile entry_class must be a C++ identifier")
    if entry_header is not None and (
        not isinstance(entry_header, str)
        or Path(entry_header).is_absolute()
        or ".." in Path(entry_header).parts
    ):
        raise ProjectInspectionError("Profile entry_header must stay within the application root")
    for field_name in ("external_dependencies", "modules", "initialization_requirements"):
        value = overrides.get(field_name, ())
        if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
            raise ProjectInspectionError(f"Profile override {field_name} must be a list of strings")
    has_qml = bool(inventory.files["qml"])
    has_widgets = inventory.classification in {"Qt Widgets", "Mixed Qt project"}
    frameworks = tuple(
        name for condition, name in ((has_widgets, "QtWidgets"), (has_qml, "QtQuick")) if condition
    )
    modules = tuple(
        sorted(
            {Path(path).parts[0] for path in inventory.files["cpp"] if len(Path(path).parts) > 1}
        )
    )
    profile = ApplicationProfile(
        application_id=overrides.get("application_id", root.name),
        root=root,
        classification=inventory.classification,
        framework_families=frameworks,
        qt_version=overrides.get("qt_version"),
        build_systems=tuple(inventory.build_systems),
        source_files=tuple(inventory.files["cpp"]),
        headers=tuple(inventory.files["headers"]),
        ui_files=tuple(inventory.files["ui"]),
        qml_files=tuple(inventory.files["qml"]),
        resource_files=tuple(inventory.files["qrc"]),
        external_dependencies=tuple(overrides.get("external_dependencies", ())),
        entry_points=tuple(inventory.entry_points),
        modules=tuple(overrides.get("modules", modules)),
        initialization_requirements=tuple(overrides.get("initialization_requirements", ())),
        entry_class=entry_class,
        entry_header=entry_header,
        supported_strategies=detect_capabilities(inventory),
        fingerprints=fingerprint(root),
        warnings=tuple(inventory.warnings)
        + ("Qt version and external dependencies are not inferred from arbitrary C++ code",),
        confirmed_fields=("root", "files", "build_systems", "entry_points"),
        inferred_fields=(
            "classification",
            "framework_families",
            "modules",
            "supported_strategies",
            *(("entry_class", "entry_header") if inferred_entry else ()),
        ),
    )
    return profile


def _infer_default_entry(root: Path, inventory: ProjectInventory) -> tuple[str | None, str | None]:
    """Infer one default-constructible app widget from the main entry point."""
    headers = [root / relative for relative in inventory.files.get("headers", [])]
    header_classes: dict[str, str] = {}
    declaration = re.compile(r"\bclass\s+([A-Za-z_]\w*)\s*(?::|\{)")
    for header in headers:
        try:
            if header.stat().st_size > 1_000_000:
                continue
            for class_name in declaration.findall(header.read_text(encoding="utf-8-sig")):
                header_classes.setdefault(class_name, header.relative_to(root).as_posix())
        except (OSError, UnicodeError, ValueError):
            continue
    instance_declaration = re.compile(
        r"(?m)^\s*([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*(?:;|\{\s*\}|\(\s*\))"
    )
    candidates: set[str] = set()
    for relative in inventory.entry_points:
        entry = root / relative
        try:
            if entry.stat().st_size > 1_000_000:
                continue
            source = entry.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        for class_name, instance_name in instance_declaration.findall(source):
            if class_name not in header_classes:
                continue
            if not re.search(rf"\b{re.escape(instance_name)}\s*\.\s*show\s*\(", source):
                continue
            candidates.add(class_name)
    if len(candidates) != 1:
        return None, None
    class_name = candidates.pop()
    return class_name, header_classes[class_name]
