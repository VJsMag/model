"""Pure deny-by-default decision layer; trusted grants are supplied separately."""
from dataclasses import dataclass
from datetime import datetime

REVISION = "1"
ROLES = {
    "editor": {"inspect", "index", "retrieve", "infer", "quote", "translate", "preview"},
    "engineer": {"inspect", "index", "retrieve", "infer"},
    "rights_reviewer": {"inspect"},
}


@dataclass(frozen=True)
class Grant:
    source_ref: str
    revision: str
    role: str
    purpose: str
    action: str
    expires: datetime
    human_reviewed: bool
    revoked: bool = False


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    policy_revision: str = REVISION


def decide(*, source_ref: str, revision: str, access: str, role: str,
           purpose: str, action: str, destination: str, now: datetime,
           grants: tuple[Grant, ...] = (), revoked: bool = False) -> Decision:
    if destination != "local" or action not in ROLES.get(role, set()):
        return Decision(False, "boundary")
    if access not in {"public", "internal", "embargoed", "restricted"} or revoked:
        return Decision(False, "scope_or_revocation")
    if now.tzinfo is None or now.utcoffset() is None or not purpose:
        return Decision(False, "invalid_context")
    matching = [g for g in grants if (g.source_ref, g.revision, g.role, g.purpose, g.action)
                == (source_ref, revision, role, purpose, action)]
    if not matching or any(g.revoked or not g.human_reviewed or g.expires.tzinfo is None
                           or g.expires.utcoffset() is None or g.expires <= now for g in matching):
        return Decision(False, "no_current_grant")
    return Decision(True, "current_local_grant")
