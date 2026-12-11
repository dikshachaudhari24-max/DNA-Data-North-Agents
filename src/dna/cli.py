import argparse
import json
import sys
from pathlib import Path

from dna import __version__
from dna.core.config import load_settings
from dna.core.exceptions import DNAError
from dna.environment.detector import detect_environment
from dna.project.inspector import inspect_project
from dna.project.ui_parser import parse_ui
from dna.security.integrity import snapshot, verify
from dna.security.path_guard import ensure_within
from dna.workspace.manager import WorkspaceManager


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dna", description="Data North Agents Phase 1 tools")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Detect local development tools")
    for name in ("inspect", "widgets"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--project", type=Path, required=True)
        cmd.add_argument("--json", action="store_true", dest="as_json")
    workspace = commands.add_parser("workspace").add_subparsers(dest="action", required=True)
    workspace.add_parser("create")
    integrity = commands.add_parser("integrity").add_subparsers(dest="action", required=True)
    snap = integrity.add_parser("snapshot")
    snap.add_argument("--project", type=Path, required=True)
    snap.add_argument("--baseline", type=Path)
    check = integrity.add_parser("verify")
    check.add_argument("--project", type=Path, required=True)
    check.add_argument("--baseline", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings()
        if args.command == "doctor":
            report = detect_environment(settings).to_dict()
            print(json.dumps(report, indent=2))
            return (
                0
                if all(t["status"] == "installed" for t in report["tools"] if t["required"])
                else 1
            )
        if args.command == "inspect":
            result = inspect_project(args.project, settings.inspection_exclusions).to_dict()
            if args.as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"{result['classification']}: {result['root']}")
                for group, files in result["files"].items():
                    if files:
                        print(f"{group}: {', '.join(files)}")
            return 0
        if args.command == "widgets":
            inventory = inspect_project(args.project, settings.inspection_exclusions)
            widgets = [
                w for ui in inventory.files["ui"] for w in parse_ui(args.project / ui).widgets
            ]
            widget_data = [
                {
                    "object_name": w.object_name,
                    "class_name": w.class_name,
                    "text": w.text,
                    "parent": w.parent,
                    "ui_file": w.ui_file,
                }
                for w in widgets
            ]
            print(
                json.dumps(widget_data, ensure_ascii=False, indent=2)
                if args.as_json
                else "\n".join(
                    f"{w['object_name']} ({w['class_name']}): {w['text'] or ''}"
                    for w in widget_data
                )
            )
            return 0
        if args.command == "workspace":
            ws = WorkspaceManager(settings.workspace_dir).create()
            print(json.dumps({"run_id": ws.run_id, "path": str(ws.path)}))
            return 0
        if args.command == "integrity" and args.action == "snapshot":
            baseline = (
                args.baseline
                or settings.report_dir / f"integrity-{args.project.resolve().name}.json"
            )
            baseline = ensure_within(baseline, settings.report_dir, settings.workspace_dir)
            data = snapshot(args.project, baseline)
            print(json.dumps({"baseline": str(baseline.resolve()), "files": len(data)}))
            return 0
        if args.command == "integrity":
            report = verify(args.project, args.baseline)
            print(json.dumps(report, indent=2))
            return 0 if report["ok"] else 2
    except (DNAError, OSError, ValueError) as exc:
        print(f"dna: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
