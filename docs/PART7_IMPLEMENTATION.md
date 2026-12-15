# Part 7 — Intelligent application state management

## Implemented production path

Requirements can carry a typed `state_policy` with bounded state conditions, explicit observation semantics, user-authored setup strategies, input provenance and optional cleanup actions/verification. Legacy requirements keep their existing conservative interpretation. State policies are part of the requirement fingerprint, review identity and Part 6 assertion evidence digest.

Before a functional action, desktop execution collects current runtime values through the authorized Part 5 bridge. The snapshot binds project/model context, PID, executable, process start identity and main-window handle. Static declarations never count as observed current values. Deterministic compatibility returns SATISFIED, UNSATISFIED, UNKNOWN, UNOBSERVABLE, STALE, AMBIGUOUS or UNSUPPORTED.

If the state is unsuitable, execution requires the separate `state_confirmed` approval bit. The UI presents state policies and setup strategy details for that confirmation; it remains bound into the existing single-use `DesktopBatch.authorization()` hash. Setup strategies must be explicitly present in the reviewed requirement, have bounded steps, supported actions and explicit side-effect descriptions. Text inputs must occur in the policy's independently supplied input list. No strategy is inferred from a control label.

For one verified strategy, the deterministic planner selects that sole user-authored option. For multiple options, actual local Qwen may select only a dynamic-enum strategy reference; it cannot provide selectors, commands, inputs, success claims or authorization. The server resolves that strategy against inspected controls and validates operation, availability, process/window, input and verification conditions. Setup actions use the existing bridge, produce separate action evidence and must be followed by an independent state inspection. Failure or uncertain dispatch prevents the functional test and is never replayed.

The bridge checks the required state again immediately before the first functional action. Each requirement recollects state, records an inherited predecessor, and records setup separately from its functional verdict. Explicit cleanup is separately approved, runs through the same validated adapter and has independent verification conditions. No process termination, restart, persistent-data reset or arbitrary cleanup is supported.

Observation semantics can explicitly say FINAL_STATE, REQUIRED_TRANSITION, ACTION_EFFECT, IDEMPOTENT_OPERATION or UNSPECIFIED. Only explicit final-state/idempotent semantics relax the action-effect state-change rule. Transition semantics require a verifiable baseline and remain conservative. Setup never changes the independent expected value or counts as the functional action.

## Diagnostics and operator verification

`scripts/verify_state_management.py` reads live state and can ask Qwen to select among reviewed strategies. It never dispatches actions and reports `authorized: false`.

```powershell
Set-Location D:\DNA
$projectPath = Read-Host "Authorized Qt project directory"
$requirementsPath = Read-Host "Requirements file with explicit state_policy"
$processId = [int](Read-Host "Visible authorized application PID")
.\.venv\Scripts\python.exe -B scripts\verify_state_management.py `
  --project "$projectPath" --requirements "$requirementsPath" --pid $processId
```

To run the opt-in production flow, configure an accessible application and structured requirements, then separately authorize state setup:

```powershell
$env:DNA_NATIVE_PROJECT = Read-Host "Authorized project directory"
$env:DNA_NATIVE_REQUIREMENTS = Read-Host "Structured requirements file"
$env:DNA_NATIVE_PID = Read-Host "Visible authorized process ID"
$env:DNA_NATIVE_EXPECTED_STATUS = Read-Host "Expected status: PASS, FAIL or UNKNOWN_OUTCOME"
$env:DNA_NATIVE_STATE_AUTHORIZE = "1" # Authorizes the reviewed setup/cleanup scope
$env:DNA_NATIVE_EXECUTE = "1" # Authorizes this native integration test invocation
.\.venv\Scripts\python.exe -B -m pytest tests/integration/test_dashboard_real_qt.py `
  -m real_qt -q -s --tb=short -p no:cacheprovider
```

## Verification status

- Automated: 438 passed, one existing `real_qt` test deselected; 25 dedicated state tests passed. The suite also verifies the existing Part 6 evidence behavior.
- Quality: Ruff, mypy (117 source files), dashboard JavaScript syntax, PowerShell AST and `git diff --check` passed.
- Actual local Qwen: two independent bounded setup-choice calls using `qwen3.5:4b-q4_K_M` each returned `UNCERTAIN` for one of two supplied strategy references. Both were rejected; each used a 293-token estimated prompt with 768 output tokens. No setup was authorized or dispatched. This verifies inference and deterministic rejection, not an accepted Qwen setup.
- Live state/native: blocked. `verify_state_management.py` reported `Selected process is not an authorized project candidate`; current process inspection showed no accessible main-window handle. No native actions or state values are claimed.
- Native integration: invoked separately and skipped because explicit native execution configuration was absent. It was not counted as passed. The fixture-path-dependent toolchain test failed when its temp directory name contained the substring used by its mock; the test now compares the intended executable path directly, and the full suite passes.
- Cleanup and multi-window setup remain limited to the existing main-window adapter scope. No atomic transaction or rollback guarantee is claimed. Part 8 is not started.

Full regression command:

```powershell
$testTemp = Join-Path $env:LOCALAPPDATA ("DNA-tests-" + [guid]::NewGuid().ToString())
.\.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration `
  -q --tb=short --basetemp="$testTemp" -p no:cacheprovider
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\python.exe -m mypy src
node --check src/dna/dashboard/static/dashboard.js
git diff --check
```
