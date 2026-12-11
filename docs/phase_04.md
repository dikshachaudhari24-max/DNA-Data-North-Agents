# Phase 4 — local intelligence (partial)

## Implementation

Phase 4 adds an optional deterministic-first planning branch to the Phase 1–3 Qt
testing pipeline. Structured requirements continue through the existing deterministic
planner. Selected unresolved requirements that contain independent assertions may be
sent to a bounded Model Gateway using the official Ollama Python SDK. A model proposal
must pass strict JSON parsing, typed validation, selector resolution, action/widget
compatibility checks, input-value provenance checks, and a protected-assertion reference
check before it can become the existing Test IR. Model output cannot assign test
verdicts, alter expected values, execute code or commands, or access the application
filesystem directly.

The context builder reads only inventoried files under the selected project root, omits
build trees and configured sensitive filename patterns, limits source size, redacts
common credential-shaped strings, and assigns stable request-local widget references.
It discovers programmatically created widgets from `setObjectName` calls as well as
Designer forms. Requirement text and source excerpts are sent only to the local provider
when a model route is needed. Generated model candidates, diagnostics, and validated
plans are written into unique ignored run workspaces.

## Actual model verification

- Local API: `http://127.0.0.1:11434`, Ollama reports version `0.40.21`.
- Approved alias: `qwen3.5:4b-q4_K_M`, copied locally from the existing
  `qwen3.5:4b` tag. Both tags reported the same model digest; no duplicate model
  download occurred.
- Ollama metadata: Qwen 3.5 family, 4.2B parameters, Q4_K_M quantization, local
  `llama.cpp` runner. The configured runtime context is 2,048 tokens; the model's
  reported theoretical context is much larger and is deliberately not requested.
- `dna model status`: server, exact model alias, quantization, and Python SDK verified.
- `dna model test`: genuine SDK inference returned structured JSON that passed Pydantic
  validation with thinking disabled.
- `temperature_natural_language.csv`: an early response put the text value in the
  generic parameter map; deterministic normalization into the canonical Test IR field
  (with duplicate/value provenance checks) let the validated plan execute.
- The real Qwen planner then ran two end-to-end cases. The existing temperature app
  passed 1/1 test with two assertions. A newly added `qt_greeting_app`, with different
  widget IDs and C++-constructed controls and no profile file, passed 1/1 test with two
  assertions. DNA inferred its default-constructed window class/header from the selected
  app's `main.cpp` and inspected header, without an application-specific DNA planner.
- The matching deliberately defective greeting fixture failed 1/1 test: expected
  `Hello, Mira!`, observed `Hi, Mira!`. In all three final runs, source integrity and
  oracle integrity were `verified`; results came from the independent Qt assertion
  engine. Qwen did not provide the verdict.

The ignored local workspaces retain the machine-readable reports and Qt XML evidence:

| Case | Run | Result evidence |
| --- | --- | --- |
| Temperature conversion | `run_95331a66ee7245ab9c06ea546cc1d74a` | [Requirement report](../workspaces/run_95331a66ee7245ab9c06ea546cc1d74a/reports/requirement_report.json) |
| Unseen greeting app | `run_21b9d3d9a4ea4a068d3793826a03cfcf` | [Requirement report](../workspaces/run_21b9d3d9a4ea4a068d3793826a03cfcf/reports/requirement_report.json) |
| Defective greeting app | `run_dc599fee2b6d413f8ad19d8f573038dd` | [Requirement report](../workspaces/run_dc599fee2b6d413f8ad19d8f573038dd/reports/requirement_report.json) |

## Resource observation

The host exposed an Intel CPU identifier and 14 logical processors. A Windows memory
probe reported 16.64 GB installed RAM and about 1.17 GB available at the time of the
probe. The D: volume probe reported about 317 GB total and 259 GB free. WMI display
adapter queries were denied and `nvidia-smi` was unavailable; Ollama's active process
report showed a CPU runner and zero VRAM allocation. These are environment observations,
not a general hardware guarantee. The 2,048-token context, one request at a time,
three calls per planning batch, 768 output tokens, and one correction are conservative
settings for this host.

## Security status

DNA validates the inference URL as exactly `http://127.0.0.1:11434`, uses the SDK with
environment proxy discovery disabled and redirects disabled, pins the exact approved
model, forbids cloud/provider fallback settings, and exposes no model tools. The model
receives bounded selected context rather than filesystem, subprocess, or network
capabilities. Existing source and oracle fingerprint checks remain in the execution
path. Tests cover remote endpoint/config rejection, malformed model output, widget
selector resolution, assertion preservation, and context discovery.

The running Ollama server's `OLLAMA_NO_CLOUD=1` state could not be verified from its API.
DNA itself has no cloud provider or fallback. The server-level cloud setting remains
unknown; see [local security policy](local_security_policy.md). This implementation
does not claim OS isolation or organizational compliance.

## CLI

```powershell
python -m dna model status
python -m dna model test
python -m dna plan generate --project <project> --requirements <csv> --planner auto
python -m dna test --project <project> --requirements <csv> --planner auto
```

`auto` uses deterministic planning first and local AI only for eligible unresolved
requirements. Use `--planner deterministic` to disable model use. Reports record model
identity, local-only routing, request count, oracle status, evidence, and unresolved
requirements. `model test` makes a real local inference request.

## Regression and acceptance

The nine focused Phase 4 unit/security tests passed. The final complete regression ran
**127 tests: 127 passed, 0 failed, 0 skipped**, including **14 real Qt end-to-end cases**,
at **85.10% project coverage**, above the existing 85% gate. The portable default run
omits the 14 cases marked `real_qt`; the complete command explicitly includes them.
`pip check`, Ruff, format check, mypy, and `dna doctor` passed. `dna model status` and
`dna model test` also passed against the local service. The verified Qt toolchain was
Qt 5.15.2 with qmake and MinGW 8.1.0. CMake and Ninja were absent but are not required
by the supported adapter.

Phase 4 remains **partial**. Genuine dynamic planning and correct/defective Qt outcomes
are verified on two apps, including one previously unseen app. The sample size does not
establish reliable planning across arbitrary prose or industrial applications. Separate
AI application-analysis and no-requirements exploratory execution are not implemented;
the current model route requires independent structured assertions and can leave work
unresolved. The running Ollama cloud-disable state is unknown. Runtime widget discovery
by the native harness works; context-time discovery is limited to Designer UI and
source-visible `setObjectName` patterns. QML, Qt 6, CMake, arbitrary qmake projects,
custom app constructors, and hardware/external integrations remain unsupported as in
Phase 2. Phase 5, LangGraph, and MCP have not been started.
