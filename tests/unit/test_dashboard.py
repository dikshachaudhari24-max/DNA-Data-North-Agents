import hashlib
import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from tests.evidence_support import native_evidence

from dna.core.config import Settings
from dna.dashboard.server import DashboardHTTPServer
from dna.reporting.pdf_reporter import render_testing_report_pdf

ROOT = Path(__file__).parents[1]


@pytest.fixture(autouse=True)
def offline_review(monkeypatch):
    # Ordinary dashboard tests must not contact a developer's running Ollama.
    from types import SimpleNamespace

    from dna.llm.gateway import ModelGateway

    monkeypatch.setattr(ModelGateway, "status", lambda self: SimpleNamespace(model_available=False))


@pytest.fixture
def dashboard_server(tmp_path: Path):
    server = DashboardHTTPServer(
        ("127.0.0.1", 0),
        Settings(workspace_dir=tmp_path / "workspaces", report_dir=tmp_path / "reports"),
    )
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
        assert b"What should DNA test?" in response.read()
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
    assert result["project"]["project_id"]


def test_dashboard_can_keep_multiple_projects_and_project_scoped_chats(dashboard_server) -> None:
    _, base = dashboard_server
    projects = [
        ROOT / "fixtures" / "qt_temperature_app",
        ROOT / "fixtures" / "qt_greeting_app",
    ]
    results = []
    for path in projects:
        with _post(base + "/api/connect", {"application": str(path.resolve())}) as response:
            results.append(json.loads(response.read()))
    assert all(result["connected"] for result in results)
    assert results[0]["project"]["project_id"] != results[1]["project"]["project_id"]
    with urlopen(base + "/api/library", timeout=5) as response:
        library = json.loads(response.read())
    assert [item["source_path"] for item in library["projects"]] == [
        str(path.resolve()) for path in projects
    ]
    assert all(len(item["chats"]) == 1 for item in library["projects"])
    assert all(not item["runs"] for item in library["projects"])


