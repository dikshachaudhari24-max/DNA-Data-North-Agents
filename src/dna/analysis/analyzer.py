"""Static-first, evidence-linked Qt application and roadmap analysis."""

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from dna.analysis.models import (
    ApplicationAnalysis,
    ApplicationModule,
    DiscoveredWidget,
    DiscoverySource,
    EvidenceReference,
    ExternalResource,
    PhaseStatus,
    RequirementScope,
    ResourceKind,
    ResourceStatus,
    TestingPhase,
    TestingRoadmap,
)
from dna.core.config import Settings
from dna.pipeline.scheduler import topological_modules
from dna.project.inspector import inspect_project
from dna.project.profiler import profile_inventory
from dna.project.ui_parser import parse_ui
from dna.requirements.loader import RequirementSet

_RESOURCE_PATTERNS: dict[ResourceKind, tuple[re.Pattern[str], ...]] = {
    ResourceKind.SERIAL: (re.compile(r"QSerialPort|serial\s*port|/dev/tty|COM\d+", re.I),),
    ResourceKind.USB: (re.compile(r"libusb|QUsb|USB\s*(device|board)", re.I),),
    ResourceKind.BLUETOOTH: (re.compile(r"QBluetooth|Bluetooth|\bBLE\b", re.I),),
    ResourceKind.CAMERA: (re.compile(r"QCamera|QtMultimedia|camera", re.I),),
    ResourceKind.SENSOR: (re.compile(r"sensor|QSensor", re.I),),
    ResourceKind.ACTUATOR: (re.compile(r"actuator|motor\s*controller", re.I),),
    ResourceKind.NETWORK: (re.compile(r"QTcpSocket|QUdpSocket|QNetworkAccessManager", re.I),),
    ResourceKind.DATABASE: (re.compile(r"QSqlDatabase|QSqlQuery|QODBC|QMYSQL", re.I),),
    ResourceKind.INDUSTRIAL_CONTROLLER: (
        re.compile(r"Modbus|OPC\s*UA|PLC|industrial\s*controller", re.I),
    ),
}

_RESOURCE_INCLUDES: dict[ResourceKind, tuple[str, ...]] = {
    ResourceKind.SERIAL: ("QSerialPort",),
    ResourceKind.USB: ("libusb", "QUsb"),
    ResourceKind.BLUETOOTH: ("QBluetooth",),
    ResourceKind.CAMERA: ("QCamera", "QtMultimedia"),
    ResourceKind.NETWORK: ("QTcpSocket", "QUdpSocket", "QNetworkAccessManager"),
    ResourceKind.DATABASE: ("QSqlDatabase", "QSqlQuery"),
    ResourceKind.SENSOR: ("QSensor",),
}


def analyze_application(
    project: Path,
    settings: Settings | None = None,
    requirements: RequirementSet | None = None,
) -> ApplicationAnalysis:
    """Collect static discoveries only; no GUI or hardware is launched/probed."""
    cfg = settings or Settings()
    inventory = inspect_project(project, cfg.inspection_exclusions)
    profile = profile_inventory(inventory)
    root = Path(inventory.root)
    widgets: list[DiscoveredWidget] = []
    connections: list[dict[str, str]] = []
    for relative in inventory.files.get("ui", []):
        ui = parse_ui(root / relative)
        widgets.extend(
            DiscoveredWidget(
                object_name=widget.object_name,
                class_name=widget.class_name,
                parent=widget.parent,
                source=relative,
            )
            for widget in ui.widgets
        )
        connections.extend(ui.connections)

    source_files = [*inventory.files.get("cpp", []), *inventory.files.get("headers", [])]
    all_source = _read_sources(root, source_files)
    modules = _modules(source_files, widgets, requirements)
    third_party = _third_party_dependencies(root, inventory.files)
    resources = _resources(all_source, requirements)

    requirement_count = len(requirements.requirements) if requirements else 0
    factors = {
        "functional_modules": len(modules),
        "static_widgets": len(widgets),
        "requirements": requirement_count,
        "third_party_dependencies": len(third_party),
        "external_resources": len(resources),
        "cross_module_edges": sum(len(module.dependencies) for module in modules),
    }
    score = min(
        100,
        factors["functional_modules"] * 8
        + factors["static_widgets"]
        + factors["requirements"] * 3
        + factors["third_party_dependencies"] * 5
        + factors["external_resources"] * 10
        + factors["cross_module_edges"] * 5,
    )
    unsupported: list[str] = []
    if not profile.supported_strategies:
        unsupported.append(
            f"No operational adapter for {inventory.classification} with {inventory.build_systems}"
        )
    if inventory.files.get("pri"):
        unsupported.append("qmake .pri imports are outside the current build adapter subset")
    if inventory.files.get("qml") and inventory.classification != "Qt Widgets":
        unsupported.append("Qt Quick/QML runtime testing is not implemented")
    notes = [
        "Static source and .ui discoveries only; the target was not launched.",
        "Runtime-created widgets and dynamic signal connections need runtime inspection.",
        "Hardware was not probed and requires explicit environment approval.",
    ]
    if profile.qt_version is None:
        notes.append("The project-declared Qt version was not independently established.")
    return ApplicationAnalysis(
        application_id=profile.application_id,
        root=root,
        classification=inventory.classification,
        framework_families=profile.framework_families,
        build_systems=tuple(inventory.build_systems),
        qt_version=profile.qt_version,
        source_files=tuple(inventory.files.get("cpp", [])),
        headers=tuple(inventory.files.get("headers", [])),
        ui_files=tuple(inventory.files.get("ui", [])),
        qml_files=tuple(inventory.files.get("qml", [])),
        modules=tuple(modules),
        widgets=tuple(widgets),
        signal_slot_connections=tuple(connections),
        third_party_dependencies=tuple(third_party),
        resources=tuple(resources),
        supported_adapters=profile.supported_strategies,
        unsupported_reasons=tuple(unsupported),
        complexity_score=score,
        complexity_factors=factors,
        discovery_notes=tuple(notes),
    )


