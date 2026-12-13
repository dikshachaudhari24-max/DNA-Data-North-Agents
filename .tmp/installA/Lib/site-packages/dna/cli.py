import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

# LangSmith is a transitive LangGraph dependency; tracing must remain local/off.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from dna import __version__
from dna.core.config import load_settings
from dna.core.exceptions import DNAError
from dna.environment.detector import detect_environment
from dna.environment.smoke import run_toolchain_smoke_test
from dna.intelligence.planner import AIRequirementPlanner
from dna.llm.gateway import ModelGateway
from dna.mcp_server.client import DNAClient
from dna.orchestration.graph import run_agent, verify_checkpoint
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
    doctor = commands.add_parser("doctor", help="Detect and validate local development tools")
    doctor.add_argument(
        "--toolchain-smoke-test",
        action="store_true",
        help="Build and run an isolated Qt Widgets smoke test",
    )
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
    agent = commands.add_parser("agent", help="Run the stateful local testing workflow")
    agent_cmds = agent.add_subparsers(dest="action", required=True)
    agent_cmds.add_parser("doctor")
    agent_run = agent_cmds.add_parser("run")
    agent_run.add_argument("--project", type=Path, required=True)
    agent_run.add_argument("--requirements", type=Path, required=True)
    agent_run.add_argument("--planner", choices=("auto", "ai", "deterministic"), default="auto")
    agent_run.add_argument("--module")
    agent_run.add_argument("--phase")
    agent_run.add_argument("--mode", choices=("requirements",), default="requirements")
    agent_status = agent_cmds.add_parser("status")
    agent_status.add_argument("--run-id", required=True)
    mcp_cmd = commands.add_parser("mcp", help="Inspect the restricted local MCP service")
    mcp_sub = mcp_cmd.add_subparsers(dest="action", required=True)
    mcp_sub.add_parser("tools")
    mcp_sub.add_parser("test")
    dashboard = commands.add_parser("dashboard", help="Open the local DNA testing dashboard")
    dashboard.add_argument("--host", default="127.0.0.1")
    dashboard.add_argument("--port", type=int, default=8765)
    dashboard.add_argument("--no-browser", action="store_true")
    dashboard.add_argument("--project", type=Path, help="Select an initial local Qt project")
    dashboard_open = commands.add_parser(
        "dashboard-open", help="Focus the local dashboard with a Qt Creator project selected"
    )
    dashboard_open.add_argument("--project", type=Path, required=True)
    dashboard_open.add_argument("--port", type=int, default=8765)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings()
        if args.command == "dashboard":
            from dna.dashboard.server import serve_dashboard

            serve_dashboard(
                settings,
                host=args.host,
                port=args.port,
                open_browser=not args.no_browser,
                project=args.project,
            )
            return 0
        if args.command == "dashboard-open":
            from dna.dashboard.launcher import open_dashboard

            open_dashboard(args.project, settings, port=args.port)
            return 0
        if args.command == "doctor":
            environment = detect_environment(settings)
            if args.toolchain_smoke_test and environment.toolchain is not None:
                environment.smoke_test = run_toolchain_smoke_test(environment.toolchain, settings)
            report = environment.to_dict()
            if args.toolchain_smoke_test and (
                environment.smoke_test is None or environment.smoke_test.status != "PASS"
            ):
                print(json.dumps(report, indent=2))
                return 2
            if environment.toolchain and environment.toolchain.validation_status in {
                "invalid",
                "blocked",
                "timeout",
                "launch_failed",
                "execution_failed",
                "incompatible",
                "unsupported",
            }:
                print(json.dumps(report, indent=2))
                return 2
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
            return 0 if result.get("status") == "PASS" else 2
        if args.command == "agent":
            if args.action == "doctor":
                from importlib.metadata import version

                async def discover_tools() -> set[str]:
                    with tempfile.TemporaryDirectory(prefix="dna-mcp-doctor-") as root:
                        probe = Path(root)
                        project = probe / "empty-project"
                        project.mkdir()
                        requirements = probe / "requirements.csv"
                        requirements.write_text("requirement_id,description\n", encoding="utf-8")
                        run_id = f"agent_{os.urandom(16).hex()}"
                        async with DNAClient(project, requirements, run_id) as client:
                            return client.tools

                model = ModelGateway(settings).status().model_dump(mode="json")
                toolchain = detect_environment(settings)
                discovered = asyncio.run(discover_tools())

                status = {
                    "langgraph": version("langgraph"),
                    "mcp": version("mcp"),
                    "local_only": settings.security_local_only,
                    "external_inference": settings.security_allow_external_inference,
                    "arbitrary_commands": settings.security_allow_arbitrary_commands,
                    "mcp_tools": sorted(discovered),
                    "mcp_connection": "verified",
                    "model_available": model["model_available"],
                    "qt_qmake_available": bool(
                        toolchain.toolchain and toolchain.toolchain.validation_status == "validated"
                    ),
                    "qt_toolchain_status": (
                        toolchain.toolchain.validation_status if toolchain.toolchain else "unknown"
                    ),
                    "native_compilation_verified": False,
                    "native_runtime_verified": False,
                    "smoke_test_requested": False,
                    "checkpoint": "atomic terminal JSON; no active-run replay",
                }
                print(json.dumps(status, indent=2))
                return 0 if model["model_available"] else 2
            if args.action == "run":
                result = asyncio.run(
                    run_agent(
                        args.project,
                        args.requirements,
                        settings,
                        planner=args.planner,
                        module=args.module,
                        phase=args.phase,
                    )
                )
                print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
                return (
                    1
                    if result["status"] == "FAIL"
                    else (3 if result["status"] != "COMPLETED" else 0)
                )
            result = verify_checkpoint(settings, args.run_id)
            print(
                json.dumps(
                    {
                        "run_id": result["run_id"],
                        "status": result["status"],
                        "stage": result["stage"],
                        "checkpoint": "verified",
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "mcp":

            async def exercise_mcp() -> tuple[set[str], dict[str, object] | None]:
                if args.action == "test":
                    project = Path("tests/fixtures/qt_greeting_app").resolve()
                    requirements = Path(
                        "tests/fixtures/requirements/greeting_natural_language.csv"
                    ).resolve()
                else:
                    temporary = tempfile.TemporaryDirectory(prefix="dna-mcp-tools-")
                    project = Path(temporary.name) / "empty-project"
                    project.mkdir()
                    requirements = Path(temporary.name) / "requirements.csv"
                    requirements.write_text("requirement_id,description\n", encoding="utf-8")
                run_id = f"agent_{os.urandom(16).hex()}"
                async with DNAClient(project, requirements, run_id) as client:
                    mcp_inventory = (
                        await client.call("inspect_application", {"run_id": run_id})
                        if args.action == "test"
                        else None
                    )
                    found_tools = client.tools
                if args.action != "test":
                    temporary.cleanup()
                return found_tools, mcp_inventory

            tools, mcp_inventory = asyncio.run(exercise_mcp())
            mcp_payload: dict[str, object] = {
                "server": "dna-local-testing",
                "transport": "stdio",
                "tools": sorted(tools),
                "connection": "verified" if args.action == "test" else "discovered",
            }
            if mcp_inventory is not None:
                mcp_payload["inspection_classification"] = mcp_inventory.get("classification")
            print(json.dumps(mcp_payload, indent=2))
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
            inspected_project = inspect_project(args.project, settings.inspection_exclusions)
            widgets = [
                w
                for ui in inspected_project.files["ui"]
                for w in parse_ui(args.project / ui).widgets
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
