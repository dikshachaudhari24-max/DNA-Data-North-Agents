# DNA dashboard and desktop testing

Run `python -m dna dashboard` in the DNA environment or use the [Qt Creator integration](qtcreator.md). The dashboard binds to loopback. The chat uses a bounded static inspector, document reader, source fingerprinting, project library and PDF renderer. Approved runs go through the five [LangGraph nodes](orchestration.md) and a private stdio MCP session. The Windows UI Automation bridge reads controls from an already running application. Both the default engine and direct Qt Test preparation refuse source staging.

## Empty state and project selection

The bare dashboard opens with no selected project, even if the library contains history. Choose **Add project**, reopen a saved entry or use DNA in a Qt Creator text editor. A handoff opens a fresh chat for the active project. Reloading that chat retains its opaque project and chat IDs. Analysis and requirements review work without a running app.

## Read-only inspection

DNA reads build descriptions, C/C++ and headers, forms, QML and resource references in place. The chat shows a static overview, purpose estimate, evidence by relative filename, controls, potential dependencies and uncertainty. Static findings are pattern matches. Conditional build branches, dynamic controls and business purpose remain unverified. No source is sent to a model. Analysis details are regenerated on demand. The library stores a project reference and a small compatibility summary.

Inspection uses batches of 32 files, a 20,000-entry traversal ceiling, 2 MiB per file and 128 MiB total input. It prunes generated, build, VCS, cache and environment trees, skips sensitive names, binaries and links, and distinguishes unsupported formats and unreadable inputs. Pruned directory contents are uncounted. Incomplete coverage of relevant inputs disables dispatch. Evidence lists are bounded. A fingerprint of eligible relative paths and file contents is checked before and after analysis. The selected input is rechecked during preview and before dispatch. An integrity failure stops further dispatch and invalidates results.

## Review and run

1. Confirm the project name and path in the chat. Inspect **File evidence and exclusions**. The purpose estimate is a heuristic.
2. Type one requirement per line and choose **Review typed requirements**, or enter a run instruction and use the paperclip to select a document. Enable **Keep my next document** before selecting a file only if you want a copy. To reuse a saved file, choose **Review saved file** in its chat. Opening a chat never selects an old input.
3. Review the extracted input, warnings, proposed actions, exact expected values and limitations. Confirm the oracle only if it matches your intent. Editing typed requirements clears approval. For a file, use `/only` followed by comma- or space-separated requirement IDs to narrow the run. Choose **Review file** again to request new proposals. Every project review expires after 15 minutes and is consumed once.
4. For execution, start an existing interactive build yourself. **Find running app** lists visible processes whose executable is inside the project. If there are several, choose the PID explicitly. Confirm trust and the displayed scope. DNA never builds, launches or terminates the application.
5. Check live progress and the requirement outcomes in chat. Overview shows counts. A saved report remains downloadable after restart. A run without conclusive evidence never earns PASS. Manually reconcile any uncertain action before considering a new run.

### Local inputs

Install the current package into the environment used by the launcher (`.\.venv\Scripts\python.exe -m pip install -e .`). PDF extraction uses the pinned pypdf dependency in a separate process. No online conversion or OCR is used.

| Input | Supported layout |
| --- | --- |
| Chat, UTF-8 TXT, MD or Markdown | One requirement per nonblank line. Use Shift+Enter for another line in chat. Markdown is read as text. |
| PDF | Up to 30 text pages, with an eight-second extraction timeout. Check reading order and line breaks before confirmation. For scans, paste the verified text instead. |
| DOCX | Plain body paragraphs or one simple requirements table with a header. Avoid fields, tracked changes, merged cells and rich layout. |
| CSV and XLSX | UTF-8 CSV or one visible worksheet using the same column names. Use literal text cells for expected strings. Formula cells are rejected. Formatting is ignored. |

For a deterministic line use `click <action-ID> => <output-ID> = <exact text>`, replacing the placeholders with verified AutomationIds and your expected text. For a natural-language instruction, separate the independent expectation with `=>`. If you want action proposals, verify the configured local model and select the missing steps option before review. Unclear lines stay unresolved at review and blocked at execution. Clarify them in chat. Use structured columns for multiple steps, text entry, or exact strings containing significant surrounding spaces.

Limits are 8,000 characters in chat, 5 MB per file, 200,000 extracted characters, 500 requirements and 40 columns. Office archives allow 300 parts and 12 MB uncompressed. Encrypted documents, images, legacy DOC/XLS and unsupported layouts require manual transcription or conversion. Keep the original file available until the test finishes unless you explicitly retained a copy. Parsed rows stay in memory. The approved chat, concise results and reports persist.

### Supported contract

