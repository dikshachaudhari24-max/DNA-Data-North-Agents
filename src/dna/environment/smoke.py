"""Explicit, isolated compile-and-run verification for a resolved Qt toolchain."""

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import uuid4

from dna.build.mingw_adapter import tool_environment
from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.environment.models import QtToolchain, SmokeTestResult
from dna.execution.command_runner import CommandRunner

_SMOKE_PRO = """QT += core gui widgets testlib
CONFIG += testcase console release c++17
TEMPLATE = app
TARGET = dna_toolchain_smoke
SOURCES += smoke.cpp
"""
_SMOKE_CPP = r"""#include <QtTest>
#include <QWidget>

class ToolchainSmokeTest : public QObject {
    Q_OBJECT
private slots:
    void smokeWidget() {
        QWidget widget;
        QVERIFY(widget.isHidden());
    }
};

QTEST_MAIN(ToolchainSmokeTest)
#include "smoke.moc"
"""


def run_toolchain_smoke_test(profile: QtToolchain, settings: Settings) -> SmokeTestResult:
    """Build and execute a fixed DNA-owned QWidget test; retain failed evidence."""
    if (
        profile.validation_status != "validated"
        or not profile.qmake_path
        or not profile.compiler_path
        or not profile.make_path
    ):
        return SmokeTestResult(
            requested=True,
            status="BLOCKED",
            stage="toolchain_resolution",
            diagnostics=[
                "Smoke test requires a statically validated Qt 5 MinGW profile.",
                *profile.diagnostics,
            ],
        )
    root = settings.workspace_dir.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    workspace = root / f"toolchain-smoke-{uuid4().hex}"
    workspace.mkdir()
    qmake = Path(profile.qmake_path).resolve()
    compiler = Path(profile.compiler_path).resolve()
    make = Path(profile.make_path).resolve()
    env = tool_environment(qmake, compiler, make)
    runner = CommandRunner(timeout=settings.build_timeout_seconds, max_output_bytes=65536)
    commands: list[list[str]] = []
    outputs: list[str] = []
    errors: list[str] = []
    diagnostics: list[str] = []
    stage = "generate"
    compiled = False
    runtime = False
    exit_code: int | None = None

    def save_log(name: str, text: str) -> None:
        (workspace / name).write_text(text[-65536:], encoding="utf-8", errors="replace")

    try:
        project = workspace / "smoke.pro"
        source = workspace / "smoke.cpp"
        project.write_text(_SMOKE_PRO, encoding="utf-8")
        source.write_text(_SMOKE_CPP, encoding="utf-8")

        stage = "qmake"
        qmake_command = [str(qmake), str(project)]
        commands.append(qmake_command)
        qmake_result = runner.run(str(qmake), [str(project)], cwd=workspace, env=env)
        outputs.append(qmake_result.stdout)
        errors.append(qmake_result.stderr)
        save_log("qmake.log", qmake_result.stdout + qmake_result.stderr)
        if qmake_result.returncode != 0 or not (workspace / "Makefile").is_file():
            exit_code = qmake_result.returncode
            diagnostics.append(
                "qmake did not complete successfully or did not generate a Makefile."
            )
            return _failed(
                stage,
                workspace,
                commands,
                diagnostics,
                outputs,
                errors,
                compiled,
                runtime,
                exit_code,
            )

        stage = "compile"
        make_command = [str(make), "-j1"]
        commands.append(make_command)
        make_result = runner.run(str(make), ["-j1"], cwd=workspace, env=env)
        outputs.append(make_result.stdout)
        errors.append(make_result.stderr)
        save_log("build.log", make_result.stdout + make_result.stderr)
        executable = workspace / "release" / "dna_toolchain_smoke.exe"
        if not executable.is_file():
            executable = workspace / "dna_toolchain_smoke.exe"
        if make_result.returncode != 0 or not executable.is_file():
            exit_code = make_result.returncode
            diagnostics.append(
                "mingw32-make did not complete successfully or the smoke executable is missing."
            )
            return _failed(
                stage,
                workspace,
                commands,
                diagnostics,
                outputs,
                errors,
                compiled,
                runtime,
                exit_code,
            )
        compiled = True

        stage = "runtime"
        runtime_command = [str(executable), "-o", "smoke-results.xml,xml"]
        commands.append(runtime_command)
        runtime_result = CommandRunner(
            timeout=settings.test_timeout_seconds, max_output_bytes=65536
        ).run(str(executable), runtime_command[1:], cwd=workspace, env=env)
        runtime_output = runtime_result.stdout + runtime_result.stderr
        outputs.append(runtime_result.stdout)
        errors.append(runtime_result.stderr)
        save_log("runtime.log", runtime_output)
        exit_code = runtime_result.returncode
        xml_path = workspace / "smoke-results.xml"
        runtime = _has_passing_smoke_record(xml_path) and runtime_result.returncode == 0
        if not runtime:
            diagnostics.append(
                "The smoke executable did not produce a successful Qt Test runtime record."
            )
            return _failed(
                stage,
                workspace,
                commands,
                diagnostics,
                outputs,
                errors,
                compiled,
                runtime,
                exit_code,
            )

        captured = "\n".join(outputs)[-65536:]
        captured_errors = "\n".join(errors)[-65536:]
        shutil.rmtree(workspace)
        return SmokeTestResult(
            requested=True,
            status="PASS",
            stage="complete",
            compilation_verified=True,
            runtime_verified=True,
            exit_code=0,
            diagnostics=["Generated Qt Widgets Qt Test compiled and passed at runtime."],
            commands=commands,
            stdout=captured,
            stderr=captured_errors,
        )
    except CommandTimeoutError as exc:
        diagnostics.append(str(exc))
        if exc.stdout or exc.stderr:
            save_log(f"{stage}.log", exc.stdout + exc.stderr)
        return _failed(
            stage,
            workspace,
            commands,
            diagnostics,
            [*outputs, exc.stdout],
            [*errors, exc.stderr],
            compiled,
            runtime,
            None,
            status="TIMEOUT",
        )
    except CommandExecutionError as exc:
        diagnostics.append(f"{exc}; Windows error={exc.winerror}; errno={exc.errno}")
        save_log(f"{stage}.log", str(exc))
        return _failed(
            stage,
            workspace,
            commands,
            diagnostics,
            outputs,
            errors,
            compiled,
            runtime,
            None,
            blocked=exc.winerror in {5, 1260} or exc.errno in {1, 13},
        )
    except OSError as exc:
        diagnostics.append(f"{type(exc).__name__}: {exc}")
        save_log(f"{stage}.log", str(exc))
        return _failed(
            stage, workspace, commands, diagnostics, outputs, errors, compiled, runtime, None
        )


def _failed(
    stage: str,
    workspace: Path,
    commands: list[list[str]],
    diagnostics: list[str],
    outputs: list[str],
    errors: list[str],
    compiled: bool,
    runtime: bool,
    exit_code: int | None,
    *,
    blocked: bool = False,
    status: str | None = None,
) -> SmokeTestResult:
    return SmokeTestResult(
        requested=True,
        status=status or ("BLOCKED" if blocked else "FAIL"),
        stage=stage,
        compilation_verified=compiled,
        runtime_verified=runtime,
        exit_code=exit_code,
        workspace=str(workspace),
        diagnostics=diagnostics,
        commands=commands,
        stdout="\n".join(outputs)[-65536:],
        stderr="\n".join(errors)[-65536:],
    )


def _has_passing_smoke_record(path: Path) -> bool:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return False
    return any(
        function.get("name") == "smokeWidget"
        and any(incident.get("type") == "pass" for incident in function.findall("Incident"))
        for function in root.iter("TestFunction")
    )
