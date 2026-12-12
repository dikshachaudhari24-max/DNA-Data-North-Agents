import re
from dataclasses import dataclass
from pathlib import Path

from dna.core.exceptions import PathValidationError
from dna.project.models import ProjectInventory
from dna.security.path_guard import ensure_within
from dna.testing.models import LoadedSuite


@dataclass(frozen=True)
class SafeBuildOptions:
    qt_modules: tuple[str, ...]
    defines: tuple[str, ...]
    cxx_standard: int


def read_safe_build_options(
    project: Path, inventory: ProjectInventory, suite: LoadedSuite
) -> SafeBuildOptions:
    if len(inventory.files["pro"]) != 1:
        raise PathValidationError("Supported qmake projects must contain exactly one .pro file")
    pro_path = project / inventory.files["pro"][0]
    if pro_path.stat().st_size > 1_000_000:
        raise PathValidationError("qmake project file exceeds the supported size limit")
    qt_modules: set[str] = set()
    defines: set[str] = set()
    cxx_standard = suite.manifest.cxx_standard
    denied = re.compile(
        r"\b(include|load|eval|system)\s*\(|\b(LIBS|SUBDIRS|QMAKE_EXTRA_[A-Z_]+|"
        r"QMAKE_POST_LINK|PRE_TARGETDEPS|PKGCONFIG)\s*[+*]?=",
        re.IGNORECASE,
    )
    for raw_line in pro_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith(("contains(", "!contains(", "}")):
            continue
        if denied.search(line):
            raise PathValidationError(
                f"Unsupported qmake instruction in {pro_path.name}: {line[:120]}"
            )
        qt_match = re.match(r"QT\s*\+=\s*(.+)$", line)
        if qt_match:
            modules = qt_match.group(1).split()
            if not all(re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", module) for module in modules):
                raise PathValidationError("Unsupported dynamic Qt module declaration in .pro file")
            qt_modules.update(modules)
        define_match = re.match(r"DEFINES\s*\+=\s*(.+)$", line)
        if define_match:
            values = define_match.group(1).split()
            if not all(
                re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:=[A-Za-z0-9_./+-]+)?", item)
                for item in values
            ):
                raise PathValidationError(
                    "Unsupported or unsafe preprocessor definition in .pro file"
                )
            defines.update(values)
        standard_match = re.search(r"\bc\+\+(11|14|17|20)\b", line)
        if standard_match:
            cxx_standard = max(cxx_standard, int(standard_match.group(1)))
        if re.match(r"INCLUDEPATH\s*\+?=", line):
            include_values = line.split("=", 1)[1].split()
            if any(value.strip("\"'") not in {".", "$$PWD", "${PWD}"} for value in include_values):
                raise PathValidationError(
                    "External/custom INCLUDEPATH entries are outside the supported qmake subset"
                )
    return SafeBuildOptions(tuple(sorted(qt_modules)), tuple(sorted(defines)), cxx_standard)


def prepare_qmake_project(
    app_snapshot: Path,
    inventory: ProjectInventory,
    suite: LoadedSuite,
    workspace: Path,
    options: SafeBuildOptions | None = None,
) -> Path:
    generated = ensure_within(workspace / "generated", workspace)
    generated.mkdir(parents=True, exist_ok=True)
    app_root = ensure_within(app_snapshot, workspace)
    cpp_files = [
        relative
        for relative in inventory.files["cpp"]
        if relative not in inventory.entry_points and relative not in inventory.files["tests"]
    ]
    if not cpp_files:
        raise PathValidationError(
            "No non-entry-point application C++ sources are available for Qt Test"
        )
    app_cpp = [app_root / relative for relative in cpp_files]
    headers = [app_root / relative for relative in inventory.files["headers"]]
    runtime_cpp: list[Path] = []
    if suite.manifest.execution_mode == "test_ir_runtime":
        runtime_cpp = [app_root / "runtime_harness.cpp"]
        headers.append(app_root / "runtime_harness.h")
    forms = [app_root / relative for relative in inventory.files["ui"]]
    resources = [app_root / relative for relative in inventory.files["qrc"]]
    test_source = ensure_within(workspace / "generated" / suite.source_path.name, workspace)
    if not test_source.is_file():
        raise PathValidationError("Trusted test source was not copied into the run workspace")
    project_file = generated / "dna_qt_tests.pro"

    def entries(key: str, paths: list[Path]) -> list[str]:
        return [f'{key} += "{path.as_posix()}"' for path in paths]

    config = options or SafeBuildOptions((), (), suite.manifest.cxx_standard)
    modules = sorted({"core", "gui", "widgets", "testlib", *config.qt_modules})
    lines = [
        "QT += " + " ".join(modules),
        f"CONFIG += testcase console c++{config.cxx_standard}",
        "TEMPLATE = app",
        "TARGET = dna_qt_tests",
        f'DESTDIR = "{(workspace / "build").as_posix()}"',
        f'OBJECTS_DIR = "{(workspace / "build" / "obj").as_posix()}"',
        f'MOC_DIR = "{(workspace / "build" / "moc").as_posix()}"',
        f'UI_DIR = "{(workspace / "build" / "ui").as_posix()}"',
        f'RCC_DIR = "{(workspace / "build" / "rcc").as_posix()}"',
        f'INCLUDEPATH += "{app_root.as_posix()}"',
        *(f"DEFINES += {define}" for define in config.defines),
        *entries("SOURCES", [test_source, *runtime_cpp, *app_cpp]),
        *entries("HEADERS", headers),
        *entries("FORMS", forms),
        *entries("RESOURCES", resources),
    ]
    project_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return project_file
