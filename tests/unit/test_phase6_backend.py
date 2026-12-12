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


def test_unreconciled_agent_result_is_journaled_without_replay(tmp_path: Path, monkeypatch) -> None:
    import dna.services.testing as testing_service

    calls = 0

    async def unknown_result(*args, **kwargs):
        nonlocal calls
        calls += 1
        return {
            "run_id": "agent_" + "a" * 32,
            "status": "UNKNOWN_OUTCOME",
            "report": {
                "operation_status": "UNKNOWN_OUTCOME",
                "requirement_results": [],
                "diagnostics": ["Batch response was not reconciled; do not replay."],
            },
            "events": [],
        }

    monkeypatch.setattr(testing_service, "run_agent", unknown_result)
    request = Request(
        session_id="unknown-outcome",
        application=Path(__file__).parents[1] / "fixtures" / "qt_temperature_app",
        requirements=Path(__file__).parents[1]
        / "fixtures"
        / "requirements"
        / "temperature_requirements.csv",
        prompt="Run the approved requirement checks",
        security=RequestSecurity(trusted_application=True),
    )
    settings = Settings(workspace_dir=tmp_path / "workspaces")

    result = asyncio.run(execute_testing_run(request, settings))
    replay = asyncio.run(execute_testing_run(request, settings))

    assert result.status == "UNKNOWN_OUTCOME"
    assert result.operations[0].status.value == "UNKNOWN_OUTCOME"
    assert result.requirement_results == ()
    assert replay.status == "UNKNOWN_OUTCOME"
    assert calls == 1


def test_confirmed_pre_batch_failure_is_journaled_as_failed(tmp_path: Path, monkeypatch) -> None:
    import dna.services.testing as testing_service

    async def failed_result(*args, **kwargs):
        return {
            "run_id": "agent_" + "b" * 32,
            "status": "ERROR",
            "report": None,
            "error": "MCP inspection failed",
            "events": [],
        }

    monkeypatch.setattr(testing_service, "run_agent", failed_result)
    request = Request(
        session_id="confirmed-failure",
        application=Path(__file__).parents[1] / "fixtures" / "qt_temperature_app",
        requirements=Path(__file__).parents[1]
        / "fixtures"
        / "requirements"
        / "temperature_requirements.csv",
        prompt="Run the approved requirement checks",
        security=RequestSecurity(trusted_application=True),
    )
    result = asyncio.run(
        execute_testing_run(request, Settings(workspace_dir=tmp_path / "workspaces"))
    )
    assert result.status == "ERROR"
    assert result.operations[0].status.value == "FAILED"
