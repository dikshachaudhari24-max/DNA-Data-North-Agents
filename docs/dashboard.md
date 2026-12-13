# DNA dashboard

Start the local, chat-first dashboard with:

```powershell
python -m dna dashboard
```

The server binds to `127.0.0.1:8765`; `--port` changes the port and
`--no-browser` leaves browser launch to the user. The first view uses the
provided dark charcoal and orange DNA reference, with a project library, actual
run counters, a requirements chat, pipeline events, logs, result details, and
retained PDF reports. Empty states contain no sample counts or fabricated
execution messages.

## Project and chat workflow

Use **Add project** to browse to a Qt project folder, or install the
[Qt Creator action](qtcreator.md) to open the active project directly in DNA.
DNA inspects the project with its existing read-only inspector and stores its
display name, source path, and compatibility report. Project selection and
chat/run history remain local across restarts. Project removal only hides the
entry from the active list; it does not delete its source tree, chats, or
retained reports.

Each project has its own chats. Use **New chat** to create a conversation; the
chat sidebar restores the selected project, transcript, uploaded CSV copies,
linked runs, and retained PDFs. Chats can be renamed. Test history is listed
oldest first. The application library shows service-derived run status and
outcome counts.

The chat attachment control currently accepts a local requirements CSV through
the system file picker. DNA copies the reviewed CSV into the selected
conversation and records it in the transcript. Before a run, DNA displays its
parsed requirements and expected assertion values. The user must confirm that
this CSV is the independent project oracle. DNA fingerprints the CSV at review
and rejects the run if the source changes before it is copied or if the saved
copy changes before execution. Chat text can guide planning, but it cannot
replace the CSV's expected values or decide final verdicts. Other attachment
formats are not supported by the current testing service.

Native execution requires a separate explicit trust confirmation. The UI calls
the existing `TestingRequest`, `create_testing_run`, and
`execute_testing_run` service interfaces. Progress, verdicts, requirement
counts, expected/observed values, evidence links, model timing, and diagnostics
come from the persisted service run. Deterministic planning is used where the
requirements already provide complete structured actions. Local inference is
used only for eligible requirements that require it; the configured model
identity, call count, and inference time are shown when reported by the backend.
The CSV oracle and existing source/oracle integrity checks remain authoritative.

## History, reports, and storage