Use a unique `requirement_id`, a `description`, and JSON arrays in the `instructions` and `assertions` columns. Each supported row contains one to eight ordered actions and one to eight exact text assertions. A `click` has a `target`. A `set_text` additionally needs a nonempty string `value`. Every assertion requires a distinct `target`, `property` of `text`, `operator` of `equals` and a nonempty string `expected`. Targets must be exact, unique Windows AutomationIds. Qt object names alone do not guarantee accessible IDs.

- Qt Widgets and Qt Quick have separate runtime profiles. Both use Windows UI Automation for qmake or CMake candidates. Runtime checks require the matching dynamically linked Qt 5 or 6 module, any declared major version, process identity, executable containment and window ownership. Mixed runtimes and ambiguous technologies are blocked. No MSVC or MinGW kit compatibility is certified.
- All required controls must already be accessible and visible. The helper checks Button/Invoke, Edit/Value and Text accessibility properties, verifies set values and demands stable observations with a change after the final action. QML must expose suitable accessibility roles and IDs. Unsupported navigation, hardware, custom gestures and ambiguous controls remain blocked.
- Only reviewed instructions and output identifiers enter the helper. The service compares every observed string with its independent reviewed value. Any mismatch yields FAIL. Missing evidence after dispatch yields UNKNOWN_OUTCOME and stops subsequent operations. Expired or interrupted operations are never automatically repeated.
- Helper calls have an eight-second timeout. The service stops starting new sequences after a 50-second dispatch budget. Inspection, integrity checks and PDF generation add time. Applications can have side effects of their own. Only authorize actions that are safe for the target.

### Diagnosing a blocked operation

The process probe verifies the executable within the selected project and compares Qt family and major. The helper rechecks PID identity, start time, path, main-window handle, runtime and window owner. It resolves all outputs first, then each action, by exact AutomationId under that window. Diagnostics identify the stage and control ordinal. An output must be readable Text or Edit. Actions require Button/Invoke or writable Edit/Value. Ambiguous, hidden, disabled, protected or foreign controls block execution.

