import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from dna.build.manager import BuildManager
from dna.build.mingw_adapter import tool_environment
from dna.build.qmake_adapter import prepare_qmake_project, read_safe_build_options
from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError, ProjectInspectionError
from dna.environment.detector import detect_environment
from dna.environment.models import QtToolchain
from dna.execution.command_runner import CommandRunner
from dna.project.models import ProjectInventory
from dna.results.qt_xml_parser import parse_qt_xml
from dna.security.integrity import fingerprint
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
        source_baseline = fingerprint(project)
        snapshot = ensure_within(workspace / "application_snapshot", workspace)
        snapshot.mkdir(parents=True, exist_ok=True)
        selected = [
            *[
                source
                for source in inventory.files["cpp"]
                if source not in inventory.entry_points and source not in inventory.files["tests"]
            ],
            *inventory.files["headers"],
            *inventory.files["ui"],
            *inventory.files["qrc"],
        ]
        if not selected:
            raise ProjectInspectionError("No supported application sources were selected")
        for relative in selected:
            source = ensure_within(project / relative, project)
            if not source.is_file() or source.is_symlink():
                raise ProjectInspectionError(
                    f"Missing, linked, or unsupported application file: {relative}"
                )
            destination = ensure_within(snapshot / relative, workspace)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            if source.read_bytes() != destination.read_bytes():
                raise ProjectInspectionError(
                    f"Application snapshot copy did not verify: {relative}"
                )
        for resource in inventory.files["qrc"]:
            qrc = ET.parse(ensure_within(project / resource, project)).getroot()
            for file_node in qrc.iter("file"):
                relative = (Path(resource).parent / (file_node.text or "")).as_posix()
                source = ensure_within(project / relative, project)
                if not source.is_file() or source.is_symlink():
                    raise ProjectInspectionError(f"Qt resource is missing or linked: {relative}")
                destination = ensure_within(snapshot / relative, workspace)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                if source.read_bytes() != destination.read_bytes():
                    raise ProjectInspectionError(
                        f"Qt resource snapshot copy did not verify: {relative}"
                    )
        target_test_source = ensure_within(
            workspace / "generated" / suite.source_path.name, workspace
        )
        target_test_source.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(suite.source_path, target_test_source)
        if target_test_source.read_bytes() != suite.source_path.read_bytes():
            raise ProjectInspectionError("Trusted test source copy failed its integrity check")
        suite_manifest_copy = workspace / "generated" / "suite.json"
        shutil.copy2(suite.root / "suite.json", suite_manifest_copy)
        if suite_manifest_copy.read_bytes() != (suite.root / "suite.json").read_bytes():
            raise ProjectInspectionError("Trusted suite manifest copy failed its integrity check")
        if suite.manifest.execution_mode == "test_ir_runtime":
            runtime_root = Path(__file__).parents[2] / "native"
            for name in ("runtime_harness.cpp", "runtime_harness.h"):
                shutil.copy2(runtime_root / name, snapshot / name)
            plan_source = suite.root / "plan.json"
            if not plan_source.is_file():
                raise ProjectInspectionError("Runtime Test IR plan is missing from the workspace")
            shutil.copy2(plan_source, workspace / "generated" / "dna_test_plan.json")
        if source_baseline != fingerprint(project):
            raise ProjectInspectionError("Project source changed during snapshot preparation")
        options = read_safe_build_options(project, inventory, suite)
        return prepare_qmake_project(snapshot, inventory, suite, workspace, options)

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
