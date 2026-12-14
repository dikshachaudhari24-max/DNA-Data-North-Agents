# Phase 5: Stateful Agent Orchestration

> For DNA 0.4 desktop testing use the [dashboard guide](dashboard.md) and [Qt Creator installer](qtcreator.md). The older CLI, build and Test IR details below describe development workflows. Desktop runs never stage sources or invoke a build.


## Implementation status

Phase 5 is **partially implemented and partially verified**. LangGraph and the official MCP SDK are installed and used. The local graph, persistent stdio MCP session, approved tool discovery, real inspection call, deterministic route, secure checkpoint verification, and direct Qt regression fixtures are present. End-to-end graph execution through the MCP batch reached the existing planning and profile services but stalled at the first toolchain probe (`git --version`) inside the Windows stdio server child. The Qt build and test did not begin. The interrupted run was not replayed. Therefore Phase 5 acceptance is not claimed.

## Architecture

```mermaid
flowchart TD
  CLI[DNA CLI] --> G[Typed LangGraph state]
  G --> P[Preflight]
  P --> I[MCP inspect_application]
  I --> R[Deterministic-first planner route]
  R --> B[MCP execute_requirement_batch]
  B --> S[Existing requirement service]
  S --> Q[Generic Qt Test engine]
  Q --> A[Protected oracle and evidence validation]
  A --> F[Report and terminal checkpoint]
```

The finite graph has `preflight`, `inspect`, `route_planning`, `execute_batch`, and `finalize` nodes with explicit edges to termination and LangGraph's recursion limit set to 12. `AgentState` contains run identity, canonical user-selected paths, scope, planner mode, stage, status, compact inspection/report data, and structured event references. Nodes reuse the existing requirement loader, planner, assertion validation, testing engine, source integrity and reporting services. GUI execution remains one worker.

Structured complete instructions are routed to deterministic planning in `auto` mode. Other records are routed to the existing bounded Qwen planner, which remains local-only. A genuine function FAIL is reported as a functional result and does not enter a plan correction loop. No app names, widget IDs, expected values, or business logic were added to core orchestration.

## MCP tools and authorization

The server runs as `python -m dna.mcp_server` over stdio. The client process is reused for both tool calls during the run and the tool inventory is discovered once. Server identity is checked by the client against `dna-local-testing`; only these tools are registered and accepted:

| Tool | Purpose | Authorization |
| --- | --- | --- |
| `inspect_application` | Inspect current approved project | Per-run random ID and paths supplied by the CLI-created client process |
| `execute_requirement_batch` | Use existing requirement service once for selected scope | Same run ID; planner restricted to `auto`, `ai`, or `deterministic` |

No arbitrary shell, file access, model, remote endpoint, or code-edit tools are exposed. MCP inputs are bound to one project and requirement file in the server environment; callers cannot choose other paths through tool arguments. MCP stdout is protocol-only and LangSmith tracing environment switches are false in the child.

## Checkpointing, events, and resume

LangGraph uses an in-memory checkpointer for graph execution. At successful graph termination, DNA atomically writes a compact local JSON checkpoint containing fingerprints, report data, inspection metadata, and typed events. `dna agent status --run-id` verifies the terminal checkpoint against current project and requirement fingerprints and oracle integrity. A process interruption does not currently have a durable in-flight graph checkpoint, operation journal, or safe recovery boundary. There is no `resume` CLI command; uncertain GUI operations are never replayed. This is a material acceptance gap.

Progress events are added by completed nodes and the runner consumes LangGraph's actual `values` stream. The current CLI displays final state, not a live dashboard stream. No progress percentages or model reasoning traces are emitted.

## CLI

```powershell
python -m dna agent doctor
python -m dna agent run --project <path> --requirements <csv> [--module <name>] [--phase <id>] [--planner auto|ai|deterministic]
python -m dna agent status --run-id <agent_run_id>
python -m dna mcp tools
python -m dna mcp test
```

Exploratory mode, active-run resume, cancellation controls, stage-specific policy tokens, multi-module dependency orchestration, context-retrieval cache integration, and client-side per-tool timeout reporting are not implemented. Existing module filtering and dependency scheduling remain in the requirement and test services.

## Security and limitations

The process is local and the model endpoint is still restricted to `127.0.0.1:11434`. MCP server input paths must be absolute and direct symlink inputs are rejected. The model does not call tools directly and cannot set final verdicts. Application source and expected values remain protected by the existing snapshots, oracle comparisons, and assertion engine.

The implementation does not provide OS sandbox isolation, defense against every Windows junction/reparse-point race, enterprise security controls, or proof that arbitrary compatible applications are safe to launch. Phase 2's supported harness remains Qt 5/qmake/Qt Widgets, not unrestricted Qt Quick applications. The failed-to-return MCP execution is unresolved and blocks complete Phase 5 acceptance.

## Verification observed

- LangGraph 1.3.2 and MCP 1.30.0 imported successfully.
- `dna agent doctor` reported local-only, arbitrary command disabled, approved tools, and terminal-only checkpoints.
- `dna mcp tools` discovered exactly the two listed tools.
- `dna mcp test` performed real stdio startup, initialization, discovery, and `inspect_application`; greeting fixture was classified as Qt Widgets.
- Sixteen focused orchestration/MCP tests passed (LangGraph compile and stream; deterministic-first route; checkpoint creation and stale-input rejection; failure finalization; path-bound authorization; CLI readiness; and real MCP subprocess tests).
- A standalone real Qt requirement run on `qt_temperature_app` passed 1/1 functional test with source and oracle integrity verified. This validates the existing engine, not the unfinished graph-to-MCP batch path.
- `dna model test` returned valid JSON from the configured Qwen model; `dna model status` confirmed the model loaded locally. A graph-run attempt on natural-language requirements also produced a planning artifact with one actual local inference call before it stalled at the MCP child toolchain probe. It was stopped and not retried.
- After Phase 5 changes, the configured default suite passed 129 tests (14 real Qt tests deselected by configured defaults). The separately executed real Qt suite passed all 14 cases in 311 seconds. Thus all 143 collected tests passed across those invocations. An all-tests coverage run passed 139 cases at 84.86%; after focused coverage runs for the new orchestration/MCP cases, aggregate coverage reported 85%. Static checks and the package consistency check passed.

### Phase 6 readiness

Not ready. First resolve and test the graph-to-MCP batch execution wait, add a durable operation lifecycle journal and tested safe restart recovery, complete cancellation/error accounting, then run the full Phase 1–4 regression and multiple real end-to-end Qt applications through the graph.
