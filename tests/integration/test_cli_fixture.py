import json
from pathlib import Path

from dna.cli import main

FIXTURES = Path(__file__).parents[1] / "fixtures"


def test_sample_project_cli_inventory_and_widgets(capsys) -> None:
    project = FIXTURES / "sample_qt_project"
    assert main(["inspect", "--project", str(project), "--json"]) == 0
    inventory = json.loads(capsys.readouterr().out)
    assert inventory["build_systems"] == ["qmake"]
    assert inventory["classification"] == "Qt Widgets"
    assert main(["widgets", "--project", str(project), "--json"]) == 0
    widgets = json.loads(capsys.readouterr().out)
    assert widgets[0]["object_name"] == "MainWindow"
    assert widgets[1]["text"] == "Submit"


def test_malformed_fixture_reports_cli_error(capsys) -> None:
    project = FIXTURES / "malformed_project"
    assert main(["widgets", "--project", str(project)]) == 2
    assert "Unable to parse UI file" in capsys.readouterr().err
