"""Bounded format parsing and the isolated worker entry point."""

import csv
from hashlib import sha256
import io
import json
from pathlib import PurePosixPath
import re
import resource
import subprocess
import sys
import tempfile
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

MAX_BYTES = 8 * 1024 * 1024
MAX_OUTPUT = 2 * 1024 * 1024
MAX_INFLATED = 16 * 1024 * 1024
MAX_ROWS = 4096
MAX_COLUMNS = 256
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _text(raw: bytes) -> str:
    return raw.decode("utf-8-sig")


def _archive(raw: bytes) -> dict[str, bytes]:
    contents: dict[str, bytes] = {}
    total = 0
    with ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        if len(members) > 256:
            raise ValueError("archive_limit")
        seen: set[str] = set()
        for member in members:
            name = member.filename
            path = PurePosixPath(name)
            if (
                len(name) > 1024 or path.is_absolute() or "\\" in name or ":" in name
                or any(part in {"", ".", ".."} for part in name.rstrip("/").split("/"))
                or any(ord(char) < 32 for char in name)
                or name in seen or member.flag_bits & 1
                or (member.external_attr >> 16) & 0o170000 == 0o120000
            ):
                raise ValueError("unsafe_archive_member")
            seen.add(name)
            if member.is_dir():
                continue
            total += member.file_size
            if total > MAX_INFLATED or member.file_size > 100 * max(1, member.compress_size):
                raise ValueError("archive_limit")
            with archive.open(member) as stream:
                value = stream.read(member.file_size + 1)
            if len(value) != member.file_size:
                raise ValueError("archive_size_mismatch")
            contents[name] = value
    return contents


def _table(rows: list[tuple[int, list[str]]], *, sheet: str | None = None) -> list[dict]:
    if not rows:
        return []
    first = rows[0][1]
    if first and all(header.strip() for header in first) and len(set(first)) == len(first):
        headers = first
        data = rows[1:]
    elif sheet is not None:
        headers = [f"column_{index + 1}" for index in range(max(len(row) for _, row in rows))]
        data = rows
    else:
        raise ValueError("invalid_headers")
    records = []
    for location, cells in data:
        if len(cells) > len(headers) or (sheet is None and len(cells) != len(headers)):
            raise ValueError("invalid_columns")
        submitted = {header: cells[index] if index < len(cells) else "" for index, header in enumerate(headers)}
        if not any(value.strip() for value in submitted.values()):
            continue
        record: dict = {"row": location, "submitted": submitted}
        if sheet is not None:
            record["sheet"] = sheet
        records.append(record)
    return records


def _delimited(raw: bytes, sep: str) -> list[dict]:
    reader = csv.reader(io.StringIO(_text(raw), newline=""), delimiter=sep, strict=True)
    rows: list[tuple[int, list[str]]] = []
    first_line = 1
    for row in reader:
        if len(rows) >= MAX_ROWS or len(row) > MAX_COLUMNS:
            raise ValueError("table_limit")
        if row:
            rows.append((first_line, row))
        first_line = reader.line_num + 1
    return _table(rows)


def _xml(raw: bytes) -> ElementTree.Element:
    text = _text(raw)
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("xml_declaration_forbidden")
    return ElementTree.fromstring(text)


def _tag(element: ElementTree.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _sheet_rows(sheet: ElementTree.Element, shared: list[str]) -> list[tuple[int, list[str]]]:
    rows: list[tuple[int, list[str]]] = []
    previous_row = 0
    for row in sheet.iter():
        if _tag(row) != "row":
            continue
        number = int(row.get("r", str(previous_row + 1)))
        if not previous_row < number <= 1_048_576 or len(rows) >= MAX_ROWS:
            raise ValueError("table_limit")
        previous_row = number
        cells: list[str] = []
        for cell in row:
            if _tag(cell) != "c":
                continue
            match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", cell.get("r", ""))
            if match is None or int(match[2]) != number:
                raise ValueError("invalid_cell")
            column = 0
            for letter in match[1]:
                column = column * 26 + ord(letter) - ord("A") + 1
            if column <= len(cells) or column > MAX_COLUMNS:
                raise ValueError("table_limit")
            values = [child.text or "" for child in cell if _tag(child) == "v"]
            value = values[0] if values else ""
            cell_type = cell.get("t")
            if cell_type == "s":
                if not value.isdecimal() or int(value) >= len(shared):
                    raise ValueError("invalid_shared_string")
                value = shared[int(value)]
            elif cell_type == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter() if _tag(node) == "t")
            cells.extend([""] * (column - len(cells) - 1))
            cells.append(value)
        if cells:
            rows.append((number, cells))
    return rows


