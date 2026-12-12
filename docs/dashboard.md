# Local testing dashboard

Start DNA's browser dashboard with:

```powershell
python -m dna dashboard
```

It binds to `127.0.0.1:8765`; `--port` selects another local port and
`--no-browser` leaves browser launch to the user. The dashboard is a static
HTML/CSS/JavaScript UI served by Python's standard library. Its cyberpunk command
console follows the supplied `cyberpunk-dashboard-design.zip` reference: a fixed
collapsible sidebar, charcoal panels, orange action and status accents, compact
monospace telemetry, event stream, and restrained status animation. The ZIP
contains no dashboard imagery intended for reuse; its example agent and mission
numbers are static mock data and are not carried into DNA. Its typed API reuses
`TestingRequest`, `create_testing_run`, `execute_testing_run`,
`get_run_status`, `get_run_events`, `get_requirement_results`, and
`get_report_data` from the existing service. Live graph events are appended to
the existing run journal as the LangGraph stream reports them.

The application folder and requirements CSV are selected locally through the
native file dialogs. A user must explicitly confirm trust in the selected
application before DNA can build and execute it. The prompt can guide scope;
the requirements CSV remains the expected-value oracle. Complete structured
CSV instructions use the existing deterministic-first route. The dashboard
does not expose arbitrary commands, remote MCP, source edits, or oracle edits.

Run status shows event-based stage progress, elapsed time, result counts, and
model timing when the service reports it. Before a run, count cards remain blank
and the dashboard presents explicit setup and empty states. Requirement details
show expected and observed values, the service verdict, diagnostics, and
downloadable Qt Test XML evidence when available. The PDF export is generated
from the completed service record and labels unresolved verdicts separately
from PASS. `UNKNOWN_OUTCOME` is called out and is never retried.

## Support limits

The dashboard does not broaden the execution adapters. Verified native testing
is limited to the documented Windows Qt 5 Widgets, qmake, and MinGW subset.
Qt Quick/QML, CMake, MSVC, imported qmake `.pri` projects, runtime-only widget
discovery, and multi-module execution in one service request remain unsupported.
The browser server is a local UI/API, not an OS sandbox. A trusted application
runs with DNA's user privileges. Unknown native outcomes remain non-PASS and
are never automatically replayed.

## Verification

The dashboard unit/API tests passed (**5 passed**), and the dashboard-to-Qt
end-to-end test passed
against `tests/fixtures/qt_temperature_app` and its temperature requirements
CSV. The latest fixture run took **34.44 seconds** end to end, required **zero
model calls**, reported one passing requirement, and successfully downloaded
both the PDF report and Qt Test XML evidence. Source and oracle integrity were
verified by the reused backend report. For a fresh environment, model inference
time is shown only when the service reports it; fully structured requirements
do not need an LLM call. Browser UI inspection was unavailable in this run
because the computer-use browser host could not be reached; the dashboard's
served page and endpoints, fixture execution, PDF, and evidence were verified by
the integration test. The Task 4 descendant-process test now retains a handle
to the original child before timeout, avoiding a PID-reuse race in the previous
post-cleanup assertion. It passed 10 consecutive runs. The latest default
regression passed **172 tests**, with **15 `real_qt` tests deselected**.

The Task 6 workspace check found the user project at `D:\QTAutoTest` and
confirmed it is a supported Qt Widgets/qmake project. No matching requirements
CSV was present in the repository, project folder, or DNA workspaces, so no
Task 6 dashboard run or local-model inference against that project is claimed.
The configured local Qwen model is installed and the Ollama endpoint is
available; it was not loaded during the status check.

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp .tmp\d5full
.\.venv\Scripts\python.exe -m pytest tests/integration/test_dashboard_real_qt.py -m real_qt -s -q --basetemp .tmp\d5qt
```
