# Part 6 — Observation and evidence engine

## Production contracts

The existing desktop service and PowerShell adapter now return structured execution evidence. Each action records its sequence index, approved operation and target, input where applicable, validated runtime identity, attempted flag, successful-return flag and monotonic start/end timing. An invocation returning is not treated as proof of the intended application effect. Failed or interrupted operations retain attempts and partial evidence; lost bridge responses explicitly record dispatch uncertainty without inventing an attempt count.

The bridge reads the initial observation before the sequence. Post-action polling revalidates every approved observation target using the Part 5 resolver. Samples contain property, value, phase, relative timestamp, read success, RuntimeId, AutomationId, process and window identity. Read-only polling never retries actions or changes initial state.

Polling uses a monotonic stopwatch, 150 ms intervals, three consecutive identical samples and at least 300 ms of stability. It is bounded by 12 post-action samples and an 1800 ms observation deadline within the existing eight-second bridge timeout. Changed stable values can finish early; unchanged values are polled through the deadline to allow delayed updates. Stable unchanged values are returned as evidence, not automatically as successful tests.

`services/observation.py` is the shared independent evaluator used by execution and orchestration reconciliation. It checks evidence binding, action ordering and return status, input provenance, sample ordering, target/process/window consistency, identity continuity, bounds and stability before applying exact text equality. Expected values remain independently sourced from the approved requirement; they are never sent to the native adapter as observations.

Evidence bindings include a fresh execution ID, requirement ID, source and oracle fingerprints, assertion digest, review/context fingerprints, approved batch hash, session, PID, process-start identity, executable path and window handle. The native response must echo the current request binding. Reconciliation checks the approved batch/session/review/oracle again and recomputes verdicts using the same evaluator.

## Verdict rules

- PASS: every required action returned and all required, stable, identity-bound assertions passed with sufficient evidence for their supported semantics.
- FAIL: evidence is conclusive and at least one required exact-text assertion failed.
- BLOCKED: prerequisites prevented safe dispatch, with no attempted action evidence.
- UNKNOWN_OUTCOME: dispatch may have occurred but action completion, identity, stability, oracle integrity or action-effect evidence is insufficient. No automatic replay occurs.

For supported descriptions containing an explicit action condition (`when` or `after`), each required output must differ from its initial value to support a conclusive functional verdict. An already-satisfied unchanged result is UNKNOWN_OUTCOME and identifies controlled initial state as a future requirement. This is evidence of an observed post-action change, not proof of causality. Explicit structured final-state checks without such action-dependent wording may pass unchanged when dispatch and stable observations are complete. Existing interpretation restrictions still block unsupported transition or unchanged-state workflows; collecting a baseline does not add those capabilities.

All required observations must be present. Missing or uncertain evidence takes precedence over a conclusive failure in another assertion. Multiple final assertions retain separate results. Intermediate assertions and branching are unsupported. Integrity failures after attempted dispatch retain the evidence with an uncertain verdict rather than describing the sequence as unexecuted.

## Integration and reporting

MCP retains its existing single-use authorization and supplies the approved batch binding. LangGraph carries native evidence to reconciliation; UNKNOWN_OUTCOME batches no longer discard partial rows. Dashboard results show initial/final values, stability, change classification, individual assertions and runtime resolution. Persisted result records and PDF reports retain native execution and resolution evidence, integrity fingerprints and diagnostics.

Added production module: `src/dna/services/observation.py`. Updated desktop execution, native bridge, MCP dispatch, reconciliation, dashboard frontend and PDF reporting. Added `tests/unit/test_observation.py` and synthetic native evidence support; existing mocks now produce the actual structured contract while retaining verdict, oracle, approval and no-replay assertions.

## Native test modernization

The former opt-in test exercised a retired build/XML workflow and posted a run without current approval fields. It now uses an explicitly configured visible supported application and structured requirements through public endpoints: connect, project/chat selection, PID-specific preview, review, oracle confirmation, one execution, duplicate-approval rejection, result retrieval and PDF reporting. It does not start/reset applications, fabricate tokens or invoke internal dispatch methods.

Native actions require explicit configuration and opt-in. This session reports the reference process with no accessible main-window handle. The modernized test was invoked and skipped because the execution configuration was absent; no live action or functional verdict is claimed.

```powershell
Set-Location D:\DNA
$env:DNA_NATIVE_PROJECT = Read-Host "Authorized project directory"
$env:DNA_NATIVE_REQUIREMENTS = Read-Host "Structured requirements CSV"
$env:DNA_NATIVE_PID = Read-Host "Visible authorized application PID"
$env:DNA_NATIVE_EXPECTED_STATUS = Read-Host "Expected batch status: PASS, FAIL or UNKNOWN_OUTCOME"
$env:DNA_NATIVE_EXECUTE = "1" # Explicitly authorize this single native test run
.\.venv\Scripts\python.exe -B -m pytest tests/integration/test_dashboard_real_qt.py `
  -m real_qt -q -s --tb=short -p no:cacheprovider
```

Manual initial-state preparation must be recorded by the operator. It is not performed by the test. Use independently specified incorrect expectations to verify FAIL, and already-satisfied action-dependent requirements to verify UNKNOWN_OUTCOME.

## Read-only diagnostic and verification

`scripts/verify_observation.py` reads an existing production dashboard session report; it never dispatches or replays actions. It exposes all retained action, resolution, baseline, final, assertion and integrity evidence. To produce a new report, use the approved dashboard workflow or explicitly configured native test above.

```powershell
.\.venv\Scripts\python.exe -B scripts\verify_observation.py `
  --dashboard http://127.0.0.1:8765 --session <existing-dashboard-session>
$testTemp = Join-Path $env:LOCALAPPDATA ("DNA-tests-" + [guid]::NewGuid().ToString())
.\.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration `
  -q --tb=short --basetemp="$testTemp" -p no:cacheprovider
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\python.exe -m mypy src
node --check src/dna/dashboard/static/dashboard.js
git diff --check
```

Tests include production polling under a virtual monotonic clock, delayed updates, stable unchanged values, deadline/unstable results, missing/cross-scope evidence, malformed responses, incorrect targets, partial actions, exact oracle comparisons, multiple assertions, input provenance and PDF evidence. Production dispatch, reconciliation, dashboard, MCP and single-use regression tests remain in the suite. Actual counts and final native limitations are recorded in IMPLEMENTATION_PLAN.md. Part 7 is not started.

Final verification: **413 passed, 1 deselected** in 95.88 seconds; dedicated observation suite **43 passed**. Ruff, mypy (116 source files), JavaScript syntax, PowerShell AST, whitespace and shipped-documentation protections passed. The separately invoked native test was **skipped**, not passed. The live read-only production diagnostic returned `Selected process is not an authorized project candidate` with no dispatch; the process had no accessible main-window handle in this session. Mocked production-path verification is complete; live native observation and functional verdict verification remain external.
