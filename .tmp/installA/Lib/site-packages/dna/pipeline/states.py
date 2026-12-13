from enum import StrEnum


class PipelineState(StrEnum):
    CREATED = "CREATED"
    PREFLIGHT = "PREFLIGHT"
    PROJECT_ANALYSIS = "PROJECT_ANALYSIS"
    PLAN_VALIDATION = "PLAN_VALIDATION"
    CAPABILITY_VALIDATION = "CAPABILITY_VALIDATION"
    INTEGRITY_BASELINE = "INTEGRITY_BASELINE"
    WORKSPACE_PREPARATION = "WORKSPACE_PREPARATION"
    CACHE_LOOKUP = "CACHE_LOOKUP"
    BUILD_CONFIGURATION = "BUILD_CONFIGURATION"
    BUILD_EXECUTION = "BUILD_EXECUTION"
    TEST_EXECUTION = "TEST_EXECUTION"
    OBSERVATION_COLLECTION = "OBSERVATION_COLLECTION"
    RESULT_VALIDATION = "RESULT_VALIDATION"
    INTEGRITY_VERIFICATION = "INTEGRITY_VERIFICATION"
    REPORT_GENERATION = "REPORT_GENERATION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


_ORDER = list(PipelineState)[:15]
_FAILURES = {PipelineState.FAILED, PipelineState.BLOCKED, PipelineState.CANCELLED}
_NEXT = {state: set(_FAILURES) for state in _ORDER}
for before, after in zip(_ORDER, _ORDER[1:], strict=False):
    _NEXT[before].add(after)
_NEXT[_ORDER[-1]].add(PipelineState.COMPLETED)
_NEXT.update({state: set() for state in PipelineState if state not in _ORDER})


def validate_transition(current: PipelineState, target: PipelineState) -> None:
    if target not in _NEXT[current]:
        raise ValueError(f"Invalid pipeline state transition: {current.value} -> {target.value}")
