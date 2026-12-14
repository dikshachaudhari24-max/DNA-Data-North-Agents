"""Exercise production requirement analysis and Qwen desktop proposal generation."""

import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.core.config import Settings
from dna.planning.desktop import propose
from dna.requirements.loader import load_requirements
from dna.services.desktop import capabilities, inspect_project_runtime


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--requirements", required=True, type=Path)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--pid", type=int)
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    settings = Settings()
    facts = capabilities(root)
    runtime = None
    runtime_error = None
    if args.pid:
        try:
            runtime = inspect_project_runtime(root, args.pid)
        except (OSError, ValueError) as exc:
            runtime_error = str(exc)
    facts["application_context"] = build_application_context(root, facts, runtime)
    facts["context_process_id"] = args.pid if runtime is not None else None
    review = propose(
        load_requirements(args.requirements.resolve(strict=True)),
        facts,
        settings,
        True,
        args.prompt,
        allow_proposals=True,
    )
    print(
        json.dumps(
            {
                "provider": "ollama",
                "model": settings.llm_model,
                "source_fingerprint": review.source,
                "requirements_fingerprint": review.oracle,
                "analysis_calls": review.analysis_calls,
                "proposal_calls": review.calls - review.analysis_calls,
                "proposal_ids": sorted(review.proposals),
                "blocked": review.blocked,
                "context_diagnostics": review.context_diagnostics,
                "review_fingerprint": review.normalized_hash,
                "application_context_fingerprint": review.application_context_fingerprint,
                "runtime_error": runtime_error,
                "proposal_diagnostics": review.proposal_diagnostics,
                "acceptance": {
                    "accepted": len(review.proposals),
                    "requirements": len(review.analysis),
                    "rejected_or_unplanned": len(review.analysis) - len(review.proposals),
                },
                "compiled_proposals": {
                    key: value.model_dump(mode="json") for key, value in review.proposals.items()
                },
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