def test_chat_delete_removes_only_its_pdf_and_uploaded_copy(dashboard_server) -> None:
    server, base = dashboard_server
    project_path = ROOT / "fixtures" / "qt_temperature_app"
    with _post(base + "/api/connect", {"application": str(project_path.resolve())}) as response:
        project = json.loads(response.read())["project"]
    first = project["default_chat"]
    second = server.library.create_chat(project["project_id"], "Keep this chat")
    original_csv = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    from dna.requirements.loader import load_requirements

    with _post(
        base + f"/api/chats/{first['chat_id']}/attachments",
        {
            "path": str(original_csv.resolve()),
            "fingerprint": load_requirements(original_csv).fingerprint,
            "retain": True,
        },
    ) as response:
        first_attachment = json.loads(response.read())["attachment"]
    with _post(
        base + f"/api/chats/{second['chat_id']}/attachments",
        {
            "path": str(original_csv.resolve()),
            "fingerprint": load_requirements(original_csv).fingerprint,
            "retain": True,
        },
    ) as response:
        second_attachment = json.loads(response.read())["attachment"]
    session = "dashboard_retain_test"
    server.library.record_run(
        session_id=session,
        project_id=project["project_id"],
        chat_id=first["chat_id"],
        prompt="Run independently specified requirements",
        requirements_path=original_csv,
        created_at=datetime.now(UTC).isoformat(),
    )
    pdf_path = server.library.chat_root(first["chat_id"]) / "reports" / f"{session}.pdf"
    pdf_path.parent.mkdir(parents=True)
    pdf_path.write_bytes(b"%PDF-1.4\nretained\n%%EOF")
    report = server.library.add_report(
        session_id=session,
        chat_id=first["chat_id"],
        pdf_path=pdf_path,
        sha256=hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
    )
    second_session = "dashboard_keep_test"
    server.library.record_run(
        session_id=second_session,
        project_id=project["project_id"],
        chat_id=second["chat_id"],
        prompt="Keep this report",
        requirements_path=original_csv,
        created_at=datetime.now(UTC).isoformat(),
    )
    second_pdf = server.library.chat_root(second["chat_id"]) / "reports" / f"{second_session}.pdf"
    second_pdf.parent.mkdir(parents=True)
    second_pdf.write_bytes(b"%PDF-1.4\nother conversation\n%%EOF")
    second_report = server.library.add_report(
        session_id=second_session,
        chat_id=second["chat_id"],
        pdf_path=second_pdf,
        sha256=hashlib.sha256(second_pdf.read_bytes()).hexdigest(),
    )
    request = Request(
        base + f"/api/chats/{first['chat_id']}",
        data=b'{"confirm":true}',
        headers={"Content-Type": "application/json"},
        method="DELETE",
    )
    with urlopen(request, timeout=5) as response:
        assert response.status == 200
    assert not pdf_path.exists()
    assert not Path(first_attachment["stored_path"]).exists()
    assert original_csv.is_file()
    assert project_path.is_dir()
    assert Path(second_attachment["stored_path"]).is_file()
    assert all(item["report_id"] != report["report_id"] for item in server.library.reports())
    assert server.library.chat(second["chat_id"])["title"] == "Keep this chat"
    with urlopen(base + f"/api/reports/{second_report['report_id']}/pdf", timeout=5) as response:
        assert response.read().startswith(b"%PDF-")
    delete_request = Request(
        base + f"/api/reports/{second_report['report_id']}/delete",
        data=b'{"confirm":true}',
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(delete_request, timeout=5) as response:
        assert response.status == 200
    assert not second_pdf.exists()


def test_chat_transcript_attachments_and_pdf_survive_dashboard_restart(tmp_path: Path) -> None:
    settings = Settings(workspace_dir=tmp_path / "workspaces", report_dir=tmp_path / "reports")
    source = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    server = DashboardHTTPServer(("127.0.0.1", 0), settings)
    project = server.library.add_project(
        ROOT / "fixtures" / "qt_temperature_app", {"supported": True}
    )
    chat = server.library.create_chat(project["project_id"], "Persistent conversation")
    server.library.add_message(chat["chat_id"], "user", "Please test this fixture.")
    stored_csv = server.library.chat_root(chat["chat_id"]) / "attachments" / "requirements.csv"
    stored_csv.parent.mkdir(parents=True)
    stored_csv.write_bytes(source.read_bytes())
    attachment = server.library.add_attachment(
        chat_id=chat["chat_id"],
        kind="requirements_csv",
        original_name=source.name,
        source_path=source,
        stored_path=stored_csv,
    )
    server.library.add_message(
        chat["chat_id"], "user", "Requirements attached.", attachment["attachment_id"]
    )
    server.library.rename_chat(chat["chat_id"], "Reviewed requirements")
    session = "dashboard_restart_test"
    server.library.record_run(
        session_id=session,
        project_id=project["project_id"],
        chat_id=chat["chat_id"],
        prompt="Run the reviewed plan",
        requirements_path=stored_csv,
        created_at=datetime.now(UTC).isoformat(),
    )
    import dna.dashboard.server as dashboard

    handler = object.__new__(dashboard.DashboardRequestHandler)
    handler.server = server
    report = handler._retain_report(
        session,
        {
            "session_id": session,
            "status": "COMPLETED",
            "requirement_results": [],
            "functional_report": {"functional_tests": {"passed": 0}},
        },
    )
    pdf = Path(report["pdf_path"])
    assert pdf.parent == server.library.chat_root(chat["chat_id"]) / "reports"
    assert pdf.read_bytes().startswith(b"%PDF-")
    server.server_close()

    restarted = DashboardHTTPServer(("127.0.0.1", 0), settings)
    thread = threading.Thread(target=restarted.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{restarted.server_port}"
        with urlopen(base + f"/api/chats/{chat['chat_id']}", timeout=5) as response:
            restored = json.loads(response.read())
        assert restored["chat"]["title"] == "Reviewed requirements"
        assert [m["content"] for m in restored["chat"]["messages"]] == [
            "Please test this fixture.",
            "Requirements attached.",
            "Run completed. Saved PDF report attached.",
        ]
        assert restored["chat"]["attachments"][0]["kind"] == "requirements_csv"
        with urlopen(base + f"/api/reports/{report['report_id']}/pdf", timeout=5) as response:
            retained_pdf = response.read()
            assert retained_pdf.startswith(b"%PDF-")
        with urlopen(base + f"/api/runs/{session}/report.pdf", timeout=5) as response:
            assert response.read() == retained_pdf
        assert source.is_file()
    finally:
        restarted.shutdown()
        restarted.server_close()
        thread.join(timeout=2)


def test_completed_run_pdf_is_rendered_once_and_retained(dashboard_server, monkeypatch) -> None:
    server, _ = dashboard_server
    import dna.dashboard.server as dashboard

    project = server.library.add_project(
        ROOT / "fixtures" / "qt_temperature_app", {"supported": True}
    )
    chat = server.library.create_chat(project["project_id"])
    session = "dashboard_pdf_once"
    server.library.record_run(
        session_id=session,
        project_id=project["project_id"],
        chat_id=chat["chat_id"],
        prompt="Run requirement",
        requirements_path=ROOT / "fixtures" / "requirements" / "temperature_requirements.csv",
        created_at=datetime.now(UTC).isoformat(),
    )
    calls = []

    def render(_record):
        calls.append(1)
        return b"%PDF-1.4\none generated artifact\n%%EOF"

    monkeypatch.setattr(dashboard, "render_testing_report_pdf", render)
    record = {"status": "COMPLETED", "requirement_results": [{"status": "PASS"}]}
    first = dashboard.DashboardRequestHandler._retain_report
    handler = object.__new__(dashboard.DashboardRequestHandler)
    handler.server = server
    report = first(handler, session, record)
    before = Path(report["pdf_path"]).read_bytes()
    again = handler._retain_report(session, record)
    assert again["report_id"] == report["report_id"]
    assert Path(again["pdf_path"]).read_bytes() == before
    assert calls == [1]


def test_legacy_library_and_run_records_are_imported_without_deleting_artifacts(
    tmp_path: Path,
) -> None:
    source_root = ROOT / "fixtures" / "qt_temperature_app"
    settings = Settings(workspace_dir=tmp_path / "workspaces", report_dir=tmp_path / "reports")
    legacy_db = settings.workspace_dir / "dashboard" / "library.sqlite3"
    legacy_db.parent.mkdir(parents=True)
    old_pdf = settings.report_dir / "dashboard" / "old-session.pdf"
    old_pdf.parent.mkdir(parents=True)
    old_pdf.write_bytes(b"%PDF-1.4\nlegacy\n%%EOF")
    project_id = "1" * 32
    with sqlite3.connect(legacy_db) as db:
        db.executescript(
            """
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE projects(project_id TEXT PRIMARY KEY, display_name TEXT NOT NULL,
                source_path TEXT NOT NULL, compatibility_json TEXT NOT NULL DEFAULT '{}',
                removed_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE chats(chat_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
                title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE messages(message_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT NOT NULL, attachment TEXT,
                created_at TEXT NOT NULL);
            CREATE TABLE runs(session_id TEXT PRIMARY KEY, project_id TEXT,
                project_name TEXT NOT NULL,
                source_path TEXT NOT NULL, chat_id TEXT, prompt TEXT NOT NULL,
                requirements_path TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, status TEXT NOT NULL);
            CREATE TABLE reports(report_id TEXT PRIMARY KEY, session_id TEXT NOT NULL UNIQUE,
                project_id TEXT, project_name TEXT NOT NULL, source_path TEXT NOT NULL,
                created_at TEXT NOT NULL, pdf_path TEXT NOT NULL, sha256 TEXT NOT NULL);
            """
        )
        now = datetime.now(UTC).isoformat()
        db.execute(
            "INSERT INTO projects VALUES(?,?,?,?,NULL,?,?)",
            (project_id, source_root.name, str(source_root.resolve()), "{}", now, now),
        )
        db.execute(
            "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                "old-session",
                project_id,
                source_root.name,
                str(source_root.resolve()),
                None,
                "legacy prompt",
                "",
                now,
                now,
                "COMPLETED",
            ),
        )
        db.execute(
            "INSERT INTO reports VALUES(?,?,?,?,?,?,?,?)",
            (
                "2" * 32,
                "old-session",
                project_id,
                source_root.name,
                str(source_root.resolve()),
                now,
                str(old_pdf.resolve()),
                "old-hash",
            ),
        )
    journal_root = settings.workspace_dir / "agent_requests"
    journal_root.mkdir(parents=True)
    legacy_json = journal_root / f"dashboard_{'a' * 32}.json"
    legacy_json.write_text(
        json.dumps(
            {
                "session_id": f"dashboard_{'a' * 32}",
                "status": "RUNNING",
                "analysis": {"root": str(source_root.resolve())},
                "functional_report": {"functional_tests": {"passed": 1}},
            }
        ),
        encoding="utf-8",
    )

    from dna.dashboard.library import DashboardLibrary

    library = DashboardLibrary(settings)
    migrated = library.report("2" * 32)
    assert migrated["chat_id"]
    copied_pdf = Path(migrated["pdf_path"])
    assert copied_pdf.is_file() and copied_pdf.read_bytes() == old_pdf.read_bytes()
    assert old_pdf.is_file() and legacy_json.is_file()
    assert library.run("dashboard_" + "a" * 32)["status"] == "UNKNOWN_OUTCOME"
    assert library.chat(migrated["chat_id"])["messages"]
    # A second open is idempotent and does not create duplicate imported runs/messages.
    reopened = DashboardLibrary(settings)
    assert reopened.run("dashboard_" + "a" * 32)["status"] == "UNKNOWN_OUTCOME"
    assert len(reopened.projects()[0]["runs"]) == 2


@pytest.mark.parametrize(
    ("server_available", "model_available", "expected"),
    [
        (False, False, "ollama_unavailable"),
        (True, False, "model_missing"),
        (True, True, "unverified"),
    ],
)
def test_model_status_distinguishes_ollama_and_configured_model(
    dashboard_server, monkeypatch, server_available, model_available, expected
) -> None:
    server, _ = dashboard_server
    import dna.dashboard.server as dashboard

    raw = {
        "sdk_available": True,
        "sdk_reachable": True,
        "executable_path": "ollama.exe",
        "server_available": server_available,
        "model_available": model_available,
        "dna_cloud_routes_disabled": True,
    }

    class Status:
        warning = None

        def model_dump(self, mode="json"):
            del mode
            return dict(raw)

    monkeypatch.setattr(dashboard.ModelGateway, "status", lambda self: Status())
    server._refresh_model_status()
    actual = server.model_status()
    assert actual["state"] == expected
    assert actual["configured_model"] == server.settings.llm_model


def test_model_setup_requires_confirmation_before_any_download(
    dashboard_server, monkeypatch
) -> None:
    _, base = dashboard_server
    import dna.dashboard.server as dashboard

    started = []
    monkeypatch.setattr(dashboard.subprocess, "Popen", lambda *args, **kwargs: started.append(args))
    with pytest.raises(HTTPError) as error:
        _post(base + "/api/model/setup", {"action": "download_model", "confirmed": False})
    assert error.value.code == 403
    assert started == []


def test_model_setup_state_is_reported_as_in_progress_and_failed(dashboard_server) -> None:
    server, base = dashboard_server
    with server._model_lock:
        server._model_status.update(
            {"state": "model_missing", "configured_model": server.settings.llm_model}
        )
        server._model_setup = {
            "setup_state": "setup_in_progress",
            "progress": "Downloading configured model",
        }
    with urlopen(base + "/api/model/status", timeout=5) as response:
        progress = json.loads(response.read())
    assert progress["setup_state"] == "setup_in_progress"
    assert progress["progress"] == "Downloading configured model"
    with server._model_lock:
        server._model_setup = {"setup_state": "setup_failed", "error": "simulated failure"}
    with urlopen(base + "/api/model/status", timeout=5) as response:
        failed = json.loads(response.read())
    assert failed["setup_state"] == "setup_failed"
    assert failed["error"] == "simulated failure"


def test_health_refresh_preserves_completed_setup_failure(dashboard_server):
    server, _ = dashboard_server
    # Force the exact formerly failing interleaving without sleeps: a health
    # refresh completes after a setup worker has recorded its failure.
    if server._model_check:
        server._model_check.result(timeout=5)
    with server._model_lock:
        server._model_setup = {"setup_state": "setup_failed", "error": "worker failure"}
    server._refresh_model_status()
    assert server.model_status()["setup_state"] == "setup_failed"
    assert server.model_status()["error"] == "worker failure"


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


def test_dashboard_run_rejects_requirements_changed_after_preview(dashboard_server) -> None:
    _, base = dashboard_server
    payload = {
        "application": str((ROOT / "fixtures" / "qt_temperature_app").resolve()),
        "requirements": str(
            (ROOT / "fixtures" / "requirements" / "temperature_requirements.csv").resolve()
        ),
        "prompt": "Run the reviewed requirements",
        "trusted_application": True,
        "requirements_fingerprint": "0" * 64,
    }
    with pytest.raises(HTTPError) as error:
        _post(base + "/api/runs", payload)
    assert error.value.code == 400


def test_dashboard_previews_independent_csv_values_before_confirmation(dashboard_server) -> None:
    _, base = dashboard_server
    csv_path = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    with _post(base + "/api/requirements/preview", {"path": str(csv_path.resolve())}) as response:
        preview = json.loads(response.read())
    assert preview["count"] > 0
    assert preview["fingerprint"]
    assert preview["requirements"][0]["assertions"][0]["expected"]


def test_qt_creator_handoff_requires_local_capability_token(dashboard_server) -> None:
    server, base = dashboard_server
    payload = json.dumps(
        {"application": str((ROOT / "fixtures" / "qt_temperature_app").resolve())}
    ).encode()
    headers = {"Content-Type": "application/json", "Authorization": "Bearer wrong"}
    bad = Request(base + "/api/creator/handoff", data=payload, headers=headers, method="POST")
    with pytest.raises(HTTPError) as error:
        urlopen(bad, timeout=5)
    assert error.value.code == 403
    headers["Authorization"] = f"Bearer {server.handoff_token}"
    good = Request(base + "/api/creator/handoff", data=payload, headers=headers, method="POST")
    with urlopen(good, timeout=5) as response:
        result = json.loads(response.read())
    assert result["connected"] is True
    assert result["project"]["project_id"]


@pytest.fixture
def internal_transport(monkeypatch):
    """Run the same two tools in-process so the native bridge can be replaced."""
    import os
    from unittest.mock import patch

    from dna.mcp_server import __main__ as server
    from dna.mcp_server.client import DNAClient

    async def enter(self):
        return self

    async def leave(self, *args):
        self._stderr.finish()

    async def call(self, name, arguments, timeout):
        env = {key: value for key, value in self.parameters.env.items() if key.startswith("DNA_")}
        with patch.dict(os.environ, env):
            if name == "inspect_application":
                return server.inspect_application(**arguments)
            assert name == "execute_requirement_batch"
            return await server.execute_requirement_batch(**arguments)

    monkeypatch.setattr(DNAClient, "__aenter__", enter)
    monkeypatch.setattr(DNAClient, "__aexit__", leave)
    monkeypatch.setattr(DNAClient, "call", call)


@pytest.mark.usefixtures("internal_transport")
def test_dashboard_runs_in_place_and_persists_only_summary(dashboard_server, monkeypatch):
    server, base = dashboard_server
    import dna.dashboard.server as dashboard
    from dna.requirements.loader import load_requirements
    from dna.security.integrity import fingerprint

    root = ROOT / "fixtures" / "qt_temperature_app"
    source = ROOT / "fixtures" / "requirements" / "temperature_requirements.csv"
    before = fingerprint(root)
    with _post(base + "/api/connect", {"application": str(root)}) as response:
        connected = json.load(response)
        project = connected["project"]
    started = threading.Event()
    release = threading.Event()

    def probe(payload):
        started.set()
        release.wait(4)
        return "BLOCKED", "No accessible window"

    monkeypatch.setattr(dashboard.desktop, "_bridge", probe)
    payload = {
        "application": str(root),
        "requirements": str(source),
        "prompt": "Check CSV",
        "project_id": project["project_id"],
        "chat_id": project["default_chat"]["chat_id"],
        "trusted_application": True,
        "process_id": 1,
        "source_fingerprint": connected["analysis"]["source_fingerprint"],
        "requirements_fingerprint": load_requirements(source).fingerprint,
    }
    with pytest.raises(HTTPError):
        _post(base + "/api/runs", payload)
    payload["oracle_confirmed"] = True
    with pytest.raises(HTTPError):
        _post(base + "/api/runs", payload)
    with _post(
        base + "/api/requirements/preview",
        {"path": str(source), "project_id": project["project_id"]},
    ) as response:
        payload["review_id"] = json.load(response)["review_id"]
    with _post(base + "/api/runs", payload) as response:
        assert response.status == 202
        session = json.load(response)["session_id"]
    assert started.wait(3)
    try:
        with pytest.raises(HTTPError) as error:
            _post(base + "/api/runs", payload)
        assert error.value.code == 409
    finally:
        release.set()
    server._active_run.result(timeout=5)
    with urlopen(base + "/api/runs/" + session, timeout=5) as response:
        final = json.load(response)
    assert final["status"] == "BLOCKED"
    assert all(row["status"] == "BLOCKED" for row in final["requirement_results"])
    assert fingerprint(root) == before
    assert not server.settings.workspace_dir.exists()
    library = dashboard.DashboardLibrary(server.settings)
    assert library.summary(session)["status"] == "BLOCKED"
    assert all(
        path.suffix in {".pdf", ".sqlite3", ".token", ".sqlite3-wal", ".sqlite3-shm"}
        for path in library.data_root.rglob("*")
        if path.is_file()
    )
    with urlopen(base + "/api/runs/" + session + "/report.pdf", timeout=5) as response:
        pdf = response.read()
    assert b"BLOCKED" in pdf and b"Elapsed seconds" in pdf
    with _post(base + "/api/reports/" + final["report_id"] + "/delete", {"confirm": True}):
        pass
    with urlopen(base + "/api/runs/" + session, timeout=5) as response:
        assert json.load(response)["report_id"] is None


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


def test_launcher_selects_new_chat_for_each_handoff(dashboard_server, monkeypatch):
    from dna.dashboard import launcher

    server, base = dashboard_server
    root = ROOT / "fixtures" / "qt_temperature_app"
    urls = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url, **kwargs: urls.append(url))
    monkeypatch.setattr(launcher, "dashboard_settings", lambda settings, **kwargs: settings)
    assert launcher._healthy(base, server.handoff_token_path)
    for _ in range(2):
        launcher.open_dashboard(root, server.settings, port=server.server_port)
    project = server.library.projects()[0]
    assert len(project["chats"]) == 2
    assert urls[0] != urls[1]
    for chat, url in zip(project["chats"], urls, strict=True):
        assert chat["chat_id"] in url and project["project_id"] in url
        assert url.endswith("#chat") and str(root) not in url


