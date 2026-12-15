import csv
import json
from unittest.mock import Mock

import pytest

from dna.core.config import Settings
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelResponse
from dna.services.state import (
    StatePolicy,
    StateSnapshot,
    compatibility,
    prepare,
    propose_strategy,
    validate_policy,
)


@pytest.mark.parametrize("authorized,setup_succeeds", [(True, True), (False, True), (True, False)])
def test_real_dispatch_service_gates_each_requirement(
    tmp_path, monkeypatch, authorized, setup_succeeds
):
    from tests.evidence_support import native_evidence

    from dna.requirements.loader import load_requirements
    from dna.services import desktop

    root = tmp_path / "project"
    root.mkdir()
    executable = root / "app.pro"
    executable.write_text("QT += widgets")
    path = tmp_path / "requirements.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "description", "instructions", "assertions", "state_policy"])
        for key in ["first", "second"]:
            writer.writerow(
                [
                    key,
                    "Delivered when Send is clicked",
                    json.dumps([{"action": "click", "target": "send"}]),
                    json.dumps(
                        [
                            {
                                "target": "display",
                                "property": "text",
                                "operator": "equals",
                                "expected": "Delivered",
                            }
                        ]
                    ),
                    policy().model_dump_json(),
                ]
            )
    identity = {
        "pid": 7,
        "path": str(executable),
        "stamp": "start",
        "handle": 41,
        "module": "Widgets",
        "major": "5",
    }
    value = "Busy"
    calls = []

    def snapshot():
        return StateSnapshot(
            identity=identity,
            values=[{"target": "display", "property": "text", "value": value}],
            complete=True,
        ).model_dump()

    def bridge(request):
        nonlocal value
        if "stamp" not in request:
            return "READY", {**identity, "qt": "5"}
        if request.get("stateOnly"):
            return "STATE", snapshot()
        calls.append(request)
        if request.get("phase") == "setup":
            value = "Ready" if setup_succeeds else "Busy"
            return "OBSERVED", {"execution_evidence": {"actions": [{"returned": True}]}}
        assert request["requiredState"][0]["value"] == "Ready"
        baseline = snapshot()
        evidence = native_evidence(request, ["Delivered"], [value])
        evidence["execution_evidence"]["state_baseline"] = baseline
        value = "Delivered"
        return "OBSERVED", evidence

    monkeypatch.setattr(desktop, "_bridge", bridge)
    result = desktop.execute(
        {"analysis": desktop.capabilities(root), "state_authorized": authorized},
        root,
        path,
        load_requirements(path).fingerprint,
        7,
        lambda _: None,
    )
    functional = [c for c in calls if not c.get("phase")]
    assert len(functional) == (2 if authorized and setup_succeeds else 0), result
    if functional:
        assert result["status"] == "PASS", result
        assert result["requirement_results"][1]["state_management"]["inherited_from"] == "first"
    else:
        assert result["status"] in {"BLOCKED", "UNKNOWN_OUTCOME"}


def policy():
    return StatePolicy.model_validate(
        {
            "conditions": [{"target": "display", "value": "Ready"}],
            "strategies": [
                {
                    "reference": "S1",
                    "side_effects": "User supplied reset behavior",
                    "actions": [{"action": "click", "target": "prepare"}],
                }
            ],
        }
    )


@pytest.mark.parametrize(
    "value,expected", [("Ready", "SATISFIED"), ("Busy", "UNSATISFIED"), (None, "UNKNOWN")]
)
def test_runtime_compatibility(value, expected):
    snapshot = StateSnapshot(
        identity={"pid": 7},
        values=[{"target": "display", "property": "text", "value": value}],
        complete=True,
    )
    assert compatibility(snapshot, policy().conditions, {"pid": 7}) == expected
    assert snapshot.fingerprint() == snapshot.fingerprint()
    assert compatibility(snapshot, policy().conditions, {"pid": 8}) == "STALE"


@pytest.mark.parametrize(
    "mode,status", [("missing", "UNOBSERVABLE"), ("duplicate", "AMBIGUOUS"), ("partial", "UNKNOWN")]
)
def test_uncertain_state(mode, status):
    row = {"target": "display", "property": "text", "value": "Ready"}
    snapshot = StateSnapshot(
        identity={},
        values=[] if mode == "missing" else [row, row] if mode == "duplicate" else [row],
        complete=mode != "partial",
    )
    assert compatibility(snapshot, policy().conditions, {}) == status


