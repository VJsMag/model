"""Synthetic documents; no real records, network or credentials."""

from io import BytesIO
from hashlib import sha256
from pathlib import Path
import shutil
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from vjsmag.drive_extract import extract


def archive(entries, compression=0):
    data = BytesIO()
    with ZipFile(data, "w", compression=compression) as bundle:
        for name, value in entries.items():
            bundle.writestr(name, value)
    return data.getvalue()


class DriveExtractors(unittest.TestCase):
    def test_csv_tsv_and_markdown_are_inert(self):
        for mime, delimiter in (("text/csv", ","), ("text/tab-separated-values", "\t")):
            with self.subTest(mime=mime):
                data = delimiter.join(("Record ID", "Test status")) + "\nfixture-1" + delimiter + "executed\n"
                result = extract(mime, data.encode())
                self.assertEqual(result["records"][0]["submitted"]["Test status"], "executed")
        result = extract("text/markdown", b"# Synthetic\n[reference](https://example.invalid)\n")
        self.assertIn("https://example.invalid", result["records"][0]["text"])

    def test_xlsx_reads_two_sheets_and_does_not_evaluate_formula(self):
        workbook = """<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
          <sheets><sheet name="One" r:id="r1"/><sheet name="Two" r:id="r2"/></sheets></workbook>"""
        relationships = """<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/>
          <Relationship Id="r2" Target="/xl/worksheets/sheet2.xml"/></Relationships>"""
        worksheet = """<worksheet><sheetData>
          <row r="1"><c r="A1" t="inlineStr"><is><t>Record ID</t></is></c><c r="B1" t="inlineStr"><is><t>Value</t></is></c></row>
          <row r="2"><c r="A2" t="inlineStr"><is><t>fixture-1</t></is></c><c r="B2"><f>1+2</f></c></row>
        </sheetData></worksheet>"""
        data = archive({
            "xl/workbook.xml": workbook, "xl/_rels/workbook.xml.rels": relationships,
            "xl/worksheets/sheet1.xml": worksheet, "xl/worksheets/sheet2.xml": worksheet,
        })
        result = extract("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", data)
        self.assertEqual([row["sheet"] for row in result["records"]], ["One", "Two"])
        self.assertEqual(result["records"][0]["submitted"]["Value"], "")

    def test_zip_is_manifest_only_and_rejects_unsafe_member_paths(self):
        contents = b"synthetic"
        result = extract("application/zip", archive({"docs/example.txt": contents}))
        self.assertEqual(result["records"], [])
        self.assertEqual(result["members"][0]["sha256"], sha256(contents).hexdigest())
        with self.assertRaises(ValueError):
            extract("application/zip", archive({"../outside.txt": contents}))

    def test_corrupt_workbook_and_size_limits(self):
        with self.assertRaises(ValueError):
            extract("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"not a workbook")
        with self.assertRaises(ValueError):
            extract("text/markdown", b"x" * (8 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "archive_limit"):
            extract("application/zip", archive({"synthetic.txt": b"x" * 200_000}, ZIP_DEFLATED))

    @unittest.skipUnless(shutil.which("pdftotext") and Path("/usr/bin/pdftotext").is_file(), "Poppler unavailable")
    def test_synthetic_pdf_has_numbered_text(self):
        stream = b"BT /F1 14 Tf 50 80 Td (Synthetic PDF) Tj ET"
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 150] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        raw = b"%PDF-1.4\n"
        offsets = []
        for index, value in enumerate(objects, 1):
            offsets.append(len(raw))
            raw += f"{index} 0 obj\n".encode() + value + b"\nendobj\n"
        xref = len(raw)
        raw += b"xref\n0 6\n0000000000 65535 f \n"
        raw += b"".join(f"{offset:010} 00000 n \n".encode() for offset in offsets)
        raw += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        result = extract("application/pdf", raw)
        self.assertEqual(result["records"][0]["page"], 1)
        self.assertIn("Synthetic PDF", result["records"][0]["text"])
