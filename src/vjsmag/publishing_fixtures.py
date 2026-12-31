"""Generate disposable fictional preview pages without executing a site repository."""

from dataclasses import asdict
from datetime import date
from html import escape
import json
from pathlib import Path

from .publishing_graph import PIN
from .publishing_preview import Manifest, PageSpec

ORIGIN = "https://preview.example.invalid"
NDI = "/latest/ndi-handoff/"
MUTEK = "/latest/mutek-chronology/"
SLATE = "/downloads/slate.txt"
UNAVAILABLE = "https://media.example.invalid/fixture"
ART = "/images/fixture.svg"
CSS = """*{box-sizing:border-box}body{max-width:64rem;margin:auto;padding:1rem;font:1rem/1.5 system-ui;color:#172222;background:#faf9f2}
a{color:#075b62}a:focus-visible,button:focus-visible{outline:3px solid #841853;outline-offset:3px}
a{display:inline-block;padding:.35rem 0} header,nav{display:flex;flex-wrap:wrap;gap:.8rem}h1{line-height:1.15}
img{max-width:100%;height:auto}section{margin-block:1.5rem}dt{font-weight:bold}dd{margin:0 0 .6rem}
@media(prefers-reduced-motion:no-preference){html{scroll-behavior:smooth}}
"""


def _page(route: str, title: str, content: str, *, damaged: bool = False) -> str:
    canonical = ORIGIN + route
    summary = "" if damaged else '<meta property="og:description" content="Fictional local preview">'
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><link rel="canonical" href="{canonical}"><meta property="og:title" content="{escape(title)}">{summary}
<style>{CSS}</style><script>document.documentElement.dataset.fixtureScript="executed"</script></head>
<body><a id="skip" href="#main">Skip to content</a><header><a href="/">VJs Mag</a><a href="/latest/?type=event">Events</a>
<a href="/write/">Write</a><a href="/feed.xml">RSS</a></header><main id="main" tabindex="-1"><h1>{escape(title)}</h1>{content}</main></body></html>"""
    return body


def create_fixture(destination: Path, *, bad: bool = False) -> Path:
    destination.mkdir(parents=False, exist_ok=False)
    site = destination / "site"
    site.mkdir()
    specs = (
        PageSpec("/", "index.html"),
        PageSpec(NDI, "_posts/2026-12-05-fixture-ndi.md", "desk", "2026-12-05",
                 technical_review_until="2026-12-01" if bad else "2027-01-30", media_rights="synthetic",
                 media_review_until="2026-12-01" if bad else None),
        PageSpec("/latest/", "latest/index.html"),
        PageSpec(MUTEK, "_posts/2024-08-25-fixture-mutek.md", "unknown" if bad else "desk", "2024-08-25", "2026-12-05"),
        PageSpec("/write/", "_pages/write.html"),
        PageSpec("/documentation/", "_pages/documentation.md"),
    )
    manifest = Manifest(PIN, ORIGIN, date(2026, 12, 31), ("desk",), specs, (UNAVAILABLE,) if bad else (), True)
    manifest_path = destination / "manifest.json"
    manifest_path.write_text(json.dumps({**asdict(manifest), "checked_on": manifest.checked_on.isoformat()}, ensure_ascii=False))
    home = f'<p>Rehearsal · Prepare a guest input and confirm the receiver.</p><a id="lead" href="{NDI}">NDI guest handoff</a>'
    illustration = '<img src="/images/missing.svg">' if bad else f'<img src="{ART}" width="240" height="100" alt="Fictional two-box signal diagram">'
    extra = f'<video src="{UNAVAILABLE}"></video><nav data-related><a href="{MUTEK}">Read the review</a><a href="{MUTEK}">Same review</a></nav>' if bad else ""
    ndi = f"""<p>Verify the signal with a consistent frame before switching sources.</p>{illustration}
<p><a id="jump" href="#{'absent' if bad else 'slate'}">Jump to the line-check slate</a></p>
<section><h2 id="slate" tabindex="-1">Line-check slate</h2>
<p>An ordinary download link opens the local fixture. The production design uses an external VJs TV destination.</p>
<a id="download" href="{SLATE}" download>Download the line-check slate</a></section>{extra}"""
    events = f'<p>Events · Archival field notes</p><a id="filter" href="/latest/?type=event">Events filter</a> <a id="event" href="{MUTEK}">MUTEK Montréal 2024</a>'
    mutek = """<dl><dt>Event dates</dt><dd id="event-date">20–25 August 2024</dd>
<dt>Written</dt><dd id="written-date"><time datetime="2026-12-05">5 December 2026</time></dd></dl>
<a id="written-jump" href="#written">Read the retrospective note</a>
<section><h2 id="written" tabindex="-1">Written after the event</h2><p>The date of writing is separate from the event.</p></section>
<a href="/latest/?type=event">Return to Events</a>"""
    content = (("VJs Mag fixture cover", home), ("NDI guest handoff", ndi), ("Events", events),
               ("MUTEK Montréal 2024", mutek), ("Write", '<a id="reference" href="/documentation/">Publishing reference</a>'),
               ("Publishing reference", "<p>Use a local draft and request editorial review.</p>"))
    for spec, (title, body) in zip(specs, content, strict=True):
        folder = site / spec.route.strip("/")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "index.html").write_text(_page(spec.route, title, body, damaged=bad and spec.route == NDI), encoding="utf-8")
    (site / "images").mkdir()
    (site / ART.lstrip("/")).write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="100"><rect width="240" height="100" fill="#cadeda"/>'
        '<rect x="15" y="30" width="60" height="40" fill="#134650"/><rect x="165" y="30" width="60" height="40" fill="#134650"/>'
        '<path d="M75 50h90" stroke="#134650" stroke-width="3"/></svg>')
    (site / "downloads").mkdir()
    if not bad:
        (site / SLATE.lstrip("/")).write_text("VJs Mag fictional slate — source B, frame 217.\n")
    for filename, key in (("stories.json", "u"), ("search.json", "url")):
        routes = [NDI, MUTEK, NDI] if bad else [NDI, MUTEK]
        (site / filename).write_text(json.dumps([{key: route, "title": "Synthetic story"} for route in routes]))
    (site / "sitemap.xml").write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
        f"<url><loc>{ORIGIN}{row.route}</loc></url>" for row in specs) + "</urlset>")
    rss = "<rss version='2.0'><channel>" + "".join(
        f"<item><title>Fixture</title><link>{ORIGIN}{route}</link><pubDate>{day}</pubDate></item>" for route, day in (
            (NDI, "Sat, 05 Dec 2026 10:00:00 +0000"), (MUTEK, "Sun, 25 Aug 2024 12:00:00 +0000"),
        )
    ) + "</channel></rss>"
    (site / "feed.xml").write_text("<rss><broken>" if bad else rss)
    return manifest_path
