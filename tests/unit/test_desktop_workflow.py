"""No application, compiler or model required."""

import asyncio
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from dna.core.config import Settings
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelResponse
from dna.orchestration.desktop import reconcile, run
from dna.planning.desktop import DesktopBatch, propose, resolve
from dna.requirements.loader import load_requirements
from dna.services import desktop


@pytest.fixture
def project(tmp_path):
    root = tmp_path / uuid4().hex
    root.mkdir()
    (root / "app.pro").write_text("QT += widgets\n")
    (root / "panel.ui").write_text(
        '<ui><widget class="QMainWindow" name="mainWindow">'
        '<widget class="QWidget" name="panel"><widget class="QPushButton" name="refreshNow"/>'
        '<widget class="QLabel" name="response"/></widget></widget></ui>'
    )
    csv = tmp_path / "oracle.csv"
    csv.write_text("requirement_id,description,expected\nR1,Refresh the panel,verified\n")
    return root, csv


def make_batch(review):
    return DesktopBatch(
        pid=2147483647,
        selected=[],
        session="dashboard_" + uuid4().hex,
        trusted=True,
        confirmed=True,
        review=review,
    )


def test_offline_stdio_graph_without_native_actions(project):
    root, csv = project
    csv.write_text("requirement_id,description\nR1,Unknown behavior\n")
    facts = desktop.capabilities(root)
    settings = Settings(llm_enabled=False)
    batch = make_batch(propose(load_requirements(csv), facts, settings, False))
    history = []
    result = asyncio.run(run(settings, {"analysis": {}}, root, csv, batch, history.append))
    assert [e["stage"] for e in result["events"]] == [
        "preflight",
        "inspect",
        "route_planning",
        "execute_batch",
        "finalize",
    ], result
    assert result["status"] == "BLOCKED", result
    assert result["requirement_results"][0]["status"] == "BLOCKED"
    assert result["functional_report"]["source_after"] == batch.review.source
    assert history and result["functional_report"]["local_inference"]["model_calls"] == 0


def model_review(project, overrides=None):
    root, csv = project
    facts = desktop.capabilities(root)
    settings = Settings(llm_enabled=True)
    data = {"steps": [{"action": "click", "target": "refreshNow"}], "output": "response"}
    provider = Mock()

    def respond(request):
        if request.task == "requirement_analysis":
            return ModelResponse(
                request_id=request.request_id,
                model=settings.llm_model,
                complete=True,
                content=json.dumps(
                    {"results": [{"row": 2, "intent": "interaction", "needs_clarification": False}]}
                ),
            )
        return ModelResponse(
            request_id=request.request_id,
            model=settings.llm_model,
            complete=True,
            content=json.dumps({**data, **(overrides or {})}),
        )

    provider.generate_structured.side_effect = respond
    gateway = ModelGateway(settings, provider)
    requirements = load_requirements(csv)
    assert not propose(requirements, facts, settings, False, gateway=gateway).calls
    review = propose(requirements, facts, settings, True, "Check panel", gateway)
    assert review.calls == 2 and review.analysis_calls == 1, requirements
    assert "verified" not in provider.generate_structured.call_args.args[0].user_context
    return review


def test_production_proposal_receives_selected_application_context(project):
    root, csv = project
    csv.write_text(
        "requirement_id,description,expected\nR1,Click refreshNow and verify output,verified\n"
    )
    facts = desktop.capabilities(root)
    facts["application_context"] = {
        "fingerprint": "f" * 64,
        "controls": [
            {
                "static": {
                    "object_name": "refreshNow",
                    "qt_class": "QPushButton",
                    "declared_text": "Refresh",
                },
                "runtime": {
                    "automation_id": "mainWindow.panel.refreshNow",
                    "accessible_name": "Observed refresh",
                },
                "runtime_candidates": [],
                "match_status": "MATCHED",
                "uncertainty": [],
            },
            {
                "static": {"object_name": "response", "qt_class": "QLabel", "declared_text": "0"},
                "runtime": {
                    "automation_id": "mainWindow.panel.response",
                    "accessible_name": "10",
                    "control_type": "ControlType.Text",
                    "supported_observations": ["text"],
                },
                "runtime_candidates": [],
                "match_status": "MATCHED",
                "uncertainty": [],
            },
        ],
    }
    settings = Settings(llm_enabled=True)
    requests = []
    provider = Mock()

    def respond(request):
        requests.append(request)
        content = (
            {"results": [{"row": 2, "intent": "interaction", "needs_clarification": False}]}
            if request.task == "requirement_analysis"
            else {"steps": [{"action": "click", "target": "refreshNow"}], "output": "response"}
        )
        return ModelResponse(
            request_id=request.request_id,
            model=settings.llm_model,
            complete=True,
            content=json.dumps(content),
        )

    provider.generate_structured.side_effect = respond
    review = propose(
        load_requirements(csv),
        facts,
        settings,
        True,
        "Refresh panel",
        ModelGateway(settings, provider),
    )
    assert review.proposals
    analysis_request = next(item for item in requests if item.task == "requirement_analysis")
    assert "refreshNow" in analysis_request.user_context
    assert '"expected":"verified"' not in analysis_request.user_context
    request = next(item for item in requests if item.task == "desktop_steps")
    assert "Refresh" in request.user_context
    assert "response" in request.user_context
    assert "refreshNow" in request.user_context
    assert "verified" not in request.user_context
    sent = json.loads(request.user_context)
    assert {row["selector"] for row in sent["controls"]} == {"refreshNow", "response"}
    assert all("static" not in row and "runtime" not in row for row in sent["controls"])
    assert all(row["label"] != "10" for row in sent["controls"])
    assert review.application_context_fingerprint == facts["application_context"]["fingerprint"]
    facts["application_context"]["fingerprint"] = "0" * 64
    with pytest.raises(ValueError, match="Application context changed"):
        resolve(review, load_requirements(csv), facts)