@pytest.mark.parametrize(
    "authorized,initial,after,timeout,status,actions",
    [
        (False, "Ready", "Ready", False, "SATISFIED", 0),
        (False, "Busy", "Ready", False, "SETUP_NOT_AUTHORIZED", 0),
        (True, "Busy", "Ready", False, "SATISFIED", 1),
        (True, "Busy", "Busy", False, "SETUP_VERIFICATION_FAILED", 1),
        (True, "Busy", "Ready", True, "SETUP_OUTCOME_UNCERTAIN", 1),
    ],
)
def test_prepare_authorization_verification_and_no_replay(
    authorized, initial, after, timeout, status, actions
):
    identity = {"pid": 7}
    calls = []

    def bridge(request):
        calls.append(request)
        if request.get("stateOnly"):
            value = initial if len(calls) == 1 else after
            return "STATE", StateSnapshot(
                identity=identity,
                values=[{"target": "display", "property": "text", "value": value}],
                complete=True,
            ).model_dump()
        if timeout:
            raise TimeoutError
        return "OBSERVED", {"execution_evidence": {"actions": [{"returned": True}]}}

    result = prepare(policy(), {}, identity, authorized, bridge)
    assert result["status"] == status
    assert sum("steps" in c for c in calls) == actions


def test_static_facts_are_not_runtime_state():
    with pytest.raises(ValueError):
        prepare(
            policy(),
            {"control_inventory": [{"declared_text": "Ready"}]},
            {},
            True,
            lambda _: ("BLOCKED", "No live state"),
        )


def test_invalid_inputs_and_cleanup_are_rejected():
    state = policy().model_copy(update={"cleanup": policy().strategies[0].actions})
    with pytest.raises(ValueError, match="Cleanup"):
        validate_policy(state)
    state = StatePolicy.model_validate(
        {
            "conditions": [{"target": "field", "value": "secret"}],
            "strategies": [
                {
                    "reference": "S1",
                    "side_effects": "Entry",
                    "actions": [{"action": "set_text", "target": "field", "value": "invented"}],
                }
            ],
        }
    )
    with pytest.raises(ValueError, match="provenance"):
        validate_policy(state)


@pytest.mark.parametrize(
    "answer,accepted", [("S1", True), ("S2", True), ("delete everything", False), ("C0001", False)]
)
def test_qwen_strategy_is_only_a_bounded_reference_choice(answer, accepted):
    state = policy()
    state = state.model_copy(
        update={
            "strategies": [
                *state.strategies,
                state.strategies[0].model_copy(update={"reference": "S2"}),
            ]
        }
    )
    settings = Settings()
    provider = Mock()
    provider.generate_structured.side_effect = lambda request: ModelResponse(
        request_id=request.request_id,
        model=settings.llm_model,
        content=json.dumps({"strategy_ref": answer, "outcome": "PROPOSED"}),
        complete=True,
    )
    selected, diagnostics = propose_strategy(state, settings, ModelGateway(settings, provider))
    assert bool(selected) is accepted
    assert diagnostics["authorized"] is False
    assert "prepare" not in provider.generate_structured.call_args.args[0].user_context


@pytest.mark.parametrize(
    "semantics,verdict",
    [
        ("FINAL_STATE", "PASS"),
        ("IDEMPOTENT_OPERATION", "PASS"),
        ("ACTION_EFFECT", "UNKNOWN_OUTCOME"),
        ("REQUIRED_TRANSITION", "UNKNOWN_OUTCOME"),
        ("UNSPECIFIED", "UNKNOWN_OUTCOME"),
    ],
)
def test_explicit_semantics_preserve_conservative_effects(semantics, verdict):
    from tests.evidence_support import native_evidence

    from dna.requirements.models import Requirement, RequirementStatus
    from dna.services.observation import evaluate, oracle_digest

    item = Requirement(
        requirement_id="r",
        description="Ready when Send is clicked",
        source_file="fixture",
        source_row=2,
        status=RequirementStatus.EXECUTABLE,
        instructions=({"action": "click", "target": "send"},),
        assertions=(
            {"target": "display", "property": "text", "operator": "equals", "expected": "Ready"},
        ),
        state_policy=StatePolicy(semantics=semantics),
    )
    binding = {"requirement_id": "r", "assertions": oracle_digest(item), "pid": 7, "handle": 41}
    request = {
        "evidenceBinding": binding,
        "pid": 7,
        "handle": 41,
        "steps": list(item.instructions),
        "outputs": ["display"],
    }
    assert (
        evaluate(
            item, native_evidence(request, ["Ready"], ["Ready"])["execution_evidence"], binding
        )["status"]
        == verdict
    )
