import hashlib
import json
import re
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from dna.core.config import Settings
from dna.core.exceptions import (
    CommandExecutionError,
    CommandTimeoutError,
    DNAError,
    ProjectInspectionError,
)
from dna.environment.detector import detect_environment
from dna.project.inspector import inspect_project
from dna.project.profiler import profile_project
from dna.results.aggregator import aggregate
from dna.results.validator import validate_results
from dna.security.integrity import fingerprint
from dna.security.path_guard import ensure_within
from dna.testing.adapters.qt_test import QtTestAdapter
from dna.testing.interfaces import TestingAdapter
from dna.testing.ir_codegen import generate_qt_test_source, plan_suite
from dna.testing.models import (
    BuildResult,
    BuildStatus,
    LoadedSuite,
    RunStatus,
    TestResult,
    TestRun,
    TestStatus,
)
from dna.testing.registry import AdapterRegistry
from dna.testing.suite_loader import load_suite
from dna.testing.test_ir import WidgetSelector, load_test_plan
from dna.validation.observations import Observation
from dna.validation.oracle import oracle_fingerprint
from dna.workspace.manager import WorkspaceManager


def _toolchain(
    settings: Settings,
    adapter: object | None = None,
    event_callback: Callable[[str, str, str], None] | None = None,
) -> dict[str, str | None]:
    if event_callback:
        event_callback("toolchain_check", "started", "Git and Qt toolchain discovery started")
    report = detect_environment(settings, event_callback=event_callback)
    set_profile = getattr(adapter, "set_toolchain_profile", None)
    if callable(set_profile):
        set_profile(report.toolchain)
    tools = {tool.name: tool for tool in report.tools}
    result = {
        "git_version": tools["git"].version,
        "qmake_path": tools["qmake (Qt framework version)"].path,
        "qt_version": tools["qmake (Qt framework version)"].version,
        "qt_installation": tools["Qt installation"].path,
        "compiler_path": tools["g++"].path,
        "compiler_version": tools["g++"].version,
        "make_path": tools["mingw32-make"].path,
        "make_version": tools["mingw32-make"].version,
        "validation_status": report.toolchain.validation_status if report.toolchain else None,
    }
    if event_callback:
        git = tools["git"]
        qmake = tools["qmake (Qt framework version)"]
        event_callback(
            "toolchain_check",
            "completed",
            f"Toolchain check finished: git={git.status}, qmake={qmake.status}, "
            f"validation={result['validation_status']}",
        )
    return result


def _blocked(
    suite: LoadedSuite, message: str, status: TestStatus = TestStatus.BLOCKED
) -> tuple[TestResult, ...]:
    return tuple(
        TestResult(
            test_id=case.test_id,
            name=case.name,
            function=case.function,
            status=status,
            module=case.module,
            expected=case.expected,
            failure_message=message,
        )
        for case in suite.manifest.test_cases
    )


