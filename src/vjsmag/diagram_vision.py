"""Optional local worker can flag existing observations, never create graph data."""

from base64 import b64encode
from dataclasses import asdict
from typing import Protocol

from .composition_types import PROFILE, Raster
from .composition_vision import LocalVision
from .diagram_analysis import Observed
from .diagram_geometry import Geometry
from .diagram_types import Node, Stroke

_ACTIONS = {
    "verify_arrow": "Verify this directional mark against the original drawing.",
    "verify_junction": "Verify the crossing or junction in the original drawing.",
    "verify_endpoint": "Verify where this line terminates in the original drawing.",
    "verify_label": "Verify the component label in the original drawing.",
}


class Vision(Protocol):
    def suggest(self, raster: Raster, observed: Observed) -> object: ...


class DiagramVision:
    def __init__(self, worker: LocalVision) -> None:
        self.worker = worker

    def suggest(self, raster: Raster, observed: Observed) -> object:
        runtime = Geometry()
        ratio = min(1.0, 384 / max(raster.width, raster.height))
        width, height = max(1, round(raster.width * ratio)), max(1, round(raster.height * ratio))
        rgb = runtime.np.frombuffer(raster.rgb, dtype=runtime.np.uint8).reshape((raster.height, raster.width, 3))
        thumbnail = runtime.cv.resize(rgb, (width, height), interpolation=runtime.cv.INTER_AREA)
        items: tuple[Node | Stroke, ...] = (*observed.nodes, *observed.strokes)
        raw = self.worker.exchange({
            "schema": 1, "task": "diagram_review_flags", "profile": PROFILE, "frame_sha256": raster.digest,
            "size": [raster.width, raster.height], "thumbnail_size": [width, height],
            "rgb_base64": b64encode(thumbnail.tobytes()).decode("ascii"),
            "observations": [{"id": item.id, "region": asdict(item.region)}
                             for item in items],
            "actions": list(_ACTIONS),
        })
        if set(raw) != {"model_sha256", "frame_sha256", "flags"}:
            raise ValueError("invalid_diagram_vision_response")
        return {"frame_sha256": raw["frame_sha256"], "flags": raw["flags"]}


def validate_flags(raw: object, digest: str, observed: Observed) -> dict:
    if (type(raw) is not dict or set(raw) != {"frame_sha256", "flags"} or raw["frame_sha256"] != digest
            or type(raw["flags"]) is not list or len(raw["flags"]) > 24):
        return {"status": "model_response_rejected", "flags": []}
    nodes = {item.id: item.region for item in observed.nodes}
    strokes = {item.id: item.region for item in observed.strokes}
    flags = {}
    rejected = 0
    for row in raw["flags"]:
        if (type(row) is not dict or set(row) != {"id", "action"}
                or type(row["id"]) is not str or type(row["action"]) is not str):
            rejected += 1
            continue
        key, action = row["id"], row["action"]
        candidates = nodes if action == "verify_label" else strokes
        if key not in candidates or action not in _ACTIONS or (key, action) in flags:
            rejected += 1
            continue
        flags[(key, action)] = {"id": key, "action": action, "region": asdict(candidates[key]), "text": _ACTIONS[action]}
    return {"status": "human_review_required" if flags or not rejected else "model_response_rejected",
            "flags": list(flags.values()), "rejected": rejected}
