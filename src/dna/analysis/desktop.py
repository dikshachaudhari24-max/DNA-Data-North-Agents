"""Bounded, transient desktop project inspection. Never serialize source text."""

import hashlib
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path
from typing import Any

from dna.analysis.analyzer import resource_hints

BATCH = 32
MAX_FILES = 20000
MAX_BYTES = 128 * 1024**2
MAX_FILE = 2 * 1024**2
EXCLUDED = {
    "build",
    "debug",
    "release",
    "out",
    "dist",
    "target",
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".qtcreator",
    ".cache",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "cmakefiles",
    ".cmake",
    ".qtc_clangd",
    ".qmake.stash",
    ".ssh",
    ".aws",
    ".mypy_cache",
    ".pytest_cache",
    "generated",
}
SOURCE = {
    ".cpp",
    ".cc",
    ".cxx",
    ".c",
    ".h",
    ".hpp",
    ".hxx",
    ".hh",
    ".ui",
    ".qml",
    ".qrc",
    ".pro",
    ".pri",
    ".cmake",
    ".js",
    ".mjs",
    ".qbs",
}
BINARY = {
    ".exe",
    ".dll",
    ".obj",
    ".o",
    ".a",
    ".so",
    ".lib",
    ".pdb",
    ".pyc",
    ".class",
    ".jpg",
    ".png",
    ".ico",
    ".svg",
    ".zip",
    ".pdf",
    ".qm",
    ".bin",
}
SENSITIVE = re.compile(
    r"password|secret|credential|private[_-]?key|token|api[_-]?key|^\.env|\.pem$|\.key$|\.pfx$",
    re.I,
)
CPP_WIDGET = re.compile(
    r"\b(Q(?:Application|MainWindow|Dialog|Widget|[A-Za-z]*Button|Label|[A-Za-z]*Edit|[A-Za-z]*Box|[A-Za-z]*View|Slider|TabWidget))\b"
)
QUICK = re.compile(
    r"\b(?:QQmlApplicationEngine|QQuickView|QQuickWindow|QQuickItem|QtQuick|QQuickWidget)\b"
)
IDENT = r"[A-Za-z_][A-Za-z_0-9]{0,100}"
VERSION = re.compile(r"\bQt([0-9]+)(?:\b|::|Core|Widgets|Quick|Gui)", re.I)


@dataclass
class Inventory:
    hashes: dict[str, str] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)
    reasons: Counter[str] = field(default_factory=Counter)
    complete: bool = True

    def reject(self, category: str, reason: str) -> None:
        self.counts[category] += 1
        self.reasons[reason] += 1

    def digest(self) -> str:
        digest = hashlib.sha256()
        for name, value in sorted(self.hashes.items()):
            digest.update(name.encode("utf-8") + b"\0" + value.encode("ascii"))
        return digest.hexdigest()


def inventory(root: Path) -> Inventory:
    root = root.resolve(strict=True)
    result = Inventory()
    pending = [root]
    visited = total = 0
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    visited += 1
                    if visited > MAX_FILES:
                        result.complete = False
                        result.reasons["entry limit reached, remaining tree uncounted"] += 1
                        return result
                    path = Path(entry.path)
                    name = entry.name.lower()
                    try:
                        if entry.is_symlink() or path.is_junction():
                            result.reject("skipped", "link or junction")
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if (
                                name in EXCLUDED
                                or name.startswith(("build-", "cmake-build-", "build_"))
                                or SENSITIVE.search(name)
                                or (path / "pyvenv.cfg").is_file()
                                or (path / "CMakeCache.txt").is_file()
                            ):
                                result.reject(
                                    "pruned", "excluded directories (contents not enumerated)"
                                )
                            else:
                                pending.append(path)
                            continue
                        suffix = path.suffix.lower()
                        if (
                            SENSITIVE.search(name)
                            or name in EXCLUDED
                            or suffix in BINARY
                            or (
                                name.startswith(("moc_", "qrc_", "mocs_compilation"))
                                and suffix == ".cpp"
                            )
                            or (name.startswith("ui_") and suffix == ".h")
                            or name.endswith((".autosave", ".user", ".moc", ".log"))
                            or not entry.is_file(follow_symlinks=False)
                        ):
                            result.reject("skipped", "sensitive, generated, binary or nonregular")
                            continue
                        if suffix not in SOURCE and name not in {"cmakelists.txt", "qmldir"}:
                            result.reject("unsupported", "unsupported file format")
                            continue
                        size = entry.stat(follow_symlinks=False).st_size
                        if size > MAX_FILE or total + size > MAX_BYTES:
                            result.complete = False
                            result.reject("skipped", "file or analysis size limit")
                            continue
                        total += size
                        data = _read(root, path)
                        result.hashes[path.relative_to(root).as_posix()] = hashlib.sha256(
                            data
                        ).hexdigest()
                    except OSError:
                        result.reject("unreadable", "file inaccessible")
                        result.complete = False
        except OSError:
            result.reject("unreadable", "directory inaccessible")
            result.complete = False
    return result


