"""Bounded local OCR of a generated binary PGM page."""

import csv
from io import StringIO
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

from .diagram_types import Rect, Word

MAX_TSV = 256 * 1024
MAX_WORDS = 192
_HEADER = ["level", "page_num", "block_num", "par_num", "line_num", "word_num",
           "left", "top", "width", "height", "conf", "text"]


class OCRUnavailable(ValueError):
    pass


def parse_tsv(raw: bytes, width: int, height: int) -> tuple[Word, ...]:
    if len(raw) > MAX_TSV:
        raise ValueError("diagram_ocr_output_limit")
    rows = csv.reader(StringIO(raw.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE)
    if next(rows, []) != _HEADER:
        raise ValueError("invalid_diagram_ocr_format")
    result: list[Word] = []
    for row in rows:
        if len(row) != 12:
            raise ValueError("invalid_diagram_ocr_row")
        if row[0] != "5" or not row[11].strip():
            continue
        if not (all(re.fullmatch(r"[0-9]{1,6}", row[index]) for index in (2, 3, 4, 6, 7, 8, 9))
                and re.fullmatch(r"\d{1,3}(?:\.\d{1,12})?", row[10])):
            raise ValueError("invalid_diagram_ocr_provenance")
        x, y, w, h = (int(row[i]) for i in (6, 7, 8, 9))
        conf = float(row[10])
        token = row[11].strip()
        if (not 0 <= x < x + w <= width or not 0 <= y < y + h <= height or not 0 <= conf <= 100
                or len(token) > 96 or any(not char.isprintable() for char in token) or len(result) >= MAX_WORDS):
            raise ValueError("invalid_diagram_ocr_provenance")
        result.append(Word(token, Rect(x, y, x + w, y + h), (int(row[2]), int(row[3]), int(row[4])), conf))
    return tuple(result)


def tesseract(pgm: bytes, width: int, height: int) -> tuple[Word, ...]:
    """The trusted native program receives canonical gray pixels over stdin and no source path."""
    tessdata = Path("/usr/share/tesseract-ocr/5/tessdata")
    if not all(path.is_file() for path in (Path("/usr/bin/tesseract"), Path("/usr/bin/prlimit"),
                                           tessdata / "eng.traineddata", tessdata / "configs/tsv")):
        raise OCRUnavailable("diagram_ocr_runtime_unavailable")
    header = f"P5\n{width} {height}\n255\n".encode()
    if not 64 <= width <= 1600 or not 64 <= height <= 1600 or width * height > 1_600_000 or (
        len(pgm) != len(header) + width * height or not pgm.startswith(header)
    ):
        raise ValueError("canonical_bounded_pgm_required")
    command = ("/usr/bin/prlimit", f"--fsize={MAX_TSV}", "--as=1073741824", "--cpu=8", "--core=0", "--",
               "/usr/bin/tesseract", "stdin", "stdout", "--tessdata-dir", str(tessdata), "-l", "eng", "--psm", "11", "tsv")
    with tempfile.TemporaryFile() as output, subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
        env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}, start_new_session=True,
    ) as child:
        try:
            child.communicate(pgm, timeout=12)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            raise ValueError("diagram_ocr_timeout") from None
        if child.returncode:
            raise ValueError("diagram_ocr_failed")
        output.seek(0)
        data = output.read(MAX_TSV + 1)
    return parse_tsv(data, width, height)
