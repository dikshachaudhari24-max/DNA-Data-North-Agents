from dataclasses import replace
from pathlib import Path

import pytest

from dna.core.config import Settings
from dna.core.exceptions import DNAError, ProjectInspectionError
from dna.project.inspector import inspect_project
from dna.testing.adapters.qt_test import QtTestAdapter
from dna.testing.registry import AdapterRegistry
from dna.testing.suite_loader import load_suite

ROOT = Path(__file__).parents[2]


def test_qt_adapter_compatibility_gates():
    project = ROOT / "tests/fixtures/qt_calculator_app"
    inventory = inspect_project(project)
    suite = load_suite("calculator", ROOT / "tests" / "fixtures" / "native_suites")
    adapter = QtTestAdapter(Settings())
    adapter.validate_compatibility(inventory, suite.manifest)
    variants = [
        (suite.manifest.model_copy(update={"adapter": "other"}), inventory, "QtWidgets-compatible"),
        (suite.manifest.model_copy(update={"qt_major": 6}), inventory, "Qt 5 only"),
        (
            suite.manifest,
            replace(inventory, classification="Qt Quick"),
            "Unsupported project",
        ),
        (
            suite.manifest,
            replace(inventory, build_systems=[]),
            "No qmake",
        ),
        (
            suite.manifest,
            replace(inventory, files={**inventory.files, "headers": []}),
            "header files",
        ),
        (
            suite.manifest,
            replace(inventory, files={**inventory.files, "pri": ["x.pri"]}),
            ".pri imports",
        ),
    ]
    for changed_suite, changed_inventory, message in variants:
        with pytest.raises(ProjectInspectionError, match=message):
            adapter.validate_compatibility(changed_inventory, changed_suite)


def test_adapter_registry_duplicate_and_missing_ids():
    registry = AdapterRegistry()
    adapter = QtTestAdapter(Settings())
    registry.register(adapter)
    assert registry.list_ids() == ("qt_test",)
    assert registry.get("qt_test") is adapter
    with pytest.raises(DNAError, match="already registered"):
        registry.register(adapter)
    with pytest.raises(DNAError, match="No testing adapter"):
        registry.get("missing")
