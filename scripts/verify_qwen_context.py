"""Exercise production requirement analysis and Qwen desktop proposal generation."""

import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.core.config import Settings
from dna.planning.desktop import propose
from dna.requirements.loader import load_requirements
from dna.services.desktop import capabilities


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--requirements", required=True, type=Path)
    parser.add_argument("--prompt", default="")
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    settings = Settings()
    facts = capabilities(root)
    facts["application_context"] = build_application_context(root, facts)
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
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
