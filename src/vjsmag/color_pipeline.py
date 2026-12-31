"""Provenance-bound declarations for color workflows and metadata checks."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
import re

from .color_image import LutKind, LutTable
from .color_math import RGBEncoding, Transfer
from .color_signal import SampleType, SignalTags, audit_metadata
from .lineage import RevisionKey, text


def sha256_digest(value: str) -> None:
    if type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("canonical_sha256_required")


class Basis(StrEnum):
    SYNTHETIC = "synthetic"
    DECLARED = "declared_configuration"
    DOCUMENTATION = "documented_capability"
    MEASUREMENT = "supplied_measurement"


@dataclass(frozen=True)
class Provenance:
    basis: Basis
    revision: RevisionKey
    reference: str
    locator: str
    snapshot_sha256: str

    def __post_init__(self) -> None:
        if type(self.basis) is not Basis or type(self.revision) is not RevisionKey:
            raise ValueError("explicit_provenance_basis_and_revision_required")
        for value in (self.reference, self.locator):
            text(value, limit=256)
        sha256_digest(self.snapshot_sha256)


class System(StrEnum):
    ACES = "aces"
    OCIO = "opencolorio"


@dataclass(frozen=True)
class PipelinePin:
    system: System
    release: str
    config: Provenance
    config_version: str
    role: str

    def __post_init__(self) -> None:
        if (type(self.system) is not System or type(self.release) is not str or len(self.release) > 48
                or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}(?:\+[A-Za-z0-9.]+)?", self.release)):
            raise ValueError("versioned_color_system_required")
        for label in (self.config_version, self.role):
            text(label, limit=128)
            if label.strip().casefold() in {"current", "unknown", "latest", "*", "default"}:
                raise ValueError("explicit_color_config_version_and_role_required")


@dataclass(frozen=True)
class LutPin:
    kind: LutKind
    table_sha256: str
    source: Provenance
    input_encoding: RGBEncoding
    output_encoding: RGBEncoding

    def __post_init__(self) -> None:
        if type(self.kind) is not LutKind:
            raise ValueError("known_lut_domain_required")
        sha256_digest(self.table_sha256)

    def verify_table(self, table: LutTable) -> None:
        if (table.kind is not self.kind or table.digest != self.table_sha256
                or table.before != self.input_encoding or table.after != self.output_encoding):
            raise ValueError("lut_table_does_not_match_exact_pin")


@dataclass(frozen=True)
class Picture:
    width_px: int
    height_px: int
    fps_numerator: int | None
    fps_denominator: int | None

    def __post_init__(self) -> None:
        if any(type(size) is not int or not 1 <= size <= 65_536 for size in (self.width_px, self.height_px)):
            raise ValueError("picture_dimensions_out_of_bounds")
        if (self.fps_numerator is None) != (self.fps_denominator is None):
            raise ValueError("frame_rate_requires_complete_rational")
        if self.fps_numerator is not None and self.fps_denominator is not None:
            if (type(self.fps_numerator) is not int or type(self.fps_denominator) is not int
                    or not 1 <= self.fps_denominator <= 10**6 or not 1 <= self.fps_numerator <= 10**6):
                raise ValueError("picture_frame_rate_out_of_bounds")
            rate = Fraction(self.fps_numerator, self.fps_denominator)
            if rate > 1000:
                raise ValueError("picture_frame_rate_out_of_bounds")
            object.__setattr__(self, "fps_numerator", rate.numerator)
            object.__setattr__(self, "fps_denominator", rate.denominator)


@dataclass(frozen=True)
class TagRecord:
    tags: SignalTags
    picture: Picture
    source: Provenance


class Operation(StrEnum):
    HANDOFF = "pass_through"
    DECODE = "decode_to_linear"
    CONVERT = "convert_primaries"
    RENDER = "display_rendering"
    LUT = "apply_lut"
    PACK = "pack_signal"
    SCALE = "resize"
    CADENCE = "convert_frame_cadence"


_SIGNAL_FIELDS = frozenset({"matrix", "sampling", "bit_depth", "sample_type", "digital_range", "chroma_siting"})
_RGB_FIELDS = frozenset({"space", "transfer", "referent", "scale"})
_ALLOWED = {
    Operation.HANDOFF: frozenset(),
    Operation.DECODE: _SIGNAL_FIELDS | {"transfer"},
    Operation.CONVERT: frozenset({"space"}),
    Operation.RENDER: _RGB_FIELDS | {"hdr"},
    Operation.LUT: _RGB_FIELDS,
    Operation.PACK: _SIGNAL_FIELDS,
    Operation.SCALE: frozenset(),
    Operation.CADENCE: frozenset(),
}


@dataclass(frozen=True)
class Stage:
    id: str
    operation: Operation
    source: TagRecord
    destination: TagRecord
    intent: str
    system: PipelinePin | None = None
    lut: LutPin | None = None

    def __post_init__(self) -> None:
        text(self.id, limit=128)
        text(self.intent, limit=256)
        if type(self.operation) is not Operation or (self.operation is Operation.LUT) != (self.lut is not None):
            raise ValueError("declared_stage_needs_matching_transform_pin")
        if self.system is not None and self.operation not in (Operation.DECODE, Operation.CONVERT, Operation.RENDER, Operation.LUT):
            raise ValueError("color_system_pin_requires_color_operation")


@dataclass(frozen=True)
class Workflow:
    revision: RevisionKey
    name: str
    stages: tuple[Stage, ...]

    def __post_init__(self) -> None:
        if type(self.revision) is not RevisionKey:
            raise ValueError("workflow_revision_required")
        text(self.name, limit=128)
        if type(self.stages) is not tuple or not 1 <= len(self.stages) <= 32 or len({step.id for step in self.stages}) != len(self.stages):
            raise ValueError("invalid_color_stage_inventory")


@dataclass(frozen=True, order=True)
class Finding:
    stage: str
    code: str
    field: str


@dataclass(frozen=True)
class WorkflowReview:
    status: str
    findings: tuple[Finding, ...]


def _timing_mismatches(before: Picture, after: Picture, operation: Operation) -> tuple[str, ...]:
    changes = []
    if operation is not Operation.SCALE and (before.width_px, before.height_px) != (after.width_px, after.height_px):
        changes.append("raster")
    if operation is not Operation.CADENCE and (before.fps_numerator, before.fps_denominator) != (
        after.fps_numerator, after.fps_denominator,
    ):
        changes.append("cadence")
    return tuple(changes)


def _check_stage(stage: Stage, findings: set[Finding]) -> None:
    comparison = audit_metadata(stage.source.tags, stage.destination.tags)
    allowed = _ALLOWED[stage.operation]
    for group, code in ((comparison.changed, "unplanned_tag_change"), (comparison.lost, "tag_lost"),
                        (comparison.introduced, "unplanned_tag_introduction")):
        findings.update(Finding(stage.id, code, name) for name in group if name.split(".")[0] not in allowed)
    findings.update(Finding(stage.id, "unplanned_picture_change", field)
                    for field in _timing_mismatches(stage.source.picture, stage.destination.picture, stage.operation))
    resolved = []
    for side, endpoint in (("source", stage.source), ("destination", stage.destination)):
        if endpoint.picture.fps_numerator is None:
            findings.add(Finding(stage.id, f"{side}_unknown", "cadence"))
        missing = endpoint.tags.missing()
        if missing:
            findings.update(Finding(stage.id, f"{side}_unknown", name) for name in missing)
        else:
            try:
                resolved.append(endpoint.tags.resolve())
            except ValueError as error:
                findings.add(Finding(stage.id, f"{side}_conflicting_tags", str(error)))
    if len(resolved) == 2:
        before, after = resolved
        if stage.operation is Operation.DECODE and (after.rgb.transfer is not Transfer.LINEAR
                                                    or after.sample_type is not SampleType.FLOAT):
            findings.add(Finding(stage.id, "decode_requires_linear_float_destination", "transfer"))
        if stage.lut is not None and (before.rgb != stage.lut.input_encoding or after.rgb != stage.lut.output_encoding):
            findings.add(Finding(stage.id, "lut_encoding_mismatch", "rgb_encoding"))


def audit_workflow(workflow: Workflow) -> WorkflowReview:
    """Check declared transitions. A clean plan is still a plan, without display accuracy implications."""
    findings: set[Finding] = set()
    for before, after in zip(workflow.stages, workflow.stages[1:]):
        if before.destination != after.source:
            comparison = audit_metadata(before.destination.tags, after.source.tags)
            for name in (*comparison.changed, *comparison.lost, *comparison.introduced):
                findings.add(Finding(after.id, "upstream_tag_discontinuity", name))
            for name in _timing_mismatches(before.destination.picture, after.source.picture, Operation.HANDOFF):
                findings.add(Finding(after.id, "upstream_picture_discontinuity", name))
            if before.destination.source != after.source.source:
                findings.add(Finding(after.id, "upstream_revision_discontinuity", "source"))
    for stage in workflow.stages:
        _check_stage(stage, findings)
    return WorkflowReview("requires_review" if findings else "declared_plan_consistent", tuple(sorted(findings)))
