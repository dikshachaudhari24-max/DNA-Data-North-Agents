# DNA dashboard and desktop testing

Run `python -m dna dashboard` in the DNA environment or use the [Qt Creator integration](qtcreator.md). The dashboard binds to loopback. The chat uses a bounded static inspector, CSV loader, source fingerprinting, project library and PDF renderer. A separate Windows UI Automation service replaces the source-staging workflow for dashboard runs. It makes no LangGraph, MCP or model requests to execute these checks. The default testing engine now refuses the legacy Qt Test adapter before generating its suite or copying project sources.

## Empty state and project selection

The bare dashboard opens with no selected project, even if the library contains history. Choose **Add project**, reopen a saved entry or use DNA in a Qt Creator text editor. A handoff opens a fresh chat for the active project. Reloading that chat retains its opaque project and chat IDs. Analysis and CSV review work without a running app.

## Read-only inspection

DNA reads build descriptions, C/C++ and headers, forms, QML and resource references in place. The chat shows a static overview, purpose estimate, evidence by relative filename, controls, potential dependencies and uncertainty. Static findings are pattern matches. Conditional build branches, dynamic controls and business purpose remain unverified. No source is sent to a model. Analysis details are regenerated on demand. The library stores a project reference and a small compatibility summary.

Inspection uses batches of 32 files, a 20,000-entry traversal ceiling, 2 MiB per file and 128 MiB total input. It prunes generated, build, VCS, cache and environment trees, skips sensitive names, binaries and links, and distinguishes unsupported formats and unreadable inputs. Pruned directory contents are uncounted. Incomplete coverage of relevant inputs disables dispatch. Evidence lists are bounded. A fingerprint of eligible relative paths and file contents is checked before and after analysis. The CSV is rechecked during preview and before dispatch. An integrity failure stops further dispatch and invalidates results.

## Review and run

1. Confirm the project name and path in the chat. Inspect **File evidence and exclusions**. The purpose estimate is a heuristic.
2. Attach the original UTF-8 CSV using the paperclip. Enable **Keep my next CSV** first only if you want a retained copy. Review every row, expectation, proposed action and limitation. Confirm the independent oracle. Use plain instructions and avoid pasting source or secrets.
3. A normal prompt describes the run and covers all reviewed rows. Use `/only` followed by comma- or space-separated CSV requirement IDs to narrow scope. Unknown IDs are rejected. Prompts cannot supply missing actions or override the oracle.
4. For execution, start an existing interactive build yourself. **Find running app** lists visible processes whose executable is inside the project. If there are several, choose the PID explicitly. Confirm trust and the displayed scope. DNA never builds, launches or terminates the application.
5. Check live progress and the requirement outcomes in chat. Overview shows counts. A saved report remains downloadable after restart. A run without conclusive evidence never earns PASS. Manually reconcile any uncertain action before considering a new run.

### Supported contract

Use a unique `requirement_id`, a `description`, and JSON arrays in the `instructions` and `assertions` columns. Each supported row contains one to eight ordered actions and one to eight exact text assertions. A `click` has a `target`. A `set_text` additionally needs a nonempty string `value`. Every assertion requires a distinct `target`, `property` of `text`, `operator` of `equals` and a nonempty string `expected`. Targets must be exact, unique Windows AutomationIds. Qt object names alone do not guarantee accessible IDs.

- Qt Widgets and Qt Quick have separate runtime profiles. Both use Windows UI Automation for qmake or CMake candidates. Runtime checks require the matching dynamically linked Qt 5 or 6 module, any declared major version, process identity, executable containment and window ownership. Mixed runtimes and ambiguous technologies are blocked. No MSVC or MinGW kit compatibility is certified.
- All required controls must already be accessible and visible. The helper checks Button/Invoke, Edit/Value and Text accessibility properties, verifies set values and demands stable observations with a change after the final action. QML must expose suitable accessibility roles and IDs. Unsupported navigation, hardware, custom gestures and ambiguous controls remain blocked.
- Only reviewed instructions and output identifiers enter the helper. The service compares every observed string with its independent CSV value. Any mismatch yields FAIL. Missing evidence after dispatch yields UNKNOWN_OUTCOME and stops subsequent operations. Expired or interrupted operations are never automatically repeated.
- Helper calls have an eight-second timeout. The service stops starting new sequences after a 50-second dispatch budget. Inspection, integrity checks and PDF generation add time. Applications can have side effects of their own. Only authorize actions that are safe for the target.

## Local model

The approved Ollama endpoint defaults to `127.0.0.1:11434`. Use the Python environment from the Qt Creator installer. Run `dna model status` and `dna model test` or use **Verify inference**. Only `qwen3.5:4b-q4_K_M` is accepted. Missing Ollama, SDK problems, absent model, unverified inference, failed inference and readiness have separate states. A structured response must pass JSON, schema, semantic and exact-model checks. Installation and model download require confirmation and connectivity. The download estimate is 3.3 GB. No downloads are needed for deterministic rows. Natural-language-only rows require reviewed structured actions and remain blocked.

## Retention

The production dashboard uses `%LOCALAPPDATA%\DNA\data` on Windows. SQLite and the launcher secret are under `dashboard`. Approved CSV copies and reports are under `chats\<chat-id>\attachments` and `chats\<chat-id>\reports`. The server keeps project references, conversations, concise requirement outcomes, timings and integrity digests. The new execution path writes no project snapshot, harness, raw XML, executable, screenshot or full log. It sends JSON to the fixed helper over stdin.

Removing a project hides the library entry. Deleting a PDF is a separate confirmed action. Confirmed chat deletion removes its messages, runs, summaries and verified owned attachments, including its reports. Other files stay untouched. Older workspaces and original requirements files are left in place.

## Verification boundary

Offline tests cover generated temporary projects, adapter selection and mismatches, mock desktop observations, integrity failures, scoped instructions, handoff, restart, PDF retrieval and deletion isolation. Run `node tests/unit/dashboard_ui.cjs` for a mock DOM check of empty and selected-chat states. These tests do not certify live Qt Creator visibility, real application behavior or kit compatibility. No real project is required to develop the product.

### Reproduce the offline checks

Use a new, empty OS temporary directory for each pytest invocation. The command below excludes four tests that stage project inputs or create legacy planning or execution artifacts. It requires the development dependencies and Node.js for the separate mock UI check. No Qt project or running application is needed.

```powershell
$checkRoot = Join-Path ([IO.Path]::GetTempPath()) ("dna-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $checkRoot | Out-Null
Set-Content -LiteralPath "$checkRoot\ownership.txt" -Value "DNA tests $checkRoot"
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --basetemp "$checkRoot\pytest" tests/unit/test_dashboard.py tests/unit/test_dashboard_launcher.py tests/unit/test_desktop.py tests/unit/test_requirement_engine.py tests/unit/test_local_ai.py tests/unit/test_qt_adapter_gates.py -k "not sensitive_source_filename and not unresolved_requirement_execution and not service_plan_generation and not requirement_cli" -q --tb=short
(Get-ChildItem -LiteralPath $checkRoot -Recurse -File).FullName | Add-Content -LiteralPath "$checkRoot\ownership.txt"
node tests/unit/dashboard_ui.cjs
```
