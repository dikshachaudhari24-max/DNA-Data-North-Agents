# DNA - Data North Agents

DNA is a local, deterministic Qt application testing harness. Phase 1 provides typed configuration, environment detection, project inspection, Qt Designer UI parsing, bounded process execution, isolated workspaces, and SHA-256 integrity checks. Phase 2 adds application profiles, capability reporting, a versioned Test IR, a reusable runtime Qt Test harness, optional trusted native-suite compatibility, module dependencies, protected assertions, observations, and structured reports.

DNA's testing pipeline and configured model gateway run locally; no external inference provider or fallback is allowed. Initial model installation requires internet access. DNA never edits the original application to make tests pass. Tests build in a separate workspace and source/oracle integrity is checked around execution.

## Supported projects

The current end-to-end adapter supports compatible Windows Qt 5 Widgets C++ projects using qmake, MinGW, and Qt Test, with Designer forms or programmatically constructed widgets. It compiles selected application classes into an isolated test executable; it does not black-box test a released production binary. Qt Quick/QML, Qt 6, CMake, custom `.pri` imports, external SDK/library linkage, hardware integrations, and arbitrary qmake logic are outside the verified adapter scope.

## Quick start

Install Python 3.12, Git, and (for real Qt tests) a compatible Qt 5 Widgets/Test kit with matching MinGW and `mingw32-make`. Then run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
.\.venv\Scripts\Activate.ps1
python -m dna doctor
python -m dna profile --project <qt-project>
python -m dna plan validate --file <plan.json>
python -m dna test --project <qt-project> --plan <plan.json>
python -m dna requirements validate --file <requirements.csv>
python -m dna plan generate --project <qt-project> --requirements <requirements.csv>
python -m dna test --project <qt-project> --requirements <requirements.csv>
python -m dna model status
python -m dna model test
python -m dna plan generate --project <qt-project> --requirements <requirements.csv> --planner auto
```

For structured plans, validate then execute:

```powershell
python -m dna plan validate --file <plan.json>
python -m dna test --project <qt-project> --plan <plan.json> --module authentication
```

Other commands include `dna capabilities`, `dna adapters list`, `dna suites list`, and `dna report --run-id <run-id>`. The default native suite registry is empty; the two-button and calculator native suites are validation fixtures only. See [Windows setup](docs/setup.md) for toolchain configuration.

Start the local browser UI with `python -m dna dashboard`. Select a project for read-only inspection. Separate Qt Widgets and Qt Quick adapters require a verified Windows UI Automation runtime before executing a reviewed CSV. The default engine blocks the older source-staging adapter. For the current limits and installation steps, see [the dashboard guide](docs/dashboard.md) for project/chat/report history, and [Qt Creator connection](docs/qtcreator.md) to install the DNA action and hand off the active project.

## Architecture and verification

The core engine consumes a validated, application-independent JSON plan. A shared Qt Test runtime harness reads the plan at execution time, discovers widgets by runtime selectors, dispatches registered actions, evaluates fixed assertions, and emits Qt XML observations. Only a small profile-based application factory is generated in the isolated workspace. The adapter snapshots supported sources, builds one test executable for the plan, and runs its data-driven scenarios through that same executable.

- [Phase 1 implementation record](docs/phase_01.md)
- [Phase 2 implementation and known limits](docs/phase_02.md)
- [Phase 3 requirement processing and verification](docs/phase_03.md)
- [Phase 4 local intelligence implementation and limitations](docs/phase_04.md)
- [Phase 5 orchestration implementation and limitations](docs/phase_05.md)
- [Phase 6 request service, security boundaries, and limitations](docs/phase_06.md)
- [Phase 6B Task 03 Ollama and Qwen verification](docs/phase_06b_task_03.md)
- [Qt toolchain discovery, validation, and smoke test](docs/qt_toolchain.md)
- [LangGraph orchestration model](docs/orchestration.md)
- [Restricted local MCP tool contracts](docs/mcp_tool_contracts.md)
- [Local model configuration](docs/local_model_configuration.md)
- [Qt Creator 21 connection and installation](docs/qtcreator.md)
- [Local security policy](docs/local_security_policy.md)
- [Requirement CSV format](docs/requirement_format.md)
- [Architecture](docs/architecture.md)

The previous Phase 3 baseline passed 118 tests at 87.33% coverage. The Phase 4 complete regression passed 127 tests, including 14 real Qt cases, at 85.10% coverage. Genuine Qwen-generated plans passed on a temperature-conversion app and a previously unseen greeting app; a deliberately defective greeting app failed against the independent oracle. See [Phase 4](docs/phase_04.md) for evidence and remaining limitations.

Phase 6 adds a typed single-request analysis and testing service, static evidence-linked planning, trust-gated native execution, per-session operation records, and bounded recovery primitives. It remains partially implemented: see [Phase 6](docs/phase_06.md), especially the unresolved Phase 5 MCP child toolchain stall and supported adapter limits.
