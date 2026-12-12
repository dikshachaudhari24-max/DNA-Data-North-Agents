import re
from pathlib import Path

from dna.build.diagnostics import classify_build_failure
from dna.build.mingw_adapter import tool_environment
from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.environment.detector import detect_environment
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
        report = detect_environment(self.settings)
        by_name = {tool.name: tool for tool in report.tools}
        qmake = by_name["qmake (Qt framework version)"]
        compiler = by_name["g++"]
        make = by_name["mingw32-make"]
        missing = [tool.name for tool in (qmake, compiler, make) if tool.status != "installed" or not tool.path]
        if missing:
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="preflight",
                working_directory=build_dir,
                diagnostic_classification="missing_build_tool",
                stderr=f"Required Qt/MinGW tool unavailable: {', '.join(missing)}",
                qmake_log=qmake_log,
                build_log=build_log,
            )
        assert qmake.path and compiler.path and make.path
        qmake_path, compiler_path, make_path = Path(qmake.path), Path(compiler.path), Path(make.path)
        env = tool_environment(qmake_path, compiler_path, make_path)
        commands: list[tuple[str, ...]] = []
        try:
            spec = self.runner.run(str(qmake_path), ["-query", "QMAKE_XSPEC"], env=env)
            version = self.runner.run(str(qmake_path), ["-query", "QT_VERSION"], env=env)
        except CommandTimeoutError as exc:
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="preflight",
                working_directory=build_dir,
                diagnostic_classification="build_timeout",
                stderr=str(exc),
                qmake_log=qmake_log,
                build_log=build_log,
            )
        except CommandExecutionError as exc:
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="preflight",
                working_directory=build_dir,
                diagnostic_classification="qt_toolchain_query_failed",
                stderr=str(exc),
                qmake_log=qmake_log,
                build_log=build_log,
            )
        commands.extend(
            (
                (str(qmake_path), "-query", "QMAKE_XSPEC"),
                (str(qmake_path), "-query", "QT_VERSION"),
            )
        )
        qt_kit = qmake_path.parent.parent.name.lower()
        compiler_kit = compiler_path.parent.parent.name.lower()
        make_kit = make_path.parent.parent.name.lower()
        qt_match = re.search(r"mingw(\d+)_64", qt_kit)
        compiler_match = re.search(r"mingw(\d+)_64", compiler_kit)
        compatible_mingw = bool(
            qt_match
            and compiler_match
            and (
                qt_match.group(1) == compiler_match.group(1)
                or (
                    compiler_match.group(1).startswith(qt_match.group(1))
                    and len(compiler_match.group(1)) == len(qt_match.group(1)) + 1
                )
            )
            and compiler_kit == make_kit
        )
        if (
            spec.returncode
            or version.returncode
            or not spec.stdout.strip().lower().endswith("g++")
            or not version.stdout.strip().startswith("5.")
            or not compatible_mingw
        ):
            return BuildResult(
                status=BuildStatus.BLOCKED,
                stage="preflight",
                working_directory=build_dir,
                diagnostic_classification="incompatible_toolchain",
                stdout=spec.stdout,
                stderr=spec.stderr or f"qmake reports unsupported compiler spec {spec.stdout.strip()!r}",
                qmake_log=qmake_log,
                build_log=build_log,
            )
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
