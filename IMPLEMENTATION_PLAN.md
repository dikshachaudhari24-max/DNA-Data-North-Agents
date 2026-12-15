# Part 3 Implementation Checklist

# Part 7 application state management

- [x] IMPLEMENTED: typed user-authored state policy, explicit observation semantics, runtime-only state snapshots, canonical fingerprints and deterministic compatibility evaluation.
- [x] IMPLEMENTED: bounded user-supplied strategy catalog; deterministic single-strategy choice and constrained local Qwen selection when multiple approved candidates exist. No invented reset behavior or new adapter operations.
- [x] IMPLEMENTED: separate setup/cleanup approval flag bound to the single-use batch; dashboard displays policy and requires a separate confirmation. Server-side execution inspects current state, prepares only when necessary, verifies outcomes and gates functional dispatch inside the native bridge.
- [x] IMPLEMENTED: per-requirement state reinspection/inheritance, separately recorded setup and cleanup evidence, independent oracle preservation, explicit final-state/idempotent semantics and conservative transition semantics.
- [x] AUTOMATED_TEST_VERIFIED: initial 25 dedicated tests pass, including production dispatch of two sequential requirements with setup, authorization denial and verification failure preventing functional actions.
- [x] Final adversarial review and regression: **438 passed, 1 deselected** in 79.03s (`.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration -q --tb=short --basetemp=.tmp/part7-final -p no:cacheprovider`). Dedicated state tests: **25 passed**. Initial suite found the temp-path-sensitive toolchain fixture; corrected its mock to identify one specific qmake path. Subsequent full suite passed.
- [x] Quality checks: Ruff passed; mypy passed for 117 source files; JavaScript syntax, PowerShell AST and `git diff --check` passed.
- [x] Actual local Qwen attempted twice: `qwen3.5:4b-q4_K_M`, both selected an allowed reference but declared `UNCERTAIN`; validator rejected, 293 estimated request tokens / 768 output tokens each. No authorization or action dispatch.
- [x] Live state diagnostic attempted: blocked with `Selected process is not an authorized project candidate`; current process handle is zero. Modernized native opt-in test skipped for missing explicit configuration. No native setup, functional action or verdict was performed.
- [x] Generic report and exact commands: `docs/PART7_IMPLEMENTATION.md`. Status: IMPLEMENTED and AUTOMATED_TEST_VERIFIED; MODEL_VERIFIED for actual constrained inference/rejection only; NATIVE_VERIFIED pending operator access. Part 8 not started.
- Baseline regression found a fixture defect: toolchain test used `"first" in str(path)` and the isolated directory `.tmp/part7-first` caused both fake kits to be classified as the first kit. Replaced this with exact comparison to the intended first qmake path; isolated regression passed without changing the expected result.

# Part 6 observation and evidence engine

