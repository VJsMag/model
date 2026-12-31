"""Read and analyze exact, rights-cleared local visual snapshots from the workstation."""

from dataclasses import asdict, dataclass
from fractions import Fraction
from hashlib import sha256
import json
from collections.abc import Callable
from pathlib import Path
import re

from .composition_analysis import Vision, analyze, rubric
from .composition_types import Context, Frame, MAX_FRAMES, MAX_INPUT, MAX_SEQUENCE_PIXELS, PROFILE, Point, read_ppm
from .composition_vision import LocalVision
from .decision_journal import DecisionJournal
from .lineage import RevisionKey
from .rights import MediaKind, RightsRequest, RightsScope, Use
from .workstation_files import Config, atomic_write, digest_value, json_private, keys, read_private, unique

_KINDS = frozenset({MediaKind.ARTWORK, MediaKind.FOOTAGE, MediaKind.DERIVATIVE})
_MAX_MANIFEST = 16384
_ATTACHMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,117}\.ppm")


@dataclass(frozen=True)
class Asset:
    source: RevisionKey
    component: RevisionKey
    snapshot_sha256: str
    path: Path
    context: Context

    def __post_init__(self) -> None:
        digest_value(self.snapshot_sha256)
        if (type(self.context) is not Context or not self.path.is_absolute()
                or self.path.suffix not in {".ppm", ".json"}):
            raise ValueError("local_composition_asset_required")


def _bytes(path: Path, digest: str, limit: int) -> bytes:
    raw = read_private(path, limit)
    if sha256(raw).hexdigest() != digest:
        raise ValueError("composition_snapshot_mismatch")
    return raw


def _frames(asset: Asset, authorize: Callable[[], None]) -> tuple[tuple[Frame, ...], tuple[str, ...]]:
    raw = _bytes(asset.path, asset.snapshot_sha256, MAX_INPUT if asset.path.suffix == ".ppm" else _MAX_MANIFEST)
    if asset.path.suffix == ".ppm":
        return (Frame(read_ppm(raw)),), (asset.snapshot_sha256,)
    manifest = keys(json.loads(raw, object_pairs_hook=unique), "schema profile frames")
    if (type(manifest["schema"]) is not int or manifest["schema"] != 1 or manifest["profile"] != PROFILE
            or type(manifest["frames"]) is not list or not 1 <= len(manifest["frames"]) <= MAX_FRAMES):
        raise ValueError("invalid_composition_manifest")
    frames, hashes = [], []
    pixels = 0
    for value in manifest["frames"]:
        row = keys(value, "file sha256 stream ordinal pts time_base")
        if (type(row["file"]) is not str or _ATTACHMENT.fullmatch(row["file"]) is None
                or type(row["time_base"]) is not str or re.fullmatch(r"[1-9][0-9]{0,9}/[1-9][0-9]{0,9}", row["time_base"]) is None):
            raise ValueError("invalid_composition_attachment")
        point = Point(row["stream"], row["ordinal"], row["pts"], Fraction(row["time_base"]))
        digest = digest_value(row["sha256"])
        authorize()
        raster = read_ppm(_bytes(asset.path.parent / row["file"], digest, MAX_INPUT))
        pixels += raster.width * raster.height
        if pixels > MAX_SEQUENCE_PIXELS:
            raise ValueError("composition_sequence_limit")
        frames.append(Frame(raster, point))
        hashes.append(digest)
    return tuple(frames), tuple(hashes)


def inspect_asset(journal: DecisionJournal, selected: Config, asset: Asset, output: Path, *,
                  vision: Vision | None = None) -> dict:
    uses = (Use.VIEW, Use.DECODE, Use.ANALYZE) + ((Use.VISION,) if vision is not None else ())
    scopes = tuple(RightsRequest(asset.component, RightsScope(
        use, selected.territory, "visual-composition", selected.purpose, selected.article)) for use in uses)

    def verify() -> None:
        with journal.media_snapshot_access(asset.source, asset.snapshot_sha256, asset.component,
                                          scopes, kinds=_KINDS) as allowed:
            if not allowed:
                raise PermissionError("composition_rights_required")

    verify()
    frames, hashes = _frames(asset, verify)
    annotated = analyze(frames, asset.context, vision=vision, authorize=verify)
    for result, digest in zip(annotated["frames"], hashes, strict=True):
        result["attachment_sha256"] = digest
    annotated.update(source=asdict(asset.source), component=asdict(asset.component),
                     source_snapshot_sha256=asset.snapshot_sha256, review_rubric=rubric())
    if isinstance(vision, LocalVision):
        annotated["requested_local_model_sha256"] = vision.model_sha256
    with journal.media_snapshot_access(asset.source, asset.snapshot_sha256, asset.component,
                                      scopes, kinds=_KINDS) as allowed:
        if not allowed:
            raise PermissionError("composition_rights_required")
        atomic_write(output, annotated)
    return {"status": "human_review_required", "frames": len(frames),
            "vision_requested": vision is not None, "vision_statuses": sorted({frame["vision"]["status"]
                                                                               for frame in annotated["frames"]}),
            "model_candidates": sum(len(frame["vision"]["suggestions"]) for frame in annotated["frames"])}


def composition(root: Path, selected: Config, request: Path, output: Path, vision_config: Path | None) -> dict:
    row = keys(json_private(request), "source component snapshot_sha256 path context profile")
    if row["profile"] != PROFILE:
        raise ValueError("declared_srgb_rgb8_required")
    asset = Asset(RevisionKey(**keys(row["source"], "namespace identifier revision")),
                  RevisionKey(**keys(row["component"], "namespace identifier revision")),
                  row["snapshot_sha256"], Path(row["path"]), Context(row["context"]))
    vision = None
    if vision_config is not None:
        worker = keys(json_private(vision_config), "endpoint model_sha256")
        vision = LocalVision(Path(worker["endpoint"]), worker["model_sha256"])
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        return inspect_asset(journal, selected, asset, output, vision=vision)
