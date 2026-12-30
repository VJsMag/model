"""Typed version 1 envelopes and bounded, local JSONL input."""

import json
import math
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Literal, Never, TypedDict, cast, get_args

type JSONValue = None | bool | int | float | str | list[JSONValue] | dict[str, JSONValue]
Access = Literal["public", "internal", "embargoed", "restricted"]
Rights = Literal["unknown", "granted", "denied", "revoked"]
ReviewStatus = Literal["pending", "approved", "rejected", "revoked"]
TestStatus = Literal["not_executed", "simulated", "executed"]


class Envelope(TypedDict):
    id: str
    kind: str
    schema_version: Literal[1]
    source_ref: str
    revision: str
    access: Access
    rights: Rights
    review: ReviewStatus
    test_status: TestStatus
    payload: dict[str, JSONValue]


FIELDS = Envelope.__required_keys__
TEXT_FIELDS = ("id", "kind", "source_ref", "revision")
ENUMS = {
    "access": get_args(Access),
    "rights": get_args(Rights),
    "review": get_args(ReviewStatus),
    "test_status": get_args(TestStatus),
}
MAX_RECORD_BYTES = 1_048_576


class ContractCode(StrEnum):
    INVALID_RECORD = "invalid_record"
    MISSING_FIELD = "missing_field"
    INVALID_TYPE = "invalid_type"
    INVALID_VALUE = "invalid_value"
    UNSUPPORTED_VERSION = "unsupported_version"
    UNEXPECTED_FIELD = "unexpected_field"
    RECORD_SIZE = "record_size"
    INVALID_UTF8 = "invalid_utf8"
    INVALID_JSONL = "invalid_jsonl"
    OUTSIDE_ROOT = "outside_root"


class ContractError(ValueError):
    def __init__(
        self, code: ContractCode, *, field: str | None = None, line: int | None = None
    ) -> None:
        super().__init__(code.value)
        self.code = code
        self.field = field
        self.line = line


def _validate_payload(value: object) -> None:
    """Check that values passed directly by Python can be represented as JSON."""
    if type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise ContractError(ContractCode.INVALID_VALUE, field="payload")
            _validate_payload(child)
    elif type(value) is list:
        for child in value:
            _validate_payload(child)
    elif type(value) is float:
        if not math.isfinite(value):
            raise ContractError(ContractCode.INVALID_VALUE, field="payload")
    elif value is not None and type(value) not in (str, bool, int):
        raise ContractError(ContractCode.INVALID_TYPE, field="payload")


def validate(record: object) -> Envelope:
    if type(record) is not dict:
        raise ContractError(ContractCode.INVALID_RECORD)
    expected = (*TEXT_FIELDS, "schema_version", *ENUMS, "payload")
    for field in expected:
        if field not in record:
            raise ContractError(ContractCode.MISSING_FIELD, field=field)
    if record.keys() != FIELDS:
        raise ContractError(ContractCode.UNEXPECTED_FIELD, field="$")
    for field in (*TEXT_FIELDS, *ENUMS):
        value = record[field]
        if type(value) is not str:
            raise ContractError(ContractCode.INVALID_TYPE, field=field)
        if not value.strip() or (field in ENUMS and value not in ENUMS[field]):
            raise ContractError(ContractCode.INVALID_VALUE, field=field)
    if type(record["schema_version"]) is not int:
        raise ContractError(ContractCode.INVALID_TYPE, field="schema_version")
    if record["schema_version"] != 1:
        raise ContractError(ContractCode.UNSUPPORTED_VERSION, field="schema_version")
    if type(record["payload"]) is not dict:
        raise ContractError(ContractCode.INVALID_TYPE, field="payload")
    try:
        _validate_payload(record["payload"])
    except RecursionError:
        raise ContractError(ContractCode.INVALID_VALUE, field="payload") from None
    return cast(Envelope, record)


def bounded_text(raw: bytes, max_bytes: int) -> str:
    if len(raw) > max_bytes:
        raise ContractError(ContractCode.RECORD_SIZE)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ContractError(ContractCode.INVALID_UTF8) from None


def _unique_pairs(pairs: list[tuple[str, JSONValue]]) -> dict[str, JSONValue]:
    result: dict[str, JSONValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_constant(_: str) -> Never:
    raise ValueError("nonfinite JSON constant")


def records(path: Path, max_bytes: int = MAX_RECORD_BYTES) -> Iterator[Envelope]:
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    if not path.is_file():
        raise OSError("regular file required")
    with path.open("rb") as stream:
        line = 0
        while raw := stream.readline(max_bytes + 1):
            line += 1
            try:
                text = bounded_text(raw, max_bytes)
                try:
                    parsed: object = json.loads(
                        text, object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant
                    )
                except (ValueError, RecursionError):
                    raise ContractError(ContractCode.INVALID_JSONL) from None
                yield validate(parsed)
            except ContractError as error:
                raise ContractError(error.code, field=error.field, line=line) from None


def relative_parts(relative: str) -> tuple[str, ...]:
    parts = tuple(relative.split("/"))
    windows = PureWindowsPath(relative)
    if (
        windows.drive or windows.root or "\\" in relative or ":" in relative
        or any(ord(char) < 32 or ord(char) == 127 for char in relative)
        or any(part in {"", ".", ".."} or part.endswith((".", " ")) for part in parts)
    ):
        raise ContractError(ContractCode.OUTSIDE_ROOT)
    return parts


def confined(root: Path, relative: str) -> Path:
    parts = relative_parts(relative)
    try:
        root = root.resolve(strict=True)
        target = root.joinpath(*parts).resolve()
    except RuntimeError:
        raise ContractError(ContractCode.OUTSIDE_ROOT) from None
    if not root.is_dir() or not target.is_relative_to(root):
        raise ContractError(ContractCode.OUTSIDE_ROOT)
    return target
