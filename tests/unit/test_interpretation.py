"""Offline review contracts. No target program or inference server needed."""

import csv
import json
from unittest.mock import Mock

import pytest

from dna.core.config import Settings
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelResponse
from dna.planning.analysis import Finding
from dna.planning.desktop import can_apply_missing_steps, propose, resolve, reviewed_rows
from dna.planning.interpretation import interpret, normalize
from dna.requirements.loader import load_requirements


def document(tmp_path, text, expected=None):
    path = tmp_path / "requirements.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["requirement_id", "description"] + (["expected"] if expected else []))
        writer.writerow(["R", text] + ([expected] if expected else []))
    return load_requirements(path)


@pytest.mark.parametrize(
    ("text", "expected", "targets", "values"),
    [
        ("Value 741 should be displayed when Button 3 is clicked.", "741", ["Button 3"], [None]),
        (
            "When the Submit button is clicked, the application should display Success.",
            "Success",
            ["Submit"],
            [None],
        ),
        (
            "Enter Alice in the Name field, click Submit and verify that "
            "Welcome Alice is displayed.",
            "Welcome Alice",
            ["Name", "Submit"],
            ["Alice", None],
        ),
        (
            "Enter 5 in the Quantity field, click Calculate and verify that 25 is displayed.",
            "25",
            ["Quantity", "Calculate"],
            ["5", None],
        ),
    ],
)
def test_reviewed_result(tmp_path, text, expected, targets, values):
    row = document(tmp_path, text).requirements[0]
    result = interpret(row, None)
    assert result.source_evidence in text
    assert not result.needs_clarification
    assert [a.target for a in result.actions] == targets
    assert [a.value for a in result.actions] == values
    normalized = normalize(row, result)
    assert normalized.expected_behavior == expected
    assert normalized.assertions[0]["expected"] == expected
    assert can_apply_missing_steps(normalized)
    assert row.expected_behavior is None


@pytest.mark.parametrize(
    "text",
    [
        "The application should work properly.",
        "Enter 11 in the Quantity field.",
        "When 11 is displayed, click Submit.",
        "Button 11 is displayed.",
        "It should display 11 or 12.",
        "The application should display the current input.",
        "When Button 11 is clicked, the application should display a message.",
    ],
)
def test_number_alone_is_not_evidence(tmp_path, text):
    row = document(tmp_path, text).requirements[0]
    finding = Finding(
        row=2, intent="interaction", needs_clarification=False, expected="11", evidence=text
    )
    result = interpret(row, finding)
    assert result.needs_clarification and result.reason and result.diagnostics
    assert result.expected is None and not can_apply_missing_steps(normalize(row, result))


@pytest.mark.parametrize(
    ("expected", "evidence"),
    [
        ("5", "Enter 5"),
        ("25", "made up"),
        ("25", None),
        ("5", "25 is displayed"),
    ],
)
def test_untrusted_proposal(tmp_path, expected, evidence):
    row = document(
        tmp_path, "Enter 5 in the Quantity field and verify that 25 is displayed."
    ).requirements[0]
    finding = Finding(
        row=2, intent="workflow", needs_clarification=False, expected=expected, evidence=evidence
    )
    result = interpret(row, finding)
    assert result.diagnostics and result.expected == "25"


@pytest.mark.parametrize(
    ("text", "operator", "value"),
    [
        ("The displayed temperature should be less than 50.", "less_than", 50),
        ("The displayed temperature should be greater than -2.5.", "greater_than", -2.5),
        (
            "Click Refresh and verify that the displayed balance remains unchanged.",
            "unchanged",
            None,
        ),
        ("The mode changes from idle to active.", "transition", None),
    ],
)
def test_interpreted_but_unsupported(tmp_path, text, operator, value):
    row = document(tmp_path, text).requirements[0]
    result = interpret(row, None)
    assert result.oracle_validation == "UNSUPPORTED" and result.reason
    assert not result.needs_clarification
    assert (result.operator, result.expected) == (operator, value)
    assert not can_apply_missing_steps(normalize(row, result))


def test_preserve_structured_and_block_conflict(tmp_path):
    row = document(tmp_path, "Panel should display Done", "Done").requirements[0]
    assert normalize(row, interpret(row, None)) is row
    conflict = document(tmp_path, "Panel should display Done", "Other").requirements[0]
    result = interpret(conflict, None)
    assert result.oracle_validation == "CONFLICT" and result.needs_clarification
    blocked = normalize(conflict, result)
    assert blocked.expected_behavior == "Other" and blocked.assertions == conflict.assertions
    assert not can_apply_missing_steps(blocked)


def test_review_to_planner_and_replay(tmp_path, monkeypatch):
    requirements = document(tmp_path, "Value 83 should be displayed when Submit is clicked.")
    settings = Settings(llm_enabled=True)
    facts = {
        "supported": True,
        "classification": "Qt Widgets",
        "source_fingerprint": "a" * 64,
        "selectors": {"submit": "QPushButton", "message": "QLabel"},
        "actions": ["click"],
    }
    provider = Mock()

    def respond(request):
        body = (
            {
                "results": [
                    {
                        "row": 2,
                        "intent": "interaction",
                        "needs_clarification": True,
                        "expected": "83",
                        "evidence": "Value 83 should be displayed",
                    }
                ]
            }
            if request.task == "requirement_analysis"
            else {
                "steps": [{"action": "click", "target_ref": "C0002"}],
                "observations": [{"property": "text", "target_ref": "C0001"}],
            }
        )
        return ModelResponse(
            request_id=request.request_id,
            model=settings.llm_model,
            complete=True,
            content=json.dumps(body),
        )

    provider.generate_structured.side_effect = respond
    review = propose(requirements, facts, settings, True, gateway=ModelGateway(settings, provider))
    assert review.calls == 2 and review.analysis_calls == 1 and "R" in review.proposals, (
        review.blocked
    )
    assert review.oracle == requirements.fingerprint != review.normalized_hash
    assert not review.interpretations[0].needs_clarification
    monkeypatch.setattr("dna.planning.desktop.interpret", Mock(side_effect=AssertionError))
    assert resolve(review, requirements, facts)["R"].assertions[0]["expected"] == "83"
    assert provider.generate_structured.call_count == 2
    for change in [
        {"proposals": {}},
        {"interpretations": [review.interpretations[0].model_copy(update={"expected": "X"})]},
    ]:
        with pytest.raises(ValueError, match="changed"):
            reviewed_rows(review.model_copy(update=change), requirements)
    with pytest.raises(ValueError, match="changed"):
        reviewed_rows(
            review, document(tmp_path, "Value 84 should be displayed when Submit is clicked.")
        )
