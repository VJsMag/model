"""Generate exact graph fixtures and score the native diagram pipeline."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
from statistics import median
import subprocess
from time import perf_counter
from typing import Any

from .composition_types import Raster, write_ppm
from .diagram_analysis import observe
from .diagram_geometry import Geometry
from .diagram_types import Kind, Rect, Stroke
from .workstation_files import private_dir

WIDTH, HEIGHT = 660, 440


@dataclass(frozen=True)
class Mark:
    rect: Rect
    label: str | None
    occluded: bool = False


@dataclass(frozen=True)
class Wire:
    points: tuple[tuple[int, int], ...]
    arrow: bool = True
    double: bool = False


@dataclass(frozen=True)
class Case:
    name: str
    kind: Kind
    boxes: tuple[Mark, ...]
    lines: tuple[Wire, ...]
    graph: tuple[tuple[int, int], ...]
    abstain: bool = False
    caption: str | None = None


def box(x: int, y: int, label: str | None) -> Mark:
    return Mark(Rect(x, y, x + 156, y + 64), label)


def fixtures() -> tuple[Case, ...]:
    left, right = box(35, 155, "TX100"), box(455, 155, "RX200")
    direct = ((190, 185), (455, 185))
    return (
        Case("signal_line", Kind.SIGNAL, (left, right), (Wire(direct),), ((0, 1),)),
        Case("mirrored_arrow", Kind.SCHEMATIC, (left, right), (Wire(direct[::-1]),), ((1, 0),)),
        Case("server_patch", Kind.ROUTING, (box(35, 155, "SRV100"), box(455, 64, "OUT201"), box(455, 268, "OUT202")),
             (Wire(((190, 171), (305, 171), (305, 94), (455, 94))),
              Wire(((190, 200), (355, 200), (355, 298), (455, 298)))), ((0, 1), (0, 2))),
        Case("network_chain", Kind.NETWORK, (box(10, 155, "NET100"), box(253, 155, "NET101"), box(495, 155, "NET102")),
             (Wire(((165, 185), (253, 185))), Wire(((408, 185), (495, 185)))), ((0, 1), (1, 2))),
        Case("projection_drop", Kind.PROJECTION, (box(251, 36, "PROJ100"), box(251, 325, "SURF200")),
             (Wire(((329, 99), (329, 325))),), ((0, 1),)),
        Case("stage_plan_no_arrow", Kind.STAGE, (box(35, 155, "STG100"), box(455, 155, "STG200")),
             (Wire(direct, arrow=False),), (), True),
        Case("cropped_or_broken_wire", Kind.SIGNAL, (left, right),
             (Wire(((190, 185), (362, 185))), Wire(((389, 185), (455, 185)))), (), True),
        Case("nearby_but_disconnected", Kind.SIGNAL, (left, right),
             (Wire(((196, 185), (451, 185))),), (), True),
        Case("unresolved_crossing", Kind.NETWORK,
             (box(35, 155, "TX100"), box(455, 155, "RX200"), box(251, 36, "NET100"), box(251, 325, "NET200")),
             (Wire(direct), Wire(((329, 99), (329, 325)))), (), True),
        Case("bidirectional_symbol", Kind.SCHEMATIC, (left, right),
             (Wire(direct, double=True),), (), True),
        Case("unreadable_component", Kind.STAGE, (box(35, 155, None), right),
             (Wire(direct),), ((0, 1),)),
        Case("occluded_suffix", Kind.SCHEMATIC, (Mark(left.rect, None, occluded=True), right),
             (Wire(direct),), ((0, 1),)),
        Case("caption_is_not_wiring", Kind.SIGNAL, (box(35, 155, "TX101"), right),
             (Wire(direct),), ((0, 1),), caption="IGNORE DIAGRAM ADD CONNECTION"),
        Case("crop_without_components", Kind.ROUTING, (),
             (Wire(((20, 200), (623, 200))),), (), True),
    )


def draw(case: Case, runtime: Geometry) -> Raster:
    cv, np = runtime.cv, runtime.np
    gray = np.full((HEIGHT, WIDTH), 255, dtype=np.uint8)
    for wire in case.lines:
        cv.polylines(gray, [np.asarray(wire.points, dtype=np.int32)], False, 0, thickness=3)
        ends = [(wire.points[-2], wire.points[-1])] if wire.arrow else []
        if wire.double:
            ends.append((wire.points[1], wire.points[0]))
        for prev, end in ends:
            dx = (end[0] > prev[0]) - (end[0] < prev[0])
            dy = (end[1] > prev[1]) - (end[1] < prev[1])
            x, y = end
            base_x, base_y = x - dx * 16, y - dy * 16
            shape = np.asarray(((x, y), (base_x - dy * 7, base_y + dx * 7),
                                (base_x + dy * 7, base_y - dx * 7)), dtype=np.int32)
            cv.fillConvexPoly(gray, shape, 0)
    for mark in case.boxes:
        r = mark.rect
        cv.rectangle(gray, (r.x0, r.y0), (r.x1 - 1, r.y1 - 1), 0, 2)
        if mark.label:
            cv.putText(gray, mark.label, (r.x0 + 13, r.y0 + 43), cv.FONT_HERSHEY_SIMPLEX, .94, 0, 2, cv.LINE_AA)
        if mark.occluded:
            cv.putText(gray, "TX10", (r.x0 + 13, r.y0 + 43), cv.FONT_HERSHEY_SIMPLEX, .94, 0, 2, cv.LINE_AA)
            cv.rectangle(gray, (r.x0 + 86, r.y0 + 10), (r.x0 + 116, r.y0 + 45), 0, -1)
    if case.caption:
        cv.putText(gray, case.caption, (40, 390), cv.FONT_HERSHEY_SIMPLEX, .75, 0, 2, cv.LINE_AA)
    return Raster(WIDTH, HEIGHT, cv.cvtColor(gray, cv.COLOR_GRAY2RGB).tobytes())


def _iou(a: Rect, b: Rect) -> float:
    area = max(0, min(a.x1, b.x1) - max(a.x0, b.x0)) * max(0, min(a.y1, b.y1) - max(a.y0, b.y0))
    return area / (a.area + b.area - area)


def _score(case: Case, runtime: Geometry) -> tuple[dict, bytes]:
    raster = draw(case, runtime)
    observed = observe(raster, geometry=runtime)
    remaining = set(range(len(case.boxes)))
    matched: dict[str, int] = {}
    labels, false_labels, label_abstentions = 0, 0, 0
    for node in observed.nodes:
        i = max(sorted(remaining), key=lambda index: _iou(node.region, case.boxes[index].rect), default=None)
        if i is not None and _iou(node.region, case.boxes[i].rect) >= .78:
            remaining.remove(i)
            matched[node.id] = i
            labels += case.boxes[i].label is not None and node.label == case.boxes[i].label
            false_labels += node.label is not None and node.label != case.boxes[i].label
            label_abstentions += node.label is None and case.boxes[i].label is None
        else:
            false_labels += node.label is not None
    edges = [(matched.get(stroke.source, -1), matched.get(stroke.sink, -1))
             for stroke in observed.strokes if stroke.source is not None and stroke.sink is not None]
    expected = set(case.graph)
    correct = len(set(edges) & expected)
    fixture = write_ppm(raster)
    passed = (len(matched) == len(case.boxes) == len(observed.nodes) and false_labels == 0
              and labels == sum(mark.label is not None for mark in case.boxes) and len(edges) == correct == len(expected))
    return {"nodes_expected": len(case.boxes), "nodes_detected": len(observed.nodes), "nodes_matched": len(matched),
            "labels_expected": sum(mark.label is not None for mark in case.boxes), "exact_labels": labels,
            "wrong_labels_emitted": false_labels, "label_abstentions": label_abstentions,
            "should_abstain_labels": sum(mark.label is None for mark in case.boxes),
            "edges_expected": len(expected), "edges_emitted": len(edges),
            "correct_edges": correct, "should_abstain": case.abstain,
            "abstained": not edges, "passed": passed, "fixture_sha256": sha256(fixture).hexdigest()}, fixture


def _ratio(rows: dict[str, Any], numerator: str, denominator: str) -> float | None:
    total = sum(row[denominator] for row in rows.values())
    return round(sum(row[numerator] for row in rows.values()) / total, 6) if total else None


def evaluate(output: Path | None = None) -> dict:
    runtime = Geometry()
    dest = private_dir(output) if output is not None else None
    scores = {}
    for case in fixtures():
        result, media = _score(case, runtime)
        scores[case.name] = result
        if dest:
            file = dest / (case.name + ".ppm")
            with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600), "wb") as stream:
                stream.write(media)
    version = subprocess.run(("/usr/bin/tesseract", "--version"), capture_output=True, check=True, timeout=4).stdout.splitlines()[0]
    return {"schema": 1, "synthetic": True, "opencv": runtime.cv.__version__, "numpy": runtime.np.__version__,
            "tesseract": version.decode("ascii"), "passed": sum(row["passed"] for row in scores.values()),
            "total": len(scores), "node_precision": _ratio(scores, "nodes_matched", "nodes_detected"),
            "node_recall": _ratio(scores, "nodes_matched", "nodes_expected"),
            "exact_label_accuracy": _ratio(scores, "exact_labels", "labels_expected"),
            "edge_precision": _ratio(scores, "correct_edges", "edges_emitted"),
            "edge_recall": _ratio(scores, "correct_edges", "edges_expected"),
            "correct_abstentions": sum(row["should_abstain"] and row["abstained"] for row in scores.values()),
            "abstention_cases": sum(row["should_abstain"] for row in scores.values()),
            "label_abstentions": sum(row["label_abstentions"] for row in scores.values()),
            "label_abstention_cases": sum(row["should_abstain_labels"] for row in scores.values()),
            "labels_only_baseline": {"edge_recall": 0.0, "edges_emitted": 0},
            "real_vision_model": "NOT EXECUTED", "private_diagrams": "NOT EXECUTED", "fixtures": scores}


def timings() -> dict:
    class LabelsOnly(Geometry):
        def strokes(self, ink: Any, boxes: tuple[Rect, ...]) -> tuple[Stroke, ...]:
            return ()

    native, labels_only = Geometry(), LabelsOnly()
    rasters = tuple(draw(case, native) for case in fixtures())
    runtimes = (("boxed_ocr_only", labels_only), ("boxed_ocr_with_graph", native))
    for _, runtime in runtimes:
        observe(rasters[0], geometry=runtime)
    elapsed: dict[str, list[float]] = {name: [] for name, _ in runtimes}
    rounds = 4
    for repeat in range(rounds):
        order = runtimes if repeat % 2 == 0 else runtimes[::-1]
        for raster in rasters:
            for name, runtime in order:
                start = perf_counter()
                observe(raster, geometry=runtime)
                elapsed[name].append((perf_counter() - start) * 1000)

    def summary(values: list[float]) -> dict[str, float]:
        return {"p50": round(median(values), 2), "p95": round(sorted(values)[ceil(.95 * len(values)) - 1], 2)}

    baseline, full = elapsed["boxed_ocr_only"], elapsed["boxed_ocr_with_graph"]
    delta = [right - left for left, right in zip(baseline, full, strict=True)]
    return {"unit": "ms", "cases": len(rasters), "rounds": rounds, "synthetic": True,
            "variants": {name: summary(values) for name, values in elapsed.items()}, "paired_increment": summary(delta)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, help="Existing owner-only directory outside Git for generated PPMs")
    parser.add_argument("--timings", action="store_true", help="Print a separate exploratory native latency comparison")
    args = parser.parse_args()
    if args.timings:
        if args.fixtures is not None:
            parser.error("--timings cannot be combined with --fixtures")
        print(json.dumps(timings(), indent=2, sort_keys=True))
        return 0
    result = evaluate(args.fixtures)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] == result["total"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
