"""Ephemeral FTS5 baseline. Authorization occurs before indexing and after ranking."""
from dataclasses import dataclass
from datetime import datetime
import re
import sqlite3
import unicodedata
from .evidence import Evidence, Claim, Review, verdict
from .policy import Grant, decide


def normalize(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


@dataclass(frozen=True)
class Context:
    role: str
    purpose: str
    now: datetime
    grants: tuple[Grant, ...]
    revoked: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Hit:
    claim: Claim
    evidence: Evidence


def allowed(e: Evidence, context: Context, action: str) -> bool:
    return decide(source_ref=e.source_ref, revision=e.revision, access=e.access,
                  role=context.role, purpose=context.purpose, action=action,
                  destination="local", now=context.now, grants=context.grants,
                  revoked=e.source_ref in context.revoked).allowed


def search(query: str, claims: tuple[Claim, ...], evidence: dict[str, Evidence],
           reviews: tuple[Review, ...], context: Context, *, limit: int = 5,
           version: str | None = None) -> tuple[Hit, ...]:
    if not 1 <= limit <= 50 or len(query) > 1024:
        raise ValueError("query_limit")
    words = re.findall(r"[^\W_]+", normalize(query), re.UNICODE)
    if not words:
        return ()
    # Review conflicts are checked against all policy-permitted evidence, not just lexical matches.
    permitted = {k:e for k,e in evidence.items() if k == e.id and allowed(e, context, "retrieve")
                 and allowed(e, context, "index")}
    hits = []
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE idx USING fts5(body)")
        for c in claims:
            if version is not None and c.version != version:
                continue
            status, ids = verdict(c, permitted, reviews, context.revoked)
            # If a human review exists but is inaccessible, fail closed rather than ignore possible conflict.
            if any(r.claim_id == c.id and r.human_reviewed and r.evidence_id not in permitted
                   for r in reviews):
                continue
            if status != "supported":
                continue
            for key in ids:
                e = permitted[key]
                hits.append(Hit(c, e))
                db.execute("INSERT INTO idx(rowid,body) VALUES (?,?)",
                           (len(hits), normalize(c.text + " " + e.passage)))
        expression = " AND ".join('"' + word + '"' for word in words)
        ranked = db.execute("SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx), rowid LIMIT ?",
                            (expression, limit)).fetchall()
    return tuple(hits[i-1] for (i,) in ranked if allowed(hits[i-1].evidence, context, "retrieve"))
