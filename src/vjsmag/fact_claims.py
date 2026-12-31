"""Typed fact-check inputs, exact units and immutable source annotations."""

from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
import re

from .culture_types import canonical, day, identifier, language
from .evidence import stable_id
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind, text
from .signal_types import Protocol


class Facet(StrEnum):
    SOFTWARE_VERSION = "software_version"
    CODEC = "codec_compatibility"
    HARDWARE = "hardware_specification"
    FRAME_RATE = "frame_rate"
    PROTOCOL = "protocol"
    CREDIT = "artist_credit"
    EVENT_DATE = "event_date"
    APPEARANCE = "performance_history"
    QUOTE = "quotation"
    MEASUREMENT = "measurement"
    DIAGNOSIS = "diagnosis"
    READING = "interpretation"


class Basis(StrEnum):
    DOCUMENTATION = "documented_specification"
    ANNOUNCEMENT = "manufacturer_announcement"
    TEST = "independent_test"
    DIRECT = "direct_interview"
    REPORTED = "reported_artist_statement"
    ARTIST = "artist_publication"
    RECORD = "primary_record"
    SCHOLARSHIP = "scholarship_or_criticism"
    HYPOTHESIS = "technical_hypothesis"


AUTHORITY = {
    Basis.DOCUMENTATION: {SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER, SourceKind.STANDARD},
    Basis.ANNOUNCEMENT: {SourceKind.MANUFACTURER, SourceKind.OFFICIAL_DOCUMENTATION},
    Basis.TEST: {SourceKind.REPRODUCED_TEST},
    Basis.DIRECT: {SourceKind.INTERVIEW},
    Basis.REPORTED: {SourceKind.SPECIALIST, SourceKind.ACADEMIC, SourceKind.COMMUNITY},
    Basis.ARTIST: {SourceKind.ARTIST},
    Basis.RECORD: {SourceKind.EVENT, SourceKind.ARTIST, SourceKind.OFFICIAL_DOCUMENTATION},
    Basis.SCHOLARSHIP: {SourceKind.ACADEMIC, SourceKind.SPECIALIST},
    Basis.HYPOTHESIS: {SourceKind.SPECIALIST, SourceKind.INTERVIEW, SourceKind.ACADEMIC},
}


class Unit(StrEnum):
    FPS = "fps"
    HZ = "Hz"
    KHZ = "kHz"
    US = "us"
    MS = "ms"
    S = "s"
    BPS = "bit/s"
    MBPS = "Mbit/s"
    GBPS = "Gbit/s"
    MBYTES_PS = "MB/s"
    GB = "GB"
    GIB = "GiB"
    MB = "MB"
    MIB = "MiB"
    W = "W"
    KW = "kW"
    COUNT = "count"
    PIXELS = "px"


_UNITS = {
    Unit.FPS: ("picture_cadence", Fraction(1)),
    Unit.HZ: ("frequency", Fraction(1)), Unit.KHZ: ("frequency", Fraction(1000)),
    Unit.US: ("duration", Fraction(1, 1_000_000)), Unit.MS: ("duration", Fraction(1, 1000)), Unit.S: ("duration", Fraction(1)),
    Unit.BPS: ("throughput", Fraction(1)), Unit.MBPS: ("throughput", Fraction(10**6)),
    Unit.GBPS: ("throughput", Fraction(10**9)), Unit.MBYTES_PS: ("throughput", Fraction(8 * 10**6)),
    Unit.GB: ("storage", Fraction(10**9)), Unit.GIB: ("storage", Fraction(2**30)),
    Unit.MB: ("storage", Fraction(10**6)), Unit.MIB: ("storage", Fraction(2**20)),
    Unit.W: ("power", Fraction(1)), Unit.KW: ("power", Fraction(1000)),
    Unit.COUNT: ("count", Fraction(1)), Unit.PIXELS: ("pixels", Fraction(1)),
}


