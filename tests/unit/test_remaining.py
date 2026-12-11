import json
import sys
from pathlib import Path

import pytest

from dna.cli import main
from dna.core.config import Settings, load_settings
from dna.core.exceptions import (
    CommandExecutionError,
    ConfigurationError,
    IntegrityViolationError,
    ProjectInspectionError,
    UIParsingError,
    WorkspaceError,
)
from dna.core.logging_config import configure_logging
from dna.environment.detector import _probe
from dna.environment.validator import detect_environment
from dna.project.inspector import inspect_project
from dna.project.ui_parser import MAX_UI_BYTES, parse_ui
from dna.security.integrity import snapshot, verify
from dna.workspace.manager import WorkspaceManager


def test_config_file_env_and_cli_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"log_level":"WARNING","subprocess_timeout":20}', encoding="utf-8")
    monkeypatch.setenv("DNA_LOG_LEVEL", "ERROR")
    settings = load_settings(path, {"log_level": "DEBUG"})
    assert settings.log_level == "DEBUG"
    assert settings.subprocess_timeout == 20
    assert load_settings(path).log_level == "ERROR"


def test_invalid_config_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_settings(path)


def test_logging_writes_console_and_rotating_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "logs" / "dna.log"
    logger = configure_logging("INFO", path)
    logger.info("diagnostic entry")
    assert "diagnostic entry" in capsys.readouterr().err
    assert "diagnostic entry" in path.read_text(encoding="utf-8")
    logger.handlers.clear()


def test_environment_probe_installed_missing_invalid() -> None:
    valid = _probe("python", Path(sys.executable), [], ["--version"])
    missing = _probe("dna-unavailable-executable", None, [], ["--version"])
    invalid = _probe("broken", Path("missing-executable.exe"), [], ["--version"])
    assert valid.status == "installed" and valid.version
    assert missing.status == "missing"
    assert invalid.status == "invalid"


def test_environment_report_has_optional_tools() -> None:
    report = detect_environment(Settings())
    assert report.python_version
    assert {tool.name for tool in report.tools} >= {
        "git",
        "qmake (Qt framework version)",
        "Qt installation",
        "cmake",
        "ninja",
    }
    assert not any(tool.required for tool in report.tools if tool.name in {"cmake", "ninja"})


def test_inspector_invalid_empty_and_qml(tmp_path: Path) -> None:
    with pytest.raises(ProjectInspectionError):
        inspect_project(tmp_path / "missing")
    empty = inspect_project(tmp_path)
    assert empty.classification == "Unknown or unsupported"
    (tmp_path / "Main.qml").write_text("Item {}", encoding="utf-8")
    qml = inspect_project(tmp_path)
    assert qml.classification == "Qt Quick/QML"
    assert "No qmake" in qml.warnings[0]


def test_ui_size_limit_and_missing_file(tmp_path: Path) -> None:
    too_big = tmp_path / "huge.ui"
    too_big.write_bytes(b" " * (MAX_UI_BYTES + 1))
    with pytest.raises(UIParsingError, match="exceeds"):
        parse_ui(too_big)
    with pytest.raises(UIParsingError, match="Unable to parse"):
        parse_ui(tmp_path / "missing.ui")


def test_integrity_unchanged_and_invalid_baseline(qt_project: Path, tmp_path: Path) -> None:
    baseline = tmp_path.parent / "valid-baseline.json"
    snapshot(qt_project, baseline)
    assert verify(qt_project, baseline)["ok"] is True
    with pytest.raises(IntegrityViolationError):
        verify(qt_project, tmp_path / "absent.json")


def test_workspace_rejects_bad_run_id(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceError):
        WorkspaceManager(tmp_path).resolve("../other")


def test_missing_command_is_reported() -> None:
    from dna.execution.command_runner import CommandRunner

    with pytest.raises(CommandExecutionError):
        CommandRunner().run("dna-command-that-does-not-exist")


def test_cli_inspect_text_and_error(
    qt_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inspect", "--project", str(qt_project)]) == 0
    assert "Qt Widgets" in capsys.readouterr().out
    assert main(["inspect", "--project", str(tmp_path / "absent")]) == 2
    assert "dna:" in capsys.readouterr().err


def test_cli_widgets_workspace_and_integrity(
    qt_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["widgets", "--project", str(qt_project), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["object_name"] == "Form"
    assert main(["workspace", "create"]) == 0
    assert json.loads(capsys.readouterr().out)["run_id"].startswith("run_")
    baseline = Path("reports") / "cli-baseline.json"
    assert (
        main(["integrity", "snapshot", "--project", str(qt_project), "--baseline", str(baseline)])
        == 0
    )
    capsys.readouterr()
    assert (
        main(["integrity", "verify", "--project", str(qt_project), "--baseline", str(baseline)])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["ok"] is True
    (qt_project / "new.cpp").touch()
    assert (
        main(["integrity", "verify", "--project", str(qt_project), "--baseline", str(baseline)])
        == 2
    )
    assert json.loads(capsys.readouterr().out)["added"] == ["new.cpp"]


def test_cli_doctor(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["python_version"]


def test_python_module_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    monkeypatch.setattr(sys, "argv", ["dna", "--version"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("dna.__main__", run_name="__main__")
    assert exit_info.value.code == 0
