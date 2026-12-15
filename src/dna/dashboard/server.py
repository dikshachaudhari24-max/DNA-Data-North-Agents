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
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import filedialog
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from pydantic import Field, ValidationError, field_validator

from dna.analysis.context import build_application_context
from dna.analysis.desktop import digest as source_digest
from dna.analysis.selection import select_context
from dna.core.config import Settings
from dna.core.exceptions import PathValidationError
from dna.dashboard.library import DashboardLibrary, dashboard_settings
from dna.llm.gateway import ModelGateway
from dna.orchestration import desktop as workflow
from dna.planning.desktop import (
    DesktopBatch,
    Review,
    can_apply_missing_steps,
    propose,
    resolve,
    reviewed_rows,
)
from dna.reporting.pdf_reporter import render_testing_report_pdf
from dna.requirements.documents import FORMATS, extract, fingerprint, load_oracle
from dna.requirements.loader import MAX_REQUIREMENTS_BYTES
from dna.security.path_guard import ensure_within
from dna.services import desktop
from dna.services.desktop import inspect_project_runtime
from dna.testing.models import StrictModel

_STATIC_ROOT = Path(__file__).with_name("static").resolve()
_MAX_BODY_BYTES = 64 * 1024
_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
_MODEL_PULL_TIMEOUT = 1800
_WINGET_INSTALL_TIMEOUT = 1800
_MODEL_SIZE_ESTIMATES = {"qwen3.5:4b-q4_K_M": 3_300_000_000}


def _check_project_root(project: Path, data: Path) -> None:
    root = project.resolve(strict=True)
    if data.is_relative_to(root) or root.is_relative_to(data):
        raise ValueError("Projects and DNA storage must be separate")


def _require_local(value: Path) -> None:
    if str(value).startswith(("//", "\\\\")):
        raise ValueError("Network and device paths are not supported")


def _conversation(value: str) -> str:
    if re.search(
        r"(?im)(```|#\s*include\b|<\?xml|<ui\b|<widget\b|import QtQuick|"
        r"\b(?:class|struct|void|int|def|function)\s+\w+\s*[:({]|->\w+\s*\(|"
        r"\b(?:QT|SOURCES|HEADERS|FORMS)\s*\+?=)",
        value,
    ):
        raise ValueError("Enter plain testing instructions without source code")
    return value


