import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dna.core.config import Settings
from dna.environment.models import EnvironmentReport, ToolInfo


def _probe(
    name: str,
    configured: Path | None,
    candidates: list[str],
    args: list[str],
    required: bool = False,
) -> ToolInfo:
    path = str(configured) if configured else shutil.which(name)
    if not path and os.name == "nt":
        for candidate in candidates:
            if Path(candidate).is_file():
                path = candidate
                break
    if not path:
        return ToolInfo(name, "missing", required=required)
    if not Path(path).is_file():
        return ToolInfo(
            name, "invalid", path, required=required, detail="Configured executable does not exist"
        )
    try:
        result = subprocess.run(
            [path, *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        output = (result.stdout + result.stderr).strip()
        match = re.search(r"\d+(?:\.\d+){1,3}", output)
        return ToolInfo(
            name,
            "installed" if result.returncode == 0 else "invalid",
            path,
            match.group(0) if match else output[:160],
            required,
            None if result.returncode == 0 else f"Version query exited {result.returncode}",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ToolInfo(name, "invalid", path, required=required, detail=str(exc))


def detect_environment(settings: Settings | None = None) -> EnvironmentReport:
    cfg = settings or Settings()
    qtroot = cfg.qt_installation
    qt_candidates = ([str(qtroot / "bin" / "qmake.exe")] if qtroot else []) + [
        "D:/Qt/5.15.2/mingw81_64/bin/qmake.exe",
        "D:/Qt/5.15.2/mingw81_32/bin/qmake.exe",
    ]
    tools = [
        _probe("git", None, [], ["--version"], True),
        _probe(
            "qmake (Qt framework version)", cfg.qmake_path, qt_candidates, ["-query", "QT_VERSION"]
        ),
        _probe("g++", cfg.compiler_path, ["D:/Qt/Tools/mingw810_64/bin/g++.exe"], ["--version"]),
        _probe(
            "mingw32-make",
            cfg.make_path,
            ["D:/Qt/Tools/mingw810_64/bin/mingw32-make.exe"],
            ["--version"],
        ),
        _probe("cmake", None, [], ["--version"]),
        _probe("ninja", None, [], ["--version"]),
    ]
    qmake = next(tool for tool in tools if tool.name == "qmake (Qt framework version)")
    qt_path = str(Path(qmake.path).parent.parent) if qmake.path else None
    tools.insert(
        2,
        ToolInfo(
            "Qt installation",
            qmake.status,
            qt_path,
            qmake.version,
            detail=qmake.detail,
        ),
    )
    return EnvironmentReport(platform.platform(), sys.version.split()[0], tools)
