from pathlib import Path

from dna.analysis.desktop import inspect_project


def test_ui_inventory_retains_metadata_and_duplicate_names(tmp_path: Path):
    (tmp_path / "app.pro").write_text("QT += widgets\n")
    (tmp_path / "first.ui").write_text(
        '<ui><widget class="QMainWindow" name="First">'
        '<widget class="QWidget" name="panel"><layout class="QVBoxLayout" name="layout">'
        '<item><widget class="QPushButton" name="submitButton">'
        '<property name="text"><string>Send</string></property>'
        '<property name="accessibleName"><string>Submit form</string></property>'
        '<property name="placeholderText"><string>Type here</string></property>'
        "</widget></item></layout></widget></widget></ui>"
    )
    (tmp_path / "second.ui").write_text(
        '<ui><widget class="QDialog" name="Second"><widget class="QPushButton" '
        'name="submitButton"/></widget></ui>'
    )
    facts = inspect_project(tmp_path)
    assert facts["selectors"]["submitButton"] == "ambiguous"
    entries = [c for c in facts["control_inventory"] if c["object_name"] == "submitButton"]
    assert len(entries) == 2
    first = next(c for c in entries if c["source_file"] == "first.ui")
    assert first["qt_class"] == "QPushButton"
    assert first["declared_text"] == "Send"
    assert first["accessible_name"] == "Submit form"
    assert first["placeholder_text"] == "Type here"
    assert first["parent"] == "panel"
    assert first["hierarchy"] == ["First", "panel", "submitButton"]
    assert first["owning_window"] == "First"
    second = next(c for c in entries if c["source_file"] == "second.ui")
    assert second["declared_text"] is None
    assert second["hierarchy"] == ["Second", "submitButton"]
