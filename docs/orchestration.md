# Desktop orchestration

The dashboard prepares the review before the graph. Static analysis and local input parsing supply fingerprints. The dashboard requests local intent analysis for every row before checking planning eligibility. Optional action proposals require independent expectations. Fully structured rows keep their original actions. Review and trust are mandatory. The user can reject a proposal before any native dispatch.

An approved run creates a transient `AgentState` and validated `DesktopBatch`. One LangGraph invocation streams updates with tracing disabled and no desktop checkpointer. These are the five existing nodes.

| Node | Desktop responsibility |
| --- | --- |
| `preflight` | Validate inputs and reload the reviewed input. |
| `inspect` | Call `inspect_application` for a fresh bounded project inspection. |
| `route_planning` | Match fingerprints, validate scope, reconstruct checks from the oracle and revalidate approved proposals against selector evidence. |
| `execute_batch` | Submit at most one authorized `execute_requirement_batch`. The service checks process identity and accessibility, and monitors integrity around dispatch. |
| `finalize` | Recheck fingerprints, reconcile ordered observations and independently compare strings to the original expectations. |

Preflight, inspection or planning failures route to finalization and skip remaining operational nodes. A missing or uncertain batch response cannot earn PASS and is never automatically retried. The graph has a recursion limit of 12, a maximum 150-second run budget and a maximum 90-second batch call, subject to shorter configured limits. Transport cleanup has its own bounds. The dashboard saves the summary and renders the PDF after the graph. A report event requires a saved PDF.

Legacy CLI graph execution has separate checkpoint and event files. A CLI call without an approved desktop batch cannot perform native testing. Phase documents describing the original generated-harness workflow are historical.
