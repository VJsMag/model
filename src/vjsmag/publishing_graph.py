"""Static dependency evidence for one exact Git commit of a Jekyll repository."""

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit

from .repository import _git

PIN = "6f548763c38478a1189e5ce993ff7997900df3d8"
_TEXT = {".md", ".markdown", ".html", ".liquid", ".css", ".scss", ".sass", ".js", ".json", ".xml", ".yml", ".yaml"}
_SPECIAL = {"Gemfile", "Gemfile.lock", ".replit", "CNAME"}
_ROOTS = {"_posts", "_pages", "_authors", "_layouts", "_includes", "_data", "_sass", "assets", "css", "js"}
_IGNORED = {"_site", "vendor", "attached_assets", "node_modules", ".git", "_drafts"}
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_LIQUID = re.compile(r"{%[-\s]*(include_relative|include)[ \t]+([^\s%]+)")
_STATIC = re.compile(r"['\"](/[^'\"\s{}]*)['\"]")
_DYNAMIC_URL = re.compile(r"""(?:href|src|data-index)=["']{{\s*(?!['"])([\w][\w.]*)""")
_DATA = re.compile(r"\bsite\.data\.([\w-]+)")
_HOOK = re.compile(r"\b(?:data-[a-z][a-z-]+|wordMatcher|querySelector(?:All)?)\b")
_ASSET_READ = re.compile(r"\b(?:page\.asset|as\.(?:poster|file|download_label))\b")
_CSS = re.compile(r"^\s*([.#][\w-]+[^{}]{0,80})\s*{")
_ASSET_KEY = re.compile(r"^\s*(image|poster|file):\s*(.*?)\s*$")
_IMPORT = re.compile(r"@(import|use|forward)\s+['\"]([^'\"]+)['\"]")


def commit_sha(value: str) -> str:
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("pinned_commit_sha_required")
    return value


def safe_path(raw: str) -> str:
    path = PurePosixPath(raw)
    if (not raw or len(raw) > 1024 or path.is_absolute() or "\\" in raw or ":" in raw
            or any(part in {"", ".", ".."} for part in raw.split("/")) or any(ord(char) < 32 for char in raw)):
        raise ValueError("unsafe_publishing_path")
    return raw


def route_path(raw: str) -> str:
    if raw == "/":
        return "/"
    if not raw.startswith("/") or raw.startswith("//"):
        raise ValueError("absolute_local_route_required")
    safe_path(raw[1:].rstrip("/"))
    if re.search(r"[?#%]", raw):
        raise ValueError("unsafe_publishing_route")
    return raw


@dataclass(frozen=True, order=True)
class Reference:
    line: int
    kind: str
    value: str


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    severity: str
    code: str
    action: str


@dataclass(frozen=True)
class File:
    path: str
    oid: str
    metadata: tuple[tuple[str, str], ...] = ()
    refs: tuple[Reference, ...] = ()
    issues: tuple[Finding, ...] = ()


@dataclass(frozen=True, order=True)
class Edge:
    source: str
    target: str
    kind: str
    line: int


@dataclass(frozen=True)
class Graph:
    repository: str
    sha: str
    files: tuple[File, ...]
    edges: tuple[Edge, ...]
    findings: tuple[Finding, ...]
    reused_blobs: int = 0

    def trace(self, path: str, *, reverse: bool = False) -> tuple[Edge, ...]:
        """Trace transitive dependencies or reverse impact without repeating nodes."""
        adjacency: dict[str, list[Edge]] = defaultdict(list)
        for edge in self.edges:
            adjacency[edge.target if reverse else edge.source].append(edge)
        pending = deque([path])
        nodes = {path}
        result: set[Edge] = set()
        while pending:
            for edge in adjacency.get(pending.popleft(), ()):
                result.add(edge)
                node = edge.source if reverse else edge.target
                if node not in nodes:
                    nodes.add(node)
                    pending.append(node)
        return tuple(sorted(result))


def day(value: str) -> date:
    if not _DAY.match(value):
        raise ValueError("iso_date_required")
    return date.fromisoformat(value[:10])


