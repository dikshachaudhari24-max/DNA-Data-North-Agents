from dna.analysis.selection import resolve_context_ref, select_context


def row(name, status="MATCHED"):
    return {
        "static": {"object_name": name, "declared_text": name, "qt_class": "QPushButton"},
        "runtime": {
            "automation_id": f"Main.{name}",
            "accessible_name": name,
            "control_type": "ControlType.Button",
            "supported_actions": ["click"],
        },
        "runtime_candidates": [],
        "match_status": status,
        "uncertainty": [],
    }


def test_relevance_determinism_and_exclusion():
    context = {"controls": [row("saveButton"), row("cancelButton")]}
    a = select_context("click saveButton", context, context_limit=2048, output_budget=256)
    b = select_context("click saveButton", context, context_limit=2048, output_budget=256)
    assert a == b
    assert [x["selector"] for x in a["context"]] == ["saveButton"]
    assert a["diagnostics"]["excluded_control_count"] == 1


def test_budget_exceeded_is_explicit():
    result = select_context(
        "click saveButton",
        {"controls": [row("saveButton")]},
        context_limit=1024,
        output_budget=768,
        reserved_tokens=256,
        actions=[{"action": "click", "target": "saveButton"}],
    )
    assert result["diagnostics"]["budget_exceeded"]
    assert not result["context"]


def test_ambiguity_is_retained_when_budget_allows():
    controls = [row("same", "AMBIGUOUS"), row("same", "AMBIGUOUS")]
    controls[0]["runtime_candidates"] = [{"automation_id": "A.same"}]
    controls[1]["runtime_candidates"] = [{"automation_id": "A.same"}]
    result = select_context(
        "click same", {"controls": controls}, context_limit=2048, output_budget=256
    )
    assert len(result["context"]) == 2
    assert result["diagnostics"]["unresolved_ambiguity"]


def perception_row(name, qt, label=None, runtime_text=None, status="MATCHED", **runtime_extra):
    runtime = {
        "automation_id": f"Main.panel.{name}",
        "accessible_name": runtime_text or label or "",
        "control_type": "ControlType.Text" if qt == "QLabel" else "ControlType.Button",
        "parent_automation_id": "Main.panel",
        "supported_actions": ["click"] if qt == "QPushButton" else [],
        "supported_observations": ["text"] if qt == "QLabel" else [],
        "enabled": True,
        **runtime_extra,
    }
    return {
        "static": {
            "object_name": name,
            "qt_class": qt,
            "declared_text": label,
            "owning_window": "Main",
            "parent": "panel",
        },
        "runtime": runtime,
        "runtime_candidates": [],
        "match_status": status,
        "uncertainty": [],
    }


def test_exact_labels_and_numeric_control_names_outweigh_generic_terms():
    context = {
        "controls": [
            perception_row("pushButton", "QPushButton", "Button 1"),
            perception_row("pushButton_2", "QPushButton", "Button 2"),
            perception_row("outputLabel", "QLabel", "0", "10"),
        ]
    }
    first = select_context(
        "Value 10 should be displayed when Button 1 is clicked.",
        context,
        context_limit=2048,
        output_budget=768,
        expected_value="10",
    )
    second = select_context(
        "Value 20 should be displayed when Button 2 is clicked.",
        context,
        context_limit=2048,
        output_budget=768,
        expected_value="20",
    )
    assert {row["selector"] for row in first["context"]} == {"pushButton", "outputLabel"}
    assert {row["selector"] for row in second["context"]} == {"pushButton_2", "outputLabel"}
    assert first["diagnostics"]["semantic_complete"]
    assert second["diagnostics"]["semantic_complete"]
    assert (
        first["diagnostics"]["selected_tokens_estimate"] <= first["diagnostics"]["available_tokens"]
    )


def test_expected_and_live_output_values_do_not_change_observation_identity():
    def select(current):
        context = {
            "controls": [
                perception_row("outputLabel", "QLabel", "0", current),
                perception_row("pushButton", "QPushButton", "Button 1"),
            ]
        }
        return select_context(
            "Value 10 should be displayed when Button 1 is clicked.",
            context,
            context_limit=2048,
            output_budget=768,
            expected_value="10",
        )

    matching = select("10")
    differing = select("99")
    assert [row["ref"] for row in matching["context"]] == [
        row["ref"] for row in differing["context"]
    ]
    assert [row["selector"] for row in matching["context"]] == [
        row["selector"] for row in differing["context"]
    ]
    assert all(row["label"] != "10" and row["label"] != "99" for row in matching["context"])


def test_action_and_observation_targets_are_essential_and_compact():
    source = {
        "controls": [
            perception_row("first", "QPushButton", "Button 1"),
            perception_row("second", "QPushButton", "Button 2"),
            perception_row("output", "QLabel", "Result", "10"),
            perception_row("status", "QLabel", "Status", "Ready"),
        ]
    }
    result = select_context(
        "Click Button 1 and Button 2, then observe Result.",
        source,
        context_limit=2048,
        output_budget=768,
        actions=[
            {"action": "click", "target": "Button 1"},
            {"action": "click", "target": "Button 2"},
        ],
        observation_property="text",
        observation_targets=["Result", "Status"],
    )
    assert {row["selector"] for row in result["context"]} == {"first", "second", "output", "status"}
    assert all(
        "static" not in row and "runtime" not in row and "runtime_candidates" not in row
        for row in result["context"]
    )
    assert result["diagnostics"]["semantic_complete"]
    full = resolve_context_ref(result, result["context"][0]["ref"])
    assert full in source["controls"]


def test_multiple_actions_are_inferred_without_manual_intents():
    context = {
        "controls": [
            perception_row("one", "QPushButton", "Button 1"),
            perception_row("two", "QPushButton", "Button 2"),
            perception_row("output", "QLabel", "Output"),
        ]
    }
    result = select_context(
        "Click Button 1 and click Button 2, then verify the output is displayed.",
        context,
        context_limit=2048,
        output_budget=768,
    )
    assert {row["selector"] for row in result["context"]} == {"one", "two", "output"}
    assert [item["role"] for item in result["diagnostics"]["semantic_coverage"]] == [
        "action:click",
        "action:click",
        "observation:text",
    ]


def test_duplicate_accessible_labels_preserve_all_competing_controls():
    controls = [
        perception_row("save1", "QPushButton", "Save", status="AMBIGUOUS"),
        perception_row("save2", "QPushButton", "Save", status="AMBIGUOUS"),
    ]
    result = select_context(
        "click Save",
        {"controls": controls},
        context_limit=2048,
        output_budget=256,
    )
    assert len(result["context"]) == 2
    assert result["diagnostics"]["unresolved_ambiguity"]


def test_essential_evidence_over_budget_is_explicit():
    result = select_context(
        "Value 10 should display when Button 1 is clicked.",
        {
            "controls": [
                perception_row("button", "QPushButton", "Button 1"),
                perception_row("result", "QLabel", "Result"),
            ]
        },
        context_limit=800,
        output_budget=768,
    )
    diagnostics = result["diagnostics"]
    assert diagnostics["budget_exceeded"]
    assert diagnostics["insufficient_planning_context"]
    assert not diagnostics["semantic_complete"]
    assert {item["role"].split(":")[0] for item in diagnostics["missing_required_evidence"]} == {
        "action",
        "observation",
    }
