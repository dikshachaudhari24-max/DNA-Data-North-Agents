"""Create the profile bootstrap and manifest for the shared runtime Qt harness."""

import re
from pathlib import Path

from dna.core.exceptions import ProjectInspectionError
from dna.project.profiler import ApplicationProfile
from dna.testing.models import TestCase, TestSuite
from dna.testing.test_ir import AssertionOperator, TestPlan


def generate_qt_test_source(plan: TestPlan, profile: ApplicationProfile) -> str:
    """Generate only a profile factory; every instruction remains in runtime JSON."""
    if not profile.entry_class or not profile.entry_header:
        raise ProjectInspectionError(
            "Test IR execution requires profile overrides entry_class and entry_header"
        )
    if profile.classification != "Qt Widgets":
        raise ProjectInspectionError(
            "Test IR native action harness currently supports Qt Widgets only"
        )
    if profile.initialization_requirements:
        raise ProjectInspectionError(
            "Custom application initialization is unsupported; entry classes must default-construct"
        )
    if (
        profile.entry_header not in profile.headers
        or not re.fullmatch(r"[A-Za-z0-9_./-]+", profile.entry_header)
        or ".." in Path(profile.entry_header).parts
    ):
        raise ProjectInspectionError(
            "Profile entry_header must name an inspected in-project header"
        )
    if not plan.tests:
        raise ProjectInspectionError("Test IR plan must contain at least one scenario")
    return "\n".join(
        (
            "#include <QWidget>",
            f'#include "{profile.entry_header}"',
            "QWidget *dnaCreateApplication()",
            "{",
            f"    return new {profile.entry_class}();",
            "}",
            "",
        )
    )


def plan_suite(plan: TestPlan, suite_id: str, source_name: str) -> TestSuite:
    """Map independent plan rows to Qt Test's data-driven runtime test slot."""
    cases = tuple(
        TestCase(
            test_id=item.test_id,
            name=item.name,
            function="executeScenario",
            description=item.requirement_id or item.name,
            expected=(
                None
                if item.assertions[0].operator in {AssertionOperator.TRUE, AssertionOperator.FALSE}
                else str(item.assertions[0].expected)
            ),
            data_row_id=item.test_id,
            requirement_id=item.requirement_id,
            module=item.module,
            depends_on=item.depends_on,
            target_object_name=item.assertions[0].target.object_name,
            target_property=item.assertions[0].property,
        )
        for item in plan.tests
    )
    return TestSuite(
        suite_id=suite_id,
        version=plan.version,
        adapter="qt_test",
        framework="QtWidgets",
        qt_major=5,
        test_source=source_name,
        test_cases=cases,
        execution_mode="test_ir_runtime",
    )
