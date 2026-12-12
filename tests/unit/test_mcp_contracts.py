import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from dna.core.config import Settings
from dna.mcp_server.__main__ import _context, _emit_event
from dna.mcp_server.client import DNAClient, MCPStageError, MCPStageTimeoutError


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


def test_mcp_startup_timeout_is_bounded_and_cleanup_is_recorded(tmp_path: Path) -> None:
    async def delayed_start(self: DNAClient) -> None:
        await asyncio.sleep(1)

    client = DNAClient(
        tmp_path,
        tmp_path / "req.csv",
        "agent_" + "3" * 32,
        settings=Settings(mcp_startup_timeout_seconds=0.02),
    )
    client._start_transport = delayed_start.__get__(client, DNAClient)  # type: ignore[method-assign]

    async def run() -> None:
        with pytest.raises(MCPStageTimeoutError, match="mcp_startup"):
            await client.__aenter__()

    asyncio.run(run())
    assert any(item["type"] == "MCP_STARTUP_TIMED_OUT" for item in client.events)
    assert any(item["type"] == "MCP_CLEANUP_COMPLETED" for item in client.events)


@pytest.mark.parametrize("stage", ["mcp_initialize", "mcp_tool_discovery"])
def test_mcp_handshake_stages_have_independent_timeouts(tmp_path: Path, stage: str) -> None:
    timeout_name = (
        "mcp_initialize_timeout_seconds"
        if stage == "mcp_initialize"
        else "mcp_tool_discovery_timeout_seconds"
    )
    client = DNAClient(
        tmp_path,
        tmp_path / "req.csv",
        "agent_" + "5" * 32,
        settings=Settings(**{timeout_name: 0.02}),
    )

    async def ready(self: DNAClient) -> None:
        return None

    async def delayed(self: DNAClient) -> object:
        await asyncio.sleep(1)
        return SimpleNamespace(tools=[])

    client._start_transport = ready.__get__(client, DNAClient)  # type: ignore[method-assign]
    if stage == "mcp_initialize":
        client._initialize = delayed.__get__(client, DNAClient)  # type: ignore[method-assign]
    else:
        client._initialize = ready.__get__(client, DNAClient)  # type: ignore[method-assign]
        client._list_tools = delayed.__get__(client, DNAClient)  # type: ignore[method-assign]

    with pytest.raises(MCPStageTimeoutError, match=stage):
        asyncio.run(client.__aenter__())
    assert any(item["type"] == f"{stage.upper()}_TIMED_OUT" for item in client.events)


def test_mcp_startup_failure_has_stage_and_cleanup_diagnostic(tmp_path: Path) -> None:
    client = DNAClient(tmp_path, tmp_path / "req.csv", "agent_" + "6" * 32, settings=Settings())

    async def fail_start(self: DNAClient) -> None:
        raise OSError("controlled spawn failure")

    client._start_transport = fail_start.__get__(client, DNAClient)  # type: ignore[method-assign]
    with pytest.raises(MCPStageError, match="mcp_startup"):
        asyncio.run(client.__aenter__())
    assert any(item["type"] == "MCP_STARTUP_FAILED" for item in client.events)
    assert any(item["type"] == "MCP_CLEANUP_COMPLETED" for item in client.events)


def test_mcp_tool_call_timeout_is_not_replayed(tmp_path: Path) -> None:
    client = DNAClient(
        tmp_path,
        tmp_path / "req.csv",
        "agent_" + "4" * 32,
        settings=Settings(mcp_tool_call_timeout_seconds=0.02),
    )
    client.tools = {"inspect_application"}

    class HangingSession:
        async def call_tool(self, *args: object, **kwargs: object) -> object:
            await asyncio.sleep(1)

    client.session = HangingSession()  # type: ignore[assignment]
    try:
        with pytest.raises(MCPStageTimeoutError, match="mcp_call:inspect_application"):
            asyncio.run(client.call("inspect_application", {"run_id": client._run_id}))
        assert len([item for item in client.events if item["type"] == "MCP_TOOL_CALL_STARTED"]) == 1
        assert any(item["type"] == "MCP_TOOL_CALL_TIMED_OUT" for item in client.events)
    finally:
        client._stderr.finish()


def test_server_diagnostics_use_stderr_not_mcp_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    _emit_event("batch_execution", "started", "safe test message")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("DNA_EVENT {")


def test_mcp_cleanup_runs_when_context_is_cancelled(tmp_path: Path) -> None:
    client = DNAClient(tmp_path, tmp_path / "req.csv", "agent_" + "7" * 32)

    class CleanupStack:
        called = False

        async def aclose(self) -> None:
            self.called = True

    stack = CleanupStack()
    client.stack = stack  # type: ignore[assignment]
    asyncio.run(client.__aexit__(asyncio.CancelledError, asyncio.CancelledError(), None))
    assert stack.called
    assert any(item["type"] == "MCP_CLEANUP_COMPLETED" for item in client.events)
