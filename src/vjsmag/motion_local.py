"""Private motion reports for exact rights-cleared short media revisions."""

from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from .av_sync import Options, analyze_sync
from .av_sync_reference import Reference, compare_reference, parse_options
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


def inspect_asset(journal: DecisionJournal, selected: Config, asset: Asset, output: Path, *,
                  sync_only: bool = False, sync_options: Options = Options(), reference: Reference | None = None) -> dict:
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
        result = (analyze_sync(clip, sync_options, runtime) if sync_only else
                  analyze(clip, runtime, sync_options=sync_options))
    except runtime.cv.error as exc:
        raise ValueError("opencv_motion_analysis_failed") from exc
    result.update(source=asdict(asset.source), component=asdict(asset.component),
                  source_snapshot_sha256=asset.snapshot_sha256, audio_requested=asset.audio)
    binding_ids = (reference.binding,) if reference else ()
    with journal.media_snapshot_with_evidence(asset.source, asset.snapshot_sha256, asset.component,
                                               scopes, kinds=_KINDS, binding_ids=binding_ids,
                                               view_scope=selected.scope(Use.VIEW)) as (allowed, evidence):
        if not allowed:
            raise PermissionError("motion_rights_required")
        if reference is not None:
            if len(evidence) != 1:
                raise PermissionError("current_sync_reference_required")
            compare_reference(result if sync_only else result["av_synchronization"], reference, asset.source, evidence[0])
        atomic_write(output, result)
    if sync_only:
        return {"status": result["status"], "frames": len(clip.points), "audio_analyzed": clip.audio is not None}
    return {"status": "human_review_required", "frames": len(clip.points),
            "transitions": len(result["transitions"]), "audio_analyzed": clip.audio is not None}



def motion(root: Path, selected: Config, request: Path, output: Path, *,
           sync_only: bool = False, options_file: Path | None = None) -> tuple[dict, int]:
    row = keys(json_private(request), "source component snapshot_sha256 path audio")
    asset = Asset(RevisionKey(**keys(row["source"], "namespace identifier revision")),
                  RevisionKey(**keys(row["component"], "namespace identifier revision")),
                  row["snapshot_sha256"], Path(row["path"]), row["audio"])
    options, reference = parse_options(json_private(options_file)) if options_file is not None else (Options(), None)
    with DecisionJournal(root / "journal", reviewers=selected.reviewers) as journal:
        try:
            return inspect_asset(journal, selected, asset, output, sync_only=sync_only,
                                 sync_options=options, reference=reference), 0
        except IsolationUnavailable:
            return {"status": "motion_namespace_unavailable"}, 4
        except OpenCVUnavailable:
            return {"status": "approved_opencv_runtime_unavailable"}, 4
