# DNA architecture

DNA's default execution path is a validated application-independent JSON Test IR and a reusable native Qt runtime harness. The two-button and calculator C++ suites are validation fixtures in `tests/fixtures/native_suites`; the default suite registry is empty.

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

The Python layer validates Test IR schema/version, selectors, allowed actions, assertion types, module dependencies, and oracle provenance. Application details enter through a profile (entry class/header and optional modules/dependencies). The factory file generated in the isolated workspace contains only that class binding. The generic C++ harness reads `DNA_PLAN_PATH` at runtime, builds Qt Test data rows from the plan, resolves widgets with `QObject::findChildren`, dispatches through its action registry, emits observations, and applies supported fixed assertions. Phase 3 adds a deterministic CSV requirement service that builds the same Test IR and invokes `TestingEngine`; it does not create another runtime or assertion implementation.

The action implementation is reusable across compatible applications. Adding a supported Qt Widgets app requires a profile and structured plan, not edits to the DNA core or a hand-written C++ test suite. The engine snapshots source into a unique workspace, prepares qmake from a constrained safe subset, compiles the application classes and common runtime, executes a single binary for the plan's rows, parses XML by data tag, validates outcomes, and rechecks the original source and oracle fingerprints.

## Boundaries

This adapter is for compatible Qt 5 Widgets/qmake/MinGW projects. It does not run a released production executable as a black box, and it does not support Qt Quick/QML, Qt 6, CMake, arbitrary qmake evaluation, external SDK libraries, or hardware integrations. Profiles currently require a default-constructible entry class. Test plans currently allow one final assertion per scenario and the bounded action/selector set documented in [phase_02.md](phase_02.md). The child process is not OS-sandboxed.

An optional compatibility command accepts manually trusted native suites. DNA's shipped application-specific C++ suites live only in test fixtures and are absent from the default registry. The Phase 3 CSV producer is documented in [phase_03.md](phase_03.md). Future interchangeable LLM, LangGraph, and MCP integrations can target the stable JSON Test IR without changing the runtime harness; those integrations are not implemented.
