"""Loopback-only dashboard API that delegates runs to the testing service."""

import asyncio
import ipaddress
import json
import mimetypes
import threading
import tkinter
import webbrowser
from concurrent.futures import Future, ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import filedialog
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from pydantic import Field, ValidationError, field_validator

from dna.analysis.models import RequestSecurity, RequirementScope, TestingRequest
from dna.core.config import Settings
from dna.core.exceptions import PathValidationError
from dna.reporting.pdf_reporter import render_testing_report_pdf
from dna.security.path_guard import ensure_within
from dna.services import testing as testing_service
from dna.testing.models import StrictModel

_STATIC_ROOT = Path(__file__).with_name("static").resolve()
_MAX_BODY_BYTES = 64 * 1024
_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class DashboardRunRequest(StrictModel):
    application: Path
    requirements: Path
    prompt: str = Field(min_length=1, max_length=8000)
    trusted_application: bool

    @field_validator("application", "requirements")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("Selected paths must be absolute")
        return value


class DashboardConnectRequest(StrictModel):
    application: Path

    @field_validator("application")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("Selected application path must be absolute")
        return value


class DashboardPickerRequest(StrictModel):
    kind: Literal["application", "requirements"]


def _loopback_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
        return address.is_loopback
    except ValueError:
        return host.lower() in _ALLOWED_HOSTS


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], settings: Settings) -> None:
        if not _loopback_host(address[0]):
            raise ValueError("The DNA dashboard can only bind to a loopback address")
        self.settings = settings
        self.run_executor = ThreadPoolExecutor(
            max_workers=settings.agent_max_gui_workers, thread_name_prefix="dna-dashboard-run"
        )
        self._run_lock = threading.Lock()
        self._active_run: Future[None] | None = None
        super().__init__(address, DashboardRequestHandler)

    def server_close(self) -> None:
        super().server_close()
        self.run_executor.shutdown(wait=False, cancel_futures=False)


