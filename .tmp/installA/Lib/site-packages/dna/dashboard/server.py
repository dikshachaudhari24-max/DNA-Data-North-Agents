"""Loopback-only dashboard API that delegates runs to the testing service."""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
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
from dna.dashboard.library import DashboardLibrary, dashboard_settings
from dna.llm.gateway import ModelGateway
from dna.reporting.pdf_reporter import render_testing_report_pdf
from dna.requirements.loader import load_requirements
from dna.security.path_guard import ensure_within
from dna.services import testing as testing_service
from dna.testing.models import StrictModel

_STATIC_ROOT = Path(__file__).with_name("static").resolve()
_MAX_BODY_BYTES = 64 * 1024
_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
_MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
_MODEL_PULL_TIMEOUT = 1800
_WINGET_INSTALL_TIMEOUT = 1800
_MODEL_SIZE_ESTIMATES = {"qwen3.5:4b-q4_K_M": 3_300_000_000}


class DashboardRunRequest(StrictModel):
    application: Path
    requirements: Path
    prompt: str = Field(min_length=1, max_length=8000)
    trusted_application: bool
    requirements_fingerprint: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")
    attachment_id: str | None = Field(default=None, min_length=32, max_length=32)
    project_id: str | None = Field(default=None, min_length=32, max_length=32)
    chat_id: str | None = Field(default=None, min_length=32, max_length=32)

    @field_validator("application", "requirements")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("Selected paths must be absolute")
        return value


class DashboardPickerRequest(StrictModel):
    kind: Literal["application", "requirements"]


class DashboardRequirementsPreviewRequest(StrictModel):
    path: Path

    @field_validator("path")
    @classmethod
    def require_local_csv(cls, value: Path) -> Path:
        if not value.is_absolute() or value.suffix.lower() != ".csv" or not value.is_file():
            raise ValueError("Requirements preview needs an existing local CSV file")
        return value


class DashboardProjectRequest(StrictModel):
    application: Path

    @field_validator("application")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("Selected application path must be absolute")
        return value


class DashboardNameRequest(StrictModel):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be blank")
        return value


class DashboardChatRequest(StrictModel):
    project_id: str = Field(min_length=32, max_length=32)
    title: str = Field(default="New chat", min_length=1, max_length=120)


class DashboardMessageRequest(StrictModel):
    content: str = Field(min_length=1, max_length=8000)
    attachment: str | None = Field(default=None, max_length=4096)

    @field_validator("content")
    @classmethod
    def trim_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message cannot be blank")
        return value


class DashboardAttachmentRequest(StrictModel):
    path: Path
    fingerprint: str = Field(pattern=r"^[a-fA-F0-9]{64}$")

    @field_validator("path")
    @classmethod
    def require_local_file(cls, value: Path) -> Path:
        if not value.is_absolute() or not value.is_file() or value.suffix.lower() != ".csv":
            raise ValueError("Only an existing local requirements CSV can be attached")
        return value


class DashboardModelSetupRequest(StrictModel):
    action: Literal["install_ollama", "download_model", "verify_model"]
    confirmed: bool


class DashboardConfirmRequest(StrictModel):
    confirm: bool


class CreatorHandoffRequest(StrictModel):
    application: Path

    @field_validator("application")
    @classmethod
    def require_absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("Qt Creator project root must be an absolute path")
        if not value.is_dir():
            raise ValueError("Qt Creator project root must be an existing directory")
        return value


def _loopback_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
        return address.is_loopback
    except ValueError:
        return host.lower() in _ALLOWED_HOSTS


