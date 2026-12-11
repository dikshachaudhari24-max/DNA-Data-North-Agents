import json
from pathlib import Path

from dna.security.path_guard import ensure_within
from dna.testing.models import TestRun


def write_json_report(run: TestRun, workspace: Path) -> Path:
    reports = ensure_within(workspace / "reports", workspace)
    reports.mkdir(parents=True, exist_ok=True)
    destination = ensure_within(reports / "report.json", workspace)
    destination.write_text(
        json.dumps(run.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return destination