class DashboardRunRequest(StrictModel):
    application: Path
    requirements: Path | None = None
    prompt: str = Field(min_length=1, max_length=8000)
    review_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    process_id: int | None = Field(None, gt=0, le=2147483647, strict=True)
    oracle_confirmed: bool = Field(False, strict=True)
    state_confirmed: bool = Field(False, strict=True)
    trusted_application: bool = Field(strict=True)
    source_fingerprint: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    _plain_prompt = field_validator("prompt")(_conversation)
    requirements_fingerprint: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")
    attachment_id: str | None = Field(default=None, min_length=32, max_length=32)
    project_id: str | None = Field(default=None, min_length=32, max_length=32)
    chat_id: str | None = Field(default=None, min_length=32, max_length=32)

    @field_validator("application", "requirements")
    @classmethod
    def require_absolute_path(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        _require_local(value)
        if not value.is_absolute():
            raise ValueError("Selected paths must be absolute")
        return value


class DashboardPickerRequest(StrictModel):
    kind: Literal["application", "requirements"]


class DashboardRequirementsPreviewRequest(StrictModel):
    use_ai: bool = Field(False, strict=True)
    prompt: str = Field("", max_length=8000)
    _plain_prompt = field_validator("prompt")(_conversation)
    project_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    process_id: int | None = Field(None, strict=True, gt=0, le=2147483647)
    path: Path | None = None

    @field_validator("path")
    @classmethod
    def require_local_document(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        _require_local(value)
        if not value.is_absolute() or value.suffix.lower() not in FORMATS or not value.is_file():
            raise ValueError(
                "Requirements preview needs a local CSV, PDF, XLSX, DOCX, Markdown or text file"
            )
        return value


class DashboardProjectRequest(StrictModel):
    application: Path

    @field_validator("application")
    @classmethod
    def require_absolute_path(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        _require_local(value)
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
    retain: Literal[True]
    path: Path
    fingerprint: str = Field(pattern=r"^[a-fA-F0-9]{64}$")

    @field_validator("path")
    @classmethod
    def require_local_file(cls, value: Path) -> Path:
        _require_local(value)
        if not value.is_absolute() or not value.is_file() or value.suffix.lower() not in FORMATS:
            raise ValueError("Only an existing local requirements document can be attached")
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
    def require_absolute_path(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        _require_local(value)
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


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], settings: Settings) -> None:
        if not _loopback_host(address[0]):
            raise ValueError("The DNA dashboard can only bind to a loopback address")
        self.settings = dashboard_settings(settings)
        self.library = DashboardLibrary(self.settings)
        self.handoff_token_path = self.library.root / "creator_handoff.token"
        if self.handoff_token_path.is_symlink():
            raise ValueError("Unsafe handoff token file")
        if self.handoff_token_path.exists():
            self.handoff_token = self.handoff_token_path.read_text(encoding="ascii").strip()
            if len(self.handoff_token) != 64:
                raise ValueError("Qt Creator handoff token file is invalid")
        else:
            self.handoff_token = secrets.token_hex(32)
            with self.handoff_token_path.open("x", encoding="ascii") as stream:
                stream.write(self.handoff_token)
        self.run_executor = ThreadPoolExecutor(
            max_workers=settings.agent_max_gui_workers, thread_name_prefix="dna-dashboard-run"
        )
        self.model_setup_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="dna-dashboard-model"
        )
        self._live: dict[str, dict[str, Any]] = {}
        self._run_lock = threading.RLock()
        self.reviews: dict[str, tuple[float, str, Review]] = {}
        self.planning_lock = threading.Lock()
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
            elif self._model_status.get("state") == "inference_failed":
                state = "inference_failed"
                message = "Configured model failed structured inference. Retry verification."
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
            # A health refresh must not erase a completed setup operation. In particular,
            # a refresh started before a failed worker can finish after that worker.
            # Only an explicit new setup operation replaces its terminal outcome.


class DashboardRequestHandler(BaseHTTPRequestHandler):
    server: DashboardHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        # Avoid logging prompt text, paths, and query values.
        return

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
                    "api_version": 4,
                    "proof": hmac.new(
                        self.server.handoff_token.encode(),
                        ("dna4:" + parsed.query).encode(),
                        "sha256",
                    ).hexdigest(),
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
            elif re.fullmatch(r"/api/projects/[a-f0-9]{32}/analysis", self.path):
                project = self.server.library.project(self.path.split("/")[3])
                root = Path(project["source_path"])
                _check_project_root(root, self.server.library.data_root)
                facts = desktop.capabilities(root)
                self._json(HTTPStatus.OK, facts)
            elif re.fullmatch(r"/api/projects/[a-f0-9]{32}/processes", self.path):
                project = self.server.library.project(self.path.split("/")[3])
                root = Path(project["source_path"]).resolve(strict=True)
                _check_project_root(root, self.server.library.data_root)
                self._json(HTTPStatus.OK, {"processes": desktop.candidates(root)})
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
        _check_project_root(request_data.application, self.server.library.data_root)
        root = request_data.application.resolve(strict=True)
        capability = desktop.capabilities(root)
        supported = capability["supported"]
        project = self.server.library.add_project(root, desktop.project_reference(capability))
        create = (
            self.server.library.create_chat
            if self.path == "/api/creator/handoff"
            else self.server.library.ensure_default_chat
        )
        project["default_chat"] = create(project["project_id"])
        self._json(
            HTTPStatus.OK if supported else HTTPStatus.UNPROCESSABLE_ENTITY,
            {
                "connected": supported,
                "application": str(root),
                "application_id": project["project_id"],
                "classification": capability["classification"],
                "build_systems": capability.get("build_systems", []),
                "adapters": capability["adapters"],
                "widgets": len(capability.get("controls", [])),
                "modules": capability.get("classes", []),
                "analysis": capability,
                "limitations": capability["limitations"],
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
                or not all(
                    verification.get(k) is True
                    for k in ("schema_valid", "semantic_check", "inference_verified")
                )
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
                if self.server._model_setup.get("setup_state") == "verifying":
                    self.server._model_status["state"] = "inference_failed"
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
        with self.server._run_lock:
            return self.server._live.get(session_id) or self.server.library.summary(session_id)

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
            report_root = self.server.library.owned_dir(chat_id, "reports")
            report_root.mkdir(parents=True, exist_ok=True)
            target = ensure_within(report_root / f"{session_id}.pdf", report_root)
            body = render_testing_report_pdf(record)
            with target.open("xb") as stream:
                stream.write(body)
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
                        "diagnostics": status.get("diagnostics", []),
                        "elapsed_seconds": status.get("elapsed_seconds"),
                        "integrity": status.get("functional_report", {}),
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
            "application/pdf" if attachment["kind"] == "report_pdf" else "application/octet-stream"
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
        if (
            source.is_relative_to(self.server.library.data_root)
            or source.suffix.lower() not in FORMATS
        ):
            raise ValueError("Attach an original requirements document")
        if source.name.lower() == "cmakelists.txt":
            raise ValueError("Cannot retain project build descriptions")
        document = extract(request.path)
        _conversation(document.extracted)
        source_requirements = document.rows
        # Preserve the existing SQLite attachment discriminator for old libraries.
        # The original extension and parsed format determine how it is read.
        if not hmac.compare_digest(source_requirements.fingerprint, request.fingerprint.lower()):
            raise ValueError(
                "Requirements document changed after review; review it again before attaching"
            )
        attachment_id = uuid4().hex
        attachment_root = self.server.library.owned_dir(chat_id, "attachments")
        attachment_root.mkdir(parents=True, exist_ok=True)
        destination = (attachment_root / f"{attachment_id}{source.suffix.lower()}").resolve()
        if attachment_root.resolve() not in destination.parents:
            raise ValueError("Attachment target is outside the DNA chat store")
        with source.open("rb") as original:
            body = original.read(MAX_REQUIREMENTS_BYTES + 1)
        if hashlib.sha256(body).hexdigest() != source_requirements.fingerprint:
            raise ValueError("Document changed during review")
        with destination.open("xb") as stream:
            stream.write(body)
        try:
            copied = source_requirements
            attachment = self.server.library.add_attachment(
                attachment_id=attachment_id,
                chat_id=chat_id,
                kind="requirements_csv",
                original_name=source.name,
                stored_path=destination,
                source_path=None,
            )
            self.server.library.add_message(
                chat_id,
                "user",
                f"Attached requirements document: {source.name}",
                attachment_id,
            )
        except Exception:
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
        _conversation(request.content)
        if request.attachment:
            attachment = Path(request.attachment)
            _require_local(attachment)
            if (
                not attachment.is_absolute()
                or attachment.suffix.lower() not in FORMATS
                or not attachment.is_file()
            ):
                raise ValueError("Only an existing local requirements document can be attached")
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

    def _owned_file(self, attachment: dict[str, Any]) -> Path:
        pdf = attachment["kind"] == "report_pdf"
        directory = self.server.library.owned_dir(
            attachment["chat_id"], "reports" if pdf else "attachments"
        )
        path = Path(attachment["stored_path"])
        if (
            path.parent != directory
            or path.resolve(strict=True) != path
            or path.suffix not in ({".pdf"} if pdf else FORMATS)
            or hashlib.sha256(path.read_bytes()).hexdigest() != attachment["sha256"]
        ):
            raise ValueError("Refusing to delete an unverified file")
        return path

    def _delete_chat_data(self, chat_id: str) -> None:
        with self.server._run_lock:
            resources = self.server.library.chat_resources(chat_id)
            if any(run["session_id"] in self.server._live for run in resources["runs"]):
                raise ValueError("Cannot delete an active chat")
            files = [self._owned_file(item) for item in resources["attachments"]]
            self.server.library.delete_chat(chat_id)
            for path in files:
                path.unlink()

    def _delete_report(self, payload: dict[str, Any], path: str) -> None:
        request = DashboardConfirmRequest.model_validate(payload)
        if not request.confirm:
            raise ValueError("Explicit report deletion confirmation is required")
        report_id = path.strip("/").split("/")[2]
        report = self.server.library.report(report_id)
        pdf_path = self._owned_file(self.server.library.attachment(report["attachment_id"]))
        if pdf_path != Path(report["pdf_path"]):
            raise ValueError("Report ownership mismatch")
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
                    title="Select requirements document",
                    filetypes=(
                        ("Requirements", "*.csv *.pdf *.docx *.xlsx *.txt *.md *.markdown"),
                    ),
                )
            )
        finally:
            root.destroy()
        self._json(HTTPStatus.OK, {"path": selected or None})

    def _preview_requirements(self, payload: dict[str, Any]) -> None:
        request = DashboardRequirementsPreviewRequest.model_validate(payload)
        typed = request.prompt if request.path is None else None
        document = extract(request.path, typed)
        requirements = document.rows
        input_issues = list(requirements.diagnostics)
        if len({r.requirement_id for r in requirements.requirements}) != len(
            requirements.requirements
        ):
            input_issues.append("Resolve duplicate requirement IDs before approval.")
        facts: dict[str, Any] = {}
        if request.project_id:
            root = Path(self.server.library.project(request.project_id)["source_path"])
            _check_project_root(root, self.server.library.data_root)
            facts = desktop.capabilities(root)
            runtime = None
            runtime_error = None
            if request.process_id:
                try:
                    runtime = inspect_project_runtime(root, request.process_id)
                except (OSError, ValueError) as exc:
                    runtime_error = str(exc)
            facts["application_context"] = build_application_context(root, facts, runtime)
            facts["context_process_id"] = request.process_id if runtime is not None else None
            facts["context_runtime_error"] = runtime_error
        if fingerprint(request.path, typed) != requirements.fingerprint:
            raise ValueError("Document changed during analysis. Review again.")
        adapter = desktop.ADAPTERS.get(facts.get("classification", ""))
        blockers = [*facts.get("blockers", []), *input_issues]
        context_diagnostics = None
        if facts.get("application_context"):
            selected = select_context(
                " ".join(row.description for row in requirements.requirements),
                facts["application_context"],
                context_limit=self.server.settings.llm_context_length,
                output_budget=self.server.settings.llm_max_output_tokens,
            )
            context_diagnostics = {
                **selected["diagnostics"],
                "selected_context": selected["context"],
                "static_status": "complete" if facts["complete"] else "partial",
                "runtime_status": (
                    "complete"
                    if facts["application_context"]["runtime_complete"]
                    else "not selected during preview"
                    if not request.process_id
                    else "unavailable"
                ),
                "matched_count": facts["application_context"]["matched_count"],
                "ambiguous_count": facts["application_context"]["ambiguous_count"],
                "static_only_count": facts["application_context"]["static_only_count"],
                "runtime_only_count": facts["application_context"]["runtime_only_count"],
                "limitations": facts["application_context"]["limitations"],
                "runtime_error": facts.get("context_runtime_error"),
            }
        review_id = None
        if not self.server.planning_lock.acquire(blocking=False):
            raise ValueError("Another review is being prepared")
        try:
            status = self.server.model_status()
            verified = status.get("state") == "ready" and status.get("inference_verified") is True
            review = propose(
                requirements,
                facts,
                self.server.settings,
                True if verified else None,
                request.prompt,
                allow_proposals=verified and request.use_ai and not input_issues,
            )
        finally:
            self.server.planning_lock.release()
        if fingerprint(request.path, typed) != review.oracle:
            raise ValueError("Inputs changed during planning. Review again.")
        normalized = reviewed_rows(review, requirements)
        items = normalized
        if request.project_id and facts.get("supported") and not input_issues:
            if source_digest(root) != review.source:
                raise ValueError("Project changed during planning. Review again.")
            items = list(resolve(review, requirements, facts).values())
            review_id = uuid4().hex
            with self.server._run_lock:
                now = time.monotonic()
                cache = self.server.reviews
                for key in list(cache):
                    if cache[key][0] <= now:
                        del cache[key]
                if len(cache) >= 32:
                    cache.pop(next(iter(cache)))
                cache[review_id] = (now + 900, request.project_id, review)

        def limitation(item: Any) -> str | None:
            return (
                review.blocked.get(item.requirement_id) if review else None
            ) or desktop.unsupported(item, adapter)

        self._json(
            HTTPStatus.OK,
            {
                "path": str(requirements.source) if requirements.source else None,
                "format": document.kind,
                "extracted": document.extracted,
                "warnings": document.warnings,
                "analysis": facts,
                "review_id": review_id,
                "model_calls": review.calls,
                "analysis_calls": review.analysis_calls,
                "normalized_hash": review.normalized_hash,
                "analyzed": sum(o.finding is not None for o in review.analysis),
                "inference_ms": review.elapsed_ms if review else 0,
                "fingerprint": requirements.fingerprint,
                "count": len(requirements.requirements),
                "diagnostics": input_issues,
                "application_context": context_diagnostics,
                "requirements": [
                    {
                        "requirement_id": item.requirement_id,
                        "description": item.description,
                        "qwen": outcome.public(),
                        "proposal_diagnostics": review.proposal_diagnostics.get(
                            item.requirement_id, {}
                        ),
                        "planning_context": review.context_diagnostics.get(item.requirement_id, {}),
                        "interpretation": decision.model_dump(mode="json"),
                        "state_policy": item.state_policy.model_dump(mode="json")
                        if item.state_policy
                        else None,
                        "state_planning": review.state_diagnostics.get(item.requirement_id),
                        "needs_clarification": decision.needs_clarification,
                        "can_apply_missing_steps": can_apply_missing_steps(original),
                        "origin": "Qwen proposal"
                        if review and item.requirement_id in review.proposals
                        else document.kind,
                        "expected": item.expected_behavior,
                        "assertions": [dict(assertion) for assertion in item.assertions],
                        "status": "UNRESOLVED"
                        if decision.needs_clarification
                        else item.status.value,
                        "diagnostics": [
                            *item.diagnostics,
                            *blockers,
                            *filter(None, [limitation(item)]),
                        ],
                        "instructions": list(item.instructions),
                        "adapter_status": "BLOCKED"
                        if blockers or limitation(item)
                        else "Requires live UI",
                    }
                    for item, outcome, decision, original in zip(
                        items, review.analysis, review.interpretations, normalized, strict=True
                    )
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
        typed = data.prompt if data.requirements is None else None
        if data.requirements_fingerprint:
            parsed = load_oracle(data.requirements, typed)
            if parsed.diagnostics or not parsed.requirements:
                raise ValueError("Provide an unambiguous, nonempty requirements document")
            current = parsed.fingerprint
            if not hmac.compare_digest(current, data.requirements_fingerprint.lower()):
                raise ValueError(
                    "Requirements document changed after preview; review it again before running"
                )
        if not (
            data.process_id
            and data.oracle_confirmed
            and data.requirements_fingerprint
            and data.chat_id
            and data.project_id
            and data.prompt.strip()
        ):
            raise ValueError("Select a chat and PID, review and confirm the independent oracle")
        library = self.server.library
        project = library.project(data.project_id)
        root = data.application.resolve(strict=True)
        _check_project_root(root, library.data_root)
        if (
            root != Path(project["source_path"])
            or library.chat(data.chat_id)["project_id"] != data.project_id
        ):
            raise ValueError("Project and chat mismatch")
        csv = data.requirements.resolve(strict=True) if data.requirements else None
        if data.attachment_id:
            attachment = library.attachment(data.attachment_id)
            if (
                attachment["chat_id"] != data.chat_id
                or attachment["kind"] != "requirements_csv"
                or csv != self._owned_file(attachment)
            ):
                raise ValueError("Attachment does not belong to this chat")
        elif csv and csv.is_relative_to(library.data_root):
            raise ValueError("Saved attachments require the owning chat")
        session = "dashboard_" + uuid4().hex
        capability = desktop.capabilities(root)
        if not capability["supported"]:
            raise ValueError("BLOCKED: " + " ".join(capability["blockers"]))
        if (
            not data.source_fingerprint
            or data.source_fingerprint != capability["source_fingerprint"]
        ):
            raise ValueError("INVALID: project changed or missing verification. Review again.")
        if fingerprint(csv, typed) != data.requirements_fingerprint:
            raise ValueError("INVALID: Document changed during project analysis.")
        now = datetime.now(UTC).isoformat()
        record = {
            "session_id": session,
            "run_id": session,
            "created_at": now,
            "started_at": now,
            "project_name": project["display_name"],
            "selected_ids": desktop.requested_ids(data.prompt, parsed),
            "mode": "Desktop execution",
            "status": "RUNNING",
            "analysis": {
                "root": str(root),
                "classification": capability["classification"],
                "source_fingerprint": data.source_fingerprint,
                "qt_majors": capability.get("qt_majors", []),
                "build_systems": capability.get("build_systems", []),
            },
            "events": [
                {
                    "stage": "preflight",
                    "status": "started",
                    "message": "Starting local MCP and verifying inputs",
                }
            ],
        }
        with self.server._run_lock:
            if self.server._live:
                self._json(HTTPStatus.CONFLICT, {"error": "A desktop operation is already active"})
                return
            if data.review_id:
                entry = self.server.reviews.get(data.review_id)
                if not entry or entry[0] <= time.monotonic() or entry[1] != data.project_id:
                    raise ValueError(
                        "Proposal expired or belongs to another project. Review again."
                    )
                approval = entry[2]
                if approval.application_context_fingerprint:
                    if (
                        approval.context_process_id
                        and approval.context_process_id != data.process_id
                    ):
                        raise ValueError(
                            "Selected process changed since application context review"
                        )
                    runtime_context = (
                        inspect_project_runtime(root, data.process_id)
                        if approval.context_process_id
                        else None
                    )
                    capability["application_context"] = build_application_context(
                        root, capability, runtime_context
                    )
            else:
                raise ValueError("Preview and confirm the requirements before running.")
            resolve(approval, parsed, capability)
            batch = DesktopBatch(
                review=approval,
                typed=typed,
                pid=data.process_id,
                session=session,
                trusted=data.trusted_application,
                confirmed=data.oracle_confirmed,
                state_confirmed=data.state_confirmed,
                selected=record["selected_ids"],
            )
            if data.review_id:
                del self.server.reviews[data.review_id]
            library.record_run(
                session_id=session,
                project_id=data.project_id,
                chat_id=data.chat_id,
                prompt=data.prompt,
                requirements_path=csv.name if csv else "Chat",
                created_at=now,
            )
            library.add_message(data.chat_id, "user", data.prompt, data.attachment_id)
            self.server._live[session] = record
            self.server._active_run = self.server.run_executor.submit(
                self._execute_run,
                record.copy(),
                root,
                csv,
                batch,
            )
        self._json(HTTPStatus.ACCEPTED, record)

    def _execute_run(
        self, record: dict[str, Any], root: Path, csv: Path | None, batch: DesktopBatch
    ) -> None:
        session = record["session_id"]

        def publish(update: dict[str, Any]) -> None:
            with self.server._run_lock:
                self.server._live[session] = update

        try:
            try:
                result = asyncio.run(
                    workflow.run(self.server.settings, record, root, csv, batch, publish)
                )
            except Exception as exc:
                result = {
                    **record,
                    "status": "UNKNOWN_OUTCOME",
                    "events": [],
                    "diagnostics": [f"Run interrupted ({type(exc).__name__}). Reconcile manually."],
                }
            self.server.library.save_summary(result)
            try:
                self._retain_report(session, result)
            except Exception:
                chat = self.server.library.run(session)["chat_id"]
                self.server.library.add_message(
                    chat, "assistant", "PDF unavailable. Review the saved summary.", None
                )
        finally:
            with self.server._run_lock:
                self.server._live.pop(session, None)

    def _get_run(self, path: str) -> None:
        parts = path.strip("/").split("/")
        try:
            if len(parts) in {3, 4}:
                session = parts[2]
                status = self._sync_run(session)
                report = self.server.library.report_for_run(session)
                if status and report and status.get("status") != "RUNNING":
                    status = {
                        **status,
                        "events": [
                            *status.get("events", []),
                            {"stage": "Report", "status": "completed", "message": "PDF saved"},
                        ],
                    }
                if len(parts) == 3 and status:
                    self._json(
                        HTTPStatus.OK,
                        {**status, "report_id": report["report_id"] if report else None},
                    )
                    return
                if parts[-1] == "events" and status:
                    self._json(HTTPStatus.OK, {"events": status.get("events", [])})
                    return
                if parts[-1] == "report.pdf" and report:
                    self._get_report(f"/api/reports/{report['report_id']}/pdf")
                    return
        except (ValueError, OSError):
            pass
        self._json(HTTPStatus.NOT_FOUND, {"error": "Saved run data unavailable"})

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
    settings = dashboard_settings(settings, production=True)
    server = DashboardHTTPServer((host, port), settings)
    address, actual_port = server.server_address[:2]
    url = f"http://{str(address)}:{actual_port}/"
    if project is not None:
        _require_local(project)
        root = project.resolve(strict=True)
        _check_project_root(root, server.library.data_root)
        facts = desktop.capabilities(root)
        entry = server.library.add_project(root, desktop.project_reference(facts))
        chat = server.library.ensure_default_chat(entry["project_id"])
        url += f"?project={entry['project_id']}&chat={chat['chat_id']}#chat"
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
