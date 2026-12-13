import re
import xml.etree.ElementTree as ET
from pathlib import Path

from dna.core.exceptions import UIParsingError
from dna.testing.models import ParsedFunction, ParsedQtRun, TestStatus, TestSuite

MAX_RESULT_BYTES = 10 * 1024 * 1024
OBSERVATION_RE = re.compile(r"DNA_OBSERVATION\s+([A-Za-z0-9_.-]+)\s+([^\r\n]+)")
ASSERTION_OBSERVATION_RE = re.compile(
    r"DNA_ASSERTION_OBSERVATION\s+([A-Za-z0-9_.-]+)\s+([A-Za-z0-9_.-]+)\s+([^\r\n]+)"
)
LIFECYCLE_NAMES = {"initTestCase", "cleanupTestCase", "init", "cleanup"}


def _clean_value(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] == '"':
        return cleaned[1:-1]
    return cleaned


def parse_qt_xml(path: Path, suite: TestSuite, stdout: str = "", stderr: str = "") -> ParsedQtRun:
    recovered = False
    try:
        if path.stat().st_size > MAX_RESULT_BYTES:
            raise UIParsingError(f"Qt Test XML exceeds the {MAX_RESULT_BYTES} byte limit")
        contents = path.read_bytes()
        try:
            root = ET.fromstring(contents)
        except ET.ParseError as original_error:
            marker = b"</TestFunction>"
            end = contents.rfind(marker)
            if end < 0:
                raise original_error
            partial_xml = contents[: end + len(marker)] + b"</TestCase>"
            root = ET.fromstring(partial_xml)
            recovered = True
        if root.tag not in {"TestCase", "QtTestLog"}:
            raise UIParsingError(f"Unrecognized Qt Test XML root: {root.tag}")
    except UIParsingError:
        raise
    except (OSError, ET.ParseError) as exc:
        raise UIParsingError(f"Unable to parse Qt Test XML {path}: {exc}") from exc

    observed = {
        match.group(1): match.group(2).strip()
        for match in OBSERVATION_RE.finditer(stdout + "\n" + stderr)
    }
    case_ids = {(case.function, case.data_row_id): case.test_id for case in suite.test_cases}
    functions: list[ParsedFunction] = []
    lifecycle_failures: list[str] = []
    diagnostics: list[str] = []
    if recovered:
        diagnostics.append("Qt Test XML was incomplete; only complete function records were parsed")
    for item in root.iter("TestFunction"):
        name = item.get("name", "")
        incidents = item.findall("Incident")
        messages = item.findall("Message")
        row_ids = {
            data_tag
            for data_tag in (node.findtext("DataTag") for node in (*incidents, *messages))
            if data_tag is not None
        }
        data_rows: tuple[str | None, ...] = tuple(sorted(row_ids)) if row_ids else (None,)
        duration = next((node for node in item.iter("Duration") if node.get("msecs")), None)
        duration_seconds = (
            float(duration.get("msecs", "0")) / 1000 if duration is not None else None
        )
        lifecycle = name in LIFECYCLE_NAMES
        for data_row_id in data_rows:
            row_incidents = [
                node for node in incidents if node.findtext("DataTag") in {None, data_row_id}
            ]
            row_messages = [
                node for node in messages if node.findtext("DataTag") in {None, data_row_id}
            ]
            expected_test_id = case_ids.get((name, data_row_id)) or case_ids.get((name, None))
            item_observation: str | None = None
            item_observations: dict[str, str] = {}
            for message in row_messages:
                description = message.findtext("Description") or ""
                detailed = ASSERTION_OBSERVATION_RE.search(description)
                if detailed and detailed.group(1) == expected_test_id:
                    item_observations[detailed.group(2)] = detailed.group(3).strip()
                observation = OBSERVATION_RE.search(description)
                if observation and observation.group(1) == expected_test_id:
                    item_observation = observation.group(2).strip()
            fails = [node for node in row_incidents if node.get("type", "").lower() == "fail"]
            skips = [node for node in row_incidents if node.get("type", "").lower() == "skip"]
            skips.extend(
                message for message in row_messages if message.get("type", "").lower() == "skip"
            )
            errors = [node for node in row_incidents if node.get("type", "").lower() == "error"]
            failures: list[str] = []
            expected: str | None = None
            actual: str | None = None
            for incident in fails + errors:
                description = (
                    incident.findtext("Description")
                    or incident.findtext("Expression")
                    or "Qt Test assertion failed"
                )
                failures.append(description.strip())
                expected = expected or _clean_value(incident.findtext("Expected"))
                actual = actual or _clean_value(incident.findtext("Actual"))
            if fails or errors:
                status = TestStatus.ERROR if errors and not fails else TestStatus.FAIL
            elif skips:
                status = TestStatus.SKIPPED
                failures.extend(
                    (node.findtext("Description") or "Skipped").strip() for node in skips
                )
            elif not any(node.get("type", "").lower() == "pass" for node in row_incidents):
                status = TestStatus.ERROR
                failures.append("Qt Test function has no successful assertion evidence")
            else:
                status = TestStatus.PASS
            if lifecycle:
                if status in {TestStatus.FAIL, TestStatus.ERROR}:
                    lifecycle_failures.extend(f"{name}: {message}" for message in failures)
                continue
            functions.append(
                ParsedFunction(
                    function=name,
                    data_row_id=data_row_id,
                    status=status,
                    failures=tuple(failures),
                    expected=expected,
                    actual=actual or item_observation or observed.get(expected_test_id or ""),
                    observations=item_observations,
                    duration_seconds=duration_seconds,
                )
            )

    expected_functions = {case.function for case in suite.test_cases}
    seen_functions = {item.function for item in functions}
    for unknown in sorted(seen_functions - expected_functions):
        diagnostics.append(f"Qt Test reported an unregistered function: {unknown}")
    return ParsedQtRun(
        suite_name=root.get("name"),
        functions=tuple(functions),
        lifecycle_failures=tuple(lifecycle_failures),
        diagnostics=tuple(diagnostics),
        completed=not recovered
        and root.tag == "TestCase"
        and root.find("TestFunction[@name='cleanupTestCase']") is not None,
    )
