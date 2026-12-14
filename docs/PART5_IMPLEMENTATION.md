# Part 5 — Runtime selector resolution

## Production path

The desktop execution service constructs target contracts from inspected static controls and the validated review's unified evidence. Contracts separate the static object ID, runtime AutomationId, RuntimeId, process, owning window and ancestry. Accessible output text and independent expected values are excluded. Duplicate declarations, unresolved correspondence, partial runtime inspections and changed reviewed process identities block dispatch.

The existing MCP-authorized, single-use desktop batch reaches the same execution service through LangGraph. Client-supplied native identities are not accepted as resolution authority. Existing source, requirement and review validation remains in place. Explicit deterministic plans receive the same structural contracts.

The native bridge resolves each contract within the authorized process's main window. It accepts exact IDs with any separator and dot-qualified terminal IDs only with matching static ancestry. It uses retained exact runtime IDs where available. Process membership, executable/start identity, window handle, role, ancestry and RuntimeId remain constraints; labels and expected outputs never break ties. Multiple remaining candidates are rejected rather than ranked. Runtime-only explicit targets require unique exact IDs within the approved scope.

The supported scope is the authorized main-window subtree, including distinguishable containers. Separate top-level windows are not newly authorized or scanned. A changed or inaccessible main window requires renewed review. Ambiguous or unsupported identifier conventions fail closed.

## Native safeguards

Discovery is bounded to 500 descendants and 16 ancestors, within the existing eight-second bridge timeout. Each action and observation is resolved again in the same bridge invocation. Process/window identity is refreshed, RuntimeId is compared with the reviewed identity and the invocation's prior resolution, and availability/role checks are repeated. Invoke and writable Value capabilities are checked before dispatch; observation retains the existing Text/Edit contract.

The final check cannot make the operating system atomic, but it precedes dispatch in the same process and invocation. A lost response or failure after an attempted action remains UNKNOWN_OUTCOME and is never replayed. Reports retain attempted-dispatch counts and resolved runtime IDs. Dashboard result summaries expose resolution evidence; reconciliation carries it without using it to change independent verdict rules.

Read-only resolution performs all preflight checks, including output readability and action capability checks, and skips the dispatch loop. It grants no execution authorization.

## Diagnostic

```powershell
Set-Location D:\DNA
$projectPath = Read-Host "Authorized project directory"
$requirementsPath = Read-Host "Requirements CSV"
$processName = Read-Host "Visible application process name"
$appPid = (Get-Process -Name $processName).Id
.\.venv\Scripts\python.exe -B scripts\verify_runtime_resolution.py `
  --project "$projectPath" --requirements "$requirementsPath" --pid $appPid
```

The diagnostic uses production analysis, planning, independent compilation and native resolution. It has no static fallback and never performs target actions. A blocked authorized inspection is reported explicitly.

## Verification and limitations

Dedicated tests exercise the actual shipped PowerShell resolver using synthetic UIA platform objects, plus Python trusted-contract construction and production dispatch. Cases include exact/qualified IDs, non-dot reviewed IDs, dynamic text, duplicates, window/process changes, hierarchy conflicts, unavailable controls, role conflicts, recreated controls, bounds, conflicting evidence, stale reviewed identity, oracle preservation and no replay after partial dispatch. Existing approval, MCP, graph and dashboard regressions remain applicable.

Live read-only inspection in this agent session returned `Selected process is not an authorized project candidate`; the application had no accessible visible main-window handle. No live target identities or successful native actions are claimed.

The existing opt-in native Qt integration test was attempted. It failed before dispatch with HTTP 400: `Select a chat and PID, review and confirm the independent oracle`. Its legacy run payload lacks the current reviewed approval contract. This failure was not hidden, marked passed or worked around by relaxing authorization. The default suite continues to deselect that test. It did not exercise runtime resolution.

Parts 6–9 remain outside this change. Exact test counts and final verification evidence are recorded in IMPLEMENTATION_PLAN.md.

Final default regression: **370 passed, 1 deselected** (102.60 seconds). Dedicated resolver tests: **27 passed**. Documentation protection passed after writing this report. Ruff, mypy (115 source files), JavaScript syntax, PowerShell parsing and whitespace checks passed. The separately attempted opt-in native test failed at approval validation as described above; it is not counted as passed or as native resolution evidence.

```powershell
$testTemp = Join-Path $env:LOCALAPPDATA ("DNA-tests-" + [guid]::NewGuid().ToString())
.\.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration `
  -q --tb=short --basetemp="$testTemp" -p no:cacheprovider
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\python.exe -m mypy src
node --check src/dna/dashboard/static/dashboard.js
git diff --check
```
