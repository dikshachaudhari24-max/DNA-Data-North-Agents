"""Independent evidence semantics; no actual model or application."""

import copy
import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.evidence_support import native_evidence

from dna.requirements.models import Requirement, RequirementStatus
from dna.services.observation import evaluate, oracle_digest


@pytest.fixture
def case():
    item = Requirement(
        requirement_id="mail",
        description="Delivered should be displayed when Send is clicked",
        source_file="synthetic",
        source_row=2,
        status=RequirementStatus.EXECUTABLE,
        instructions=({"action": "click", "target": "send"},),
        assertions=(
            {
                "target": "receipt",
                "property": "text",
                "operator": "equals",
                "expected": "Delivered",
            },
        ),
    )
    binding = {
        "execution_id": "unique",
        "requirement_id": "mail",
        "assertions": oracle_digest(item),
        "source": "source",
        "oracle": "oracle",
        "review": "review",
        "pid": 7,
        "handle": 41,
    }
    request = {
        "pid": 7,
        "handle": 41,
        "steps": list(item.instructions),
        "outputs": ["receipt"],
        "evidenceBinding": binding,
    }
    return item, binding, request


@pytest.mark.parametrize(
    "initial,final,verdict,change",
    [
        ("Waiting", "Delivered", "PASS", "CHANGED"),
        ("Delivered", "Delivered", "UNKNOWN_OUTCOME", "UNCHANGED"),
        ("Waiting", "Error", "FAIL", "CHANGED"),
        ("Error", "Error", "UNKNOWN_OUTCOME", "UNCHANGED"),
        ("", "Delivered", "PASS", "CHANGED"),
    ],
)
def test_action_effect_semantics(case, initial, final, verdict, change):
    item, binding, request = case
    evidence = native_evidence(request, [final], [initial])["execution_evidence"]
    result = evaluate(item, evidence, binding)
    assert result["status"] == verdict, result
    assert result["state_change"] == [change]
    assert result["assertion_results"][0]["expected"] == "Delivered"


@pytest.mark.parametrize("value,status", [("Delivered", "PASS"), ("Error", "FAIL")])
def test_explicit_final_state_can_be_unchanged(case, value, status):
    item, binding, request = case
    item = item.model_copy(update={"description": "Verify final receipt"})
    assert (
        evaluate(item, native_evidence(request, [value], [value])["execution_evidence"], binding)[
            "status"
        ]
        == status
    )


@pytest.mark.parametrize(
    "fault",
    [
        "lost",
        "empty_actions",
        "not_returned",
        "not_attempted",
        "wrong_action",
        "action_process",
        "action_window",
        "wrong_target",
        "wrong_process",
        "wrong_window",
        "recreated",
        "missing_initial",
        "missing_final",
        "read_failure",
        "unstable",
        "too_fast",
        "wrong_phase",
        "out_of_order",
        "cross_requirement",
        "stale_execution",
        "tampered_oracle",
        "timeout",
        "exit",
        "too_many",
    ],
)
def test_uncertain_or_unbound_evidence_never_passes(case, fault):
    item, binding, request = case
    evidence = native_evidence(request, ["Delivered"])["execution_evidence"]
    evidence = copy.deepcopy(evidence)
    if fault == "lost":
        evidence = None
    elif fault == "empty_actions":
        evidence["actions"] = []
    elif fault == "not_returned":
        evidence["actions"][0]["returned"] = False
    elif fault == "not_attempted":
        evidence["actions"][0]["attempted"] = False
    elif fault == "wrong_action":
        evidence["actions"][0]["operation"] = "set_text"
    elif fault == "action_process":
        evidence["actions"][0]["runtime"]["process_id"] = 9
    elif fault == "action_window":
        evidence["actions"][0]["runtime"]["window_handle"] = 9
    elif fault == "wrong_target":
        evidence["samples"][-1]["values"][0]["target"] = "unrelated"
    elif fault == "wrong_process":
        evidence["samples"][-1]["values"][0]["process_id"] = 9
    elif fault == "wrong_window":
        evidence["samples"][-1]["values"][0]["window_handle"] = 9
    elif fault == "recreated":
        evidence["samples"][-1]["values"][0]["runtime_id"] = "new"
    elif fault == "missing_initial":
        evidence["samples"].pop(0)
    elif fault == "missing_final":
        evidence["samples"].pop()
    elif fault == "read_failure":
        evidence["samples"][-1]["read_success"] = False
    elif fault == "unstable":
        evidence["samples"][-2]["values"][0]["value"] = "Changing"
    elif fault == "too_fast":
        evidence["samples"][-1]["at_ms"] = 301
    elif fault == "wrong_phase":
        evidence["samples"][-1]["phase"] = "initial"
    elif fault == "out_of_order":
        evidence["actions"][0]["end_ms"] = 999
    elif fault == "cross_requirement":
        evidence["binding"]["requirement_id"] = "other"
    elif fault == "stale_execution":
        evidence["binding"]["execution_id"] = "old"
    elif fault == "tampered_oracle":
        item = item.model_copy(update={"assertions": ({**item.assertions[0], "expected": "Bad"},)})
    elif fault in {"timeout", "exit"}:
        evidence["outcome"] = "UNKNOWN_OUTCOME"
    elif fault == "too_many":
        evidence["samples"] *= 4
    assert evaluate(item, evidence, binding)["status"] == "UNKNOWN_OUTCOME"