def _workbook(raw: bytes) -> list[dict]:
    files = _archive(raw)
    relations = {}
    for rel in _xml(files["xl/_rels/workbook.xml.rels"]):
        target = rel.get("Target", "")
        relation_id = rel.get("Id", "")
        path = target[1:] if target.startswith("/") else "xl/" + target
        if (
            rel.get("TargetMode") != "External" and path.startswith("xl/worksheets/")
            and path in files and path.endswith(".xml")
        ):
            if not relation_id or relation_id in relations:
                raise ValueError("ambiguous_relationship")
            relations[relation_id] = path
    shared = []
    if "xl/sharedStrings.xml" in files:
        shared = [
            "".join(node.text or "" for node in item.iter() if _tag(node) == "t")
            for item in _xml(files["xl/sharedStrings.xml"]) if _tag(item) == "si"
        ]
    result = []
    names: set[str] = set()
    for sheet in _xml(files["xl/workbook.xml"]).iter():
        if _tag(sheet) != "sheet":
            continue
        name = sheet.get("name", "")
        if not name or name in names or len(names) >= 64:
            raise ValueError("invalid_sheet")
        names.add(name)
        relationship = next((value for key, value in sheet.attrib.items() if key.endswith("}id")), "")
        path = relations[relationship]
        result.extend(_table(_sheet_rows(_xml(files[path]), shared), sheet=name))
        if len(result) > MAX_ROWS:
            raise ValueError("table_limit")
    if not names:
        raise ValueError("invalid_workbook")
    return result


def _pdf(raw: bytes) -> list[dict]:
    with tempfile.TemporaryFile() as output:
        subprocess.run(
            ["/usr/bin/pdftotext", "-layout", "-", "-"], input=raw,
            stdout=output, stderr=subprocess.DEVNULL, check=True, timeout=8,
        )
        output.seek(0)
        text = _text(output.read(MAX_OUTPUT + 1))
    if len(text.encode()) > MAX_OUTPUT:
        raise ValueError("extraction_limit")
    return [{"page": page, "text": value} for page, value in enumerate(text.split("\f"), 1) if value.strip()]


def _sections(content: str, markdown: bool) -> list[dict]:
    starts = [0]
    if markdown:
        starts.extend(match.start() for match in re.finditer(r"^#{1,6}[ \t]+", content, re.MULTILINE)
                      if match.start() > 0)
    return [{"start": start, "end": end, "text": content[start:end]}
            for start, end in zip(starts, (*starts[1:], len(content))) if content[start:end].strip()]


def extract(mime: str, raw: bytes) -> dict:
    if len(raw) > MAX_BYTES:
        raise ValueError("content_limit")
    members = []
    try:
        if mime == "text/csv":
            records = _delimited(raw, ",")
        elif mime == "text/tab-separated-values":
            records = _delimited(raw, "\t")
        elif mime in {XLSX, "application/vnd.google-apps.spreadsheet"}:
            records = _workbook(raw)
        elif mime in {"text/plain", "text/markdown", "text/x-markdown", "text/html",
                      "application/vnd.google-apps.document"}:
            records = _sections(_text(raw), markdown=mime in {"text/markdown", "text/x-markdown"})
        elif mime == "application/pdf":
            records = _pdf(raw)
        elif mime == "application/zip":
            records = []
            members = [{"name": name, "sha256": sha256(value).hexdigest(), "size": len(value)}
                       for name, value in sorted(_archive(raw).items())]
        else:
            raise ValueError("unsupported_content")
    except (OSError, KeyError, UnicodeError, csv.Error, ElementTree.ParseError,
            BadZipFile, NotImplementedError, subprocess.SubprocessError) as exc:
        raise ValueError("invalid_document") from exc
    result = {"records": records, "members": members}
    if len(records) > MAX_ROWS or len(json.dumps(result, ensure_ascii=False).encode()) > MAX_OUTPUT:
        raise ValueError("extraction_limit")
    return result


def _worker() -> int:
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024, 384 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        result = extract(sys.argv[1], raw)
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())
        return 0
    except (ValueError, RuntimeError, MemoryError):
        return 3


if __name__ == "__main__":
    raise SystemExit(_worker())