- [x] Inspect native change-only observation, service verdicts, graph reconciliation, dashboard/PDF and obsolete native test.
- [x] Structured action attempts/returns and monotonic initial/final sampling in the production bridge; no state reset or replay.
- [x] One independent evidence evaluator for service and reconciliation; bind requirement/oracle/review/process/window/execution identity, preserve action-dependent uncertainty.
- [x] Dashboard/PDF reporting retains initial/final values, action/sample records, resolution, stability, state change and individual assertions. Added read-only `scripts/verify_observation.py` for existing dashboard reports. Modernized the opt-in native test to use public connect/preview/review/PID/approval/run/report endpoints against an explicitly configured supported visible application; no retired build/XML flow or authorization bypass.
- [x] Dedicated evidence module: **43 passed**, including production PowerShell polling with a virtual monotonic clock, stable/unchanged/delayed/unstable outcomes, malformed and cross-bound evidence, partial actions, inputs, multiple assertions and PDF evidence. Existing production mocks now emit structured native evidence. Initial focused run found four obsolete mock/expectation failures; corrected payloads and retained oracle/single-use/no-replay assertions. The polling test harness initially returned PowerShell's nonzero status for its deliberate completion exception; it now handles only that sentinel and rethrows other errors.
- [x] Final response-validation hardening regression: **413 passed, 1 deselected** in 95.88s. Command: `.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration -q --tb=short --basetemp=.tmp/part6-verified -p no:cacheprovider`. Earlier complete run after integrity retention also passed 413/1. Ruff passed, mypy passed for 116 source files; JavaScript syntax, PowerShell AST and whitespace checks passed. Final documentation protection: 1 passed. Diagnostic CLI help executed successfully. `docs/PART6_IMPLEMENTATION.md` documents architecture, verdict semantics and commands.
- [x] Native verification attempted separately: modernized `real_qt` test **1 skipped**, explicitly missing DNA_NATIVE_EXECUTE/project/requirements/PID/expected-status configuration. Live read-only production resolver returned BLOCKED: `Selected process is not an authorized project candidate`; PID 15428 had MainWindowHandle=0. No native target actions, observed values or functional verdicts are claimed. No initial-state reset or Part 7 work was performed.
- Integrity semantics correction: a requirement document changing after dispatch now retains attempted-action evidence and yields UNKNOWN_OUTCOME rather than the prior BLOCKED/INVALID classification. The regression assertion was updated to require both uncertainty and preserved attempted-dispatch evidence. Pre-dispatch integrity failures remain blocked/invalid. Reconciliation retains partial evidence without accepting it as a verdict.

# Part 5 runtime selector resolver

- [x] Inspect production static selector dispatch and native exact-only lookup.
- [x] Build trusted structural/runtime identity contracts on the server, preserving review and oracle bindings.
- [x] Resolve within authorized process/main window; bounded exact and structurally verified qualified candidates; reject duplicates and stale RuntimeIds.
- [x] Repeat identity and capability checks in the native invocation before each action and observation; retain no-replay and attempted-dispatch evidence.
- [x] Add read-only production diagnostic without static fallback or action dispatch.
- [x] Dedicated native resolver and production-path tests: 27 passed. Initial harness launch with `-File` was blocked by Windows script execution policy; harness now uses the same `-Command` invocation as the production bridge and existing tests, without changing system policy. Default regression before new tests: 343 passed, 1 deselected.
- [x] Dashboard resolution evidence and reconciliation propagation added; trusted resolution remains server-side behind existing MCP/LangGraph approval and single-use boundaries. Production dispatch tests verify structural contracts, independent oracle preservation and stopping after uncertain dispatch.
- [x] Read-only native diagnostic attempted for authorized reference PID 15428: `Selected process is not an authorized project candidate`; no static fallback or native actions. Existing `test_dashboard_executes_repository_qt_fixture` explicitly attempted: failed HTTP 400 `Select a chat and PID, review and confirm the independent oracle` because its legacy payload lacks reviewed approval/PID fields. No resolution/native actions were reached; not counted as passed.
- [x] Full regressions and quality checks: **370 passed, 1 deselected** in 102.60s using `.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration -q --tb=short --basetemp=.tmp/part5-final -p no:cacheprovider`. Dedicated resolver module: **27 passed**. Final documentation protection: **1 passed**. Ruff passed; mypy passed for 115 source files; JavaScript syntax and PowerShell AST passed. The separately attempted opt-in native test failed before dispatch as recorded above, and is not included in the passing default count.
- [x] Generic report: `docs/PART5_IMPLEMENTATION.md`; existing historical `docs/phase_05.md` retained. Production changes: `services/resolution.py`, desktop dispatch and native bridge, reconciliation and dashboard result evidence; diagnostic: `scripts/verify_runtime_resolution.py`; tests: `tests/unit/test_runtime_resolution.py`.
- Live read-only resolution and native action verification remain externally unverified. Main-window-only scope is preserved; other windows are not scanned or implicitly authorized. Parts 6–9 remain unstarted. Independent read-only command: `.\.venv\Scripts\python.exe -B scripts\verify_runtime_resolution.py --project D:\QTAutoTest --requirements D:\DNA\debug_requirements.csv --pid 15428` (replace PID with the current authorized visible process).

