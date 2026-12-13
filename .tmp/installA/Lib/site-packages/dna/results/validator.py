from collections import Counter

from dna.testing.models import ParsedQtRun, TestResult, TestStatus, TestSuite


def validate_results(
    suite: TestSuite,
    parsed: ParsedQtRun | None,
    evidence: str | None,
    *,
    execution_error: str | None = None,
) -> tuple[tuple[TestResult, ...], tuple[str, ...]]:
    diagnostics: list[str] = list(parsed.diagnostics if parsed else ())
    if parsed:
        diagnostics.extend(parsed.lifecycle_failures)
    results: list[TestResult] = []
    for case in suite.test_cases:
        matches = [
            item
            for item in (parsed.functions if parsed else ())
            if item.function == case.function
            and (case.data_row_id is None or item.data_row_id == case.data_row_id)
        ]
        status: TestStatus
        failure: str | None = None
        actual: str | None = None
        actual_observations: dict[str, str] = {}
        duration: float | None = None
        if len(matches) > 1:
            status = TestStatus.ERROR
            failure = "Duplicate Qt Test evidence for this manifest test"
        elif not matches:
            status = TestStatus.ERROR if execution_error or parsed else TestStatus.NOT_RUN
            failure = execution_error or "No Qt Test result was recorded for the planned function"
        else:
            match = matches[0]
            status = match.status
            failure = "; ".join(match.failures) or None
            actual = match.actual
            actual_observations = match.observations
            if actual is None and actual_observations:
                actual = next(iter(actual_observations.values()))
            duration = match.duration_seconds
            if status == TestStatus.SKIPPED and failure and "DNA_DEPENDENCY_BLOCKED:" in failure:
                status = TestStatus.BLOCKED
            if status == TestStatus.PASS and case.expected is not None and actual is None:
                status = TestStatus.INCONCLUSIVE
                failure = "Required runtime observation was missing"
        if status == TestStatus.FAIL:
            diagnostics.append(f"{case.test_id} failed: {failure or 'assertion failed'}")
        results.append(
            TestResult(
                test_id=case.test_id,
                name=case.name,
                function=case.function,
                status=status,
                module=case.module,
                expected=case.expected,
                actual=actual,
                actual_observations=actual_observations,
                failure_message=failure,
                duration_seconds=duration,
                evidence=evidence,
            )
        )
    counts = Counter(result.test_id for result in results)
    if len(results) != len(suite.test_cases) or any(count != 1 for count in counts.values()):
        raise ValueError("Result validation failed to account for every planned test exactly once")
    return tuple(results), tuple(diagnostics)