def test_incomplete_session_never_resubmitted_on_restart(dashboard_server):
    from dna.dashboard.library import DashboardLibrary

    server, _ = dashboard_server
    lib = server.library
    project = lib.add_project(ROOT / "fixtures" / "qt_temperature_app", {})
    chat = lib.create_chat(project["project_id"])
    lib.record_run(
        session_id="interrupted",
        project_id=project["project_id"],
        chat_id=chat["chat_id"],
        prompt="Check",
        requirements_path=Path("reviewed.csv"),
        created_at=datetime.now(UTC).isoformat(),
    )
    restarted = DashboardLibrary(server.settings)
    assert restarted.summary("interrupted")["status"] == "UNKNOWN_OUTCOME"
    assert not restarted.report_for_run("interrupted")


def test_chat_deletion_preserves_unowned_files(dashboard_server):
    server, base = dashboard_server
    lib = server.library
    project = lib.add_project(ROOT / "fixtures" / "qt_temperature_app", {})
    chat = lib.create_chat(project["project_id"])
    other = lib.chat_root(chat["chat_id"]) / "attachments" / "not-owned.csv"
    other.parent.mkdir(parents=True)
    other.write_text("keep")
    request = Request(
        base + "/api/chats/" + chat["chat_id"],
        data=b'{"confirm":true}',
        headers={"Content-Type": "application/json"},
        method="DELETE",
    )
    with urlopen(request, timeout=5) as response:
        assert response.status == 200
    assert other.read_text() == "keep"


