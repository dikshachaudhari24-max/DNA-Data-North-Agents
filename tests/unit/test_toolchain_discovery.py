import os
from pathlib import Path

import pytest

from dna.core.config import Settings
from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.environment import detector
from dna.environment.detector import _Probe
from dna.environment.models import EnvironmentReport, QtToolchain, ToolInfo
from dna.environment.smoke import run_toolchain_smoke_test
from dna.execution.models import CommandResult


def _kit(tmp_path: Path, arch: str = "64") -> tuple[Path, Path, Path]:
    qt = tmp_path / "AlternateQt" / "5.15.2" / f"mingw81_{arch}"
    qt_bin = qt / "bin"
    tool_bin = tmp_path / "AlternateQt" / "Tools" / f"mingw810_{arch}" / "bin"
    qt_bin.mkdir(parents=True)
    tool_bin.mkdir(parents=True)
    qmake = qt_bin / "qmake.exe"
    compiler = tool_bin / "g++.exe"
    make = tool_bin / "mingw32-make.exe"
    for path in (qmake, compiler, make):
        path.touch()
    for name in ("moc.exe", "uic.exe", "rcc.exe"):
        (qt_bin / name).touch()
    return qmake, compiler, make


def _mock_probe(monkeypatch: pytest.MonkeyPatch, version: str = "5.15.2") -> None:
    def run_tool(name, path, args, *, source=None, extra_bins=(), timeout=6.0):
        del extra_bins, timeout
        if path is None or not path.is_file():
            return _Probe(ToolInfo(name, "missing", str(path), detail="missing"))
        output = ""
        result = 0
        if name.startswith("qmake "):
            key = args[-1]
            values = {
                "QT_VERSION": version,
                "QMAKE_XSPEC": "win32-g++",
                "QT_INSTALL_PREFIX": str(path.parent.parent),
                "QT_INSTALL_BINS": str(path.parent),
            }
            output = values.get(key, "") + "\n"
        elif name in {"moc", "uic", "rcc"}:
            output = f"{name} {version}\n"
        elif name == "g++" and args == ["--version"]:
            output = "g++.exe (MinGW GCC) 8.1.0\n"
        elif name == "g++ target":
            output = "x86_64-w64-mingw32\n" if "64" in str(path) else "i686-w64-mingw32\n"
        elif name == "mingw32-make":
            target = "x86_64" if "64" in str(path) else "i686"
            output = f"GNU Make 4.2.1\nBuilt for {target}-w64-mingw32\n"
        info = ToolInfo(
            name,
            "installed" if result == 0 else "execution_failed",
            str(path),
            version,
            found=True,
            launched=True,
            returncode=result,
            duration_seconds=0.01,
            stdout=output,
            discovery_source=source,
        )
        return _Probe(info, output, "")

    monkeypatch.setattr(detector, "_run_tool", run_tool)
    monkeypatch.setattr(
        detector,
        "_probe",
        lambda name, configured, candidates, args, required=False: ToolInfo(
            name, "installed" if name == "git" else "missing", required=required
        ),
    )


def test_explicit_qmake_and_alternate_qt_root_are_validated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qmake, compiler, make = _kit(tmp_path)
    _mock_probe(monkeypatch)
    report = detector.detect_environment(
        Settings(qmake_path=qmake, compiler_path=compiler, make_path=make)
    )
    assert report.toolchain is not None
    assert report.toolchain.validation_status == "validated"
    assert report.toolchain.qmake_path == str(qmake.absolute())
    assert report.toolchain.qt_installation_root.endswith("mingw81_64")
    assert report.toolchain.compiler_target == "x86_64-w64-mingw32"


def test_explicit_invalid_qmake_does_not_fall_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_probe(monkeypatch)
    missing = tmp_path / "missing" / "qmake.exe"
    report = detector.detect_environment(Settings(qmake_path=missing))
    assert report.toolchain is not None
    assert report.toolchain.validation_status == "invalid"
    assert report.toolchain.qmake_path == str(missing.absolute())


def test_invalid_explicit_kit_metadata_does_not_select_unrelated_kit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_probe(monkeypatch)
    metadata = tmp_path / "kit.json"
    metadata.write_text("{invalid", encoding="utf-8")
    report = detector.detect_environment(Settings(qt_kit_metadata=metadata))
    assert report.toolchain is not None
    assert report.toolchain.validation_status == "invalid"
    assert report.toolchain.discovery_source == "kit_metadata"
    assert "could not be read" in (report.toolchain.diagnostics[0])


def test_path_discovery_precedes_bounded_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, compiler, make = _kit(tmp_path / "first")
    _kit(tmp_path / "second")
    _mock_probe(monkeypatch)
    monkeypatch.setattr(
        detector,
        "_qt_roots",
        lambda: [tmp_path / "first" / "AlternateQt", tmp_path / "second" / "AlternateQt"],
    )
    monkeypatch.setattr(
        detector.shutil, "which", lambda name: str(first) if name == "qmake" else None
    )
    # The explicit PATH qmake is used first; it remains independent of the scanner ordering.
    report = detector.detect_environment(Settings(compiler_path=compiler, make_path=make))
    assert report.toolchain is not None
    assert report.toolchain.discovery_source == "PATH"
    assert Path(report.toolchain.qmake_path or "") == first


