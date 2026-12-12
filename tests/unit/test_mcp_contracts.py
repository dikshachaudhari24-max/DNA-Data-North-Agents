from pathlib import Path

import pytest

from dna.mcp_server.__main__ import _context
from dna.mcp_server.client import DNAClient


def test_server_context_is_bound_to_run_and_canonical_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "app"
    project.mkdir()
    requirements = tmp_path / "requirements.csv"
    requirements.write_text("id,description\n", encoding="utf-8")
    run_id = "agent_" + "d" * 32
    monkeypatch.setenv("DNA_MCP_RUN_ID", run_id)
    monkeypatch.setenv("DNA_MCP_PROJECT", str(project.resolve()))
    monkeypatch.setenv("DNA_MCP_REQUIREMENTS", str(requirements.resolve()))
    assert _context(run_id) == (project.resolve(), requirements.resolve())
    with pytest.raises(ValueError, match="does not match"):
        _context("agent_" + "e" * 32)


def test_server_rejects_relative_paths_and_missing_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = "agent_" + "1" * 32
    monkeypatch.setenv("DNA_MCP_RUN_ID", run_id)
    monkeypatch.setenv("DNA_MCP_PROJECT", "relative-project")
    monkeypatch.setenv("DNA_MCP_REQUIREMENTS", "relative.csv")
    with pytest.raises(ValueError, match="absolute"):
        _context(run_id)
    monkeypatch.delenv("DNA_MCP_REQUIREMENTS")
    with pytest.raises(ValueError, match="unavailable"):
        _context(run_id)


def test_client_rejects_unknown_tools_before_transport_call(tmp_path: Path) -> None:
    client = DNAClient(tmp_path, tmp_path / "req.csv", "agent_" + "f" * 32)
    client.tools = {"inspect_application"}
    with pytest.raises(PermissionError, match="not approved"):
        import asyncio

        asyncio.run(client.call("run_command", {}))


def test_client_rejects_calls_without_a_connected_session(tmp_path: Path) -> None:
    client = DNAClient(tmp_path, tmp_path / "req.csv", "agent_" + "2" * 32)
    client.tools = {"inspect_application"}
    with pytest.raises(RuntimeError, match="not connected"):
        import asyncio

        asyncio.run(client.call("inspect_application", {"run_id": "agent_" + "2" * 32}))
