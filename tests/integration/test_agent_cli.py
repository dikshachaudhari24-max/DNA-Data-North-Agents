import json

from dna.cli import main


def test_agent_doctor_verifies_local_dependencies(capsys) -> None:
    assert main(["agent", "doctor"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["langgraph"]
    assert output["mcp_connection"] == "verified"
    assert output["model_available"] is True
    assert output["qt_qmake_available"] is True


def test_mcp_cli_discovers_and_calls_real_tools(capsys) -> None:
    assert main(["mcp", "tools"]) == 0
    discovered = json.loads(capsys.readouterr().out)
    assert discovered["connection"] == "discovered"
    assert set(discovered["tools"]) == {
        "execute_requirement_batch",
        "inspect_application",
    }

    assert main(["mcp", "test"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["connection"] == "verified"
    assert result["inspection_classification"] == "Qt Widgets"
