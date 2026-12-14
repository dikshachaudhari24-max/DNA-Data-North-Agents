"""Validated Qt Creator handoff and dashboard focus launcher."""

import hmac
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from dna.core.config import Settings
from dna.dashboard.library import DashboardLibrary, dashboard_settings


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


urlopen = build_opener(ProxyHandler({}), _NoRedirect()).open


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
    settings = dashboard_settings(settings, production=True)
    if (
        not project.is_absolute()
        or str(project).startswith("//")
        or str(project).startswith(chr(92) * 2)
    ):
        raise ValueError("Expected an absolute local project path")
    root = project.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Qt Creator supplied a project path that is not a directory")
    library = DashboardLibrary(settings)
    token_path = library.root / "creator_handoff.token"
    deadline = time.monotonic() + timeout
    for candidate in range(port, min(port + 10, 65536)):
        base = f"http://{host}:{candidate}"
        if _healthy(base, token_path):
            break
        with socket.socket() as probe:
            try:
                probe.bind((host, candidate))
            except OSError:
                continue
        port = candidate
        break
    else:
        raise RuntimeError("No compatible DNA server or available loopback port")
    if not _healthy(base, token_path):
        command = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "dna",
            "dashboard",
            "--host",
            host,
            "--port",
            str(port),
            "--no-browser",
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
            cwd=library.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
            start_new_session=os.name != "nt",
        )
        while time.monotonic() < deadline and not _healthy(base, token_path):
            time.sleep(0.2)
        if not _healthy(base, token_path):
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
    project_id = data["project"]["project_id"]
    chat_id = data["project"]["default_chat"]["chat_id"]
    webbrowser.open(f"{base}/?project={project_id}&chat={chat_id}#chat", new=1, autoraise=True)


def _healthy(base: str, token_path: Path) -> bool:
    try:
        key = token_path.read_text(encoding="ascii").strip()
        nonce = secrets.token_hex(24)
        expected = hmac.new(key.encode(), ("dna4:" + nonce).encode(), "sha256").hexdigest()
        with urlopen(base + "/api/health?" + nonce, timeout=0.5) as response:
            value = json.loads(response.read(4096))
        return (
            len(key) == 64
            and isinstance(value, dict)
            and value.get("api_version") == 4
            and value.get("local_only") is True
            and hmac.compare_digest(str(value.get("proof")), expected)
        )
    except (OSError, ValueError, TypeError):
        return False