def test_delayed_update_and_multiple_assertions(case):
    item, binding, request = case
    item = item.model_copy(
        update={"assertions": (*item.assertions, {**item.assertions[0], "target": "audit"})}
    )
    binding["assertions"] = oracle_digest(item)
    request["outputs"].append("audit")
    evidence = native_evidence(request, ["Delivered", "Wrong"])["execution_evidence"]
    delayed = copy.deepcopy(evidence["samples"][1])
    delayed["at_ms"] = 100
    delayed["values"][0]["value"] = "Pending"
    evidence["samples"].insert(1, delayed)
    result = evaluate(item, evidence, binding)
    assert result["status"] == "FAIL"
    assert [a["status"] for a in result["assertion_results"]] == ["PASS", "FAIL"]
    evidence["samples"][-1]["values"].pop()
    assert evaluate(item, evidence, binding)["status"] == "UNKNOWN_OUTCOME"


@pytest.mark.parametrize("bad", [None, 1, "native", [], {"returned": True}])
def test_malformed_action_entries_fail_closed(case, bad):
    item, binding, request = case
    evidence = native_evidence(request, ["Delivered"])["execution_evidence"]
    evidence["actions"] = [bad]
    assert evaluate(item, evidence, binding)["status"] == "UNKNOWN_OUTCOME"


def test_partial_sequence_and_input_provenance(case):
    item, binding, request = case
    item = item.model_copy(
        update={
            "instructions": (
                {"action": "set_text", "target": "address", "value": "user supplied"},
                *item.instructions,
            )
        }
    )
    request["steps"] = list(item.instructions)
    evidence = native_evidence(request, ["Delivered"])["execution_evidence"]
    assert evaluate(item, evidence, binding)["status"] == "PASS"
    evidence["actions"][0]["input_value"] = "model invented"
    assert evaluate(item, evidence, binding)["status"] == "UNKNOWN_OUTCOME"
    evidence["actions"].pop()
    assert evaluate(item, evidence, binding)["status"] == "UNKNOWN_OUTCOME"


def test_pdf_preserves_execution_evidence(case):
    from dna.reporting.pdf_reporter import _report_lines

    item, binding, request = case
    evidence = native_evidence(request, ["Delivered"])["execution_evidence"]
    row = {**evaluate(item, evidence, binding), "execution_evidence": evidence}
    lines = "\n".join(_report_lines({"requirement_results": [row]}))
    assert "authorized_native_uia" in lines and "Initial observation" in lines


@pytest.mark.skipif(os.name != "nt", reason="PowerShell required")
@pytest.mark.parametrize(
    "values,status,count",
    [
        (["Done"] * 12, "OBSERVED", 3),
        (["Initial"] * 5 + ["Done"] * 7, "OBSERVED", 8),
        (["Initial"] * 12, "OBSERVED", 12),
        (["A", "B"] * 6, "UNKNOWN_OUTCOME", 12),
    ],
)
def test_production_polling_with_virtual_monotonic_clock(values, status, count):
    source = Path("src/dna/services/observe.ps1").read_text()
    start = source.index("    $deadline = $clock.ElapsedMilliseconds + 1800")
    stop = source.index("\n} catch {", start)
    loop = source[start:stop]
    harness = r"""
$clock = @{ElapsedMilliseconds=0}
$samples = @(@{values=@(@{value='Initial'})})
$script:index=0
$stream = '__VALUES__' | ConvertFrom-Json
function Start-Sleep { param($Milliseconds) $clock.ElapsedMilliseconds += $Milliseconds }
function Get-DnaSample { param($phase)
    $value=$stream[$script:index]; $script:index++
    return @{phase=$phase; at_ms=$clock.ElapsedMilliseconds; values=@(@{value=$value})}
}
function Finish-DnaObservation { param($state,$detail)
    @{state=$state; count=$script:index; time=$clock.ElapsedMilliseconds} | ConvertTo-Json -Compress
    throw 'Finished'
}
try {
""".replace("__VALUES__", json.dumps(values))
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            harness
            + loop
            + "\n} catch { if ($_.Exception.Message -ne 'Finished') { throw } }; exit 0",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    report = json.loads(result.stdout)
    assert report["state"] == status
    assert report["count"] == count
    assert report["time"] <= 1800
