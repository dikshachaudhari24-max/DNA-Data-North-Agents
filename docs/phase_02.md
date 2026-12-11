# Phase 2: Generic Qt Runtime Testing

## Architecture

DNA's normal test path consumes a manually authored, validated JSON Test IR. It does not select a calculator or two-button suite. Those apps and their native C++ suites are retained only under `tests/fixtures` to validate DNA itself. The default native suite registry is empty.

```mermaid
flowchart LR
  CLI --> Profile[Application profile]
  CLI --> Plan[Validated JSON Test IR]
  Plan --> Closure[Module/dependency selection]
  Profile --> Workspace[Isolated generated workspace]
  Plan --> Workspace
  Workspace --> Factory[Profile-based app factory]
  Workspace --> Harness[Shared native Qt runtime harness]
  Harness --> Registry[Runtime action registry]
  Registry --> Resolver[QObject widget resolver]
  Resolver --> App[Compiled application classes]
  Harness --> QtTest[Qt Test data rows]
  QtTest --> Evidence[XML + runtime observations]
  Evidence --> Oracle[Independent fixed assertions]
  Oracle --> Integrity[Source and plan verification]
  Integrity --> Reports[JSON and console report]
```

The Python engine validates the plan, profiles the project, creates a plan-scoped scratch descriptor under the workspace root, and starts a separate run workspace. It generates only an application factory from the profile entry class/header. A reusable C++ runtime harness is copied into the application snapshot, reads the protected JSON plan through `DNA_PLAN_PATH`, resolves each widget at runtime, dispatches its action registry, and runs each scenario as a Qt Test data row. All rows use one built executable per plan run. Qt XML data tags preserve test IDs, so the result validator can reconcile each scenario independently.

The registry and runtime interpreter are generic. No app ID, source name, widget name, expected result, or business rule is embedded in `src/dna`. Profiles supply entry-point information and manually supplied plan JSON supplies widget selectors, actions, dependencies, and oracle values. The Qt runtime evaluates every required assertion in a scenario and includes assertion-keyed observations in XML evidence.

## Runtime action registry

Currently registered actions are `click`, `double_click`, `set_text`, `clear`, `key_press`, `check`, `uncheck`, `select`, `read_text`, `read_property`, `read_value`, `is_visible`, `is_enabled`, `table_cell`, and `wait_for`. Widget selectors require a unique runtime `object_name`; optional `widget_type` is checked through Qt's meta-object system. Table cell reads are limited to `QTableWidget`. Unsupported action names, selector ambiguity, missing targets, unavailable properties, or invalid values fail the scenario.

Assertions are separate from action dispatch and compare runtime observations to fixed JSON expected values. Supported operators are equality, inequality, truth, containment, numeric ordering, range, and numeric tolerance for equality. The C++ harness emits Qt Test XML and assertion-keyed observation messages; DNA maps each data tag to the plan's stable test ID, evaluates missing evidence as INCONCLUSIVE, and checks source and plan fingerprints before finalizing.

Module selection computes the requested module plus prerequisite closure. Qt Test executes rows in plan dependency order; a failed prerequisite marks its dependent row BLOCKED. The source application and the oracle plan are not edited. Generated profile/factory files and the copied plan live in run-scoped workspaces, and temporary plan descriptors are removed after each run.

## CLI

```powershell
python -m dna profile --project <project>
python -m dna capabilities
python -m dna adapters list
python -m dna plan validate --file <plan.json>
python -m dna test --project <project> --plan <plan.json> [--module authentication]
python -m dna report --run-id <run-id>
```

`dna test --suite <id>` remains as an optional compatibility interface for manually trusted native Qt Test extensions. DNA ships no default suite registry. Validation-only native suites are stored in `tests/fixtures/native_suites`; the two-button and calculator app fixtures and all Test IR fixtures are likewise under `tests/fixtures`.

## Validation and current limits

A new programmatic-widget temperature converter was added as an unseen validation app. It has no Designer `.ui` file; the generic inspector recognizes its qmake Qt Widgets declarations. Its JSON plan entered `32`, clicked Convert, and passed the independent expected output `0.0 °C`. A separate action-catalog app exercises all registered action types, including cleanup, numeric range assertions, and multiple data rows, through the shared runtime harness.

The verified adapter targets Windows Qt 5 Widgets, qmake, and MinGW. The application entry class must have a default constructor and a profile must identify its inspected header. Runtime GUI access is required. The plan is trusted manual input in this phase; no LLM or natural-language generation is involved. Qt 6, QML/Qt Quick, CMake, external SDK/library linkage, arbitrary qmake evaluation, hardware interfaces, and black-box testing of a released binary are unsupported. The harness rebuilds against each application's selected sources to avoid using stale app-linked binaries; a cross-run compiled-object cache is not implemented.

The harness currently handles one final assertion per scenario. Runtime selectors use object names and optional Qt class checks only; table support is `QTableWidget`. Actions remain a bounded allowlist. The local process/workspace model detects source changes but is not an operating-system sandbox.

The shared native `.cpp`/`.h` assets are declared as package data. A wheel smoke-build could not be completed in this environment because its virtualenv lacks the declared setuptools build backend; editable-source execution and real Qt builds passed, but wheel contents remain unverified.

## Verification record

The runtime harness was exercised with the existing two-button, calculator, login, form, and multi-window fixtures, plus the previously unseen temperature converter fixture. The defective, missing-widget, and compilation-error fixtures verify deterministic failure and build handling. The protected `D:\QTAutoTest` application was also checked in a copied workspace; its independent baseline reported no added, deleted, or changed files before and after execution.

The full regression run passed all 92 tests, including 12 real Qt end-to-end cases, at 85.32% coverage. After adding the runtime action catalog range row and explicit initialization-profile rejection check, the updated real Qt action case and all 78 unit tests passed; appended coverage reached 85.42%, above the 85% gate. Ruff lint/format, mypy, pip check, `dna doctor`, capabilities/adapters, plan/profile CLI, and empty default suite listing passed. The protected `D:\QTAutoTest` native two-button fixture run also passed 2/2; pre/post integrity verification reported zero changed files.
## End-to-end outcomes

The 12 real Qt end-to-end cases account for 22 functional plan/suite scenarios:

| Fixture / path | Result |
| --- | --- |
| Correct two-button | 2 PASS |
| Defective two-button | 1 PASS, 1 FAIL (expected `20`, observed `25`) |
| Compile-error two-button | 2 BLOCKED on build failure |
| Missing-widget two-button | 1 PASS, 1 FAIL on missing target |
| Calculator native fixture | 3 PASS |
| Calculator Test IR module plan | 2 PASS |
| Altered-oracle dependency plan | 1 FAIL, 1 BLOCKED |
| Login Test IR | 2 PASS |
| Form Test IR | 1 PASS |
| Multi-window Test IR | 1 PASS |
| Previously unseen temperature converter | 1 PASS (`32°F` -> `0.0 °C`) |
| Runtime action catalog | 2 PASS (including numeric range assertion) |

Aggregate: 16 PASS, 3 FAIL, 3 BLOCKED. These outcomes include expected negative fixtures; the pytest end-to-end tests themselves all passed. The separate protected `D:\QTAutoTest` compatibility run passed 2/2, and its pre/post integrity baseline showed no changes.
