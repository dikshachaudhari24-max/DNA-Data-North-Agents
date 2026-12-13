# Qt Creator connection

DNA currently integrates with **Qt Creator 21.0.0** through a Qt Creator Lua
extension and an External Tool entry. The extension adds a DNA-marked action to
the Tools menu and uses the supplied infinity-arrow SVG. The action invokes
Qt Creator's `CurrentProject:Path` variable, so the action follows whichever
project is active when clicked. It does not add DNA files or plugins to the Qt
application being tested.

This environment's Qt Creator installation contains the Lua extension runtime
but does not contain the C++ Plugin Development SDK. The integration is
therefore a Qt Creator 21 Lua extension, not a compiled C++ plugin. Compatibility
with other Qt Creator releases is unverified.

## Install

Install DNA in the Python 3.12 environment that Qt Creator can access. From the
DNA repository:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m dna doctor
```

For an environment that does not use the repository virtual environment, install
DNA into a dedicated Python environment and place its `dna` command on the
`PATH` inherited by Qt Creator. Then install the extension and tool definition:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/install_qtcreator_plugin.ps1
```

If the `dna` executable is not on `PATH`, provide its full path:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/install_qtcreator_plugin.ps1 `
  -DnaExecutable 'D:\DNA\.venv\Scripts\dna.exe'
```

Restart Qt Creator. Use **Tools > DNA > Open DNA Dashboard**, or press
**Ctrl+Alt+D**. The handoff opens or focuses the local dashboard and selects the
currently open project automatically. The command's working directory is the
user's local application-data directory, keeping the target app's `.env` and
source tree out of DNA's configuration and workspaces.

The installer writes the Lua extension under
`%APPDATA%\QtProject\qtcreator\lua-plugins\dna` and the External Tool under
`%APPDATA%\QtProject\qtcreator\externaltools`. `-QtCreatorConfigRoot` can point
to a separate Qt Creator configuration directory for isolated testing.

## Handoff and security

The plugin passes the active project path as a process argument to
`dna dashboard-open`. The launcher validates that it is an existing directory.
When a dashboard is already running, it posts the path to a loopback-only
endpoint protected by a random 256-bit bearer token stored in DNA's local
dashboard data directory. The dashboard checks the project with its existing
read-only inspector and records the selected project. The handoff does not
accept shell commands or start target-app code. Native execution still requires
the dashboard's separate trust confirmation.

The launcher checks for the project-library API before handing off to an
already-running dashboard. If an older dashboard process occupies the port,
close it and run the Qt Creator action again so the current version can start.

The dashboard and its API bind only to `127.0.0.1`. Qt Creator uses MCP only
inside DNA's existing LangGraph testing workflow; the plugin handoff itself is
not an MCP call. Inference remains on the configured local Ollama endpoint.

## Prerequisites and limits

For AI-assisted planning, install and start Ollama locally, install the exact
model configured in `dna model status`, then verify it with:

```powershell
python -m dna model status
python -m dna model test
```

Fully structured requirements are handled by deterministic planning where the
existing planner supports them. The dashboard accepts a project-specific CSV;
before execution it displays the parsed expected values and requires the user
to confirm that the CSV is the independent oracle. DNA checks that the file
fingerprint has not changed since that review. Other attachment types and
chat-generated expected values are not treated as authoritative inputs.

The Qt testing adapter remains limited to the documented Windows Qt 5 Widgets,
qmake, MinGW, and Qt Test subset. Qt Quick/QML, Qt 6, CMake, MSVC, imported
qmake `.pri` projects, external SDK/library linkage, arbitrary qmake logic,
runtime-only widget discovery, and multi-module execution in one request are
not verified. See [the main dashboard guide](dashboard.md) and
[supported project limits](../README.md#supported-projects).
