"""Operator-owned source, claim and permission state for a local session."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import RLock
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary, WeakSet

from .evidence import MAX_EVIDENCE_BYTES, Claim, Evidence, Hit, Review, bounded_text, strict_json, verdict
from .policy import ACCESS_SCOPES, Grant, aware, decide

if TYPE_CHECKING:
    from .graph import GraphApproval
    from .local_runtime import LocalRoute, PromptApproval


@dataclass(frozen=True)
class SourceAuthority:
    source_ref: str
    revision: str
    access: str
    evidence_ids: frozenset[str]


@dataclass(frozen=True, eq=False)
class Context:
    authority: Authority
    principal: str
    role: str
    purpose: str

    @property
    def scope(self) -> tuple[str, str, str]:
        return self.principal, self.role, self.purpose


class Authority:
    """The host application authenticates identities before calling this API."""

    def __init__(
        self, principals: Mapping[str, str], *, grants: tuple[Grant, ...] = (),
        local_route: LocalRoute | None = None, prompt_approvals: tuple[PromptApproval, ...] = (),
        graph_approvals: frozenset[GraphApproval] = frozenset(),
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._principals = dict(principals)
        self._grants = tuple(grants)
        self._local_route = local_route
        self._prompt_approvals = tuple(prompt_approvals)
        self._graph_approvals = frozenset(graph_approvals)
        self._clock = clock
        self._last_now: datetime | None = None
        self._lock = RLock()
        self._epoch = 0
        self._sources: dict[str, SourceAuthority] = {}
        self._revoked: set[str] = set()
        self._evidence: dict[str, Evidence] = {}
        self._claims: dict[str, str] = {}
        self._reviews: dict[str, tuple[Review, ...]] = {}
        self._contexts: WeakSet[Context] = WeakSet()
        self._issued: WeakKeyDictionary[Hit, tuple[str, str, str]] = WeakKeyDictionary()

    @contextmanager
    def snapshot(self) -> Iterator[int]:
        """Serialize short state checks and handoffs, never the model call or ranking."""
        with self._lock:
            yield self._epoch

    def context(self, principal: str, purpose: str) -> Context:
        with self._lock:
            context = Context(self, principal, self._principals.get(principal, ""), purpose)
            self._contexts.add(context)
            return context

    def set_source(self, source: SourceAuthority) -> None:
        if (
            not bounded_text(source.source_ref, 256) or not bounded_text(source.revision, 128)
            or source.access not in ACCESS_SCOPES or type(source.evidence_ids) is not frozenset
        ):
            raise ValueError("invalid_source_authority")
        with self._lock:
            previous = self._sources.get(source.source_ref)
            if previous is not None and previous.revision == source.revision and previous != source:
                raise ValueError("new_source_revision_required")
            self._sources[source.source_ref] = source
            if previous != source:
                self._discard_source_evidence(source.source_ref)
                self._epoch += 1

    def _discard_source_evidence(self, source_ref: str) -> None:
        self._evidence = {
            key: value for key, value in self._evidence.items() if value.source_ref != source_ref
        }

    def replace_grants(self, grants: tuple[Grant, ...]) -> None:
        with self._lock:
            self._grants = tuple(grants)
            self._epoch += 1

    def revoke_source(self, source_ref: str) -> None:
        with self._lock:
            self._revoked.add(source_ref)
            self._discard_source_evidence(source_ref)
            self._epoch += 1

    def register_claim(self, claim: Claim) -> None:
        if type(claim) is not Claim or not claim.valid():
            raise ValueError("invalid_claim")
        with self._lock:
            if self._claims.get(claim.id) != claim.digest:
                self._claims[claim.id] = claim.digest
                self._epoch += 1

    def _allowed(
        self, context: Context, source: SourceAuthority, actions: tuple[str, ...],
        destination: str, now: datetime,
    ) -> bool:
        return (
            context in self._contexts and self._principals.get(context.principal) == context.role
            and bounded_text(context.purpose, 128)
            and all(decide(
                source_ref=source.source_ref, revision=source.revision, access=source.access,
                principal=context.principal, role=context.role, purpose=context.purpose,
                action=action, destination=destination, now=now, grants=self._grants,
                revoked=source.source_ref in self._revoked,
            ).allowed for action in actions)
        )

    def intake(self, context: Context, source_ref: str, revision: str, raw: bytes) -> Evidence | None:
        """Authorize before decoding a single, bounded attachment with no authority fields."""
        if not bounded_text(source_ref, 256) or not bounded_text(revision, 128):
            return None
        with self._lock:
            source = self._sources.get(source_ref)
            if (
                source is None or source.revision != revision
                or not self._allowed(context, source, ("intake",), "local", self.now())
            ):
                return None
            try:
                payload = strict_json(raw, MAX_EVIDENCE_BYTES)
            except (ValueError, RecursionError):
                return None
            if type(payload) is not dict or set(payload) != {"locator", "passage", "version"}:
                return None
            locator, passage, version = payload["locator"], payload["passage"], payload["version"]
            if (
                not bounded_text(locator, 512) or not bounded_text(passage, MAX_EVIDENCE_BYTES)
                or (version is not None and not bounded_text(version, 128))
            ):
                return None
            evidence = Evidence(source_ref, revision, locator, passage, source.access, version)
            if evidence.id not in source.evidence_ids:
                return None
            if not self._allowed(context, source, ("intake",), "local", self.now()):
                return None
            if evidence.id not in self._evidence:
                self._evidence[evidence.id] = evidence
                self._epoch += 1
            return evidence

    def _evidence_allowed(
        self, context: Context, evidence: Evidence, actions: tuple[str, ...],
        destination: str, now: datetime,
    ) -> bool:
        source = self._sources.get(evidence.source_ref)
        return (
            source is not None and source.revision == evidence.revision and source.access == evidence.access
            and self._evidence.get(evidence.id) == evidence
            and self._allowed(context, source, actions, destination, now)
        )

    def allows(self, context: Context, evidence: Evidence, action: str) -> bool:
        with self._lock:
            return self._evidence_allowed(context, evidence, (action,), "local", self.now())

    def record_review(self, context: Context, claim: Claim, evidence_id: str, state: str) -> bool:
        with self._lock:
            evidence = self._evidence.get(evidence_id)
            if (
                type(claim) is not Claim or not claim.valid()
                or self._claims.get(claim.id) != claim.digest or evidence is None
                or state not in {"supported", "contradicted", "withdrawn"}
                or (claim.version is not None and claim.version != evidence.version)
                or not self._evidence_allowed(context, evidence, ("review",), "local", self.now())
            ):
                return False
            reviews = tuple(
                review for review in self._reviews.get(claim.digest, ())
                if (review.reviewer, review.evidence_id) != (context.principal, evidence_id)
            )
            if state != "withdrawn":
                reviews += (Review(claim.digest, evidence_id, evidence.revision, state, context.principal),)
            self._reviews[claim.digest] = reviews
            self._epoch += 1
            return True

    def _support(
        self, context: Context, claim: Claim, actions: tuple[str, ...], destination: str, now: datetime,
    ) -> tuple[Evidence, ...]:
        if not claim.valid() or self._claims.get(claim.id) != claim.digest:
            return ()
        reviews = self._reviews.get(claim.digest, ())
        status, ids = verdict(claim, self._evidence, reviews)
        if status != "supported":
            return ()
        sources = tuple(self._evidence[key] for key in ids)
        if len({source.access for source in sources}) != 1 or not all(
            self._evidence_allowed(context, source, actions, destination, now) for source in sources
        ):
            return ()
        return sources

    def indexable(self, context: Context, claim: Claim) -> tuple[Evidence, ...]:
        with self._lock:
            return self._support(context, claim, ("index", "retrieve"), "local", self.now())

    def _issue_ranked(
        self, context: Context, epoch: int, considered: tuple[Hit, ...], ranked: tuple[Hit, ...],
    ) -> tuple[Hit, ...]:
        with self._lock:
            if (self._epoch != epoch or not set(ranked) <= set(considered)
                    or not self._indexable_batch(context, considered)):
                return ()
            for hit in ranked:
                self._issued[hit] = context.scope
            return ranked

    def _indexable_batch(self, context: Context, hits: tuple[Hit, ...]) -> bool:
        with self._lock:
            now = self.now()
            return all(hit.evidence in self._support(
                context, hit.claim, ("index", "retrieve"), "local", now
            ) for hit in hits)

    def verify_hits(
        self, context: Context, hits: tuple[Hit, ...], actions: tuple[str, ...],
        destination: str = "local", *, also_local: tuple[str, ...] = (),
    ) -> bool:
        with self._lock:
            if any(type(hit) is not Hit or self._issued.get(hit) != context.scope for hit in hits):
                return False
            if len({hit.evidence.access for hit in hits}) > 1:
                return False
            now = self.now()
            return all(
                hit.evidence in self._support(context, hit.claim, actions, destination, now)
                and (not also_local or hit.evidence in self._support(
                    context, hit.claim, also_local, "local", now
                ))
                for hit in hits
            )

    @property
    def local_route(self) -> LocalRoute | None:
        return self._local_route

    @property
    def prompt_approvals(self) -> tuple[PromptApproval, ...]:
        return self._prompt_approvals

    @property
    def graph_approvals(self) -> frozenset[GraphApproval]:
        return self._graph_approvals

    def now(self) -> datetime:
        with self._lock:
            current = self._clock()
            if not aware(current):
                return current
            current = current.astimezone(timezone.utc)
            if self._last_now is None or current > self._last_now:
                self._last_now = current
            return self._last_now
