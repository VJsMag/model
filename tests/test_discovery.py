"""Public snapshot validation and browser-engine discovery regressions."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from vjsmag.discovery import build_data, main, packed, read_json, static_page

FIXTURES = Path(__file__).parent / "fixtures" / "discovery"
CHECKOUT = Path(__file__).resolve().parents[1]
ENGINE = CHECKOUT / "src" / "vjsmag" / "discovery_static" / "engine.js"


@pytest.fixture
def inputs():
    return tuple(read_json(FIXTURES / name) for name in ("corpus.json", "public-manifest.json", "synonyms.json"))


def _approve(corpus, manifest):
    manifest["approved"] = [{"id": row["id"], "sha256": sha256(packed(row)).hexdigest()} for row in corpus["articles"]]


def test_public_build_is_deterministic_and_deduplicates(inputs):
    snapshot, approvals, vocabulary = inputs
    result = build_data(*inputs)
    reversed_input = {**snapshot, "articles": list(reversed(snapshot["articles"]))}
    assert packed(build_data(reversed_input, approvals, vocabulary)) == packed(result)
    assert result["canonical_duplicates"] == 1
    assert len(result["documents"]) == 26
    assert "cue-mirror" not in {row["id"] for row in result["documents"]}
    assert "Élise Núñez".encode() in packed(result)


@pytest.mark.parametrize("mutate", (
    lambda row: row.update(visibility="private"),
    lambda row: row.update(drive_id="outside-public-catalog"),
    lambda row: row.update(path="/private/../public"),
    lambda row: row.update(path="//example.invalid/elsewhere"),
    lambda row: row.update(path="/%2e%2e/internal"),
    lambda row: row.update(entities=[{"id": "ok", "kind": "person", "label": "Name", "aliases": [], "private_notes": "x"}]),
    lambda row: row.update(media=[{"title": "Title", "label": "Label", "file_type": "zip", "path": "/private/capture"}]),
))
def test_public_validation_rejects_bad_fields_even_with_matching_hash(inputs, mutate):
    snapshot, approvals, vocabulary = inputs
    mutate(snapshot["articles"][0])
    _approve(snapshot, approvals)
    with pytest.raises(ValueError):
        build_data(snapshot, approvals, vocabulary)


def test_manifest_cannot_be_substituted_and_uses_public_https(inputs):
    snapshot, approvals, vocabulary = inputs
    edited = deepcopy(snapshot)
    edited["articles"][0]["body"].append("Text inserted after review.")
    with pytest.raises(ValueError, match="unapproved_public_document"):
        build_data(edited, approvals, vocabulary)
    with pytest.raises(ValueError, match="unapproved_public_vocabulary"):
        build_data(snapshot, approvals, {**vocabulary, "groups": [*vocabulary["groups"], ["public", "unapproved"]]})
    with pytest.raises(ValueError, match="missing_approved_document"):
        build_data({**snapshot, "articles": snapshot["articles"][1:]}, approvals, vocabulary)
    for origin in ("http://example.invalid", "https://127.0.0.1", "https://app.internal", "https://user@example.com"):
        with pytest.raises(ValueError, match="invalid_public_origin"):
            build_data(snapshot, {**approvals, "origin": origin}, vocabulary)
    snapshot["articles"][0]["canonical_path"] = "/missing/"
    _approve(snapshot, approvals)
    with pytest.raises(ValueError, match="missing_public_canonical_document"):
        build_data(snapshot, approvals, vocabulary)


def test_static_page_escapes_embedded_json_and_uses_dom_text_nodes(inputs):
    snapshot, approvals, vocabulary = inputs
    value = "</script><img src=x onerror=alert(1)> & script"
    snapshot["articles"][0]["body"].append(value)
    _approve(snapshot, approvals)
    page = static_page(build_data(snapshot, approvals, vocabulary))
    assert value not in page
    assert "\\u003c/script\\u003e" in page
    assert "textContent" in page and "innerHTML" not in page
    assert " fetch(" not in page


def test_private_input_errors_do_not_create_output(inputs, tmp_path, capsys):
    snapshot, approvals, vocabulary = inputs
    snapshot["articles"][0]["body"].append("Confidential dropped row")
    output = tmp_path / "out.html"
    files = [tmp_path / name for name in ("in.json", "approved.json", "synonyms.json")]
    for path, data in zip(files, (snapshot, approvals, vocabulary), strict=True):
        path.write_bytes(packed(data))
    args = ["--corpus", str(files[0]), "--manifest", str(files[1]), "--synonyms", str(files[2]), "--output", str(output)]
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2 and not output.exists()
    assert capsys.readouterr().err == "public_discovery_build_failed\n"
    _approve(snapshot, approvals)
    files[1].write_bytes(packed(approvals))
    assert main(args) == 0
    file_contents = output.read_bytes()
    with pytest.raises(SystemExit):
        main(args)
    assert output.read_bytes() == file_contents


def test_duplicate_json_keys_are_rejected(tmp_path):
    source = tmp_path / "duplicate.json"
    source.write_text('{"articles":[],"articles":[]}')
    with pytest.raises(ValueError, match="duplicate_public_field"):
        read_json(source)


def _node():
    if not (node := shutil.which("node")):
        pytest.skip("Node is required for the browser-engine regression test")
    return node


def test_actual_browser_engine_accent_exact_synonyms_and_snippets(inputs):
    script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
require(process.argv[1]);
const data = JSON.parse(fs.readFileSync(0, "utf8"));
const {makeIndex, search, baseline} = VJsDiscovery;
const idx = makeIndex(data);
const ids = (q, opts) => search(idx, q, opts).map(x => x.id);
assert.deepEqual(ids("Sonar"), ids("Sónar"));
assert.deepEqual(new Set(ids("Sonar")), new Set(["sonar-interview", "sonar-review"]));
assert.deepEqual(baseline(data.documents, "Sonar"), []);
assert.deepEqual(baseline(data.documents, "DXV3"), []);
assert.deepEqual(baseline(data.documents, "line-check slate"), []);
assert.deepEqual(new Set(ids("NDI")), new Set(baseline(data.documents, "NDI")));
assert.deepEqual(new Set(ids("cue sheet")), new Set(baseline(data.documents, "cue sheet")));
assert.deepEqual(ids("DXV3"), ["frame-guide"]);
assert.deepEqual(ids("DXV30"), ["dxv-decoy"]);
assert.deepEqual(ids("QL-10"), ["ql10"]);
assert.deepEqual(ids("line-check slate"), ["ndi-guide"]);
assert.deepEqual(ids("7.22"), ["release-archived"]);
assert.equal(search(idx, "7.22.1")[0].match, "identifier");
assert.deepEqual(ids("7.22.10"), []);
assert.deepEqual(ids("NDI", {topic: "Rehearsal"}), ["ndi-guide"]);
assert.equal(ids("NDI", {sort: "newest"})[0], "ndi-network");
assert.equal(search(idx, "mire de contrôle")[0].match, "synonym");
assert.equal(search(idx, "homogrpahy")[0].match, "typo");
assert.equal(search(idx, "MC Visuals")[0].match, "alias");
assert.deepEqual(ids("DROP TABLE private"), []);
const hit = search(idx, "Elise Nunez").find(item => item.id === "sonar-review");
assert.deepEqual(hit.snippet.highlights.map(([a, b]) => hit.snippet.text.slice(a,b)), ["Élise", "Núñez"]);
assert.deepEqual(ids("DXV3".repeat(90)), []);
const baselinePrefix = [{...data.documents[0], id:"prefix", title:"DXV30", description:"", topics:[], label:""}];
assert.deepEqual(baseline(baselinePrefix, "DXV3"), ["prefix"]);
"""
    subprocess.run([_node(), "-e", script, str(ENGINE)], input=packed(build_data(*inputs)), check=True, timeout=15)


