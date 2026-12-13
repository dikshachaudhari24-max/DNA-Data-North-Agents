from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class ToolInfo:
    name: str
    status: str
    path: str | None = None
    version: str | None = None
    required: bool = False
    detail: str | None = None
    found: bool = False
    launched: bool = False
    returncode: int | None = None
    duration_seconds: float | None = None
    windows_error_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    discovery_source: str | None = None


@dataclass
class QtToolchain:
    qt_version: str | None
    qt_installation_root: str | None
    qt_bin_directory: str | None
    qmake_path: str | None
    compiler_path: str | None
    compiler_version: str | None
    compiler_target: str | None
    make_path: str | None
    moc_path: str | None
    uic_path: str | None
    rcc_path: str | None
    build_system: str
    compiler_family: str | None
    qmake_xspec: str | None
    discovery_source: str | None
    validation_status: str
    compatibility: str
    diagnostics: list[str]


@dataclass
class SmokeTestResult:
    requested: bool
    status: str
    stage: str
    compilation_verified: bool = False
    runtime_verified: bool = False
    exit_code: int | None = None
    workspace: str | None = None
    diagnostics: list[str] | None = None
    commands: list[list[str]] | None = None
    stdout: str = ""
    stderr: str = ""


@dataclass
class EnvironmentReport:
    operating_system: str
    python_version: str
    tools: list[ToolInfo]
    toolchain: QtToolchain | None = None
    smoke_test: SmokeTestResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "operating_system": self.operating_system,
            "python_version": self.python_version,
            "tools": [asdict(tool) for tool in self.tools],
            "toolchain": asdict(self.toolchain) if self.toolchain else None,
            "smoke_test": asdict(self.smoke_test) if self.smoke_test else None,
        }
