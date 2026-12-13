import hashlib
import json
import re
from pathlib import Path

from pydantic import ValidationError

from dna.core.exceptions import DNAError
from dna.security.path_guard import ensure_within
from dna.testing.models import LoadedSuite, TestSuite

MAX_MANIFEST_BYTES = 1_000_000
MAX_TEST_SOURCE_BYTES = 5_000_000
FUNCTION_RE = re.compile(r"\bvoid\s+(?:\w+::)?([A-Za-z_]\w*)\s*\(")


class SuiteLoadError(DNAError):
    """A registered trusted suite is invalid or incomplete."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(64 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _function_body(source: str, function: str) -> str | None:
    match = re.search(rf"\bvoid\s+(?:\w+::)?{re.escape(function)}\s*\([^)]*\)\s*\{{", source)
    if match is None:
        return None
    depth = 1
    for index in range(match.end(), len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[match.end() : index]
    return None


def load_suite(suite_id: str, registry: Path) -> LoadedSuite:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", suite_id):
        raise SuiteLoadError(f"Invalid suite identifier: {suite_id}")
    root = registry.resolve(strict=True) / suite_id
    try:
        root = ensure_within(root, registry)
        manifest_path = root / "suite.json"
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            raise SuiteLoadError("Suite manifest exceeds the size limit")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        suite = TestSuite.model_validate(raw)
        if suite.suite_id != suite_id:
            raise SuiteLoadError("Manifest suite_id does not match the registered directory")
        if suite.adapter != "qt_test":
            raise SuiteLoadError(f"Unsupported adapter: {suite.adapter}")
        if Path(suite.test_source).suffix.lower() != ".cpp":
            raise SuiteLoadError("Qt Test suite source must be a C++ .cpp file")
        ids = [test.test_id for test in suite.test_cases]
        if len(ids) != len(set(ids)):
            raise SuiteLoadError("Suite contains duplicate test identifiers")
        lexical_source = root / suite.test_source
        if lexical_source.is_symlink():
            raise SuiteLoadError("Suite test source must not be a symbolic link")
        source_path = ensure_within(lexical_source, root)
        if not source_path.is_file() or source_path.stat().st_size > MAX_TEST_SOURCE_BYTES:
            raise SuiteLoadError(f"Missing or oversized suite source: {suite.test_source}")
        source = source_path.read_text(encoding="utf-8")
        functions = set(FUNCTION_RE.findall(source))
        missing = sorted({case.function for case in suite.test_cases} - functions)
        if missing:
            raise SuiteLoadError(
                f"Manifest references undefined test functions: {', '.join(missing)}"
            )
        for case in suite.test_cases:
            body = _function_body(source, case.function)
            if body is None or not re.search(
                r"\b(QVERIFY2?|QCOMPARE(?:_EQ)?|QEXPECT_FAIL)\s*\(", body
            ):
                raise SuiteLoadError(
                    f"Test function {case.function} has no recognized executable assertion"
                )
            expected_hex = case.expected.encode("utf-8").hex() if case.expected is not None else ""
            if (
                case.expected is not None
                and case.expected not in body
                and expected_hex not in body.lower()
            ):
                raise SuiteLoadError(
                    f"Expected value for {case.test_id} is not present in its C++ assertion body"
                )
        return LoadedSuite(
            manifest=suite,
            root=root,
            source_path=source_path,
            fingerprints={
                "suite.json": _sha256(manifest_path),
                suite.test_source: _sha256(source_path),
            },
        )
    except SuiteLoadError:
        raise
    except (OSError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise SuiteLoadError(f"Unable to load suite {suite_id}: {exc}") from exc


def list_suites(registry: Path) -> list[str]:
    try:
        base = registry.resolve()
        if not base.exists():
            return []
        return sorted(
            path.name
            for path in base.iterdir()
            if path.is_dir() and not path.is_symlink() and (path / "suite.json").is_file()
        )
    except OSError as exc:
        raise SuiteLoadError(f"Unable to list suite registry: {exc}") from exc
