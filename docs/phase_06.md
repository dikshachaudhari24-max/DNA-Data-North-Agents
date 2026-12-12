# Phase 6: Generic testing request service

## Implementation status

Phase 6 is **partially implemented; acceptance is not claimed**. DNA now exposes a single typed backend service for static analysis, requirement-aware roadmap preparation, execution, event and status retrieval, report retrieval, and logs. Static discoveries are explicitly labeled and the analyser does not launch the target or probe attached resources. A native execution request requires `trusted_application=true`; that flag is an explicit user trust decision, not an OS sandbox. Application source and CSV oracles remain protected by the existing execution pipeline.

The roadmap is generated from discovered project modules and supplied requirement phases/modules. Dependency ordering and per-requirement accounting are deterministic. Natural-language scope may select known module names, but cannot alter CSV expected values. Ambiguous semantics are not resolved by an LLM in this service. No-oracle exploratory execution remains unresolved rather than producing a pass.

An operation journal is atomically persisted before a native batch starts. Duplicate terminal requests with matching input fingerprints return the existing result. If a process ends during an operation, status becomes `UNKNOWN_OUTCOME` and the action is not replayed. The service does not claim active cancellation or safe resumption. Recovery classification and bounded deterministic decisions are available separately; transactional replacement is confined to generated files under a run workspace and supports rollback.

## Analysis and supported capabilities

Analysis extends the existing project inspector, inventory profiler, and `.ui` parser. It records project files, statically declared widgets, signal/slot connections, source-folder modules, build family, dependency hints, and static evidence for possible external resources. Runtime-created widgets are not discovered by this phase's request service. Resource availability is never probed. Static resource matches are uncertain evidence, not proof of hardware presence. Affected requirements can be blocked while independent software requirements continue.

Verified native execution remains limited to the existing Windows Qt 5 Widgets, qmake, and MinGW path. Qt Quick/QML execution, CMake and MSVC adapters, imported qmake `.pri` projects, multi-module execution in one backend request, and dynamic test-plan generation without an independent oracle are unsupported. The backend service is callable from Python; no complete dashboard or public HTTP API is supplied.

## Security and known integration blocker

The local workspace is not a process sandbox. A trusted application executes with DNA's operating-system privileges. Remote MCP, cloud inference, arbitrary generated commands, source edits, oracle edits, and unapproved external effects remain disabled. The prompt is not allowed to change these policies.

Phase 5's graph-to-MCP batch path previously stalled inside the Windows MCP child at the initial `git --version` toolchain probe, before Qt build/test. The attempted no-console subprocess setting did not resolve that observed stall. The Phase 6 service calls the existing graph path and therefore cannot claim a completed end-to-end Phase 6 run until that integration defect is resolved and verified. There is no recovery loop around an unknown native operation.

## Verification

See the Phase 6 implementation test run and the repository's Phase 1–5 evidence in [Phase 5](phase_05.md). Tests added for Phase 6 cover static widget analysis, no-oracle result handling, recovery bounds and non-retry of functional failures, and generated-artifact rollback. Compatibility is not claimed for applications outside the adapters listed above. Phase 7 has not started.
