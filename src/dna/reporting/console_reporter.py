from dna.testing.models import TestRun


def render_console(run: TestRun) -> str:
    lines = [
        f"Run {run.run_id}: {run.run_status.value}",
        f"Project: {run.project}",
        f"Suite: {run.suite_id} {run.suite_version}",
        f"Build: {run.build.status.value} "
        f"({run.build.diagnostic_classification or run.build.stage})",
        "Tests: "
        f"{run.summary.passed} passed, {run.summary.failed} failed, "
        f"{run.summary.errors} errors, {run.summary.blocked} blocked, "
        f"{run.summary.skipped} skipped, {run.summary.not_run} not run "
        f"{run.summary.inconclusive} inconclusive "
        f"/ {run.summary.planned} planned",
    ]
    for result in run.results:
        lines.append(f"  {result.test_id} {result.status.value}: {result.name}")
        if result.failure_message:
            lines.append(f"    {result.failure_message}")
        if result.expected is not None or result.actual is not None:
            lines.append(f"    expected={result.expected!r}, actual={result.actual!r}")
    if run.diagnostics:
        lines.append("Diagnostics:")
        lines.extend(f"  - {detail}" for detail in run.diagnostics)
    lines.append(f"Report: {run.artifacts.get('report_json', 'not written')}")
    return "\n".join(lines)
