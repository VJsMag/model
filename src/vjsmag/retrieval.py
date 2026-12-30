"""Trusted retrieval entry point for persistent and synthetic sessions."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

from .authority import Context as Context
from .evidence import Claim, Evidence, Hit as Hit, bounded_text
from .retrieval_ranking import normalize as normalize

if TYPE_CHECKING:
    from .retrieval_catalog import Catalog
    from .retrieval_index import RetrievalIndex

MAX_INDEX_CLAIMS = 200
MAX_INDEX_ROWS = 500
MAX_HITS = 50


def allowed(evidence: Evidence, context: Context, action: str) -> bool:
    return context.authority.allows(context, evidence, action)


def _rank(db: sqlite3.Connection, words: list[str], hits: tuple[Hit, ...], limit: int) -> tuple[Hit, ...]:
    expression = " AND ".join('"' + word + '"' for word in words)
    ranked = db.execute(
        "SELECT rowid FROM idx WHERE idx MATCH ? ORDER BY bm25(idx), rowid LIMIT ?",
        (expression, limit),
    ).fetchall()
    return tuple(hits[index - 1] for (index,) in ranked)


def search(query: str, claims: tuple[Claim, ...], context: Context, *, limit: int = 5,
           version: str | None = None, index: RetrievalIndex | None = None,
           catalog: Catalog | None = None) -> tuple[Hit, ...]:
    if index is not None:
        from .retrieval_index import Filters

        if catalog is None:
            raise ValueError("reviewed_catalog_required")
        return index.query(query, claims, context, catalog, filters=Filters(version=version), limit=limit).hits
    if type(limit) is not int or not 1 <= limit <= MAX_HITS or len(claims) > MAX_INDEX_CLAIMS:
        raise ValueError("query_limit")
    if query == "" or (type(query) is str and not query.strip() and len(query) <= 1024):
        return ()
    if not bounded_text(query, 1024):
        raise ValueError("query_limit")
    words = re.findall(r"[^\W_]+", normalize(query), re.UNICODE)
    if not words:
        return ()
    authority = context.authority
    with closing(sqlite3.connect(":memory:")) as db:
        with authority.snapshot() as epoch:
            hits: list[Hit] = []
            for claim in claims:
                if type(claim) is not Claim or (version is not None and claim.version != version):
                    continue
                hits.extend(Hit(claim, item) for item in authority.indexable(context, claim))
                if len(hits) > MAX_INDEX_ROWS:
                    raise ValueError("index_limit")
            considered = tuple(hits)
            if not considered or not authority._indexable_batch(context, considered):
                return ()
            db.execute("CREATE VIRTUAL TABLE idx USING fts5(body)")
            db.executemany("INSERT INTO idx(rowid,body) VALUES (?,?)", (
                (index, normalize(hit.evidence.passage))
                for index, hit in enumerate(considered, start=1)
            ))
        ranked = _rank(db, words, considered, limit)
        return authority._issue_ranked(context, epoch, considered, ranked)


def inspect_candidates(evidence: tuple[Evidence, ...], context: Context) -> tuple[Evidence, ...]:
    """Reviewer inspection stays outside answer indexes and does not issue hits."""
    if len(evidence) > 100:
        raise ValueError("inspection_limit")
    if context.role != "rights_reviewer":
        return ()
    with context.authority.snapshot():
        return tuple(item for item in evidence if context.authority.allows(context, item, "inspect"))