@pytest.mark.usefixtures("internal_transport")
def test_generic_creator_handoff_with_transient_analysis_and_restart(tmp_path, monkeypatch):
    import csv
    from urllib.parse import parse_qs, urlsplit
    from uuid import uuid4

    from dna.dashboard import launcher
    from dna.services import desktop

    settings = Settings(workspace_dir=tmp_path / "workspaces", report_dir=tmp_path / "reports")
    monkeypatch.setattr(launcher, "dashboard_settings", lambda settings, **kwargs: settings)
    urls = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url, **kwargs: urls.append(url))
    monkeypatch.setattr(DashboardHTTPServer, "_refresh_model_status_async", lambda self: None)
    server = DashboardHTTPServer(("127.0.0.1", 0), settings)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    marker = uuid4().hex
    try:
        import shlex
        import xml.etree.ElementTree as ET

        plugin = ROOT.parent / "plugins" / "qtcreator" / "dna"
        tool = ET.parse(plugin / "dna_dashboard.xml").getroot()
        lua = (plugin / "init.lua").read_text(encoding="utf8")
        assert "insertExtraToolBarWidget(TextEditor.Side.Right" in lua
        assert "onClicked = openDashboard" in lua
        assert 'Action.trigger("Tools.External.' + tool.attrib["id"] + '")' in lua
        args = tool.findtext("executable/arguments")
        for module in ["Widgets", "Quick"]:
            project = tmp_path / ("project " + uuid4().hex)
            project.mkdir()
            filename = project / "CMakeLists.txt"
            filename.write_text(f"find_package(Qt6 REQUIRED COMPONENTS {module})\n# {marker}")
            before = filename.read_bytes()
            assert args == 'dashboard-open --project "%{ActiveProject:Path}"'
            expanded = shlex.split(args.replace("%{ActiveProject:Path}", project.as_posix()))
            assert expanded[:2] == ["dashboard-open", "--project"]
            assert Path(expanded[2]) == project
            launcher.open_dashboard(Path(expanded[2]), settings, port=server.server_port)
            query = parse_qs(urlsplit(urls[-1]).query)
            pid, chat = query["project"][0], query["chat"][0]
            assert server.library.project(pid)["source_path"] == str(project)
            assert server.library.chat(chat)["project_id"] == pid
            assert not server.library.chat_resources(chat)["runs"]
            with _post(base + f"/api/projects/{pid}/analysis", {}) as response:
                facts = json.load(response)
            assert facts["classification"] == "Qt " + module
            assert facts["counts"]["analyzed"] == 1
            assert facts["evidence"][0]["file"] == filename.name
            assert marker not in json.dumps(facts)
            assert "evidence" not in server.library.project(pid)["compatibility"]
            assert filename.read_bytes() == before and list(project.iterdir()) == [filename]
        assert len(server.library.projects()) == 2 and not server.library.reports()
        # Only the simulated bridge is used. No application is started.
        source = tmp_path / "reviewed.csv"
        expected = uuid4().hex
        with source.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["requirement_id", "description", "instructions", "assertions"])
            writer.writerow(
                [
                    uuid4().hex,
                    "Compare output",
                    json.dumps([dict(action="click", target=uuid4().hex)]),
                    json.dumps(
                        [
                            dict(
                                target=uuid4().hex,
                                property="text",
                                operator="equals",
                                expected=expected,
                            )
                        ]
                    ),
                ]
            )
        with _post(
            base + "/api/requirements/preview", {"path": str(source), "project_id": pid}
        ) as response:
            preview = json.load(response)
        context_report = preview["application_context"]
        assert context_report["static_status"] in {"complete", "partial"}
        assert context_report["runtime_status"] == "not selected during preview"
        assert "available_tokens" in context_report
        with pytest.raises(HTTPError):
            _post(
                base + f"/api/chats/{chat}/attachments",
                {"path": str(source), "fingerprint": preview["fingerprint"]},
            )
        calls = []

        def probe(message):
            calls.append(message)
            if "steps" in message:
                assert expected not in json.dumps(message)
                return "OBSERVED", native_evidence(message, [expected])
            return "READY", dict(
                path=str(filename), stamp="mock", module=module, major="6", qt="mock"
            )

        monkeypatch.setattr(desktop, "_bridge", probe)
        payload = {
            "application": str(project),
            "requirements": str(source),
            "chat_id": chat,
            "project_id": pid,
            "trusted_application": True,
            "oracle_confirmed": True,
            "process_id": 1,
            "prompt": "Check reviewed instructions",
            "review_id": preview["review_id"],
            "requirements_fingerprint": preview["fingerprint"],
            "source_fingerprint": "0" * 64,
        }
        with pytest.raises(HTTPError):
            _post(base + "/api/runs", payload)
        assert not calls
        payload["source_fingerprint"] = preview["analysis"]["source_fingerprint"]
        with _post(base + "/api/runs", payload) as response:
            session = json.load(response)["session_id"]
        server._active_run.result(timeout=5)
        with urlopen(base + f"/api/chats/{chat}", timeout=5) as response:
            run = json.load(response)["runs"][0]
        assert run["status"] == "PASS" and run["requirement_results"][0]["actual"] == expected
        assert not list(server.library.data_root.rglob("*.csv"))
        assert filename.read_bytes() == before and list(project.iterdir()) == [filename]
        assert hashlib.sha256(source.read_bytes()).hexdigest() == preview["fingerprint"]
        assert marker.encode() not in server.library.database.read_bytes()
        assert not settings.workspace_dir.exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
    restarted = DashboardHTTPServer(("127.0.0.1", 0), settings)
    thread = threading.Thread(target=restarted.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(
            f"http://127.0.0.1:{restarted.server_port}/api/runs/{session}/report.pdf", timeout=5
        ) as response:
            pdf = response.read()
        assert pdf.startswith(b"%PDF") and expected.encode() in pdf and marker.encode() not in pdf
        assert len(calls) == 2
    finally:
        restarted.shutdown()
        restarted.server_close()
        thread.join(2)


@pytest.mark.usefixtures("internal_transport")
def test_review_local_proposal_is_consumed_once(dashboard_server, tmp_path, monkeypatch):
    from dna.llm.gateway import ModelGateway
    from dna.llm.models import ModelResponse
    from dna.services import desktop

    server, base = dashboard_server
    root = tmp_path / "transient"
    root.mkdir()
    project_file = root / "control.pro"
    project_file.write_text("QT += widgets")
    (root / "control.ui").write_text(
        '<ui><widget class="QMainWindow" name="mainWindow">'
        '<widget class="QWidget" name="panel"><widget class="QPushButton" name="updateView"/>'
        '<widget class="QLabel" name="stateView"/></widget></widget></ui>'
    )
    csv = tmp_path / "requirements.csv"
    csv.write_text(
        "requirement_id,description,expected\nR1,Click updateView and verify output,independent\n"
    )
    with _post(base + "/api/connect", {"application": str(root)}) as response:
        project = json.load(response)["project"]
    calls = []
    actions = []

    def generate(self, request, schema):
        calls.append(request.task)
        assert "independent" not in request.user_context
        if request.task == "requirement_analysis":
            content = {
                "results": [{"row": 2, "intent": "interaction", "needs_clarification": False}]
            }
            return ModelResponse(
                request_id=request.request_id,
                model=self.settings.llm_model,
                content=json.dumps(content),
                complete=True,
            ), schema.model_validate(content)
        return ModelResponse(
            request_id=request.request_id, model=self.settings.llm_model, content="", complete=True
        ), schema.model_validate(
            {
                "steps": [
                    {
                        "action": "click",
                        "target_ref": next(
                            r["ref"]
                            for r in json.loads(request.user_context)["controls"]
                            if r["actions"]
                        ),
                    }
                ],
                "observations": [
                    {
                        "property": "text",
                        "target_ref": next(
                            r["ref"]
                            for r in json.loads(request.user_context)["controls"]
                            if r["observations"]
                        ),
                    }
                ],
            }
        )

    def probe(message):
        if "steps" not in message:
            return "READY", dict(
                path=str(project_file), stamp="mock", module="Widgets", major="5", qt="mock"
            )
        actions.append(message)
        raise TimeoutError

    monkeypatch.setattr(ModelGateway, "generate", generate)
    monkeypatch.setattr(desktop, "_bridge", probe)
    monkeypatch.setattr(
        server, "model_status", lambda: {"state": "ready", "inference_verified": True}
    )
    args = {
        "path": str(csv),
        "project_id": project["project_id"],
        "use_ai": True,
        "prompt": "Verify the view",
    }
    with _post(base + "/api/requirements/preview", args) as response:
        preview = json.load(response)
    assert preview["model_calls"] == 2 and preview["analyzed"] == 1
    row = preview["requirements"][0]
    assert row["origin"] == "Qwen proposal" and row["assertions"][0]["expected"] == "independent"
    assert row["proposal_diagnostics"]["validation"] == "accepted"
    assert row["proposal_diagnostics"]["compiled_plan"]["output"] == "stateView"
    payload = {
        "application": str(root),
        "requirements": str(csv),
        "prompt": args["prompt"],
        "trusted_application": True,
        "oracle_confirmed": True,
        "process_id": 1,
        "review_id": preview["review_id"],
        "project_id": project["project_id"],
        "chat_id": project["default_chat"]["chat_id"],
        "requirements_fingerprint": preview["fingerprint"],
        "source_fingerprint": preview["analysis"]["source_fingerprint"],
    }
    with _post(base + "/api/runs", payload) as response:
        session = json.load(response)["session_id"]
    server._active_run.result(timeout=8)
    with pytest.raises(HTTPError):
        _post(base + "/api/runs", payload)
    final = server.library.summary(session)
    assert final["status"] == "UNKNOWN_OUTCOME"
    assert final["requirement_results"][0]["status"] == "UNKNOWN_OUTCOME"
    assert final["functional_report"]["local_inference"]["model_calls"] == 2
    assert len(actions) == 1 and calls == ["requirement_analysis", "desktop_steps"]
    assert "independent" not in json.dumps(actions)
    assert server.library.report_for_run(session)


@pytest.mark.usefixtures("internal_transport")
def test_typed_review_is_single_use_without_file(dashboard_server, tmp_path, monkeypatch):
    from dna.services import desktop

    server, base = dashboard_server
    project = tmp_path / "project"
    project.mkdir()
    source = project / "ui.pro"
    source.write_text("QT += widgets")
    with _post(base + "/api/connect", {"application": str(project)}) as r:
        selected = json.load(r)["project"]
    args = {"project_id": selected["project_id"], "prompt": "click refresh => status = updated"}
    with _post(base + "/api/requirements/preview", args) as r:
        preview = json.load(r)
    assert preview["path"] is None and preview["format"] == "Chat"
    assert preview["requirements"][0]["expected"] == "updated"
    payload = {
        **args,
        "application": str(project),
        "process_id": 5,
        "trusted_application": True,
        "oracle_confirmed": True,
        "source_fingerprint": preview["analysis"]["source_fingerprint"],
        "requirements_fingerprint": preview["fingerprint"],
        "chat_id": selected["default_chat"]["chat_id"],
    }
    calls = []

    def probe(request):
        calls.append(request)
        if "steps" in request:
            return "OBSERVED", native_evidence(request, ["updated"])
        return "READY", dict(path=str(source), stamp="mock", module="Widgets", major="5", qt="mock")

    monkeypatch.setattr(desktop, "_bridge", probe)
    with pytest.raises(HTTPError):
        _post(base + "/api/runs", payload)
    payload["review_id"] = preview["review_id"]
    for change in (
        {"prompt": "altered"},
        {"oracle_confirmed": False},
        {"trusted_application": False},
    ):
        with pytest.raises(HTTPError):
            _post(base + "/api/runs", {**payload, **change})
    assert not calls
    with _post(base + "/api/runs", payload) as r:
        session = json.load(r)["session_id"]
    server._active_run.result(timeout=8)
    summary = server.library.summary(session)
    assert summary["status"] == "PASS", summary
    assert summary["functional_report"]["requirement_source"] == "Chat"
    assert not list(server.library.data_root.rglob("*.csv"))
    with pytest.raises(HTTPError):
        _post(base + "/api/runs", payload)
    assert len(calls) == 2


def test_document_retention_and_cleanup_isolation(dashboard_server, tmp_path):
    from dna.requirements.documents import extract

    server, base = dashboard_server
    root = tmp_path / "selected"
    root.mkdir()
    (root / "project.pro").write_text("QT += widgets")
    with _post(base + "/api/connect", {"application": str(root)}) as response:
        project = json.load(response)["project"]
    first = project["default_chat"]["chat_id"]
    other = server.library.create_chat(project["project_id"], "Unrelated")["chat_id"]
    source = tmp_path / "check.md"
    source.write_text("click exact => display = reviewed")
    before = source.read_bytes()
    args = {"path": str(source), "fingerprint": extract(source).rows.fingerprint}
    with _post(
        base + "/api/requirements/preview",
        {"path": str(source), "project_id": project["project_id"]},
    ) as r:
        assert json.load(r)["format"] == "Markdown"
    with pytest.raises(HTTPError):
        _post(base + f"/api/chats/{first}/attachments", args)
    assert not list(server.library.data_root.rglob("*.md"))
    copies = []
    for chat in (first, other):
        with _post(base + f"/api/chats/{chat}/attachments", {**args, "retain": True}) as r:
            copies.append(Path(json.load(r)["stored_path"]))
    assert copies[0] != copies[1] and all(f.read_bytes() == before for f in copies)
    delete = Request(
        base + f"/api/chats/{first}",
        data=b'{"confirm":true}',
        headers={"Content-Type": "application/json"},
        method="DELETE",
    )
    with urlopen(delete, timeout=5) as response:
        assert response.status == 200
    assert not copies[0].exists()
    assert copies[1].read_bytes() == source.read_bytes() == before
    assert server.library.chat(other)["title"] == "Unrelated"


def test_all_rows_reach_dashboard_analysis(dashboard_server, tmp_path, monkeypatch):
    import csv

    from dna.llm.gateway import ModelGateway
    from dna.llm.models import ModelResponse

    server, base = dashboard_server
    project = tmp_path / "review"
    project.mkdir()
    (project / "panel.pro").write_text("QT += widgets")
    with _post(base + "/api/connect", {"application": str(project)}) as r:
        project_id = json.load(r)["project"]["project_id"]
    source = tmp_path / "mixed.csv"
    with source.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["requirement_id", "description", "expected", "instructions", "assertions"])
        writer.writerow(["a", "Value 10 should be displayed when Button 1 is clicked.", "", "", ""])
        writer.writerow(["b", "Show status", "independent", "", ""])
        writer.writerow(["c", "The application should work properly.", "", "", ""])
        writer.writerow(["d", "Unsupported gesture", "", '[{"action":"fly"}]', ""])
        writer.writerow(
            [
                "e",
                "Refresh",
                "",
                '[{"action":"click","target":"refresh"}]',
                json.dumps(
                    [
                        dict(
                            target="status",
                            property="text",
                            operator="equals",
                            expected="independent",
                        )
                    ]
                ),
            ]
        )
        for key in "fghi":
            writer.writerow([key, "Inspect " + key, "", "", ""])
    submitted = []

    def generate(self, request, schema):
        assert request.task == "requirement_analysis"
        decoded = json.loads(request.user_context)
        rows = decoded["requirements"] if isinstance(decoded, dict) else decoded
        if isinstance(decoded, dict):
            assert decoded["application_context_is_untrusted_data"] is True
        submitted.extend(rows)
        content = {
            "results": [
                dict(row=row["row"], intent="unclear", needs_clarification=True)
                for row in reversed(rows)
            ]
        }
        return ModelResponse(
            request_id=request.request_id,
            model=self.settings.llm_model,
            content=json.dumps(content),
            complete=True,
        ), schema.model_validate(content)

    monkeypatch.setattr(ModelGateway, "generate", generate)
    monkeypatch.setattr(
        server, "model_status", lambda: dict(state="ready", inference_verified=True)
    )
    with _post(
        base + "/api/requirements/preview", {"project_id": project_id, "path": str(source)}
    ) as r:
        preview = json.load(r)
    rows = preview["requirements"]
    assert preview["analyzed"] == len(rows) == 9
    assert [item["requirement_id"] for item in submitted] == list("abcdefghi")
    assert "Button 1" in submitted[0]["description"]
    assert all(
        row["qwen"]["qwen_analysis_completed"] and row["qwen"]["finding"]["row"] == i
        for i, row in enumerate(rows, 2)
    )
    assert rows[0]["expected"] == "10"
    assert rows[0]["interpretation"]["oracle_validation"] == "VALIDATED"
    assert rows[0]["can_apply_missing_steps"] and not rows[0]["needs_clarification"]
    assert rows[0]["adapter_status"] == "BLOCKED"
    for index in (2, 3):
        assert rows[index]["adapter_status"] == "BLOCKED" and rows[index]["expected"] is None
    assert rows[4]["assertions"][0]["expected"] == "independent"
    assert not server._live
