"""Deterministic error taxonomy; classification never infers semantic verdicts."""

from enum import StrEnum

from dna.testing.models import StrictModel, TestStatus


class ErrorKind(StrEnum):
    FUNCTIONAL_FAILURE = "FUNCTIONAL_FAILURE"
    ORIGINAL_APPLICATION_COMPILE = "ORIGINAL_APPLICATION_COMPILE_FAILURE"
    GENERATED_HARNESS_COMPILE = "GENERATED_HARNESS_COMPILE_FAILURE"
    GENERATED_BUILD_CONFIGURATION = "GENERATED_BUILD_CONFIGURATION_ERROR"
    MISSING_DEPENDENCY = "MISSING_DEPENDENCY"
    UNSUPPORTED_CAPABILITY = "UNSUPPORTED_CAPABILITY"
    HARDWARE_BLOCKED = "HARDWARE_PREREQUISITE_UNAVAILABLE"
    MODEL_ERROR = "MODEL_INFERENCE_ERROR"
    MCP_ERROR = "MCP_COMMUNICATION_ERROR"
    INVALID_PLAN = "INVALID_TEST_PLAN"
    TIMEOUT = "RUNTIME_TIMEOUT"
    APPLICATION_CRASH = "APPLICATION_CRASH"
    EVIDENCE_ERROR = "MISSING_OR_INVALID_EVIDENCE"
    SECURITY_VIOLATION = "SECURITY_VIOLATION"
    UNKNOWN = "UNKNOWN_ERROR"


class ErrorObservation(StrictModel):
    stage: str
    diagnostics: tuple[str, ...] = ()
    test_status: TestStatus | None = None
    build_stage: str | None = None
    target_kind: str | None = None
    exit_code: int | None = None
    evidence_present: bool = True
    explicit_kind: ErrorKind | None = None
    affected_artifact: str | None = None


class ClassifiedError(StrictModel):
    kind: ErrorKind
    retryable: bool
    repairable: bool
    summary: str
    diagnostics: tuple[str, ...]


def classify_error(observation: ErrorObservation) -> ClassifiedError:
    """Classify using explicit outcomes and bounded string markers only."""
    diagnostic = "\n".join(observation.diagnostics).lower()
    if observation.explicit_kind is not None:
        kind = observation.explicit_kind
    elif observation.test_status == TestStatus.FAIL:
        kind = ErrorKind.FUNCTIONAL_FAILURE
    elif any(
        word in diagnostic for word in ("integrity violation", "unauthorized", "path traversal")
    ):
        kind = ErrorKind.SECURITY_VIOLATION
    elif not observation.evidence_present:
        kind = ErrorKind.EVIDENCE_ERROR
    elif (
        "timeout" in diagnostic
        or observation.test_status == TestStatus.NOT_RUN
        and "timeout" in observation.stage
    ):
        kind = ErrorKind.TIMEOUT
    elif observation.exit_code not in (None, 0) and "crash" in diagnostic:
        kind = ErrorKind.APPLICATION_CRASH
    elif observation.target_kind == "generated_harness" and observation.build_stage == "compile":
        kind = ErrorKind.GENERATED_HARNESS_COMPILE
    elif observation.target_kind == "application" and observation.build_stage == "compile":
        kind = ErrorKind.ORIGINAL_APPLICATION_COMPILE
    elif observation.build_stage == "qmake":
        kind = ErrorKind.GENERATED_BUILD_CONFIGURATION
    elif "missing" in diagnostic and any(
        token in diagnostic for token in ("tool", "library", "dependency")
    ):
        kind = ErrorKind.MISSING_DEPENDENCY
    elif "unsupported" in diagnostic:
        kind = ErrorKind.UNSUPPORTED_CAPABILITY
    elif "mcp" in observation.stage.lower() or "mcp" in diagnostic:
        kind = ErrorKind.MCP_ERROR
    elif any(token in diagnostic for token in ("ollama", "model inference", "qwen")):
        kind = ErrorKind.MODEL_ERROR
    elif "plan" in observation.stage.lower() and diagnostic:
        kind = ErrorKind.INVALID_PLAN
    else:
        kind = ErrorKind.UNKNOWN
    retryable = kind in {ErrorKind.MCP_ERROR, ErrorKind.MODEL_ERROR, ErrorKind.TIMEOUT}
    repairable = kind in {
        ErrorKind.INVALID_PLAN,
        ErrorKind.GENERATED_HARNESS_COMPILE,
        ErrorKind.GENERATED_BUILD_CONFIGURATION,
    }
    if kind == ErrorKind.FUNCTIONAL_FAILURE:
        retryable = repairable = False
    if kind == ErrorKind.SECURITY_VIOLATION:
        retryable = repairable = False
    return ClassifiedError(
        kind=kind,
        retryable=retryable,
        repairable=repairable,
        summary=kind.value.replace("_", " ").lower(),
        diagnostics=observation.diagnostics,
    )
