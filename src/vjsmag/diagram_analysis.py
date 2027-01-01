"""Combine independently observed ink and OCR without granting them technical authority."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from .composition_types import Raster
from .diagram_geometry import Geometry
from .diagram_ocr import OCRUnavailable, tesseract
from .diagram_types import Kind, MIN_OCR_CONFIDENCE, Node, Rect, Stroke, Word, supported_label

OCR = Callable[[bytes, int, int], tuple[Word, ...]]


@dataclass(frozen=True)
class Observed:
    nodes: tuple[Node, ...]
    strokes: tuple[Stroke, ...]
    ocr_status: str


def _node(id_: str, box: Rect, words: tuple[Word, ...], pgm: Any) -> Node:
    tokens = sorted((word for word in words if box.contains(word.region)), key=lambda word: (word.line, word.region.x0))
    regions = tuple(item.region for item in tokens)
    if not tokens:
        return Node(id_, box, None, (), "unreadable_or_unlabeled")
    confidence = min(token.confidence for token in tokens)
    if confidence < MIN_OCR_CONFIDENCE:
        return Node(id_, box, None, regions, "low_ocr_confidence", confidence)
    raw = " ".join(token.text for token in tokens)
    if len({token.line for token in tokens}) != 1 or not supported_label(raw):
        return Node(id_, box, None, regions, "ambiguous_label_layout", confidence)
    raster = pgm[box.y0:box.y1, box.x0:box.x1] < 160
    total = int(raster.sum())
    for item in regions:
        raster[max(0, item.y0 - box.y0 - 2):item.y1 - box.y0 + 2,
               max(0, item.x0 - box.x0 - 2):item.x1 - box.x0 + 2] = False
    if int(raster.sum()) > max(10, .09 * total):
        return Node(id_, box, None, regions, "incomplete_ocr_support", confidence)
    return Node(id_, box, raw, regions, "local_ocr_candidate", confidence)


def observe(raster: Raster, *, ocr: OCR | None = tesseract, geometry: Geometry | None = None) -> Observed:
    runtime = geometry or Geometry()
    gray = runtime.grayscale(raster)
    ink = runtime.ink(gray)
    boxes = runtime.boxes(ink)
    page = runtime.ocr_page(gray, boxes)
    status = "not_requested"
    tokens: tuple[Word, ...] = ()
    if boxes and ocr is not None:
        try:
            tokens = ocr(page, raster.width, raster.height)
            status = "executed"
        except OCRUnavailable:
            status = "unavailable"
    elif not boxes:
        status = "no_boxed_components"
    # Use the identical label crop to detect unexplained writing near accepted OCR tokens.
    canvas = runtime.np.frombuffer(page[-raster.width * raster.height:], dtype=runtime.np.uint8).reshape(gray.shape)
    nodes = tuple(_node(f"node-{index}", box, tokens, canvas) for index, box in enumerate(boxes, 1))
    return Observed(nodes, runtime.strokes(ink, boxes), status)


def diagnostics(observed: Observed, validation: list[dict]) -> list[dict]:
    decisions = {row["stroke"]: row for row in validation}
    findings = []
    for stroke in observed.strokes:
        valid = decisions.get(stroke.id)
        if valid and valid["status"] == "conflict":
            priority, check = 1, "Compare this arrow and its two terminal pins with the cited specifications in a read-only copy."
            stop = "Stop if the exact pin or revision cannot be reconciled."
        elif stroke.status != "visible_directed_candidate":
            priority, check = 2, "Inspect this stroke in a higher-resolution drawing or an original vector layer."
            stop = "Stop if the endpoint, crossing or directional symbol is still ambiguous."
        elif not valid or valid["status"] == "insufficient_reviewed_terminal_evidence":
            priority, check = 3, "Find the exact reviewed port declaration for each visible terminal label."
            stop = "Stop until the model, port and revision are established."
        else:
            priority, check = 4, "Review the indicated connection and compare the required signal mode against the offline rig plan."
            stop = "Stop before changing real equipment or making a claim about a hidden path."
        findings.append({"priority": priority, "stroke": stroke.id, "region": asdict(stroke.region), "check": check,
                         "stop_condition": stop})
    if not observed.nodes:
        return [{"priority": 1, "region": None, "check": "Inspect an original uncropped drawing with identifiable symbols.",
                 "stop_condition": "Stop if no supported component or direction is visible."}]
    return sorted(findings, key=lambda row: row["priority"])


def report(kind: Kind, raster: Raster, observed: Observed, validation: list[dict]) -> dict:
    return {"schema": 1, "kind": kind, "raster_sha256": raster.digest, "size": [raster.width, raster.height],
            "coordinate_system": "source raster pixels, top-left origin, half-open rectangles",
            "ocr_status": observed.ocr_status, "review_status": "human_review_required",
            "temporal_status": "single_raster_feed_state_unobserved",
            "nodes": [asdict(node) for node in observed.nodes], "strokes": [asdict(stroke) for stroke in observed.strokes],
            "interface_validation": validation, "diagnostics": diagnostics(observed, validation)}
