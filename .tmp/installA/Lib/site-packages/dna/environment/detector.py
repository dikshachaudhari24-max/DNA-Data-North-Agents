"""Bounded discovery and validation for the supported Qt 5/MinGW toolchain."""

import json
import os
import platform
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.environment.models import EnvironmentReport, QtToolchain, ToolInfo
from dna.execution.command_runner import CommandRunner

_QMAKE = "qmake (Qt framework version)"
_DISCOVERY_LIMIT = 400
_PROBE_TIMEOUT = 6.0


@dataclass(frozen=True)
class _Candidate:
    path: Path
    source: str
    explicit: bool = False


@dataclass
class _Probe:
    info: ToolInfo
    result_stdout: str = ""
    result_stderr: str = ""


def _child_environment(*directories: Path) -> dict[str, str]:
    """Prioritize the chosen kit in a private child environment."""
    env = os.environ.copy()
    old_parts = env.get("PATH", "").split(os.pathsep)
    selected = [str(path.resolve()) for path in directories if path.is_dir()]
    folded = {part.casefold() for part in selected}
    inherited = [
        part
        for part in old_parts
        if part and part.casefold() not in folded and not _contains_qt_or_mingw_runtime(Path(part))
    ]
    system_dirs = []
    system_root = env.get("SystemRoot") or env.get("WINDIR")
    if system_root:
        system_dirs = [
            str(path)
            for path in (Path(system_root) / "System32", Path(system_root))
            if path.is_dir()
        ]
    env["PATH"] = os.pathsep.join([*selected, *system_dirs, *inherited])
    return env


def _contains_qt_or_mingw_runtime(directory: Path) -> bool:
    try:
        return any(
            (directory / marker).is_file()
            for marker in ("qmake.exe", "Qt5Core.dll", "g++.exe", "mingw32-make.exe")
        )
    except OSError:
        return False


def _run_tool(
    name: str,
    path: Path | None,
    args: list[str],
    *,
    source: str | None = None,
    extra_bins: tuple[Path, ...] = (),
    timeout: float = _PROBE_TIMEOUT,
) -> _Probe:
    if path is None:
        return _Probe(ToolInfo(name, "missing", detail="Executable was not discovered"))
    normalized = path.expanduser().absolute()
    if not normalized.is_file():
        return _Probe(
            ToolInfo(
                name,
                "missing",
                str(normalized),
                detail="Executable file was not found at this candidate path",
                discovery_source=source,
            )
        )
    try:
        result = CommandRunner(timeout=timeout, max_output_bytes=16_384).run(
            str(normalized),
            args,
            env=_child_environment(normalized.parent, *extra_bins),
        )
        output = (result.stdout + result.stderr).strip()
        version = re.search(r"\d+(?:\.\d+){1,3}", output)
        success = result.returncode == 0
        info = ToolInfo(
            name=name,
            status="installed" if success else "execution_failed",
            path=str(normalized),
            version=(version.group(0) if version else output[:160]) or None,
            detail=None if success else f"Command exited with status {result.returncode}",
            found=True,
            launched=True,
            returncode=result.returncode,
            duration_seconds=result.duration_seconds,
            stdout=result.stdout,
            stderr=result.stderr,
            discovery_source=source,
        )
        return _Probe(info, result.stdout, result.stderr)
    except CommandTimeoutError as exc:
        return _Probe(
            ToolInfo(
                name,
                "timeout",
                str(normalized),
                detail=str(exc),
                found=True,
                launched=True,
                duration_seconds=exc.duration_seconds,
                stdout=exc.stdout,
                stderr=exc.stderr,
                discovery_source=source,
            ),
            exc.stdout,
            exc.stderr,
        )
    except CommandExecutionError as exc:
        blocked = exc.winerror in {5, 1260} or exc.errno in {1, 13}
        return _Probe(
            ToolInfo(
                name,
                "blocked" if blocked else "launch_failed",
                str(normalized),
                detail=(
                    f"{exc}; Windows error={exc.winerror}; errno={exc.errno}"
                    if exc.winerror is not None or exc.errno is not None
                    else str(exc)
                ),
                found=True,
                launched=False,
                windows_error_code=exc.winerror,
                discovery_source=source,
            )
        )


