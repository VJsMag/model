"""Build a self-contained discovery prototype from an approved public snapshot."""

import argparse
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit
from datetime import date

MAX_INPUT = 24 * 1024 * 1024
MAX_ARTICLES = 4096
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,95}")
_PATH = re.compile(r"/(?:[A-Za-z0-9._~-]+/)*[A-Za-z0-9._~-]*")


def packed(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _fields(raw: Any, keys: str) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) != set(keys.split()):
        raise ValueError("unexpected_public_fields")
    return raw


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate_public_field")
    return result


def read_json(path: Path) -> Any:
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("public_input_too_large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)


def _records(raw: Any, limit: int) -> list:
    if type(raw) is not list or len(raw) > limit:
        raise ValueError("invalid_public_list")
    return raw


def _text(raw: Any, limit: int) -> str:
    if type(raw) is not str or not raw.strip() or len(raw.encode()) > limit or any(
        ord(char) < 32 or ord(char) == 127 for char in raw
    ):
        raise ValueError("invalid_public_text")
    return raw


def _id(raw: Any) -> str:
    if type(raw) is not str or not _ID.fullmatch(raw):
        raise ValueError("invalid_public_id")
    return raw


def _route(raw: Any) -> str:
    value = _text(raw, 512)
    if not _PATH.fullmatch(value) or {".", ".."}.intersection(value.split("/")):
        raise ValueError("unsafe_public_route")
    return value.rstrip("/") or "/"


def _origin(raw: Any) -> str:
    value = _text(raw, 256)
    target = urlsplit(value)
    if (target.scheme != "https" or not target.hostname or target.port is not None
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]+)", target.hostname)
            or target.hostname.endswith((".localhost", ".local", ".internal", ".test"))
            or value != f"https://{target.hostname}"):
        raise ValueError("invalid_public_origin")
    return value


def _labels(raw: Any, count: int = 32, length: int = 160) -> list[str]:
    return [_text(value, length) for value in _records(raw, count)]


def _article(raw: Any) -> dict[str, Any]:
    row = _fields(raw, "id revision visibility path canonical_path date title description label headings body topics "
                  "authors artists festivals venues software versions models protocols codecs media entities")
    if row["visibility"] != "public":
        raise ValueError("public_visibility_required")
    _id(row["id"])
    _id(row["revision"])
    _route(row["path"])
    _route(row["canonical_path"])
    for name in ("title", "description", "label"):
        _text(row[name], 1024)
    if type(row["date"]) is not str or date.fromisoformat(row["date"]).isoformat() != row["date"]:
        raise ValueError("invalid_public_date")
    for field in ("topics", "authors", "artists", "festivals", "venues", "software", "versions", "models", "protocols", "codecs"):
        _labels(row[field])
    _labels(row["headings"], 48, 512)
    _labels(row["body"], 128, 4096)
    for asset in _records(row["media"], 24):
        _fields(asset, "title label file_type")
        for value in asset.values():
            _text(value, 160)
    for entity in _records(row["entities"], 24):
        _fields(entity, "id kind label aliases")
        _id(entity["id"])
        _id(entity["kind"])
        _text(entity["label"], 160)
        _labels(entity["aliases"], 12)
    return row


def _format(data: dict[str, Any]) -> None:
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("unsupported_public_format")


def build_data(snapshot: Any, approvals: Any, vocabulary: Any) -> dict[str, Any]:
    """Require a separately approved exact document digest for every input row."""
    corpus = _fields(snapshot, "schema_version articles")
    manifest = _fields(approvals, "schema_version origin approved synonyms_sha256")
    aliases = _fields(vocabulary, "schema_version groups")
    for value in (corpus, manifest, aliases):
        _format(value)
    origin = _origin(manifest["origin"])
    if manifest["synonyms_sha256"] != sha256(packed(aliases)).hexdigest():
        raise ValueError("unapproved_public_vocabulary")
    allowed = {}
    for entry in _records(manifest["approved"], MAX_ARTICLES):
        _fields(entry, "id sha256")
        identity = _id(entry["id"])
        digest = entry["sha256"]
        if identity in allowed or type(digest) is not str or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("invalid_public_approval")
        allowed[identity] = digest
    documents = {}
    routes = set()
    for source in _records(corpus["articles"], MAX_ARTICLES):
        row = _article(source)
        identity, route = row["id"], _route(row["path"])
        if identity in documents or route in routes:
            raise ValueError("duplicate_public_document")
        if allowed.get(identity) != sha256(packed(row)).hexdigest():
            raise ValueError("unapproved_public_document")
        documents[identity] = row
        routes.add(route)
    if allowed.keys() != documents.keys():
        raise ValueError("public_snapshot_missing_approved_document")
    canonical = {route: row for row in documents.values() if (route := _route(row["path"])) == _route(row["canonical_path"])}
    if any(_route(row["canonical_path"]) not in canonical for row in documents.values()):
        raise ValueError("missing_public_canonical_document")
    groups = []
    used: set[str] = set()
    for row in _records(aliases["groups"], 128):
        items = _labels(row, 12, 96)
        keys = {item.casefold() for item in items}
        if len(items) < 2 or len(keys) != len(items) or keys & used:
            raise ValueError("invalid_synonym_group")
        used.update(keys)
        groups.append(sorted(items))
    return {"schema_version": 1, "origin": origin, "documents": sorted(canonical.values(), key=lambda row: row["id"]),
            "synonyms": sorted(groups), "canonical_duplicates": len(documents) - len(canonical)}


def _script_data(data: dict[str, Any]) -> str:
    return packed(data).decode().replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def static_page(data: dict[str, Any]) -> str:
    assets = files("vjsmag").joinpath("discovery_static")
    page = assets.joinpath("page.html").read_text(encoding="utf-8")
    page = page.replace("__ENGINE__", assets.joinpath("engine.js").read_text(encoding="utf-8"))
    return page.replace("__PUBLIC_DATA__", _script_data(data), 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--synonyms", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--format", choices=("html", "json"), default="html")
    args = parser.parse_args(argv)
    try:
        data = build_data(read_json(args.corpus), read_json(args.manifest), read_json(args.synonyms))
        output = packed(data) if args.format == "json" else static_page(data).encode()
        with args.output.open("xb") as stream:
            stream.write(output)
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "public_discovery_build_failed\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