## Part 3A — Static perception
- [x] Preserved inventory/provenance and verified the production static diagnostic on `D:\QTAutoTest` (7 controls, complete).

## Part 3B — Runtime perception
- [x] Canonical project candidate authorization precedes inspection; executable and start identity are rechecked before and after.
- [x] Bounded control traversal (500), hierarchy depth (16), metadata (512 chars), and inspection deadline (6 seconds) report truncation/partial status.
- [x] Added authorization, identity, malformed data, and bounds tests; runtime diagnostic now requires project and PID.
- [ ] Live UIA remains externally unverified: the observed `QTAutoTest` PID had `MainWindowHandle=0` and was correctly excluded as a candidate.

## Part 3C — Unified context
- [x] Reproduced and corrected dynamic-text and parent-hierarchy failures; 13 dedicated tests pass.
- [x] Deterministic global candidate evaluation, conservative roles, evidence metadata, ambiguity accounting, and stable semantic fingerprints are covered.

## Part 3D — Relevance and token budgeting
- [x] Relevance is action/observation aware; exact labels and numeric identity outrank generic terms. Expected and live output values do not affect output identity selection.
- [x] Model requests use compact selector records with stable evidence refs, ambiguity links, exact-list token accounting, role coverage, missing evidence, and explicit insufficient-context status.
- [x] Dedicated tests cover competing labels, numeric names, dynamic values, compact records, ref resolution, small budgets, semantic completeness, ambiguity, multiple actions and multiple observations.

## Part 3E — Production Qwen
- [x] Production requirement analysis and proposal requests receive selected untrusted context; expected values remain sourced from requirements and proposals retain independent validation.
- [x] Added production-path tests and `scripts/verify_qwen_context.py`; actual Qwen requests carried the selected compact controls and response diagnostics retain parsed output plus validation outcome.
- [x] Native model diagnostic accepted REQ_2 (`pushButton_2`, `outputLabel`) and rejected REQ_1 because Qwen returned the visible label `Button 1` instead of selector `pushButton`; selector validation was preserved.

## Part 3F — Dashboard and LangGraph
- [x] Dashboard preview accepts an optional PID, authorizes it before read-only runtime collection, falls back to static-only context, exposes diagnostics, and revalidates context identity before execution.
- [x] LangGraph inspection propagates unified context; dashboard/orchestration tests cover propagation, stale context, project isolation, approval, and single-use execution.

## Verification
- [x] Requirement diagnostics selected `pushButton` + `outputLabel` for Button 1 and `pushButton_2` + `outputLabel` for Button 2. Each used 150–151 selected tokens against 768 available; semantic coverage was complete.
- [x] Qwen and native-context diagnostics used PID 15428, but runtime authorization reported no visible project candidate; `Get-Process` showed `MainWindowHandle=0`, so these runs used static evidence only.
- [x] Full regression: 293 passed, 1 deselected. The sole deselection is covered by `pyproject.toml`'s default `-m 'not real_qt'` marker filter.
- [x] Ruff, mypy, dashboard JavaScript syntax, PowerShell AST, and `git diff --check` passed. After the final dead-variable cleanup, Ruff and the 10 focused selector/production-request tests passed again.
- [x] Final acceptance review completed; Part 4 not started.

# Part 4 — Intelligent planning engine

## Independent-verification finalization

