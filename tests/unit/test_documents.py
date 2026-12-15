
"""Synthetic local inputs only. Never attach to a native process."""

import io
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from tests.evidence_support import native_evidence

from dna.requirements.documents import extract
from dna.services import desktop

LINE = "click refresh => status = current"


def pdf(text="", encrypted=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=540, height=700)
    if text:
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 25 500 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        )
                    }
                )
            }
        )
    if encrypted:
        writer.encrypt("protected")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def office(path, excel, formula=False):
    part = "xl/workbook.xml" if excel else "word/document.xml"
    kind = "spreadsheetml.sheet" if excel else "wordprocessingml.document"
    with ZipFile(path, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            f'<Types><Override PartName="/{part}" '
            f'ContentType="application/vnd.openxmlformats-officedocument.{kind}.main+xml"/></Types>',
        )
        if excel:
            z.writestr(
                part, '<workbook xmlns:r="urn:rels"><sheets><sheet r:id="rel"/></sheets></workbook>'
            )
            z.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships><Relationship Id="rel" '
                'Target="worksheets/sheet1.xml" /></Relationships>',
            )
            rows = ""
            for n, values in enumerate(
                [["requirement_id", "description", "expected"], ["R", "Refresh", "001"]], 1
            ):
                rows += "<row>"
                for i, value in enumerate(values):
                    rows += f'<c r="{chr(65 + i)}{n}" t="inlineStr"><is><t>{value}</t></is>'
                    if formula:
                        rows += "<f>1+2</f>"
                    rows += "</c>"
                rows += "</row>"
            z.writestr(
                "xl/worksheets/sheet1.xml", f"<worksheet><sheetData>{rows}</sheetData></worksheet>"
            )
        else:
            z.writestr(
                part,
                f'<w:document xmlns:w="urn:w"><w:body><w:p><w:r><w:t>'
                f"{LINE}</w:t></w:r></w:p></w:body></w:document>",
            )


@pytest.mark.parametrize("ext", [".txt", ".md", ".markdown", ".pdf", ".docx", ".xlsx", ".csv"])
def test_preserve_document_and_expectation(tmp_path, ext):
    path = tmp_path / ("user" + ext)
    if ext == ".pdf":
        path.write_bytes(pdf(LINE))
    elif ext in (".docx", ".xlsx"):
        office(path, ext == ".xlsx")
    elif ext == ".csv":
        path.write_text("id,description,expected\nR,Refresh,001\n")
    else:
        path.write_text(LINE)
    before = path.read_bytes()
    doc = extract(path)
    row = doc.rows.requirements[0]
    assert row.expected_behavior == ("001" if ext in {".csv", ".xlsx"} else "current")
    assert doc.kind and doc.extracted and row.description in doc.extracted
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]


def test_chat_and_ambiguous():
    doc = extract(None, LINE + "\ncheck status\nvague => x => y")
    assert doc.rows.source is None
    first, *rest = doc.rows.requirements
    assert not desktop.unsupported(first)
    assert all("Clarify" in desktop.unsupported(r) and not r.expected_behavior for r in rest)


def test_reject_unsafe_and_malformed(tmp_path):
    for ext, content in [
        (".pdf", pdf(encrypted=True)),
        (".pdf", b"%PDF-1.4"),
        (".xls", b"bad"),
        (".doc", b"bad"),
        (".csv", pdf()),
        (".xlsx", b"PK\x03\x04"),
        (".docx", b"bad"),
        (".txt", b"\x00"),
        (".md", b"x" * 200001),
        (".txt", b"row\n" * 501),
        (".csv", b'id,description\n1,"unterminated'),
        (".txt", b"x" * 5000001),
    ]:
        p = tmp_path / ("bad" + ext)
        p.write_bytes(content)
        with pytest.raises(ValueError):
            extract(p)
    p = tmp_path / "scan.pdf"
    p.write_bytes(pdf())
    with pytest.raises(ValueError, match="OCR unavailable"):
        extract(p)
    p = tmp_path / "sheet.xlsx"
    office(p, True, True)
    with pytest.raises(ValueError):
        extract(p)


@pytest.mark.skipif(os.name != "nt", reason="PowerShell bridge")
def test_fixed_control_diagnostics_without_dispatch():
    source = Path(desktop.__file__).with_name("observe.ps1").read_text()
    functions = source[
        source.index("function Stop-DnaCheck") : source.index("function Find-DnaControl")
    ]
    check = (
        functions
        + r"""
$scope='Output 1'
$info=@{ProcessId=3; ControlType='Text'; IsOffscreen=$false; IsEnabled=$true; IsPassword=$false}
$one=@{Current=$info}
foreach ($case in @('missing','duplicate','wrong','hidden','disabled','Invoke','Value')) {
    $failure=''
    try {
        switch ($case) {
            missing { Test-DnaControl @() Text 3 }
            duplicate { Test-DnaControl @($one,$one) Text 3 }
            wrong { Test-DnaControl @($one) Button 3 }
            hidden { $info.IsOffscreen=$true; Test-DnaControl @($one) Text 3 }
            disabled { $info.IsOffscreen=$false; $info.IsEnabled=$false
                       Test-DnaControl @($one) Text 3 }
            default { Get-DnaPattern $one $null $case }
        }
    } catch { Write-Output $failure }
}
"""
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", check],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert result.stdout.splitlines() == [
        "Output 1 - " + message
        for message in (
            "Exact AutomationId missing",
            "Ambiguous AutomationId",
            "Control role mismatch",
            "Hidden or offscreen control",
            "Disabled control",
            "Invoke pattern unavailable",
            "Value pattern unavailable",
        )
    ]


def test_document_changed_after_mock_dispatch(tmp_path, monkeypatch):
    doc = tmp_path / "oracle.md"
    doc.write_text(LINE)
    root = tmp_path / "project"
    root.mkdir()
    source = root / "demo.pro"
    source.write_text("QT += widgets")

    def fake(payload):
        if "steps" not in payload:
            return "READY", dict(
                module="Widgets", major="5", path=str(source), stamp="mock", qt="mock"
            )
        doc.write_text(LINE + " changed")
        return "OBSERVED", native_evidence(payload, ["current"])

    monkeypatch.setattr(desktop, "_bridge", fake)
    report = desktop.execute(
        {"analysis": desktop.capabilities(root)},
        root,
        doc,
        extract(doc).rows.fingerprint,
        1,
        lambda _: None,
    )
    assert report["status"] == "UNKNOWN_OUTCOME"
    row = report["requirement_results"][0]
    assert row["status"] == "UNKNOWN_OUTCOME"
    assert row["execution_evidence"]["actions"][0]["attempted"] is True
    assert "integrity" in row["diagnostics"][-1].lower()
    assert source.read_text() == "QT += widgets"


def test_no_retired_fixture_in_shipped_files():
    root = Path(__file__).parents[2]
    markers = [
        b"qt" + b"autotest",
        b"pushbutton" + b"_2",
        b"tst_" + b"buttonapp",
        b"two_" + b"button",
        b"qt_" + b"button_app",
        b"value 10 should be " + b"displayed",
    ]
    for folder in ("src", "docs", "plugins", "configs", "scripts", "tests/fixtures"):
        for path in (root / folder).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                value = path.name.lower().encode() + path.read_bytes().lower()
                assert not any(marker in value for marker in markers), path
