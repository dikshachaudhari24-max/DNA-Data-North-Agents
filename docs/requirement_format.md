# Requirement CSV format

> For chat and desktop document formats (CSV, PDF, XLSX, DOCX, TXT and Markdown) use the [dashboard guide](dashboard.md) and [Qt Creator installer](qtcreator.md). The older CLI, build and Test IR details below describe development workflows. Desktop runs never stage sources or invoke a build.


Phase 3 accepts a local UTF-8 or UTF-8-with-BOM CSV and keeps an exact byte snapshot and SHA-256 fingerprint per run. The original file is never edited. CSV quoting, embedded commas, Unicode, Windows newlines, and multiline fields use Python's standard CSV reader. Input is limited to 5 MB by default.

## Canonical columns

`requirement_id` is required. Other fields are optional: `description`, `phase`, `module`, `group`, `priority` (`low`, `medium`, `high`, `critical`), `preconditions` (semicolon separated), `dependencies` (semicolon separated requirement IDs), `expected`, `expected_type` (`string`, `integer`, `number`, `boolean`, or `json`), `action`, `target`, `value`, `property`, `operator`, `tolerance`, `parameters` (JSON object), `timeout_seconds`, `instructions` (JSON array of action objects), `assertions` (JSON array of assertion objects), and `test_cases` (JSON array of named objects each containing its own instructions and assertions). `test_cases` lets one requirement map to multiple functional test scenarios.

Aliases are explicit: `req_id` and `id` map to `requirement_id`; `expected_output` and `expected_behavior` map to `expected`; `feature` maps to `module`; `test_phase` maps to `phase`; `requirement_group` maps to `group`; `steps` and `action_steps` map to `instructions`; `assertions_json` maps to `assertions`. Other header names require `--mapping` with a JSON object from source header to canonical field, for example `{"ticket":"requirement_id","summary":"description","oracle":"expected"}`. Unknown columns are preserved in the raw row but have no execution meaning. Conflicting aliases are diagnosed.

An explicit simple row can specify `action,target,value,property,operator,expected`. A structured multi-step row uses JSON, e.g.

```csv
requirement_id,description,instructions,assertions
REQ7,"Convert the supplied value","[{""action"":""set_text"",""target"":""sourceField"",""value"":""12""},{""action"":""click"",""target"":""convertButton""}]","[{""target"":""resultLabel"",""property"":""text"",""operator"":""equals"",""expected"":""known independent result""}]"
```

Action identifiers, parameters, selectors, comparison operators, values, and tolerances are validated against Phase 2 Test IR. The currently executable path requires an explicit target object name and at least one independent assertion. Exact names found statically are mapped; explicit names absent from a `.ui` file are left to Phase 2 runtime lookup for dynamically created controls. A unique displayed-text match can resolve to an object name. Ambiguous displayed text is unresolved. No selectors or expected behavior are inferred from prose.

Requirements with only a description and/or expected behavior are retained as `UNRESOLVED` for deterministic execution. Unknown structured action or comparison identifiers are retained as `UNSUPPORTED`. The basic classifier tags structured operations such as UI interaction, input validation, output/state verification, numeric comparison, and data observation; these tags do not infer business behavior. Description text is data only; it is never treated as a shell command or native code. `instructions` and `assertions` are JSON data, not executable scripts.
