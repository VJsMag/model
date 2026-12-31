import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import subprocess

import pytest

from vjsmag.publishing import main
from vjsmag.publishing_fixtures import NDI, create_fixture
from vjsmag.publishing_graph import Finding, changed_paths, scan
from vjsmag.publishing_preview import html_diff, load_manifest, validate
from vjsmag.repair_history import Outcome, Repair, RepairHistory, RepairKind, decode

BASE = "a" * 40
CHANGED = "b" * 40
NEXT = "c" * 40
POST = "_posts/2024-01-02-fixture.md"
LAYOUT = "_layouts/post.html"
ASSET = "_includes/media.html"
STORIES = "_includes/stories.html"
POSTER = "media/test.webp"
PROOF = f"https://github.com/VJsMag/model/commit/{CHANGED}"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True, stderr=subprocess.PIPE).strip()


def put(root: Path, name: str, data: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def commit(root: Path) -> str:
    git(root, "add", "-A")
    git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Synthetic change")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def website(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init", "-q")
    put(repo, "_config.yml", "defaults:\n  - values:\n    permalink: /latest/:slug\n")
    put(repo, POST, f"---\nlayout: post\ntitle: Fiction\nauthor: desk\ndate: 2024-01-02\nasset:\n  poster: /{POSTER}\n---\n"
                    "{% include media.html mode='inline' %}")
    put(repo, LAYOUT, "{% include media.html mode='side' %}\n{% include stories.html %}")
    put(repo, ASSET, '{% assign as = page.asset %}\n<img src="{{ as.poster }}">')
    put(repo, STORIES, '<div data-story-list data-index="{{ \'/stories.json\' | relative_url }}"></div>')
    put(repo, "stories.json", "{{ site.posts }}")
    put(repo, "js/vjs.js", "const wordMatcher = () => document.querySelectorAll('[data-story-list]');")
    put(repo, "assets/css/magazine.scss", "---\n---\n@import 'editorial';")
    put(repo, "_sass/_editorial.scss", ".story {\n  display:block;\n}")
    put(repo, POSTER, "synthetic asset; index metadata only")
    for excluded in ("_site/repeated.html", "vendor/package.js", "attached_assets/notes.md", ".env", "assets/secrets.yml"):
        put(repo, excluded, "synthetic excluded")
    (repo / "_includes/escape.html").symlink_to(tmp_path / "outside.html")
    return repo, commit(repo)


def test_pinned_paths_and_dependencies(website: tuple[Path, str]) -> None:
    repo, sha = website
    graph = scan(repo, sha)
    links = {(row.source, row.target, row.kind) for row in graph.edges}
    assert ("js/vjs.js", STORIES, "reads_shared_dom_hook") in links
    assert (STORIES, "stories.json", "url") in links
    assert (POST, POSTER, "metadata_poster") in links
    assert (POST, ASSET, "include") in links and (LAYOUT, ASSET, "include") in links
    assert ("route:/latest/fixture", POST, "generated_from") in links
    assert ("route:/assets/css/magazine.css", "assets/css/magazine.scss", "generated_from") in links
    assert ("assets/css/magazine.scss", "_sass/_editorial.scss", "sass") in links
    assert any(edge.source == "route:/latest/fixture" for edge in graph.trace(ASSET, reverse=True))
    files = {file.path: file for file in graph.files}
    assert not files[POSTER].refs
    assert "_site/repeated.html" not in files and "assets/secrets.yml" not in files
    assert "_includes/escape.html" not in files
    assert {"nonregular_git_entry", "dynamic_reference"} <= {finding.code for finding in graph.findings}
    assert {ref.value for ref in files[ASSET].refs if ref.kind == "asset_binding"} == {"page.asset", "as.poster"}
    with pytest.raises(ValueError, match="pinned_commit_sha_required"):
        scan(repo, "HEAD")
    assert scan(repo, sha) == graph


def test_incremental_after_rename_removal_and_changed_include(website: tuple[Path, str]) -> None:
    repo, old = website
    before = scan(repo, old)
    new_post = "_posts/2024-01-02-moved.md"
    (repo / POST).rename(repo / new_post)
    (repo / POSTER).unlink()
    put(repo, ASSET, "{% include unknown.html %}")
    new = commit(repo)
    updated = scan(repo, new, previous=before)
    assert updated.reused_blobs >= 4
    assert replace(updated, reused_blobs=0) == scan(repo, new)
    assert changed_paths(before, updated) == (("renamed", f"{POST} -> {new_post}"), ("removed", POSTER), ("modified", ASSET))
    assert {row.code for row in updated.findings} >= {"missing_artwork_or_asset", "unresolved_include"}
    assert any(row.source == "route:/latest/moved" for row in updated.trace(ASSET, reverse=True))
    assert any(row.source == "route:/latest/fixture" for row in scan(repo, old).trace(ASSET, reverse=True))


