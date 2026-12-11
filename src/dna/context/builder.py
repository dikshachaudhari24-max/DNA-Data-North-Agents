"""Build small, requirement-focused application context within the project root."""

import fnmatch
import re
from pathlib import Path
from typing import Any

from dna.context.sanitizer import sanitize_text
from dna.core.config import Settings
from dna.planning.action_catalog import action_catalog, supported_assertions
from dna.project.inspector import inspect_project
from dna.project.profiler import profile_inventory
from dna.project.ui_parser import parse_ui
from dna.security.path_guard import ensure_within

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_NEW_WIDGET = re.compile(
    r"\b(?P<variable>[A-Za-z_]\w*)\s*\(\s*new\s+"
    r"(?P<class>Q[A-Za-z0-9_]+)\s*\("
)
_DECL_WIDGET = re.compile(
    r"\b(?:auto|Q[A-Za-z0-9_]+\s*\*?)\s+(?P<variable>[A-Za-z_]\w*)\s*=\s*new\s+(?P<class>Q[A-Za-z0-9_]+)\s*\("
)
_OBJECT_NAME = re.compile(
    r"\b(?P<variable>[A-Za-z_]\w*)\s*->\s*setObjectName\s*\(\s*\"(?P<name>[^\"]+)\""
)


def build_context(
    project: Path, settings: Settings, query: str, module: str | None = None
) -> dict[str, Any]:
    inventory = inspect_project(project, settings.inspection_exclusions)
    profile = profile_inventory(inventory)
    root = Path(inventory.root)
    widget_rows: list[dict[str, str]] = []
    widget_objects: dict[str, str] = {}
    seen: set[tuple[str, str]] = set()
    for relative in inventory.files.get("ui", []):
        path = ensure_within(root / relative, root)
        for widget in parse_ui(path).widgets:
            identity = (widget.object_name, widget.class_name)
            if not widget.object_name or identity in seen:
                continue
            seen.add(identity)
            reference = f"W{len(widget_rows) + 1:03d}"
            widget_objects[reference] = widget.object_name
            widget_rows.append(
                {
                    "ref": reference,
                    "object_name": sanitize_text(widget.object_name),
                    "class": widget.class_name,
                    "text": sanitize_text(widget.text or "")[:120],
                    "parent": sanitize_text(widget.parent or ""),
                }
            )
    dynamic_names: dict[str, tuple[str, str]] = {}
    for relative in [*inventory.files.get("cpp", []), *inventory.files.get("headers", [])]:
        path = ensure_within(root / relative, root)
        if path.is_symlink() or any(
            fnmatch.fnmatch(path.name.lower(), rule.lower()) for rule in settings.context_exclusions
        ):
            continue
        if path.stat().st_size > settings.context_source_file_bytes:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        variables = {
            match.group("variable"): match.group("class")
            for pattern in (_NEW_WIDGET, _DECL_WIDGET)
            for match in pattern.finditer(text)
        }
        for match in _OBJECT_NAME.finditer(text):
            name = match.group("name")
            if name:
                dynamic_names[name] = (variables.get(match.group("variable"), "QWidget"), relative)
    existing_names = {row["object_name"] for row in widget_rows}
    for name, (class_name, relative) in sorted(dynamic_names.items()):
        if name in existing_names:
            continue
        reference = f"W{len(widget_rows) + 1:03d}"
        widget_objects[reference] = name
        widget_rows.append(
            {
                "ref": reference,
                "object_name": sanitize_text(name),
                "class": class_name,
                "text": "",
                "parent": "",
                "source": relative,
            }
        )
    tokens = {token.lower() for token in _TOKEN.findall(query)}
    if module:
        tokens.update(token.lower() for token in _TOKEN.findall(module))
    file_names = [*inventory.files.get("cpp", []), *inventory.files.get("headers", [])]
    source: list[dict[str, str]] = []
    used = 0
    for relative in file_names:
        path = ensure_within(root / relative, root)
        if path.is_symlink() or any(
            fnmatch.fnmatch(path.name.lower(), rule.lower()) for rule in settings.context_exclusions
        ):
            continue
        if (
            module
            and module.lower() not in relative.lower()
            and tokens
            and not _matches_file(path, tokens)
        ):
            continue
        try:
            if path.stat().st_size > settings.context_source_file_bytes:
                continue
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        lines = text.splitlines()
        if tokens:
            selected = [
                (index, line)
                for index, line in enumerate(lines)
                if any(token in line.lower() for token in tokens)
            ]
            if not selected:
                continue
            snippets: list[str] = []
            included: set[int] = set()
            for index, _ in selected[:12]:
                for line_index in range(max(0, index - 1), min(len(lines), index + 2)):
                    if line_index not in included:
                        snippets.append(f"{line_index + 1}: {lines[line_index]}")
                        included.add(line_index)
        else:
            snippets = [f"{index + 1}: {line}" for index, line in enumerate(lines[:20])]
        snippet = sanitize_text("\n".join(snippets))
        remaining = settings.context_max_bytes - used
        if remaining <= 0:
            break
        snippet = snippet[:remaining]
        source.append({"path": relative, "snippet": snippet})
        used += len(snippet.encode("utf-8"))
    return {
        "profile": {
            "classification": profile.classification,
            "frameworks": list(profile.framework_families),
            "build_systems": list(profile.build_systems),
            "modules": list(profile.modules),
            "warnings": list(profile.warnings),
        },
        "widgets": widget_rows,
        "widget_objects": widget_objects,
        "source_snippets": source,
        "actions": action_catalog(),
        "assertions": supported_assertions(),
        "context_bytes": used,
    }


def _matches_file(path: Path, tokens: set[str]) -> bool:
    if any(token in path.name.lower() for token in tokens):
        return True
    try:
        if path.stat().st_size > 48_000:
            return False
        content = path.read_text(encoding="utf-8-sig").lower()
    except (OSError, UnicodeError):
        return False
    return sum(token in content for token in tokens) >= 2