def test_multiple_installations_skip_unsupported_qt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, _, _ = _kit(tmp_path / "first")
    second, compiler, make = _kit(tmp_path / "second")
    _mock_probe(monkeypatch)
    ordinary = detector._run_tool

    def mixed_versions(name, path, args, **kwargs):
        if name == "qmake QT_VERSION":
            version = "6.8.0" if "first" in str(path).lower() else "5.15.2"
            return _Probe(ToolInfo(name, "installed", str(path), version), version + "\n", "")
        if name.startswith("qmake ") and "first" in str(path).lower():
            # Return valid Qt 6 metadata so the detector rejects the framework version,
            # rather than treating the executable as missing or unlaunchable.
            key = args[-1]
            values = {
                "QT_VERSION": "6.8.0",
                "QMAKE_XSPEC": "win32-g++",
                "QT_INSTALL_PREFIX": str(path.parent.parent),
                "QT_INSTALL_BINS": str(path.parent),
            }
            value = values[key]
            return _Probe(ToolInfo(name, "installed", str(path), value), value + "\n", "")
        return ordinary(name, path, args, **kwargs)

    monkeypatch.setattr(detector, "_run_tool", mixed_versions)
    monkeypatch.setattr(
        detector,
        "_qt_roots",
        lambda: [tmp_path / "first" / "AlternateQt", tmp_path / "second" / "AlternateQt"],
    )
    monkeypatch.setattr(detector.shutil, "which", lambda _name: None)
    report = detector.detect_environment(Settings(compiler_path=compiler, make_path=make))
    assert report.toolchain is not None
    assert report.toolchain.validation_status == "validated"
    assert Path(report.toolchain.qmake_path or "") == second
    assert Path(report.toolchain.qmake_path or "") != first


def test_bounded_root_scan_finds_an_alternate_installation(tmp_path: Path) -> None:
    qmake, _, _ = _kit(tmp_path)
    candidates = detector._scan_qmake(tmp_path / "AlternateQt")
    assert any(candidate.path == qmake for candidate in candidates)
    assert len(candidates) < detector._DISCOVERY_LIMIT


@pytest.mark.parametrize(
    ("compiler_banner", "target", "expected"),
    [
        ("clang version 16", "x86_64-w64-mingw32", "incompatible"),
        ("g++ GCC 8.1", "i686-w64-mingw32", "incompatible"),
    ],
)
def test_wrong_compiler_family_or_architecture_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compiler_banner: str,
    target: str,
    expected: str,
) -> None:
    qmake, compiler, make = _kit(tmp_path)
    _mock_probe(monkeypatch)
    original = detector._run_tool

    def wrong_compiler(name, path, args, **kwargs):
        if name == "g++" and args == ["--version"]:
            info = ToolInfo(name, "installed", str(path), "16", stdout=compiler_banner)
            return _Probe(info, compiler_banner, "")
        if name == "g++ target":
            info = ToolInfo(name, "installed", str(path), stdout=target)
            return _Probe(info, target, "")
        return original(name, path, args, **kwargs)

    monkeypatch.setattr(detector, "_run_tool", wrong_compiler)
    report = detector.detect_environment(
        Settings(qmake_path=qmake, compiler_path=compiler, make_path=make)
    )
    assert report.toolchain is not None
    assert report.toolchain.validation_status == expected


