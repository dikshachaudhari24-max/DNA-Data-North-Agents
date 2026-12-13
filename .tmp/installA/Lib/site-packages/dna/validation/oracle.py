import hashlib
import json
from pathlib import Path

from dna.core.exceptions import ProjectInspectionError
from dna.security.integrity import fingerprint
from dna.testing.test_ir import TestPlan, load_test_plan


def canonical_plan(plan: TestPlan) -> bytes:
    return json.dumps(
        plan.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


def oracle_fingerprint(plan: TestPlan) -> str:
    return hashlib.sha256(canonical_plan(plan)).hexdigest()


def load_protected_plan(path: Path) -> tuple[TestPlan, str, dict[str, str]]:
    try:
        plan = load_test_plan(path)
    except (OSError, ValueError) as exc:
        raise ProjectInspectionError(f"Unable to load valid Test IR: {exc}") from exc
    return plan, oracle_fingerprint(plan), fingerprint(path.parent)


def verify_protected_plan(path: Path, expected: str) -> bool:
    try:
        current = load_test_plan(path)
    except (OSError, ValueError):
        return False
    return oracle_fingerprint(current) == expected
