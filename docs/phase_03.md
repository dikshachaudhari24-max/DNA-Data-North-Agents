# Phase 3: Dynamic requirements and structured planning

Phase 3 adds a local deterministic bridge from manually supplied requirements to the generic Phase 2 Qt Test IR. It does not add LLM interpretation, LangGraph, MCP, cloud APIs, or application-specific planners.

```mermaid
flowchart TD
  CSV[User CSV] --> Ingest[Bounded CSV ingestion]
  Ingest --> Validate[Normalize and validate]
  App[Selected Qt project] --> Context[Profile and UI context]
  Validate --> Plan[Structured requirement planner]
  Context --> Plan
  Catalog[Phase 2 action capabilities] --> Plan
  Plan --> Oracle[Protected assertion contract]
  Oracle --> IR[Existing Test IR validation]
  IR --> Engine[Phase 2 TestingEngine]
  Engine --> Evidence[Qt XML and observations]
  Evidence --> Trace[Requirement traceability and report]
```

## Verification results

The audited Phase 2 baseline recorded 92 passing tests and 85.42% coverage after its final action-catalog regression. The final Phase 3 run executed **118 tests: 118 passed, 0 failed, 0 skipped**, including **14 real Qt end-to-end cases**, with **87.33% project coverage** (above the 85% gate). The portable default run separately deselects the 14 `real_qt` cases by the repository marker policy.

The real requirement-driven run used the programmatic Qt temperature converter fixture through the generic CSV loader, planner, protected-oracle check, and Phase 2 engine. `REQ_TEMP_001` generated one scenario with two required assertions and passed both; the report retained both actual observations. A second CSV with expected output `0.5 °C` while the app returned `0.0 °C` produced a genuine requirement-level `FAIL`. The source project, CSV snapshot, and oracle reported verified integrity, and XML evidence and report paths were present. The requirement snapshot was byte-compared with the source CSV.

Final checks passed with the existing environment: `pip check`, Ruff check and format check, mypy over `src/dna`, `dna doctor`, and `dna adapters list`. Python 3.12.14, Qt 5.15.2, qmake, g++ 8.1.0, and MinGW make 4.2.1 were detected. Qt 6/CMake are not installed or supported by the current adapter.

## Services and CLI

Reusable service operations are in `dna.requirements.loader` (`load_requirements`), `dna.planning.planner` (`build_test_plan`), and `dna.requirements.service` (`generate_plan`, `execute_requirements`). The deterministic planner accepts explicit action and assertion JSON, resolves selectors against static Qt Designer inventories, and defers explicit unmatched object names to the Phase 2 runtime resolver. It creates the existing version 1.0 `TestPlan`; the Phase 2 engine remains the only execution path. One Qt executable can run all compatible scenarios in the plan.

```powershell
python -m dna requirements validate --file requirements.csv
python -m dna requirements inspect --file requirements.csv --mapping columns.json
python -m dna plan generate --project path\to\qt-project --requirements requirements.csv --phase 2 --module reporting
python -m dna test --project path\to\qt-project --requirements requirements.csv
python -m dna test --project path\to\qt-project --requirements requirements.csv --phase 2
python -m dna test --project path\to\qt-project --requirements requirements.csv --module reporting
```

`plan generate` outputs its run workspace and candidate Test IR. Requirement-driven `test` executes the generated plan through Phase 2 and writes `reports/requirement_report.json`, a protected input snapshot, normalized rows, application context, plan, and protected oracle under the run workspace. The report maps each requirement to its generated test, result, actual observation, and evidence. Scoped-out rows remain visible and do not count as passed. Dependencies are resolved transitively; invalid references and cycles remain invalid. A prerequisite without an executable test leaves dependent work unresolved rather than silently dropping the edge.

The protected oracle comes from the source requirement assertions. Before execution, assertion identifiers, requirement IDs, targets, properties, operators, expected values, tolerance, and preconditions in the candidate plan must match the separate oracle contract. The Phase 2 engine fingerprints the test plan during execution. The requirement input is copied byte-for-byte and its source fingerprint is checked again after execution. Source integrity and plan/oracle integrity continue to be checked by Phase 2.

## Supported and deferred behavior

Executable actions and comparison types are those in the Phase 2 Test IR and native action harness. Phase 3 supports explicit single or multiple actions and multiple assertions, phase/module/ID/priority/group filtering, and explicit dependencies. The deterministic classifier recognizes UI interaction, input validation, output/state verification, numeric comparison, and data observation from explicit actions and assertion properties. Unknown structured actions/operators are classified unsupported; requirements with prose but no structured actions/assertions remain unresolved. Phase 3 does not perform NLP or guess business logic. The report distinguishes functional `PASS`, `FAIL`, `BLOCKED`, `ERROR`, `NOT_RUN`, `NOT_SELECTED`, and unresolved cases from test counts.

CSV-free exploratory planning is not implemented in this phase. The harness can perform startup and action observations, but without independent assertions the output cannot be called functional verification. A dedicated exploratory report mode is deferred.

## Verified scope and limitations

The application adapter remains limited to compatible Windows Qt 5 Widgets C++ projects using qmake and MinGW. Qt Quick/QML, Qt 6, CMake, released-binary black-box testing, custom initialization, arbitrary qmake logic, hardware/network integrations, and OS-level subprocess sandboxing are unsupported/unverified. Runtime-created widgets can be named explicitly and are resolved by the Phase 2 Qt object lookup after launch; no static runtime inventory of every state is produced. Dependency relationships are requirement-level scheduling constraints; they do not synthesize navigation or application state between different test cases.

The Phase 3 integration fixture is the temperature converter project. Its requirement CSV and expected result live only in `tests/fixtures/requirements`; no converter name, widget, or behavior is part of the planning implementation. Both a correct expected result and an incorrect expected result are exercised through the same CSV planner and Phase 2 runtime engine.

Future model planners can implement the stable planning contract and must return candidate Test IR that passes the same validation and protected-oracle comparison. No LLM provider, LangGraph, MCP, or Phase 4 code is included.
