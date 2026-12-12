# Phase 6B Task 03 — Ollama and Qwen verification

## Implementation

The Ollama health check now distinguishes local API reachability from Python SDK
availability/reachability, exact configured tag installation, and the currently loaded
model. It reports the discovered `ollama` executable path (PATH lookup), API version,
SDK version, configured and loaded context, runtime, memory fields where the local API
reports them, and whether DNA's own cloud/fallback routes are disabled. Server-side
Ollama cloud policy remains unknown, so `cloud_disabled` is not inferred from DNA's
configuration. `/api/version` is optional for older servers; `/api/tags` is the
reachability check. Status does not load or infer with a model.

The real `dna model test` uses the existing provider and gateway, requires the exact
configured model, performs a structured inference, and checks Pydantic schema and
semantic `ok` response. Its JSON output reports `PASS`, `FAIL`, `BLOCKED`, or
`UNAVAILABLE`, request count, actual response model, latency, token counts, Ollama
timings, generation rate when measurable, and whether the model was already loaded.
Planning workspaces now preserve per-request model timing and token evidence,
correction attempts, validation outcome, context, and available loaded-runtime memory
metadata. No prompts or application source are copied into inference evidence.

Candidate validation explicitly rejects duplicate/ambiguous object names and
`read_property` steps without their required property. Existing Test IR, action
compatibility, bounded corrections, source-value provenance, and protected CSV
assertions remain in force.

## Environment and real inference results

- Ollama CLI was not found on PATH (`Get-Command ollama` / `ollama --version` could not
  run). This does not mean the service or model is absent: DNA's loopback API and SDK
  were reachable.
- Server: `0.40.21`; Python SDK: `0.6.5`.
- Exact configured tag `qwen3.5:4b-q4_K_M`: installed and loaded; reported as 4.2B,
  Q4_K_M, `llama.cpp`, loaded context 2,048, GPU memory 0 bytes. The model metadata
  reports theoretical context 262,144; DNA requests 2,048.
- DNA's configured cloud and fallback routes are disabled. Server-level Ollama cloud
  configuration is not exposed by the checked API and remains unverified.
- `python -m dna model test`: genuine local gateway inference **PASS**, one call,
  structured JSON/schema/semantic check passed. The final run observed the model
  unloaded before inference and therefore measured a cold load: 8.65 seconds total,
  40 prompt tokens, 6 generated tokens, 7.53 seconds model-load duration, 627 ms prompt
  evaluation, 437 ms generation, and 13.72 generated tokens/second. A previous warm
  run took 4.71 seconds with 40 prompt tokens and 10 output tokens; Ollama reported
  4.68 seconds total, 2.57 seconds prompt evaluation, 2.07 seconds generation, and
  15.6 ms load duration while `/api/ps` showed the model already loaded. The result
  records warm state based on that pre-request loaded observation.
- Explicit `--planner ai` with `temperature_natural_language.csv` generated a valid
  two-action, two-assertion Test IR plan. A second explicit AI plan against the separate
  greeting fixture did the same. The greeting call took 30.65 seconds, used 1,373
  prompt and 193 generated tokens, and returned a schema-valid, semantically validated
  plan in one call with zero corrections. Its protected expected values remained those
  supplied by the CSV. These runs generated no functional PASS/FAIL verdict because
  full Qt execution was not part of AI-planner verification.
- Routing verification: deterministic planning of the structured temperature
  requirement recorded `model_calls: 0`; `--planner auto` on the natural-language
  temperature requirement routed to Qwen, made one call, and validated a plan in
  30.81 seconds (1,371 prompt / 185 generated tokens, 11.92 generated tokens/second).
- The two planning run workspaces are `workspaces/run_73d1997571134bbc8807ad5d421e1c55`
  and `workspaces/run_598df2a480794cb1b2fbf4910e152ce6`.
- Routing workspaces: deterministic `workspaces/run_f6b304662cc64b5a835d6ad1c7164458`,
  auto `workspaces/run_384514f3c28944d0bad8a11d5370816d`.

## Boundaries

The AI planner still requires independent assertion data and source-supported inputs;
requirements with missing expected results or no protected assertions remain unresolved.
It does not currently provide a broad reliability guarantee for arbitrary natural
language, every Qt widget, or unsupported action types. This task did not add an LLM
provider, alter model/configuration, download models, execute full MCP orchestration,
or start Task 04. Ollama CLI availability on PATH and server-side cloud-disable state
remain environment limitations.
