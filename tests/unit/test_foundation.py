import json
import sys
from pathlib import Path

import pytest

from dna.core.config import Settings
from dna.core.exceptions import CommandTimeoutError, PathValidationError, UIParsingError
from dna.execution.command_runner import CommandRunner
from dna.project.inspector import inspect_project
from dna.project.ui_parser import parse_ui
from dna.security.integrity import snapshot, verify
from dna.security.path_guard import ensure_within
from dna.workspace.manager import WorkspaceManager


def test_settings_defaults_and_validation() -> None:
    assert Settings().subprocess_timeout == 10
    with pytest.raises(ValueError):
        Settings(subprocess_timeout=0)


def test_inspect_project_excludes_build(qt_project: Path) -> None:
    (qt_project / "build").mkdir()
    (qt_project / "build" / "hidden.cpp").touch()
    inventory = inspect_project(qt_project)
    assert inventory.classification == "Qt Widgets"
    assert inventory.build_systems == ["qmake"]
    assert inventory.files["cpp"] == ["main.cpp"]


def test_parse_nested_ui_and_connections(qt_project: Path) -> None:
    result = parse_ui(qt_project / "nested" / "form.ui")
    assert [w.object_name for w in result.widgets] == ["Form", "button"]
    assert result.widgets[1].text == "Go"
    assert result.connections[0]["signal"] == "clicked()"


def test_malformed_ui_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.ui"
    path.write_text("<ui>", encoding="utf-8")
    with pytest.raises(UIParsingError):
        parse_ui(path)


def test_workspace_isolated_and_cleanup(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "workspaces")
    first, second = manager.create(), manager.create()
    assert first.run_id != second.run_id
    assert (first.path / "results").is_dir()
    manager.cleanup(first.run_id)
    assert not first.path.exists()
    assert second.path.exists()


def test_workspace_traversal_rejected(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "ws")
    ws = manager.create()
    with pytest.raises(PathValidationError):
        manager.resolve(ws.run_id, "../../outside")


def test_integrity_detects_all_change_kinds(qt_project: Path, tmp_path: Path) -> None:
    baseline = tmp_path.parent / "baseline.json"
    snapshot(qt_project, baseline)
    (qt_project / "main.cpp").write_text("changed", encoding="utf-8")
    (qt_project / "demo.pro").unlink()
    (qt_project / "new.h").write_text("", encoding="utf-8")
    report = verify(qt_project, baseline)
    assert report == {
        "ok": False,
        "modified": ["main.cpp"],
        "deleted": ["demo.pro"],
        "added": ["new.h"],
    }


def test_command_runner_captures_output() -> None:
    result = CommandRunner().run(sys.executable, ["-c", "print('ok')"])
    assert result.returncode == 0 and result.stdout.strip() == "ok"


def test_command_runner_limits_captured_output() -> None:
    result = CommandRunner(max_output_bytes=12).run(sys.executable, ["-c", "print('x' * 100)"])
    assert len(result.stdout.encode()) == 12


def test_command_runner_timeout() -> None:
    with pytest.raises(CommandTimeoutError):
        CommandRunner(timeout=0.1).run(sys.executable, ["-c", "import time; time.sleep(2)"])


def test_command_runner_reports_abnormal_child_exit() -> None:
    result = CommandRunner().run(sys.executable, ["-c", "import os; os.abort()"])
    assert result.returncode != 0


def test_cli_json_inspect(qt_project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from dna.cli import main

    assert main(["inspect", "--project", str(qt_project), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["classification"] == "Qt Widgets"


def test_guard_accepts_path_inside_root(tmp_path: Path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    assert ensure_within(root / "out", root) == (root / "out").resolve()
