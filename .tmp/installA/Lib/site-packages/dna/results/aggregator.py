from collections import Counter

from dna.testing.models import TestResult, TestStatus, TestSummary


def aggregate(results: tuple[TestResult, ...]) -> TestSummary:
    counts = Counter(result.status for result in results)
    passed = counts[TestStatus.PASS]
    failed = counts[TestStatus.FAIL]
    completed_assertions = passed + failed
    return TestSummary(
        planned=len(results),
        attempted=len(results) - counts[TestStatus.NOT_RUN] - counts[TestStatus.BLOCKED],
        executed=(
            completed_assertions
            + counts[TestStatus.ERROR]
            + counts[TestStatus.SKIPPED]
            + counts[TestStatus.INCONCLUSIVE]
        ),
        passed=passed,
        failed=failed,
        errors=counts[TestStatus.ERROR],
        blocked=counts[TestStatus.BLOCKED],
        skipped=counts[TestStatus.SKIPPED],
        not_run=counts[TestStatus.NOT_RUN],
        inconclusive=counts[TestStatus.INCONCLUSIVE],
        pass_rate=passed / completed_assertions if completed_assertions else None,
    )
