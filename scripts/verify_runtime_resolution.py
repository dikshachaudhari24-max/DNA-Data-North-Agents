"""Read-only production planning and native target resolution. Never dispatch actions."""

import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.core.config import Settings
from dna.planning.desktop import propose, resolve
from dna.requirements.loader import load_requirements
from dna.services.desktop import _bridge, capabilities, inspect_project_runtime, unsupported
from dna.services.resolution import resolution_request


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--pid", type=int, required=True)
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    facts = capabilities(root)
    try:
        runtime = inspect_project_runtime(root, args.pid)
    except (ValueError, OSError) as exc:
        print(json.dumps({"status": "BLOCKED", "runtime_error": str(exc), "dispatched": False}))
        return
    facts["application_context"] = build_application_context(root, facts, runtime)
    facts["context_process_id"] = args.pid
    requirements = load_requirements(args.requirements)
    review = propose(requirements, facts, Settings(), True)
    identity = {k: runtime[k] for k in ("pid", "path", "stamp", "handle", "module", "major")}
    reports = []
    for item in resolve(review, requirements, facts).values():
        reason = review.blocked.get(item.requirement_id) or unsupported(item, None)
        status, detail = "BLOCKED", reason
        if not reason:
            request = resolution_request(
                facts, identity, list(item.instructions), [a["target"] for a in item.assertions]
            )
            status, detail = _bridge({**request, "resolveOnly": True})
        reports.append(
            {
                "requirement_id": item.requirement_id,
                "status": status,
                "resolution": detail,
                "independent_assertions": item.assertions,
            }
        )
    print(
        json.dumps({"runtime_error": None, "dispatched": False, "requirements": reports}, indent=2)
    )


if __name__ == "__main__":
    main()
