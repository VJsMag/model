"""Strict, dependency-free envelope validation for schema version 1."""
import json
from pathlib import Path

FIELDS = {
    "id": str, "kind": str, "schema_version": int, "source_ref": str,
    "revision": str, "access": str, "rights": str, "review": str,
    "test_status": str, "payload": dict,
}
ENUMS = {
    "access": {"public", "internal", "embargoed", "restricted"},
    "rights": {"unknown", "granted", "denied", "revoked"},
    "review": {"pending", "approved", "rejected", "revoked"},
    "test_status": {"not_executed", "simulated", "executed"},
}


class ContractError(ValueError):
    pass


def validate(record: object) -> dict:
    if type(record) is not dict:
        raise ContractError("record")
    for field, typ in FIELDS.items():
        value = record.get(field)
        if type(value) is not typ or (typ is str and not value.strip()):
            raise ContractError(field)
        if field in ENUMS and value not in ENUMS[field]:
            raise ContractError(field)
    if record["schema_version"] != 1:
        raise ContractError("schema_version")
    if set(record) != set(FIELDS):
        raise ContractError("unexpected_field")
    return record


def records(path: Path, max_bytes: int = 1_048_576):
    with path.open("rb") as stream:
        while raw := stream.readline(max_bytes + 1):
            if len(raw) > max_bytes:
                raise ContractError("record_size")
            try:
                def unique(pairs):
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError("duplicate key")
                        result[key] = value
                    return result

                yield validate(json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError())))
            except (UnicodeError, ValueError, RecursionError) as exc:
                if isinstance(exc, ContractError):
                    raise
                raise ContractError("invalid_jsonl") from None


def confined(root: Path, relative: str) -> Path:
    root = root.resolve(strict=True)
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ContractError("outside_root")
    target = (root / candidate).resolve()
    if not target.is_relative_to(root):
        raise ContractError("outside_root")
    return target
