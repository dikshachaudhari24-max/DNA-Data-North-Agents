import re
from pathlib import Path

from dna.core.exceptions import ProjectInspectionError
from dna.project.models import ProjectInventory

EXTENSIONS = {
    "cpp": {".cpp", ".cc", ".cxx"},
    "headers": {".h", ".hpp"},
    "ui": {".ui"},
    "pro": {".pro"},
    "pri": {".pri"},
    "cmake": {"CMakeLists.txt"},
    "qml": {".qml"},
    "qrc": {".qrc"},
}
DEFAULT_EXCLUDES = {
    ".git",
    ".venv",
    "venv",
    ".qtcreator",
    ".idea",
    ".vscode",
    "build",
    "debug",
    "release",
    "__pycache__",
    "dist",
}


def inspect_project(project: Path, exclusions: tuple[str, ...] | None = None) -> ProjectInventory:
    try:
        root = project.resolve(strict=True)
        if not root.is_dir():
            raise ProjectInspectionError(f"Project path is not a directory: {project}")
        found: dict[str, list[str]] = {key: [] for key in EXTENSIONS}
        tests: list[str] = []
        count = 0
        excluded = DEFAULT_EXCLUDES | set(exclusions or ())
        for current, dirs, files in __import__("os").walk(root, followlinks=False):
            base = Path(current)
            dirs[:] = [d for d in dirs if d not in excluded and not (base / d).is_symlink()]
            count += 1
            for filename in files:
                path = base / filename
                try:
                    if path.is_symlink():
                        continue
                    rel = path.relative_to(root).as_posix()
                except (OSError, ValueError):
                    continue
                for category, extensions in EXTENSIONS.items():
                    if filename in extensions or path.suffix.lower() in extensions:
                        found[category].append(rel)
                if filename.lower().startswith(("test", "tst_")):
                    tests.append(rel)
        for values in found.values():
            values.sort()
        build = (["qmake"] if found["pro"] else []) + (["cmake"] if found["cmake"] else [])
        has_widgets = bool(found["ui"]) or _declares_qt_widgets(root, found)
        has_qml = bool(found["qml"])
        classification = (
            "Mixed Qt project"
            if has_widgets and has_qml
            else "Qt Widgets"
            if has_widgets
            else "Qt Quick/QML"
            if has_qml
            else "Unknown or unsupported"
        )
        allfiles = found | {"tests": sorted(tests)}
        entries = [p for p in found["cpp"] if Path(p).name in {"main.cpp", "main.cc", "main.cxx"}]
        warnings = [] if build else ["No qmake or CMake project file was found"]
        return ProjectInventory(
            str(root), classification, allfiles, build, entries, warnings, count
        )
    except ProjectInspectionError:
        raise
    except OSError as exc:
        raise ProjectInspectionError(f"Unable to inspect project {project}: {exc}") from exc


def _declares_qt_widgets(root: Path, files: dict[str, list[str]]) -> bool:
    for relative in files["pro"]:
        try:
            if re.search(
                r"(?m)^\s*QT\s*\+?=\s*[^#\r\n]*\bwidgets\b",
                (root / relative).read_text(encoding="utf-8-sig"),
                re.I,
            ):
                return True
        except (OSError, UnicodeError):
            continue
    widget_include = re.compile(
        r"#\s*include\s*[<\"]Q(?:Application|Widget|MainWindow|Dialog)[>\"]"
    )
    for relative in files["cpp"] + files["headers"]:
        try:
            if widget_include.search((root / relative).read_text(encoding="utf-8-sig")):
                return True
        except (OSError, UnicodeError):
            continue
    return False
