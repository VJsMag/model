"""Private, revision-bound review of LED device profiles using the local decision journal."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from fractions import Fraction
import json

from .decision_journal import Citation, DecisionJournal
from .evidence import stable_id
from .led_planning import SignalPlan, estimate
from .led_types import CabinetProfile, Plan, ProcessorProfile, ServerProfile
from .lineage import ClaimKind, ClaimRevision, ClaimScope, RevisionKey, SourceKind

type Profile = CabinetProfile | ProcessorProfile | ServerProfile

_PRIMARY = frozenset({SourceKind.OFFICIAL_DOCUMENTATION, SourceKind.MANUFACTURER, SourceKind.STANDARD})


def exact_json(value: object, *, indent: int | None = None) -> str:
    """Serialize exact quantities as a numerator and denominator, without floating-point rounding."""
    def encode(item: object) -> object:
        if type(item) is Fraction:
            return {"numerator": item.numerator, "denominator": item.denominator}
        if isinstance(item, frozenset):
            return sorted(item)
        raise TypeError("unsupported_led_json_value")

    return json.dumps(value, default=encode, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=indent)


def profile_claim(profile: Profile, *, supersedes: str | None = None) -> ClaimRevision:
    """Give a trusted reviewer the exact statement and immutable revision to admit."""
    version = profile.revision.version
    if version is None:
        raise ValueError("firmware_or_fixed_profile_revision_required")
    manufacturer, model, hardware = profile.revision.manufacturer, profile.revision.model, profile.revision.hardware
    kind = type(profile).__name__
    # Port order and mode order are identities of the submitted profile, even when behavior is equivalent.
    digest = stable_id("led-profile-v1", kind, exact_json(asdict(profile)))
    # An operating profile has its own series so the same processor can document multiple modes.
    if isinstance(profile, ProcessorProfile):
        scope = exact_json((asdict(profile.input_mode), asdict(profile.panel_timing), asdict(profile.panel_transfer)))
    elif isinstance(profile, ServerProfile):
        scope = profile.connector.value
    else:
        scope = "cabinet"
    series = stable_id(kind, manufacturer, model, version, scope)
    label = f"{manufacturer} {model} {hardware}"
    return ClaimRevision(RevisionKey("led-engineering", series, digest),
                         f"Documented {kind} specifications for {label}. Profile digest {digest}.",
                         ClaimKind.FACT, ClaimScope.TECHNICAL, version,
                         limitations="Exact device revision and operating profile. Signal engineering only.",
                         supersedes=supersedes)


@dataclass(frozen=True)
class ProfileReview:
    claim: RevisionKey
    status: str
    receipt: str
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True)
class PrivateReport:
    status: str
    review: tuple[ProfileReview, ...]
    signal: SignalPlan | None


def documented_plan(plan: Plan, journal: DecisionJournal, *,
                    can_view_source: Callable[[RevisionKey], bool]) -> PrivateReport:
    """Reassess exact profile claims and caller's local view authorization on every invocation."""
    profiles = [item.profile for group in (plan.cabinets, plan.outputs, plan.processors) for item in group]
    if any(item.revision.version is None for item in profiles):
        return PrivateReport("device_revision_unknown", (), None)
    claims = {claim.key: claim for claim in map(profile_claim, profiles)}
    expected = tuple(claims[key] for key in sorted(claims))
    snapshots = journal.assess_exact_claims(expected)
    reviews = []
    for claim, (decision, citations) in zip(expected, snapshots, strict=True):
        result = decision.assessment
        if result.status != "supported":
            reviews.append(ProfileReview(claim.key, result.reason, decision.id))
        elif not citations or not all(can_view_source(item.source) is True for item in citations):
            reviews.append(ProfileReview(claim.key, "source_view_permission_required", decision.id))
        else:
            primary = tuple(item for item in citations if item.authority in _PRIMARY and item.evidence_id in result.support)
            reviews.append(ProfileReview(claim.key, "documented" if primary else "primary_documentation_required",
                                         decision.id, primary))
    if any(item.status != "documented" for item in reviews):
        return PrivateReport("insufficient_documented_profiles", tuple(reviews), None)
    return PrivateReport("documented_inputs_estimate_only", tuple(reviews), estimate(plan))
