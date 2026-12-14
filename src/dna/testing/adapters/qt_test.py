from pathlib import Path

from dna.build.manager import BuildManager
from dna.build.mingw_adapter import tool_environment
from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError, ProjectInspectionError
from dna.environment.detector import detect_environment
from dna.environment.models import QtToolchain
from dna.execution.command_runner import CommandRunner
from dna.project.models import ProjectInventory
from dna.results.qt_xml_parser import parse_qt_xml
from dna.security.path_guard import ensure_within
from dna.testing.interfaces import TestingAdapter
from dna.testing.models import BuildResult, LoadedSuite, ParsedQtRun, TestSuite


class QtTestAdapter(TestingAdapter):
    adapter_id = "qt_test"

    def __init__(self, settings: Settings, runner: CommandRunner | None = None) -> None:
        self.settings = settings
        self.runner = runner or CommandRunner(
            timeout=settings.test_timeout_seconds,
            max_output_bytes=settings.max_output_bytes,
        )
        self.build_manager = BuildManager(settings)
        self._toolchain_profile: QtToolchain | None = None

    def set_toolchain_profile(self, profile: QtToolchain | None) -> None:
        """Reuse one validated profile across a test run's build and execute stages."""
        self._toolchain_profile = profile
        self.build_manager.provide_toolchain_profile(profile)

    def validate_compatibility(self, inventory: ProjectInventory, suite: TestSuite) -> None:
        if suite.adapter != self.adapter_id or suite.framework != "QtWidgets":
            raise ProjectInspectionError("Qt Test adapter requires a QtWidgets-compatible suite")
        if suite.qt_major != 5:
            raise ProjectInspectionError(
                f"This adapter supports Qt 5 only; suite requests Qt {suite.qt_major}"
            )
        if inventory.classification != "Qt Widgets":
            raise ProjectInspectionError(
                f"Unsupported project classification: {inventory.classification}; "
                "qmake Qt Widgets is required"
            )
        if not inventory.build_systems or "qmake" not in inventory.build_systems:
            raise ProjectInspectionError("No qmake project file was found")
        if not inventory.files["headers"]:
            raise ProjectInspectionError(
                "Supported Qt Widgets projects require application header files"
            )
        if inventory.files["pri"]:
            raise ProjectInspectionError(
                "qmake .pri imports are outside the supported build subset"
            )

    def prepare(
        self, project: Path, inventory: ProjectInventory, suite: LoadedSuite, workspace: Path
    ) -> Path:
        raise ProjectInspectionError(
            "BLOCKED: source staging is disabled. Use a reviewed desktop session."
        )

    def build(self, project_file: Path, workspace: Path) -> BuildResult:
        result = self.build_manager.build(project_file, workspace)
        self._toolchain_profile = self.build_manager.last_profile
        return result

    def execute(
        self,
        executable: Path,
        workspace: Path,
        result_xml: Path,
        timeout: float,
        test_functions: tuple[str, ...] = (),
        extra_environment: dict[str, str] | None = None,
    ) -> tuple[int, str, str, float]:
        allowed = ensure_within(executable, workspace / "build")
        if not allowed.is_file() or allowed.suffix.lower() != ".exe":
            raise CommandExecutionError(
                f"Test executable is missing or outside this run: {executable}"
            )
        profile = self._toolchain_profile
        if profile is None:
            profile = detect_environment(self.settings).toolchain
        if (
            profile is None
            or profile.validation_status != "validated"
            or not profile.qmake_path
            or not profile.compiler_path
            or not profile.make_path
        ):
            detail = "; ".join(profile.diagnostics) if profile else "No toolchain profile"
            raise CommandExecutionError(f"Qt/MinGW runtime environment is unavailable: {detail}")
        env = tool_environment(
            Path(profile.qmake_path), Path(profile.compiler_path), Path(profile.make_path)
        )
        env.update(extra_environment or {})
        result_xml.parent.mkdir(parents=True, exist_ok=True)
        result_xml.unlink(missing_ok=True)
        runner = CommandRunner(timeout=timeout, max_output_bytes=self.settings.max_output_bytes)
        try:
            result = runner.run(
                str(allowed),
                [*test_functions, "-o", f"{result_xml},xml"],
                cwd=workspace / "results",
                env=env,
            )
        except CommandTimeoutError:
            raise
        return result.returncode, result.stdout, result.stderr, result.duration_seconds

    def parse(self, xml_path: Path, suite: TestSuite, stdout: str, stderr: str) -> ParsedQtRun:
        if xml_path.stat().st_size > self.settings.max_qt_xml_bytes:
            raise ProjectInspectionError(
                f"Qt Test XML exceeds configured limit: {self.settings.max_qt_xml_bytes} bytes"
            )
        return parse_qt_xml(xml_path, suite, stdout, stderr)
