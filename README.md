# DNA - Data North Agents

DNA inspects a user-selected Qt project locally and checks reviewed requirements against an existing interactive Windows application. Open `dna dashboard` from the installed environment or use the Qt Creator text-editor action. No project is selected on a bare launch.

## Getting started

1. Follow the [package and Qt Creator guide](docs/qtcreator.md) for Windows, Python 3.12 and the Qt Creator 21.0.0 Lua extension.
2. Select a local project in the dashboard or open a source editor and click DNA. Read the static evidence, omissions and capability limits.
3. Type requirements or attach a CSV, PDF, XLSX, DOCX, TXT or Markdown file. Review the proposed actions and independent expectations. Local Qwen proposals are optional. Confirm trust only for a safe running application.
4. Review the results and download the saved PDF. Investigate any uncertain action manually before another run.

See the [dashboard guide](docs/dashboard.md) for supported input formats, local storage, verification commands and limitations. The [workflow](docs/orchestration.md) uses a fixed graph and [two local MCP tools](docs/mcp_tool_contracts.md).

## Scope

DNA recognizes qmake and CMake descriptions. Separate Widgets and Quick profiles check for a matching dynamically linked Qt 5 or 6 runtime and Windows accessibility patterns. Supported interactions are clicks, text entry and exact text observation. Mixed toolkits, inaccessible controls, custom gestures and hardware workflows are outside this contract. Build scripts cannot be confined here, so builds remain blocked. No MinGW or MSVC kit is certified by these offline checks.

Earlier phase documents describe historical experiments with Test IR, source staging, builds, XML and validation fixtures. The current desktop path does not use those suites. The old Qt Test preparation entry point refuses staging. The development CLI still includes separate planning, profiling and diagnostic utilities with their own workspace outputs. Use the dashboard for reviewed desktop operations.