def _probe(
    name: str,
    configured: Path | None,
    candidates: list[str],
    args: list[str],
    required: bool = False,
    event_callback: Callable[[str, str, str], None] | None = None,
) -> ToolInfo:
    """Compatibility wrapper retained for existing detector consumers/tests."""
    candidate = configured
    source = "configuration" if configured else None
    if candidate is None:
        found = shutil.which(name) or shutil.which(f"{name}.exe")
        if found:
            candidate, source = Path(found), "PATH"
    if candidate is None:
        for raw in candidates:
            possible = Path(raw)
            if possible.is_file():
                candidate, source = possible, "fallback"
                break
    if configured is not None and not configured.expanduser().is_file():
        info = ToolInfo(
            name,
            "invalid",
            str(configured.expanduser().absolute()),
            required=required,
            detail="Configured executable does not exist",
            discovery_source="configuration",
        )
        return info
    if name == "git" and event_callback:
        event_callback("git_probe", "started", "Git version probe started")
    info = _run_tool(name, candidate, args, source=source).info
    info.required = required
    if name == "git" and event_callback:
        message = f"Git probe status={info.status}; exit={info.returncode}"
        if info.duration_seconds is not None:
            message += f"; duration_ms={info.duration_seconds * 1000:.1f}"
        event_callback("git_probe", "completed", message)
    return info


def _read_kit_metadata(settings: Settings) -> tuple[dict[str, Any], str | None]:
    if not settings.qt_kit_metadata:
        return {}, None
    path = settings.qt_kit_metadata.expanduser()
    try:
        if path.stat().st_size > 65_536:
            return {}, "Qt kit metadata exceeds the 64 KiB size limit"
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, f"Qt kit metadata could not be read: {exc}"
    if not isinstance(raw, dict):
        return {}, "Qt kit metadata must be a JSON object"
    if not any(raw.get(key) for key in ("qmake", "qt_installation_root", "qt_installation")):
        return {}, "Qt kit metadata must provide qmake or qt_installation_root"
    return raw, None


def _unique(candidates: list[_Candidate]) -> list[_Candidate]:
    seen: set[str] = set()
    result: list[_Candidate] = []
    for candidate in candidates:
        key = os.path.normcase(str(candidate.path.expanduser().absolute()))
        if key not in seen:
            seen.add(key)
            result.append(candidate)
    return result


def _qmake_candidates(settings: Settings, metadata: dict[str, Any]) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    if settings.qmake_path is not None:
        return [_Candidate(settings.qmake_path, "explicit_configuration", True)]
    if settings.qt_installation is not None:
        return [
            _Candidate(
                settings.qt_installation / "bin" / "qmake.exe", "explicit_configuration", True
            )
        ]
    if metadata.get("qmake"):
        return [_Candidate(Path(str(metadata["qmake"])), "kit_metadata", True)]
    metadata_root = metadata.get("qt_installation_root") or metadata.get("qt_installation")
    if metadata_root:
        return [_Candidate(Path(str(metadata_root)) / "bin" / "qmake.exe", "kit_metadata", True)]
    for key in ("DNA_QMAKE_PATH", "QT_QMAKE_EXECUTABLE", "QMAKE"):
        if os.environ.get(key):
            return [_Candidate(Path(os.environ[key]), f"environment:{key}", True)]
    qtdir = os.environ.get("QTDIR") or os.environ.get("QT_ROOT")
    if qtdir:
        candidates.append(_Candidate(Path(qtdir) / "bin" / "qmake.exe", "environment:QTDIR"))
    path_qmake = shutil.which("qmake") or shutil.which("qmake.exe")
    if path_qmake:
        candidates.append(_Candidate(Path(path_qmake), "PATH"))
    roots = _qt_roots()
    discovered: list[_Candidate] = []
    for root in roots:
        discovered.extend(_scan_qmake(root))
    host_64bit = sys.maxsize > 2**32

    def preference(candidate: _Candidate) -> tuple[int, int, str]:
        name = str(candidate.path).lower()
        non_desktop = any(token in name for token in ("android", "winrt", "wasm", "msvc"))
        width_mismatch = ("_32" in name) if host_64bit else ("_64" in name)
        return (int(non_desktop), int(width_mismatch), name)

    candidates.extend(sorted(discovered, key=preference))
    return [
        candidate for candidate in _unique(candidates)
        if not _excluded_kit(candidate.path)
    ]