def test_malformed_metadata_and_unpinned_preview(website: tuple[Path, str], tmp_path: Path) -> None:
    repo, old = website
    put(repo, POST, "---\ntitle: A\ntitle: B\nlayout: 'unterminated\nwrong key\ndate: 2024-02-31\n---")
    new = commit(repo)
    graph = scan(repo, new)
    errors = {row.code for row in graph.findings if row.path == POST}
    assert {"malformed_metadata", "invalid_metadata_date", "missing_author"} <= errors
    fixture = tmp_path / "clean"
    manifest = load_manifest(create_fixture(fixture))
    with pytest.raises(ValueError, match="preview_graph_sha_mismatch"):
        validate(fixture / "site", replace(manifest, sha=old), graph)
    report = validate(fixture / "site", replace(manifest, sha=new), graph)
    assert any(row.code == "preview_source_unpinned" for row in report.findings)


def test_clean_and_bad_fixture_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good, bad = tmp_path / "good", tmp_path / "bad"
    args = ["validate", str(good / "site"), str(create_fixture(good))]
    assert main(args) == 0
    clean = json.loads(capsys.readouterr().out)
    assert clean["pages_checked"] == 6 and clean["findings"] == []
    manifest = create_fixture(bad, bad=True)
    report = validate(bad / "site", load_manifest(manifest))
    detected = {item.code: item for item in report.findings}
    assert {
        "missing_image_alt", "missing_artwork", "missing_open_graph", "broken_internal_anchor", "inaccessible_media",
        "external_media_inaccessible", "duplicate_related_story", "outdated_technical_reference", "orphan_author",
        "invalid_generated_index", "media_review_unusable",
    } <= detected.keys()
    assert detected["invalid_generated_index"].path in {"stories.json", "search.json", "feed.xml"}
    assert detected["missing_artwork"].path.startswith("_posts/") and detected["missing_artwork"].action
    assert main(["validate", str(bad / "site"), str(manifest)]) == 1
    capsys.readouterr()
    output = tmp_path / "comparison.html"
    assert main(["diff", str(bad), str(good), "--output", str(output)]) == 0
    assert "Cleared findings" in output.read_text() and "orphan_author" in output.read_text()
    assert main(["diff", str(bad), str(good), "--output", str(output)]) == 2


def test_rss_post_date_differs_from_written_and_drafts(tmp_path: Path) -> None:
    fixture = tmp_path / "preview"
    manifest = load_manifest(create_fixture(fixture))
    path = fixture / "site" / "feed.xml"
    path.write_text(path.read_text().replace("Sun, 25 Aug 2024", "Sat, 05 Dec 2026"))
    report = validate(fixture / "site", manifest)
    assert [row.code for row in report.findings] == ["rss_post_date_mismatch"]
    excluded = tuple(replace(row, excluded=True) if row.route == NDI else row for row in manifest.pages)
    report = validate(fixture / "site", replace(manifest, pages=excluded))
    assert "draft_or_future_page" in {row.code for row in report.findings}


def test_pinned_draft_cannot_be_admitted_by_manifest(website: tuple[Path, str], tmp_path: Path) -> None:
    repo, _ = website
    content = (repo / POST).read_text()
    put(repo, POST, content.replace("layout: post", "layout: post\npublished: false"))
    sha = commit(repo)
    graph = scan(repo, sha)
    fixture = tmp_path / "draft"
    manifest = load_manifest(create_fixture(fixture))
    mappings = tuple(replace(row, source=POST) if row.route == NDI else row for row in manifest.pages)
    report = validate(fixture / "site", replace(manifest, sha=sha, pages=mappings), graph)
    assert any(row.path == POST and row.code == "draft_or_future_page" for row in report.findings)


