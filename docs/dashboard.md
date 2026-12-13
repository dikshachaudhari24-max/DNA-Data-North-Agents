# DNA dashboard and desktop testing

Run `python -m dna dashboard` in the DNA environment or use the [Qt Creator integration](qtcreator.md). The dashboard binds to loopback. The chat uses the existing static inspector, CSV loader, source fingerprinting, project library and PDF renderer. A separate Windows UI Automation service replaces the source-staging workflow for dashboard runs. It makes no LangGraph, MCP or model requests to execute these checks. The default testing engine now refuses the legacy Qt Test adapter before generating its suite or copying project sources.

## Review and run

1. Select a local project folder. Check the name, full path, build system, UI family, forms, static controls, dependencies and resource warnings. Refresh an old entry by connecting its folder again.
2. Start the already-built, trusted interactive application yourself. Its executable must be under the project root. Enter the running PID from Task Manager. DNA checks the loaded Qt Widgets module, executable path, process start time and window ownership. It never builds, starts or terminates the target.
3. Enter instructions. This text is retained as the run request. Execution covers the reviewed CSV in file order. Prompt text cannot filter rows, provide actions or change verdicts. Select **Keep my next CSV** before attaching only if you want a retained copy.
4. Attach a UTF-8 CSV. Review every parsed action, assertion, expected value and limitation. Confirm the independent oracle and explicitly trust the selected application. Changing the PID resets trust. Send once and let the application run undisturbed.
5. Inspect progress and the chat's result cards. Overview shows aggregate counts. The saved report link works after a restart. An uncertain dispatch stops the rest of the run. Reconcile the actual state manually before initiating any new run.

### Supported contract

Use a unique `requirement_id`, a `description` and JSON arrays in the `instructions` and `assertions` columns. Each supported row has exactly one `click` with a `target` and one assertion with `target`, `property` equal to `text`, `operator` equal to `equals` and a nonempty string `expected`. Targets must be exact, unique Windows AutomationIds. Qt object names do not guarantee accessible IDs.

- Static candidates are Qt Widgets with qmake or CMake. The runtime probe looks for dynamically linked Qt 5 or 6 Widgets. Kit selection, build correctness, and MinGW or MSVC compatibility cannot be inferred from project files alone.
- The adapter invokes one visible enabled Button and reads a visible Text element's accessibility name. It requires a changed, nonempty value stable across two samples. The expected string never enters the automation helper. Exact agreement yields PASS. A stable different value yields FAIL. This check provides accessibility evidence only.
- Missing, incompatible or ambiguous controls, unverified dependencies, hardware, mixed QML, compound instructions and unsupported prerequisites are blocked. Static inspection cannot certify runtime-created UI, dialogs, navigation, signals, keyboard behavior, custom technologies or physical devices. Resource detection is heuristic. Use only trusted applications whose actions are safe to invoke. DNA cannot prevent the application itself from writing data.
- After invocation, missing evidence, unchanged output, a timeout or a lost response yields UNKNOWN_OUTCOME. The run never retries. A restarted dashboard shows unfinished records as unknown. Unknown results contribute to unresolved counts. Each helper has an eight-second timeout. No additional action starts after the 50-second dispatch budget. File inspection, integrity verification and reporting add time.
- The service compares SHA-256 source and oracle fingerprints before and after. The source digest covers the existing integrity scanner's file set, excluding build outputs, VCS, virtual environments, IDE metadata and symbolic links. A mismatch or failed final verification invalidates successful verdicts. No automatic repair occurs.

## Local model

The approved Ollama endpoint defaults to `127.0.0.1:11434`. Use the Python environment from the Qt Creator installer. Run `dna model status` and `dna model test` or use **Verify inference**. Only `qwen3.5:4b-q4_K_M` is accepted. Missing Ollama, SDK problems, absent model, unverified inference, failed inference and readiness have separate states. A structured response must pass JSON, schema, semantic and exact-model checks. Installation and model download require confirmation and connectivity. The download estimate is 3.3 GB. No downloads are needed for deterministic rows. Natural-language-only rows require reviewed structured actions and remain blocked.

## Retention

The production dashboard uses `%LOCALAPPDATA%\DNA\data` on Windows. SQLite and the launcher secret are under `dashboard`. Approved CSV copies and reports are under `chats\<chat-id>\attachments` and `chats\<chat-id>\reports`. The server keeps project references, conversations, concise requirement outcomes, timings and integrity digests. The new execution path writes no project snapshot, harness, raw XML, executable, screenshot or full log. It sends JSON to the fixed helper over stdin.

Removing a project hides the library entry. Deleting a PDF is a separate confirmed action. Confirmed chat deletion removes its messages, runs, summaries and verified owned attachments, including its reports. Other files stay untouched. Older workspaces and original requirements files are left in place.

## Verification boundary

On Windows with Qt Creator 21.0.0, the configured Ollama SDK 0.6.5 passed the exact-model dashboard verification in 9.45 seconds. The separate CLI check took 9.69 seconds. Offline tests cover oracle integrity, simulated observations including a wrong value, no replay, handoff, chat isolation, restart and PDF retrieval. Simulations and historical native runs do not establish live desktop coverage. Four-application acceptance, UI automation against a real target, rendered dashboard checks and live plugin activation remain open.
