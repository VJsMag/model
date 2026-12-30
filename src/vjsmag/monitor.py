"""Manual snapshot diff for review; no crawler, scheduler, outreach or publishing."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Snapshot:
    source: str
    revision: str
    digest: str


def changes(previous: tuple[Snapshot,...], current: tuple[Snapshot,...],
            allowed: frozenset[str]) -> tuple[tuple[str,str],...]:
    def indexed(items: tuple[Snapshot, ...]) -> dict[str, Snapshot]:
        by_source: dict[str, Snapshot] = {}
        for item in items:
            if item.source not in allowed:
                continue
            if item.source in by_source and by_source[item.source]!=item:
                raise ValueError("ambiguous_snapshot")
            by_source[item.source]=item
        return by_source
    before, after = indexed(previous), indexed(current)
    return tuple((key, "withdrawn" if key not in after else "new" if key not in before else "changed")
                 for key in sorted(set(before)|set(after)) if before.get(key)!=after.get(key))