class TestingEngine:
    def __init__(
        self,
        settings: Settings | None = None,
        adapters: AdapterRegistry | None = None,
        event_callback: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.registry = self.settings.test_suite_dir
        self.workspace_manager = WorkspaceManager(self.settings.workspace_dir)
        self.adapters = adapters or AdapterRegistry()
        self.event_callback = event_callback
        if adapters is None:
            self.adapters.register(QtTestAdapter(self.settings))

    def _in_place_adapter(self, adapter_id: str) -> TestingAdapter:
        adapter = self.adapters.get(adapter_id)
        if isinstance(adapter, QtTestAdapter):
            raise ProjectInspectionError(
                "The legacy Qt Test adapter requires persistent source staging. "
                "Use the dashboard with an already running interactive application."
            )
        return adapter

    def run_plan(
        self,
        project: Path,
        plan_path: Path,
        module: str | None = None,
        profile_override: Path | None = None,
    ) -> TestRun:
        """Compile a validated plan into the trusted generic Qt Test harness."""
        plan = load_test_plan(plan_path)
        oracle_hash = oracle_fingerprint(plan)
        if module is not None:
            all_tests = {item.test_id: item for item in plan.tests}
            selected = {item.test_id for item in plan.tests if item.module == module}
            if not selected:
                raise ProjectInspectionError(f"Test plan has no tests for module: {module}")
            pending = list(selected)
            while pending:
                for dependency in all_tests[pending.pop()].depends_on:
                    if dependency not in selected:
                        selected.add(dependency)
                        pending.append(dependency)
            by_id = {item.test_id: item for item in plan.tests}
            ordered = [test_id for test_id in plan.topological_order() if test_id in selected]
            plan = plan.model_copy(update={"tests": tuple(by_id[test_id] for test_id in ordered)})
        self._in_place_adapter(QtTestAdapter.adapter_id)
        profile = profile_project(project, profile_override)
        profile_fingerprints = profile.fingerprints
        profile_hash = hashlib.sha256(
            json.dumps(profile.model_dump(mode="json"), sort_keys=True).encode("utf-8")
        ).hexdigest()
        cpp = generate_qt_test_source(plan, profile)
        plan_slug = re.sub(r"[^a-z0-9_-]+", "_", plan.plan_id.lower()).strip("_") or "run"
        suite_id = f"plan_{plan_slug[:24]}_{uuid4().hex[:8]}"
        scratch = (self.settings.workspace_dir / ".plans").resolve()
        scratch.mkdir(parents=True, exist_ok=True)
        generated_suite = ensure_within(scratch / suite_id, scratch)
        generated_suite.mkdir(parents=True)
        try:
            source_name = "generated_plan.cpp"
            (generated_suite / source_name).write_text(cpp, encoding="utf-8")
            suite = plan_suite(plan, suite_id, source_name)
            (generated_suite / "suite.json").write_text(
                json.dumps(suite.model_dump(mode="json"), indent=2), encoding="utf-8"
            )
            (generated_suite / "plan.json").write_text(
                json.dumps(plan.model_dump(mode="json"), ensure_ascii=False), encoding="utf-8"
            )
            loaded_suite = LoadedSuite(
                manifest=suite,
                root=generated_suite,
                source_path=generated_suite / source_name,
                fingerprints=fingerprint(generated_suite, ()),
            )
            run = self.run(project, suite_id, suite_override=loaded_suite)
            run = run.model_copy(
                update={
                    "suite_id": plan.plan_id,
                    "suite_version": plan.version,
                    "oracle_fingerprint": oracle_hash,
                    "oracle_integrity": "verified",
                    "selected_module": module,
                }
            )
            try:
                plan_after = load_test_plan(plan_path)
                oracle_ok = oracle_fingerprint(plan_after) == oracle_hash
            except (OSError, ValueError):
                oracle_ok = False
            if not oracle_ok:
                run = run.model_copy(
                    update={
                        "run_status": RunStatus.INTEGRITY_VIOLATION,
                        "oracle_integrity": "violation",
                        "diagnostics": (
                            *run.diagnostics,
                            "Protected Test IR changed during execution",
                        ),
                    }
                )
            profile_after = profile_project(project, profile_override)
            profile_after_hash = hashlib.sha256(
                json.dumps(profile_after.model_dump(mode="json"), sort_keys=True).encode("utf-8")
            ).hexdigest()
            application_ok = (
                fingerprint(project.resolve(strict=True)) == profile_fingerprints
                and profile_hash == profile_after_hash
            )
            if not application_ok:
                run = run.model_copy(
                    update={
                        "run_status": RunStatus.INTEGRITY_VIOLATION,
                        "source_integrity": "violation",
                        "diagnostics": (
                            *run.diagnostics,
                            "Application source changed after profiling or during execution",
                        ),
                    }
                )
            metadata_path = run.workspace / "metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata.update(
                {
                    "plan_id": plan.plan_id,
                    "plan_version": plan.version,
                    "plan_fingerprint": oracle_hash,
                    "selected_module": module,
                }
            )
            metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            from dna.reporting.json_reporter import write_json_report

            write_json_report(run, run.workspace)
            return run
        finally:
            shutil.rmtree(ensure_within(generated_suite, scratch))

    def run(
        self,
        project: Path,
        suite_id: str,
        module: str | None = None,
        suite_override: LoadedSuite | None = None,
    ) -> TestRun:
        started = datetime.now(UTC)
        run_id = f"run_{uuid4().hex}"
        target = project.resolve(strict=True)
        if not target.is_dir():
            raise ProjectInspectionError(f"Project path is not a directory: {project}")
        suite = suite_override or load_suite(suite_id, self.registry)
        if module is not None:
            all_cases = {case.test_id: case for case in suite.manifest.test_cases}
            selected = {case.test_id for case in all_cases.values() if case.module == module}
            if not selected:
                raise ProjectInspectionError(f"Suite has no tests for module: {module}")
            pending = list(selected)
            while pending:
                case_id = pending.pop()
                for dependency in all_cases[case_id].depends_on:
                    if dependency not in selected:
                        selected.add(dependency)
                        pending.append(dependency)
            ordered_ids: list[str] = []
            visited: set[str] = set()

            def visit(case_id: str) -> None:
                if case_id in visited:
                    return
                for dependency in all_cases[case_id].depends_on:
                    visit(dependency)
                visited.add(case_id)
                ordered_ids.append(case_id)

            for case_id in selected:
                visit(case_id)
            suite = suite.model_copy(
                update={
                    "manifest": suite.manifest.model_copy(
                        update={"test_cases": tuple(all_cases[item] for item in ordered_ids)}
                    )
                }
            )
        adapter = self._in_place_adapter(suite.manifest.adapter)
        started_fingerprints = fingerprint(target, self.settings.inspection_exclusions)
        suite_fingerprints = dict(suite.fingerprints)
        workspace = self.workspace_manager.create()
        # Use a caller-visible stable id in reports and workspace metadata.
        run_id = workspace.run_id
        for child in ("application_snapshot", "reports"):
            (workspace.path / child).mkdir(exist_ok=True)
        toolchain = _toolchain(self.settings, adapter, self.event_callback)
        metadata = {
            "run_id": run_id,
            "project": str(target),
            "suite_id": suite.manifest.suite_id,
            "suite_version": suite.manifest.version,
            "source_baseline": started_fingerprints,
            "suite_baseline": suite_fingerprints,
            "started_at": started.isoformat(),
        }
        metadata_path = ensure_within(workspace.path / "metadata.json", workspace.path)
        metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

        build = BuildResult(
            status=BuildStatus.NOT_RUN,
            stage="preflight",
            working_directory=workspace.path / "build",
        )
        results: tuple[TestResult, ...] = ()
        diagnostics: list[str] = []
        execution_code: int | None = None
        execution_duration: float | None = None
        execution_status = "not_run"
        app_snapshot_fingerprints: dict[str, str] = {}
        suite_snapshot_fingerprints: dict[str, str] = {}
        parsed = None
        run_status = RunStatus.PREFLIGHT_FAILED
        try:
            inventory = inspect_project(target, self.settings.inspection_exclusions)
            adapter.validate_compatibility(inventory, suite.manifest)
            project_file = adapter.prepare(target, inventory, suite, workspace.path)
            app_root = workspace.path / "application_snapshot"
            app_snapshot_fingerprints = fingerprint(app_root, ())
            suite_snapshot_fingerprints = fingerprint(workspace.path / "generated", ())
            metadata["application_snapshot_fingerprints"] = app_snapshot_fingerprints
            metadata["suite_workspace_fingerprints"] = suite_snapshot_fingerprints
            metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            copied_suite = workspace.path / "generated" / suite.source_path.name
            if fingerprint(suite.root, ()) != suite_fingerprints:
                raise ProjectInspectionError(
                    "Trusted suite source changed during workspace preparation"
                )
            if (
                not copied_suite.is_file()
                or copied_suite.read_bytes() != suite.source_path.read_bytes()
            ):
                raise ProjectInspectionError(
                    "Trusted test source copy does not match the registered suite"
                )

            if self.event_callback:
                self.event_callback("build", "started", "qmake and MinGW build started")
            build = adapter.build(project_file, workspace.path)
            if self.event_callback:
                self.event_callback(
                    "build",
                    "completed" if build.status == BuildStatus.SUCCESS else "failed",
                    f"Build status={build.status.value}; stage={build.stage}; "
                    f"duration_ms={(build.duration_seconds or 0) * 1000:.1f}",
                )
            if build.status != BuildStatus.SUCCESS or build.executable is None:
                reason = (
                    f"Build {build.status.value} during {build.stage}: "
                    f"{build.diagnostic_classification or 'see build log'}"
                )
                results = _blocked(suite, reason)
                diagnostics.append(reason)
                run_status = (
                    RunStatus.CONFIGURATION_FAILED
                    if build.stage in {"preflight", "qmake"}
                    else RunStatus.BUILD_FAILED
                )
            else:
                xml_path = workspace.path / "results" / "qt-test-results.xml"
                execution_code = -1
                execution_duration = 0.0
                try:
                    if self.event_callback:
                        self.event_callback("qt_test", "started", "Qt Test execution started")
                    execute_options = (
                        {
                            "extra_environment": {
                                "DNA_PLAN_PATH": str(
                                    workspace.path / "generated" / "dna_test_plan.json"
                                )
                            }
                        }
                        if suite.manifest.execution_mode == "test_ir_runtime"
                        else {}
                    )
                    execution_code, stdout, stderr, execution_duration = adapter.execute(
                        build.executable,
                        workspace.path,
                        xml_path,
                        min(self.settings.test_timeout_seconds, suite.manifest.timeout_seconds),
                        tuple(dict.fromkeys(case.function for case in suite.manifest.test_cases)),
                        **execute_options,
                    )
                    execution_status = "completed" if execution_code == 0 else "nonzero_exit"
                except CommandTimeoutError as exc:
                    stdout, stderr = exc.stdout, exc.stderr or str(exc)
                    execution_status = "timeout"
                    diagnostics.append(str(exc))
                except CommandExecutionError as exc:
                    stdout, stderr = "", str(exc)
                    execution_status = "error"
                    diagnostics.append(str(exc))
                if self.event_callback:
                    self.event_callback(
                        "qt_test",
                        "completed" if execution_status == "completed" else "failed",
                        f"Qt Test process status={execution_status}; exit={execution_code}; "
                        f"duration_ms={(execution_duration or 0) * 1000:.1f}",
                    )
                (workspace.path / "logs" / "qt-test.stdout.log").write_text(
                    stdout, encoding="utf-8"
                )
                (workspace.path / "logs" / "qt-test.stderr.log").write_text(
                    stderr, encoding="utf-8"
                )
                parse_error = None
                if self.event_callback:
                    self.event_callback(
                        "result_parsing", "started", "Qt Test result parsing started"
                    )
                if xml_path.is_file():
                    try:
                        parsed = adapter.parse(xml_path, suite.manifest, stdout, stderr)
                    except DNAError as exc:
                        parse_error = str(exc)
                        diagnostics.append(parse_error)
                else:
                    parse_error = "Qt Test did not produce a result XML file"
                    diagnostics.append(parse_error)
                execution_error = parse_error
                if execution_status in {"timeout", "error"}:
                    execution_error = execution_error or stderr
                if parsed and not parsed.completed:
                    execution_error = (
                        execution_error
                        or "Qt Test XML does not contain cleanupTestCase completion evidence"
                    )
                    execution_status = "incomplete"
                if parsed and parsed.lifecycle_failures:
                    execution_error = execution_error or "Qt Test lifecycle operation failed"
                    execution_status = "lifecycle_failure"
                if parsed and parsed.diagnostics:
                    execution_error = (
                        execution_error or "Qt Test reported functions outside the registered suite"
                    )
                    execution_status = "unexpected_results"
                if (
                    execution_code not in (None, 0)
                    and parsed
                    and not any(item.status == TestStatus.FAIL for item in parsed.functions)
                ):
                    execution_error = (
                        execution_error
                        or f"Qt Test exited with code {execution_code} without "
                        "functional failure evidence"
                    )
                    execution_status = "abnormal_exit"
                results, validation_diagnostics = validate_results(
                    suite.manifest,
                    parsed,
                    str(xml_path) if xml_path.is_file() else None,
                    execution_error=execution_error,
                )
                if self.event_callback:
                    self.event_callback(
                        "result_parsing",
                        "completed" if parsed is not None and parse_error is None else "failed",
                        f"Result parsing completed={parsed is not None}; "
                        f"validated_results={len(results)}",
                    )
                diagnostics.extend(validation_diagnostics)
                if execution_error or not parsed:
                    run_status = RunStatus.EXECUTION_FAILED
                elif any(result.status == TestStatus.FAIL for result in results):
                    run_status = RunStatus.FUNCTIONAL_FAILURES
                elif any(
                    result.status
                    in {
                        TestStatus.ERROR,
                        TestStatus.NOT_RUN,
                        TestStatus.BLOCKED,
                        TestStatus.INCONCLUSIVE,
                    }
                    for result in results
                ):
                    run_status = RunStatus.EXECUTION_FAILED
                elif all(result.status == TestStatus.SKIPPED for result in results):
                    run_status = RunStatus.EXECUTION_FAILED
                    diagnostics.append("All planned functional tests were skipped")
                else:
                    run_status = RunStatus.COMPLETED
        except (DNAError, OSError, ValueError) as exc:
            diagnostics.append(str(exc))
            results = _blocked(suite, str(exc))
            run_status = RunStatus.PREFLIGHT_FAILED
        except KeyboardInterrupt:
            message = "Run interrupted; subprocess cleanup was attempted"
            diagnostics.append(message)
            result_xml = workspace.path / "results" / "qt-test-results.xml"
            if result_xml.is_file():
                try:
                    parsed = adapter.parse(result_xml, suite.manifest, "", "")
                    results, partial_diagnostics = validate_results(
                        suite.manifest,
                        parsed,
                        str(result_xml),
                        execution_error=message,
                    )
                    diagnostics.extend(partial_diagnostics)
                except (DNAError, OSError, ValueError):
                    results = _blocked(suite, message, TestStatus.ERROR)
            else:
                results = _blocked(suite, message, TestStatus.NOT_RUN)
            run_status = RunStatus.EXECUTION_FAILED
            execution_status = "interrupted"

        source_ok = fingerprint(target, self.settings.inspection_exclusions) == started_fingerprints
        copied_ok = (
            not app_snapshot_fingerprints
            or fingerprint(workspace.path / "application_snapshot", ()) == app_snapshot_fingerprints
        )
        suite_copy_ok = (
            not suite_snapshot_fingerprints
            or fingerprint(workspace.path / "generated", ()) == suite_snapshot_fingerprints
        )
        suite_ok = fingerprint(suite.root, ()) == suite_fingerprints and suite_copy_ok
        if not source_ok or not copied_ok:
            diagnostics.append("Application source integrity verification failed")
        if not suite_ok:
            diagnostics.append("Trusted test suite integrity verification failed")
        if not source_ok or not copied_ok or not suite_ok:
            run_status = RunStatus.INTEGRITY_VIOLATION

        summary = aggregate(results)
        modules = sorted({result.module for result in results})
        module_summary = {
            name: aggregate(tuple(result for result in results if result.module == name))
            for name in modules
        }
        completed = datetime.now(UTC)
        observations_path = workspace.path / "results" / "observations.jsonl"
        observations: list[str] = []
        cases_by_id = {case.test_id: case for case in suite.manifest.test_cases}
        for result in results:
            case = cases_by_id[result.test_id]
            if result.actual is None or case.target_object_name is None:
                continue
            item = Observation(
                observation_id=f"{run_id}:{result.test_id}:assertion",
                run_id=run_id,
                test_id=result.test_id,
                action_id="assertion",
                selector=WidgetSelector(object_name=case.target_object_name),
                property=case.target_property or "text",
                actual=result.actual,
                adapter_id=suite.manifest.adapter,
                evidence_ref=result.evidence,
            )
            observations.append(item.model_dump_json())
        observations_path.parent.mkdir(parents=True, exist_ok=True)
        observations_path.write_text(
            "\n".join(observations) + ("\n" if observations else ""), encoding="utf-8"
        )
        artifacts = {
            "workspace": str(workspace.path),
            "metadata": str(metadata_path),
            "application_snapshot": str(workspace.path / "application_snapshot"),
            "test_suite_copy": str(workspace.path / "generated" / suite.source_path.name),
            "qmake_project": str(workspace.path / "generated" / "dna_qt_tests.pro")
            if (workspace.path / "generated" / "dna_qt_tests.pro").is_file()
            else "",
            "qmake_log": str(build.qmake_log) if build.qmake_log else "",
            "build_log": str(build.build_log) if build.build_log else "",
            "stdout_log": str(workspace.path / "logs" / "qt-test.stdout.log"),
            "stderr_log": str(workspace.path / "logs" / "qt-test.stderr.log"),
            "xml": str(workspace.path / "results" / "qt-test-results.xml")
            if (workspace.path / "results" / "qt-test-results.xml").is_file()
            else "",
            "observations": str(observations_path),
        }
        artifacts["report_json"] = str(workspace.path / "reports" / "report.json")
        run = TestRun(
            run_id=run_id,
            project=target,
            suite_id=suite.manifest.suite_id,
            suite_version=suite.manifest.version,
            run_status=run_status,
            build=build,
            results=results,
            summary=summary,
            toolchain=toolchain,
            source_fingerprints=started_fingerprints,
            suite_fingerprints=suite_fingerprints,
            oracle_fingerprint=suite.fingerprints.get("suite.json"),
            oracle_integrity="verified" if suite_ok else "violation",
            pipeline_duration_seconds=(completed - started).total_seconds(),
            selected_module=module,
            module_summary=module_summary,
            workspace=workspace.path,
            source_integrity="verified" if source_ok and copied_ok else "violation",
            suite_integrity="verified" if suite_ok else "violation",
            started_at=started,
            completed_at=completed,
            execution_exit_code=execution_code,
            execution_duration_seconds=execution_duration,
            execution_status=execution_status,
            diagnostics=tuple(diagnostics),
            artifacts=artifacts,
            limitations=(
                "Tests compiled application classes in an isolated test executable; this is not "
                "black-box testing of a released binary.",
                "Application-level path controls are not an operating-system sandbox.",
            ),
        )
        from dna.reporting.json_reporter import write_json_report

        write_json_report(run, workspace.path)
        return run
