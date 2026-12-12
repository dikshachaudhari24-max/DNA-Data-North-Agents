from pathlib import Path

from dna.build.diagnostics import classify_build_failure
from dna.build.mingw_adapter import tool_environment
from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.environment.detector import detect_environment
from dna.environment.models import QtToolchain
from dna.execution.command_runner import CommandRunner
from dna.security.path_guard import ensure_within
from dna.testing.models import BuildResult, BuildStatus


class BuildManager:
    def __init__(self, settings: Settings, runner: CommandRunner | None = None) -> None:
        self.settings = settings
        self.runner = runner or CommandRunner(
            timeout=settings.build_timeout_seconds,
            max_output_bytes=settings.max_output_bytes,
        )
        self._provided_profile: QtToolchain | None = None
        self.last_profile: QtToolchain | None = None

    def provide_toolchain_profile(self, profile: QtToolchain | None) -> None:
        self._provided_profile = profile

    def build(self, project_file: Path, workspace: Path) -> BuildResult:
        workspace = workspace.resolve(strict=True)
        project_file = ensure_within(project_file, workspace / "generated")
        if not project_file.is_file() or project_file.suffix.lower() != ".pro":
            raise ValueError("Build Manager accepts only an existing generated qmake .pro file")
        build_dir = ensure_within(workspace / "build", workspace)
        build_dir.mkdir(parents=True, exist_ok=True)
        logs_dir = ensure_within(workspace / "logs", workspace)
        logs_dir.mkdir(parents=True, exist_ok=True)
        qmake_log = ensure_within(logs_dir / "qmake.log", workspace)
        build_log = ensure_within(logs_dir / "build.log", workspace)
        profile = self._provided_profile
        self._provided_profile = None
        if profile is None:
            profile = detect_environment(self.settings).toolchain
        self.last_profile = profile
        if profile is None or profile.validation_status != "validated":
            details = (
                "; ".join(profile.diagnostics) if profile else "No validated Qt toolchain profile"
            )
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="toolchain_validation",
                working_directory=build_dir,
                diagnostic_classification="incompatible_toolchain",
                stderr=f"Qt/MinGW toolchain is not validated: {details}",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        if not profile.qmake_path or not profile.compiler_path or not profile.make_path:
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="toolchain_validation",
                working_directory=build_dir,
                diagnostic_classification="missing_build_tool",
                stderr="Validated toolchain profile is missing a required executable path",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        qmake_path = Path(profile.qmake_path)
        compiler_path = Path(profile.compiler_path)
        make_path = Path(profile.make_path)
        env = tool_environment(qmake_path, compiler_path, make_path)
        commands: list[tuple[str, ...]] = []
        commands.append((str(qmake_path), str(project_file), "-o", "Makefile"))
        try:
            configured = self.runner.run(
                str(qmake_path), [str(project_file), "-o", "Makefile"], cwd=build_dir, env=env
            )
        except CommandTimeoutError as exc:
            qmake_log.write_text(exc.stdout + exc.stderr or str(exc), encoding="utf-8")
            return BuildResult(
                status=BuildStatus.FAILED,
                stage="qmake",
                commands=tuple(commands),
                working_directory=build_dir,
                stderr=str(exc),
                diagnostic_classification="build_timeout",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        except CommandExecutionError as exc:
            qmake_log.write_text(str(exc), encoding="utf-8")
            return BuildResult(
                status=BuildStatus.FAILED,
                stage="qmake",
                commands=tuple(commands),
                working_directory=build_dir,
                stderr=str(exc),
                diagnostic_classification="qmake_configuration_failure",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        qmake_log.write_text(configured.stdout + configured.stderr, encoding="utf-8")
        if configured.returncode or not (build_dir / "Makefile").is_file():
            return BuildResult(
                status=BuildStatus.FAILED,
                stage="qmake",
                commands=tuple(commands),
                working_directory=build_dir,
                exit_code=configured.returncode,
                stdout=configured.stdout,
                stderr=configured.stderr,
                duration_seconds=configured.duration_seconds,
                diagnostic_classification=classify_build_failure(
                    configured.stdout + configured.stderr, stage="qmake"
                ),
                qmake_log=qmake_log,
                build_log=build_log,
            )
        executable = build_dir / "dna_qt_tests.exe"
        executable.unlink(missing_ok=True)
        commands.append((str(make_path), "-f", "Makefile", "-j1"))
        try:
            compiled = self.runner.run(
                str(make_path), ["-f", "Makefile", "-j1"], cwd=build_dir, env=env
            )
        except CommandTimeoutError as exc:
            build_log.write_text(exc.stdout + exc.stderr or str(exc), encoding="utf-8")
            return BuildResult(
                status=BuildStatus.FAILED,
                stage="compile",
                commands=tuple(commands),
                working_directory=build_dir,
                stderr=str(exc),
                diagnostic_classification="build_timeout",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        except CommandExecutionError as exc:
            build_log.write_text(str(exc), encoding="utf-8")
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="compile",
                commands=tuple(commands),
                working_directory=build_dir,
                stderr=str(exc),
                diagnostic_classification="missing_make_executable",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        build_log.write_text(compiled.stdout + compiled.stderr, encoding="utf-8")
        if compiled.returncode or not executable.is_file():
            return BuildResult(
                status=BuildStatus.FAILED,
                stage="compile",
                commands=tuple(commands),
                working_directory=build_dir,
                exit_code=compiled.returncode,
                stdout=compiled.stdout,
                stderr=compiled.stderr,
                duration_seconds=compiled.duration_seconds,
                diagnostic_classification=classify_build_failure(
                    compiled.stdout + compiled.stderr, stage="compile"
                ),
                qmake_log=qmake_log,
                build_log=build_log,
            )
        return BuildResult(
            status=BuildStatus.SUCCESS,
            stage="complete",
            commands=tuple(commands),
            working_directory=build_dir,
            exit_code=0,
            stdout=compiled.stdout,
            stderr=compiled.stderr,
            duration_seconds=configured.duration_seconds + compiled.duration_seconds,
            executable=executable,
            diagnostic_classification=None,
            qmake_log=qmake_log,
            build_log=build_log,
        )
