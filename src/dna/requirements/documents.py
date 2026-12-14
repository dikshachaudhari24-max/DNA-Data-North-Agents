"""Local review inputs. Never materialize normalized rows on disk."""

import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from dna.requirements.loader import MAX_REQUIREMENTS_BYTES, RequirementSet, parse_rows

FORMATS = {
    ".csv": "CSV",
    ".pdf": "PDF",
    ".xlsx": "Excel",
    ".docx": "Word",
    ".txt": "Text",
    ".md": "Markdown",
    ".markdown": "Markdown",
}
MAX_TEXT = 200_000


@dataclass(frozen=True)
class Document:
    kind: str
    extracted: str
    warnings: list[str]
    rows: RequirementSet


def _input(path: Path | None, typed: str | None) -> bytes:
    if path is None:
        if not typed or not typed.strip() or len(typed) > 8000:
            raise ValueError("Enter requirements in chat or select a document.")
        return typed.encode()
    if typed is not None or path.suffix.lower() not in FORMATS:
        raise ValueError(
            "Choose CSV, PDF, XLSX, DOCX, TXT or Markdown. Paste other formats in chat."
        )
    if not path.is_absolute() or str(path).startswith(("//", "\\\\")):
        raise ValueError("Choose a local document")
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError("Choose a local document without links")
    if not path.is_file():
        raise ValueError("Choose an existing document")
    with path.open("rb") as f:
        data = f.read(MAX_REQUIREMENTS_BYTES + 1)
    if len(data) > MAX_REQUIREMENTS_BYTES:
        raise ValueError("Document exceeds 5 MB")
    return data


def fingerprint(path: Path | None, typed: str | None = None) -> str:
    return hashlib.sha256(_input(path, typed)).hexdigest()


def _office(data: bytes, excel: bool) -> tuple[str, bool]:
    with ZipFile(io.BytesIO(data)) as package:
        files = package.infolist()
        if (
            len(files) > 300
            or sum(f.file_size for f in files) > 12_000_000
            or len(set(package.namelist())) != len(files)
        ):
            raise ValueError("Office archive exceeds limits or contains duplicate parts")
        for f in files:
            if f.flag_bits & 1 or f.filename.lower().endswith(".bin"):
                raise ValueError("Encrypted or embedded binary Office content is unsupported")

        def xml(name: str) -> ET.Element:
            text = package.read(name).decode("utf-8-sig")
            if "<!" in text or "\x00" in text:
                raise ValueError("Unsafe XML")
            return ET.fromstring(text)

        types = xml("[Content_Types].xml")
        part = "xl/workbook.xml" if excel else "word/document.xml"
        mime = "spreadsheetml.sheet" if excel else "wordprocessingml.document"
        expected = f"application/vnd.openxmlformats-officedocument.{mime}.main+xml"
        if not any(
            t.get("PartName") == "/" + part and t.get("ContentType") == expected for t in types
        ):
            raise ValueError("Office format does not match extension")
        root = xml(part)
        if not excel:
            body = root.find("{*}body")
            if body is None or not root.tag.endswith("}document"):
                raise ValueError("Invalid Word document")
            if any(
                body.findall(".//{*}" + tag)
                for tag in ("br", "tab", "del", "ins", "fldChar", "altChunk")
            ):
                raise ValueError("Unsupported Word markup")
            if body.findall(".//{*}tbl"):
                if (
                    len(body.findall("{*}tbl")) != 1
                    or body.findall(".//{*}tbl/{*}tr/{*}tc/{*}tbl")
                    or any(p.findall(".//{*}t") for p in body.findall("{*}p"))
                ):
                    raise ValueError("Use one plain Word table or paragraphs, or paste in chat")
                return _table(
                    [
                        [
                            "".join(t.text or "" for t in cell.findall(".//{*}t"))
                            for cell in row.findall("{*}tc")
                        ]
                        for row in body.findall("{*}tbl/{*}tr")
                    ]
                ), True
            return "\n".join(
                "".join(t.text or "" for t in p.findall(".//{*}t")) for p in body.findall("{*}p")
            ), False

        sheets = root.findall("{*}sheets/{*}sheet")
        if len(sheets) != 1 or sheets[0].get("state", "visible") != "visible":
            raise ValueError("Use a single visible worksheet with a requirements header")
        rel = next((v for k, v in sheets[0].attrib.items() if k.endswith("}id")), None)
        links = xml("xl/_rels/workbook.xml.rels")
        target = next(
            (
                node.get("Target", "")
                for node in links
                if node.get("Id") == rel and node.get("TargetMode") != "External"
            ),
            "",
        )
        if not re.fullmatch(r"(?:/xl/)?worksheets/sheet\d+\.xml", target):
            raise ValueError("Unsupported worksheet relationship")
        sheet = xml(target.lstrip("/") if target.startswith("/") else "xl/" + target)
        strings = []
        if "xl/sharedStrings.xml" in package.namelist():
            strings = [
                "".join(t.text or "" for t in si.findall(".//{*}t"))
                for si in xml("xl/sharedStrings.xml").findall("{*}si")
            ]
        rows: list[list[str]] = []
        size = 0
        for row in sheet.findall("{*}sheetData/{*}row"):
            cells: dict[int, str] = {}
            if row.get("hidden") in {"1", "true"} or len(rows) >= 501:
                raise ValueError("Hidden rows or more than 500 requirements")
            for cell in row.findall("{*}c"):
                ref = re.fullmatch(r"([A-Z]{1,2})\d+", cell.get("r", ""))
                if not ref or cell.find("{*}f") is not None:
                    raise ValueError("Use plain cells without formulas")
                col = 0
                for ch in ref[1]:
                    col = col * 26 + ord(ch) - 64
                if not 1 <= col <= 40 or col in cells:
                    raise ValueError("Invalid or duplicate column")
                kind = cell.get("t", "n")
                value = cell.findtext("{*}v", "")
                if kind == "s" and value.isdecimal():
                    value = strings[int(value)]
                elif kind == "inlineStr":
                    value = "".join(t.text or "" for t in cell.findall(".//{*}t"))
                elif kind != "n" or (value and not re.fullmatch(r"-?\d+(?:\.\d+)?", value)):
                    raise ValueError("Use text or plain decimal cells")
                size += len(value)
                if size > MAX_TEXT:
                    raise ValueError("Too much worksheet text")
                cells[col] = value
            if cells:
                width = len(rows[0]) if rows else max(cells)
                if max(cells) > width:
                    raise ValueError("Cell outside header")
                rows.append([cells.get(i, "") for i in range(1, width + 1)])
        return _table(rows), True


