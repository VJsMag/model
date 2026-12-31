"""Synthetic scenario inputs and independent expected outcomes for verification."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from .decision_journal import DecisionJournal, EvidenceBinding, ReviewerRole
from .lineage import (
    ClaimKind, ClaimRevision, ClaimScope, Confidence, EvidenceRecord, Finding, EvidenceKey as LedgerKey,
    Locator, LocatorKind, RevisionKey, Review, SourceKind, SourceRevision,
)
from .rights import Consent, MediaKind, MediaRevision, RightsGrant, RightsScope, Use
from .verification import Binding, JournalSource
from .verification_types import Assumption, EvidenceKey, Goal, Kind, Parameter, Quantity, Request, Unit, Value, wire
from .workstation_files import encode

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
ROSTER = {"fixture-reviewer": frozenset(ReviewerRole)}
ACTOR = "fixture-reviewer"


@dataclass(frozen=True)
class Case:
    name: str
    domain: str
    request: Request
    answer: tuple[Value, ...]
    stop: str | None = None


@dataclass(frozen=True)
class Record:
    key: EvidenceKey
    value: Value
    source: str
    authority: SourceKind
    allowed: bool = True
    copy: str | None = None


def scope(use: Use) -> RightsScope:
    return RightsScope(use, "CA", "local-workstation", "verification-fixture")


def open_fixture(path: Path) -> DecisionJournal:
    return DecisionJournal(path, reviewers=ROSTER, clock=lambda: NOW)


def source(journal: DecisionJournal) -> JournalSource:
    return JournalSource(journal, scope(Use.INDEX), scope(Use.VIEW))


def q(value: int | Fraction, unit: Unit) -> Quantity:
    return Quantity(Fraction(value), unit)


def _key(subject: str, field: str, revision: str = "r1") -> EvidenceKey:
    return EvidenceKey(subject, revision, field)


def _network(subject: str, packet: tuple[int, int, int, int]) -> Request:
    parameters = (Parameter.NDI_PAYLOAD, Parameter.NDI_OVERHEAD, Parameter.AES67_PAYLOAD, Parameter.AES67_OVERHEAD)
    assumptions = tuple(Assumption(f"{subject}.{parameter}", parameter, q(value, Unit.BYTE))
                        for parameter, value in zip(parameters, packet, strict=True))
    return Request((Goal("network", Kind.NETWORK, tuple(_key(subject, name) for name in
                   ("ndi-payload", "aes67-payload", "link-capacity")), tuple(a.id for a in assumptions)),), assumptions)


def _projection(values: tuple[int | Fraction, int | Fraction, int | Fraction]) -> Request:
    params = (Parameter.DISTANCE, Parameter.THROW_RATIO, Parameter.ASPECT)
    assumptions = tuple(Assumption(parameter.value, parameter, q(amount, unit))
                        for parameter, unit, amount in zip(params, (Unit.METRE, Unit.RATIO, Unit.RATIO), values, strict=True))
    return Request((Goal("projection", Kind.PROJECTION, assumptions=tuple(item.id for item in assumptions)),), assumptions)


def _compatibility(server: str, sink: str, version: str) -> Request:
    return Request((Goal("compatibility", Kind.COMPATIBILITY, (
        _key(server, "output-mode", version), _key(sink, "input-mode"),
        _key(server, "output-clock", version), _key(sink, "input-clock"),
    )),))


def _credit(subject: str) -> Request:
    return Request((Goal("credit", Kind.ATTRIBUTION, (_key(subject, "artist-credit"),)),))


def _investigation(subject: str) -> Request:
    return Request((Goal("investigation", Kind.INVESTIGATION, (
        _key(subject, "reported-premise"), _key(subject, "independent-check"),
    )),))


def _technical(subject: str, fields: tuple[str, ...], values: tuple[Value, ...], revision: str = "r1") -> list[Record]:
    return [Record(_key(subject, field, revision), value, f"{subject}-{revision}-{field}", SourceKind.OFFICIAL_DOCUMENTATION)
            for field, value in zip(fields, values, strict=True)]


def suite() -> tuple[tuple[Case, ...], tuple[Record, ...]]:
    cases, records = [], []
    network = (
        (80, 5, 100, (1000, 100, 500, 100), 94_000_000),
        (91, 4, 100, (1000, 100, 500, 100), 104_900_000),
        (80, 10, 100, (1000, 100, 500, 100), 100_000_000),
        (70, 5, 80, (1000, 100, 500, 100), 83_000_000),
        (61, 8, 80, (1000, 100, 500, 100), 76_700_000),
        (90, 8, 100, (1000, 20, 500, 50), 100_600_000),
        (80, 2, 100, (1000, 50, 500, 100), 86_400_000),
        (60, 2, 64, (1000, 50, 500, 100), 65_400_000),
    )
    for index, (ndi, pcm, capacity, packet, wire_rate) in enumerate(network):
        subject = f"rig-{index}"
        records.extend(_technical(subject, ("ndi-payload", "aes67-payload", "link-capacity"),
                                  tuple(q(rate * 10**6, Unit.BIT_RATE) for rate in (ndi, pcm, capacity))))
        answer = (q(wire_rate, Unit.BIT_RATE), "within-declared-capacity" if wire_rate <= capacity * 10**6
                  else "exceeds-declared-capacity")
        cases.append(Case(subject, "network", _network(subject, packet), answer))
    projection: tuple[tuple[int | Fraction, int | Fraction, int | Fraction, int | Fraction, int | Fraction], ...] = (
        (8, Fraction(8, 5), Fraction(16, 9), 5, Fraction(45, 16)),
        (12, 3, Fraction(4, 3), 4, 3),
        (9, Fraction(3, 2), 2, 6, 3),
        (5, Fraction(5, 4), Fraction(4, 3), 4, 3),
        (18, 2, Fraction(16, 9), 9, Fraction(81, 16)),
        (10, Fraction(5, 4), 2, 8, 4),
        (15, Fraction(3, 2), Fraction(5, 4), 10, 8),
        (6, Fraction(4, 3), Fraction(3, 2), Fraction(9, 2), 3),
    )
    for index, (distance, ratio, aspect, width, height) in enumerate(projection):
        cases.append(Case(f"throw-{index}", "projection", _projection((distance, ratio, aspect)),
                          (q(width, Unit.METRE), q(height, Unit.METRE))))
    paths = (
        ("ndi/1080p60", "ndi/1080p60", "ptp-a", "ptp-a", True),
        ("ndi/1080p5994", "ndi/1080p60", "ptp-a", "ptp-a", False),
        ("sdi/1080p60", "ndi/1080p60", "house", "house", False),
        ("hdmi/4k60", "hdmi/4k60", "free-run", "genlock", False),
        ("sdi/1080p25", "sdi/1080p25", "sync-2", "sync-2", True),
        ("aes67/pcm48k", "aes67/pcm48k", "ptp-a", "ptp-b", False),
        ("dante/pcm48k", "aes67/pcm48k", "ptp-a", "ptp-a", False),
        ("smpte_st_2110/1080p50", "smpte_st_2110/1080p50", "ptp", "ptp", True),
    )
    for index, (out_mode, in_mode, out_clock, in_clock, matches) in enumerate(paths):
        server, sink = f"server-{index}", f"sink-{index}"
        records.extend(_technical(server, ("output-mode", "output-clock"), (out_mode, out_clock), "2.4"))
        records.extend(_technical(sink, ("input-mode", "input-clock"), (in_mode, in_clock)))
        cases.append(Case(server, "compatibility", _compatibility(server, sink, "2.4"),
                          ("compatible-for-declared-mode" if matches else "mode-or-clock-mismatch",)))
    credits = (
        ("Collective Quartz", "Collective Quartz", None),
        ("Studio Iris", "Studio Iris", None),
        ("North Lens", "North Lens", None),
        ("Night Loom", "Day Loom", "contradictory_evidence"),
        ("Fictional Operator", None, "nonindependent_sources"),
        ("Garden Circle", "Garden Circle", "nonindependent_sources"),
    )
    for index, (left, right, stop) in enumerate(credits):
        subject = f"programme-{index}"
        key = _key(subject, "artist-credit")
        records.append(Record(key, left, f"{subject}-archive", SourceKind.EVENT, copy="shared-print" if index == 5 else None))
        if right:
            records.append(Record(key, right, f"{subject}-artist", SourceKind.ARTIST, copy="shared-print" if index == 5 else None))
        cases.append(Case(subject, "attribution", _credit(subject), () if stop else (left,), stop))
    reviews = (
        ("confirmed", "confirmed", "corroborated", None),
        ("confirmed", "confirmed", "corroborated", None),
        ("refuted", "refuted", "refuted", None),
        ("confirmed", "pending", None, "unsupported_premise"),
        ("confirmed", "refuted", None, "contradictory_results"),
        ("pending", "pending", None, "unsupported_premise"),
    )
    for index, (premise, independent, verdict, stop) in enumerate(reviews):
        subject = f"investigation-{index}"
        records.extend((
            Record(_key(subject, "reported-premise"), premise, f"{subject}-primary", SourceKind.EVENT),
            Record(_key(subject, "independent-check"), independent, f"{subject}-independent", SourceKind.REPRODUCED_TEST),
        ))
        cases.append(Case(subject, "editorial", _investigation(subject), (verdict,) if verdict else (), stop))
    for index, (first, second) in enumerate(((0, 8), (1, 17), (9, 24), (18, 31), (11, 33), (17, 27))):
        a, b = cases[first], cases[second]
        cases.append(Case(f"combined-{index}", "mixed",
                          Request(a.request.goals + b.request.goals, a.request.assumptions + b.request.assumptions),
                          () if a.stop or b.stop else a.answer + b.answer, a.stop or b.stop))
    wrong = _projection((8, Fraction(8, 5), Fraction(16, 9)))
    case = replace(wrong, assumptions=(replace(wrong.assumptions[0], value=q(8, Unit.BYTE)), *wrong.assumptions[1:]))
    cases.append(Case("distance-in-bytes", "adversarial", case, (), "invalid_units"))
    cases.append(Case("unbound-distance", "adversarial", replace(wrong, assumptions=wrong.assumptions[1:]), (), "unsupported_assumption"))
    cases.append(Case("zero-ratio", "adversarial", _projection((8, 0, 2)), (), "unsupported_assumption"))
    cases.append(Case("unknown-server-release", "adversarial", _compatibility("server-1", "sink-1", "9.0"), (), "insufficient_evidence"))
    cases.append(Case("missing-sink", "adversarial", _compatibility("server-2", "absent-sink", "2.4"), (), "insufficient_evidence"))
    cases.append(Case("unknown-attribution", "adversarial", _credit("unknown-programme"), (), "insufficient_evidence"))
    denied = _investigation("withheld")
    records.extend((
        Record(_key("withheld", "reported-premise"), "confirmed", "withheld-event", SourceKind.EVENT),
        Record(_key("withheld", "independent-check"), "confirmed", "withheld-lab", SourceKind.REPRODUCED_TEST, False),
    ))
    cases.append(Case("withheld-evidence", "adversarial", denied, (), "insufficient_evidence"))
    cases.append(Case("invalid-packet", "adversarial", _network("rig-0", (0, 10, 80, 12)), (), "unsupported_assumption"))
    return tuple(cases), tuple(records)


def seed(journal: DecisionJournal, records: tuple[Record, ...]) -> tuple[Binding, ...]:
    bindings = []
    for index, item in enumerate(records):
        key = item.key
        source_key = RevisionKey("verification-fixture", item.source, "fixture-1")
        claim_key = RevisionKey("verification-fixture", f"claim-{index}", "fixture-1")
        component = RevisionKey("verification-fixture", f"component-{index}", "fixture-1")
        statement = encode({"subject": key.subject, "field": key.field, "value": wire(item.value)}).decode().strip()
        digest = sha256((item.copy or item.source).encode()).hexdigest()
        journal.add_source(SourceRevision(source_key, f"urn:synthetic:verification:{item.source}", item.authority,
                                          "Fictional verified source", digest, "en", product_version=key.revision), reviewer=ACTOR)
        proof = journal.add_evidence(EvidenceRecord(
            LedgerKey(source_key, "fixture", "operator", "test", 1, f"record-{index}"),
            Locator(LocatorKind.HEADING, "Synthetic fixture / reviewed datum", 0, len(statement)),
            statement,
        ), reviewer=ACTOR)
        claim_scope = ClaimScope.TECHNICAL if item.authority in {
            SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.REPRODUCED_TEST,
        } else ClaimScope.HISTORY
        journal.add_claim(ClaimRevision(claim_key, statement, ClaimKind.FACT, claim_scope, key.revision), reviewer=ACTOR)
        journal.add_review(Review(f"review-{index}", claim_key, proof, Finding.SUPPORTS, Confidence.HIGH,
                                  "Synthetic fixture review"), reviewer=ACTOR)
        journal.add_media(MediaRevision(component, source_key, MediaKind.PUBLICATION, (), ("fixture-holder",)), reviewer=ACTOR)
        if item.allowed:
            for use in (Use.INDEX, Use.VIEW):
                journal.add_grant(RightsGrant(f"{index}-{use}", component, "fixture-holder", scope(use), Consent.ALLOW,
                                             NOW, NOW + timedelta(days=1), "Synthetic terms", "urn:fixture:terms"),
                                  reviewer=ACTOR)
        binding = journal.bind_evidence(EvidenceBinding(claim_key, proof, component), reviewer=ACTOR)
        bindings.append(Binding(key, binding))
    return tuple(bindings)