def plan_roadmap(
    analysis: ApplicationAnalysis,
    requirements: RequirementSet | None,
    *,
    scope: RequirementScope = RequirementScope.ALL,
    selected_modules: tuple[str, ...] = (),
) -> TestingRoadmap:
    """Produce a DAG roadmap and account for every requirement in its input set."""
    reqs = list(requirements.requirements) if requirements else []
    known_modules = {module.module_id for module in analysis.modules}
    diagnostics: list[str] = []
    if selected_modules:
        unknown = sorted(set(selected_modules) - known_modules)
        if unknown:
            diagnostics.append(f"Unknown requested modules: {', '.join(unknown)}")
    selected_req_ids = {
        req.requirement_id
        for req in reqs
        if scope != RequirementScope.MODULES
        or not selected_modules
        or req.module in selected_modules
    }
    selected = [req for req in reqs if req.requirement_id in selected_req_ids]
    accounting = {
        req.requirement_id: "NOT_SELECTED"
        if req.requirement_id not in selected_req_ids
        else "UNRESOLVED"
        if req.status.value in {"INVALID", "INCOMPLETE", "UNSUPPORTED", "UNRESOLVED"}
        else "NOT_RUN"
        for req in reqs
    }
    groups: dict[str, list[Any]] = defaultdict(list)
    for req in selected:
        group_name = req.phase or req.module or "application"
        groups[group_name].append(req)
    if not groups:
        if selected_modules:
            for module in selected_modules:
                groups[module].append(None)
        elif analysis.modules:
            groups[analysis.modules[0].module_id].append(None)
        else:
            groups["application_analysis"].append(None)

    phase_ids: dict[str, str] = {
        name: f"phase_{index + 1:02d}_{_slug(name)}" for index, name in enumerate(groups)
    }
    requirement_phase: dict[str, str] = {}
    for name, grouped in groups.items():
        for req in grouped:
            if req is not None:
                requirement_phase[req.requirement_id] = phase_ids[name]

    phases: list[TestingPhase] = []
    for name, grouped in groups.items():
        real_reqs = [req for req in grouped if req is not None]
        requirement_ids = tuple(req.requirement_id for req in real_reqs)
        modules = tuple(sorted({req.module for req in real_reqs}))
        phase_dependencies = {
            requirement_phase[dependency]
            for req in real_reqs
            for dependency in req.dependencies
            if dependency in requirement_phase and requirement_phase[dependency] != phase_ids[name]
        }
        tests = tuple(
            str(case.get("test_id") or f"{req.requirement_id}_test_{index + 1}")
            for req in real_reqs
            for index, case in enumerate(req.test_cases or ({},))
        )
        relevant_resources = tuple(
            resource.kind
            for resource in analysis.resources
            if set(resource.affected_requirements) & set(requirement_ids)
        )
        blockers = tuple(
            resource.warning
            for resource in analysis.resources
            if any(req_id in requirement_ids for req_id in resource.affected_requirements)
            and (resource.requires_authorization or resource.status == ResourceStatus.UNSUPPORTED)
        )
        phase_status = PhaseStatus.BLOCKED if blockers else PhaseStatus.PLANNED
        phases.append(
            TestingPhase(
                phase_id=phase_ids[name],
                name=name,
                functional_scope=(
                    "; ".join(req.description for req in real_reqs)
                    if real_reqs
                    else f"Analyze or test supported functionality in {name}"
                ),
                requirement_ids=requirement_ids,
                modules=modules,
                dependencies=tuple(sorted(phase_dependencies)),
                required_capabilities=analysis.supported_adapters,
                external_resources=relevant_resources,
                planned_test_ids=tests,
                status=phase_status,
                warnings=blockers,
            )
        )
    try:
        topological_modules(
            [phase.phase_id for phase in phases],
            {phase.phase_id: phase.dependencies for phase in phases},
        )
    except ValueError as exc:
        diagnostics.append(f"Roadmap dependency validation failed: {exc}")
        phases = [phase.model_copy(update={"status": PhaseStatus.BLOCKED}) for phase in phases]
    if analysis.unsupported_reasons:
        diagnostics.extend(analysis.unsupported_reasons)
    if requirements is None and scope not in {
        RequirementScope.ANALYSIS_ONLY,
        RequirementScope.EXPLORATORY,
    }:
        diagnostics.append(
            "No independent requirement oracle was supplied; "
            "functional verdicts cannot be established."
        )
    score = analysis.complexity_score
    complexity = "simple" if score < 20 else "moderate" if score < 50 else "complex"
    return TestingRoadmap(
        complexity=complexity,
        complexity_score=score,
        phases=tuple(phases),
        requirement_accounting=accounting,
        diagnostics=tuple(diagnostics),
    )


