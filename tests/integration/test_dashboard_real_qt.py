"""Real dashboard-to-Qt run. Execute explicitly with `pytest -m real_qt`."""

import json
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from dna.core.config import Settings
from dna.dashboard.server import DashboardHTTPServer

ROOT = Path(__file__).parents[1]


@pytest.mark.real_qt
@pytest.mark.end_to_end
def test_dashboard_executes_repository_qt_fixture(tmp_path: Path) -> None:
    settings = Settings(workspace_dir=tmp_path / "workspaces", report_dir=tmp_path / "reports")
    server = DashboardHTTPServer(("127.0.0.1", 0), settings)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    app = ROOT / "fixtures" / "qt_temperature_app"
    requirements = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"

    def post(path: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
        request = Request(
            base + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            raise AssertionError(exc.read().decode("utf-8", errors="replace")) from exc

    try:
        _, connection = post("/api/connect", {"application": str(app.resolve())})
        assert connection["connected"] is True
        run_started = time.monotonic()
        status_code, started = post(
            "/api/runs",
            {
                "application": str(app.resolve()),
                "requirements": str(requirements.resolve()),
                "prompt": "Run the provided structured requirement checks.",
                "trusted_application": True,
            },
        )
        assert status_code == 202
        session_id = str(started["session_id"])
        deadline = time.monotonic() + 600
        final: dict[str, object] | None = None
        saw_live_progress = False
        while time.monotonic() < deadline:
            with urlopen(base + f"/api/runs/{session_id}", timeout=10) as response:
                record = json.loads(response.read())
            if record["status"] == "RUNNING" and any(
                item.get("stage")
                in {"mcp_initialize", "inspection", "git_probe", "build", "qt_test"}
                for item in record.get("events", [])
            ):
                saw_live_progress = True
            if record["status"] not in {"RUNNING", "NOT_RUN"}:
                final = record
                break
            time.sleep(0.25)
        assert final is not None, "dashboard service did not reach a terminal state in 10 minutes"
        assert final["status"] == "COMPLETED", final.get("diagnostics")
        assert saw_live_progress, "dashboard did not expose progress before terminal completion"
        rows = final["requirement_results"]
        assert len(rows) == 1
        assert rows[0]["status"] == "PASS"
        assert final["functional_report"]["source_integrity"] == "verified"
        assert final["functional_report"]["oracle_integrity"] == "verified"
        assert any(item["stage"] == "qt_test" for item in final["events"])
        with urlopen(base + f"/api/runs/{session_id}/report.pdf", timeout=10) as response:
            pdf = response.read()
        assert pdf.startswith(b"%PDF-1.4")
        with urlopen(base + f"/api/runs/{session_id}/evidence-0", timeout=10) as response:
            assert b"<TestCase" in response.read()
        inference = final["functional_report"].get("local_inference", {})
        print(
            "Dashboard real Qt run: "
            f"elapsed={time.monotonic() - run_started:.2f}s, "
            f"model_calls={inference.get('model_calls', 'not reported')}, "
            f"inference_ms={inference.get('total_inference_ms', 'not reported')}"
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