@pytest.mark.parametrize(
    "override",
    [
        {"expected": "other"},
        {"verdict": "PASS"},
        {"output": "missing"},
        {"output": "10"},
        {"steps": [{"action": "click", "target": "response"}]},
        {"steps": [{"action": "run", "target": "refreshNow"}]},
    ],
)
def test_reject_untrusted_proposal(project, override):
    review = model_review(project, override)
    assert review.blocked and not review.proposals
    if override.get("output") == "missing":
        diagnostic = review.proposal_diagnostics["R1"]
        assert diagnostic["validation"] == "rejected"
        assert diagnostic["parsed_response"]["output"] == "missing"
    if override.get("output") == "10":
        assert review.blocked["R1"] == (
            "Qwen returned an output that is not a compatible control identifier."
        )


def test_revalidate_oracle_and_evidence(project):
    root, csv = project
    facts = desktop.capabilities(root)
    review = model_review(project)
    resolved = resolve(review, load_requirements(csv), facts)
    assert resolved["R1"].assertions[0]["expected"] == "verified"
    batch = make_batch(review)
    evidence = {
        "requirement_id": "R1",
        "expected": "verified",
        "actual": "different",
        "status": "PASS",
        "evidence_reference": "mock observation",
    }
    state = {
        "inspection": facts,
        "project": str(root),
        "requirements": str(csv),
        "planned_ids": ["R1"],
        "planner": "ai",
        "report": {"operation_status": "PASS", "requirement_results": [evidence]},
    }
    assert reconcile(state, batch)["status"] == "FAIL"
    evidence.update(actual="verified", evidence_reference=None)
    assert reconcile(state, batch)["status"] == "UNKNOWN_OUTCOME"
    csv.write_text(csv.read_text().replace("verified", "revised"))
    assert reconcile(state, batch)["status"] == "INVALID"
    with pytest.raises(ValueError):
        resolve(review, load_requirements(csv), facts)


def test_qml_metadata_and_build_policy(project):
    root, csv = project
    assert desktop.capabilities(root)["build_capabilities"][0]["shadow_build"] == "BLOCKED"
    quick = root.parent / "quick"
    quick.mkdir()
    (quick / "CMakeLists.txt").write_text(
        "find_package(Qt5 REQUIRED COMPONENTS Quick)\nadd_custom_command(OUTPUT foo)"
    )
    (quick / "Root.qml").write_text(
        'import QtQuick\nButton { Accessible.id: "refreshNow" }\nText { objectName: "response" }'
    )
    facts = desktop.capabilities(quick)
    assert facts["selectors"] == {"refreshNow": "Button", "response": "Text"}
    assert facts["classification"] == "Qt Quick" and facts["build_risks"]
    assert facts["build_capabilities"][0]["shadow_build"] == "BLOCKED"
    assert model_review((quick, csv)).proposals


def test_partial_analysis_and_unsupported_versions_disable_dispatch(project):
    root, _ = project
    (root / "large.cpp").write_text("x" * 8200)
    facts = desktop.capabilities(root)
    assert not facts["complete"] and not facts["supported"]
    (root / "large.cpp").write_text(
        "class Local {\nsignals:\nvoid refreshed();\npublic slots:\nvoid apply();\n};"
    )
    (root / "CMakeLists.txt").write_text("find_package(Qt4 REQUIRED)")
    facts = desktop.capabilities(root)
    assert facts["signals"] == ["refreshed"] and facts["slots"] == ["apply"]
    assert not facts["supported"] and "Unsupported Qt major" in str(facts["blockers"])