def _has_reportable_outcomes(record: dict[str, Any]) -> bool:
    roadmap = record.get("roadmap") or {}
    return bool(
        record.get("functional_report")
        or record.get("requirement_results")
        or roadmap.get("requirement_accounting")
    )


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], settings: Settings) -> None:
        if not _loopback_host(address[0]):
            raise ValueError("The DNA dashboard can only bind to a loopback address")
        self.settings = dashboard_settings(settings)
        self.library = DashboardLibrary(self.settings)
        self.handoff_token_path = self.library.root / "creator_handoff.token"
        if self.handoff_token_path.exists():
            self.handoff_token = self.handoff_token_path.read_text(encoding="ascii").strip()
            if len(self.handoff_token) != 64:
                raise ValueError("Qt Creator handoff token file is invalid")
        else:
            self.handoff_token = secrets.token_hex(32)
            self.handoff_token_path.write_text(self.handoff_token, encoding="ascii")
        self.run_executor = ThreadPoolExecutor(
            max_workers=settings.agent_max_gui_workers, thread_name_prefix="dna-dashboard-run"
        )
        self.model_setup_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="dna-dashboard-model"
        )
        self._run_lock = threading.Lock()
        self._report_lock = threading.Lock()
        self._model_lock = threading.RLock()
        self._active_run: Future[None] | None = None
        self._model_status: dict[str, Any] = {
            "state": "checking",
            "configured_model": self.settings.llm_model,
            "estimated_download_bytes": _MODEL_SIZE_ESTIMATES.get(self.settings.llm_model),
            "installer_available": bool(os.name == "nt" and shutil.which("winget")),
            "message": "Checking the local Ollama service and configured model.",
        }
        self._model_setup: dict[str, Any] = {"setup_state": "idle"}
        self._model_check: Future[None] | None = None
        self._refresh_model_status_async()
        super().__init__(address, DashboardRequestHandler)

    def server_close(self) -> None:
        super().server_close()
        self.run_executor.shutdown(wait=False, cancel_futures=False)
        self.model_setup_executor.shutdown(wait=False, cancel_futures=False)

    def model_status(self) -> dict[str, Any]:
        with self._model_lock:
            if self._model_setup.get("setup_state") in {"setup_in_progress", "verifying"}:
                return {**self._model_status, **self._model_setup}
            if self._model_check and not self._model_check.done():
                return {**self._model_status, **self._model_setup}
            if time.monotonic() - self._model_status.get("checked_monotonic", 0) > 15:
                self._refresh_model_status_async()
            return {**self._model_status, **self._model_setup}

    def _refresh_model_status_async(self) -> None:
        with self._model_lock:
            if self._model_check and not self._model_check.done():
                return
            self._model_status.setdefault("state", "checking")

            self._model_check = self.model_setup_executor.submit(self._refresh_model_status)

    def _refresh_model_status(self) -> None:
        try:
            raw = ModelGateway(self.settings).status().model_dump(mode="json")
            if not self.settings.security_local_only or not raw.get("dna_cloud_routes_disabled"):
                state = "setup_failed"
                message = "DNA local-only inference policy is not enabled; model setup is blocked."
            elif not raw.get("server_available") and not raw.get("executable_path"):
                state = "ollama_not_found"
                message = "Ollama is unavailable and its executable was not found on PATH."
            elif not raw.get("server_available"):
                state = "ollama_unavailable"
                message = "Ollama is unavailable at the configured local endpoint."
            elif not raw.get("sdk_available") or not raw.get("sdk_reachable"):
                state = "sdk_unavailable"
                message = raw.get("warning") or "Repair the Ollama SDK in DNA's Python environment."
            elif not raw.get("model_available"):
                state = "model_missing"
                message = f"The configured local model is not installed: {self.settings.llm_model}."
            elif not self._model_status.get("inference_verified"):
                state = "unverified"
                message = "Model installed. Verify local inference to check readiness."
            else:
                raw["inference_verified"] = True
                state = "ready"
                message = f"The configured local model is ready: {self.settings.llm_model}."
            raw.update(
                {
                    "state": state,
                    "configured_model": self.settings.llm_model,
                    "estimated_download_bytes": _MODEL_SIZE_ESTIMATES.get(self.settings.llm_model),
                    "installer_available": bool(os.name == "nt" and shutil.which("winget")),
                    "message": message,
                    "checked_monotonic": time.monotonic(),
                }
            )
        except Exception as exc:
            raw = {
                "state": "setup_failed",
                "configured_model": self.settings.llm_model,
                "estimated_download_bytes": _MODEL_SIZE_ESTIMATES.get(self.settings.llm_model),
                "installer_available": bool(os.name == "nt" and shutil.which("winget")),
                "message": f"Local model status check failed ({type(exc).__name__}).",
                "checked_monotonic": time.monotonic(),
            }
        with self._model_lock:
            self._model_status = raw
            if self._model_setup.get("setup_state") not in {"setup_in_progress", "verifying"}:
                self._model_setup = {"setup_state": "idle"}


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
            self._json(
                HTTPStatus.OK,
                {
                    "status": "ready",
                    "local_only": True,
                    "provider": self.server.settings.llm_provider,
                    "model": self.server.settings.llm_model,
                },
            )
        elif parsed.path == "/api/model/status":
            if "refresh" in parsed.query:
                self.server._refresh_model_status_async()
            self._json(HTTPStatus.OK, self.server.model_status())
        elif parsed.path == "/api/library":
            self._library()
        elif re.fullmatch(r"/api/chats/[0-9a-f]{32}/attachments/[0-9a-f]{32}", parsed.path):
            try:
                self._get_chat_attachment(parsed.path)
            except (PathValidationError, ValueError, OSError) as exc:
                self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)[:300]})
        elif parsed.path.startswith("/api/chats/"):
            try:
                self._get_chat(parsed.path)
            except ValueError as exc:
                self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)[:300]})
        elif parsed.path.startswith("/api/reports/"):
            try:
                self._get_report(parsed.path)
            except (PathValidationError, ValueError, OSError) as exc:
                self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)[:300]})
        elif parsed.path.startswith("/api/runs/"):
            self._get_run(parsed.path)
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})

    def do_POST(self) -> None:
        try:
            payload = self._read_json()
            if not self._valid_host() or not self._valid_origin():
                self._json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "Dashboard requests must be same-origin and local"},
                )
                return
            if self.path == "/api/connect":
                self._connect(payload)
            elif self.path == "/api/projects":
                self._connect(payload)
            elif self.path == "/api/pick":
                self._pick(payload)
            elif self.path == "/api/requirements/preview":
                self._preview_requirements(payload)
            elif self.path == "/api/runs":
                self._start_run(payload)
            elif self.path == "/api/chats":
                self._create_chat(payload)
            elif self.path == "/api/creator/handoff":
                self._creator_handoff(payload)
            elif self.path == "/api/model/setup":
                self._start_model_setup(payload)
            elif re.fullmatch(r"/api/chats/[0-9a-f]{32}/attachments", self.path):
                self._save_chat_attachment(payload, self.path)
            elif self.path.startswith("/api/chats/") and self.path.endswith("/messages"):
                self._add_message(payload)
            elif self.path.startswith("/api/projects/") and self.path.endswith("/select"):
                self._select_project(self.path)
            elif self.path.startswith("/api/projects/") and self.path.endswith("/logs/delete"):
                self._delete_project_logs(payload, self.path)
            elif self.path.startswith("/api/reports/") and self.path.endswith("/delete"):
                self._delete_report(payload, self.path)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
        except (PathValidationError, ValidationError, ValueError, OSError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:500]})
        except Exception as exc:
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"Dashboard operation failed ({type(exc).__name__})"},
            )

    def do_PATCH(self) -> None:
        self._mutate(self._patch)

    def do_DELETE(self) -> None:
        self._mutate(self._delete)

    def _mutate(self, operation: Any) -> None:
        try:
            payload = self._read_json()
            if not self._valid_host() or not self._valid_origin():
                self._json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "Dashboard requests must be same-origin and local"},
                )
                return
            operation(payload)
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
        request_data = DashboardProjectRequest.model_validate(payload)
        request = TestingRequest(
            session_id=f"dashboard_{uuid4().hex}",
            application=request_data.application,
            prompt="Inspect selected application",
            scope=RequirementScope.ANALYSIS_ONLY,
            mode="analysis",
        )
        analysis = testing_service.inspect_application(request, self.server.settings)
        supported = bool(analysis.supported_adapters) and not analysis.unsupported_reasons
        project = self.server.library.add_project(
            analysis.root,
            {
                "supported": supported,
                "classification": analysis.classification,
                "build_systems": list(analysis.build_systems),
                "adapters": list(analysis.supported_adapters),
                "limitations": list(analysis.unsupported_reasons),
            },
        )
        project["default_chat"] = self.server.library.ensure_default_chat(project["project_id"])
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
                "project": project,
            },
        )

    def _start_model_setup(self, payload: dict[str, Any]) -> None:
        request = DashboardModelSetupRequest.model_validate(payload)
        if not request.confirmed:
            self._json(HTTPStatus.FORBIDDEN, {"error": "Explicit setup confirmation is required"})
            return
        current = self.server.model_status()
        if request.action == "download_model" and current.get("state") == "ollama_unavailable":
            raise ValueError(
                "Install and start Ollama locally before downloading the configured model"
            )
        if request.action == "install_ollama" and os.name != "nt":
            raise ValueError(
                "Automatic Ollama setup is supported only on Windows; use the official installer"
            )
        if request.action == "install_ollama" and not shutil.which("winget"):
            raise ValueError(
                "WinGet is not available. Install Ollama from the official Windows download page, "
                "then retry."
            )
        with self.server._model_lock:
            if self.server._model_setup.get("setup_state") in {"setup_in_progress", "verifying"}:
                self._json(
                    HTTPStatus.CONFLICT, {"error": "A model setup operation is already active"}
                )
                return
            self.server._model_setup = {
                "setup_state": "setup_in_progress",
                "operation_id": uuid4().hex,
                "action": request.action,
                "progress": "Starting the confirmed local setup action.",
                "started_at": time.time(),
                "error": None,
            }
            future = self.server.model_setup_executor.submit(self._run_model_setup, request.action)
            self.server._model_check = future
        self._json(HTTPStatus.ACCEPTED, self.server.model_status())

    def _model_progress(
        self, *, state: str | None = None, message: str, error: str | None = None
    ) -> None:
        with self.server._model_lock:
            self.server._model_setup.update({"progress": message, "message": message})
            if state:
                self.server._model_setup["setup_state"] = state
            if error:
                self.server._model_setup["error"] = error

    def _run_model_setup(self, action: str) -> None:
        try:
            if action == "install_ollama":
                winget = shutil.which("winget")
                if not winget:
                    raise RuntimeError("WinGet is no longer available")
                self._model_progress(
                    message="Installing Ollama from the verified WinGet package source."
                )
                self._run_setup_process(
                    [
                        winget,
                        "install",
                        "--id",
                        "Ollama.Ollama",
                        "--exact",
                        "--source",
                        "winget",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                        "--silent",
                    ],
                    _WINGET_INSTALL_TIMEOUT,
                )
                self._model_progress(
                    state="verifying", message="Checking whether local Ollama is ready."
                )
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    self.server._refresh_model_status()
                    if self.server._model_status.get("server_available"):
                        break
                    time.sleep(1)
                if not self.server._model_status.get("server_available"):
                    raise RuntimeError(
                        "Ollama installed, but its local service is not reachable yet. "
                        "Start Ollama and retry."
                    )
                self._finish_model_setup(
                    "idle",
                    "Ollama is available. Check the model status and download the configured "
                    "model if needed.",
                )
                return

            if not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", self.server.settings.llm_model
            ):
                raise RuntimeError("Configured model tag contains unsupported characters")
            if action == "download_model" and not shutil.which("ollama"):
                raise RuntimeError("The local ollama executable was not found on PATH")
            current = ModelGateway(self.server.settings).status()
            if not current.server_available:
                raise RuntimeError("Ollama is unavailable at the configured local endpoint")
            if action == "verify_model" and not current.model_available:
                raise RuntimeError("Install the configured model before verifying inference")
            if not current.model_available:
                self._model_progress(
                    message=(
                        f"Downloading exact configured model {self.server.settings.llm_model}; "
                        "no alternate model will be used."
                    )
                )
                self._run_setup_process(
                    [shutil.which("ollama") or "ollama", "pull", self.server.settings.llm_model],
                    _MODEL_PULL_TIMEOUT,
                )
            self._model_progress(
                state="verifying",
                message=(
                    "Verifying the configured model with DNA's model-status and model-test "
                    "services."
                ),
            )
            status = ModelGateway(self.server.settings).status()
            if not status.model_available:
                raise RuntimeError(
                    status.warning or "The exact configured model is still unavailable"
                )
            from dna.intelligence.planner import AIRequirementPlanner

            verification = AIRequirementPlanner(self.server.settings).test_inference()
            if (
                verification.get("status") != "PASS"
                or verification.get("actual_model") != self.server.settings.llm_model
            ):
                raise RuntimeError(
                    str(
                        verification.get("error")
                        or "Configured model inference verification failed"
                    )
                )
            with self.server._model_lock:
                self.server._model_status = {
                    **status.model_dump(mode="json"),
                    "state": "ready",
                    "configured_model": self.server.settings.llm_model,
                    "estimated_download_bytes": _MODEL_SIZE_ESTIMATES.get(
                        self.server.settings.llm_model
                    ),
                    "installer_available": bool(os.name == "nt" and shutil.which("winget")),
                    "message": f"Local inference verified for {self.server.settings.llm_model}.",
                    "checked_monotonic": time.monotonic(),
                    "model_test": verification,
                    "inference_verified": True,
                }
            self._finish_model_setup(
                "ready", "Exact configured model passed DNA's local inference test."
            )
        except Exception as exc:
            with self.server._model_lock:
                self.server._model_status["inference_verified"] = False
            self._finish_model_setup(
                "setup_failed",
                f"Setup failed ({type(exc).__name__}): {exc}",
                error=f"{type(exc).__name__}: {exc}",
            )

    def _run_setup_process(self, command: list[str], timeout: int) -> None:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=False,
            creationflags=flags,
            env={**os.environ, "OLLAMA_HOST": self.server.settings.llm_base_url},
        )
        output: queue.Queue[str | None] = queue.Queue()

        def read_output() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                output.put(line.rstrip()[:500])
            output.put(None)

        threading.Thread(target=read_output, daemon=True, name="dna-setup-output").start()
        deadline = time.monotonic() + timeout
        ended = False
        while time.monotonic() < deadline:
            try:
                line = output.get(timeout=0.5)
                if line is None:
                    ended = True
                elif line:
                    self._model_progress(message=line)
            except queue.Empty:
                pass
            code = process.poll()
            if code is not None and ended:
                if code != 0:
                    raise RuntimeError(f"Setup command exited with status {code}")
                return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        raise TimeoutError(f"Setup command exceeded its {timeout}-second limit")

    def _finish_model_setup(self, state: str, message: str, *, error: str | None = None) -> None:
        with self.server._model_lock:
            self.server._model_setup.update(
                {
                    "setup_state": state,
                    "message": message,
                    "progress": message,
                    "error": error,
                    "finished_at": time.time(),
                }
            )

    def _creator_handoff(self, payload: dict[str, Any]) -> None:
        supplied = self.headers.get("Authorization", "")
        candidate = supplied.removeprefix("Bearer ")
        if not hmac.compare_digest(candidate, self.server.handoff_token):
            self._json(HTTPStatus.FORBIDDEN, {"error": "Qt Creator handoff token is invalid"})
            return
        request_data = CreatorHandoffRequest.model_validate(payload)
        self._connect({"application": str(request_data.application)})

    def _library(self) -> None:
        selected = self.server.library.get_selected_project()
        loaded_projects = self.server.library.projects()
        for project in loaded_projects:
            for run in project["runs"]:
                status = self._sync_run(run["session_id"])
                if status:
                    counts = {"passed": 0, "failed": 0, "blocked": 0, "unresolved": 0}
                    rows = status.get("requirement_results") or []
                    for row in rows:
                        verdict = str(row.get("status", "UNRESOLVED")).upper()
                        key = {"PASS": "passed", "FAIL": "failed", "BLOCKED": "blocked"}.get(
                            verdict, "unresolved"
                        )
                        counts[key] += 1
                    accounting = status.get("roadmap", {}).get("requirement_accounting", {})
                    declared = len(accounting)
                    counts["unresolved"] += max(0, declared - sum(counts.values()))
                    run["counts"] = counts
                    run["status"] = str(status.get("status", run["status"]))
        projects = self.server.library.projects()
        enriched = {project["project_id"]: project for project in projects}
        for original in loaded_projects:
            if original["project_id"] in enriched:
                enriched[original["project_id"]]["runs"] = original["runs"]
        self._json(
            HTTPStatus.OK,
            {
                "selected_project_id": selected,
                "projects": list(enriched.values()),
                "reports": self.server.library.reports(),
            },
        )

    def _sync_run(self, session_id: str) -> dict[str, Any] | None:
        try:
            status = testing_service.get_run_status(self.server.settings, session_id)
            state = str(status.get("status", "UNKNOWN_OUTCOME"))
            self.server.library.update_run(session_id, state)
            record = testing_service.get_report_data(self.server.settings, session_id)
            if state not in {"RUNNING", "PENDING", "NOT_RUN"} and _has_reportable_outcomes(record):
                self._retain_report(session_id, record)
            return status
        except (FileNotFoundError, ValueError, PathValidationError):
            return None

    def _retain_report(self, session_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self.server._report_lock:
            existing = self.server.library.report_for_run(session_id)
            if existing:
                target = Path(existing["pdf_path"]).resolve(strict=True)
                root = self.server.library.data_root.resolve(strict=True)
                if root not in target.parents or target.suffix.lower() != ".pdf":
                    raise ValueError("Saved report path is outside DNA's data directory")
                return existing
            run = self.server.library.run(session_id)
            chat_id = str(run["chat_id"] or "")
            if not chat_id:
                raise ValueError("Saved reports must belong to a retained conversation")
            report_root = self.server.library.chat_root(chat_id) / "reports"
            report_root.mkdir(parents=True, exist_ok=True)
            target = ensure_within(report_root / f"{session_id}.pdf", report_root)
            body = render_testing_report_pdf(record)
            temporary = target.with_suffix(".pdf.part")
            temporary.write_bytes(body)
            temporary.replace(target)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            report = self.server.library.add_report(
                session_id=session_id, pdf_path=target, sha256=digest, chat_id=chat_id
            )
            self.server.library.add_message_once(
                chat_id,
                "assistant",
                f"Run {record.get('status', 'UNKNOWN_OUTCOME').lower()}. "
                "Saved PDF report attached.",
                report["report_id"],
            )
            return report

    def _get_chat(self, path: str) -> None:
        parts = path.strip("/").split("/")
        if len(parts) != 3:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
            return
        chat = self.server.library.chat(parts[2])
        runs = [
            run
            for project in self.server.library.projects()
            for run in project["runs"]
            if run.get("chat_id") == parts[2]
        ]
        for run in runs:
            status = self._sync_run(run["session_id"])
            if status:
                report_id = next(
                    (
                        item["report_id"]
                        for item in self.server.library.reports()
                        if item["session_id"] == run["session_id"]
                    ),
                    None,
                )
                run.update(
                    {
                        "status": status.get("status", run["status"]),
                        "requirement_results": status.get("requirement_results", []),
                        "events": status.get("events", []),
                        "report_id": report_id,
                    }
                )
        chat = self.server.library.chat(parts[2])
        self._json(HTTPStatus.OK, {"chat": chat, "runs": runs})

    def _get_chat_attachment(self, path: str) -> None:
        parts = path.strip("/").split("/")
        chat_id, attachment_id = parts[2], parts[4]
        attachment = self.server.library.attachment(attachment_id)
        if attachment["chat_id"] != chat_id:
            raise ValueError("Attachment does not belong to this chat")
        stored = Path(attachment["stored_path"]).resolve(strict=True)
        root = self.server.library.chat_root(chat_id).resolve(strict=True)
        if root not in stored.parents or not stored.is_file():
            raise ValueError("Attachment is outside the DNA chat store")
        data = stored.read_bytes()
        if hashlib.sha256(data).hexdigest() != attachment["sha256"]:
            raise ValueError("Stored attachment integrity check failed")
        content_type = (
            "application/pdf" if attachment["kind"] == "report_pdf" else "text/csv; charset=utf-8"
        )
        self._bytes(
            HTTPStatus.OK,
            data,
            content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{attachment["original_name"]}"'
            },
        )

    def _save_chat_attachment(self, payload: dict[str, Any], path: str) -> None:
        parts = path.strip("/").split("/")
        chat_id = parts[2]
        request = DashboardAttachmentRequest.model_validate(payload)
        self.server.library.chat(chat_id)
        source = request.path.resolve(strict=True)
        if source.stat().st_size > _MAX_ATTACHMENT_BYTES:
            raise ValueError("Requirements CSV is larger than the 20 MiB attachment limit")
        source_requirements = load_requirements(source)
        if not hmac.compare_digest(source_requirements.fingerprint, request.fingerprint.lower()):
            raise ValueError(
                "Requirements CSV changed after review; review it again before attaching"
            )
        attachment_id = uuid4().hex
        attachment_root = self.server.library.chat_root(chat_id) / "attachments"
        attachment_root.mkdir(parents=True, exist_ok=True)
        destination = (attachment_root / f"{attachment_id}.csv").resolve()
        if attachment_root.resolve() not in destination.parents:
            raise ValueError("Attachment target is outside the DNA chat store")
        temporary = destination.with_suffix(".csv.part")
        try:
            shutil.copyfile(source, temporary)
            copied = load_requirements(temporary)
            if not hmac.compare_digest(copied.fingerprint, source_requirements.fingerprint):
                raise ValueError("Copied requirements CSV did not match the reviewed oracle")
            temporary.replace(destination)
            attachment = self.server.library.add_attachment(
                attachment_id=attachment_id,
                chat_id=chat_id,
                kind="requirements_csv",
                original_name=source.name,
                stored_path=destination,
                source_path=source,
            )
            self.server.library.add_message(
                chat_id,
                "user",
                f"Attached requirements CSV: {source.name}",
                attachment_id,
            )
        except Exception:
            temporary.unlink(missing_ok=True)
            destination.unlink(missing_ok=True)
            raise
        self._json(
            HTTPStatus.CREATED,
            {
                "attachment": attachment,
                "stored_path": str(destination),
                "fingerprint": copied.fingerprint,
            },
        )

    def _get_report(self, path: str) -> None:
        parts = path.strip("/").split("/")
        if len(parts) != 4 or parts[3] != "pdf":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
            return
        report = self.server.library.report(parts[2])
        pdf_path = ensure_within(
            Path(report["pdf_path"]).resolve(strict=True),
            self.server.library.data_root.resolve(strict=True),
        )
        report_root = self.server.library.chat_root(str(report["chat_id"])) / "reports"
        if pdf_path.suffix.lower() != ".pdf" or pdf_path.parent != report_root.resolve(strict=True):
            raise ValueError("Retained report path is invalid")
        if hashlib.sha256(pdf_path.read_bytes()).hexdigest() != report["sha256"]:
            raise ValueError("Retained PDF integrity check failed")
        self._bytes(
            HTTPStatus.OK,
            pdf_path.read_bytes(),
            "application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{pdf_path.name}"'},
        )

    def _create_chat(self, payload: dict[str, Any]) -> None:
        request = DashboardChatRequest.model_validate(payload)
        chat = self.server.library.create_chat(request.project_id, request.title)
        self._json(HTTPStatus.CREATED, {"chat": chat})

    def _add_message(self, payload: dict[str, Any]) -> None:
        parts = self.path.strip("/").split("/")
        chat_id = parts[2]
        request = DashboardMessageRequest.model_validate(payload)
        chat = self.server.library.chat(chat_id)
        if request.attachment:
            attachment = Path(request.attachment)
            if (
                not attachment.is_absolute()
                or attachment.suffix.lower() != ".csv"
                or not attachment.is_file()
            ):
                raise ValueError("Only an existing local requirements CSV can be attached")
        message = self.server.library.add_message(
            chat_id, "user", request.content, request.attachment
        )
        self._json(HTTPStatus.CREATED, {"message": message, "project_id": chat["project_id"]})

    def _select_project(self, path: str) -> None:
        project_id = path.strip("/").split("/")[2]
        self.server.library.select_project(project_id)
        self._json(HTTPStatus.OK, {"selected_project_id": project_id})

    def _patch(self, payload: dict[str, Any]) -> None:
        parts = self.path.strip("/").split("/")
        if len(parts) != 3:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
            return
        name = DashboardNameRequest.model_validate(payload).name
        if parts[1] == "projects":
            self.server.library.rename_project(parts[2], name)
        elif parts[1] == "chats":
            self.server.library.rename_chat(parts[2], name)
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
            return
        self._json(HTTPStatus.OK, {"updated": True})

    def _delete(self, payload: dict[str, Any]) -> None:
        parts = self.path.strip("/").split("/")
        if len(parts) == 3 and parts[1] in {"projects", "chats"}:
            request = DashboardConfirmRequest.model_validate(payload)
            if not request.confirm:
                raise ValueError("Explicit deletion confirmation is required")
            if parts[1] == "projects":
                self.server.library.remove_project(parts[2])
            else:
                self._delete_chat_data(parts[2])
            self._json(HTTPStatus.OK, {"deleted": True})
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})

    def _delete_chat_data(self, chat_id: str) -> None:
        with self.server._run_lock:
            active = self.server._active_run
            if active is not None and not active.done():
                active_session = next(
                    (
                        run["session_id"]
                        for run in self.server.library.chat_resources(chat_id)["runs"]
                        if run["status"] in {"RUNNING", "PENDING"}
                    ),
                    None,
                )
                if active_session:
                    raise ValueError("Cannot delete a chat while one of its runs is active")
            resources = self.server.library.chat_resources(chat_id)
            for run in resources["runs"]:
                status = self._sync_run(run["session_id"])
                if status and status.get("status") in {"RUNNING", "PENDING", "NOT_RUN"}:
                    raise ValueError("Cannot delete a chat while one of its runs is active")

            workspace_root = self.server.settings.workspace_dir.resolve()
            cleanup_files: list[Path] = []
            cleanup_dirs: list[Path] = []
            journal_root = (workspace_root / "agent_requests").resolve()
            checkpoint_root = (workspace_root / "agent_checkpoints").resolve()
            for run in resources["runs"]:
                session_id = str(run["session_id"])
                journal = journal_root / f"{session_id}.json"
                if journal.exists():
                    cleanup_files.append(ensure_within(journal.resolve(strict=True), journal_root))
                try:
                    record = testing_service.get_report_data(self.server.settings, session_id)
                except (FileNotFoundError, PathValidationError, ValueError):
                    continue
                functional = record.get("functional_report") or {}
                generated = (functional.get("artifacts") or {}).get("workspace")
                if generated:
                    workspace = ensure_within(
                        Path(str(generated)).resolve(strict=True), workspace_root
                    )
                    if workspace != workspace_root:
                        cleanup_dirs.append(workspace)
                run_id = str(record.get("run_id") or "")
                if re.fullmatch(r"agent_[0-9a-f]{32}", run_id):
                    checkpoint = checkpoint_root / f"{run_id}.json"
                    if checkpoint.exists():
                        cleanup_files.append(
                            ensure_within(checkpoint.resolve(strict=True), checkpoint_root)
                        )

            chat_root = self.server.library.chat_root(chat_id)
            data_root = self.server.library.data_root.resolve(strict=True)
            if chat_root.exists():
                chat_root = ensure_within(chat_root.resolve(strict=True), data_root)
                if chat_root.parent != (data_root / "chats").resolve(strict=True):
                    raise ValueError("Chat data directory is outside DNA's conversation store")
            for file_path in cleanup_files:
                file_path.unlink(missing_ok=True)
            for directory in dict.fromkeys(cleanup_dirs):
                if directory.exists():
                    shutil.rmtree(directory)
            if chat_root.exists():
                shutil.rmtree(chat_root)
            self.server.library.delete_chat(chat_id)

    def _delete_project_logs(self, payload: dict[str, Any], path: str) -> None:
        request = DashboardConfirmRequest.model_validate(payload)
        if not request.confirm:
            raise ValueError("Explicit log deletion confirmation is required")
        project_id = path.strip("/").split("/")[2]
        with self.server._run_lock:
            active = self.server._active_run
            if active is not None and not active.done():
                raise ValueError("Cannot delete logs while a dashboard run is active")
            self._delete_project_run_data(project_id)

    def _delete_project_run_data(self, project_id: str) -> None:
        project_runs = [
            run
            for project in self.server.library.projects()
            if project["project_id"] == project_id
            for run in project["runs"]
        ]
        for run in project_runs:
            status = self._sync_run(run["session_id"])
            if status and status.get("status") in {"RUNNING", "PENDING"}:
                raise ValueError("Cannot delete logs while the project has an active run")
        workspace_root = self.server.settings.workspace_dir.resolve(strict=True)
        journal_path = workspace_root / "agent_requests"
        journal_path.mkdir(parents=True, exist_ok=True)
        journal_root = ensure_within(journal_path.resolve(strict=True), workspace_root)
        workspaces: dict[str, Path] = {}
        for run in project_runs:
            try:
                record = testing_service.get_report_data(self.server.settings, run["session_id"])
                workspace = (
                    record.get("functional_report", {}).get("artifacts", {}).get("workspace")
                )
                if workspace:
                    candidate = ensure_within(
                        Path(str(workspace)).resolve(strict=True), workspace_root
                    )
                    if candidate != workspace_root:
                        workspaces[run["session_id"]] = candidate
            except (FileNotFoundError, PathValidationError, ValueError):
                continue
        sessions = self.server.library.delete_project_runs(project_id)
        for session_id in sessions:
            try:
                journal = ensure_within(
                    (journal_root / f"{session_id}.json").resolve(strict=True), journal_root
                )
                journal.unlink()
            except (FileNotFoundError, PathValidationError):
                pass
            candidate = workspaces.get(session_id)
            if candidate and candidate.is_dir():
                shutil.rmtree(candidate)
        self._json(HTTPStatus.OK, {"deleted_runs": len(sessions), "reports_retained": True})

    def _delete_report(self, payload: dict[str, Any], path: str) -> None:
        request = DashboardConfirmRequest.model_validate(payload)
        if not request.confirm:
            raise ValueError("Explicit report deletion confirmation is required")
        report_id = path.strip("/").split("/")[2]
        report = self.server.library.report(report_id)
        root = self.server.library.data_root.resolve(strict=True)
        pdf_path = ensure_within(Path(report["pdf_path"]).resolve(strict=True), root)
        report_root = self.server.library.chat_root(str(report["chat_id"])) / "reports"
        if pdf_path.parent != report_root.resolve(strict=True) or pdf_path.suffix.lower() != ".pdf":
            raise ValueError("Report path is outside the retained report store")
        pdf_path.unlink()
        self.server.library.delete_report(report_id)
        self._json(HTTPStatus.OK, {"deleted": True})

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

    def _preview_requirements(self, payload: dict[str, Any]) -> None:
        request = DashboardRequirementsPreviewRequest.model_validate(payload)
        requirements = load_requirements(request.path)
        self._json(
            HTTPStatus.OK,
            {
                "path": str(requirements.source),
                "fingerprint": requirements.fingerprint,
                "count": len(requirements.requirements),
                "diagnostics": list(requirements.diagnostics),
                "requirements": [
                    {
                        "requirement_id": item.requirement_id,
                        "description": item.description,
                        "expected": item.expected_behavior,
                        "assertions": [dict(assertion) for assertion in item.assertions],
                        "status": item.status.value,
                        "diagnostics": list(item.diagnostics),
                    }
                    for item in requirements.requirements[:30]
                ],
            },
        )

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
        if data.requirements_fingerprint:
            current = load_requirements(data.requirements).fingerprint
            if not hmac.compare_digest(current, data.requirements_fingerprint.lower()):
                raise ValueError(
                    "Requirements CSV changed after preview; review it again before running"
                )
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
            project_id = data.project_id
            if project_id:
                project = self.server.library.project(project_id)
                if Path(project["source_path"]).resolve() != data.application.resolve():
                    raise ValueError(
                        "Selected project does not match the inspected application root"
                    )
            else:
                project = self.server.library.add_project(
                    data.application, {"supported": True, "adapters": []}
                )
                project_id = project["project_id"]
            chat_id = data.chat_id or self.server.library.ensure_default_chat(project_id)["chat_id"]
            if self.server.library.chat(chat_id)["project_id"] != project_id:
                raise ValueError("Selected chat does not belong to the selected project")
            if data.attachment_id:
                attachment = self.server.library.attachment(data.attachment_id)
                stored = Path(attachment["stored_path"]).resolve(strict=True)
                if (
                    attachment["chat_id"] != chat_id
                    or attachment["kind"] != "requirements_csv"
                    or data.requirements.resolve(strict=True) != stored
                ):
                    raise ValueError(
                        "Selected requirements attachment does not belong to this chat"
                    )
                if data.requirements_fingerprint:
                    current = load_requirements(stored).fingerprint
                    if not hmac.compare_digest(current, data.requirements_fingerprint.lower()):
                        raise ValueError("Saved requirements attachment changed after review")
            initial = testing_service.create_testing_run(request, self.server.settings)
            self.server.library.record_run(
                session_id=initial.session_id,
                project_id=project_id,
                chat_id=chat_id,
                prompt=data.prompt,
                requirements_path=data.requirements,
                created_at=initial.created_at.isoformat(),
            )
            self.server.library.add_message(chat_id, "user", data.prompt, data.attachment_id)
            self.server.library.add_message(
                chat_id, "assistant", f"Run {initial.session_id} started.", None
            )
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
        try:
            record = testing_service.get_report_data(self.server.settings, request.session_id)
            current = str(record.get("status", "UNKNOWN_OUTCOME"))
            self.server.library.update_run(request.session_id, current)
            reportable = _has_reportable_outcomes(record)
            if current not in {"RUNNING", "PENDING", "NOT_RUN"} and reportable:
                report = self._retain_report(request.session_id, record)
                chat_id = self.server.library.run(request.session_id)["chat_id"]
                if chat_id:
                    self.server.library.add_message(
                        chat_id,
                        "assistant",
                        f"Run {current.lower()}. PDF report retained.",
                        report["report_id"],
                    )
        except (FileNotFoundError, PathValidationError, ValueError):
            return

    def _get_run(self, path: str) -> None:
        parts = path.strip("/").split("/")
        if len(parts) not in {3, 4}:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown dashboard route"})
            return
        session_id = parts[2]
        try:
            if len(parts) == 3:
                self._sync_run(session_id)
                status = testing_service.get_run_status(self.server.settings, session_id)
                try:
                    status["started_at"] = self.server.library.run(session_id)["created_at"]
                except ValueError:
                    pass
                try:
                    status["report_id"] = next(
                        (
                            item["report_id"]
                            for item in self.server.library.reports()
                            if item["session_id"] == session_id
                        ),
                        None,
                    )
                except Exception:
                    status["report_id"] = None
                self._json(HTTPStatus.OK, status)
                return
            if parts[3] == "events":
                self._json(
                    HTTPStatus.OK,
                    {"events": testing_service.get_run_events(self.server.settings, session_id)},
                )
                return
            if parts[3] == "report.pdf":
                self._sync_run(session_id)
                retained = self.server.library.report_for_run(session_id)
                if retained is None:
                    self._json(
                        HTTPStatus.CONFLICT,
                        {"error": "A retained report is not available for this run"},
                    )
                    return
                self._get_report(f"/api/reports/{retained['report_id']}/pdf")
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
    project: Path | None = None,
) -> None:
    """Serve the dashboard on loopback until interrupted by the operator."""
    server = DashboardHTTPServer((host, port), settings)
    address, actual_port = server.server_address[:2]
    url = f"http://{str(address)}:{actual_port}/"
    if project is not None:
        root = project.resolve(strict=True)
        request = TestingRequest(
            session_id=f"dashboard_{uuid4().hex}",
            application=root,
            prompt="Inspect selected application",
            scope=RequirementScope.ANALYSIS_ONLY,
            mode="analysis",
        )
        analysis = testing_service.inspect_application(request, settings)
        supported = bool(analysis.supported_adapters) and not analysis.unsupported_reasons
        entry = server.library.add_project(
            analysis.root,
            {
                "supported": supported,
                "adapters": list(analysis.supported_adapters),
                "limitations": list(analysis.unsupported_reasons),
            },
        )
        server.library.ensure_default_chat(entry["project_id"])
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