def test_preview_does_not_follow_or_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = tmp_path / "preview"
    manifest = load_manifest(create_fixture(fixture))
    def reject(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("unexpected network")
    monkeypatch.setattr("socket.create_connection", reject)
    path = fixture / "site" / NDI.strip("/") / "index.html"
    path.write_text(path.read_text().replace('href="/downloads/slate.txt"', 'href="https://media.example.invalid/slate"'))
    report = validate(fixture / "site", manifest)
    assert [row.code for row in report.findings] == ["external_target_unverified"]
    (fixture / "site" / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="preview_symlink_not_allowed"):
        validate(fixture / "site", manifest)


def test_preview_webp_descriptor_and_inert_diff(tmp_path: Path) -> None:
    fixture = tmp_path / "preview"
    manifest = load_manifest(create_fixture(fixture))
    path = fixture / "site" / NDI.strip("/") / "index.html"
    path.write_text(path.read_text().replace('width="240"', 'width="240" srcset="/images/fake.webp 480w"'))
    header = bytearray(b"RIFF" + b"\0" * 4 + b"WEBPVP8X" + b"\0" * 14)
    header[24:27] = (959).to_bytes(3, "little")
    (fixture / "site/images/fake.webp").write_bytes(header)
    report = validate(fixture / "site", manifest)
    assert [row.code for row in report.findings] == ["webp_width_mismatch"]
    hostile = replace(report, findings=(Finding("<script>", 1, "warning", "escape", "<img>"),))
    diff = html_diff(report, hostile)
    assert "&lt;script&gt;" in diff and "<script>" not in diff and "&lt;img&gt;" in diff


@pytest.fixture
def observation() -> Repair:
    return Repair("incident", BASE, RepairKind.OBSERVATION, "linux-x64", "slate video missing",
                  (ASSET,), "Synthetic media destination discrepancy.")


def test_repair_replay_scoring_and_supersession(tmp_path: Path, observation: Repair) -> None:
    now = datetime(2026, 12, 31, tzinfo=timezone.utc)
    draft = replace(observation, id="hypothesis", kind=RepairKind.PROPOSAL, parent=observation.id,
                    summary="Test the replacement link in the fixture.", rollback="Restore fixture input.")
    unknown = replace(draft, id="missing-check", kind=RepairKind.TEST, parent=draft.id, command="check fixture")
    failed = replace(unknown, id="failed", outcome=Outcome.FAILED, resulting_sha=CHANGED, evidence=(PROOF,))
    passed = replace(failed, id="passed", outcome=Outcome.PASSED)
    retirement = replace(observation, id="reverted", sha=NEXT, kind=RepairKind.SUPERSESSION, parent=draft.id)
    directory = tmp_path / "repair"
    with RepairHistory(directory, clock=lambda: now) as journal:
        with pytest.raises(ValueError, match="incompatible_repair_parent"):
            journal.add(draft)
        journal.add(observation)
        journal.add(observation)
        with pytest.raises(ValueError, match="immutable_key"):
            journal.add(replace(observation, summary="Reused identifier."))
        journal.add(draft)
        for record in (unknown, failed, passed):
            journal.add(record)
        matches = {row.repair.id: row for row in journal.similar(sha=CHANGED, environment="linux-x64", signature="slate", paths=(ASSET,))}
        assert {key: value.state for key, value in matches.items()} == {
            "incident": "unverified", "hypothesis": "unverified", "missing-check": "unverified", "failed": "test_failed",
            "passed": "tested_at_selected_revision",
        }
        changed = journal.similar(sha=NEXT, environment="mac-arm64", signature="slate", paths=(ASSET,))
        older = next(row for row in changed if row.repair.id == "passed")
        assert older.state == "historical_test"
        assert older.differences == ("different_revision", "different_environment")
        assert journal.similar(sha=NEXT, environment="linux-x64", signature="unseen build", paths=("Gemfile.lock",)) == ()
        journal.add(retirement)
    with RepairHistory(directory, clock=lambda: now) as journal:
        assert len(journal.records()) == 6
        states = {row.repair.id: row.state for row in journal.similar(sha=CHANGED, environment="linux-x64", signature="slate", paths=(ASSET,))}
        assert states["passed"] == states["hypothesis"] == "superseded"


def test_repair_requires_evidence_and_rejects_hostile_import(observation: Repair) -> None:
    with pytest.raises(ValueError, match="measured_repair_needs_command_sha_and_evidence"):
        replace(observation, kind=RepairKind.TEST, parent="hypothesis", command="check fixture", outcome=Outcome.PASSED)
    with pytest.raises(ValueError, match="repair_evidence_requires_public_permalink"):
        replace(observation, evidence=("https://other.example.invalid/test",))
    with pytest.raises(ValueError, match="repair_scalar_summary_required"):
        replace(observation, summary="line one\nraw log")
    with pytest.raises(ValueError, match="invalid_repair_record"):
        decode({"paths": "not an array"})
