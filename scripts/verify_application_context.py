"""Inspect and correlate static project and authorized runtime UI evidence."""
import argparse
import json
from pathlib import Path

from dna.analysis.context import build_application_context
from dna.services.desktop import capabilities, inspect_runtime


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",required=True,type=Path)
    parser.add_argument("--pid",required=True,type=int)
    args=parser.parse_args()
    root=args.project.resolve(strict=True)
    static=capabilities(root)
    # Runtime inspection must first be checked against this selected project's executable root.
    candidates=[]
    try:
        from dna.services.desktop import candidates as discover
        candidates=discover(root)
    except (OSError,ValueError):
        pass
    if not any(item["pid"]==args.pid for item in candidates):
        raise SystemExit("Selected process is not an authorized project candidate")
    runtime=inspect_runtime(args.pid)
    context=build_application_context(root,static,runtime)
    print(json.dumps({"project":str(root),"static_control_count":context["static_count"],
        "runtime_control_count":context["runtime_count"],"matched_count":context["matched_count"],
        "ambiguous_count":context["ambiguous_count"],"static_only_count":context["static_only_count"],
        "runtime_only_count":context["runtime_only_count"],"process_identity":context["runtime_identity"],
        "controls":context["controls"],"limitations":context["limitations"],"fingerprint":context["fingerprint"]},indent=2,ensure_ascii=False))

if __name__=="__main__": main()
