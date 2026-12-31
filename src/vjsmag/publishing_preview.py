"""Read-only validation of local generated previews and their pinned manifest."""

from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from html import escape
from pathlib import Path
import json
import re
import stat
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

from .preview import Preview, inspect_xml
from .publishing_graph import Finding, Graph, commit_sha, day, route_path, safe_path


@dataclass(frozen=True)
class PageSpec:
    route: str
    source: str
    author: str | None = None
    post_date: str | None = None
    written: str | None = None
    technical_review_until: str | None = None
    excluded: bool = False
    media_rights: str = "unknown"
    media_review_until: str | None = None

    def __post_init__(self) -> None:
        route_path(self.route)
        safe_path(self.source)
        if type(self.excluded) is not bool or self.media_rights not in {"unknown", "approved", "denied", "synthetic"}:
            raise ValueError("invalid_preview_page_policy")
        if self.author is not None and (type(self.author) is not str or not self.author.strip()):
            raise ValueError("invalid_preview_author")
        for value in (self.post_date, self.written, self.technical_review_until, self.media_review_until):
            if value is not None and date.fromisoformat(value).isoformat() != value:
                raise ValueError("preview_iso_date_required")


@dataclass(frozen=True)
class Manifest:
    sha: str
    origin: str
    checked_on: date
    authors: tuple[str, ...]
    pages: tuple[PageSpec, ...]
    inaccessible_urls: tuple[str, ...] = ()
    synthetic: bool = False

    def __post_init__(self) -> None:
        commit_sha(self.sha)
        origin = urlsplit(self.origin)
        if origin.scheme != "https" or origin.hostname is None or self.origin != f"https://{origin.hostname}":
            raise ValueError("preview_origin_invalid")
        if type(self.checked_on) is not date or type(self.synthetic) is not bool:
            raise ValueError("invalid_preview_manifest")
        if len(self.pages) > 4000 or len({row.route.rstrip("/") for row in self.pages}) != len(self.pages):
            raise ValueError("duplicate_preview_route")
        if (len(self.authors) > 4000 or any(type(author) is not str or not author.strip() for author in self.authors)
                or len(set(self.authors)) != len(self.authors)):
            raise ValueError("invalid_preview_authors")
        if not self.synthetic and any(page.media_rights == "synthetic" for page in self.pages):
            raise ValueError("synthetic_rights_require_synthetic_preview")
        if any(not value.startswith("https://") or len(value) > 512 for value in self.inaccessible_urls):
            raise ValueError("invalid_preview_access_observation")


@dataclass(frozen=True)
class PreviewReport:
    sha: str
    synthetic: bool
    pages_checked: int
    findings: tuple[Finding, ...]


def load_manifest(path: Path) -> Manifest:
    with path.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("preview_manifest_too_large")

    obj = json.loads(raw, object_pairs_hook=_unique)
    if type(obj) is not dict or set(obj) != {"sha", "origin", "checked_on", "authors", "pages", "inaccessible_urls", "synthetic"}:
        raise ValueError("unexpected_preview_manifest_fields")
    for field in ("authors", "pages", "inaccessible_urls"):
        if type(obj[field]) is not list:
            raise ValueError("invalid_preview_manifest")
    return Manifest(**{**obj, "checked_on": date.fromisoformat(obj["checked_on"]), "authors": tuple(obj["authors"]),
                       "pages": tuple(PageSpec(**row) for row in obj["pages"]), "inaccessible_urls": tuple(obj["inaccessible_urls"])})


def _unique(items: list[tuple]) -> dict:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate_preview_field")
    return result


@dataclass(frozen=True)
class Link:
    line: int
    value: str
    kind: str
    related: bool = False
    width: int | None = None