Dashboard data is stored outside the checkout in the current user's local
application-data directory. On Windows, the default is
`%LOCALAPPDATA%\DNA\data\`. The SQLite database is
`%LOCALAPPDATA%\DNA\data\dashboard\library.sqlite3`. Each conversation owns a
folder at `%LOCALAPPDATA%\DNA\data\chats\<chat-id>\`, with uploaded CSV copies
under `attachments\` and saved PDFs under `reports\`. On Linux/macOS, DNA uses
`$XDG_DATA_HOME/dna/data/` or `~/.local/share/dna/data/`. Explicit absolute
workspace settings keep test-created data in the corresponding isolated test
directory.

The SQLite schema uses `PRAGMA user_version` and a `schema_migrations` ledger.
Existing dashboard databases are copied into the new data root without
overwriting an existing destination. Legacy report PDFs are copied into their
associated conversation when their source is inside the configured prior
dashboard report directory. Existing `agent_requests/*.json` run records are
imported idempotently as legacy history; ambiguous active states are recorded as
`UNKNOWN_OUTCOME`. Original workspace artifacts and legacy PDFs are preserved
during migration.

After a run has reconciled outcomes, DNA renders and saves one PDF in that run's
conversation. Reopening a chat downloads that retained PDF without rerunning the
test or regenerating the document. The Reports view identifies the project and
run for every retained PDF. A confirmed **Delete report** action removes that
report. A confirmed **Delete chat** action removes only the selected
conversation, its transcript, linked run metadata and DNA-owned run artifacts,
its saved PDFs, and DNA-owned uploaded copies. It never deletes the original
project tree or source CSV. Removing a project only removes its active library
entry and keeps chats and PDFs. A separate **Clear logs** action removes a
project's stored run journals and DNA-generated run workspaces after
confirmation; it leaves chats and retained PDFs alone and cannot run while a
test is active.

The dashboard checks DNA's exact configured local model tag at startup. It shows
Ollama unavailable, configured model missing, checking, setup progress/failure,
and ready states separately. Current configuration in this checkout is
`qwen3.5:4b-q4_K_M`; the displayed download size is an estimate. An explicit
confirmation is required before the fixed WinGet Ollama install or exact-tag
`ollama pull` command can run. No model-generated shell command, alternate
model, or cloud provider is used. If the model is unavailable, requirements
with complete structured actions can still use deterministic planning; other
requirements remain unresolved until local inference is available. Setup
progress and failures are local and are not persisted as conversation content.

`UNKNOWN_OUTCOME` remains visible and is never retried. It is counted as
unresolved, not PASS. Unresolved, blocked, cancelled, missing, and unreconciled
results are not promoted to PASS. When a report can be created for an
unreconciled run, the PDF retains the service verdicts and unresolved count.

## API and security

The typed local API accepts loopback requests only, validates Host and Origin,
limits request-body size, and applies strict request models. Qt Creator handoff
uses a random local bearer token stored in DNA's dashboard workspace. The
handoff passes only the active project root; it does not expose arbitrary shell
commands or remote MCP access. MCP remains inside DNA's existing LangGraph
workflow. Inference continues to use the pinned local Ollama configuration.

The dashboard is not an operating-system sandbox. A trusted application runs
with DNA's user privileges. Qt test build and execution behavior is unchanged.

## Support limits

The dashboard does not broaden DNA's verified adapter. Native testing is
limited to the documented Windows Qt 5 Widgets, qmake, MinGW, and Qt Test
subset. Qt Quick/QML, Qt 6, CMake, MSVC, imported qmake `.pri` projects,
external SDK/library linkage, arbitrary qmake logic, runtime-only widget
discovery, and multi-module execution in one request remain unsupported.
Compatible projects outside this subset can be listed and inspected, but cannot
be claimed as end-to-end supported. See [Qt Creator connection](qtcreator.md)
for installation and local inference prerequisites.

## Verification

Persistent conversations, restart restoration, chat rename/delete isolation,
CSV retention, one-time PDF generation, legacy migration, model readiness and
setup confirmation, requirements review, protected handoff, and stale-server
detection are covered by `tests/unit/test_dashboard.py` and
`tests/unit/test_dashboard_launcher.py`. Verification on Windows used:

```powershell
.\.venv\Scripts\python.exe -m ruff check src/dna/dashboard src/dna/cli.py tests/unit/test_dashboard.py tests/unit/test_dashboard_launcher.py
node --check src/dna/dashboard/static/dashboard.js
.\.venv\Scripts\python.exe -m compileall -q src/dna
.\.venv\Scripts\python.exe -m pytest -q --basetemp .tmp\persistent_chat_full
```

The default regression suite passed: **187 passed, 15 deselected**. Focused
dashboard tests passed: **18 passed**. Static checks passed (`ruff`, JavaScript
syntax, and Python `compileall`). A separate native Qt fixture test also passed:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/integration/test_dashboard_real_qt.py -m real_qt -q -s --basetemp .tmp\persistent_chat_realqt
```

The native run reached `COMPLETED` in 47.47 seconds with one `PASS`, zero model
calls, and verified source and oracle integrity. The retained PDF was available
from the run endpoint and had a valid PDF header; Qt Test XML evidence was also
retrieved. The focused restart test generated a PDF through the report renderer,
restarted the dashboard against the same data directory, restored the transcript
and attachment links, and downloaded the retained PDF through both report and
run report routes. The renderer was invoked once for the run. Chat deletion
removed that chat's saved PDF, CSV copy, and linked run metadata while leaving a
second chat, the source CSV, and project tree intact. Legacy database/report/run
fixtures migrated without deleting their source artifacts.

The configured local status check also reached Ollama at loopback and reported
the exact configured tag `qwen3.5:4b-q4_K_M` as installed. Setup UI states were
verified through tests. The installer and multi-gigabyte model pull were not
executed; both remain behind explicit user confirmation. No cloud fallback or
alternate model is configured. No compatibility beyond the documented adapter
limits above is claimed.