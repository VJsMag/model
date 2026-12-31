"""Private motion reports for exact rights-cleared short media revisions."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from .decision_journal import DecisionJournal
from .lineage import RevisionKey
from .motion_analysis import analyze
from .motion_flow import OpenCV, OpenCVUnavailable
from .motion_media import IsolationUnavailable, decode
from .motion_types import MAX_CLIP_BYTES
from .rights import MediaKind, RightsRequest, RightsScope, Use
from .workstation_files import Config, atomic_write, digest_value, json_private, keys, read_private

_KINDS = frozenset({MediaKind.ARTWORK, MediaKind.FOOTAGE, MediaKind.DERIVATIVE, MediaKind.RECORDING})


@dataclass(frozen=True)
class Asset:
    source: RevisionKey
    component: RevisionKey
    snapshot_sha256: str
    path: Path
    audio: bool

    def __post_init__(self) -> None:
        digest_value(self.snapshot_sha256)
        if not self.path.is_absolute() or type(self.audio) is not bool:
            raise ValueError("private_motion_asset_required")


def inspect_asset(journal: DecisionJournal, selected: Config, asset: Asset, output: Path) -> dict:
    scopes = tuple(RightsRequest(asset.component, RightsScope(
        use, selected.territory, "motion-review", selected.purpose, selected.article
    )) for use in (Use.VIEW, Use.DECODE, Use.ANALYZE))

    def verify() -> None:
        with journal.media_snapshot_access(asset.source, asset.snapshot_sha256, asset.component,
                                          scopes, kinds=_KINDS) as allowed:
            if not allowed:
                raise PermissionError("motion_rights_required")

    verify()
    runtime = OpenCV()
    raw = read_private(asset.path, MAX_CLIP_BYTES)
    if sha256(raw).hexdigest() != asset.snapshot_sha256:
        raise ValueError("motion_snapshot_mismatch")
    verify()
    clip = decode(raw, audio=asset.audio)
    verify()
    try:
        result = analyze(clip, runtime)
    except runtime.cv.error as exc:
        raise ValueError("opencv_motion_analysis_failed") from exc
    result.update(source=asdict(asset.source), component=asdict(asset.component),
                  source_snapshot_sha256=asset.snapshot_sha256, audio_requested=asset.audio)
    with journal.media_snapshot_access(asset.source, asset.snapshot_sha256, asset.component,
                                      scopes, kinds=_KINDS) as allowed:
        if not allowed:
            raise PermissionError("motion_rights_required")
        atomic_write(output, result)
    return {"status": "human_review_required", "frames": len(clip.points),
            "transitions": len(result["transitions"]), "audio_analyzed": clip.audio is not None}


def motion(root: Path, selected: Config, request: Path, output: Path) -> tuple[dict, int]:
    row = keys(json_private(request), "source component snapshot_sha256 path audio")
    asset = Asset(RevisionKey(**keys(row["source"], "namespace identifier revision")),
                  RevisionKey(**keys(row["component"], "namespace identifier revision")),
                  row["snapshot_sha256"], Path(row["path"]), row["audio"])
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        try:
            return inspect_asset(journal, selected, asset, output), 0
        except IsolationUnavailable:
            return {"status": "motion_namespace_unavailable"}, 4
        except OpenCVUnavailable:
            return {"status": "approved_opencv_runtime_unavailable"}, 4
