import asyncio
from pathlib import Path

from dna.analysis.analyzer import analyze_application, plan_roadmap
from dna.analysis.models import RequestSecurity, RequirementScope
from dna.analysis.models import TestingRequest as Request
from dna.core.config import Settings
from dna.recovery.classifier import ErrorKind, ErrorObservation, classify_error
from dna.recovery.engine import GeneratedArtifactTransaction, RecoveryEngine
from dna.services.testing import create_testing_run, execute_testing_run


def test_static_analysis_and_dynamic_roadmap_are_fixture_independent(qt_project: Path) -> None:
    analysis = analyze_application(qt_project)
    assert analysis.classification == "Qt Widgets"
    assert {widget.object_name for widget in analysis.widgets} == {"Form", "button"}
    assert analysis.discovery_notes[0].startswith("Static source")
    assert not any(widget.discovery.value == "runtime" for widget in analysis.widgets)
    roadmap = plan_roadmap(analysis, None)
    assert roadmap.phases
    assert roadmap.phases[0].planned_test_ids == ()


def test_untrusted_native_application_is_blocked(qt_project: Path, tmp_path: Path) -> None:
    request = Request(
        session_id="untrusted",
        application=qt_project,
        prompt="Analyze the application",
        scope=RequirementScope.ANALYSIS_ONLY,
    )
    settings = Settings(workspace_dir=tmp_path.parent / "workspaces")
    result = create_testing_run(request, settings)
    assert result.status == "NOT_RUN"
    assert result.analysis.application_id


def test_recovery_is_bounded_and_functional_failures_are_not_retried() -> None:
    settings = Settings(recovery_max_attempts_per_error=1, recovery_max_attempts_per_run=1)
    engine = RecoveryEngine(settings)
    transient = classify_error(ErrorObservation(stage="mcp call", diagnostics=("mcp lost",)))
    assert transient.kind == ErrorKind.MCP_ERROR
    assert engine.decide("r", transient, error_signature="same", safe_boundary=True).eligible
    assert not engine.decide("r", transient, error_signature="other", safe_boundary=True).eligible
    functional = classify_error(
        ErrorObservation(stage="test", diagnostics=("assertion mismatch",), test_status="FAIL")
    )
    assert functional.kind == ErrorKind.FUNCTIONAL_FAILURE
    assert not functional.retryable


def test_generated_artifact_transaction_rolls_back(tmp_path: Path) -> None:
    (tmp_path / "generated").mkdir()
    artifact = tmp_path / "generated" / "harness.cpp"
    artifact.write_bytes(b"original")
    transaction = GeneratedArtifactTransaction(tmp_path, "harness.cpp")
    transaction.replace(b"replacement", lambda value: value.startswith(b"replacement"))
    transaction.rollback()
    assert artifact.read_bytes() == b"original"


def test_analysis_request_without_oracle_never_claims_pass(
    qt_project: Path, tmp_path: Path
) -> None:
    request = Request(
        session_id="no-oracle",
        application=qt_project,
        prompt="Check the visible widgets",
        security=RequestSecurity(trusted_application=True),
    )
    settings = Settings(workspace_dir=tmp_path.parent / "ws")
    result = asyncio.run(execute_testing_run(request, settings))
    assert result.status in {"UNRESOLVED", "INCONCLUSIVE"}
    assert result.functional_report is None
    replay = asyncio.run(execute_testing_run(request, settings))
    assert replay.model_dump(mode="json") == result.model_dump(mode="json")
