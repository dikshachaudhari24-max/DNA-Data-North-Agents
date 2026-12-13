"""Validated Qt Creator handoff and dashboard focus launcher."""

import json
import os
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from dna.core.config import Settings
from dna.dashboard.library import DashboardLibrary, dashboard_settings


def open_dashboard(
    project: Path,
    settings: Settings,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    timeout: float = 15.0,
) -> None:
    """Start or focus the local dashboard and select a validated project root."""
    if host != "127.0.0.1":
        raise ValueError("Qt Creator integration only supports the IPv4 loopback dashboard")
    settings = dashboard_settings(settings)
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Qt Creator supplied a project path that is not a directory")
    base = f"http://{host}:{port}"
    token_path = DashboardLibrary(settings).root / "creator_handoff.token"
    deadline = time.monotonic() + timeout
    if _healthy(base) and not _supports_project_library(base):
        raise RuntimeError(
            "An older DNA dashboard is already using this port. "
            "Close it and retry the Qt Creator action."
        )
    if not _healthy(base):
        command = [
            sys.executable,
            "-m",
            "dna",
            "dashboard",
            "--host",
            host,
            "--port",
            str(port),
            "--no-browser",
            "--project",
            str(root),
        ]
        flags = 0
        if os.name == "nt":
            flags = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        subprocess.Popen(
            command,
            cwd=Path.cwd(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
            start_new_session=os.name != "nt",
        )
        while time.monotonic() < deadline and not _healthy(base):
            time.sleep(0.2)
        if not _healthy(base):
            raise RuntimeError("DNA dashboard did not become ready within 15 seconds")
    token = token_path.read_text(encoding="ascii").strip()
    body = json.dumps({"application": str(root)}).encode("utf-8")
    request = Request(
        base + "/api/creator/handoff",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        try:
            response = urlopen(request, timeout=max(0.5, deadline - time.monotonic()))
        except HTTPError as exc:
            if exc.code != 422:
                raise
            response = exc
        with response:
            data = json.loads(response.read())
            if not data.get("application"):
                raise RuntimeError(data.get("error", "DNA could not inspect the active project"))
    except URLError as exc:
        raise RuntimeError("Could not send the local Qt Creator project handoff to DNA") from exc
    webbrowser.open(base + "/", new=1, autoraise=True)


def _healthy(base: str) -> bool:
    try:
        with urlopen(base + "/api/health", timeout=0.5) as response:
            return response.status == 200 and json.loads(response.read()).get("local_only") is True
    except (OSError, ValueError):
        return False


def _supports_project_library(base: str) -> bool:
    """Reject a live dashboard from before the persistent library API existed."""
    try:
        with urlopen(base + "/api/library", timeout=0.5) as response:
            data = json.loads(response.read())
        return (
            isinstance(data, dict)
            and isinstance(data.get("projects"), list)
            and isinstance(data.get("reports"), list)
            and "selected_project_id" in data
        )
    except (OSError, ValueError, HTTPError):
        return False
