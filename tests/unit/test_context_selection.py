from dna.analysis.selection import select_context


def row(name, status="MATCHED"):
    return {
        "static": {"object_name": name, "declared_text": name},
        "runtime": {"automation_id": f"Main.{name}", "accessible_name": name},
        "runtime_candidates": [],
        "match_status": status,
        "uncertainty": [],
    }


def test_relevance_determinism_and_exclusion():
    context = {"controls": [row("saveButton"), row("cancelButton")]}
    a = select_context("click saveButton", context, context_limit=2048, output_budget=256)
    b = select_context("click saveButton", context, context_limit=2048, output_budget=256)
    assert a == b
    assert [x["static"]["object_name"] for x in a["context"]] == ["saveButton"]
    assert a["diagnostics"]["excluded_control_count"] == 1


def test_budget_exceeded_is_explicit():
    result = select_context(
        "saveButton",
        {"controls": [row("saveButton")]},
        context_limit=1024,
        output_budget=768,
        reserved_tokens=256,
    )
    assert result["diagnostics"]["budget_exceeded"]
    assert not result["context"]


def test_ambiguity_is_retained_when_budget_allows():
    controls = [row("same", "AMBIGUOUS"), row("same", "AMBIGUOUS")]
    controls[0]["runtime_candidates"] = [{"automation_id": "A.same"}]
    controls[1]["runtime_candidates"] = [{"automation_id": "A.same"}]
    result = select_context("same", {"controls": controls}, context_limit=2048, output_budget=256)
    assert len(result["context"]) == 2
    assert result["diagnostics"]["unresolved_ambiguity"]