@dataclass(frozen=True)
class Quantity:
    magnitude: str
    unit: Unit

    def __post_init__(self) -> None:
        if (type(self.magnitude) is not str or not re.fullmatch(r"[0-9]{1,14}(?:[./][0-9]{1,10})?", self.magnitude)
                or type(self.unit) is not Unit):
            raise ValueError("invalid_fact_quantity")
        try:
            Fraction(self.magnitude)
        except (ValueError, ZeroDivisionError):
            raise ValueError("invalid_fact_quantity") from None

    @property
    def normalized(self) -> tuple[str, Fraction]:
        dimension, multiplier = _UNITS[self.unit]
        return dimension, Fraction(self.magnitude) * multiplier


@dataclass(frozen=True, order=True)
class Span:
    start: int
    end: int

    def __post_init__(self) -> None:
        if type(self.start) is not int or type(self.end) is not int or not 0 <= self.start < self.end <= 32768:
            raise ValueError("invalid_fact_offsets")

    def get(self, value: str) -> str:
        if self.end > len(value):
            raise ValueError("fact_offsets_outside_text")
        return value[self.start:self.end]


@dataclass(frozen=True)
class Context:
    subject: str
    edition: str | None = None
    version: str | None = None
    hardware_revision: str | None = None
    platform: str | None = None
    venue: str | None = None
    setup: str | None = None
    on: date | None = None

    def __post_init__(self) -> None:
        identifier(self.subject)
        for value in (self.edition, self.platform, self.venue, self.setup):
            if value is not None:
                identifier(value)
        for revision in (self.version, self.hardware_revision):
            if revision is not None and (type(revision) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}", revision)
                                         or revision.casefold() in {"unknown", "latest", "current", "tbd"}):
                raise ValueError("exact_fact_revision_required")
        day(self.on)


class ReleaseState(StrEnum):
    ANNOUNCED = "announced"
    AVAILABLE = "available"
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True)
class Release:
    state: ReleaseState
    on: date

    def __post_init__(self) -> None:
        day(self.on)
        if self.on is None or type(self.state) is not ReleaseState:
            raise ValueError("invalid_fact_release")


class CodecDirection(StrEnum):
    DECODE = "decode"
    ENCODE = "encode"


@dataclass(frozen=True)
class CodecMode:
    codec: str
    container: str
    profile: str
    direction: CodecDirection
    depth: int
    chroma: str
    available: bool

    def __post_init__(self) -> None:
        for value in (self.codec, self.container, self.profile, self.chroma):
            identifier(value)
        if type(self.direction) is not CodecDirection or type(self.depth) is not int or not 1 <= self.depth <= 64:
            raise ValueError("invalid_fact_codec_mode")
        if type(self.available) is not bool:
            raise ValueError("invalid_fact_codec_availability")


class WireRole(StrEnum):
    SEND = "send"
    RECEIVE = "receive"


@dataclass(frozen=True)
class ProtocolMode:
    protocol: Protocol
    revision: str
    profile: str
    direction: WireRole
    available: bool

    def __post_init__(self) -> None:
        text(self.revision, limit=96)
        identifier(self.profile)
        if type(self.protocol) is not Protocol or type(self.direction) is not WireRole or type(self.available) is not bool:
            raise ValueError("invalid_fact_protocol_mode")


@dataclass(frozen=True)
class Credit:
    artist: str
    role: str
    present: bool

    def __post_init__(self) -> None:
        identifier(self.artist)
        identifier(self.role)
        if type(self.present) is not bool:
            raise ValueError("invalid_fact_credit")


class DateRole(StrEnum):
    SCHEDULED = "scheduled"
    OCCURRED = "occurred"
    PUBLISHED = "published"


@dataclass(frozen=True)
class DateReport:
    role: DateRole
    first: date
    last: date

    def __post_init__(self) -> None:
        day(self.first)
        day(self.last)
        if self.first is None or self.last is None or self.last < self.first or type(self.role) is not DateRole:
            raise ValueError("invalid_fact_date_report")