def _table(rows: list[list[str]]) -> str:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


def _lines(text: str) -> str:
    rows = [["requirement_id", "description", "instructions", "assertions", "expected"]]
    for line in text.splitlines():
        if not line.strip():
            continue
        if len(rows) > 500:
            raise ValueError("Limit 500 requirements")
        instruction = assertion = expected = ""
        if line.count("=>") == 1:
            left, right = (part.strip() for part in line.split("=>"))
            if left and right:
                structured = re.fullmatch(r"click\s+([\w.-]+)", left)
                output = re.fullmatch(r"([\w.-]+)\s*=\s*(.+)", right)
                if structured and output and output[2].strip():
                    expected = output[2]
                    instruction = json.dumps([{"action": "click", "target": structured[1]}])
                    assertion = json.dumps(
                        [
                            {
                                "target": output[1],
                                "property": "text",
                                "operator": "equals",
                                "expected": expected,
                            }
                        ]
                    )
                elif "=" not in right:
                    expected = right
        rows.append([f"R{len(rows)}", line, instruction, assertion, expected])
    return _table(rows)


def extract(path: Path | None, typed: str | None = None) -> Document:
    data = _input(path, typed)
    kind = FORMATS[path.suffix.lower()] if path else "Chat"
    warnings = []
    table = kind == "CSV"
    try:
        if kind == "PDF":
            if not data.startswith(b"%PDF-"):
                raise ValueError("Invalid PDF")
            process = subprocess.run(
                [sys.executable, "-I", "-B", str(Path(__file__).with_name("_pdf.py"))],
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=8,
            )
            if process.returncode:
                raise ValueError(
                    "Unreadable, encrypted or oversized PDF (max 30 pages). Paste text in chat."
                )
            text = process.stdout.decode()
            if not text.strip() or "\f" in text:
                raise ValueError(
                    "PDF page without extractable text. OCR unavailable. Paste text in chat."
                )
            warnings.append("Check PDF reading order and line breaks. Images are not read.")
        elif kind in {"Word", "Excel"}:
            if not data.startswith(b"PK\x03\x04"):
                raise ValueError("Bad archive")
            text, table = _office(data, kind == "Excel")
            warnings.append(
                "Check extracted cells and paragraphs. Formatting and images are ignored."
            )
        else:
            text = data.decode("utf-8-sig")
            if text.lstrip().startswith(("%PDF-", "PK\x03\x04", "{\\rtf")):
                raise ValueError("Format mismatch")
        if (
            not text.strip()
            or len(text) > MAX_TEXT
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text)
        ):
            raise ValueError("Empty, oversized or invalid text")
        if not table:
            warnings.append(
                "One requirement per line. Clarify missing expectations with => in chat."
            )
        normalized = text if table else _lines(text)
        rows = parse_rows(normalized.encode(), path, desktop=True)
        if not rows.requirements:
            raise ValueError("No requirements")
        return Document(
            kind, text, warnings, replace(rows, fingerprint=hashlib.sha256(data).hexdigest())
        )
    except Exception as exc:
        if kind == "PDF" and isinstance(exc, ValueError):
            raise
        raise ValueError(
            f"Cannot read {kind}. Check format, encryption, header and limits "
            "(500 rows, 40 columns, 200000 characters), or paste plain text in chat."
        ) from None


def load_oracle(path: Path | None, typed: str | None = None) -> RequirementSet:
    return extract(path, typed).rows
