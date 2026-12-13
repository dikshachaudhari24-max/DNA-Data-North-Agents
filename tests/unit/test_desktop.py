"""Offline contracts. Synthetic observations never count as native acceptance."""

import csv
import json
from uuid import uuid4

import pytest

from dna.requirements.loader import load_requirements
from dna.services import desktop


@pytest.fixture
def oracle(tmp_path):
    path = tmp_path / "reviewed.csv"
    value = uuid4().hex
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["requirement_id", "description", "instructions", "assertions"])
        for _ in range(2):
            writer.writerow(
                [
                    uuid4().hex,
                    "Check the visible output",
                    json.dumps([{"action": "click", "target": uuid4().hex}]),
                    json.dumps(
                        [
                            {
                                "target": uuid4().hex,
                                "property": "text",
                                "operator": "equals",
                                "expected": value,
                            }
                        ]
                    ),
                ]
            )
    return path, value, load_requirements(path).fingerprint


@pytest.mark.parametrize("outcome", ["PASS", "FAIL", "UNKNOWN_OUTCOME", "BLOCKED"])
def test_independent_verdict_and_no_replay(oracle, monkeypatch, outcome):
    path, value, reviewed = oracle
    calls = []

    def probe(request):
        if "button" not in request:
            return "READY", {"stamp": "1", "path": str(path), "qt": "simulated"}
        assert value not in json.dumps(request)
        calls.append(request)
        if outcome == "UNKNOWN_OUTCOME":
            raise TimeoutError
        if outcome == "BLOCKED":
            return "BLOCKED", "Inaccessible"
        return "OBSERVED", value if outcome == "PASS" else uuid4().hex

    monkeypatch.setattr(desktop, "_bridge", probe)
    result = desktop.execute({"analysis": {}}, path.parent, path, reviewed, 1, lambda _: None)
    assert result["status"] == outcome
    rows = result["requirement_results"]
    assert rows[0]["status"] == outcome
    assert rows[0]["expected"] == value
    if outcome == "UNKNOWN_OUTCOME":
        assert len(calls) == 1 and rows[1]["status"] == "BLOCKED"
    else:
        assert len(calls) == 2
    assert result["functional_report"]["local_inference"]["model_calls"] == 0


def test_integrity_failure_suppresses_pass_without_modifying_any_project(oracle, monkeypatch):
    path, value, reviewed = oracle
    digests = iter(["before", "after"])
    monkeypatch.setattr(desktop, "digest", lambda root: next(digests))
    monkeypatch.setattr(
        desktop,
        "_bridge",
        lambda request: (
            ("OBSERVED", value)
            if "button" in request
            else ("READY", {"stamp": "1", "path": str(path), "qt": "simulated"})
        ),
    )
    result = desktop.execute({"analysis": {}}, path.parent, path, reviewed, 1, lambda _: None)
    assert result["status"] == "FAIL"
    assert all(row["status"] == "BLOCKED" for row in result["requirement_results"])


def test_unrelated_process_never_invoked(oracle, monkeypatch):
    path, _, reviewed = oracle
    requests = []

    def probe(request):
        requests.append(request)
        return "READY", {"path": __file__}

    monkeypatch.setattr(desktop, "_bridge", probe)
    result = desktop.execute({"analysis": {}}, path.parent, path, reviewed, 1, lambda _: None)
    assert result["status"] == "BLOCKED" and requests == [{"pid": 1}]


def test_legacy_staging_stops_before_workspace_creation(tmp_path):
    from dna.core.config import Settings
    from dna.core.exceptions import ProjectInspectionError
    from dna.testing.adapters.qt_test import QtTestAdapter
    from dna.testing.engine import TestingEngine

    destination = tmp_path / "no-snapshots"
    engine = TestingEngine(Settings(workspace_dir=destination))
    with pytest.raises(ProjectInspectionError, match="source staging"):
        engine._in_place_adapter(QtTestAdapter.adapter_id)
    assert not destination.exists()


def test_incomplete_or_resource_dependent_rows_are_blocked(oracle):
    path, _, _ = oracle
    item = load_requirements(path).requirements[0]
    assert desktop.unsupported(item.model_copy(update={"description": "Read a serial port"}))
    assert desktop.unsupported(item.model_copy(update={"instructions": ()}))
    assert desktop.unsupported(item.model_copy(update={"expected_behavior": "conflicting value"}))