@dataclass(frozen=True)
class Appearance:
    artist: str
    act: str
    role: str
    performed: bool

    def __post_init__(self) -> None:
        identifier(self.artist)
        identifier(self.act)
        identifier(self.role)
        if type(self.performed) is not bool:
            raise ValueError("invalid_fact_appearance")


@dataclass(frozen=True)
class Quote:
    utterance: str
    speaker: str
    literal: str
    locale: str
    translated_from: str | None = None
    translator: str | None = None

    def __post_init__(self) -> None:
        identifier(self.utterance)
        identifier(self.speaker)
        text(self.literal, limit=768)
        language(self.locale)
        if self.translated_from is not None:
            language(self.translated_from)
            if self.translator is None or self.translated_from.casefold() == self.locale.casefold():
                raise ValueError("invalid_fact_translation")
            identifier(self.translator)
        elif self.translator is not None:
            raise ValueError("fact_original_quote_has_no_translator")


@dataclass(frozen=True)
class Measurement:
    reading: Quantity
    method: str | None
    statistic: str | None
    runs: int | None

    def __post_init__(self) -> None:
        for value in (self.method, self.statistic):
            if value is not None:
                identifier(value)
        if type(self.reading) is not Quantity or self.runs is not None and (
            type(self.runs) is not int or not 1 <= self.runs <= 10_000_000
        ):
            raise ValueError("invalid_fact_measurement")


@dataclass(frozen=True)
class Diagnosis:
    symptom: str
    cause: str
    confirmed: bool

    def __post_init__(self) -> None:
        identifier(self.symptom)
        identifier(self.cause)
        if type(self.confirmed) is not bool:
            raise ValueError("invalid_fact_diagnosis")


type Value = Release | CodecMode | Quantity | ProtocolMode | Credit | DateReport | Appearance | Quote | Measurement | Diagnosis | str

_VALUES: dict[Facet, type[Value]] = {
    Facet.SOFTWARE_VERSION: Release, Facet.CODEC: CodecMode, Facet.HARDWARE: Quantity, Facet.FRAME_RATE: Quantity,
    Facet.PROTOCOL: ProtocolMode, Facet.CREDIT: Credit, Facet.EVENT_DATE: DateReport, Facet.APPEARANCE: Appearance,
    Facet.QUOTE: Quote, Facet.MEASUREMENT: Measurement, Facet.DIAGNOSIS: Diagnosis, Facet.READING: str,
}
_SPECS = frozenset({Basis.DOCUMENTATION, Basis.ANNOUNCEMENT, Basis.TEST})
_BASES = {
    Facet.SOFTWARE_VERSION: {Basis.DOCUMENTATION, Basis.ANNOUNCEMENT},
    Facet.CODEC: _SPECS, Facet.HARDWARE: _SPECS, Facet.FRAME_RATE: _SPECS,
    Facet.PROTOCOL: _SPECS, Facet.CREDIT: {Basis.RECORD, Basis.SCHOLARSHIP},
    Facet.EVENT_DATE: {Basis.RECORD, Basis.SCHOLARSHIP}, Facet.APPEARANCE: {Basis.RECORD, Basis.SCHOLARSHIP},
    Facet.QUOTE: {Basis.DIRECT, Basis.ARTIST, Basis.REPORTED},
    Facet.MEASUREMENT: {Basis.TEST, Basis.ANNOUNCEMENT}, Facet.DIAGNOSIS: {Basis.TEST, Basis.HYPOTHESIS},
    Facet.READING: {Basis.SCHOLARSHIP},
}
TECHNICAL = frozenset({Facet.SOFTWARE_VERSION, Facet.CODEC, Facet.HARDWARE, Facet.FRAME_RATE,
                       Facet.PROTOCOL, Facet.MEASUREMENT, Facet.DIAGNOSIS})


