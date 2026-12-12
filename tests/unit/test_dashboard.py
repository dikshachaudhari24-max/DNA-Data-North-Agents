import asyncio
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from dna.core.config import Settings
from dna.dashboard.server import DashboardHTTPServer
from dna.reporting.pdf_reporter import render_testing_report_pdf

ROOT = Path(__file__).parents[1]


@pytest.fixture
def dashboard_server(tmp_path: Path):
    server = DashboardHTTPServer(("127.0.0.1", 0), Settings(workspace_dir=tmp_path / "workspaces"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _post(url: str, payload: dict[str, object], *, origin: str | None = None):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    request = Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    return urlopen(request, timeout=5)


def test_dashboard_serves_local_ui_and_rejects_cross_origin_posts(dashboard_server) -> None:
    _, base = dashboard_server
    with urlopen(base + "/", timeout=5) as response:
        assert response.status == 200
        assert b"Connect your project" in response.read()
    with urlopen(base + "/api/health", timeout=5) as response:
        assert json.loads(response.read())["local_only"] is True
    with pytest.raises(HTTPError) as error:
        _post(
            base + "/api/pick",
            {"kind": "application"},
            origin="https://outside.example",
        )
    assert error.value.code == 403


def test_dashboard_connect_reuses_supported_application_inspection(dashboard_server) -> None:
    _, base = dashboard_server
    project = ROOT / "fixtures" / "qt_temperature_app"
    with _post(base + "/api/connect", {"application": str(project.resolve())}) as response:
        result = json.loads(response.read())
    assert result["connected"] is True
    assert result["classification"] == "Qt Widgets"
    assert result["adapters"]


def test_dashboard_requires_explicit_trust_for_native_execution(dashboard_server) -> None:
    _, base = dashboard_server
    payload = {
        "application": str((ROOT / "fixtures" / "qt_temperature_app").resolve()),
        "requirements": str(
            (ROOT / "fixtures" / "requirements" / "temperature_requirements.csv").resolve()
        ),
        "prompt": "Run the supplied requirement checks",
        "trusted_application": False,
    }
    with pytest.raises(HTTPError) as error:
        _post(base + "/api/runs", payload)
    assert error.value.code == 403


def test_dashboard_run_api_queues_existing_testing_service(
    dashboard_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, base = dashboard_server
    import dna.dashboard.server as dashboard

    lock = threading.Lock()
    record: dict[str, object] = {"status": "RUNNING", "events": [], "requirement_results": []}
    called = threading.Event()
    execution_started = threading.Event()
    release_execution = threading.Event()

    def create(request, settings):
        return SimpleNamespace(session_id=request.session_id, created_at=datetime.now(UTC))

    async def execute(request, settings, *, progress_callback=None):
        execution_started.set()
        if progress_callback:
            progress_callback(
                {
                    "event_id": "evt-test",
                    "stage": "build",
                    "status": "completed",
                    "message": "Build complete",
                }
            )
        await asyncio.to_thread(release_execution.wait, 3)
        with lock:
            record.update(
                status="COMPLETED",
                events=[
                    {
                        "event_id": "evt-test",
                        "stage": "build",
                        "status": "completed",
                        "message": "Build complete",
                    }
                ],
                requirement_results=[{"requirement_id": "REQ_A", "status": "PASS"}],
            )
        called.set()
        return None

    monkeypatch.setattr(dashboard.testing_service, "create_testing_run", create)
    monkeypatch.setattr(dashboard.testing_service, "execute_testing_run", execute)
    monkeypatch.setattr(
        dashboard.testing_service, "get_run_status", lambda settings, session: dict(record)
    )

    payload = {
        "application": str((ROOT / "fixtures" / "qt_temperature_app").resolve()),
        "requirements": str(
            (ROOT / "fixtures" / "requirements" / "temperature_requirements.csv").resolve()
        ),
        "prompt": "Focus on the supplied conversion requirements",
        "trusted_application": True,
    }
    with _post(base + "/api/runs", payload) as response:
        started = json.loads(response.read())
        assert response.status == 202
    assert execution_started.wait(3)
    with pytest.raises(HTTPError) as error:
        _post(base + "/api/runs", payload)
    release_execution.set()
    assert error.value.code == 409
    assert called.wait(3)
    with urlopen(base + f"/api/runs/{started['session_id']}", timeout=5) as response:
        final = json.loads(response.read())
    assert final["status"] == "COMPLETED"
    assert final["requirement_results"][0]["status"] == "PASS"


def test_pdf_report_has_valid_structure_and_requirement_details() -> None:
    pdf = render_testing_report_pdf(
        {
            "session_id": "dashboard_test",
            "run_id": "run_test",
            "status": "COMPLETED",
            "analysis": {"root": "D:/Apps/Generic", "classification": "Qt Widgets"},
            "requirement_results": [
                {
                    "requirement_id": "REQ_GENERIC_01",
                    "status": "PASS",
                    "expected": ["Ready"],
                    "actual_observations": {"assertion": "Ready"},
                    "evidence_reference": ["D:/workspaces/run/results/qt-test-results.xml"],
                }
            ],
            "functional_report": {
                "local_inference": {"planner": "deterministic", "model_calls": 0}
            },
        }
    )
    assert pdf.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf
    assert b"REQ_GENERIC_01" in pdf
    assert b"Ready" in pdf
    unknown_pdf = render_testing_report_pdf(
        {
            "session_id": "unknown",
            "run_id": "agent_unknown",
            "status": "UNKNOWN_OUTCOME",
            "roadmap": {"requirement_accounting": {"REQ_UNKNOWN": "NOT_RUN"}},
            "requirement_results": [],
            "functional_report": {},
        }
    )
    assert b"Unresolved: 1" in unknown_pdf
