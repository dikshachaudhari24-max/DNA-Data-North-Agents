# Part 4 implementation and verification

## Independent-verification corrections

The runtime-backed production regression reproduced a false ambiguity rejection: unified evidence retained one runtime candidate for a uniquely matched control, selection placed that provenance in an ambiguity field, and compilation rejected the truthy field. Candidate provenance now has its own compact field. Selection and compilation share full-evidence correspondence checks, preserving rejection of multiple candidates, contradictory matches and structural conflicts. Unmatched static evidence retains its classification and records identity conflicts explicitly; conflicting evidence cannot compile as a provisional proposal.

The shipped-documentation protection test also reproduced a failure caused by local reference-specific names in this report. Those names were removed from shipped documentation; generic architecture, results and parameterized verification commands remain. The test and its scope are unchanged. Reference-specific diagnostic artifacts remain in the existing local `.tmp` directory.

After correction, the complete regression passed **343 tests, with 1 native Qt test deselected**. The focused reference/context/selection/documentation run passed **69 tests**, including five new realistic unified-runtime production cases. Dashboard passed **27 tests**. Ruff, mypy (114 source files), JavaScript syntax and PowerShell parsing passed. The mocked runtime production case verifies accepted runtime-supported compilation with preserved expectations and no execution authority; actual native inspection remains unavailable in this agent session.

Both post-correction actual Qwen diagnostics accepted 2/2 proposals, but both reported an unauthorized visible-process candidate and used `STATIC_PROVISIONAL` fallback with `execution_ready: false`. Their local artifacts are `.tmp/part4-finalize-qwen1.json` and `.tmp/part4-finalize-qwen2.json`. The final documentation/reference module rerun passed 47 tests; whitespace checks also passed. These outcomes do not establish live runtime-backed verification.

## Production architecture

`planning/desktop.propose` still sends every ingested requirement through the existing Qwen analysis pathway. Independent interpretation supplies expectations and action inputs. The new `planning/references.py` builds a request-specific catalog, supplies a constrained JSON schema through the existing gateway and Ollama `format` parameter, validates model references semantically, and compiles inspected evidence into the existing desktop requirement representation. `apply_proposal` independently checks the compiled adapter targets and preserves the oracle.

The model contract is bounded to eight ordered `steps` (`click` or `set_text`, `target_ref`, optional user input) and eight `observations` (`target_ref`, `property: text`). Dynamic enums contain only the request's action or observation references. Unknown fields, model expectations, selector strings, fabricated references, cross-role choices and incorrect action ordering are rejected. No deterministic normalization of model selectors or fallback proposal fabrication is used.

Catalog bindings include project, source, context, original requirement/oracle, complete retained evidence and a fresh review scope. `resolve` reconstructs and recompiles the reference plan and compares the result with the reviewed compiled proposal. This validation runs during preview, LangGraph planning and MCP dispatch. The model catalog separates references from labels and omits source/runtime selector identifiers. Full evidence remains available internally.

Static-only proposals report `STATIC_PROVISIONAL`; runtime evidence distinguishes confirmed, unknown, unsupported, disabled, offscreen and ambiguous controls. Even a runtime-supported proposal reports `execution_ready: false`: planning alone grants no execution authority. Existing human approval, process authorization, source integrity, one-shot batch authorization and no-replay behavior remain enforced.

The existing adapter supports one to eight actions and one to eight distinct exact-text observations. Ordered text entry followed by clicks and multiple independently specified observations are covered. Read-only plans, unsupported properties, branches, loops and state-transition checks receive limitations rather than invented execution support. Part 5 selector resolution and Parts 6–8 are unchanged.

## Integration

- Dashboard preview uses the new planner and exposes its catalog, reference plan, compiled sequence, independent assertions, planning status, diagnostics and runtime readiness. Frontend review shows readable labels alongside references.
- LangGraph preserves the reviewed runtime context. The existing `inspect_application` MCP tool accepts an optional PID for approved desktop runs, authorizes it through `inspect_project_runtime`, and returns unified evidence. Graph planning invokes the same compiler before dispatch; stale reference scope blocks dispatch.
- MCP serializes the existing review/batch models with reference plans and bindings. Execution still verifies the complete single-use batch hash and reconstructs current evidence before resolving it. No unrestricted tool was added.
- Explicit user-authored deterministic plans continue through their existing path.