def _front(path: str, lines: list[str]) -> tuple[dict[str, tuple[int, str]], list[Finding]]:
    meta: dict[str, tuple[int, str]] = {}
    issues = []
    post = path.startswith("_posts/")
    if not lines or lines[0].strip() != "---":
        if post:
            issues.append(Finding(path, 1, "error", "missing_front_matter", "Add a bounded front matter block."))
        return meta, issues
    end = next((i for i in range(1, min(len(lines), 300)) if lines[i].strip() == "---"), None)
    if end is None:
        return meta, [Finding(path, 1, "error", "unterminated_front_matter", "Close the front matter block.")]
    for idx, line in enumerate(lines[1:end], 2):
        pair = re.fullmatch(r"([A-Za-z_][\w-]*):\s*(.*)", line)
        if pair is None:
            if line and not line.startswith((" ", "-", "#")):
                issues.append(Finding(path, idx, "error", "malformed_metadata", "Use a top-level key followed by a colon."))
            continue
        key, value = pair[1], pair[2].strip()
        if key in meta or value.startswith(('"', "'")) and (len(value) < 2 or value[-1] != value[0]):
            issues.append(Finding(path, idx, "error", "malformed_metadata", "Fix duplicate keys or delimiters."))
        meta[key] = idx, value.strip("'\"")
    if post:
        for key in ("title", "author", "date"):
            if not meta.get(key, (0, ""))[1]:
                issues.append(Finding(path, 1, "error", f"missing_{key}", f"Supply the post {key}."))
    for key in ("date", "retrospective_written"):
        if key in meta:
            number, value = meta[key]
            try:
                day(value)
            except ValueError:
                issues.append(Finding(path, number, "error", "invalid_metadata_date", f"Use a real ISO date for {key}."))
    return meta, issues


def _static_ref(value: str) -> str | None:
    try:
        split = urlsplit(value)
        if split.netloc or split.scheme:
            return None
        return route_path(split.path or "/")
    except ValueError:
        return None


def _refs(path: str, lines: list[str]) -> list[Reference]:
    records = []
    for line, text in enumerate(lines, 1):
        for kind, value in _LIQUID.findall(text):
            records.append(Reference(line, kind, value.strip("'\"")))
        for value in _DATA.findall(text):
            records.append(Reference(line, "data", value))
        if "site.posts" in text:
            records.append(Reference(line, "collection", "posts"))
        for raw in _STATIC.findall(text):
            if (value := _static_ref(raw)) is not None:
                records.append(Reference(line, "url", value))
        for value in _DYNAMIC_URL.findall(text):
            records.append(Reference(line, "dynamic_url", value))
        if path.endswith((".scss", ".css", ".sass")):
            records.extend(Reference(line, "sass", value) for _, value in _IMPORT.findall(text))
            if selector := _CSS.search(text):
                records.append(Reference(line, "selector", selector[1].strip()))
        if path.endswith((".html", ".js", ".liquid")):
            records.extend(Reference(line, "dom_hook", value) for value in _HOOK.findall(text))
        if path.endswith((".html", ".liquid")):
            records.extend(Reference(line, "asset_binding", value) for value in _ASSET_READ.findall(text))
        if path.startswith("_posts/") and (asset := _ASSET_KEY.match(text)):
            value = asset[2].strip("'\"")
            if value.startswith("https://"):
                parsed = urlsplit(value)
                if parsed.hostname:
                    records.append(Reference(line, "external_asset_host", parsed.hostname))
            elif (target := _static_ref(value)) is not None and value.startswith("/"):
                records.append(Reference(line, f"metadata_{asset[1]}", target))
        if path == "Gemfile.lock" and (match := re.search(r"jekyll \(([\d.]+)\)", text)):
            records.append(Reference(line, "jekyll_version", match[1]))
        if path == "Gemfile.lock" and (text.strip() == "x86_64-linux" or line > 1 and lines[line - 2] == "BUNDLED WITH"):
            records.append(Reference(line, "lock_environment", text.strip()))
        if path == ".replit" and re.match(r"(?:args|build|deploymentTarget|publicDir) = ", text):
            records.append(Reference(line, "local_build" if text.startswith("args") else "deployment_configuration", text.split(" = ", 1)[0]))
    return records


def _analyze(path: str, oid: str, raw: bytes) -> File:
    lines = raw.decode("utf-8").splitlines()
    meta, issues = _front(path, lines)
    refs = _refs(path, lines)
    if lines and lines[0].strip() == "---":
        refs.append(Reference(1, "front_matter", "present"))
    for name in ("layout", "permalink", "author"):
        if name in meta:
            line, value = meta[name]
            refs.append(Reference(line, name, value))
    kept = {"title", "author", "date", "layout", "permalink", "published", "draft", "retrospective_written"}
    return File(path, oid, tuple(sorted((key, value) for key, (_, value) in meta.items() if key in kept)),
                tuple(sorted(set(refs))), tuple(issues))


