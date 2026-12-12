# Phase 6B Task 04: LangGraph to MCP execution hang

## Result

**Status: COMPLETE.** The hang was reproduced on the Git probe path and the
owned-process cleanup fix passed a controlled descendant-process regression.
The complete fixture run now reaches Qt Test and persists a verified result.

## Root cause and evidence

The earliest stalled stage was `TestingEngine._toolchain()`'s Git version
probe, after MCP initialization, tool discovery, inspection, and batch dispatch.
On Windows, the Git command launcher returned while a Git backend process still
held the redirected stdout/stderr pipe handles. `CommandRunner` waited for EOF
from reader threads after waiting only for the launcher. The wrapper was gone,
but its descendant kept the pipes open, so the reader join could outlive the
command timeout. The integrated trace showed the orphaned Git backend and the
run resumed only after that process was stopped. This rules out an MCP handshake
or stdio framing stall.

The Windows runner now creates a kill-on-close Job Object, starts the command
suspended, assigns it to the job, and resumes it only after assignment. Job
creation or assignment failure fails closed. Successful calls wait for bounded
pipe EOF and zero active job processes; timeouts terminate the owned job tree,
wait a bounded interval for the tree and direct child, and cancel remaining
synchronous pipe reads without blocking on stream close. Timeout diagnostics
record whether the direct process, owned process tree, and pipe readers exited.
`stdin` is `DEVNULL`, arguments remain list-based, and no shell is used.

## Lifecycle and accounting changes

- Configurable bounds cover MCP startup, initialization, tool discovery, tool
  calls, cleanup, and the total agent run. Each stage is capped by the remaining
  overall run deadline.
- MCP events include stage start/completion/failure/timeout/cancellation,
  approved tool discovery and call outcomes, cleanup, toolchain/Git probe,
  build, Qt Test, result parsing, and final graph status. Native events use a
  bounded `DNA_EVENT` channel on stderr; stdout remains reserved for MCP.
- Inspection failures terminate as graph errors and do not enter batch
  execution. An unreconciled batch becomes `UNKNOWN_OUTCOME`, contains no
  requirement PASS rows, and is not replayed. The request journal only marks a
  batch complete after a reconciled result; interruption after start is recorded
  as unknown.
- Source, CSV, tool allowlist, local-only policy, and protected oracle checks
  remain enabled.

## Verification

Commands run from `D:\DNA`:

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp .tmp\dna04-full
.\.venv\Scripts\python.exe -m ruff check src/dna/execution/command_runner.py src/dna/mcp_server/client.py src/dna/mcp_server/__main__.py src/dna/orchestration/events.py src/dna/orchestration/graph.py src/dna/orchestration/state.py src/dna/environment/detector.py src/dna/testing/engine.py src/dna/requirements/service.py src/dna/services/testing.py tests/unit/test_mcp_contracts.py tests/unit/test_orchestration.py tests/unit/test_foundation.py tests/unit/test_phase6_backend.py
.\.venv\Scripts\python.exe -m mypy src/dna
.\.venv\Scripts\python.exe -m dna doctor --toolchain-smoke-test
.\.venv\Scripts\python.exe -m dna agent run --project tests\fixtures\qt_temperature_app --requirements tests\fixtures\requirements\temperature_requirements.csv --planner deterministic
```

The descendant cleanup regression now keeps an OS process handle to the exact
child before the timeout, using a short readiness handshake. It waits on that
stable handle after Job Object cleanup and still asserts `process_tree_exited`,
so the check cannot accidentally observe a different process if Windows reuses
the child's PID. The timeout remains under five seconds and both Job Object
accounting and the child's signaled process handle must confirm exit.

```powershell
for ($i = 0; $i -lt 10; $i++) { .\.venv\Scripts\python.exe -m pytest tests/unit/test_foundation.py::test_command_runner_timeout_terminates_owned_descendant_tree -q --basetemp ".tmp\t6repeat$i"; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }
..venv\Scripts\python.exe -m pytest -q --basetemp .tmp\t6full
```

The process-tree regression passed **10/10 consecutive runs**. The full default
suite passed **172 tests**, with **15 opt-in `real_qt` tests deselected**. The
focused foundation/dashboard command passed 19 tests with one real-Qt case
deselected. The separately marked native dashboard fixture run remains covered
by the Task 5 dashboard guide.

The full default suite passed **167 tests** with **14 `real_qt` tests deselected
by the repository's pytest configuration**. The separate toolchain smoke test
passed compilation and runtime. Real MCP stdio handshake/tool-discovery tests
passed. The real graph-to-MCP fixture run completed as `COMPLETED`: Git exited
0 in 109 ms, qmake and MinGW validation passed, build completed, Qt Test passed
1/1, result parsing completed, and the checkpoint recorded source and oracle
integrity as verified. No mocked result is counted as a native pass.

Ruff passed and mypy reported no issues in 97 source files.

## Remaining limits

Active graph recovery is not supported; terminal checkpoint verification is
read-only. The server's native execution still runs in a worker thread, but
native commands have bounded execution and owned process-tree cleanup. The
14 separately marked `real_qt` suite cases were not run as part of the default
regression command; the real Qt smoke and full fixture path above were run.
