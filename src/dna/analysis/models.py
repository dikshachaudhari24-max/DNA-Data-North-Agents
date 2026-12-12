"""Typed request, discovery, capability, hardware, and roadmap models."""

from enum import StrEnum
from pathlib import Path

from pydantic import Field, model_validator

from dna.testing.models import StrictModel


class DiscoverySource(StrEnum):
    STATIC = "static"
    RUNTIME = "runtime"
    AI_INFERRED = "ai_inferred"


class ResourceKind(StrEnum):
    SERIAL = "serial"
    USB = "usb"
    BLUETOOTH = "bluetooth"
    CAMERA = "camera"
    SENSOR = "sensor"
    ACTUATOR = "actuator"
    NETWORK = "network"
    DATABASE = "database"
    INDUSTRIAL_CONTROLLER = "industrial_controller"
    THIRD_PARTY_LIBRARY = "third_party_library"


class ResourceStatus(StrEnum):
    CONFIRMED = "confirmed"
    SUSPECTED = "suspected"
    AVAILABLE_VERIFIED = "available_verified"
    MISSING_VERIFIED = "missing_verified"
    UNVERIFIED = "unverified"
    REQUIRES_AUTHORIZATION = "requires_authorization"
    UNSUPPORTED = "unsupported"


class RequirementScope(StrEnum):
    ALL = "all"
    REQUIREMENTS = "requirements"
    MODULES = "modules"
    EXPLORATORY = "exploratory"
    ANALYSIS_ONLY = "analysis_only"


class RequestSecurity(StrictModel):
    local_inference_only: bool = True
    allow_remote_mcp: bool = False
    allow_source_modification: bool = False
    allow_oracle_modification: bool = False
    allow_external_side_effects: bool = False
    trusted_application: bool = False

    @model_validator(mode="after")
    def immutable_policy(self) -> "RequestSecurity":
        if not self.local_inference_only or any(
            (
                self.allow_remote_mcp,
                self.allow_source_modification,
                self.allow_oracle_modification,
                self.allow_external_side_effects,
            )
        ):
            raise ValueError("Request security cannot weaken DNA's local protected policy")
        return self


class TestingRequest(StrictModel):
    session_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")
    application: Path
    requirements: Path | None = None
    prompt: str = Field(min_length=1, max_length=8000)
    scope: RequirementScope = RequirementScope.ALL
    mode: str = Field(
        default="automatic", pattern=r"^(automatic|requirements|exploratory|analysis)$"
    )
    selected_modules: tuple[str, ...] = ()
    security: RequestSecurity = Field(default_factory=RequestSecurity)
    approved_environment: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def no_unenforced_environment(self) -> "TestingRequest":
        if self.approved_environment:
            raise ValueError("Custom subprocess environments are not supported by this backend")
        return self


class EvidenceReference(StrictModel):
    path: str
    source: DiscoverySource = DiscoverySource.STATIC
    line: int | None = Field(default=None, ge=1)
    uncertainty: float = Field(default=0, ge=0, le=1)


class DiscoveredWidget(StrictModel):
    object_name: str
    class_name: str
    parent: str | None = None
    window: str | None = None
    source: str
    discovery: DiscoverySource = DiscoverySource.STATIC


class ApplicationModule(StrictModel):
    module_id: str
    source_files: tuple[str, ...] = ()
    widgets: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    evidence: tuple[EvidenceReference, ...] = ()


class ExternalResource(StrictModel):
    kind: ResourceKind
    status: ResourceStatus
    availability: ResourceStatus = ResourceStatus.UNVERIFIED
    requires_authorization: bool = True
    evidence: tuple[EvidenceReference, ...]
    affected_requirements: tuple[str, ...] = ()
    warning: str


class ApplicationAnalysis(StrictModel):
    application_id: str
    root: Path
    classification: str
    framework_families: tuple[str, ...]
    build_systems: tuple[str, ...]
    qt_version: str | None = None
    source_files: tuple[str, ...]
    headers: tuple[str, ...]
    ui_files: tuple[str, ...]
    qml_files: tuple[str, ...]
    modules: tuple[ApplicationModule, ...]
    widgets: tuple[DiscoveredWidget, ...]
    signal_slot_connections: tuple[dict[str, str], ...]
    third_party_dependencies: tuple[str, ...]
    resources: tuple[ExternalResource, ...]
    supported_adapters: tuple[str, ...]
    unsupported_reasons: tuple[str, ...]
    complexity_score: int = Field(ge=0, le=100)
    complexity_factors: dict[str, int]
    discovery_notes: tuple[str, ...]


class PhaseStatus(StrEnum):
    PLANNED = "PLANNED"
    NOT_RUN = "NOT_RUN"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


class TestingPhase(StrictModel):
    phase_id: str
    name: str
    functional_scope: str
    requirement_ids: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    external_resources: tuple[ResourceKind, ...] = ()
    planned_test_ids: tuple[str, ...] = ()
    status: PhaseStatus = PhaseStatus.PLANNED
    evidence_references: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class TestingRoadmap(StrictModel):
    complexity: str
    complexity_score: int = Field(ge=0, le=100)
    phases: tuple[TestingPhase, ...]
    requirement_accounting: dict[str, str]
    diagnostics: tuple[str, ...] = ()
