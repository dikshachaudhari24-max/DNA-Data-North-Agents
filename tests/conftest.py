from pathlib import Path

import pytest


@pytest.fixture
def qt_project(tmp_path: Path) -> Path:
    (tmp_path / "main.cpp").write_text("int main() {}", encoding="utf-8")
    (tmp_path / "demo.pro").write_text("QT += widgets", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "form.ui").write_text(
        """<ui>
          <widget class="QWidget" name="Form">
            <widget class="QPushButton" name="button">
              <property name="text"><string>Go</string></property>
            </widget>
          </widget>
          <connections><connection>
            <sender>button</sender><signal>clicked()</signal>
            <receiver>Form</receiver><slot>close()</slot>
          </connection></connections>
        </ui>""",
        encoding="utf-8",
    )
    return tmp_path
