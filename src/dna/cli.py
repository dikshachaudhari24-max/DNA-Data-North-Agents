import argparse
import json
import sys
from pathlib import Path

from dna import __version__
from dna.core.config import load_settings
from dna.core.exceptions import DNAError
from dna.environment.detector import detect_environment
from dna.intelligence.planner import AIRequirementPlanner
from dna.llm.gateway import ModelGateway
from dna.project.capabilities import QT_TEST_CAPABILITIES
from dna.project.inspector import inspect_project
from dna.project.profiler import profile_project
from dna.project.ui_parser import parse_ui
from dna.reporting.console_reporter import render_console
from dna.requirements.loader import load_requirements
from dna.requirements.service import execute_requirements, generate_plan
from dna.security.integrity import snapshot, verify
from dna.security.path_guard import ensure_within
from dna.testing.engine import TestingEngine
from dna.testing.models import RunStatus
from dna.testing.suite_loader import list_suites, load_suite
from dna.testing.test_ir import load_test_plan
from dna.validation.oracle import oracle_fingerprint
from dna.workspace.manager import WorkspaceManager


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dna", description="Data North Agents")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Detect local development tools")
    profile = commands.add_parser("profile", help="Create a deterministic application profile")
    profile.add_argument("--project", type=Path, required=True)
    profile.add_argument("--override", type=Path)
    profile.add_argument("--output", type=Path)
    commands.add_parser("capabilities", help="List implemented adapter capabilities")
    adapters = commands.add_parser("adapters").add_subparsers(dest="action", required=True)
    adapters.add_parser("list")
    plans = commands.add_parser("plan").add_subparsers(dest="action", required=True)
    validate_plan = plans.add_parser("validate")
    validate_plan.add_argument("--file", type=Path, required=True)
    generate = plans.add_parser("generate", help="Generate Test IR from structured requirements")
    generate.add_argument("--project", type=Path, required=True)
    generate.add_argument("--requirements", type=Path, required=True)
    generate.add_argument("--phase")
    generate.add_argument("--module")
    generate.add_argument("--requirement-id", action="append", default=[])
    generate.add_argument("--priority")
    generate.add_argument("--group")
    generate.add_argument("--mapping", type=Path)
    generate.add_argument("--planner", choices=("auto", "ai", "deterministic"), default="auto")
    reqs = commands.add_parser("requirements").add_subparsers(dest="action", required=True)
    for req_action in ("validate", "inspect"):
        req_cmd = reqs.add_parser(req_action)
        req_cmd.add_argument("--file", type=Path, required=True)
        req_cmd.add_argument(
            "--mapping", type=Path, help="JSON map of source column names to canonical names"
        )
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
    suites = commands.add_parser("suites").add_subparsers(dest="action", required=True)
    suites.add_parser("list")
    suite_info = suites.add_parser("inspect")
    suite_info.add_argument("--suite", required=True)
    test = commands.add_parser(
        "test", help="Build and execute trusted or requirement-driven Qt tests"
    )
    test.add_argument("--project", type=Path, required=True)
    selector = test.add_mutually_exclusive_group(required=False)
    selector.add_argument("--suite")
    selector.add_argument("--plan", type=Path)
    selector.add_argument("--requirements", type=Path)
    test.add_argument("--module")
    test.add_argument("--phase")
    test.add_argument("--requirement-id", action="append", default=[])
    test.add_argument("--priority")
    test.add_argument("--group")
    test.add_argument("--mapping", type=Path)
    test.add_argument("--planner", choices=("auto", "ai", "deterministic"), default="auto")
    test.add_argument("--profile-override", type=Path)
    test.add_argument("--json", action="store_true", dest="as_json")
    report = commands.add_parser("report", help="Retrieve a previous testing report")
    report.add_argument("--run-id", required=True)
    report.add_argument("--build", action="store_true", help="Show build logs and diagnostics")
    report.add_argument(
        "--requirements", action="store_true", help="Show the requirement traceability report"
    )
    model = commands.add_parser("model", help="Check local Qwen inference")
    model_subcommands = model.add_subparsers(dest="action", required=True)
    model_subcommands.add_parser("status")
    model_subcommands.add_parser("test")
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
        if args.command == "model":
            if args.action == "status":
                status = ModelGateway(settings).status()
                print(json.dumps(status.model_dump(mode="json"), indent=2))
                return 0 if status.model_available else 2
            result = AIRequirementPlanner(settings).test_inference()
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "profile":
            profile_data = profile_project(args.project, args.override)
            payload = profile_data.model_dump(mode="json")
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(json.dumps(payload, indent=2))
            return 0
        if args.command == "capabilities" or args.command == "adapters":
            print(json.dumps([QT_TEST_CAPABILITIES.model_dump(mode="json")], indent=2))
            return 0
        if args.command == "plan":
            if args.action == "generate":
                mapping = (
                    json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
                )
                output = generate_plan(
                    args.project,
                    args.requirements,
                    settings,
                    phase=args.phase,
                    module=args.module,
                    requirement_ids=tuple(args.requirement_id),
                    priority=args.priority,
                    group=args.group,
                    column_mapping=mapping,
                    planner=args.planner,
                )
                print(json.dumps(output, indent=2, ensure_ascii=False))
                return 0 if output["test_plan"] else 3
            plan = load_test_plan(args.file)
            print(
                json.dumps(
                    {
                        "valid": True,
                        "plan_id": plan.plan_id,
                        "schema_version": plan.schema_version,
                        "tests": len(plan.tests),
                        "execution_order": plan.topological_order(),
                        "oracle_fingerprint": oracle_fingerprint(plan),
                    },
                    indent=2,
                )
            )
        if args.command == "requirements":
            mapping = json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
            loaded = load_requirements(args.file, column_mapping=mapping)
            output = loaded.to_dict()
            output["summary"] = {
                "total": len(loaded.requirements),
                "invalid": sum(item.status.value == "INVALID" for item in loaded.requirements),
                "unsupported": sum(
                    item.status.value == "UNSUPPORTED" for item in loaded.requirements
                ),
                "incomplete": sum(
                    item.status.value == "INCOMPLETE" for item in loaded.requirements
                ),
                "executable_candidates": sum(
                    item.status.value == "EXECUTABLE" for item in loaded.requirements
                ),
            }
            print(json.dumps(output, indent=2, ensure_ascii=False))
            return 0
        if args.command == "suites":
            if args.action == "list":
                print(json.dumps(list_suites(settings.test_suite_dir), indent=2))
                return 0
            suite = load_suite(args.suite, settings.test_suite_dir)
            print(
                json.dumps(
                    {
                        "manifest": suite.manifest.model_dump(mode="json"),
                        "fingerprints": suite.fingerprints,
                        "source": str(suite.source_path),
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "test":
            if not args.suite and not args.plan and not args.requirements:
                raise ValueError("Select exactly one of --suite, --plan, or --requirements")
            if args.requirements:
                mapping = (
                    json.loads(args.mapping.read_text(encoding="utf-8")) if args.mapping else None
                )
                report = execute_requirements(
                    args.project,
                    args.requirements,
                    settings,
                    phase=args.phase,
                    module=args.module,
                    requirement_ids=tuple(args.requirement_id),
                    priority=args.priority,
                    group=args.group,
                    column_mapping=mapping,
                    planner=args.planner,
                )
                print(json.dumps(report, indent=2, ensure_ascii=False))
                statuses = {item["status"] for item in report["requirement_results"]}
                return (
                    1
                    if "FAIL" in statuses
                    else (3 if statuses & {"BLOCKED", "ERROR", "UNRESOLVED", "NOT_RUN"} else 0)
                )
            if args.suite and args.profile_override:
                raise ValueError("--profile-override is available only with --plan")
            engine = TestingEngine(settings)
            run = (
                engine.run_plan(args.project, args.plan, args.module, args.profile_override)
                if args.plan
                else engine.run(args.project, args.suite, args.module)
            )
            if args.as_json:
                print(json.dumps(run.model_dump(mode="json"), indent=2, ensure_ascii=False))
            else:
                print(render_console(run))
            if run.run_status == RunStatus.INTEGRITY_VIOLATION:
                return 4
            if run.run_status == RunStatus.FUNCTIONAL_FAILURES:
                return 1
            if run.run_status != RunStatus.COMPLETED or run.summary.skipped or run.summary.not_run:
                return 3 if run.run_status not in {RunStatus.PREFLIGHT_FAILED} else 2
            return 0
        if args.command == "report":
            manager = WorkspaceManager(settings.workspace_dir)
            workspace = manager.resolve(args.run_id)
            report_path = ensure_within(
                workspace / "reports" / "report.json", settings.workspace_dir
            )
            report_data = json.loads(report_path.read_text(encoding="utf-8"))
            if args.requirements:
                requirement_report = ensure_within(
                    workspace / "reports" / "requirement_report.json", settings.workspace_dir
                )
                if not requirement_report.is_file():
                    raise ValueError(f"Run has no requirement report: {args.run_id}")
                print(requirement_report.read_text(encoding="utf-8"))
            elif args.build:
                print(
                    json.dumps(
                        {
                            "build": report_data.get("build"),
                            "artifacts": report_data.get("artifacts"),
                        },
                        indent=2,
                    )
                )
            else:
                print(json.dumps(report_data, indent=2, ensure_ascii=False))
            return 0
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
        if getattr(args, "as_json", False):
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"dna: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