def test_judged_benchmark_preserves_regressions_and_metrics(inputs, tmp_path):
    data = tmp_path / "search.json"
    data.write_bytes(packed(build_data(*inputs)))
    result = subprocess.run(
        [_node(), str(CHECKOUT / "tools" / "benchmark_discovery.mjs"), str(data), str(FIXTURES / "judgments.json")],
        capture_output=True, check=True, timeout=15,
    )
    report = json.loads(result.stdout)
    assert report["queries"] >= 30
    metadata, lexical, expanded = (report["outcomes"][kind] for kind in ("metadata", "lexical", "expanded"))
    assert metadata["hit_at_5"] < lexical["hit_at_5"] < expanded["hit_at_5"]
    assert metadata["ndcg_at_10"] < lexical["ndcg_at_10"] < expanded["ndcg_at_10"]
    assert expanded["hit_at_5"] == 1 and expanded["exact_match_regressions"] == 0
    assert expanded["snippet_fidelity"] == 1 and expanded["no_answer_false_hits"] == 0
    assert lexical["exact_match_regressions"] == 0
    assert report["data_bytes"]["postings_json"] > 0


def test_fixture_inputs_match_packaged_public_schema(inputs):
    from jsonschema import Draft202012Validator, FormatChecker

    contract = read_json(CHECKOUT / "contracts" / "discovery-public.schema.json")
    Draft202012Validator.check_schema(contract)
    validator = Draft202012Validator(contract, format_checker=FormatChecker())
    for data in inputs:
        validator.validate(data)
