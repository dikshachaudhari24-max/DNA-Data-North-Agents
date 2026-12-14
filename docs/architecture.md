# DNA architecture

The [dashboard](dashboard.md) and Qt Creator action use the [five-node desktop workflow](orchestration.md). The project stays in place. The library stores references and summaries. The independent CSV supplies expectations, while the optional local model proposes steps before approval.

## Historical Test IR architecture

The following design describes the earlier development harness. Application snapshots and generated-suite execution are disabled in the product. Sample suites remain validation fixtures.

## Components

```mermaid
flowchart LR
  CLI --> Engine[TestingEngine]
  Engine --> Profile[Application profiler]
  Engine --> Plan[Test IR validator and oracle]
  Engine --> Qt[Qt Test adapter]
  Qt --> Snapshot[Source snapshot]
  Qt --> Factory[Generated profile factory]
  Qt --> Runtime[Shared runtime harness + action registry]
  Runtime --> Resolver[QObject discovery]
  Runtime --> PlanJSON[Runtime JSON instructions]
  Runtime --> XML[Qt Test data-row XML]
  XML --> Validator[Observation/assertion validator]
  Validator --> Reporter[JSON and console reports]
  Engine --> Integrity[Project and plan fingerprint checks]
```

Phase 4 adds a deterministic-first planning branch. When a structured CSV requirement
already maps to Test IR, the existing planner runs without model inference. Selected
prose requirements may be sent through the bounded Model Gateway to the exact local
Qwen model; output is schema-checked, selector/action checked, and compiled into the
same Test IR only when every protected assertion is preserved. Ollama access is pinned
to loopback, and the provider has no shell, filesystem, or action tools.

```mermaid
flowchart TD
  Requirements --> Router{Deterministic plan complete?}
  Router -->|Yes| IR[Existing Test IR]
  Router -->|No| Context[Selective local context]
  Context --> Gateway[Model Gateway]
  Gateway --> Ollama[Ollama on loopback / Qwen 3.5 4B]
  Ollama --> Candidate[Candidate JSON]
  Candidate --> Validator[Schema + semantic/security validation]
  Validator -->|Valid| Protected[Immutable assertion/oracle check]
  Validator -->|Invalid| Retry[One bounded correction]
  Retry --> Candidate
  Protected --> IR
  IR --> Engine
  Engine --> Assertions[Deterministic assertion engine]
  Assertions --> Reports
```

The Python layer validates Test IR schema/version, selectors, allowed actions, assertion types, module dependencies, and oracle provenance. Application details enter through a profile (entry class/header and optional modules/dependencies). The factory file generated in the isolated workspace contains only that class binding. The generic C++ harness reads `DNA_PLAN_PATH` at runtime, builds Qt Test data rows from the plan, resolves widgets with `QObject::findChildren`, dispatches through its action registry, emits observations, and applies supported fixed assertions. Phase 3 adds a deterministic CSV requirement service that builds the same Test IR and invokes `TestingEngine`; it does not create another runtime or assertion implementation.

The action implementation is reusable across compatible applications. Adding a supported Qt Widgets app requires a profile and structured plan, not edits to the DNA core or a hand-written C++ test suite. The engine snapshots source into a unique workspace, prepares qmake from a constrained safe subset, compiles the application classes and common runtime, executes a single binary for the plan's rows, parses XML by data tag, validates outcomes, and rechecks the original source and oracle fingerprints.

## Phase 5 orchestration

The supported agent workflow uses LangGraph to sequence preflight, MCP inspection, deterministic-first routing, one requirement batch, and report finalization. A local stdio MCP server exposes only project inspection and the existing requirement service. Run-bound environment context restricts those tools to the paths explicitly selected by the user. The graph reuses Phase 1–4 planning, build, Qt execution, assertion, and reporting services.

```mermaid
flowchart TD
  CLI --> Graph[Typed LangGraph state]
  Graph --> Preflight --> Inspect[MCP inspect_application]
  Inspect --> Route{Structured Test IR?}
  Route -->|Yes| Deterministic[Existing deterministic planner]
  Route -->|No| LocalAI[Existing bounded local Qwen planner]
  Deterministic --> Batch[MCP execute_requirement_batch]
  LocalAI --> Batch
  Batch --> Engine[Existing generic Qt Test engine]
  Engine --> Oracle[Protected oracle and evidence validation]
  Oracle --> Report[Requirement report and terminal checkpoint]
```

The current graph/MCP integration has a known Windows child-process wait issue: a real local MCP handshake and inspection succeeded, and planning completed, but the end-to-end batch stalled when its server child launched a toolchain subprocess. The Qt build did not begin. Active graph state is not durable across process restart. Consult [phase_05.md](phase_05.md) for actual verification and blockers.

## Boundaries

This adapter is for compatible Qt 5 Widgets/qmake/MinGW projects. It does not run a released production executable as a black box, and it does not support Qt Quick/QML, Qt 6, CMake, arbitrary qmake evaluation, external SDK libraries, or hardware integrations. Profiles currently require a default-constructible entry class. Test plans currently allow one final assertion per scenario and the bounded action/selector set documented in [phase_02.md](phase_02.md). The child process is not OS-sandboxed.

An optional compatibility command accepts manually trusted native suites. DNA's shipped application-specific C++ suites live only in test fixtures and are absent from the default registry. The Phase 3 CSV producer is documented in [phase_03.md](phase_03.md). Phase 4 implements only the local Ollama provider. LangGraph and MCP are integrated for the supported Phase 5 flow, with an unresolved end-to-end batch execution issue. See [phase_04.md](phase_04.md), [phase_05.md](phase_05.md), and [local_security_policy.md](local_security_policy.md).
