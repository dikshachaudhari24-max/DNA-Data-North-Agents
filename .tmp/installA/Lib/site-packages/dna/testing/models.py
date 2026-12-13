from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TestStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"
    NOT_RUN = "NOT_RUN"
    INCONCLUSIVE = "INCONCLUSIVE"


class RunStatus(StrEnum):
    COMPLETED = "completed"
    FUNCTIONAL_FAILURES = "functional_failures"
    PREFLIGHT_FAILED = "preflight_failed"
    CONFIGURATION_FAILED = "configuration_failed"
    BUILD_FAILED = "build_failed"
    EXECUTION_FAILED = "execution_failed"
    INTEGRITY_VIOLATION = "integrity_violation"


class BuildStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"
    BLOCKED = "blocked"
    NOT_RUN = "not_run"


class TestCase(StrictModel):
    test_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    name: str
    function: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    description: str
    expected: str | None = None
    data_row_id: str | None = None
    requirement_id: str | None = None
    module: str = "default"
    depends_on: tuple[str, ...] = ()
    target_object_name: str | None = None
    target_property: str | None = None


class TestSuite(StrictModel):
    suite_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    version: str
    adapter: str
    framework: str
    qt_major: int = Field(ge=5)
    test_source: str
    test_cases: tuple[TestCase, ...] = Field(min_length=1)
    cxx_standard: int = Field(default=17, ge=11, le=20)
    timeout_seconds: float = Field(default=120, gt=0, le=3600)
    execution_mode: Literal["native_suite", "test_ir_runtime"] = "native_suite"

    @model_validator(mode="after")
    def validate_dependencies(self) -> "TestSuite":
        test_ids = {case.test_id for case in self.test_cases}
        if len(test_ids) != len(self.test_cases):
            raise ValueError("Suite contains duplicate test identifiers")
        graph = {case.test_id: case.depends_on for case in self.test_cases}
        if any(set(dependencies) - test_ids for dependencies in graph.values()):
            raise ValueError("Suite contains unknown test dependencies")
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(test_id: str) -> None:
            if test_id in visiting:
                raise ValueError("Suite test dependency cycle detected")
            if test_id in visited:
                return
            visiting.add(test_id)
            for dependency in graph[test_id]:
                visit(dependency)
            visiting.remove(test_id)
            visited.add(test_id)

        for test_id in graph:
            visit(test_id)
        return self


class LoadedSuite(StrictModel):
    manifest: TestSuite
    root: Path
    source_path: Path
    fingerprints: dict[str, str]


class TestResult(StrictModel):
    test_id: str
    name: str
    function: str
    status: TestStatus
    module: str = "default"
    expected: str | None = None
    actual: str | None = None
    actual_observations: dict[str, str] = Field(default_factory=dict)
    failure_message: str | None = None
    duration_seconds: float | None = None
    evidence: str | None = None
    diagnostics: tuple[str, ...] = ()


class BuildResult(StrictModel):
    status: BuildStatus
    stage: str
    commands: tuple[tuple[str, ...], ...] = ()
    working_directory: Path
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    executable: Path | None = None
    diagnostic_classification: str | None = None
    qmake_log: Path | None = None
    build_log: Path | None = None


class TestSummary(StrictModel):
    planned: int
    attempted: int
    executed: int
    passed: int
    failed: int
    errors: int
    blocked: int
    skipped: int
    not_run: int
    inconclusive: int = 0
    pass_rate: float | None


class TestRun(StrictModel):
    run_id: str
    project: Path
    suite_id: str
    suite_version: str
    run_status: RunStatus
    build: BuildResult
    results: tuple[TestResult, ...]
    summary: TestSummary
    toolchain: dict[str, str | None]
    source_fingerprints: dict[str, str]
    suite_fingerprints: dict[str, str]
    oracle_fingerprint: str | None = None
    oracle_integrity: str = "not_verified"
    pipeline_duration_seconds: float = 0.0
    selected_module: str | None = None
    module_summary: dict[str, TestSummary] = Field(default_factory=dict)
    workspace: Path
    source_integrity: str
    suite_integrity: str
    started_at: datetime
    completed_at: datetime
    execution_exit_code: int | None = None
    execution_duration_seconds: float | None = None
    execution_status: str = "not_run"
    diagnostics: tuple[str, ...] = ()
    artifacts: dict[str, str] = Field(default_factory=dict)
    limitations: tuple[str, ...] = ()


class ParsedFunction(StrictModel):
    function: str
    data_row_id: str | None = None
    status: TestStatus
    failures: tuple[str, ...] = ()
    expected: str | None = None
    actual: str | None = None
    observations: dict[str, str] = Field(default_factory=dict)
    duration_seconds: float | None = None
    lifecycle: bool = False


class ParsedQtRun(StrictModel):
    suite_name: str | None = None
    functions: tuple[ParsedFunction, ...]
    lifecycle_failures: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()
    completed: bool