- [x] Reproduced documentation failure (prohibited application name and second button identifier in shipped report); replaced with generic evidence descriptions and parameterized commands, without changing the protection test.
- [x] Reproduced runtime false ambiguity through unified evidence → selection → production model validation → compilation. Unique MATCHED records retain one runtime candidate as provenance; compact metadata misclassified it as ambiguity, and the compiler rejected any truthy ambiguity metadata.
- [x] Separate candidate provenance from unresolved ambiguity and validate trusted full evidence. Preserve static/runtime unmatched status while explicitly recording structurally conflicting identity evidence; compilation rejects that evidence.
- [x] Run dedicated tests, dashboard, full regression and quality checks after corrections. Focused suite: 69 passed. Full regression: 343 passed, 1 deselected (55.31s). Dashboard: 27 passed (19.29s). Ruff, mypy (114 files), JavaScript syntax and PowerShell AST passed. The native Qt test remains excluded by the existing marker policy.
- [x] Attempt two actual production diagnostics and record native limitations accurately. Both `.tmp/part4-finalize-qwen1.json` and `.tmp/part4-finalize-qwen2.json` accepted 2/2 actual Qwen proposals; REQ_1 clicked C0002, REQ_2 clicked C0003, both observed C0001/text, with independent expectations unchanged. Both requested PID 15428 and returned `Selected process is not an authorized project candidate`; this session reported MainWindowHandle=0. Both therefore remain STATIC_PROVISIONAL with execution_ready=false, not actual runtime-backed verification. No native actions were performed. Realistic unified-runtime automated tests independently cover successful runtime-supported compilation.
- Final post-document-edit regression: documentation protection plus dedicated reference module **47 passed** (46 reference tests and 1 documentation test). Ruff and whitespace checks passed again. Exact external diagnostic: `$appPid = (Get-Process QTAutoTest).Id; .\.venv\Scripts\python.exe -B scripts\verify_qwen_context.py --project D:\QTAutoTest --requirements D:\DNA\debug_requirements.csv --pid $appPid`. Part 5 remains unstarted.

Latest independent baseline: 292 passed, 1 failed, 1 deselected; the dashboard setup-state failure is under investigation.

- [x] Replace free-form model selectors with bounded reference plans and dynamic schemas.
- [x] Bind catalogs to project, context, source, requirement and review; compile through trusted evidence.
- [x] Validate semantic roles, ordered actions, input provenance, capabilities and ambiguity.
- [x] Preserve independent oracle and explicit deterministic execution paths; classify unsupported sequences.
- [x] Budget system, catalog, requirement, schema, output and provider overhead.
- [x] Integrate dashboard, LangGraph and MCP; preserve human approval and single-use execution.
- [x] Correct dashboard setup-state lifecycle defect with deterministic regression coverage.
- [x] Add dedicated reference planner/compiler tests and production integration coverage.
- [x] Extend production diagnostic and attempt repeated actual Qwen inference without native actions.
- [x] Run full regression, Ruff, mypy, frontend syntax and whitespace checks; record actual evidence.

Execution boundary: Part 5 native selector resolution and Parts 6–8 remain excluded.

## Part 4 implementation and verification evidence

