"""Compare measured presentation timing with a separately reviewed timing reference."""

from dataclasses import asdict, dataclass
from enum import StrEnum
from fractions import Fraction
import re

from .av_sync import Options
from .decision_journal import WorkstationEvidence
from .lineage import RevisionKey, SourceKind
from .workstation_files import digest_value, keys


class ReferenceKind(StrEnum):
    TECHNICAL = "technical"
    ARTISTIC = "artistic"


@dataclass(frozen=True)
class Reference:
    binding: str
    kind: ReferenceKind
    offset: Fraction
    tolerance: Fraction

    def __post_init__(self) -> None:
        digest_value(self.binding)
        if (type(self.kind) is not ReferenceKind or type(self.offset) is not Fraction
                or type(self.tolerance) is not Fraction or not -2 <= self.offset <= 2
                or not 0 <= self.tolerance <= 1 or max(self.offset.denominator, self.tolerance.denominator) > 10**9):
            raise ValueError("invalid_av_sync_reference")

    def reviewed_statement(self, source: RevisionKey) -> str:
        return (f"{self.kind.value} AV timing reference for source {source.id}: "
                f"audio minus picture {self.offset} seconds, tolerance {self.tolerance} seconds.")


def _fraction(value: object) -> Fraction:
    if type(value) is not str or re.fullmatch(r"-?\d{1,9}(?:\.\d{1,9}|/[1-9]\d{0,8})?", value) is None:
        raise ValueError("invalid_sync_rational")
    return Fraction(value)


def parse_options(value: object) -> tuple[Options, Reference | None]:
    row = keys(value, "max_lag_seconds nominal_fps reference")
    options = Options(_fraction(row["max_lag_seconds"]), _fraction(row["nominal_fps"])
                      if row["nominal_fps"] is not None else None)
    if row["reference"] is None:
        return options, None
    target = keys(row["reference"], "binding kind offset_seconds tolerance_seconds")
    return options, Reference(target["binding"], ReferenceKind(target["kind"]), _fraction(target["offset_seconds"]),
                              _fraction(target["tolerance_seconds"]))


def compare_reference(report: dict, reference: Reference, source: RevisionKey, record: WorkstationEvidence) -> None:
    authorities = ({SourceKind.ARTIST, SourceKind.EVENT, SourceKind.INTERVIEW}
                   if reference.kind is ReferenceKind.ARTISTIC else
                   {SourceKind.STANDARD, SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.REPRODUCED_TEST, SourceKind.MANUFACTURER})
    if (record.binding_id != reference.binding or record.statement != reference.reviewed_statement(source)
            or record.citation.authority not in authorities):
        raise PermissionError("sync_reference_requires_exact_reviewed_claim")
    estimates = [
        (abs(Fraction(pair["audio_minus_picture_seconds"]) - reference.offset),
         Fraction(pair["sample_resolution_bound_seconds"])) for pair in report.get("pairs", ())
    ]
    if not estimates:
        status = "measurement_unavailable"
    elif any(delta - margin > reference.tolerance for delta, margin in estimates):
        status = "outside_documented_tolerance"
    elif all(delta + margin <= reference.tolerance for delta, margin in estimates):
        status = "within_documented_tolerance"
    else:
        status = "indeterminate_at_sample_resolution"
    report["intent"] = "documented_artistic_offset" if reference.kind is ReferenceKind.ARTISTIC else "unestablished"
    report["reference_assessment"] = {"status": status, "scope": "matched_visual_audio_candidates",
                                     "kind": reference.kind, "binding_id": reference.binding,
                                     "offset_seconds": str(reference.offset), "tolerance_seconds": str(reference.tolerance),
                                     "citation": asdict(record.citation)}
