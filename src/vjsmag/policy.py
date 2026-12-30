"""Pure deny-by-default decision table for operator-supplied grants."""

from dataclasses import dataclass
from datetime import datetime, timezone

REVISION = "2"
ACCESS_SCOPES = frozenset({"public", "internal", "embargoed", "restricted"})
ROLES = {
    "editor": frozenset({
        "intake", "inspect", "index", "retrieve", "infer", "generate",
        "review", "quote", "translate", "preview", "export",
    }),
    "engineer": frozenset({"intake", "inspect", "index", "retrieve", "infer", "generate"}),
    "rights_reviewer": frozenset({"inspect"}),
}
DESTINATIONS = {"generate": "loopback", "export": "public_export"}


@dataclass(frozen=True)
class Grant:
    source_ref: str
    revision: str
    principal: str
    role: str
    purpose: str
    action: str
    expires: datetime
    consent: bool
    destination: str = "local"
    revoked: bool = False


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    policy_revision: str = REVISION


def aware(value: datetime) -> bool:
    return type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None


def decide(*, source_ref: str, revision: str, access: str, principal: str, role: str,
           purpose: str, action: str, destination: str, now: datetime,
           grants: tuple[Grant, ...] = (), revoked: bool = False) -> Decision:
    scope = (source_ref, revision, principal, role, purpose, action, destination)
    if not aware(now) or not all(type(item) is str and item.strip() for item in (*scope, access)):
        return Decision(False, "invalid_context")
    if action not in ROLES.get(role, frozenset()) or destination != DESTINATIONS.get(action, "local"):
        return Decision(False, "boundary")
    if revoked or access not in ACCESS_SCOPES or (destination != "local" and access != "public"):
        return Decision(False, "scope_or_revocation")
    matching = [
        grant for grant in grants if (
            grant.source_ref, grant.revision, grant.principal, grant.role,
            grant.purpose, grant.action, grant.destination
        ) == scope
    ]
    if not matching or any(
        grant.revoked is not False or grant.consent is not True
        or not aware(grant.expires)
        or grant.expires.astimezone(timezone.utc) <= now.astimezone(timezone.utc)
        for grant in matching
    ):
        return Decision(False, "no_current_grant")
    return Decision(True, "current_grant")