class _Page(Preview):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[Link] = []
        self.canonicals: list[str] = []
        self.open_graph: dict[str, str] = {}
        self.regions: list[tuple[str, bool, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        super().handle_starttag(tag, attrs)
        values = {key: value or "" for key, value in attrs}
        classes = set(values.get("class", "").split())
        if tag in {"section", "nav", "aside", "div"}:
            mark = bool(classes & {"related", "related-stories", "post-navigation", "adjacent"}) or "data-related" in values
            self.regions.append((tag, mark, "asset" in classes))
        if tag == "a" and values.get("href"):
            download = "download" in values or "btn" in classes and any(asset for _, _, asset in self.regions)
            self.references.append(Link(self.getpos()[0], values["href"], "download" if download else "link",
                                        any(mark for _, mark, _ in self.regions)))
        if tag == "link" and values.get("rel") == "canonical":
            self.canonicals.append(values.get("href", ""))
        if tag == "meta" and values.get("property", "").startswith("og:"):
            self.open_graph[values["property"]] = values.get("content", "")
        for key in ("src", "poster", "srcset"):
            if tag not in {"img", "source", "video", "audio", "script", "iframe"} or not values.get(key):
                continue
            candidates = ([item.strip().split() for item in values[key].split(",") if item.strip()]
                          if key == "srcset" else [[values[key]]])
            for value, *descriptor in candidates:
                width = int(descriptor[0][:-1]) if len(descriptor) == 1 and re.fullmatch(r"[1-9][0-9]{0,5}w", descriptor[0]) else None
                self.references.append(Link(self.getpos()[0], value, "artwork" if tag == "img" or key == "poster" else "media", width=width))
        if tag == "img" and values.get("src") and (not values.get("width", "").isdigit() or not values.get("height", "").isdigit()
                                                    or "0" in {values.get("width"), values.get("height")}):
            self.findings.append("missing_image_dimensions")

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.regions) - 1, -1, -1):
            if self.regions[index][0] == tag:
                del self.regions[index:]
                break


def _inventory(root: Path) -> frozenset[str]:
    resolved = root.resolve(strict=True)
    if root.is_symlink() or not resolved.is_dir():
        raise ValueError("preview_directory_required")
    found = set()
    for path in resolved.walk(follow_symlinks=False):
        directory, dirs, names = path
        if any((directory / name).is_symlink() for name in (*dirs, *names)):
            raise ValueError("preview_symlink_not_allowed")
        for name in names:
            item = directory / name
            kind = item.lstat()
            if not stat.S_ISREG(kind.st_mode) or kind.st_nlink != 1:
                raise ValueError("nonregular_preview_file")
            key = safe_path(str(item.relative_to(resolved)))
            if any(part in {"_drafts", ".git", "private", "attached_assets"} or part.startswith(".env") for part in key.split("/")):
                raise ValueError("private_preview_entry")
            found.add(key)
            if len(found) > 25_000:
                raise ValueError("preview_inventory_limit")
    return frozenset(found)


def _read(root: Path, item: str) -> str:
    with (root / item).open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("preview_text_limit")
    return raw.decode("utf-8")


def _target(files: frozenset[str], route: str) -> str | None:
    name = route.strip("/")
    choices = (name, f"{name}/index.html", f"{name}.html") if name else ("index.html",)
    return next((candidate for candidate in choices if candidate in files), None)


def _webp_width(path: Path) -> int:
    with path.open("rb") as stream:
        header = stream.read(30)
    if len(header) < 30 or header[:4] != b"RIFF" or header[8:12] != b"WEBP":
        return 0
    match header[12:16]:
        case b"VP8X":
            return 1 + int.from_bytes(header[24:27], "little")
        case b"VP8L" if header[20] == 0x2F:
            return 1 + (int.from_bytes(header[21:23], "little") & 0x3FFF)
        case b"VP8 " if header[23:26] == b"\x9d\x01\x2a":
            return int.from_bytes(header[26:28], "little") & 0x3FFF
    return 0


def _url(value: str, route: str, origin: str) -> tuple[str | None, str]:
    if not value or "\\" in value or any(ord(char) < 32 for char in value):
        raise ValueError("invalid_preview_url")
    parsed = urlsplit(urljoin(origin + route, value))
    if parsed.scheme in {"mailto", "tel"}:
        return None, ""
    if parsed.scheme not in {"http", "https"} or parsed.username is not None or parsed.password is not None:
        raise ValueError("unsafe_preview_url")
    if f"{parsed.scheme}://{parsed.netloc}" != origin:
        return None, ""
    return route_path(unquote(parsed.path or "/")), unquote(parsed.fragment)


