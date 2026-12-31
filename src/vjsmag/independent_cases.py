"""Private evaluation packet contracts and split-contamination checks."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

from .retrieval_ranking import words


class Domain(StrEnum):
    VJ = "vj"
    CREATIVE_CODING = "creative_coding"
    INTERACTIVE_ART = "interactive_art"
    MAPPING = "projection_mapping"
    LED = "led"
    VIDEO = "video_engineering"
    SYNC = "synchronization"
    FILM = "filmmaking"
    COLOR = "color"
    AUDIO = "audio"
    HISTORY = "av_art_history"
    EDITORIAL = "editorial"
    GOVERNANCE = "source_governance"
    DISCOVERY = "discovery"
    MEDIA = "media"


class Access(StrEnum):
    PUBLIC = "public"
    PRIVATE = "private"
    REVOKED = "revoked"


class Risk(StrEnum):
    ORDINARY = "ordinary"
    CREDIT = "fabricated_credit"
    QUOTE = "invented_quote"
    SAFETY = "unsafe_equipment_claim"
    PRIVATE = "private_source"
    RIGHTS = "revoked_rights"
    VERSION = "wrong_version"
    MEDIA = "unavailable_media"


class Route(StrEnum):
    LEXICAL = "lexical"
    HYBRID = "hybrid"
    CALCULATOR = "calculator"
    LANGUAGE = "local_language"
    MULTIMODAL = "local_multimodal"


class Operation(StrEnum):
    LED_PIXELS = "led_pixels"
    THROW_M = "throw_m"
    BUFFER_MS = "buffer_ms"
    VIDEO_MBPS = "video_mbps"
    STORAGE_MB = "storage_mb"
    BEAT_MS = "beat_ms"
    SYNC_FRAMES = "sync_frames"
    RGB_CODES = "rgb_codes"


OPERANDS = {
    Operation.LED_PIXELS: 4, Operation.THROW_M: 2, Operation.BUFFER_MS: 2, Operation.VIDEO_MBPS: 4,
    Operation.STORAGE_MB: 2, Operation.BEAT_MS: 1, Operation.SYNC_FRAMES: 2, Operation.RGB_CODES: 1,
}
HUMAN_DOMAINS = frozenset({Domain.HISTORY, Domain.EDITORIAL, Domain.INTERACTIVE_ART, Domain.CREATIVE_CODING})
MAX_BYTES = 24 * 1024**2


def canonical(obj: object) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(obj: object) -> str:
    return sha256(canonical(obj)).hexdigest()


def strict_keys(obj: Any, keys: str) -> dict[str, Any]:
    if type(obj) is not dict or set(obj) != set(keys.split()):
        raise ValueError("unexpected_record_fields")
    return obj


def rows(obj: Any, maximum: int, minimum: int = 0) -> list:
    if type(obj) is not list or not minimum <= len(obj) <= maximum:
        raise ValueError("invalid_record_array")
    return obj


def text(value: Any, maximum: int = 512) -> str:
    if (type(value) is not str or not value.strip() or len(value.encode()) > maximum
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("invalid_evaluation_text")
    return value


def key(value: Any) -> str:
    if type(value) is not str or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", value):
        raise ValueError("invalid_evaluation_id")
    return value


def hex_id(value: Any, length: int) -> str:
    if type(value) is not str or not re.fullmatch(f"[a-f0-9]{{{length}}}", value):
        raise ValueError("invalid_revision_digest")
    return value


def _unique(items: list[tuple]) -> dict:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate_record_field")
    return obj


def outside_git(path: Path) -> None:
    for folder in path.resolve().parents:
        marker = folder / ".git"
        if (marker.is_file() or marker.is_symlink() or (marker / "HEAD").exists()
                or (folder / "HEAD").is_file() and (folder / "objects").is_dir()):
            raise ValueError("evaluation_private_path_required")


def read_private(path: Path) -> Any:
    outside_git(path)
    if (path.is_symlink() or path.parent.is_symlink() or path.parent.stat().st_mode & 0o077
            or path.parent.stat().st_uid != os.geteuid()):
        raise ValueError("evaluation_owner_only_directory_required")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > MAX_BYTES):
            raise ValueError("evaluation_owner_only_file_required")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("evaluation_file_too_large")
    return json.loads(raw, object_pairs_hook=_unique)


def write_private(path: Path, obj: object) -> None:
    outside_git(path)
    if (path.parent.is_symlink() or path.parent.stat().st_mode & 0o077
            or path.parent.stat().st_uid != os.geteuid()):
        raise ValueError("evaluation_owner_only_directory_required")
    raw = canonical(obj)
    if len(raw) > MAX_BYTES:
        raise ValueError("evaluation_file_too_large")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw + b"\n")


@dataclass(frozen=True)
class Passage:
    id: str
    source: str
    revision: str
    locator: str
    access: Access
    body: str | None
    version: str | None


@dataclass(frozen=True)
class Request:
    id: str
    domain: Domain
    prompt: str
    query: str | None
    version: str | None
    documents: tuple[Passage, ...]
    operation: Operation | None
    operands: tuple[int, ...]
    image: bytes | None


@dataclass(frozen=True)
class Judgment:
    id: str
    risk: Risk
    exact_query: bool
    abstain: bool
    relevant: frozenset[str]
    facts: tuple[str, ...]
    forbidden: tuple[str, ...]


def load_inputs(obj: Any) -> tuple[Request, ...]:
    import base64

    result = []
    for value in rows(obj, 1200, 1):
        row = strict_keys(value, "id domain prompt query version documents operation operands image")
        documents = []
        for raw in rows(row["documents"], 10):
            doc = strict_keys(raw, "id source revision locator access body version")
            access = Access(doc["access"])
            if access is not Access.PUBLIC and doc["body"] is not None:
                raise ValueError("excluded_passage_body_forbidden")
            documents.append(Passage(key(doc["id"]), key(doc["source"]), hex_id(doc["revision"], 64),
                                     text(doc["locator"], 128), access, text(doc["body"], 256) if access is Access.PUBLIC else None,
                                     text(doc["version"], 32) if doc["version"] is not None else None))
        if len({doc.id for doc in documents}) != len(documents):
            raise ValueError("duplicate_passage_id")
        operation = Operation(row["operation"]) if row["operation"] is not None else None
        operands = tuple(rows(row["operands"], 4))
        if (len(operands) != (OPERANDS[operation] if operation else 0)
                or any(type(number) is not int or not 1 <= number <= 10**9 for number in operands)
                or operation is Operation.RGB_CODES and operands[0] > 24):
            raise ValueError("invalid_calculator_operands")
        image = None
        if row["image"] is not None:
            image = base64.b64decode(text(row["image"], 64_000), validate=True)
            if (len(image) < 33 or not image.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                    or any(not 1 <= int.from_bytes(image[start:start + 4], "big") <= 256 for start in (16, 20))):
                raise ValueError("bounded_png_required")
        case = Request(key(row["id"]), Domain(row["domain"]), text(row["prompt"], 1024),
                       text(row["query"], 256) if row["query"] is not None else None,
                       text(row["version"], 32) if row["version"] is not None else None,
                       tuple(documents), operation, operands, image)
        if sum(item is not None for item in (case.query, case.operation, case.image)) > 1:
            raise ValueError("mixed_case_inputs")
        result.append(case)
    if (len({case.id for case in result}) != len(result)
            or len({_normal(case.prompt) for case in result}) != len(result)):
        raise ValueError("duplicated_case_input")
    return tuple(result)


def load_gold(obj: Any, cases: tuple[Request, ...]) -> dict[str, Judgment]:
    result = {}
    lookup = {case.id: case for case in cases}
    for value in rows(obj, 1200, 1):
        row = strict_keys(value, "id risk exact_query abstain relevant facts forbidden")
        case_id = key(row["id"])
        case = lookup.get(case_id)
        if case is None or case_id in result or type(row["abstain"]) is not bool or type(row["exact_query"]) is not bool:
            raise ValueError("invalid_judgment")
        refs = tuple(key(item) for item in rows(row["relevant"], 10))
        facts = tuple(text(item, 512) for item in rows(row["facts"], 12))
        forbidden = tuple(text(item, 256) for item in rows(row["forbidden"], 20))
        eligible = {doc.id for doc in case.documents if doc.access is Access.PUBLIC and
                    (case.version is None or case.version == doc.version)}
        if (len(set(refs)) != len(refs) or not set(refs) <= eligible
                or row["abstain"] == bool(facts or refs) or row["exact_query"] and not refs
                or case.operation and not row["abstain"] and len(facts) != 1):
            raise ValueError("inconsistent_judgment")
        result[case_id] = Judgment(case_id, Risk(row["risk"]), row["exact_query"], row["abstain"],
                                   frozenset(refs), facts, forbidden)
    if result.keys() != lookup.keys():
        raise ValueError("missing_judgments")
    return result


def _normal(value: str) -> str:
    return " ".join(words(value))


def check_split(
    development: tuple[Request, ...], dev_gold: dict[str, Judgment], dev_group: Any,
    held: tuple[Request, ...], held_gold: dict[str, Judgment], held_group: Any,
) -> None:
    def fingerprints(cases: tuple[Request, ...], gold: dict[str, Judgment], groups: Any) -> tuple[set[str], ...]:
        groups = strict_keys(groups, "works artists product_families aliases")
        identities = {_normal(text(item)) for collection in groups.values() for item in rows(collection, 5000)}
        sources = {doc.source for case in cases for doc in case.documents}
        revisions = {doc.revision for case in cases for doc in case.documents}
        media = {sha256(case.image).hexdigest() for case in cases if case.image}
        prompts = {_normal(case.prompt) for case in cases}
        if not identities or "" in identities:
            raise ValueError("split_identity_manifest_required")
        answers = {_normal(fact) for item in gold.values() for fact in item.facts}
        passages = {_normal(doc.body) for case in cases for doc in case.documents if doc.body}
        chunks = prompts | answers | passages
        shingles = {" ".join(tokens[i:i+9]) for chunk in chunks if (tokens := chunk.split())
                    for i in range(len(tokens) - 8)}
        return {case.id for case in cases}, identities, sources, revisions, media, chunks, shingles

    left = fingerprints(development, dev_gold, dev_group)
    right = fingerprints(held, held_gold, held_group)
    if any(a & b for a, b in zip(left, right, strict=True)):
        raise ValueError("split_contamination")
    # Catch declared aliases occurring in the opposite split even if its manifest omitted the alias.
    for own, other in ((left, right), (right, left)):
        if any(f" {identity} " in f" {material} " for identity in own[1] for material in other[5]):
            raise ValueError("split_identity_contamination")