def test_unsupported_qt_version_is_not_operational(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qmake, _, _ = _kit(tmp_path)
    _mock_probe(monkeypatch, "6.8.0")
    report = detector.detect_environment(Settings(qmake_path=qmake))
    assert report.toolchain is not None
    assert report.toolchain.validation_status == "unsupported"
    assert report.toolchain.compatibility == "unknown"


def test_unsupported_compiler_spec_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qmake, _, _ = _kit(tmp_path)
    _mock_probe(monkeypatch)
    ordinary = detector._run_tool

    def msvc_spec(name, path, args, **kwargs):
        if name == "qmake QMAKE_XSPEC":
            output = "win32-msvc\n"
            return _Probe(ToolInfo(name, "installed", str(path), output.strip()), output, "")
        return ordinary(name, path, args, **kwargs)

    monkeypatch.setattr(detector, "_run_tool", msvc_spec)
    report = detector.detect_environment(Settings(qmake_path=qmake))
    assert report.toolchain is not None
    assert report.toolchain.validation_status == "unsupported"


def test_environment_report_preserves_legacy_tool_json_contract() -> None:
    report = EnvironmentReport(
        "Windows",
        "3.12",
        [ToolInfo("qmake", "installed", "qmake.exe", "5.15.2")],
    )
    data = report.to_dict()
    assert data["tools"][0]["name"] == "qmake"
    assert data["toolchain"] is None
    assert data["smoke_test"] is None


def test_missing_compiler_and_missing_make_are_distinguished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qmake, compiler, make = _kit(tmp_path)
    _mock_probe(monkeypatch)
    for key in ("CXX", "MINGW_CXX", "MINGW_ROOT", "MINGW_HOME", "MINGW_MAKE"):
        monkeypatch.delenv(key, raising=False)
    compiler.unlink()
    missing_compiler = detector.detect_environment(Settings(qmake_path=qmake, make_path=make))
    assert missing_compiler.toolchain is not None
    assert missing_compiler.toolchain.validation_status == "missing", missing_compiler.toolchain
    assert any(
        "compiler status: missing" in item for item in missing_compiler.toolchain.diagnostics
    )

    compiler.touch()
    make.unlink()
    missing_make = detector.detect_environment(Settings(qmake_path=qmake, compiler_path=compiler))
    assert missing_make.toolchain is not None
    assert missing_make.toolchain.validation_status == "missing"
    assert any(
        "mingw32-make status: missing" in item for item in missing_make.toolchain.diagnostics
    )


@pytest.mark.parametrize("failure", ["blocked", "timeout"])
def test_tool_probe_preserves_launch_restrictions_and_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    executable = tmp_path / "tool.exe"
    executable.touch()

    def fail(*args, **kwargs):
        if failure == "timeout":
            raise CommandTimeoutError("probe timed out", executable=str(executable))
        raise CommandExecutionError(
            "Windows denied process startup", executable=str(executable), errno=13, winerror=5
        )

    monkeypatch.setattr(detector.CommandRunner, "run", fail)
    info = detector._run_tool("tool", executable, ["--version"]).info
    assert info.found
    assert info.launched is (failure == "timeout")
    assert info.status == failure
    if failure == "blocked":
        assert info.windows_error_code == 5


def test_child_environment_isolated_and_filters_other_qt_bins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = tmp_path / "chosen" / "bin"
    other = tmp_path / "other" / "bin"
    selected.mkdir(parents=True)
    other.mkdir(parents=True)
    (other / "qmake.exe").touch()
    original = str(other)
    monkeypatch.setenv("PATH", original)
    before = os.environ["PATH"]
    env = detector._child_environment(selected)
    assert env["PATH"].split(os.pathsep)[0] == str(selected.resolve())
    assert str(other) not in env["PATH"]
    assert os.environ["PATH"] == before


class _SmokeRunner:
    mode = "pass"

    def __init__(self, *args, **kwargs):
        pass

    def run(self, executable, args, cwd=None, env=None):
        del env
        working = Path(cwd or ".")
        if Path(executable).name.lower() == "qmake.exe":
            (working / "Makefile").write_text("all", encoding="utf-8")
            return CommandResult([executable, *args], 0, "qmake ok", "", 0.01)
        if Path(executable).name.lower() == "mingw32-make.exe":
            if self.mode != "compile-fail":
                release = working / "release"
                release.mkdir(exist_ok=True)
                (release / "dna_toolchain_smoke.exe").touch()
            code = 1 if self.mode == "compile-fail" else 0
            return CommandResult([executable, *args], code, "make", "", 0.01)
        if self.mode == "runtime-fail":
            return CommandResult([executable, *args], 1, "runtime", "failure", 0.01)
        (working / "smoke-results.xml").write_text(
            "<TestFunction name='smokeWidget'><Incident type='pass' /></TestFunction>"
        )
        return CommandResult([executable, *args], 0, "Totals: 1 passed", "", 0.01)


def _profile(tmp_path: Path) -> QtToolchain:
    qmake, compiler, make = _kit(tmp_path)
    return QtToolchain(
        qt_version="5.15.2",
        qt_installation_root=str(qmake.parent.parent),
        qt_bin_directory=str(qmake.parent),
        qmake_path=str(qmake),
        compiler_path=str(compiler),
        compiler_version="8.1.0",
        compiler_target="x86_64-w64-mingw32",
        make_path=str(make),
        moc_path=str(qmake.parent / "moc.exe"),
        uic_path=str(qmake.parent / "uic.exe"),
        rcc_path=str(qmake.parent / "rcc.exe"),
        build_system="qmake",
        compiler_family="MinGW",
        qmake_xspec="win32-g++",
        discovery_source="test",
        validation_status="validated",
        compatibility="compatible",
        diagnostics=[],
    )


@pytest.mark.parametrize(
    ("mode", "status", "stage", "compilation", "runtime"),
    [
        ("pass", "PASS", "complete", True, True),
        ("compile-fail", "FAIL", "compile", False, False),
        ("runtime-fail", "FAIL", "runtime", True, False),
    ],
)
def test_smoke_test_reports_compile_and_runtime_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    status: str,
    stage: str,
    compilation: bool,
    runtime: bool,
) -> None:
    _SmokeRunner.mode = mode
    monkeypatch.setattr("dna.environment.smoke.CommandRunner", _SmokeRunner)
    settings = Settings(workspace_dir=tmp_path / "workspaces")
    result = run_toolchain_smoke_test(_profile(tmp_path / "kit"), settings)
    assert result.status == status
    assert result.stage == stage
    assert result.compilation_verified is compilation
    assert result.runtime_verified is runtime
    if status == "PASS":
        assert not list(settings.workspace_dir.glob("toolchain-smoke-*"))
    else:
        assert result.workspace and Path(result.workspace).is_dir()