def validate(root: Path, manifest: Manifest, graph: Graph | None = None) -> PreviewReport:
    if graph is not None and graph.sha != manifest.sha:
        raise ValueError("preview_graph_sha_mismatch")
    files = _inventory(root)
    findings: list[Finding] = []
    if graph:
        findings.extend(graph.findings)
    pages: dict[str, _Page] = {}
    specs = {row.route.rstrip("/") or "/": row for row in manifest.pages}
    graph_metadata = {row.path: dict(row.metadata) for row in graph.files} if graph is not None else {}
    generated_sources = ({edge.source.removeprefix("route:").rstrip("/") or "/": edge.target
                          for edge in graph.edges if edge.kind == "generated_from"} if graph else {})

    def report(source: str, code: str, action: str, *, line: int = 1, severity: str = "error") -> None:
        findings.append(Finding(source, line, severity, code, action))

    checked_outputs = set()
    for spec in manifest.pages:
        file = _target(files, spec.route)
        if file:
            checked_outputs.add(file)
        route = spec.route.rstrip("/") or "/"
        metadata = graph_metadata.get(spec.source, {})
        try:
            pinned_date = day(metadata["date"]) if "date" in metadata else None
        except ValueError:
            pinned_date = None  # The source scan already reported invalid metadata.
        if pinned_date and spec.post_date and pinned_date.isoformat() != spec.post_date:
            report(spec.source, "preview_post_date_mismatch", "Use the post date from the pinned source.")
        exclude = (spec.excluded or metadata.get("published") == "false" or metadata.get("draft") == "true"
                   or bool(pinned_date and pinned_date > manifest.checked_on)
                   or bool(spec.post_date and date.fromisoformat(spec.post_date) > manifest.checked_on))
        if exclude:
            if file:
                report(spec.source, "draft_or_future_page", "Exclude this page from the preview.")
            continue
        if graph and (spec.source not in graph_metadata or generated_sources.get(route, spec.source) != spec.source):
            report(spec.source, "preview_source_unpinned", "Trace this page to a source at the selected commit.")
        if spec.author and spec.author not in manifest.authors:
            report(spec.source, "orphan_author", "Match an author record at the selected commit.")
        if spec.technical_review_until and date.fromisoformat(spec.technical_review_until) < manifest.checked_on:
            report(spec.source, "outdated_technical_reference", "Recheck the documented version and source.", severity="warning")
        if file is None:
            report(spec.source, "missing_generated_page", "Check the output route and build eligibility.")
            continue
        parser = _Page()
        parser.feed(_read(root, file))
        parser.close()
        pages[route] = parser
        for code in parser.report():
            report(spec.source, code, "Inspect the generated heading, anchor or image markup.")
        canon = manifest.origin + spec.route
        if parser.canonicals != [canon]:
            report(spec.source, "canonical_mismatch", "Supply one exact canonical URL for this generated route.")
        for field in ("og:title", "og:description"):
            if not parser.open_graph.get(field):
                report(spec.source, "missing_open_graph", f"Supply a nonempty {field}.")
        if parser.open_graph.get("og:image"):
            parser.references.append(Link(1, parser.open_graph["og:image"], "artwork"))
        if any(link.kind in {"artwork", "media", "download"} for link in parser.references):
            if spec.media_rights == "denied" or (spec.media_review_until and date.fromisoformat(spec.media_review_until) < manifest.checked_on):
                report(spec.source, "media_review_unusable", "Remove the media from this draft or obtain current human review.")
            elif spec.media_rights == "unknown":
                report(spec.source, "media_review_missing", "Ask a human to verify applicable media rights.", severity="note")
    for file in sorted(files - checked_outputs):
        if file.endswith(".html"):
            report(file, "unmanifested_preview_page", "Record the preview source and its publication eligibility.", severity="warning")
    for route, page in pages.items():
        spec = specs[route]
        related = set()
        for link in page.references:
            try:
                remote, anchor = _url(link.value, spec.route, manifest.origin)
            except ValueError:
                report(spec.source, "invalid_link_target", "Use a safe local route or a reviewed external link.", line=link.line)
                continue
            if remote is None:
                if link.value in manifest.inaccessible_urls:
                    report(spec.source, "external_media_inaccessible", "Review the recorded access failure and provide a fallback.", line=link.line)
                elif link.kind in {"artwork", "media", "download"}:
                    report(spec.source, "external_target_unverified", "Verify access separately. The preview made no request.",
                           line=link.line, severity="note")
                continue
            canonical = remote.rstrip("/") or "/"
            if link.related:
                if canonical == route or canonical in related:
                    report(spec.source, "duplicate_related_story", "Select distinct, non-self story destinations.", line=link.line)
                related.add(canonical)
            output = _target(files, remote)
            if output is None:
                severity_code = {"artwork": "missing_artwork", "media": "inaccessible_media", "download": "inaccessible_media"}
                report(spec.source, severity_code.get(link.kind, "broken_internal_link"),
                       "Point to an existing generated route or asset.", line=link.line)
            elif link.width is not None and output.endswith(".webp") and _webp_width(root / output) != link.width:
                report(spec.source, "webp_width_mismatch", "Match the width descriptor to the generated WebP header.", line=link.line)
            elif anchor and output.endswith(".html"):
                target_page = pages.get(canonical)
                if target_page is None:
                    target_page = _Page()
                    target_page.feed(_read(root, output))
                    pages_for_anchor = target_page.ids
                else:
                    pages_for_anchor = target_page.ids
                if anchor not in pages_for_anchor:
                    report(spec.source, "broken_internal_anchor", "Match a generated anchor ID.", line=link.line)
    _validate_indexes(root, files, manifest, specs, findings)
    return PreviewReport(manifest.sha, manifest.synthetic, len(pages), tuple(sorted(set(findings))))