def _excluded_kit(path: Path) -> bool:
    kit = path.parent.parent.name.lower()
    return kit.startswith(("wasm", "android", "ios", "winrt", "msvc", "tvos", "watchos"))


def _qt_roots() -> list[Path]:
    raw_roots: list[Path] = []
    for key in ("QT_ROOT", "QTDIR", "QT_INSTALL_ROOT"):
        if os.environ.get(key):
            raw_roots.append(Path(os.environ[key]))
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        value = os.environ.get(key)
        if value:
            base = Path(value)
            raw_roots.extend((base / "Qt", base / "Programs" / "Qt"))
    # Bounded conventional roots are fallbacks, not the sole discovery mechanism.
    raw_roots.extend((Path("C:/Qt"), Path("D:/Qt")))
    result: list[Path] = []
    seen: set[str] = set()
    for root in raw_roots:
        key = os.path.normcase(str(root.absolute()))
        if key not in seen and root.is_dir():
            seen.add(key)
            result.append(root)
    return result


def _scan_qmake(root: Path) -> list[_Candidate]:
    """Inspect at most two directory levels under known Qt roots."""
    found: list[_Candidate] = []
    visited = 0
    frontier = [root]
    for depth in range(3):
        next_frontier: list[Path] = []
        for parent in frontier:
            qmake = parent / "bin" / "qmake.exe"
            if qmake.is_file():
                found.append(_Candidate(qmake, "bounded_qt_root_discovery"))
            if depth == 2:
                continue
            try:
                children = sorted(parent.iterdir(), key=lambda item: item.name.casefold())
            except OSError:
                continue
            for child in children:
                visited += 1
                if visited >= _DISCOVERY_LIMIT:
                    return found
                if child.is_dir() and not child.is_symlink():
                    next_frontier.append(child)
        frontier = next_frontier
    return found


def _tool_candidates(
    name: str,
    setting: Path | None,
    metadata: dict[str, Any],
    metadata_key: str,
    env_names: tuple[str, ...],
    related_bins: list[Path],
) -> list[_Candidate]:
    if setting is not None:
        return [_Candidate(setting, "explicit_configuration", True)]
    if metadata.get(metadata_key):
        return [_Candidate(Path(str(metadata[metadata_key])), "kit_metadata", True)]
    for key in env_names:
        if os.environ.get(key):
            value = os.environ[key]
            possible = Path(value)
            if not possible.is_file():
                resolved = shutil.which(value)
                if resolved:
                    possible = Path(resolved)
            if possible.is_dir():
                possible = possible / f"{name}.exe"
            return [_Candidate(possible, f"environment:{key}", True)]
    for key in ("MINGW_ROOT", "MINGW_HOME"):
        if os.environ.get(key):
            root = Path(os.environ[key])
            candidate = root / "bin" / f"{name}.exe"
            return [_Candidate(candidate, f"environment:{key}", True)]
    result: list[_Candidate] = []
    on_path = shutil.which(name) or shutil.which(f"{name}.exe")
    if on_path:
        result.append(_Candidate(Path(on_path), "PATH"))
    result.extend(
        _Candidate(directory / f"{name}.exe", "qt_kit_tools") for directory in related_bins
    )
    return _unique(result)


def _qt_arch(text: str, prefix: Path) -> str | None:
    if re.search(r"(?:^|[-_])(?:64|x64)(?:$|[-_])|x86_64", str(prefix).lower()):
        return "x64"
    if re.search(r"(?:^|[-_])32(?:$|[-_])|i[3-6]86", str(prefix).lower()):
        return "x86"
    lowered = text.lower()
    if "x86_64" in lowered or "64" in lowered:
        return "x64"
    if "i386" in lowered or "i686" in lowered or "32" in lowered:
        return "x86"
    return None