def _read(root: Path, path: Path) -> bytes:
    if path.resolve(strict=True) != path or not path.is_relative_to(root):
        raise OSError("Linked path")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise OSError("File exceeded limit")
    return data


def digest(root: Path) -> str:
    files = inventory(root)
    if not files.complete or not files.hashes:
        raise ValueError("Incomplete project fingerprint")
    return files.digest()


@dataclass
class Findings:
    facts: dict[str, set[str]] = field(default_factory=dict)
    evidence: list[dict[str, str]] = field(default_factory=list)
    resources: set[str] = field(default_factory=set)
    targets: dict[str, str] = field(default_factory=dict)
    control_inventory: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    widgets: bool = False
    quick: bool = False

    def add(self, kind: str, value: str, path: str) -> None:
        bucket = self.facts.setdefault(kind, set())
        if len(bucket) >= 128 or value in bucket:
            return
        bucket.add(value)
        if len(bucket) <= 8:
            self.evidence.append({"kind": kind, "value": value, "file": path})

    def control(self, name: str, kind: str, path: str) -> None:
        if not re.fullmatch(IDENT, name) or SENSITIVE.search(name):
            return
        if len(self.targets) >= 256 and name not in self.targets:
            self.truncated = True
            return
        self.targets[name] = "ambiguous" if name in self.targets else kind
        self.add("targets", name, path)

    def inspect(self, path: str, data: bytes) -> None:
        if b"\0" in data:
            raise ValueError("binary data")
        text = data.decode("utf-8-sig")
        suffix = Path(path).suffix.lower()
        name = Path(path).name.lower()
        if suffix in {".ui", ".qrc"}:
            if "<!DOCTYPE" in text or "<!ENTITY" in text:
                raise ValueError("unsupported XML declaration")
            xml = ET.fromstring(text)
            if suffix == ".ui":
                if xml.tag != "ui":
                    raise ValueError("invalid UI form")
                self.widgets = True
                self.add("screens", Path(path).stem, path)

                def property_text(widget: ET.Element, *names: str) -> str | None:
                    for prop in widget.findall("property"):
                        if prop.get("name") in names:
                            value = next(iter(prop), None)
                            if value is not None and value.text is not None:
                                return value.text
                    return None

                def walk(widget: ET.Element, ancestors: list[str], window: str) -> None:
                    kind = widget.get("class", "")
                    name = widget.get("name")
                    valid_name = name if name and re.fullmatch(IDENT, name) else None
                    chain = [*ancestors, valid_name] if valid_name else ancestors
                    owner = (
                        valid_name
                        if kind in {"QMainWindow", "QDialog", "QWidget"} and not ancestors
                        else window
                    ) or window
                    if re.fullmatch(IDENT, kind):
                        self.add("controls", kind, path)
                        if valid_name:
                            self.control(valid_name, kind, path)
                        if len(self.control_inventory) < 1024:
                            self.control_inventory.append(
                                {
                                    "object_name": valid_name,
                                    "qt_class": kind,
                                    "declared_text": property_text(widget, "text", "title"),
                                    "accessible_name": property_text(widget, "accessibleName"),
                                    "placeholder_text": property_text(widget, "placeholderText"),
                                    "parent": ancestors[-1] if ancestors else None,
                                    "hierarchy": chain,
                                    "owning_window": owner or None,
                                    "source_file": path,
                                    "evidence_type": "static_ui",
                                }
                            )
                    for child in widget.findall("widget"):
                        walk(child, chain, owner)
                    for layout in widget.findall("layout"):
                        for child in layout.findall("item/widget"):
                            walk(child, chain, owner)
                        for child_layout in layout.findall("item/layout"):
                            walk_layout(child_layout, chain, owner)

                def walk_layout(layout: ET.Element, ancestors: list[str], window: str) -> None:
                    for child in layout.findall("item/widget"):
                        walk(child, ancestors, window)
                    for child in layout.findall("item/layout"):
                        walk_layout(child, ancestors, window)

                root_widget = xml.find("widget")
                if root_widget is not None:
                    walk(root_widget, [], "")
                if xml.find(".//connection") is not None:
                    self.add("behavior", "Designer signal connections", path)
            else:
                self.add("assets", f"{sum(1 for _ in xml.iter('file'))} resource references", path)
            return
        build = suffix in {".pro", ".pri", ".cmake", ".qbs"} or name == "cmakelists.txt"
        if suffix == ".pro":
            self.add("build_systems", "qmake", path)
        if name == "cmakelists.txt":
            self.add("build_systems", "CMake", path)
        if suffix == ".qbs":
            self.add("build_systems", "Qbs", path)
        if suffix == ".qml":
            self.add("screens", Path(path).stem, path)
            for declaration in re.finditer(r"\b([A-Z]\w{0,80})\s*\{([^{}]{0,3000})", text):
                names = re.findall(
                    r'\b(?:objectName|Accessible\.id)\s*:\s*"(' + IDENT + r')"', declaration[2]
                )
                for name in set(names):
                    self.control(name, declaration[1], path)
        section = ""
        for line in text.splitlines():
            if len(line) > 8192:
                self.truncated = True
                continue
            line = line.strip()
            if build:
                line = line.split("#", 1)[0]
                if re.search(
                    r"\b(?:add_custom_command|add_custom_target|execute_process|file\s*\(|system\s*\(|QMAKE_(?:PRE|POST)_LINK|QMAKE_EXTRA_COMPILERS)",
                    line,
                    re.I,
                ):
                    self.add("build_risks", "Possible file-writing or custom command", path)
                for major in VERSION.findall(line):
                    self.add("qt_majors", major, path)
                for dep in re.findall(
                    r"(?:Qt[56]?::|find_package\s*\(\s*)(" + IDENT + ")", line, re.I
                ):
                    self.add("dependencies", dep, path)
                if re.match(r"QT\s*[+]?=", line):
                    for mod in re.findall(IDENT, line.split("=", 1)[1]):
                        self.add("dependencies", mod, path)
                if re.search(r"\b(?:widgets|Qt[56]?::Widgets)\b", line, re.I):
                    self.widgets = True
                if re.search(r"\b(?:quick|quickcontrols2|Qt[56]?::Quick)\b", line, re.I):
                    self.quick = True
                if re.search(r"\btestcase\b", line):
                    self.add("uncertainty", "Test target configuration present", path)
                continue
            if not line or line.startswith(("//", "/*", "*")):
                continue
            line = line.split("//", 1)[0]
            if re.search(r"\b(?:signals|Q_SIGNALS)\s*:", line):
                section = "signals"
            elif re.search(r"\b(?:slots|Q_SLOTS)\s*:", line):
                section = "slots"
            elif re.match(r"(?:public|private|protected)\s*:|^};", line):
                section = ""
            if section:
                for symbol in re.findall(r"\bvoid\s+(" + IDENT + r")\s*\(", line):
                    self.add(section, symbol, path)
            if re.search(r"\b(?:emit|Q_EMIT)\s+", line):
                self.add("behavior", "Signal emission", path)
            self.resources.update(resource_hints(line))
            if QUICK.search(line):
                self.quick = True
            if suffix == ".qml":
                match = re.match(r"import\s+([\w.]+)", line)
                if match:
                    self.add("dependencies", match[1][:100], path)
                for control in re.findall(r"\b([A-Z]\w{0,80})\s*\{", line):
                    self.add("controls", control, path)
                if re.search(r"\bon[A-Z]\w*\s*:", line):
                    self.add("behavior", "QML event handler", path)
                if "Accessible." in line:
                    self.add("behavior", "QML accessibility metadata", path)
                continue
            if re.search(r"\b(?:int|auto)\s+main\s*\(", line):
                self.add("entry_points", Path(path).name, path)
            for cls in re.findall(r"\b(?:class|struct)\s+(" + IDENT + r")\s*[:{]", line):
                self.add("classes", cls, path)
            for widget in CPP_WIDGET.findall(line):
                if widget != "QApplication" and not widget.startswith("QQuick"):
                    self.widgets = True
                    self.add("controls", widget, path)
            if re.search(r"\b(?:QObject::)?connect\s*\(", line):
                self.add("behavior", "Signal connection", path)
            if re.search(r"\bon_\w+_(?:clicked|triggered|changed)\s*\(", line):
                self.add("behavior", "Auto-connect slot", path)
            if re.search(r"\b(?:setText|setValue|setCurrentIndex|setVisible)\s*\(", line):
                self.add("behavior", "UI state update", path)
            if re.search(r"\bQTEST_\w*MAIN\s*\(", line):
                self.add("uncertainty", "Qt Test entry point present", path)