## Dashboard regression

The health refresh worker replaced every non-active setup state with `idle`. Consequently, a refresh completing after a setup worker recorded `setup_failed` erased that failure. The defect was in production lifecycle handling, not an assertion that needed a longer sleep. Health refresh now updates health information without clearing the setup outcome. Starting a new setup operation remains responsible for replacing the previous operation's state.

`test_health_refresh_preserves_completed_setup_failure` forces this ordering synchronously. The original endpoint test still requires `setup_failed` and its error message.

## Actual Qwen evidence

Two independent calls to the production diagnostic used `qwen3.5:4b-q4_K_M`, context 2048, output allowance 768. Both runs accepted 2/2 proposals. The second run produced:

```json
{
  "REQ_1": {
    "steps": [{"action": "click", "target_ref": "C0002", "value": null}],
    "observations": [{"target_ref": "C0001", "property": "text"}]
  },
  "REQ_2": {
    "steps": [{"action": "click", "target_ref": "C0003", "value": null}],
    "observations": [{"target_ref": "C0001", "property": "text"}]
  }
}
```

For this snapshot only, trusted evidence resolved C0002 to the first inspected button, C0003 to the second inspected button, and C0001 to the inspected output control. Independent expected values remained `10` and `20`. These reference-application identifiers occur only in diagnostic evidence and fixtures, not production planning rules.

Each complete request estimated 68 system + 76 request context + 202 dynamic schema + 64 provider overhead + 768 output = **1178/2048 tokens**. These are estimates, not measured tokenizer counts. Schemas and exact parsed responses are retained by the diagnostic.

The PID-based second run returned `Selected process is not an authorized project candidate` for PID 15428. `Get-Process -Name $processName` reported `MainWindowHandle=0`. The diagnostic therefore used its explicit static fallback and reported `STATIC_PROVISIONAL`. These runs verify actual reference-based model inference, not live runtime execution or general model reliability. No target actions were executed. Local raw artifacts are `.tmp/part4-qwen-1.json` and `.tmp/part4-qwen-2.json`.

## Changed files

- Added `src/dna/planning/references.py` and `tests/unit/test_reference_planning.py`.
- Updated `src/dna/planning/desktop.py`, `src/dna/analysis/selection.py`, and `src/dna/services/desktop.py`.
- Updated dashboard server/frontend, `src/dna/orchestration/graph.py`, and `src/dna/mcp_server/__main__.py`.
- Extended `scripts/verify_qwen_context.py` and desktop workflow, interpretation and dashboard tests.
- Updated `IMPLEMENTATION_PLAN.md` and added this report.

## Independent PowerShell verification

```powershell
Set-Location D:\DNA
$testTemp = Join-Path $env:LOCALAPPDATA ("DNA-tests-" + [guid]::NewGuid().ToString())
.\.venv\Scripts\python.exe -B -m pytest tests/unit tests/integration `
  -q --tb=short --basetemp="$testTemp" -p no:cacheprovider
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\python.exe -m mypy src
node --check src/dna/dashboard/static/dashboard.js
git diff --check

$processName = Read-Host "Visible application process name"
$projectPath = Read-Host "Authorized project directory"
$requirementsPath = Read-Host "Requirements CSV path"
$appPid = (Get-Process -Name $processName).Id
.\.venv\Scripts\python.exe -B scripts\verify_qwen_context.py `
  --project "$projectPath" --requirements "$requirementsPath" --pid $appPid
```

To opt into the excluded native regression explicitly, run:

```powershell
.\.venv\Scripts\python.exe -B -m pytest `
  tests/integration/test_dashboard_real_qt.py -m real_qt -q --tb=short
```

Final verification: **338 passed, 1 deselected** in the complete unit/integration suite; **41 passed** in the dedicated reference planner/compiler module. The dashboard module passed **27 tests in each of three independent repetitions**. Ruff, mypy (114 source files), JavaScript syntax, PowerShell AST and whitespace checks passed. The sole deselection is `test_dashboard_executes_repository_qt_fixture`, excluded by the default `not real_qt` marker. Full execution evidence is recorded in `IMPLEMENTATION_PLAN.md`.