def _compiler_arch(target: str) -> str | None:
    lowered = target.lower()
    if lowered.startswith(("x86_64-", "aarch64-")):
        return "x64"
    if lowered.startswith(("i686-", "i586-", "i386-")):
        return "x86"
    return None


def _mingw_kit_compatible(qt_root: Path, compiler_path: Path) -> bool | None:
    qt_match = re.search(r"mingw(\d+)_", qt_root.name.lower())
    compiler_match = re.search(r"mingw(\d+)_", compiler_path.parent.parent.name.lower())
    if not qt_match or not compiler_match:
        return None
    qt_version = qt_match.group(1)
    compiler_version = compiler_match.group(1)
    return compiler_version == qt_version or compiler_version == f"{qt_version}0"


def _related_tool_bins(qt_root: Path) -> list[Path]:
    roots: list[Path] = []
    parents = list(qt_root.parents)
    if len(parents) > 1:
        roots.append(parents[1] / "Tools")
    if len(parents) > 2:
        roots.append(parents[2] / "Tools")
    bins: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            children = sorted(root.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            continue
        for child in children[:_DISCOVERY_LIMIT]:
            bin_dir = child / "bin"
            key = os.path.normcase(str(bin_dir.absolute()))
            if bin_dir.is_dir() and key not in seen:
                seen.add(key)
                bins.append(bin_dir)
    return bins


def _qmake_query(qmake: Path, key: str, source: str, timeout: float) -> _Probe:
    return _run_tool(f"qmake {key}", qmake, ["-query", key], source=source, timeout=timeout)


def _choose_qmake(
    settings: Settings,
    metadata: dict[str, Any],
    metadata_error: str | None,
) -> tuple[ToolInfo, dict[str, str], list[str]]:
    candidates = _qmake_candidates(settings, metadata)
    diagnostics: list[str] = []
    last = ToolInfo(_QMAKE, "missing", detail="qmake was not discovered")
    query_keys = ("QT_VERSION", "QMAKE_XSPEC", "QT_INSTALL_PREFIX", "QT_INSTALL_BINS")
    if metadata_error:
        diagnostics.append(metadata_error)
        if settings.qmake_path is None and settings.qt_installation is None:
            return (
                ToolInfo(
                    _QMAKE,
                    "invalid",
                    str(settings.qt_kit_metadata),
                    detail=metadata_error,
                    discovery_source="kit_metadata",
                ),
                {},
                diagnostics,
            )
    for candidate in candidates:
        path = candidate.path.expanduser().absolute()
        if not path.is_file():
            last = ToolInfo(
                _QMAKE,
                "invalid" if candidate.explicit else "missing",
                str(path),
                detail="Explicit qmake path does not exist"
                if candidate.explicit
                else "Candidate not found",
                found=False,
                discovery_source=candidate.source,
            )
            diagnostics.append(last.detail or "qmake candidate not found")
            if candidate.explicit:
                break
            continue
        if _excluded_kit(path):
            reason = f"Select a Windows desktop MinGW kit. Unsupported kit: {path}"
            return ToolInfo(_QMAKE, "unsupported", str(path), detail=reason), {}, [reason]
        values: dict[str, str] = {}
        query_probes: list[_Probe] = []
        for key in query_keys:
            probe = _qmake_query(
                path, key, candidate.source, min(settings.subprocess_timeout, _PROBE_TIMEOUT)
            )
            query_probes.append(probe)
            if probe.info.status == "installed":
                values[key] = probe.result_stdout.strip()
            else:
                last = replace(probe.info, name=_QMAKE)
                diagnostics.append(f"{path} query {key}: {probe.info.status}: {probe.info.detail}")
                break
        else:
            version = values["QT_VERSION"]
            spec = values["QMAKE_XSPEC"]
            if not version.startswith("5."):
                last = ToolInfo(
                    _QMAKE,
                    "unsupported",
                    str(path),
                    version,
                    detail=f"Qt {version} is outside the supported Qt 5.x adapter",
                    found=True,
                    launched=True,
                    returncode=0,
                    discovery_source=candidate.source,
                )
                diagnostics.append(last.detail or "Unsupported Qt")
                if candidate.explicit:
                    break
                continue
            if spec.lower() != "win32-g++":
                last = ToolInfo(
                    _QMAKE,
                    "unsupported",
                    str(path),
                    version,
                    detail=f"Unsupported qmake compiler spec: {spec}",
                    found=True,
                    launched=True,
                    returncode=0,
                    discovery_source=candidate.source,
                )
                diagnostics.append(last.detail or "Unsupported qmake compiler spec")
                if candidate.explicit:
                    break
                continue
            install_root = Path(values["QT_INSTALL_PREFIX"]).resolve()
            qmake_bins = Path(values["QT_INSTALL_BINS"]).resolve()
            actual_bins = path.parent.resolve()
            if settings.qt_installation is not None and os.path.normcase(
                str(settings.qt_installation.expanduser().resolve())
            ) != os.path.normcase(str(install_root)):
                last = ToolInfo(
                    _QMAKE,
                    "incompatible",
                    str(path),
                    version,
                    detail=(
                        "Selected qmake does not belong to the explicitly configured "
                        "Qt installation"
                    ),
                    found=True,
                    launched=True,
                    returncode=0,
                    discovery_source=candidate.source,
                )
                diagnostics.append(last.detail or "Configured Qt/qmake mismatch")
                if candidate.explicit:
                    break
                continue
            if os.path.normcase(str(qmake_bins)) != os.path.normcase(str(actual_bins)):
                last = ToolInfo(
                    _QMAKE,
                    "incompatible",
                    str(path),
                    version,
                    detail=(
                        "qmake's reported Qt bin directory differs from its executable directory"
                    ),
                    found=True,
                    launched=True,
                    returncode=0,
                    discovery_source=candidate.source,
                )
                diagnostics.append(last.detail or "Qt path mismatch")
                if candidate.explicit:
                    break
                continue
            return (
                ToolInfo(
                    _QMAKE,
                    "installed",
                    str(path),
                    version,
                    detail=f"Qt {version}; {spec}; validated query interface",
                    found=True,
                    launched=True,
                    returncode=0,
                    duration_seconds=sum(
                        probe.info.duration_seconds or 0 for probe in query_probes
                    ),
                    stdout="\n".join(probe.result_stdout.strip() for probe in query_probes),
                    discovery_source=candidate.source,
                ),
                {
                    **values,
                    "QT_INSTALL_PREFIX": str(install_root),
                    "QT_INSTALL_BINS": str(qmake_bins),
                },
                [],
            )
        if candidate.explicit:
            break
    if not candidates and not metadata_error:
        last = ToolInfo(
            _QMAKE, "missing", detail="No qmake found via configuration, PATH, or bounded Qt roots"
        )
    return last, {}, diagnostics


def _build_toolchain(
    settings: Settings,
    metadata: dict[str, Any],
    metadata_error: str | None,
) -> tuple[QtToolchain, list[ToolInfo]]:
    qmake_info, query, diagnostics = _choose_qmake(settings, metadata, metadata_error)
    if not query:
        profile = QtToolchain(
            None,
            None,
            None,
            qmake_info.path,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            "qmake",
            None,
            None,
            qmake_info.discovery_source,
            qmake_info.status,
            "unknown",
            diagnostics,
        )
        return profile, [
            qmake_info,
            ToolInfo("Qt installation", qmake_info.status, detail=qmake_info.detail),
            ToolInfo("moc", "missing"),
            ToolInfo("uic", "missing"),
            ToolInfo("rcc", "missing"),
            ToolInfo("g++", "missing"),
            ToolInfo("mingw32-make", "missing"),
        ]

    qt_root = Path(query["QT_INSTALL_PREFIX"])
    qt_bins = Path(query["QT_INSTALL_BINS"])
    related_bins = _related_tool_bins(qt_root)
    tools: list[ToolInfo] = [qmake_info]
    qt_tools: dict[str, ToolInfo] = {}
    for name in ("moc", "uic", "rcc"):
        qt_tools[name] = _run_tool(
            name,
            qt_bins / f"{name}.exe",
            ["--version"],
            source="selected_qt_installation",
            extra_bins=(qt_bins,),
        ).info
        tools.append(qt_tools[name])

    compiler_candidates = _tool_candidates(
        "g++",
        settings.compiler_path,
        metadata,
        "compiler",
        ("CXX", "MINGW_CXX"),
        related_bins,
    )
    make_candidates = _tool_candidates(
        "mingw32-make",
        settings.make_path,
        metadata,
        "make",
        ("MINGW_MAKE",),
        related_bins,
    )
    qt_arch = _qt_arch(query.get("QT_ARCH", ""), qt_root)
    compiler_info: ToolInfo | None = None
    compiler_target: str | None = None
    compatibility_rejections: list[str] = []
    for candidate in compiler_candidates:
        probe = _run_tool(
            "g++",
            candidate.path,
            ["--version"],
            source=candidate.source,
        )
        if candidate.explicit and probe.info.status == "missing":
            probe.info.status = "invalid"
            probe.info.detail = "Explicit compiler path does not exist or is not a file"
        if probe.info.status != "installed":
            compiler_info = probe.info
            if candidate.explicit:
                break
            continue
        target_probe = _run_tool(
            "g++ target",
            candidate.path,
            ["-dumpmachine"],
            source=candidate.source,
        )
        target = (
            target_probe.result_stdout.strip() if target_probe.info.status == "installed" else ""
        )
        arch = _compiler_arch(target)
        gcc_banner = probe.info.stdout.lower()
        family_ok = ("g++" in gcc_banner or "gcc" in gcc_banner) and "clang" not in gcc_banner
        kit_match = _mingw_kit_compatible(qt_root, candidate.path)
        if (
            not family_ok
            or not target.lower().endswith("w64-mingw32")
            or not arch
            or not qt_arch
            or arch != qt_arch
            or kit_match is False
        ):
            compiler_info = probe.info
            compatibility_rejections.append(
                f"Compiler {candidate.path} family/target {target or 'unknown'} is "
                f"incompatible with Qt MinGW architecture {qt_arch or 'unknown'}"
            )
            if candidate.explicit:
                break
            continue
        compiler_info = probe.info
        compiler_target = target
        break
    if compiler_info is None:
        compiler_info = ToolInfo("g++", "missing", detail="No MinGW compiler was discovered")
    tools.append(compiler_info)
    if (
        compiler_info.path
        and settings.make_path is None
        and not metadata.get("make")
        and not os.environ.get("MINGW_MAKE")
    ):
        compiler_bin = Path(compiler_info.path).parent
        make_candidates = _unique(
            [_Candidate(compiler_bin, "selected_compiler_toolchain"), *make_candidates]
        )
    make_info = ToolInfo("mingw32-make", "missing", detail="No compatible GNU make discovered")
    compiler_directory = Path(compiler_info.path).parent if compiler_info.path else None
    for candidate in make_candidates:
        probe = _run_tool("mingw32-make", candidate.path, ["--version"], source=candidate.source)
        make_info = probe.info
        if candidate.explicit and make_info.status == "missing":
            make_info.status = "invalid"
            make_info.detail = "Explicit make path does not exist or is not a file"
        if make_info.status != "installed":
            if candidate.explicit:
                break
            continue
        make_text = (probe.result_stdout + probe.result_stderr).lower()
        if "gnu make" not in make_text:
            make_info.status = "incompatible"
            make_info.detail = "Selected make executable is not GNU Make"
            if candidate.explicit:
                break
            continue
        if "x86_64" in make_text and qt_arch != "x64":
            make_info.status = "incompatible"
            make_info.detail = "Selected GNU Make architecture does not match the Qt kit"
            if candidate.explicit:
                break
            continue
        if any(token in make_text for token in ("i686", "i586", "i386")) and qt_arch != "x86":
            make_info.status = "incompatible"
            make_info.detail = "Selected GNU Make architecture does not match the Qt kit"
            if candidate.explicit:
                break
            continue
        if (
            candidate.explicit
            or compiler_directory is None
            or candidate.path.parent == compiler_directory
        ):
            break
        if any(token in make_text for token in ("x86_64", "i686", "i586", "i386")):
            break
        make_info.status = "incompatible"
        make_info.detail = "GNU Make architecture could not be verified against the compiler kit"

    tools.append(make_info)
    if qmake_info.discovery_source:
        tools[0].detail = (
            tools[0].detail or ""
        ) + f"; discovered via {qmake_info.discovery_source}"

    problems: list[str] = []
    if qmake_info.status != "installed":
        problems.append(f"qmake validation status: {qmake_info.status}")
    if compiler_info.status != "installed":
        problems.append(f"MinGW compiler status: {compiler_info.status}")
    if make_info.status != "installed":
        problems.append(f"mingw32-make status: {make_info.status}")
    spec = query["QMAKE_XSPEC"]
    if spec.lower() != "win32-g++":
        problems.append(f"qmake reports unsupported compiler family: {spec}")
    if not compiler_target:
        problems.append("Compiler target architecture could not be verified against Qt")
    for name, tool in qt_tools.items():
        if tool.status != "installed":
            problems.append(f"Required Qt tool {name} status: {tool.status}")
        elif (
            tool.version and tool.version.rsplit(".", 1)[0] != query["QT_VERSION"].rsplit(".", 1)[0]
        ):
            problems.append(
                f"Qt tool {name} version {tool.version} does not match Qt {query['QT_VERSION']}"
            )
    if qmake_info.status == "unsupported":
        validation_status = "unsupported"
    elif any(tool.status == "timeout" for tool in tools):
        validation_status = "timeout"
    elif any(tool.status == "blocked" for tool in tools):
        validation_status = "blocked"
    elif any(tool.status == "launch_failed" for tool in tools):
        validation_status = "launch_failed"
    elif any(tool.status == "execution_failed" for tool in tools):
        validation_status = "execution_failed"
    elif any(tool.status == "invalid" for tool in tools):
        validation_status = "invalid"
    elif any(tool.status == "missing" for tool in tools):
        validation_status = "missing"
    elif problems:
        validation_status = (
            "incompatible" if qmake_info.status == "installed" else qmake_info.status
        )
    else:
        validation_status = "validated"
    profile = QtToolchain(
        qt_version=query["QT_VERSION"],
        qt_installation_root=str(qt_root),
        qt_bin_directory=str(qt_bins),
        qmake_path=qmake_info.path,
        compiler_path=compiler_info.path,
        compiler_version=compiler_info.version,
        compiler_target=compiler_target,
        make_path=make_info.path,
        moc_path=qt_tools["moc"].path,
        uic_path=qt_tools["uic"].path,
        rcc_path=qt_tools["rcc"].path,
        build_system="qmake",
        compiler_family="MinGW" if compiler_target else None,
        qmake_xspec=spec,
        discovery_source=qmake_info.discovery_source,
        validation_status=validation_status,
        compatibility="compatible" if validation_status == "validated" else "unverified",
        diagnostics=[*diagnostics, *problems],
    )
    qt_info = ToolInfo(
        "Qt installation",
        "installed" if validation_status == "validated" else validation_status,
        str(qt_root),
        query["QT_VERSION"],
        detail="; ".join(problems) if problems else "Qt 5 MinGW kit validated",
        found=True,
        launched=True,
        returncode=0,
        discovery_source=qmake_info.discovery_source,
    )
    return profile, [qmake_info, qt_info, *qt_tools.values(), compiler_info, make_info]


def detect_environment(
    settings: Settings | None = None,
    *,
    event_callback: Callable[[str, str, str], None] | None = None,
) -> EnvironmentReport:
    """Discover and validate a Qt 5 MinGW kit; never run a full build here."""
    cfg = settings or Settings()
    metadata, metadata_error = _read_kit_metadata(cfg)
    profile, qt_tools = _build_toolchain(cfg, metadata, metadata_error)
    git = (
        _probe("git", None, [], ["--version"], True, event_callback)
        if event_callback
        else _probe("git", None, [], ["--version"], True)
    )
    # Neither executable is used by the qmake adapter. Inventory only.
    optional = []
    for name in ("cmake", "ninja"):
        location = shutil.which(name)
        optional.append(ToolInfo(name, "found" if location else "missing", location,
                                 found=bool(location), detail="Optional tool; not launched"))
    return EnvironmentReport(
        platform.platform(),
        sys.version.split()[0],
        [git, *qt_tools, *optional],
        toolchain=profile,
    )
