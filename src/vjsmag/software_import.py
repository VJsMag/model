"""Bounded JSON import for software candidates. Review happens in a separate journal."""

from collections.abc import Callable
from datetime import date
import json
from pathlib import Path
from typing import Any

from .software import (
    Basis, Catalog, Deployment, Edition, Environment, Facet, Fact, Label, Product, Question, Release, ReleaseKey,
)

MAX_BYTES = 1_048_576


def _object(raw: object, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(required) - raw.keys() or raw.keys() - set(required + optional):
        raise ValueError("invalid_software_import_fields")
    return raw


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate_software_import_field")
    return record


def _str(raw: object) -> str:
    if type(raw) is not str:
        raise ValueError("software_import_string_required")
    return raw


def _optional(raw: object) -> str | None:
    return None if raw is None else _str(raw)


def _date(raw: object) -> date:
    value = _str(raw)
    result = date.fromisoformat(value)
    if value != result.isoformat():
        raise ValueError("invalid_software_import_date")
    return result


def _day(raw: object) -> date | None:
    return None if raw is None else _date(raw)


def _many[T](raw: object, parse: Callable[[object], T], limit: int) -> tuple[T, ...]:
    if type(raw) is not list or len(raw) > limit:
        raise ValueError("invalid_software_import_list")
    return tuple(parse(item) for item in raw)


def _label(raw: object) -> Label:
    rec = _object(raw, ("spelling", "language"), ("since", "until"))
    return Label(_str(rec["spelling"]), _str(rec["language"]), _day(rec.get("since")), _day(rec.get("until")))


def _edition(raw: object) -> Edition:
    rec = _object(raw, ("id", "labels"))
    return Edition(_str(rec["id"]), _many(rec["labels"], _label, 32))


def _product(raw: object) -> Product:
    rec = _object(raw, ("id", "labels", "editions", "official_site"))
    return Product(_str(rec["id"]), _many(rec["labels"], _label, 32),
                   _many(rec["editions"], _edition, 32), _optional(rec["official_site"]))


def _key(raw: object) -> ReleaseKey:
    rec = _object(raw, ("product", "edition", "version"))
    return ReleaseKey(_str(rec["product"]), _str(rec["edition"]), _str(rec["version"]))


def _release(raw: object) -> Release:
    rec = _object(raw, ("key", "released_on"), ("documentation", "release_notes", "learning_resources", "related_stories"))
    return Release(
        _key(rec["key"]), _day(rec["released_on"]), _many(rec.get("documentation", []), _str, 64),
        _optional(rec.get("release_notes")), _many(rec.get("learning_resources", []), _str, 64),
        _many(rec.get("related_stories", []), _str, 64),
    )


def parse_environment(raw: object) -> Environment:
    rec = _object(raw, ("os", "os_version", "architecture", "deployment"), ("host", "host_version", "hardware"))
    return Environment(
        _str(rec["os"]), _str(rec["os_version"]), _str(rec["architecture"]), Deployment(rec["deployment"]),
        _optional(rec.get("host")), _optional(rec.get("host_version")), _many(rec.get("hardware", []), _str, 32),
    )


def _question(raw: object) -> Question:
    rec = _object(raw, ("release", "environment", "facet", "topic"))
    return Question(_key(rec["release"]), parse_environment(rec["environment"]), Facet(rec["facet"]), _str(rec["topic"]))


def _fact(raw: object) -> Fact:
    rec = _object(raw, ("statement", "scope", "basis", "supported", "value", "observed_on", "review_by"))
    return Fact(
        _str(rec["statement"]), _question(rec["scope"]), Basis(rec["basis"]), rec["supported"], _str(rec["value"]),
        _date(rec["observed_on"]), _date(rec["review_by"]),
    )


def _decode(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise ValueError("software_import_too_large")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("invalid_software_import_json") from None


def parse_catalog(raw: bytes) -> Catalog:
    rec = _object(_decode(raw), ("schema_version", "products", "releases", "facts"))
    if type(rec["schema_version"]) is not int or rec["schema_version"] != 1:
        raise ValueError("unsupported_software_import_version")
    return Catalog(
        _many(rec["products"], _product, 256), _many(rec["releases"], _release, 4096),
        _many(rec["facts"], _fact, 8192),
    )


def load_catalog(path: Path) -> Catalog:
    with path.open("rb") as stream:
        return parse_catalog(stream.read(MAX_BYTES + 1))


def load_environment(path: Path) -> Environment:
    with path.open("rb") as stream:
        return parse_environment(_decode(stream.read(MAX_BYTES + 1)))
