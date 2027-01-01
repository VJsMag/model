"""Private diagram review over current, exact media and terminal evidence rights."""

from dataclasses import asdict
from pathlib import Path

from .composition_local import _bytes
from .composition_types import PROFILE, read_ppm
from .composition_vision import LocalVision
from .decision_journal import DecisionJournal
from .diagram_analysis import observe, report
from .diagram_geometry import GeometryUnavailable
from .diagram_types import Kind, MAX_PIXELS
from .diagram_validation import parse_catalog, validate_strokes
from .diagram_vision import DiagramVision, Vision, validate_flags
from .lineage import RevisionKey
from .rights import MediaKind, RightsRequest, RightsScope, Use
from .workstation_files import Config, atomic_write, digest_value, json_private, keys

_KINDS = frozenset({MediaKind.ARTWORK, MediaKind.DERIVATIVE, MediaKind.PUBLICATION, MediaKind.ORIGINAL_FILE})


def inspect_diagram(journal: DecisionJournal, selected: Config, raw: object, output: Path, *,
                    vision: Vision | None = None) -> dict:
    row = keys(raw, "source component snapshot_sha256 path kind profile terminals")
    if row["profile"] != PROFILE:
        raise ValueError("declared_diagram_srgb_required")
    source = RevisionKey(**keys(row["source"], "namespace identifier revision"))
    component = RevisionKey(**keys(row["component"], "namespace identifier revision"))
    digest = digest_value(row["snapshot_sha256"])
    path = Path(row["path"])
    if not path.is_absolute() or path.suffix != ".ppm":
        raise ValueError("private_diagram_ppm_required")
    kind = Kind(row["kind"])
    catalog = parse_catalog(row["terminals"])
    uses = (Use.VIEW, Use.DECODE, Use.ANALYZE) + ((Use.VISION,) if vision is not None else ())
    scopes = tuple(RightsRequest(component, RightsScope(
        use, selected.territory, "diagram-review", selected.purpose, selected.article)) for use in uses)

    def verify() -> None:
        with journal.media_snapshot_access(source, digest, component, scopes, kinds=_KINDS) as allowed:
            if not allowed:
                raise PermissionError("diagram_review_rights_required")

    with journal.media_snapshot_access(source, digest, component, scopes, kinds=_KINDS) as allowed:
        if not allowed:
            raise PermissionError("diagram_review_rights_required")
        raster = read_ppm(_bytes(path, digest, MAX_PIXELS * 3 + 1024))
    verify()
    observed = observe(raster)
    flags: dict = {"status": "NOT EXECUTED", "flags": []}
    if vision is not None:
        verify()
        try:
            flags = validate_flags(vision.suggest(raster, observed), raster.digest, observed)
        except PermissionError:
            raise
        except (ValueError, OSError, RecursionError):
            flags = {"status": "model_unavailable_or_invalid", "flags": []}
    with journal.media_snapshot_with_evidence(
        source, digest, component, scopes, kinds=_KINDS,
        binding_ids=tuple(item.binding for item in catalog), view_scope=selected.scope(Use.VIEW),
    ) as (allowed, admitted):
        if not allowed:
            raise PermissionError("diagram_review_rights_required")
        checks = validate_strokes(observed.nodes, observed.strokes, catalog, admitted, diagram_source_id=source.id)
        result = report(kind, raster, observed, checks)
        result.update(source=asdict(source), component=asdict(component), source_snapshot_sha256=digest, vision=flags)
        if isinstance(vision, DiagramVision):
            result["requested_local_model_sha256"] = vision.worker.model_sha256
        atomic_write(output, result)
    return {"status": "human_review_required", "components": len(observed.nodes),
            "directed_candidates": sum(stroke.source is not None for stroke in observed.strokes),
            "ocr_status": observed.ocr_status, "vision_status": flags["status"]}


def diagram(root: Path, selected: Config, request: Path, output: Path, vision_config: Path | None) -> tuple[dict, int]:
    vision = None
    if vision_config is not None:
        worker = keys(json_private(vision_config), "endpoint model_sha256")
        vision = DiagramVision(LocalVision(Path(worker["endpoint"]), worker["model_sha256"]))
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        try:
            return inspect_diagram(journal, selected, json_private(request), output, vision=vision), 0
        except GeometryUnavailable:
            return {"status": "approved_opencv_runtime_unavailable"}, 4
