"""Rights contracts for individual media components and exact uses."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import re

from .lineage import RevisionKey, text


class MediaKind(StrEnum):
    WORK = "work"
    PERFORMANCE = "performance"
    RECORDING = "recording"
    ORIGINAL_FILE = "original_file"
    ARTWORK = "artwork"
    FOOTAGE = "footage"
    MUSIC = "music"
    SOUNDTRACK = "soundtrack"
    CAPTIONS = "captions"
    TRANSCRIPT = "transcript"
    DERIVATIVE = "derivative"
    PUBLICATION = "publication"


class Use(StrEnum):
    VIEW = "view"
    DECODE = "decode"
    ANALYZE = "analyze"
    INDEX = "index"
    EMBED = "embed"
    QUOTE = "quote"
    TRANSLATE = "translate"
    TRANSCRIBE = "transcribe"
    REPRODUCE = "reproduce"
    EXPORT = "export"
    TRAIN = "train"


class Consent(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


def aware(value: datetime) -> None:
    if type(value) is not datetime or value.utcoffset() is None:
        raise ValueError("timezone_required")


@dataclass(frozen=True)
class MediaRevision:
    key: RevisionKey
    source: RevisionKey
    kind: MediaKind
    creators: tuple[str, ...]
    holders: tuple[str, ...]
    components: tuple[RevisionKey, ...] = ()
    publicly_accessible: bool = False
    alternative_description: str | None = None
    synthetic: bool = False
    embargo_until: datetime | None = None
    supersedes: str | None = None

    def __post_init__(self) -> None:
        if type(self.kind) is not MediaKind or any(
            type(items) is not tuple or len(items) != len(set(items))
            for items in (self.creators, self.holders, self.components)
        ):
            raise ValueError("invalid_media")
        if type(self.publicly_accessible) is not bool or type(self.synthetic) is not bool:
            raise ValueError("invalid_media")
        if self.kind is MediaKind.DERIVATIVE and not self.components:
            raise ValueError("missing_derivative_components")
        for value in (*self.creators, *self.holders):
            text(value)
        for optional in (self.alternative_description, self.supersedes):
            if optional is not None:
                text(optional)
        if self.embargo_until is not None:
            aware(self.embargo_until)


@dataclass(frozen=True)
class RightsScope:
    use: Use
    territory: str
    platform: str
    purpose: str
    article_ref: str | None = None

    def __post_init__(self) -> None:
        if type(self.use) is not Use or not re.fullmatch(r"(?:[A-Z]{2}|WORLD)", self.territory):
            raise ValueError("invalid_rights_scope")
        text(self.platform, limit=128)
        text(self.purpose, limit=128)
        if "*" in self.platform or "*" in self.purpose:
            raise ValueError("invalid_rights_scope")
        if self.article_ref is not None:
            text(self.article_ref, limit=256)
            if "*" in self.article_ref:
                raise ValueError("invalid_rights_scope")


@dataclass(frozen=True)
class RightsGrant:
    id: str
    component: RevisionKey
    holder: str
    scope: RightsScope
    consent: Consent
    starts_at: datetime
    expires_at: datetime
    license: str
    proof_ref: str
    attribution: str | None = None
    restrictions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for value in (self.id, self.holder, self.license, self.proof_ref):
            text(value)
        if type(self.consent) is not Consent or type(self.restrictions) is not tuple:
            raise ValueError("invalid_rights_grant")
        aware(self.starts_at)
        aware(self.expires_at)
        if self.starts_at.timestamp() >= self.expires_at.timestamp():
            raise ValueError("invalid_rights_term")
        for condition in self.restrictions:
            text(condition)
        if self.attribution is not None:
            text(self.attribution)


@dataclass(frozen=True)
class RightsRequest:
    component: RevisionKey
    scope: RightsScope
    attributions: tuple[str, ...] = ()
    disclose_synthetic_origin: bool = False

    def __post_init__(self) -> None:
        if type(self.attributions) is not tuple or type(self.disclose_synthetic_origin) is not bool:
            raise ValueError("invalid_rights_request")
        for attribution in self.attributions:
            text(attribution)


@dataclass(frozen=True, order=True)
class RightsFinding:
    component_id: str
    reason: str


@dataclass(frozen=True)
class RightsDecision:
    permitted: bool
    grants: tuple[str, ...] = ()
    findings: tuple[RightsFinding, ...] = ()
