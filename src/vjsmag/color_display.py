"""Documented display capabilities and separately reviewed patch measurements."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
import json
from math import hypot

from .color_math import Triple, number, vector
from .color_pipeline import Basis, Provenance
from .color_signal import SignalEncoding
from .decision_journal import Citation, DecisionJournal
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind, text


@dataclass(frozen=True)
class DisplayIdentity:
    unit: str
    model: str
    firmware: str
    mode: str

    def __post_init__(self) -> None:
        for value in (self.unit, self.model, self.firmware, self.mode):
            text(value, limit=128)
            if value.strip().casefold() in {"unknown", "latest", "current", "*", "unspecified"}:
                raise ValueError("exact_display_unit_revision_and_mode_required")


@dataclass(frozen=True)
class Capability:
    display: DisplayIdentity
    accepted: tuple[SignalEncoding, ...]
    advertised_peak_cd_m2: float | None
    source: Provenance

    def __post_init__(self) -> None:
        if self.source.basis not in (Basis.DOCUMENTATION, Basis.SYNTHETIC):
            raise ValueError("capability_requires_documentation_or_synthetic_basis")
        if type(self.accepted) is not tuple or len(self.accepted) > 64 or len(set(self.accepted)) != len(self.accepted):
            raise ValueError("invalid_display_input_inventory")
        if self.advertised_peak_cd_m2 is not None:
            number(self.advertised_peak_cd_m2)
            if self.advertised_peak_cd_m2 <= 0:
                raise ValueError("invalid_advertised_display_peak")


def _xyz(xyz: Triple) -> None:
    vector(xyz)
    if any(value < 0 for value in xyz):
        raise ValueError("nonnegative_xyz_required")


@dataclass(frozen=True)
class Patch:
    id: str
    expected_xyz: Triple
    observed_xyz: Triple

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        _xyz(self.expected_xyz)
        _xyz(self.observed_xyz)


def _lab(value: Triple, white: Triple) -> Triple:
    delta = 6 / 29

    def f(component: float) -> float:
        return component**(1 / 3) if component > delta**3 else component / (3 * delta**2) + 4 / 29

    x, y, z = (f(sample / reference) for sample, reference in zip(value, white, strict=True))
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def delta_e76(expected: Triple, observed: Triple, white: Triple) -> float:
    """Compare two XYZ samples on a common scale using a declared reference white."""
    for value in (expected, observed, white):
        _xyz(value)
    if any(component <= 0 for component in white):
        raise ValueError("positive_reference_white_required")
    a, b = _lab(expected, white), _lab(observed, white)
    return hypot(*(x - y for x, y in zip(a, b, strict=True)))


@dataclass(frozen=True)
class Measurement:
    display: DisplayIdentity
    input_encoding: SignalEncoding
    instrument: str
    instrument_calibrated_on: date
    measured_on: date
    review_by: date
    method_and_conditions: str
    target_white_xyz: Triple
    observed_peak_cd_m2: float
    observed_black_cd_m2: float
    patches: tuple[Patch, ...]
    source: Provenance

    def __post_init__(self) -> None:
        if self.source.basis not in (Basis.MEASUREMENT, Basis.SYNTHETIC):
            raise ValueError("documentation_cannot_be_a_patch_measurement")
        for day in (self.instrument_calibrated_on, self.measured_on, self.review_by):
            if type(day) is not date:
                raise ValueError("explicit_measurement_dates_required")
        if not self.instrument_calibrated_on <= self.measured_on < self.review_by:
            raise ValueError("invalid_measurement_review_window")
        text(self.instrument, limit=128)
        text(self.method_and_conditions, limit=512)
        number(self.observed_peak_cd_m2)
        number(self.observed_black_cd_m2)
        if not 0 <= self.observed_black_cd_m2 < self.observed_peak_cd_m2:
            raise ValueError("invalid_observed_black_and_peak_levels")
        if type(self.patches) is not tuple or not 3 <= len(self.patches) <= 128 or len({item.id for item in self.patches}) != len(self.patches):
            raise ValueError("distinct_calibration_patches_required")
        _xyz(self.target_white_xyz)
        if any(value <= 0 for value in self.target_white_xyz):
            raise ValueError("positive_reference_white_required")

    @property
    def source_scope(self) -> str:
        display = self.display
        # The input colour pipeline and exact instrument/condition record remain bound by the claim digest.
        return "display-mode-v1-" + stable_id(display.unit, display.model, display.firmware, display.mode)

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        content = json.dumps(asdict(self), sort_keys=True, default=date.isoformat, allow_nan=False)
        revision = stable_id("display-patches-v1", content)
        return ClaimRevision(RevisionKey("color-display", self.source_scope, revision),
                             f"Scoped display patch measurement record {revision}.",
                             ClaimKind.FACT, ClaimScope.TECHNICAL, self.source_scope,
                             "Only the named unit, firmware, mode and conditions are covered.", supersedes)


@dataclass(frozen=True)
class PatchResult:
    id: str
    delta_e76: float


@dataclass(frozen=True)
class DisplayAssessment:
    capability_status: str
    measurement_status: str
    patch_errors: tuple[PatchResult, ...] = ()
    max_delta_e76: float | None = None
    limit_delta_e76: float | None = None
    sampled_patches_within_limit: bool | None = None
    citations: tuple[Citation, ...] = ()


def _patch_report(cap_status: str, measurement: Measurement, status: str, limit: float,
                  citations: tuple[Citation, ...] = ()) -> DisplayAssessment:
    errors = tuple(PatchResult(patch.id, delta_e76(patch.expected_xyz, patch.observed_xyz, measurement.target_white_xyz))
                   for patch in sorted(measurement.patches, key=lambda x: x.id))
    worst = max(patch.delta_e76 for patch in errors)
    return DisplayAssessment(cap_status, status, errors, worst, limit, worst <= limit, citations)


def assess_display(display: DisplayIdentity, *, on: date, limit_delta_e76: float, input_encoding: SignalEncoding,
                   capability: Capability | None = None, measurement: Measurement | None = None,
                   journal: DecisionJournal | None = None,
                   can_view_source: Callable[[RevisionKey], bool] | None = None) -> DisplayAssessment:
    """Keep advertised compatibility and reviewed measurements scoped and independently labeled."""
    number(limit_delta_e76)
    if limit_delta_e76 <= 0 or type(on) is not date:
        raise ValueError("explicit_positive_patch_limit_and_review_date_required")
    if capability is None:
        cap_status = "capability_unrecorded"
    elif capability.display != display:
        cap_status = "capability_scope_mismatch"
    elif capability.source.basis is Basis.SYNTHETIC:
        cap_status = "synthetic_capability"
    else:
        cap_status = ("input_listed_in_supplied_documentation" if input_encoding in capability.accepted
                      else "input_not_listed_in_supplied_documentation")
    if measurement is None:
        return DisplayAssessment(cap_status, "not_measured")
    if measurement.display != display or measurement.input_encoding != input_encoding:
        return DisplayAssessment(cap_status, "measurement_scope_mismatch")
    if not measurement.measured_on <= on < measurement.review_by:
        return DisplayAssessment(cap_status, "measurement_review_window_unavailable")
    if measurement.source.basis is Basis.SYNTHETIC:
        return _patch_report(cap_status, measurement, "synthetic_patch_result", limit_delta_e76)
    if journal is None or can_view_source is None:
        return DisplayAssessment(cap_status, "measurement_unreviewed")
    ((decision, citations),) = journal.assess_exact_claims((measurement.claim(),))
    if decision.assessment.status != "supported":
        return DisplayAssessment(cap_status, "measurement_unreviewed")
    source = measurement.source
    matching = tuple(item for item in citations if item.evidence_id in decision.assessment.support
                     and item.authority is SourceKind.REPRODUCED_TEST and item.source == source.revision
                     and item.snapshot_sha256 == source.snapshot_sha256 and item.reference == source.reference
                     and item.locator.anchor == source.locator)
    if not matching or not all(can_view_source(item.source) is True for item in matching):
        return DisplayAssessment(cap_status, "measurement_source_unavailable")
    return _patch_report(cap_status, measurement, "reviewed_sampled_patches", limit_delta_e76, matching)