class DashboardRequestHandler(BaseHTTPRequestHandler):
    server: DashboardHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        # Avoid logging prompt text, paths, and query values.
        print(f"DNA dashboard {self.client_address[0]}: {format % args}")

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        if not self._valid_host():
            self._json(
                HTTPStatus.FORBIDDEN, {"error": "Dashboard accepts loopback Host headers only"}
            )
            return
        if parsed.path == "/":
            self._static("index.html")
        elif parsed.path.startswith("/static/"):
            self._static(unquote(parsed.path.removeprefix("/static/")))
        elif parsed.path == "/api/health":
            self._json(HTTPStatus.OK, {"status": "ready", "local_only": True})
        elif parsed.path.startswith("/api/runs/"):
            self._get_run(parsed.path)
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})

    def do_POST(self) -> None:
        if not self._valid_host() or not self._valid_origin():
            self._json(
                HTTPStatus.FORBIDDEN, {"error": "Dashboard requests must be same-origin and local"}
            )
            return
        try:
            payload = self._read_json()
            if self.path == "/api/connect":
                self._connect(payload)
            elif self.path == "/api/pick":
                self._pick(payload)
            elif self.path == "/api/runs":
                self._start_run(payload)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
        except (PathValidationError, ValidationError, ValueError, OSError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:500]})
        except Exception as exc:
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"Dashboard operation failed ({type(exc).__name__})"},
            )

    def _valid_host(self) -> bool:
        host = self.headers.get("Host", "")
        parsed = urlsplit(f"//{host}")
        if (
            parsed.username
            or parsed.password
            or not parsed.hostname
            or not _loopback_host(parsed.hostname)
        ):
            return False
        try:
            return parsed.port in {None, self.server.server_port}
        except ValueError:
            return False

    def _valid_origin(self) -> bool:
        if self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
            return False
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urlsplit(origin)
        if parsed.scheme != "http" or not parsed.hostname or not _loopback_host(parsed.hostname):
            return False
        try:
            return parsed.port in {None, self.server.server_port}
        except ValueError:
            return False

    def _read_json(self) -> dict[str, Any]:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("Content-Type must be application/json")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if size <= 0 or size > _MAX_BODY_BYTES:
            raise ValueError("Request body must be between 1 byte and 64 KiB")
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError("JSON request body must be an object")
        return value

    def _connect(self, payload: dict[str, Any]) -> None:
        request_data = DashboardConnectRequest.model_validate(payload)
        request = TestingRequest(
            session_id=f"dashboard_{uuid4().hex}",
            application=request_data.application,
            prompt="Inspect selected application",
            scope=RequirementScope.ANALYSIS_ONLY,
            mode="analysis",
        )
        analysis = testing_service.inspect_application(request, self.server.settings)
        supported = bool(analysis.supported_adapters) and not analysis.unsupported_reasons
        self._json(
            HTTPStatus.OK if supported else HTTPStatus.UNPROCESSABLE_ENTITY,
            {
                "connected": supported,
                "application": str(analysis.root),
                "application_id": analysis.application_id,
                "classification": analysis.classification,
                "build_systems": list(analysis.build_systems),
                "adapters": list(analysis.supported_adapters),
                "widgets": len(analysis.widgets),
                "modules": [module.module_id for module in analysis.modules],
                "limitations": list(analysis.unsupported_reasons),
            },
        )

    def _pick(self, payload: dict[str, Any]) -> None:
        request = DashboardPickerRequest.model_validate(payload)
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            selected = (
                filedialog.askdirectory(parent=root, title="Select a Qt application folder")
                if request.kind == "application"
                else filedialog.askopenfilename(
                    parent=root,
                    title="Select requirements CSV",
                    filetypes=(("CSV files", "*.csv"), ("All files", "*.*")),
                )
            )
        finally:
            root.destroy()
        self._json(HTTPStatus.OK, {"path": selected or None})

    def _start_run(self, payload: dict[str, Any]) -> None:
        data = DashboardRunRequest.model_validate(payload)
        if not data.trusted_application:
            self._json(
                HTTPStatus.FORBIDDEN,
                {"error": "Confirm that you trust this local application before native execution"},
            )
            return
        if data.requirements.suffix.lower() != ".csv":
            raise ValueError("Requirements input must be a CSV file")
        request = TestingRequest(
            session_id=f"dashboard_{uuid4().hex}",
            application=data.application,
            requirements=data.requirements,
            prompt=data.prompt,
            scope=RequirementScope.REQUIREMENTS,
            mode="requirements",
            security=RequestSecurity(trusted_application=True),
        )
        with self.server._run_lock:
            if self.server._active_run is not None and not self.server._active_run.done():
                self._json(HTTPStatus.CONFLICT, {"error": "A dashboard run is already active"})
                return
            initial = testing_service.create_testing_run(request, self.server.settings)
            self.server._active_run = self.server.run_executor.submit(self._execute_run, request)
        self._json(
            HTTPStatus.ACCEPTED,
            {
                "session_id": initial.session_id,
                "status": "RUNNING",
                "created_at": initial.created_at.isoformat(),
            },
        )

    def _execute_run(self, request: TestingRequest) -> None:
        try:
            asyncio.run(
                testing_service.execute_testing_run(
                    request,
                    self.server.settings,
                    progress_callback=lambda _event: None,
                )
            )
        except Exception:
            # The existing service persists terminal and unknown-outcome states.
            return

    def _get_run(self, path: str) -> None:
        parts = path.strip("/").split("/")
        if len(parts) not in {3, 4}:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
            return
        session_id = parts[2]
        try:
            if len(parts) == 3:
                self._json(
                    HTTPStatus.OK, testing_service.get_run_status(self.server.settings, session_id)
                )
                return
            if parts[3] == "events":
                self._json(
                    HTTPStatus.OK,
                    {"events": testing_service.get_run_events(self.server.settings, session_id)},
                )
                return
            if parts[3] == "report.pdf":
                report = testing_service.get_report_data(self.server.settings, session_id)
                if report.get("status") in {"RUNNING", "NOT_RUN", "UNKNOWN_OUTCOME", "CANCELLED"}:
                    self._json(
                        HTTPStatus.CONFLICT,
                        {"error": "A reconciled completed report is not available"},
                    )
                    return
                if not report.get("functional_report"):
                    self._json(
                        HTTPStatus.CONFLICT, {"error": "Run has no completed requirement report"}
                    )
                    return
                body = render_testing_report_pdf(report)
                filename = f"dna-report-{session_id}.pdf"
                self._bytes(
                    HTTPStatus.OK,
                    body,
                    "application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
                return
            if len(parts) == 4 and parts[3].startswith("evidence-"):
                self._get_evidence(session_id, parts[3])
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
        except FileNotFoundError as exc:
            self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)[:300]})
        except (PathValidationError, ValueError, OSError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:300]})

    def _get_evidence(self, session_id: str, token: str) -> None:
        try:
            index = int(token.removeprefix("evidence-"))
        except ValueError:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Evidence was not found"})
            return
        record = testing_service.get_report_data(self.server.settings, session_id)
        report = record.get("functional_report") or {}
        rows = report.get("requirement_results", [])
        references = [
            str(reference) for row in rows for reference in row.get("evidence_reference", [])
        ]
        if index < 0 or index >= len(references):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Evidence was not found"})
            return
        workspace = Path(str(report.get("artifacts", {}).get("workspace", ""))).resolve(strict=True)
        evidence = ensure_within(Path(references[index]).resolve(strict=True), workspace)
        if evidence.suffix.lower() != ".xml" or not evidence.is_file():
            self._json(HTTPStatus.NOT_FOUND, {"error": "Evidence was not found"})
            return
        self._bytes(
            HTTPStatus.OK,
            evidence.read_bytes(),
            "application/xml",
            headers={"Content-Disposition": f'attachment; filename="{evidence.name}"'},
        )

    def _static(self, name: str) -> None:
        target = (_STATIC_ROOT / name).resolve()
        try:
            ensure_within(target, _STATIC_ROOT)
            if not target.is_file():
                raise FileNotFoundError
            mime_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            self._bytes(HTTPStatus.OK, target.read_bytes(), mime_type)
        except (PathValidationError, ValueError, OSError, FileNotFoundError):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Static asset was not found"})

    def _json(self, status: HTTPStatus, value: object) -> None:
        body = json.dumps(value, default=str, ensure_ascii=False).encode("utf-8")
        self._bytes(status, body, "application/json; charset=utf-8")

    def _bytes(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'",
        )
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


def serve_dashboard(
    settings: Settings,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Serve the dashboard on loopback until interrupted by the operator."""
    server = DashboardHTTPServer((host, port), settings)
    address, actual_port = server.server_address[:2]
    url = f"http://{str(address)}:{actual_port}/"
    print(f"DNA dashboard available at {url}; press Ctrl+C to stop")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("Stopping DNA dashboard")
    finally:
        server.shutdown()
        server.server_close()
