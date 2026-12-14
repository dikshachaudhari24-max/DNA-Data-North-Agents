# Qt toolchain discovery and validation

> For DNA 0.4 desktop testing use the [dashboard guide](dashboard.md) and [Qt Creator installer](qtcreator.md). The older CLI, build and Test IR details below describe development workflows. Desktop runs never stage sources or invoke a build.


DNA currently supports Windows Qt 5 Widgets projects built with qmake and MinGW. Tool discovery is deterministic and bounded; normal `dna doctor`, build preflight, and test runs do not compile a smoke project.

## Discovery order

For qmake, DNA checks:

1. `DNA_QMAKE_PATH` / `Settings.qmake_path`, then `Settings.qt_installation`.
2. Explicit kit metadata from `DNA_QT_KIT_METADATA` / `Settings.qt_kit_metadata` (`qmake` or `qt_installation_root`).
3. `QT_QMAKE_EXECUTABLE`, `QMAKE`, `QTDIR`, and `QT_ROOT`.
4. `qmake` on `PATH`.
5. Bounded inspection under Qt roots from `QT_ROOT`, `QTDIR`, Qt-related Program Files/Local AppData directories, and conventional `C:\Qt` / `D:\Qt` fallback roots.

Root discovery inspects no more than two directory levels and caps directory entries per root. There is no complete-volume scan. Explicit selections are authoritative: if a configured qmake, Qt installation, kit metadata, compiler, or make path is invalid, DNA reports the error and does not silently substitute another toolchain. When several discovered qmake installations exist, desktop MinGW kits matching the host architecture are preferred; unsupported Qt versions and compiler specs are skipped in favor of later discovered candidates.

Compiler selection checks, in order, explicit settings, kit metadata, `CXX` / `MINGW_CXX`, `MINGW_ROOT` / `MINGW_HOME`, `PATH`, and the selected Qt installation's adjacent `Tools` directories. Make selection follows explicit settings, metadata, MinGW environment variables, the selected compiler's directory, `PATH`, then the Qt kit's adjacent `Tools`. The selected compiler must identify as GCC/MinGW and report a target architecture compatible with the Qt kit. qmake, moc, uic, rcc, compiler, and GNU make are launched and version-queried; file existence alone is not considered validation.

Kit metadata is a small JSON object, for example:

```json
{
  "qt_installation_root": "C:/Qt/5.15.2/mingw81_64",
  "compiler": "C:/Qt/Tools/mingw810_64/bin/g++.exe",
  "make": "C:/Qt/Tools/mingw810_64/bin/mingw32-make.exe"
}
```

The metadata field provides a stable handoff for a future Qt Creator integration. DNA does not currently read Qt Creator active-kit state and this task does not add a plugin.

## Execution and diagnostics

`CommandRunner` launches an absolute executable with a structured argument list and `shell=False`, captures bounded stdout/stderr, records duration/exit code, and enforces a timeout. Launch errors include `errno` and Windows error code when available. Each process receives a copied environment: selected Qt and MinGW `bin` directories are prioritized, conflicting Qt/MinGW `PATH` entries are filtered, Windows system directories remain available, and the parent process environment is unchanged.

`EnvironmentReport.tools` retains its legacy fields and names. It now records whether a tool was found and launched, the command result, timing, discovery source, and diagnostics. `EnvironmentReport.toolchain` contains the selected Qt root/version, qmake, compiler target/version, make and Qt utility paths, qmake spec, and compatibility status. A qmake query failure is reported as execution failure, timeout, launch failure, or blocked launch; it is not reported as missing. Qt 6, non-MinGW specs, missing required tools, family mismatch, architecture mismatch, and inconsistent qmake paths are not marked operational.

The build manager consumes one validated profile per operation rather than inferring compatibility from directory names or repeating qmake version probes. A test run preflights one profile and passes it through build and execution; a later run rediscovers the toolchain, so changed configuration or files are not hidden by a persistent cache. `dna agent doctor` reports qmake/toolchain readiness separately from local model connectivity. Ordinary detection does not claim compilation or runtime verification.

## Explicit smoke test

Run a DNA-owned Qt Widgets/Qt Test program through qmake, MinGW make, and runtime:

```powershell
.\.venv\Scripts\python.exe -m dna doctor --toolchain-smoke-test
```

The smoke test creates a unique workspace, records qmake/build/runtime logs on failure, and removes only its own workspace on success. It verifies a generated `QWidget` test and requires both successful compilation and a successful Qt Test XML record. It does not build or execute a supplied application. The smoke test is never run during ordinary detection.

## Investigation record

In the environment used for this implementation, the reported `D:\Qt\5.15.2\mingw81_64\bin\qmake.exe` exists and executed successfully both through direct Python `subprocess.run` and DNA's `CommandRunner`. Its queries reported Qt 5.15.2, `win32-g++`, the expected Qt prefix, and the expected Qt bin directory. Absolute g++, MinGW make, moc, uic, and rcc paths also launched successfully in both methods. An earlier `qmake -query QT_ARCH` experiment returned exit code 101 and `**Unknown**`; that query is not required by the detector and is no longer used. The earlier `Illegal System DLL Relocation` report was not reproducible, so its original environment-specific cause remains unestablished.

The explicit native smoke test in this environment completed qmake, compilation, and a QWidget Qt Test run with exit code 0. This is real local toolchain evidence, not a mocked result. It does not establish compatibility with Qt 6, MSVC, QML, CMake, or other machines.
