"""Read-only inventory via an injected scoped Drive client. No credentials in code."""
from dataclasses import dataclass
from typing import Protocol, TypedDict
import csv
import io


@dataclass(frozen=True)
class Item:
    id: str
    parent: str
    revision: str
    title: str
    mime: str
    shortcut: bool = False
    modified_time: str | None = None
    size: int | None = None
    can_download: bool | None = None


class InventoryClient(Protocol):
    def list_children(self, parent: str, page_token: str | None) -> tuple[list[Item], str | None]: ...


def inventory(client: InventoryClient, root: str, *, max_items: int = 10000,
              max_pages: int = 1000) -> dict[str, Item]:
    """Traverse direct parent relationships only; shortcuts never followed."""
    if not root.strip() or max_items < 1 or max_pages < 1:
        raise ValueError("invalid_limits")
    pending = [root]
    visited: set[str] = set()
    items: dict[str, Item] = {}
    pages = 0
    while pending:
        parent = pending.pop()
        if parent in visited:
            continue
        visited.add(parent)
        token = None
        tokens: set[str | None] = set()
        while True:
            pages += 1
            if pages > max_pages or token in tokens:
                raise ValueError("pagination_limit_or_cycle")
            tokens.add(token)
            children, following = client.list_children(parent, token)
            for item in children:
                if item.parent != parent or item.id == root or not item.id or not item.revision:
                    raise ValueError("invalid_parent_or_revision")
                if item.id in items and items[item.id] != item:
                    raise ValueError("ambiguous_revision_or_parent")
                if len(items) >= max_items and item.id not in items:
                    raise ValueError("inventory_limit")
                items[item.id] = item
                if not item.shortcut and item.mime == "application/vnd.google-apps.folder":
                    pending.append(item.id)
            if not following:
                break
            token = following
    return dict(sorted(items.items()))


def diff(previous: dict[str, Item], current: dict[str, Item]) -> dict[str, tuple[str, ...]]:
    return {
        "changed": tuple(sorted(k for k in current if k not in previous or current[k] != previous[k])),
        "missing_or_revoked": tuple(sorted(set(previous) - set(current))),
    }


class CandidateRow(TypedDict):
    row: int
    candidate: dict[str, str]
    review: str
    rights: str
    test_status: str


def candidate_rows(raw: bytes, *, delimiter: str = ",", max_bytes: int = 1_048_576,
                   max_rows: int = 10000) -> tuple[CandidateRow, ...]:
    """Content stays untrusted; producer cannot supply approval or test status."""
    if len(raw) > max_bytes or delimiter not in {",", "\t"}:
        raise ValueError("invalid_input")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=delimiter, strict=True)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("invalid_headers")
    out: list[CandidateRow] = []
    for row_number, row in enumerate(reader, 2):
        if len(out) >= max_rows or None in row or None in row.values():
            raise ValueError("invalid_row")
        out.append({"row": row_number, "candidate": row, "review": "pending",
                    "rights": "unknown", "test_status": "not_executed"})
    return tuple(out)