def _read_sources(root: Path, files: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for relative in files:
        try:
            path = root / relative
            if path.stat().st_size <= 1_000_000:
                found[relative] = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
    return found


def _modules(
    source_files: list[str],
    widgets: list[DiscoveredWidget],
    requirements: RequirementSet | None,
) -> list[ApplicationModule]:
    by_module: dict[str, list[str]] = defaultdict(list)
    widget_modules: dict[str, list[str]] = defaultdict(list)
    dependencies: dict[str, set[str]] = defaultdict(set)
    for source in source_files:
        path = Path(source)
        module = path.parts[0] if len(path.parts) > 1 else "application"
        by_module[module].append(source)
    if requirements:
        by_id = {item.requirement_id: item for item in requirements.requirements}
        for requirement in requirements.requirements:
            by_module.setdefault(requirement.module, [])
            for dependency_id in requirement.dependencies:
                dependency = by_id.get(dependency_id)
                if dependency and dependency.module != requirement.module:
                    dependencies[requirement.module].add(dependency.module)
    if not by_module:
        by_module["application"] = []
    for widget in widgets:
        widget_path = Path(widget.source)
        module = widget_path.parts[0] if len(widget_path.parts) > 1 else "application"
        widget_modules[module].append(widget.object_name)
    return [
        ApplicationModule(
            module_id=module,
            source_files=tuple(sorted(files)),
            widgets=tuple(sorted(widget_modules[module])),
            dependencies=tuple(sorted(dependencies[module])),
            evidence=tuple(EvidenceReference(path=source) for source in sorted(files)),
        )
        for module, files in sorted(by_module.items())
    ]


def _third_party_dependencies(root: Path, files: dict[str, list[str]]) -> list[str]:
    found: set[str] = set()
    patterns = (
        re.compile(r"(?im)^\s*find_package\s*\(\s*([A-Za-z0-9_+-]+)"),
        re.compile(r"(?im)^\s*PKGCONFIG\s*\+?=\s*([^\r\n#]+)"),
        re.compile(r"(?im)^\s*LIBS\s*\+?=\s*([^\r\n#]+)"),
    )
    for relative in [*files.get("pro", []), *files.get("cmake", [])]:
        try:
            text = (root / relative).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        for pattern in patterns:
            for match in pattern.findall(text):
                found.update(token for token in re.findall(r"[A-Za-z0-9_+.-]+", match) if token)
    return sorted(name for name in found if name.lower() not in {"qt", "widgets", "network"})


def resource_hints(text: str) -> tuple[str, ...]:
    """Identify requirements that need a separately authorized resource adapter."""
    return tuple(
        kind.value
        for kind, patterns in _RESOURCE_PATTERNS.items()
        if any(pattern.search(text) for pattern in patterns)
    )


def _resources(
    sources: dict[str, str], requirements: RequirementSet | None
) -> list[ExternalResource]:
    content = "\n".join(sources.values())
    requirement_text: dict[ResourceKind, set[str]] = defaultdict(set)
    if requirements:
        for req in requirements.requirements:
            text = f"{req.description} {req.expected_behavior or ''}".lower()
            for kind, patterns in _RESOURCE_PATTERNS.items():
                if any(pattern.search(text) for pattern in patterns):
                    requirement_text[kind].add(req.requirement_id)
    output: list[ExternalResource] = []
    for kind, patterns in _RESOURCE_PATTERNS.items():
        matched = [pattern.search(content) for pattern in patterns]
        matched = [match for match in matched if match]
        if not matched and not requirement_text[kind]:
            continue
        confirmed = bool(
            matched
            and any(
                include.lower() in content.lower() for include in _RESOURCE_INCLUDES.get(kind, ())
            )
        )
        evidence = tuple(
            EvidenceReference(path=path, source=DiscoverySource.STATIC)
            for path, text in sources.items()
            if any(pattern.search(text) for pattern in patterns)
        )
        if not evidence:
            evidence = (EvidenceReference(path="requirements.csv", uncertainty=0.2),)
        detail = "confirmed" if confirmed else "suspected"
        affected = tuple(sorted(requirement_text[kind]))
        output.append(
            ExternalResource(
                kind=kind,
                status=ResourceStatus.CONFIRMED if confirmed else ResourceStatus.SUSPECTED,
                availability=ResourceStatus.UNVERIFIED,
                requires_authorization=True,
                evidence=evidence,
                affected_requirements=affected,
                warning=(
                    f"{detail.title()} {kind.value} prerequisite detected. "
                    "Availability was not probed; "
                    "operations require an approved test environment and authorization."
                ),
            )
        )
    return output


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug[:40] or "scope"
