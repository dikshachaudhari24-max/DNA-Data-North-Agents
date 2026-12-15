
"""Offline contracts. Synthetic observations never count as native acceptance."""

import csv
import json
from uuid import uuid4

import pytest
from tests.evidence_support import native_evidence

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
    # The generated temporary input also supplies a harmless file for the scanner.
    (tmp_path / "CMakeLists.txt").write_text("find_package(Qt5 COMPONENTS Widgets)")
    return path, value, load_requirements(path).fingerprint


@pytest.mark.parametrize("outcome", ["PASS", "FAIL", "UNKNOWN_OUTCOME", "BLOCKED"])
def test_independent_verdict_and_no_replay(oracle, monkeypatch, outcome):
    path, value, reviewed = oracle
    calls = []

    def probe(request):
        if "steps" not in request:
            return "READY", {
                "stamp": "1",
                "path": str(path),
                "qt": "simulated",
                "major": "5",
                "module": "Widgets",
            }
        assert value not in json.dumps(request)
        calls.append(request)
        if outcome == "UNKNOWN_OUTCOME":
            raise TimeoutError
        if outcome == "BLOCKED":
            return "BLOCKED", "Inaccessible"
        return "OBSERVED", native_evidence(request, [value if outcome == "PASS" else uuid4().hex])

    monkeypatch.setattr(desktop, "_bridge", probe)
    result = desktop.execute(
        {"analysis": {"classification": "Qt Widgets"}},
        path.parent,
        path,
        reviewed,
        1,
        lambda _: None,
    )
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
            ("OBSERVED", native_evidence(request, [value]))
            if "steps" in request
            else (
                "READY",
                {
                    "stamp": "1",
                    "path": str(path),
                    "qt": "simulated",
                    "major": "5",
                    "module": "Widgets",
                },
            )
        ),
    )
    result = desktop.execute(
        {"analysis": {"classification": "Qt Widgets"}},
        path.parent,
        path,
        reviewed,
        1,
        lambda _: None,
    )
    assert result["status"] == "INVALID"
    assert all(row["status"] == "BLOCKED" for row in result["requirement_results"])


def test_unrelated_process_never_invoked(oracle, monkeypatch):
    path, _, reviewed = oracle
    requests = []

    def probe(request):
        requests.append(request)
        return "READY", {"path": __file__, "module": "Widgets", "major": "6"}

    monkeypatch.setattr(desktop, "_bridge", probe)
    result = desktop.execute(
        {"analysis": {"classification": "Qt Widgets"}},
        path.parent,
        path,
        reviewed,
        1,
        lambda _: None,
    )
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


def test_bounded_qml_inspection_excludes_sensitive_files_and_does_not_write(tmp_path, monkeypatch):
    from dna.analysis import desktop as scanner

    monkeypatch.setattr(scanner, "BATCH", 1)
    (tmp_path / "CMakeLists.txt").write_text("find_package(Qt6 REQUIRED COMPONENTS Quick)")
    (tmp_path / "main.qml").write_text("import QtQuick.Controls\nTextField { }")
    marker = uuid4().hex
    (tmp_path / "credentials.cpp").write_text(marker)
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "ignored.cpp").write_text("QWidget")
    (tmp_path / "unsupported.xyz").write_text(marker)
    original = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    facts = desktop.capabilities(tmp_path)
    assert facts["classification"] == "Qt Quick" and facts["qt_majors"] == ["6"]
    assert facts["adapters"] == ["Quick UI Automation"]
    assert facts["counts"] == dict(analyzed=2, skipped=1, unsupported=1, unreadable=0, pruned=1)
    assert marker not in json.dumps(facts)
    assert "TextField" in facts["controls"]
    assert "main.qml" not in json.dumps(desktop.project_reference(facts))
    assert original == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    (tmp_path / "other.ui").write_text("<ui/>")
    assert not desktop.capabilities(tmp_path)["supported"]
    monkeypatch.setattr(scanner, "MAX_FILES", 1)
    assert not desktop.capabilities(tmp_path)["complete"]