def inspect_project(project: Path) -> dict[str, Any]:
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Project directory required")
    files = inventory(root)
    before = files.digest()
    facts = Findings()
    for batch in batched(sorted(files.hashes), BATCH):
        for name in batch:
            try:
                data = _read(root, root / name)
                if hashlib.sha256(data).hexdigest() != files.hashes[name]:
                    raise ValueError("Project changed during inspection. Reconnect and review.")
                facts.inspect(name, data)
                files.counts["analyzed"] += 1
            except (UnicodeError, ET.ParseError, OSError):
                files.complete = False
                files.reject("unreadable", "unreadable UTF-8, XML or file")
            except ValueError as exc:
                if "Project changed" in str(exc):
                    raise
                files.reject("unsupported", "unsupported contents")
                files.complete = False
    final = inventory(root)
    if before != final.digest():
        raise ValueError("Project changed during inspection. Reconnect and review.")
    detected = {kind: sorted(values) for kind, values in facts.facts.items()}
    family = (
        "Mixed"
        if facts.quick and facts.widgets
        else "Qt Quick"
        if facts.quick
        else "Qt Widgets"
        if facts.widgets
        else "Unknown"
    )
    controls = set(detected.get("controls", []))
    if controls.intersection(
        {"QLineEdit", "QTextEdit", "QPlainTextEdit", "TextField", "TextEdit", "TextArea"}
    ):
        purpose = "Desktop interface for entering or editing text"
    elif controls.intersection({"Button", "QPushButton", "ToolButton", "QToolButton"}):
        purpose = "Interactive interface with user-triggered actions"
    elif controls or detected.get("screens"):
        purpose = "Desktop interface"
    else:
        purpose = "Application purpose unknown"
    return {
        **detected,
        "classification": family,
        "selectors": facts.targets,
        "control_inventory": facts.control_inventory,
        "confidence": "Static indicators only"
        if family in {"Qt Quick", "Qt Widgets"}
        else "Insufficient or conflicting evidence",
        "flow_hints": (
            ["User interaction may update visible state"]
            if "UI state update" in detected.get("behavior", [])
            and {
                "Signal connection",
                "Auto-connect slot",
                "Designer signal connections",
            }.intersection(detected.get("behavior", []))
            else []
        ),
        "source_fingerprint": before,
        "complete": files.complete
        and final.complete
        and bool(files.hashes)
        and not facts.truncated,
        "counts": {
            kind: files.counts[kind]
            for kind in ["analyzed", "skipped", "unsupported", "unreadable", "pruned"]
        },
        "reasons": dict(files.reasons),
        "resource_hints": sorted(facts.resources),
        "evidence": facts.evidence,
        "purpose": purpose,
        "uncertainty": [
            *detected.get("uncertainty", []),
            *(
                ["Control or line length limit reached. Inspection is partial."]
                if facts.truncated
                else []
            ),
            "Business purpose, active build branches and runtime controls are unverified.",
        ],
    }