def _selected(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return (len(parts) == 1 and (path in _SPECIAL or PurePosixPath(path).suffix.lower() in _TEXT)
            or (parts[0] in _ROOTS or parts[:2] == (".github", "workflows"))
            and PurePosixPath(path).suffix.lower() in _TEXT)


def _output(file: File, routes: dict[str, str]) -> str | None:
    path = file.path
    parsed = PurePosixPath(path)
    meta = dict(file.metadata)
    if path.startswith(("_includes/", "_layouts/", "_sass/", "_data/", ".github/")) or path in _SPECIAL | {"_config.yml", "README.md"}:
        return None
    if meta.get("permalink"):
        try:
            return route_path(meta["permalink"])
        except ValueError:
            return None
    if path.startswith("_posts/"):
        values = parsed.stem.split("-", 3)
        if len(values) != 4 or ":slug" not in routes.get("posts", ""):
            return None
        return routes["posts"].replace(":slug", values[-1])
    if path.startswith(("_pages/", "_authors/")):
        return None  # The configured collection route can depend on author metadata or defaults.
    if parsed.name == "index.html":
        return "/" + ("" if parsed.parent == PurePosixPath(".") else f"{parsed.parent}/")
    return "/" + (str(parsed.with_suffix(".css")) if parsed.suffix == ".scss" and any(ref.kind == "front_matter" for ref in file.refs) else path)


def _graph(repository: str, sha: str, files: tuple[File, ...], issues: list[Finding], reused: int) -> Graph:
    by_path = {row.path: row for row in files}
    outputs: dict[str, str] = {}
    config_routes: dict[str, str] = {}
    config = by_path.get("_config.yml")
    if config:
        for ref in config.refs:
            if ref.kind == "posts_route":
                config_routes["posts"] = ref.value
    edges = set()
    for file in files:
        if (output := _output(file, config_routes)) is not None:
            name = output.rstrip("/") or "/"
            if name in outputs and outputs[name] != file.path:
                issues.append(Finding(file.path, 1, "error", "duplicate_generated_route", "Assign an unambiguous canonical route."))
            outputs[name] = file.path
            edges.add(Edge("route:" + output, file.path, "generated_from", 1))
    hooks = defaultdict(set)
    for file in files:
        if file.path.endswith(".html"):
            for ref in file.refs:
                if ref.kind == "dom_hook" and ref.value.startswith("data-"):
                    hooks[ref.value].add(file.path)
    generated = set(outputs.values())
    for file in files:
        path = file.path
        if "_config.yml" in by_path and not path.startswith(("_includes/", "_layouts/", "_sass/", "_data/")) and path != "_config.yml":
            if path in generated:
                edges.add(Edge(path, "_config.yml", "site_configuration", 1))
        for ref in file.refs:
            value = ref.value
            candidates: list[str] = []
            if ref.kind == "include":
                candidates = [f"_includes/{value}"]
            elif ref.kind == "include_relative":
                candidates = [str(PurePosixPath(path).parent / value)]
            elif ref.kind == "layout" and value and value != "null":
                candidates = [f"_layouts/{value}{suffix}" for suffix in (".html", ".liquid", ".md")]
            elif ref.kind == "data":
                candidates = [f"_data/{value}{suffix}" for suffix in (".yml", ".yaml", ".json", ".csv")]
            elif ref.kind == "sass" and not value.startswith(("http", "sass:")):
                item = PurePosixPath(value)
                candidates = [str(PurePosixPath("_sass") / item.with_suffix(".scss")),
                              str(PurePosixPath("_sass") / item.parent / f"_{item.stem}.scss")] if item.name else []
            elif ref.kind == "dom_hook" and path.endswith(".js") and value != "data-index":
                for owner in sorted(hooks[value]) if value in {"data-story-list", "data-search", "data-search-toggle"} else ():
                    edges.add(Edge(path, owner, "reads_shared_dom_hook", ref.line))
            elif ref.kind == "collection":
                edges.add(Edge(path, "collection:posts", ref.kind, ref.line))
                continue
            elif ref.kind == "dynamic_url":
                issues.append(Finding(path, ref.line, "note", "dynamic_reference", "Resolve this URL in the generated preview."))
            elif ref.kind == "url" or ref.kind.startswith("metadata_"):
                target = outputs.get(value.rstrip("/") or "/", value.lstrip("/"))
                if target in by_path and target != path:
                    edges.add(Edge(path, target, ref.kind, ref.line))
                elif ref.kind.startswith("metadata_"):
                    issues.append(Finding(path, ref.line, "error", "missing_artwork_or_asset", "Restore the pinned asset or correct its route."))
            if candidates:
                existing = sorted(set(candidates) & by_path.keys())
                if len(existing) == 1:
                    edges.add(Edge(path, existing[0], ref.kind, ref.line))
                else:
                    issues.append(Finding(path, ref.line, "warning", "unresolved_" + ref.kind,
                                          "Check the literal path or resolve the dynamic reference in a build."))
        if path.startswith("_posts/"):
            edges.add(Edge("collection:posts", path, "collection_member", 1))
        issues.extend(file.issues)
    return Graph(repository, sha, files, tuple(sorted(edges)), tuple(sorted(set(issues))), reused)


def scan(root: Path, sha: str, *, repository: str = "VJsMag/website", previous: Graph | None = None) -> Graph:
    """Read Git objects only. Reuse unchanged parsed blobs and rebuild the exact route edges."""
    commit_sha(sha)
    if _git(root, ["rev-parse", "--verify", sha + "^{commit}"], 64).decode().strip() != sha:
        raise ValueError("pinned_commit_sha_required")
    cached = {(item.path, item.oid): item for item in previous.files} if previous and previous.repository == repository else {}
    records = _git(root, ["ls-tree", "-r", "-z", sha], 4_000_000).split(b"\0")
    issues: list[Finding] = []
    files = []
    reused = total = 0
    for row in records:
        if not row:
            continue
        meta, name = row.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split()
        try:
            path = safe_path(name.decode("utf-8"))
        except ValueError:
            issues.append(Finding("(tree)", 1, "warning", "unrepresentable_git_path", "Review tracked paths separately."))
            continue
        parts = PurePosixPath(path).parts
        if any(part in _IGNORED or part.startswith((".env", ".secret")) or part.casefold() in {
            "credentials.yml", "credentials.json", "secrets.yml", "secrets.yaml", "secrets.json"
        } for part in parts):
            continue
        if mode not in {"100644", "100755"} or kind != "blob":
            issues.append(Finding(path, 1, "warning", "nonregular_git_entry", "Inspect this entry without following it."))
            continue
        if not _selected(path):
            files.append(File(path, oid))
            continue
        size = int(_git(root, ["cat-file", "-s", oid], 32))
        if size > 400_000 or total + size > 20_000_000:
            issues.append(Finding(path, 1, "warning", "source_size_limit", "Inspect this file separately."))
            files.append(File(path, oid))
            continue
        total += size
        if (prior := cached.get((path, oid))) is not None:
            files.append(prior)
            reused += 1
            continue
        raw = _git(root, ["cat-file", "blob", oid], 400_000)
        try:
            if b"\x00" in raw:
                raise ValueError("binary_text")
            parsed = _analyze(path, oid, raw)
            if path == "_config.yml":
                match = next(((i, line.split(":", 1)[1].strip().strip("'\"")) for i, line in enumerate(raw.decode().splitlines(), 1)
                              if re.match(r"\s*permalink:\s*/[^#]*:slug\s*$", line)), None)
                if match is not None and re.fullmatch(r"/[\w/-]*:slug", match[1]):
                    parsed = File(path, oid, parsed.metadata, (*parsed.refs, Reference(match[0], "posts_route", match[1])), parsed.issues)
            files.append(parsed)
        except (UnicodeError, ValueError):
            files.append(File(path, oid, issues=(Finding(path, 1, "warning", "source_text_unavailable", "Inspect source encoding."),)))
    return _graph(repository, sha, tuple(sorted(files, key=lambda item: item.path)), issues, reused)


def changed_paths(before: Graph, after: Graph) -> tuple[tuple[str, str], ...]:
    if before.repository != after.repository:
        raise ValueError("publishing_repository_mismatch")
    old, new = ({row.path: row.oid for row in graph.files} for graph in (before, after))
    removed, added = old.keys() - new.keys(), new.keys() - old.keys()
    result: list[tuple[str, str]] = []
    for source in sorted(removed):
        matches = [target for target in added if new[target] == old[source]]
        if len(matches) == 1 and sum(old[key] == old[source] for key in removed) == 1:
            result.append(("renamed", source + " -> " + matches[0]))
            added.remove(matches[0])
        else:
            result.append(("removed", source))
    result.extend(("added", target) for target in sorted(added))
    result.extend(("modified", path) for path in sorted(old.keys() & new.keys()) if old[path] != new[path])
    return tuple(result)