@pytest.mark.parametrize(
    ("technology", "runtime", "version", "expected"),
    [
        ("Qt Quick", "Quick", "6", "PASS"),
        ("Qt Widgets", "Widgets", "6", "PASS"),
        ("Qt Quick", "Widgets", "6", "BLOCKED"),
        ("Qt Widgets", "Quick", "6", "BLOCKED"),
        ("Qt Widgets", "Widgets", "5", "BLOCKED"),
    ],
)
def test_runtime_match_and_scope(oracle, monkeypatch, technology, runtime, version, expected):
    path, value, reviewed = oracle
    reqs = load_requirements(path)
    ids = desktop.requested_ids("/only " + reqs.requirements[1].requirement_id, reqs)
    calls = []

    def bridge(request):
        calls.append(request)
        if "steps" in request:
            return "OBSERVED", native_evidence(request, [value])
        return "READY", {
            "stamp": "1",
            "path": str(path),
            "module": runtime,
            "major": version,
            "qt": version,
        }

    monkeypatch.setattr(desktop, "_bridge", bridge)
    result = desktop.execute(
        {"analysis": {"classification": technology, "qt_majors": ["6"]}, "selected_ids": ids},
        path.parent,
        path,
        reviewed,
        1,
        lambda _: None,
    )
    assert result["status"] == expected
    assert len(calls) == (2 if expected == "PASS" else 1)
    if expected == "BLOCKED":
        assert (
            "Runtime technology or Qt major" in result["requirement_results"][0]["diagnostics"][0]
        )
    assert [row["requirement_id"] for row in result["requirement_results"]] == ids
    with pytest.raises(ValueError):
        desktop.requested_ids("/only " + uuid4().hex, reqs)


def test_analysis_change_invalidates_review(tmp_path, monkeypatch):
    from dna.analysis import desktop as scanner

    path = tmp_path / "test.pro"
    path.write_text("QT += widgets")
    original = scanner._read

    def changed(root, file):
        seen.append(1)
        return original(root, file) if len(seen) == 1 else b"different"

    seen = []
    monkeypatch.setattr(scanner, "_read", changed)
    with pytest.raises(ValueError, match="changed"):
        scanner.inspect_project(tmp_path)


def test_process_discovery_never_dispatches(oracle, monkeypatch):
    path, _, _ = oracle
    calls = []

    def bridge(request):
        calls.append(request)
        return "CANDIDATES", [{"pid": 1, "path": __file__}]

    monkeypatch.setattr(desktop, "_bridge", bridge)
    assert desktop.candidates(path.parent) == []
    assert calls == [{"discoveryRoot": str(path.parent)}]


def test_multiple_steps_and_outputs_require_all_evidence(oracle, monkeypatch):
    path, value, _ = oracle
    original = load_requirements(path).requirements[0]
    inputs = [
        {"action": "set_text", "target": uuid4().hex, "value": uuid4().hex},
        *original.instructions,
    ]
    assertions = [*original.assertions, {**original.assertions[0], "target": uuid4().hex}]
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["requirement_id", "description", "instructions", "assertions"])
        writer.writerow([uuid4().hex, "Review", json.dumps(inputs), json.dumps(assertions)])
    reviewed = load_requirements(path).fingerprint

    def bridge(request):
        if "steps" in request:
            assert request["steps"] == inputs and value not in json.dumps(request)
            return "OBSERVED", native_evidence(request, [value])
        return "READY", {
            "stamp": "1",
            "path": str(path),
            "module": "Quick",
            "major": "6",
            "qt": "6",
        }

    monkeypatch.setattr(desktop, "_bridge", bridge)
    result = desktop.execute(
        {"analysis": {"classification": "Qt Quick"}}, path.parent, path, reviewed, 1, lambda _: None
    )
    assert result["status"] == "UNKNOWN_OUTCOME"
