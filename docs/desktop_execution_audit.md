# Desktop execution audit

## Current desktop path

The dashboard validates a selected project, document or typed requirements, and a one-use review. A trusted process ID and explicit oracle confirmation are required before a run is accepted. `desktop.execute` reloads the oracle, checks the source digest, probes the Windows process, verifies Qt family and major version, and checks executable containment. The dashboard then runs one transient LangGraph workflow. Its five nodes are `preflight`, `inspect`, `route_planning`, `execute_batch`, and `finalize`. The graph invokes the private stdio MCP client once. MCP rechecks the project and review authorization before calling the desktop service. Final reconciliation rebuilds expected values from the reviewed input and accepts PASS only with matching observed values and evidence.

```mermaid
flowchart LR
  U[Dashboard review and trust] --> P[Preflight]
  P --> I[Static inspection]
  I --> R[Route planning and oracle reconstruction]
  R --> M[Single authorized MCP batch]
  M --> W[Windows UI Automation]
  W --> O[Observed values]
  O --> F[Independent final reconciliation]
  F --> V[PASS / FAIL / BLOCKED / UNKNOWN_OUTCOME]
```

For desktop runs, graph retries/checkpointing are disabled. The MCP operation is consumed before the bridge call. An exception or timeout after possible dispatch becomes UNKNOWN_OUTCOME and is not retried. The separate `dna.testing` and `dna.requirements.service` paths implement the historical staged CLI engine. They are not called by the dashboard's desktop graph.

## Reported blocked run

The retained PDF and run record for `dashboard_70ee3e6103d046ad96551266f1061ffe` say 0 passed, 0 failed and 2 blocked. Both rows have no observed value or evidence. In the original bridge version, the catch block mapped every pre-dispatch exception to one generic message. It therefore demonstrates that the run did not produce completed actions, but it does not retain the specific failed precondition. The historical report alone cannot establish whether PID access, runtime inspection, window ownership, selector lookup, control role, visibility or a UIA pattern failed.

Qt 5.15.2's Windows provider constructs an AutomationId from the accessible object's and its ancestors' `QObject::objectName()` values. An unnamed object in that hierarchy can produce an empty ID. This is a plausible explanation when exact IDs are missing, but it cannot be assigned as the root cause of this run without its runtime accessibility tree. DNA deliberately does not infer a selector from a caption or object name.

The current bridge returns fixed, stage-specific pre-dispatch diagnostics. It checks process path, start time, PID, Qt module, main-window handle and ownership. It resolves requested output and action controls within the main window using an exact AutomationId, then checks role, visibility, enabled state, password status and Invoke or Value availability. Raw provider exception text is not included in reports. These diagnostics improve future runs; they cannot recover the exception discarded by the old run.

## Planning and evidence limits

The desktop proposal model in `dna.planning.desktop` only proposes action steps and an output selector for a row with a single independent text expectation. It cannot propose or edit expected values. All rows receive advisory Qwen analysis during preview when available. Complete structured instructions bypass optional step generation. Missing or ambiguous expectations remain unresolved or blocked. The visible desktop backend does not currently use the separate `dna.context` package to construct a rich runtime hierarchy for Qwen, and no safe dynamic selector fallback is enabled. Qwen therefore does not currently meet the broader prompt's requested general natural-language planning and runtime-aware replanning scope.

Static analysis examines bounded project files and fingerprints them. Runtime verification is restricted to Windows UI Automation with dynamically linked Qt 5 or 6 Widgets/Quick modules, unique accessible controls, the supported roles/patterns, and qmake or CMake project detection. It does not verify signals/slots statically against live behavior, arbitrary modal/window transitions, custom widgets, gestures, hardware, all Qt kits or every build setup.

## What was verified

Offline verification from the current worktree passed 147 focused tests and a subsequent 227-test unit run, with one local doctor test deselected. Ruff, mypy, Python/PowerShell syntax checks, dashboard JavaScript checks, and dependency checks passed. A synthetic typed-requirement test exercised the local MCP workflow and confirmed an unresolved expectation is blocked without a native action. Mock observations test classification and no-replay behavior; they are not live application tests.

No Qt application was running for this audit. The four manually successful scenarios in the engineering prompt lack an application path, reviewed input, process, and reproducible steps in this repository state. They could not be independently reproduced. No true/false classification rates, BLOCKED-rate change or application coverage metric can be computed from these offline checks.

To validate a compatible application locally, start it yourself and then run the dashboard from the installed DNA environment:

```powershell
.\.venv\Scripts\python.exe -m dna dashboard
```

Select its project and requirements, inspect the extracted oracle and detected controls, confirm the oracle and application trust, select the running PID, and run one reviewed scope. Preserve the resulting run ID and PDF if a subsequent diagnostic is needed. Do not retry an UNKNOWN_OUTCOME automatically.
