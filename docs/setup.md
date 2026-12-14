# Windows setup

> For DNA 0.4 desktop testing use the [dashboard guide](dashboard.md) and [Qt Creator installer](qtcreator.md). The older CLI, build and Test IR details below describe development workflows. Desktop runs never stage sources or invoke a build.


Install 64-bit Python 3.12 and Git. For real Qt runs, install a compatible Qt 5 Widgets/Test kit, qmake, a matching MinGW compiler and `mingw32-make`. A visible interactive Windows desktop session is required for GUI tests; headless tests are marked skipped rather than passed. DNA never downloads or installs system tools. From the repository root run `powershell -ExecutionPolicy Bypass -File scripts/setup.ps1`, then activate `.venv\Scripts\Activate.ps1`.

The checked-in `requirements-lock.txt` pins the resolved Windows development environment. `scripts/setup.ps1` installs those versions and then installs DNA in editable mode. Regenerate the lock when intentionally upgrading dependencies. Run `scripts/verify.ps1` for the complete quality gate.

If `python` is not found, install Python 3.12 and enable the PATH option. If Qt tools show missing, set `DNA_QMAKE_PATH`, `DNA_COMPILER_PATH`, `DNA_MAKE_PATH` or `DNA_QT_INSTALLATION` in `.env`. Build and test timeouts are configurable as `DNA_BUILD_TIMEOUT_SECONDS` and `DNA_TEST_TIMEOUT_SECONDS`. Missing optional tools are diagnostic; a qmake/MinGW toolchain is required for `dna test`.

`dna test` does not execute the project's original `.pro`. It supports a constrained subset, generates a separate qmake test project, and retains the source snapshot and logs in the run workspace. Projects using custom `.pri` imports, external libraries, custom compiler/linker flags, or unsupported source layouts are blocked with a diagnostic. A passing plan run means compiled application classes/widgets passed the runtime-dispatched JSON actions and independent assertions; it is not a test of a shipped production executable. The default trusted native suite registry is empty. Validation suites are stored in `tests/fixtures/native_suites`; to run those compatibility fixtures, set `DNA_TEST_SUITE_DIR` to that directory.