The [Qt 5.15.2 Windows provider](https://github.com/qt/qtbase/blob/v5.15.2/src/plugins/platforms/windows/uiautomation/qwindowsuiamainprovider.cpp#L480-L495) joins object and ancestor names with dots and can return an empty ID. Check actual IDs in an accessibility inspector. DNA never guesses from a caption or suffix. Earlier generic bridge diagnostics establish a pre-dispatch block but cannot identify the lost exception. After possible dispatch, missing observations stop the batch as `UNKNOWN_OUTCOME`. Do not automatically retry.

## Local model

The approved Ollama endpoint defaults to `127.0.0.1:11434`. Use the Python environment from the Qt Creator installer. Run `dna model status` and `dna model test` or use **Verify inference**. Only `qwen3.5:4b-q4_K_M` is accepted. Missing Ollama, SDK problems, absent model, unverified inference, failed inference and readiness have separate states. A structured response must pass JSON, schema, semantic and exact-model checks. Installation and model download require confirmation and connectivity. The download estimate is 3.3 GB. No downloads are needed for deterministic rows. A row containing a description and one unambiguous exact string `expected` can receive a proposed action sequence and output ID if steps are absent. Missing expectations stay blocked. Structured rows keep their supplied steps and also receive intent analysis.

Qwen sees bounded instruction and requirement text plus control metadata. The gateway validates a closed response with steps and one output ID. Python checks each role, unique static selector, supplied input value and the adapter contract. The reviewer sees the origin, actions, oracle, blockers, attempt count and timing. Runtime checks remain mandatory. The server holds up to 32 reviews in memory, accepts each proposal token once for its project and fingerprints, and rejects expired tokens after 15 minutes. There is no model call in the native loop. Defaults allow three attempts per review, at most 30 seconds per request and a 60-second planning budget. Unavailable or invalid proposals leave affected rows blocked.

Build detection is separate. qmake features, CMake configure steps and custom commands can write outside a shadow directory. The build policies report BLOCKED because confinement cannot be guaranteed. No build tool, target program or generated harness is started by this workflow.

### Requirement analysis during review

Every preview submits normalized rows for local intent classification when the configured model is available. This includes unsupported, incomplete and fully structured rows, even without a selected project. DNA sends descriptions, identifiers, action and check metadata and a flag for an existing expectation. Descriptions may themselves contain values. Qwen provides advisory intent, ordered action and input hints, a proposed result and evidence, property, operator, conditions and ambiguity. The model receives no separate structured expected values.

DNA independently parses explicit English display clauses such as `When Save is clicked, the application should display Ready.` It checks the model's evidence against the description and compares the result role, literal and check semantics. A number in a control name, input or condition alone supplies no expectation. The review shows model diagnostics separately from the verified check. A deterministic match can remain valid even if inference fails. Unrecognized prose without an independent oracle requires clarification. An explicit CSV expectation or assertion stays intact. Conflicting recognized results block execution until corrected and reviewed.

Exact display literals become text equality assertions before missing-step planning. The target stays blank until an approved plan supplies a validated output. Numeric comparisons, unchanged state and transitions are shown as interpreted but unsupported by the desktop adapter. The review retains the original document fingerprint and hashes the parsed input, interpreted evidence, normalized rows and proposed plans. Execution reloads the input and checks these identities using the reviewed interpretation without repeating inference. Any change requires fresh review.

The review displays the batch number, status, intent and diagnostics for each row. A completed analysis requires a matching model response with exactly one finding for that source row. One shared request can cover up to three rows depending on token budgets. Per-row calls indicate participation in a request. Use the preview's `analysis_calls` and `model_calls` for distinct analysis and total requests. Availability checks do not count as inference. Missing, duplicated, malformed and unavailable responses remain explicit. Local context, time and call limits can leave rows marked `LIMIT`. Review smaller inputs in that case.

Optional missing-step proposals still require verified inference, compatible controls, independent expectations and remaining request budget. Application approval remains separate. The diagnostic below posts a temporary nine-row CSV to the same dashboard preview endpoint using the installed model. Supply an absolute CSV path as an optional argument. It does not request an execution or persist a project.

```powershell
Set-Location D:\DNA
.\.venv\Scripts\python.exe -B scripts\verify_qwen_routing.py
.\.venv\Scripts\python.exe -B scripts\verify_qwen_routing.py D:\DNA\debug_requirements.csv
```

## Retention

The production dashboard uses `%LOCALAPPDATA%\DNA\data` on Windows. SQLite and the launcher secret are under `dashboard`. Approved document copies and reports are under `chats\<chat-id>\attachments` and `chats\<chat-id>\reports`. The server keeps project references, conversations, concise requirement outcomes, timings and integrity digests. The new execution path writes no project snapshot, harness, raw XML, executable, screenshot or full log. It sends JSON to the fixed helper over stdin.

Removing a project hides the library entry. Deleting a PDF is a separate confirmed action. Confirmed chat deletion removes its messages, runs, summaries and verified owned attachments, including its reports. Other files stay untouched. Chat deletion leaves original requirement files in place.

## Verification boundary

Offline tests cover generated temporary projects, adapter selection and mismatches, mock desktop observations, integrity failures, scoped instructions, handoff, restart, PDF retrieval and deletion isolation. Run `node tests/unit/dashboard_ui.cjs` for a mock DOM check of empty and selected-chat states. These tests do not certify live Qt Creator visibility, real application behavior or kit compatibility. No real project is required to develop the product.

### Offline validation for 0.4.0

In the earlier desktop validation, the focused suite passed 73 tests. The default suite passed 218 tests in 51.48 seconds and deselected 15 real Qt cases. A real isolated MCP subprocess completed all five nodes for a synthetic row without an expectation. That row was blocked before any UI operation. The mocked proposal and bridge timeout test recorded one model attempt, one simulated dispatch and UNKNOWN_OUTCOME. A duplicate review token was rejected. No target application or live inference was used for those tests.

### Document and bridge verification

On Windows the expanded focused run passed 147 tests. The broader command below first passed 226 tests and failed one descendant-handle capture assertion. That test passed in isolation. The unchanged rerun passed 227 tests with one local doctor test deselected. The unit checks include a real local MCP child receiving an unresolved typed input, simulated UIA observations, document extraction and tamper checks. The DOM check covers typed review and invalidation. These results do not establish the live accessibility tree or a successful native operation.

The one-time input cleanup preserved historical reports and database report links. Some older reports reference retired artifacts that are no longer present. No saved report or prior conversation supplies a new run's requirements.

### Reproduce the offline checks

Run from an installed development environment with Node.js. The default suite also checks local tool availability through the agent doctor. The focused checks use synthetic inputs, mocks and a real local MCP child with no executable actions. Pytest excludes `real_qt` by default. Those historical fixture tests are outside current desktop acceptance.

```powershell
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$base = Join-Path ([IO.Path]::GetTempPath()) ('dna-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --basetemp "$base-focused" tests/unit/test_documents.py tests/unit/test_desktop_workflow.py tests/unit/test_dashboard.py tests/unit/test_dashboard_launcher.py tests/unit/test_desktop.py tests/unit/test_mcp_contracts.py tests/unit/test_orchestration.py tests/unit/test_testing_engine.py tests/unit/test_requirement_engine.py tests/unit/test_qt_adapter_gates.py -q --tb=short
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider --basetemp "$base-unit" tests/unit -k "not test_cli_doctor" -q --tb=short
node --check src/dna/dashboard/static/dashboard.js
node tests/unit/dashboard_ui.cjs
```
