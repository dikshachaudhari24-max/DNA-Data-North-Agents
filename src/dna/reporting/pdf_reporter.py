"""Small dependency-free PDF rendering for completed testing-service reports."""

import json
import textwrap
from datetime import datetime
from typing import Any


def _text(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _pdf_string(value: str) -> bytes:
    safe = value.replace("\r", " ").replace("\n", " ")
    encoded = safe.encode("cp1252", errors="replace")
    return b"(" + encoded.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def _wrap(label: str, value: Any, width: int = 88) -> list[str]:
    content = f"{label}: {_text(value)}"
    return textwrap.wrap(content, width=width, subsequent_indent="  ", break_long_words=True) or [
        content
    ]


def _report_lines(record: dict[str, Any]) -> list[str]:
    report = record.get("functional_report") or {}
    rows = record.get("requirement_results") or report.get("requirement_results") or []
    counts = {"PASS": 0, "FAIL": 0, "BLOCKED": 0}
    for row in rows:
        verdict = str(row.get("status", "UNRESOLVED")).upper()
        if verdict in counts:
            counts[verdict] += 1
    accounting = record.get("roadmap", {}).get("requirement_accounting", {})
    total_requirements = max(len(rows), len(accounting))
    counts["UNRESOLVED"] = max(0, total_requirements - sum(counts.values()))

    lines = [
        "DNA | Testing Report",
        "",
        f"Generated: {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}",
        *_wrap("Session", record.get("session_id")),
        *_wrap("Run", record.get("run_id")),
        *_wrap("Status", record.get("status")),
        *_wrap("Mode", record.get("mode")),
        *_wrap("Project", record.get("project_name")),
        *_wrap("Started UTC", record.get("started_at")),
        *_wrap("Elapsed seconds", record.get("elapsed_seconds")),
        *_wrap("Build descriptions", record.get("analysis", {}).get("build_systems")),
        *_wrap("Runtime Qt", record.get("analysis", {}).get("qt_runtime")),
        *[
            line
            for key in ("source_before", "source_after", "oracle_before", "oracle_after")
            if key in report
            for line in _wrap(key, report[key])
        ],
        *_wrap("Application", record.get("analysis", {}).get("root")),
        *_wrap("Classification", record.get("analysis", {}).get("classification")),
        *_wrap("Requirement source", report.get("requirement_source")),
        "",
        "Requirement summary",
        f"Passed: {counts['PASS']}    Failed: {counts['FAIL']}    "
        f"Blocked: {counts['BLOCKED']}    Unresolved: {counts['UNRESOLVED']}",
        "",
    ]
    if not rows:
        lines.extend(["No reconciled requirement results are available.", ""])
    for index, row in enumerate(rows, start=1):
        lines.extend(
            [
                f"{index}. {_text(row.get('requirement_id'))} — "
                f"{str(row.get('status', 'UNRESOLVED')).upper()}",
                *_wrap("Expected", row.get("expected")),
                *_wrap("Observed", row.get("actual_observations") or row.get("actual")),
                *_wrap("Evidence", row.get("evidence_reference") or "Unavailable"),
                *_wrap("Initial observation", row.get("initial")),
                *_wrap("State change", row.get("state_change")),
                *_wrap("Stability", row.get("stability")),
                *_wrap("Assertions", row.get("assertion_results")),
                *_wrap("Native execution", row.get("execution_evidence")),
                *_wrap("Resolution", row.get("resolution")),
                *_wrap("State preparation", row.get("state_management")),
                *_wrap("Cleanup", row.get("cleanup")),
            ]
        )
        for diagnostic in row.get("diagnostics", []):
            lines.extend(_wrap("Diagnostic", diagnostic))
        lines.append("")
    if record.get("diagnostics"):
        lines.extend(["Run diagnostics", ""])
        for diagnostic in record["diagnostics"]:
            lines.extend(_wrap("•", diagnostic))
    if report.get("local_inference"):
        inference = report["local_inference"]
        lines.extend(
            [
                "",
                "Inference timing",
                *_wrap("Planner", inference.get("planner")),
                *_wrap("Model calls", inference.get("model_calls")),
                *_wrap("Inference time (ms)", inference.get("total_inference_ms")),
            ]
        )
    return lines


def render_testing_report_pdf(record: dict[str, Any]) -> bytes:
    """Render a compact multipage PDF from service-owned final result fields."""
    lines = _report_lines(record)
    pages = [lines[index : index + 48] for index in range(0, len(lines), 48)] or [[]]
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # Pages tree is filled after the page count is known.
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    page_object_ids: list[int] = []
    for page_number, page_lines in enumerate(pages, start=1):
        page_id = len(objects) + 1
        content_id = page_id + 1
        page_object_ids.append(page_id)
        commands = [b"BT", b"/F1 10 Tf", b"48 744 Td", b"13 TL"]
        for line in page_lines:
            commands.extend([_pdf_string(line), b"Tj", b"T*"])
        commands.extend(
            [
                b"ET",
                b"BT /F1 8 Tf 48 30 Td",
                _pdf_string(f"DNA testing report | page {page_number} of {len(pages)}"),
                b"Tj ET",
            ]
        )
        stream = b"\n".join(commands)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    kids = b" ".join(f"{object_id} 0 R".encode() for object_id in page_object_ids)
    objects[1] = (
        b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(pages)).encode() + b" >>"
    )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_id, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{object_id} 0 obj\n".encode())
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    trailer = f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    output.extend(trailer.encode())
    return bytes(output)