@dataclass(frozen=True)
class Proposition:
    facet: Facet
    context: Context
    predicate: str
    basis: Basis
    value: Value

    def __post_init__(self) -> None:
        identifier(self.predicate)
        if (type(self.facet) is not Facet or type(self.context) is not Context or type(self.basis) is not Basis
                or type(self.value) is not _VALUES[self.facet] or self.basis not in _BASES[self.facet]):
            raise ValueError("invalid_fact_proposition")
        if isinstance(self.value, str):
            text(self.value, limit=768)
        if self.facet is Facet.FRAME_RATE and isinstance(self.value, Quantity) and self.value.unit is not Unit.FPS:
            raise ValueError("fact_frame_rate_requires_fps")
        if isinstance(self.value, Measurement) and self.basis is Basis.TEST and (
            self.value.method is None or self.value.statistic is None or self.value.runs is None
        ):
            raise ValueError("fact_independent_test_requires_method_statistic_and_runs")
        if isinstance(self.value, Diagnosis) and self.value.confirmed and self.basis is not Basis.TEST:
            raise ValueError("fact_diagnosis_requires_independent_test")


@dataclass(frozen=True)
class Annotation:
    """A trusted operator's reading of one exact span in one admitted evidence record."""

    id: str
    revision: str
    evidence_id: str
    excerpt: Span
    proposition: Proposition
    original_quote: str | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        identifier(self.revision)
        if (type(self.evidence_id) is not str or not re.fullmatch(r"[a-f0-9]{64}", self.evidence_id)
                or type(self.excerpt) is not Span or type(self.proposition) is not Proposition):
            raise ValueError("invalid_fact_annotation")
        if not complete_scope(self.proposition):
            raise ValueError("fact_annotation_requires_exact_scope")
        quote = self.proposition.value
        translated = isinstance(quote, Quote) and quote.translated_from is not None
        if translated and self.original_quote is None:
            raise ValueError("fact_original_quotation_required")
        if self.original_quote is not None:
            if not translated:
                raise ValueError("unexpected_fact_original_quotation")
            text(self.original_quote, limit=768)

    def claim(self, *, supersedes: str | None = None) -> ClaimRevision:
        digest = stable_id("fact-source-annotation-v1", canonical(asdict(self)))
        prop = self.proposition
        scope = ClaimScope.TECHNICAL if prop.facet in TECHNICAL else (
            ClaimScope.CREDIT if prop.facet is Facet.CREDIT else ClaimScope.HISTORY
        )
        kind = (ClaimKind.ARTIST_STATEMENT if prop.facet is Facet.QUOTE else ClaimKind.INTERPRETATION if
                prop.facet is Facet.READING or prop.basis is Basis.HYPOTHESIS else ClaimKind.VENDOR_CLAIM if
                prop.basis is Basis.ANNOUNCEMENT else ClaimKind.FACT)
        return ClaimRevision(RevisionKey("fact-source-annotation", self.id, digest),
                             f"Source annotation {self.id}/{self.revision}", kind, scope, limitations=digest, supersedes=supersedes)


def complete_scope(prop: Proposition) -> bool:
    scope = prop.context
    if prop.facet in {Facet.SOFTWARE_VERSION, Facet.CODEC}:
        return bool(scope.edition and scope.version and (scope.platform or prop.facet is Facet.SOFTWARE_VERSION))
    if prop.facet is Facet.HARDWARE:
        return scope.hardware_revision is not None
    if prop.facet is Facet.PROTOCOL:
        return bool((scope.version or scope.hardware_revision) and scope.setup)
    if prop.facet is Facet.MEASUREMENT and prop.basis is Basis.ANNOUNCEMENT:
        return bool(scope.version or scope.hardware_revision)
    if prop.facet in {Facet.FRAME_RATE, Facet.MEASUREMENT, Facet.DIAGNOSIS}:
        return bool(scope.setup and (scope.version or scope.hardware_revision))
    if prop.facet in {Facet.EVENT_DATE, Facet.APPEARANCE}:
        return bool(scope.edition and scope.venue)
    if prop.facet is Facet.CREDIT:
        return scope.edition is not None
    if prop.facet is Facet.QUOTE:
        return scope.on is not None
    return True
