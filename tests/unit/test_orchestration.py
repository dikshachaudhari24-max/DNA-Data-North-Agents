import asyncio
import json
from pathlib import Path
from typing import Any

from dna.core.config import Settings
from dna.orchestration.graph import build_graph, run_agent, select_planner, verify_checkpoint
from dna.requirements.loader import load_requirements
from dna.security.integrity import fingerprint

ROOT = Path(__file__).parents[1]


class FakeClient:
    def __init__(self, statuses: list[str] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.statuses = statuses or ["PASS"]

    async def call(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float = 30
    ) -> dict[str, Any]:
        self.calls.append((name, arguments))
        if name == "inspect_application":
            return {"classification": "Qt Widgets", "files": {}}
        return {
            "requirement_results": [{"status": status} for status in self.statuses],
            "oracle_integrity": "verified",
        }


class FailingInspectionClient(FakeClient):
    async def call(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float = 30
    ) -> dict[str, Any]:
        self.calls.append((name, arguments))
        raise TimeoutError("inspection timed out")


class UnknownOutcomeClient(FakeClient):
    async def call(
        self, name: str, arguments: dict[str, Any], timeout_seconds: float = 30
    ) -> dict[str, Any]:
        self.calls.append((name, arguments))
        if name == "inspect_application":
            return {"classification": "Qt Widgets", "files": {}}
        return {
            "operation_status": "UNKNOWN_OUTCOME",
            "requirement_results": [],
            "diagnostics": ["Batch outcome was not reconciled; no replay."],
        }


def test_deterministic_first_for_structured_and_ai_for_prose() -> None:
    structured = load_requirements(ROOT / "fixtures/requirements/temperature_requirements.csv")
    prose = load_requirements(ROOT / "fixtures/requirements/greeting_natural_language.csv")
    assert select_planner(structured, "auto") == "deterministic"
    assert select_planner(prose, "auto") == "auto"
    assert select_planner(prose, "deterministic") == "deterministic"


def test_langgraph_compiles_streams_and_runs_one_bounded_batch(tmp_path: Path) -> None:
    project = ROOT / "fixtures/qt_temperature_app"
    requirements = ROOT / "fixtures/requirements/temperature_requirements.csv"
    client = FakeClient()
    graph = build_graph(Settings(workspace_dir=tmp_path), client)  # type: ignore[arg-type]
    run_id = "agent_" + "a" * 32
    state = {
        "run_id": run_id,
        "project": str(project.resolve()),
        "requirements": str(requirements.resolve()),
        "workspace": str(tmp_path.resolve()),
        "module": None,
        "phase": None,
        "planner": "auto",
        "stage": "start",
        "status": "RUNNING",
        "events": [],
    }

    async def execute() -> dict[str, Any]:
        final: dict[str, Any] = {}
        async for update in graph.astream(
            state,
            config={"configurable": {"thread_id": run_id}, "recursion_limit": 12},
            stream_mode="values",
        ):
            final = update
        return final

    result = asyncio.run(execute())
    assert result["status"] == "COMPLETED"
    assert result["planner"] == "deterministic"
    assert result["inspection"]["application_context"]["runtime_complete"] is False
    assert result["inspection"]["application_context"]["static_count"] == 0
    assert [name for name, _ in client.calls] == [
        "inspect_application",
        "execute_requirement_batch",
    ]
    assert client.calls[-1][1]["planner"] == "deterministic"
    assert len(result["events"]) == 9


def test_functional_failure_is_final_and_not_replanned(tmp_path: Path) -> None:
    project = ROOT / "fixtures/qt_temperature_app"
    requirements = ROOT / "fixtures/requirements/temperature_requirements.csv"
    client = FakeClient(["FAIL"])
    graph = build_graph(Settings(workspace_dir=tmp_path), client)  # type: ignore[arg-type]
    state = {
        "run_id": "agent_" + "c" * 32,
        "project": str(project.resolve()),
        "requirements": str(requirements.resolve()),
        "workspace": str(tmp_path.resolve()),
        "module": None,
        "phase": None,
        "planner": "auto",
        "stage": "start",
        "status": "RUNNING",
        "events": [],
    }
    result = asyncio.run(
        graph.ainvoke(state, config={"configurable": {"thread_id": state["run_id"]}})
    )
    assert result["status"] == "FAIL"
    assert [name for name, _ in client.calls].count("execute_requirement_batch") == 1


def test_inspection_timeout_is_terminal_and_does_not_fabricate_pass(tmp_path: Path) -> None:
    project = ROOT / "fixtures/qt_temperature_app"
    requirements = ROOT / "fixtures/requirements/temperature_requirements.csv"
    client = FailingInspectionClient()
    graph = build_graph(Settings(workspace_dir=tmp_path), client)  # type: ignore[arg-type]
    state = {
        "run_id": "agent_" + "d" * 32,
        "project": str(project.resolve()),
        "requirements": str(requirements.resolve()),
        "workspace": str(tmp_path.resolve()),
        "module": None,
        "phase": None,
        "planner": "auto",
        "stage": "start",
        "status": "RUNNING",
        "events": [],
    }
    result = asyncio.run(
        graph.ainvoke(state, config={"configurable": {"thread_id": state["run_id"]}})
    )
    assert result["status"] == "ERROR"
    assert "inspection" in result["error"]
    assert [name for name, _ in client.calls] == ["inspect_application"]
    assert not result.get("report")


def test_unknown_batch_outcome_is_not_retried_or_reported_as_pass(tmp_path: Path) -> None:
    project = ROOT / "fixtures/qt_temperature_app"
    requirements = ROOT / "fixtures/requirements/temperature_requirements.csv"
    client = UnknownOutcomeClient()
    graph = build_graph(Settings(workspace_dir=tmp_path), client)  # type: ignore[arg-type]
    state = {
        "run_id": "agent_" + "e" * 32,
        "project": str(project.resolve()),
        "requirements": str(requirements.resolve()),
        "workspace": str(tmp_path.resolve()),
        "module": None,
        "phase": None,
        "planner": "auto",
        "stage": "start",
        "status": "RUNNING",
        "events": [],
    }
    result = asyncio.run(
        graph.ainvoke(state, config={"configurable": {"thread_id": state["run_id"]}})
    )
    assert result["status"] == "UNKNOWN_OUTCOME"
    assert result["report"]["requirement_results"] == []
    assert [name for name, _ in client.calls].count("execute_requirement_batch") == 1


def test_total_graph_timeout_persists_unknown_outcome_without_retry(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import dna.orchestration.graph as orchestration

    class HangingBatchClient(FakeClient):
        current_stage = "mcp_startup"

        async def __aenter__(self) -> "HangingBatchClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        def drain_events(self) -> list[dict[str, object]]:
            return []

        async def call(
            self, name: str, arguments: dict[str, Any], timeout_seconds: float = 30
        ) -> dict[str, Any]:
            if name == "inspect_application":
                return await super().call(name, arguments, timeout_seconds)
            self.calls.append((name, arguments))
            self.current_stage = "mcp_call:execute_requirement_batch"
            await asyncio.sleep(1)
            return {"requirement_results": [{"status": "PASS"}]}

    client = HangingBatchClient()
    monkeypatch.setattr(orchestration, "DNAClient", lambda *args, **kwargs: client)
    settings = Settings(
        workspace_dir=tmp_path,
        agent_run_timeout_seconds=0.05,
        mcp_cleanup_timeout_seconds=0.05,
    )
    result = asyncio.run(
        run_agent(
            ROOT / "fixtures/qt_temperature_app",
            ROOT / "fixtures/requirements/temperature_requirements.csv",
            settings,
        )
    )
    assert result["status"] == "UNKNOWN_OUTCOME"
    assert result["report"]["requirement_results"] == []
    assert [name for name, _ in client.calls].count("execute_requirement_batch") == 1
    assert verify_checkpoint(settings, str(result["run_id"]))["status"] == "UNKNOWN_OUTCOME"


def test_config_rejects_remote_mcp() -> None:
    from pydantic import ValidationError

    try:
        Settings(security_allow_remote_mcp=True)
    except ValidationError as exc:
        assert "Remote MCP" in str(exc)
    else:
        raise AssertionError("Remote MCP configuration was accepted")


def test_agent_run_writes_terminal_checkpoint_and_events(tmp_path: Path, monkeypatch: Any) -> None:
    import dna.orchestration.graph as orchestration

    class ConnectedFake(FakeClient):
        async def __aenter__(self) -> "ConnectedFake":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(orchestration, "DNAClient", lambda *args, **kwargs: ConnectedFake())
    settings = Settings(workspace_dir=tmp_path)
    result = asyncio.run(
        run_agent(
            ROOT / "fixtures/qt_temperature_app",
            ROOT / "fixtures/requirements/temperature_requirements.csv",
            settings,
        )
    )
    assert result["status"] == "COMPLETED"
    assert len(result["events"]) >= 10
    assert Path(str(result["checkpoint"])).is_file()
    assert verify_checkpoint(settings, str(result["run_id"]))["status"] == "COMPLETED"


def test_agent_run_honors_disabled_checkpoint_and_event_stream(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import dna.orchestration.graph as orchestration

    class ConnectedFake(FakeClient):
        async def __aenter__(self) -> "ConnectedFake":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    monkeypatch.setattr(orchestration, "DNAClient", lambda *args, **kwargs: ConnectedFake())
    settings = Settings(
        workspace_dir=tmp_path,
        agent_checkpoint_enabled=False,
        agent_event_streaming_enabled=False,
    )
    result = asyncio.run(
        run_agent(
            ROOT / "fixtures/qt_temperature_app",
            ROOT / "fixtures/requirements/temperature_requirements.csv",
            settings,
        )
    )
    assert result["status"] == "COMPLETED"
    assert result["checkpoint"] is None


def test_agent_run_rejects_disabled_mcp_before_start(tmp_path: Path) -> None:
    settings = Settings(workspace_dir=tmp_path, mcp_enabled=False)
    try:
        asyncio.run(
            run_agent(
                ROOT / "fixtures/qt_temperature_app",
                ROOT / "fixtures/requirements/temperature_requirements.csv",
                settings,
            )
        )
    except ValueError as exc:
        assert "MCP service is disabled" in str(exc)
    else:
        raise AssertionError("Disabled MCP was not enforced")


def test_terminal_checkpoint_verification_rejects_source_change(tmp_path: Path) -> None:
    import hashlib

    from dna.orchestration.graph import _atomic_json

    project = ROOT / "fixtures/qt_temperature_app"
    requirement_file = ROOT / "fixtures/requirements/temperature_requirements.csv"
    project_hash = hashlib.sha256(
        json.dumps(fingerprint(project), sort_keys=True).encode()
    ).hexdigest()
    run_id = "agent_" + "b" * 32
    payload = {
        "run_id": run_id,
        "status": "COMPLETED",
        "stage": "done",
        "project": str(project.resolve()),
        "project_fingerprint": project_hash,
        "requirements": str(requirement_file.resolve()),
        "requirements_fingerprint": hashlib.sha256(requirement_file.read_bytes()).hexdigest(),
        "report": {"oracle_integrity": "verified"},
    }
    settings = Settings(workspace_dir=tmp_path)
    _atomic_json(tmp_path / "agent_checkpoints" / f"{run_id}.json", payload)
    assert verify_checkpoint(settings, run_id)["status"] == "COMPLETED"
    payload["project_fingerprint"] = "0" * 64
    _atomic_json(tmp_path / "agent_checkpoints" / f"{run_id}.json", payload)
    try:
        verify_checkpoint(settings, run_id)
    except ValueError as exc:
        assert "source fingerprint" in str(exc)
    else:
        raise AssertionError("Stale source checkpoint was accepted")
