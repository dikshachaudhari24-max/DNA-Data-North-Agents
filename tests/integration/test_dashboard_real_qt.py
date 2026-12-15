"""Opt-in current dashboard workflow against an explicitly configured visible app."""

import json
import os
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from dna.core.config import Settings
from dna.dashboard.server import DashboardHTTPServer


@pytest.mark.real_qt
@pytest.mark.end_to_end
def test_dashboard_executes_repository_qt_fixture(tmp_path: Path) -> None:
    required = (
        "DNA_NATIVE_PROJECT",
        "DNA_NATIVE_REQUIREMENTS",
        "DNA_NATIVE_PID",
        "DNA_NATIVE_EXPECTED_STATUS",
    )
    if os.environ.get("DNA_NATIVE_EXECUTE") != "1" or any(not os.environ.get(k) for k in required):
        pytest.skip(
            "Native actions require DNA_NATIVE_EXECUTE=1 and explicit project, "
            "requirements, PID and expected status"
        )
    app = Path(os.environ["DNA_NATIVE_PROJECT"]).resolve(strict=True)
    requirements = Path(os.environ["DNA_NATIVE_REQUIREMENTS"]).resolve(strict=True)
    pid = int(os.environ["DNA_NATIVE_PID"])
    expected = os.environ["DNA_NATIVE_EXPECTED_STATUS"]
    assert expected in {"PASS", "FAIL", "UNKNOWN_OUTCOME"}
    server = DashboardHTTPServer(
        ("127.0.0.1", 0), Settings(workspace_dir=tmp_path / "work", report_dir=tmp_path / "reports")
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def post(path, payload):
        request = Request(
            base + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=90) as response:
            return json.load(response)

    try:
        project = post("/api/connect", {"application": str(app)})["project"]
        preview = post(
            "/api/requirements/preview",
            {
                "path": str(requirements),
                "project_id": project["project_id"],
                "process_id": pid,
                "use_ai": False,
            },
        )
        assert preview["review_id"]
        payload = {
            "application": str(app),
            "requirements": str(requirements),
            "process_id": pid,
            "prompt": "Execute the reviewed structured requirements once",
            "trusted_application": True,
            "oracle_confirmed": True,
            "state_confirmed": os.environ.get("DNA_NATIVE_STATE_AUTHORIZE") == "1",
            "review_id": preview["review_id"],
            "project_id": project["project_id"],
            "chat_id": project["default_chat"]["chat_id"],
            "requirements_fingerprint": preview["fingerprint"],
            "source_fingerprint": preview["analysis"]["source_fingerprint"],
        }
        session = post("/api/runs", payload)["session_id"]
        with pytest.raises(HTTPError):
            post("/api/runs", payload)
        deadline = time.monotonic() + 180
        final = None
        while time.monotonic() < deadline:
            with urlopen(base + f"/api/runs/{session}", timeout=10) as response:
                final = json.load(response)
            if final["status"] not in {"RUNNING", "NOT_RUN"}:
                break
            time.sleep(0.2)
        assert final and final["status"] == expected, final
        rows = final["requirement_results"]
        assert rows and all(r.get("execution_evidence") for r in rows if r["status"] != "BLOCKED")
        if expected in {"PASS", "FAIL"}:
            assert all(r.get("assertion_results") for r in rows)
        integrity = final["functional_report"]
        assert integrity["source_before"] == integrity["source_after"]
        assert integrity["oracle_before"] == integrity["oracle_after"]
        with urlopen(base + f"/api/runs/{session}/report.pdf", timeout=10) as response:
            assert response.read().startswith(b"%PDF")
        print(json.dumps({"status": final["status"], "requirements": rows}, default=str))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
