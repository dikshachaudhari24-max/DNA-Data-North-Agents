# Windows setup

Install 64-bit Python 3.12 and Git. Install Qt 5.15.2 and its matching MinGW kit if Qt diagnostics are required. DNA never downloads or installs system tools. From the repository root run `powershell -ExecutionPolicy Bypass -File scripts/setup.ps1`, then activate `.venv\Scripts\Activate.ps1`.

The checked-in `requirements-lock.txt` pins the resolved Windows development environment. `scripts/setup.ps1` installs those versions and then installs DNA in editable mode. Regenerate the lock when intentionally upgrading dependencies. Run `scripts/verify.ps1` for the complete quality gate.

If `python` is not found, install Python 3.12 and enable the PATH option. If Qt tools show missing, set `DNA_QMAKE_PATH`, `DNA_COMPILER_PATH`, `DNA_MAKE_PATH` or `DNA_QT_INSTALLATION` in `.env`. Tool absence is diagnostic and does not affect read-only project inspection.