def test_single_use_tool_rejects_changed_batch_and_duplicate(project, monkeypatch):
    from dna.mcp_server import __main__ as tools

    root, csv = project
    facts = desktop.capabilities(root)
    batch = make_batch(propose(load_requirements(csv), facts, Settings(), False))
    run_id = "agent_" + uuid4().hex
    monkeypatch.setenv("DNA_MCP_RUN_ID", run_id)
    monkeypatch.setenv("DNA_MCP_PROJECT", str(root))
    monkeypatch.setenv("DNA_MCP_REQUIREMENTS", str(csv))
    monkeypatch.setenv("DNA_DESKTOP_AUTH", batch.authorization())
    monkeypatch.setenv("DNA_DESKTOP_USED", "")
    monkeypatch.setattr(desktop, "_bridge", lambda *_: pytest.fail("Unexpected native operation"))

    def dispatch(data):
        return asyncio.run(tools.execute_requirement_batch(run_id, desktop_batch=data))

    payload = batch.model_dump(mode="json")
    with pytest.raises(ValueError):
        dispatch({**payload, "pid": 2})
    assert dispatch(payload)["operation_status"] == "BLOCKED"
    with pytest.raises(ValueError):
        dispatch(payload)


def test_chat_without_file_over_stdio_never_invokes_native_ui(project):
    from dna.requirements.documents import load_oracle

    root, _ = project
    typed = "Clarify the result before running"
    settings = Settings(llm_enabled=False)
    review = propose(load_oracle(None, typed), desktop.capabilities(root), settings, False)
    batch = make_batch(review).model_copy(update={"typed": typed})
    result = asyncio.run(run(settings, {"analysis": {}}, root, None, batch, lambda _: None))
    assert result["status"] == "BLOCKED", result
    assert "Clarify" in result["requirement_results"][0]["diagnostics"][0]
    assert result["functional_report"]["oracle_after"] == review.oracle
    assert set(p.name for p in root.iterdir()) == {"panel.ui", "app.pro"}


def test_inference_coverage_is_independent_of_execution(project):
    from dna.llm.exceptions import ModelUnavailableError

    root, path = project
    path.write_text("id,description\na,Unclear\nb,Inspect\nc,Verify\n")
    inputs = load_requirements(path)
    facts = desktop.capabilities(root)
    settings = Settings()
    provider = Mock()
    gateway = ModelGateway(settings, provider)
    offline = propose(inputs, facts, settings, False, gateway=gateway)
    assert len(offline.analysis) == 3 and offline.calls == 0
    assert all(o.analysis_status == "MODEL_UNAVAILABLE" for o in offline.analysis)
    provider.generate_structured.side_effect = ModelUnavailableError("private data")
    failed = propose(inputs, facts, settings, True, gateway=gateway)
    assert failed.calls == 1 and not failed.proposals
    assert all(
        o.analysis_status == "MODEL_UNAVAILABLE" and o.model_calls == 1 for o in failed.analysis
    )
    assert "private data" not in failed.model_dump_json()

    def respond(request):
        row = dict(row=2, intent="interaction", needs_clarification=False)
        return ModelResponse(
            request_id=request.request_id,
            model=settings.llm_model,
            complete=True,
            content=json.dumps({"results": [row, row, {**row, "row": 4}]}),
        )

    provider.generate_structured.side_effect = respond
    partial = propose(inputs, facts, settings, True, gateway=gateway)
    assert [o.analysis_status for o in partial.analysis] == [
        "INVALID_RESPONSE",
        "INVALID_RESPONSE",
        "COMPLETED",
    ]
    assert not partial.proposals
    assert all(not item.assertions for item in resolve(partial, inputs, facts).values())


def test_coverage_respects_gateway_budget_and_detects_wrong_model(project):
    root, path = project
    path.write_text("id,description\n" + "".join(f"{i},Review status\n" for i in range(10)))
    settings = Settings(llm_max_calls_per_batch=1)
    provider = Mock()
    provider.generate_structured.side_effect = lambda request: ModelResponse(
        request_id=request.request_id, model="unapproved", complete=True, content='{"results":[]}'
    )
    review = propose(
        load_requirements(path),
        desktop.capabilities(root),
        settings,
        True,
        gateway=ModelGateway(settings, provider),
    )
    assert (
        len(review.analysis) == 10 and provider.generate_structured.call_count == review.calls == 1
    )
    assert review.analysis[0].analysis_status == "INVALID_RESPONSE"
    assert review.analysis[-1].analysis_status == "LIMIT"
    assert not any(o.finding for o in review.analysis)