def _validate_indexes(root: Path, files: frozenset[str], manifest: Manifest, specs: dict[str, PageSpec], findings: list[Finding]) -> None:
    required = ("stories.json", "search.json", "feed.xml", "sitemap.xml")
    for file in required:
        if file not in files:
            findings.append(Finding(file, 1, "warning", "missing_generated_index", "Compare the build outputs separately."))
            continue
        text = _read(root, file)
        date_rows = []
        try:
            if file.endswith(".json"):
                rows = json.loads(text, object_pairs_hook=_unique)
                key = "u" if file == "stories.json" else "url"
                if type(rows) is not list:
                    raise ValueError
                routes = [item[key] for item in rows]
            else:
                if not inspect_xml(text):
                    raise ValueError
                xml = ElementTree.fromstring(text)
                if file == "feed.xml":
                    if xml.tag != "rss" or xml.find("channel") is None:
                        raise ValueError
                    rows = xml.findall("./channel/item")
                    routes = [item.findtext("link", "") for item in rows]
                    date_rows = [parsedate_to_datetime(item.findtext("pubDate", "")).date() for item in rows]
                else:
                    if xml.tag.split("}")[-1] != "urlset":
                        raise ValueError
                    routes = [node.text or "" for node in xml.findall(".//{*}loc")]
            canonical = set()
            for index, value in enumerate(routes):
                route, _ = _url(value, "/", manifest.origin)
                if route is None or _target(files, route) is None:
                    raise ValueError
                key = route.rstrip("/") or "/"
                spec = specs.get(key)
                if key in canonical or spec and (spec.excluded or
                                                bool(spec.post_date and date.fromisoformat(spec.post_date) > manifest.checked_on)):
                    raise ValueError
                canonical.add(key)
                if date_rows and spec and spec.post_date and date_rows[index] != date.fromisoformat(spec.post_date):
                    findings.append(Finding(file, 1, "error", "rss_post_date_mismatch", "Compare RSS to post.date and preserve written dates separately."))
            if date_rows != sorted(date_rows, reverse=True):
                findings.append(Finding(file, 1, "warning", "rss_post_date_order", "Review chronological order by RSS publication date."))
        except (ValueError, KeyError, TypeError, AttributeError):
            findings.append(Finding(file, 1, "error", "invalid_generated_index",
                                    "Check the format, canonical targets, duplicates and publication eligibility."))


def html_diff(before: PreviewReport, after: PreviewReport) -> str:
    old, new = set(before.findings), set(after.findings)
    rows = []
    for label, selection in (("New findings", new - old), ("Cleared findings", old - new)):
        items = "".join(f"<li>{escape(item.path)} · {item.line} · {escape(item.code)} · {escape(item.action)}</li>"
                        for item in sorted(selection))
        rows.append(f"<h2>{label}</h2><ul>{items}</ul>")
    return ("<!doctype html><meta charset=utf-8><title>Local preview comparison</title><h1>Local preview comparison</h1>"
            f"<p>Before {escape(before.sha)} · After {escape(after.sha)}</p>" + "".join(rows))
