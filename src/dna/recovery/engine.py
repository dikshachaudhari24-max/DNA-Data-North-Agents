"""Bounded recovery decisions and transactional generated-artifact replacement."""

import hashlib
import os
import tempfile
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from dna.core.config import Settings
from dna.recovery.classifier import ClassifiedError, ErrorKind
from dna.security.path_guard import ensure_within
from dna.testing.models import StrictModel


class RecoveryDecision(StrictModel):
    eligible: bool
    operation: str
    attempts_used: int
    max_attempts: int
    reason: str


class RecoveryEngine:
    """Permits only registered, deterministic recovery operations."""

    _operations = {
        ErrorKind.INVALID_PLAN: "regenerate_plan_from_protected_oracle",
        ErrorKind.GENERATED_HARNESS_COMPILE: "regenerate_generated_harness_once",
        ErrorKind.GENERATED_BUILD_CONFIGURATION: "recreate_generated_build_metadata",
        ErrorKind.MCP_ERROR: "reconnect_approved_local_mcp_once",
        ErrorKind.MODEL_ERROR: "retry_transient_local_inference_once",
        ErrorKind.TIMEOUT: "retry_only_if_operation_boundary_is_safe",
    }

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._counts: dict[tuple[str, ErrorKind], int] = defaultdict(int)
        self._run_counts: dict[str, int] = defaultdict(int)
        self._signatures: set[tuple[str, ErrorKind, str]] = set()

    def decide(
        self,
        run_id: str,
        classified: ClassifiedError,
        *,
        error_signature: str,
        safe_boundary: bool,
    ) -> RecoveryDecision:
        kind = classified.kind
        key = (run_id, kind)
        signature_key = (run_id, kind, error_signature)
        used = self._counts[key]
        operation = self._operations.get(kind, "none")
        max_attempts = self.settings.recovery_max_attempts_per_error
        if classified.repairable:
            max_attempts = min(max_attempts, self.settings.recovery_max_repairs_per_error)
        if kind == ErrorKind.MODEL_ERROR:
            max_attempts = min(
                max_attempts, self.settings.recovery_max_ai_diagnostic_calls_per_error
            )
        eligible = (
            (classified.repairable or classified.retryable)
            and safe_boundary
            and operation != "none"
        )
        if kind == ErrorKind.TIMEOUT and not safe_boundary:
            eligible = False
        if used >= max_attempts:
            eligible = False
        if self._run_counts[run_id] >= self.settings.recovery_max_attempts_per_run:
            eligible = False
        if signature_key in self._signatures:
            eligible = False
        reason = (
            "approved deterministic recovery operation"
            if eligible
            else "recovery is unsafe, unsupported, repeated, or exhausted"
        )
        if eligible:
            self._counts[key] += 1
            self._run_counts[run_id] += 1
            self._signatures.add(signature_key)
        return RecoveryDecision(
            eligible=eligible,
            operation=operation,
            attempts_used=self._counts[key],
            max_attempts=max_attempts,
            reason=reason,
        )


class GeneratedArtifactTransaction:
    """Atomically replace one file under a run's generated/ directory with rollback."""

    def __init__(self, workspace: Path, relative_path: str) -> None:
        self.workspace = workspace.resolve(strict=True)
        self.generated = ensure_within(self.workspace / "generated", self.workspace)
        self.generated.mkdir(parents=True, exist_ok=True)
        candidate = Path(relative_path)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValueError("Generated artifact path must be relative and traversal-free")
        self.target = ensure_within(self.generated / candidate, self.generated)
        self.backup = self.target.read_bytes() if self.target.is_file() else None
        self.initial_hash = _digest(self.backup) if self.backup is not None else None
        self.committed = False

    def replace(self, content: bytes, validator: Callable[[bytes], bool]) -> str:
        if self.target.is_file():
            current = self.target.read_bytes()
            if _digest(current) != self.initial_hash:
                raise ValueError("Generated artifact changed during repair transaction")
        if not validator(content):
            raise ValueError("Generated artifact repair failed deterministic validation")
        self.target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".dna-repair-", dir=self.target.parent)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        if self.target.read_bytes() != content:
            self.rollback()
            raise ValueError("Generated artifact integrity check failed after replacement")
        self.committed = True
        return _digest(content)

    def rollback(self) -> None:
        if not self.committed:
            return
        if self.backup is None:
            self.target.unlink(missing_ok=True)
        else:
            descriptor, temporary = tempfile.mkstemp(
                prefix=".dna-rollback-", dir=self.target.parent
            )
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(self.backup)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, self.target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        self.committed = False


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