- `planning/references.py` defines strict bounded steps and observations, per-request action/observation reference enums, compact catalogs without selector strings, full evidence resolution, and a pure compiler. SHA-256 binding includes canonical project, source/context fingerprints, requirement content, oracle, catalog and a fresh review scope. Compilation is repeated at `resolve`, used by preview, graph planning and MCP execution. The original independent `apply_proposal` validator remains in the path.
- Semantic validation checks request-specific roles and action order, rejects ambiguous correspondence and duplicate semantic candidates, rejects disabled/offscreen controls, and distinguishes static provisional, unknown runtime capability and runtime-supported planning. No proposal itself grants execution readiness. Current adapter requires 1–8 actions and 1–8 distinct text observations; read-only plans, branching, state transitions and unsupported properties remain explicitly unsupported. Multiple actions and independent assertions compile without copying model expectations.
- Budget estimates include system text, full request, dynamic schema, 64-token provider overhead and output reservation. Essential candidates are never dropped to force fitting. Requirement analysis still precedes planning eligibility checks for all ingested rows. No regeneration or native replay was introduced.
- Dashboard exposes reference catalog, plan, compiled sequence, independent assertions, status and readiness. LangGraph now requests the reviewed runtime PID via the existing read-only MCP inspection tool and retains that authorized snapshot instead of overwriting it with static context. The existing hash-bound, human-approved single-use batch remains unchanged.
- Dashboard root cause: `_refresh_model_status` unconditionally replaced terminal setup states with `idle`. A health refresh completing after setup failure erased the failure. Removed that reset; only an explicit new setup operation replaces the terminal outcome. Added deterministic coverage forcing health refresh completion after a recorded worker failure, without sleeps or weaker assertions.
- Initial production-path run: 10 failed, 31 passed because mocks returned the old selector contract and generic fixtures lacked identifiable actions. Updated mock responses to references, made action intent explicit in the two success fixtures, retained rejection/oracle/approval assertions. Follow-up: 36 desktop/interpretation tests passed. New frozen-model test fixtures initially attempted forbidden assignment; corrected to immutable model copies. Dedicated compiler tests then passed (37, subsequently expanded to 41).
- Integration retest: 57 reference/desktop tests passed, including stale review rejection, graph context preservation and MCP authorized inspection. First complete regression: 331 passed, 1 deselected, before the last integration tests were added.
- Actual Ollama `qwen3.5:4b-q4_K_M` diagnostics ran twice. Both accepted 2/2 reference proposals: REQ_1 clicked C0002, REQ_2 clicked C0003, both observed C0001/text. Trusted compilation produced the corresponding inspected controls; independent expectations remained 10 and 20. No target actions were performed. Raw local diagnostic artifacts: `.tmp/part4-qwen-1.json`, `.tmp/part4-qwen-2.json`.
- Each actual planning request estimated 68 system + 76 context + 202 schema + 64 overhead + 768 output = 1,178 tokens of 2,048. The second run requested PID 15428 but authorized runtime collection returned `Selected process is not an authorized project candidate`; `Get-Process QTAutoTest` showed `MainWindowHandle=0`. Both runs therefore demonstrate static-provisional model planning, not live execution or general model reliability.
- Ruff, mypy (114 source files), JavaScript syntax and whitespace checks passed before the final added tests. Final full regression and repeated dashboard evidence follow below.

## Final Part 4 verification — 2026-12-15

- Complete final suite: **338 passed, 1 deselected**, 76.41 seconds. Command: `.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration -q --tb=short --basetemp=.tmp/part4-final -p no:cacheprovider`.
- Dedicated reference planner/compiler module: **41 passed**. Covers reference identity and scopes, semantic roles, current-output injection, runtime capabilities, ambiguity, strict schema, dynamic enums/provider propagation, complete budgeting, multi-step/multi-observation production compilation, input provenance and oracle preservation.
- Dashboard module repeated three times: **27 passed** in each run (20.65s, 20.88s, 21.08s), using separate basetemp directories. Both original endpoint assertion and deterministic worker-order regression passed each time.
- Sole default deselection: `tests/integration/test_dashboard_real_qt.py::test_dashboard_executes_repository_qt_fixture`, excluded by the repository's `not real_qt` marker setting. Explicit collection confirmed exactly one real_qt test. It was not executed.
- Final Ruff: all checks passed. Final mypy: no issues in 114 source files. Dashboard JavaScript syntax, PowerShell AST parsing and `git diff --check` passed. Git emitted only existing LF-to-CRLF normalization warnings, no whitespace errors.
- Implementation and mocked/integration verification complete. Actual Qwen planning verified twice at 2/2 acceptance with static fallback; native runtime-backed planning/execution remains unverified in this agent session because the reference process has no accessible visible window. No Part 5 work or native action replay was performed.
- Consolidated architecture, actual Qwen responses, changed files, limitations and exact independent PowerShell commands: `docs/PART4_IMPLEMENTATION.md`.
