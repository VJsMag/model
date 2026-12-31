from dataclasses import asdict, replace
from datetime import timedelta
from functools import partial
from pathlib import Path
import sqlite3

import pytest

from vjsmag import multimodal_index, workstation
from vjsmag.decision_journal import DecisionJournal, ReviewerRole
from vjsmag.lineage import RevisionKey
from vjsmag.multimodal_benchmark import NOW, REVIEWER, ROSTER, SCOPE, _document, _media, _source, _synthetic_vector
from vjsmag.multimodal_index import Entry, embedding_bases, manifest, material, rebuild, review
from vjsmag.multimodal_rank import Mode, Query, fts_expression, query, rank
from vjsmag.multimodal_types import Channel, Feature, Interval, Modality, Observation, Region, Vector
from vjsmag.rights import MediaKind
from vjsmag.workstation_files import atomic_write, json_private
from vjsmag.workstation_store import initialize


@pytest.fixture
def library(tmp_path):
    tmp_path.chmod(0o700)
    elapsed = [timedelta()]
    with DecisionJournal(tmp_path / "journal", reviewers=ROSTER, clock=lambda: NOW + elapsed[0]) as journal:
        document = _document(journal, 0, "Sónar DXV3", SCOPE)
        media = tuple(_media(journal, i, kind, "Sónar DXV3", "sync", SCOPE) for i, kind in enumerate(
            (Modality.IMAGE, Modality.DIAGRAM, Modality.AUDIO, Modality.FRAME, Modality.CAPTION, Modality.OBSERVATION), 1))
        refs = (document, *media)
        with journal.multimodal_access(refs, SCOPE, frozenset(refs)) as approved:
            assert len(approved) == len(refs)
            entries = tuple(Entry(ref, material(approved[ref].record).basis, (
                _synthetic_vector(0, {Modality.AUDIO: Channel.AUDIO, Modality.IMAGE: Channel.VISUAL}.get(
                    ref[0], Channel.TEXT), "test-space"),
            )) for ref in refs)
        yield journal, refs, entries, elapsed


def _index(root: Path) -> Path:
    return next((root / "multimodal").glob("*.sqlite3"))


def _search(root, journal, request, filename="output.json"):
    path = root / filename
    status = review(root, journal, SCOPE, REVIEWER, request=request, output=path)
    assert path.stat().st_mode & 0o777 == 0o600
    report = json_private(path)
    path.unlink()
    return status, report["hits"]


def test_cross_modal_accent_matching_exact_source_specific_locations_and_no_raw_vectors(tmp_path, library):
    journal, refs, entries, _ = library
    status = rebuild(tmp_path, journal, SCOPE, REVIEWER, entries)
    assert status["indexed"] == status["embedded"] == 7
    assert _index(tmp_path).stat().st_mode & 0o777 == 0o600
    _, hits = _search(tmp_path, journal, Query('Sonar "DXV3" (NOT other):*', limit=7))
    by_kind = {item["modality"]: item for item in hits}
    assert set(by_kind) == set(Modality)
    assert by_kind["document"]["citation"]["locator"]["page"] == 3
    assert by_kind["document"]["citation"]["version"] == "2.1"
    assert by_kind["image"]["citation"]["locator"]["region"]["x0"] == 12
    assert by_kind["diagram"]["citation"]["locator"]["interval"] is None
    clock = by_kind["video_frame"]["citation"]["locator"]["interval"]
    assert (clock["frame_ordinal"], clock["start_tick"], clock["end_tick"], clock["numerator"], clock["denominator"]) == (
        104, 104, 105, 1001, 30000)
    assert by_kind["audio_feature"]["citation"]["features"] == [
        {"name": "onset_strength", "unit": "normalized", "value": .35}]
    assert "vectors" not in repr(hits) and "passage" not in repr(hits)
    assert [row["id"] for row in _search(tmp_path, journal, Query("DXV3", (Modality.CAPTION,)))[1]] == [refs[5][1]]
    assert [row["id"] for row in _search(tmp_path, journal, Query("onset strength normalized"))[1]] == [refs[3][1]]


def test_revocation_removes_index_rows_before_ranking_and_purges_embeddings(tmp_path, library):
    journal, refs, entries, elapsed = library
    rebuild(tmp_path, journal, SCOPE, REVIEWER, entries)
    with journal.multimodal_access(refs, SCOPE, frozenset(refs)) as approved:
        image = approved[refs[1]].record.record
    journal.withdraw_source(image.source, reviewer=REVIEWER, reason="withdrawn fixture")
    journal.withdraw_grant("3-audio_feature-component-embed", reviewer=REVIEWER, reason="withdrawn fixture")
    journal.withdraw_grant("5-caption-component-quote", reviewer=REVIEWER, reason="withdrawn fixture")
    status, hits = _search(tmp_path, journal, Query("DXV3", limit=7))
    assert status == {"removed_rows": 2, "removed_vector_rows": 3, "matches": 5}
    assert set(item["modality"] for item in hits).isdisjoint({Modality.CAPTION, Modality.IMAGE})
    with sqlite3.connect(_index(tmp_path)) as db:
        assert db.execute("SELECT has_vectors, vectors FROM items WHERE modality='audio_feature'").fetchone() == (0, "[]")
        assert db.execute("SELECT COUNT(*) FROM idx").fetchone() == (5,)
    assert refs[1][1].encode() not in _index(tmp_path).read_bytes()
    elapsed[0] = timedelta(days=2)
    assert _search(tmp_path, journal, Query("DXV3")) == ({"removed_rows": 5, "removed_vector_rows": 4, "matches": 0}, [])


def test_current_observation_revisions_and_dedup_inside_one_source_and_component(tmp_path, library):
    journal, refs, _, _ = library
    image_ref = refs[1]
    with journal.multimodal_access((image_ref,), SCOPE, frozenset()) as approved:
        image = approved[image_ref].record.record
    duplicate = replace(image, key=RevisionKey("synthetic-multimodal", "repeat", "1"))
    duplicate_ref = (Modality.IMAGE, journal.add_observation(duplicate, reviewer=REVIEWER))
    assert rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry(image_ref), Entry(duplicate_ref)))["deduplicated"] == 1
    rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry(image_ref),))
    with pytest.raises(ValueError, match="immutable_key"):
        journal.add_observation(replace(image, description="changed under old ID"), reviewer=REVIEWER)
    revised = replace(image, key=replace(image.key, revision="2"), description="reviewed correction", supersedes="1")
    journal.add_observation(revised, reviewer=REVIEWER, reason="fixture correction")
    assert _search(tmp_path, journal, Query("DXV3"))[0]["removed_rows"] == 1
    with pytest.raises(PermissionError, match="multimodal_catalog_requires_rights"):
        rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry(image_ref),))
    rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry((Modality.IMAGE, revised.key.id)),))
    assert _search(tmp_path, journal, Query("correction"))[1][0]["description"] == "reviewed correction"
    with pytest.raises(PermissionError):
        journal.add_observation(revised, reviewer="unconfigured")
    journal.withdraw_observation(revised.key, reviewer=REVIEWER, reason="fixture withdrawal")
    assert _search(tmp_path, journal, Query("correction")) == ({"removed_rows": 1, "removed_vector_rows": 0, "matches": 0}, [])


def test_view_and_index_scope_embedding_basis_and_budget_preserve_the_old_cache(tmp_path, library):
    journal, refs, entries, _ = library
    result = rebuild(tmp_path, journal, SCOPE, REVIEWER, entries)
    before = _index(tmp_path).read_bytes()
    with pytest.raises(PermissionError):
        rebuild(tmp_path, journal, replace(SCOPE, purpose="other"), REVIEWER, entries)
    with pytest.raises(PermissionError):
        rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry((Modality.AUDIO, "f" * 64)),))
    with pytest.raises(ValueError, match="stale_embedding_basis"):
        rebuild(tmp_path, journal, SCOPE, REVIEWER, (replace(entries[1], vector_basis="a" * 64),))
    with pytest.raises(ValueError, match="storage_budget"):
        heavy = Vector("b" * 64, "heavy", Channel.TEXT, tuple((i + 1) / 12345 for i in range(1024)))
        rebuild(tmp_path, journal, SCOPE, REVIEWER, tuple(replace(entry, vectors=(heavy,)) for entry in entries),
                byte_budget=40960)
    assert _index(tmp_path).read_bytes() == before and result["index_bytes"] == len(before)
    assert not list((tmp_path / "multimodal").glob(".multimodal-*"))
    with pytest.raises(FileNotFoundError):
        review(tmp_path, journal, SCOPE, "another-operator", request=Query("DXV3"), output=tmp_path / "denied.json")
    assert not (tmp_path / "denied.json").exists()


def test_explicit_embedding_rights_and_separate_audio_search(tmp_path, library):
    journal, refs, entries, _ = library
    output = tmp_path / "bases.json"
    assert embedding_bases(journal, SCOPE, (Entry(refs[1]),), output) == 1
    assert json_private(output)["references"][0]["basis"] == entries[1].vector_basis
    output.unlink()
    rebuild(tmp_path, journal, SCOPE, REVIEWER, entries)
    query_vector = _synthetic_vector(0, Channel.TEXT, "test-space")
    req = Query("unrecognized synonyms", (Modality.AUDIO,), (query_vector,), Mode.HYBRID)
    assert [hit["id"] for hit in _search(tmp_path, journal, req)[1]] == [refs[3][1]]
    journal.withdraw_grant("3-audio_feature-component-embed", reviewer=REVIEWER, reason="rights withdrawal")
    assert _search(tmp_path, journal, req)[1] == []
    with pytest.raises(PermissionError):
        embedding_bases(journal, SCOPE, (Entry(refs[3]),), output)
    assert not output.exists()


def test_expiry_during_ranking_withholds_the_entire_report(tmp_path, library, monkeypatch):
    journal, refs, _, elapsed = library
    rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry(refs[0]),))
    original = multimodal_index._ranked

    def expiry(*args):
        elapsed[0] = timedelta(days=2)
        return original(*args)

    monkeypatch.setattr(multimodal_index, "_ranked", expiry)
    output = tmp_path / "pending.json"
    with pytest.raises(PermissionError, match="changed_during_query"):
        review(tmp_path, journal, SCOPE, REVIEWER, request=Query("DXV3"), output=output)
    assert not output.exists()
    assert review(tmp_path, journal, SCOPE, REVIEWER)["removed_rows"] == 1


def test_role_removal_wrong_snapshot_nonmatching_kind_and_media_coordinates(tmp_path, library):
    journal, refs, _, _ = library
    with journal.multimodal_access((refs[1],), SCOPE, frozenset()) as active:
        image = active[refs[1]].record.record
    with pytest.raises(ValueError, match="current_observation_source_required"):
        journal.add_observation(replace(image, snapshot_sha256="b" * 64), reviewer=REVIEWER)
    with pytest.raises(ValueError, match="current_observation_source_required"):
        journal.add_observation(replace(image, modality=Modality.CAPTION, region=None, interval=Interval(0, 0, 1, 1, 1)),
                                reviewer=REVIEWER)
    with pytest.raises(ValueError):
        Interval(0, 10, 10, 1001, 30000)
    with pytest.raises(ValueError):
        Region(100, 100, 5, 6, 102, 9)
    with pytest.raises(ValueError):
        Feature("rate", float("nan"), "Hz")
    assert Interval(1, -3, 5, 2002, 60000) == Interval(1, -3, 5, 1001, 30000)
    rebuild(tmp_path, journal, SCOPE, REVIEWER, (Entry(refs[1]),))
    with DecisionJournal(tmp_path / "journal", reviewers={REVIEWER: frozenset({ReviewerRole.RIGHTS})}, clock=lambda: NOW) as changed:
        assert _search(tmp_path, changed, Query("Sonar"))[0]["removed_rows"] == 1


def test_vector_rank_does_not_compare_unrelated_models_or_allow_unsafe_fts_input():
    probe = Vector("a" * 64, "shared", Channel.TEXT, (1.0, 0.0))
    right = (Modality.IMAGE, "right")
    other = (Modality.IMAGE, "unrelated")
    incompatible = {other: (replace(probe, model_sha256="b" * 64, channel=Channel.VISUAL),),
                    right: (replace(probe, channel=Channel.VISUAL),)}
    candidate = Query("paraphrase", (), (probe,), Mode.HYBRID)
    assert rank(candidate, (), incompatible) == [right]
    assert rank(replace(candidate, vectors=(replace(probe, channel=Channel.AUDIO),)), (), incompatible) == []
    assert fts_expression('") OR (Sónar*) NOT dxv3:') == '"sonar" OR "not" OR "dxv3"'
    with pytest.raises(ValueError):
        Vector("b" * 64, "shared", Channel.TEXT, (float("inf"),))
    with pytest.raises(ValueError):
        manifest([{"modality": "image", "id": "a" * 64, "vector_basis": None, "vectors": [{"values": [0]}]}])
    with pytest.raises(ValueError):
        query({"text": "cue", "modalities": ["image"], "vectors": [], "mode": "metadata", "limit": True})


def test_workstation_round_trip_stages_only_aggregate_status(tmp_path, monkeypatch, capsys):
    tmp_path.chmod(0o700)
    config = {"schema": 1, "profile": "linux-cpu", "operator": REVIEWER,
              "reviewers": {REVIEWER: ["evidence", "rights"]}, "purpose": SCOPE.purpose,
              "territory": SCOPE.territory, "article": None, "status_port": 8765}
    initialize(tmp_path, config)
    monkeypatch.setattr(workstation, "DecisionJournal", partial(DecisionJournal, clock=lambda: NOW))
    with DecisionJournal(tmp_path / "journal", reviewers=ROSTER, clock=lambda: NOW) as journal:
        source, component = _source(journal, "private-fixture", MediaKind.ARTWORK, SCOPE)
    record = Observation(RevisionKey("fixture", "observation", "r1"), source.key, component.key, source.snapshot_sha256,
                         Modality.IMAGE, "private synthetic rehearsal", (), Region(20, 20, 0, 0, 4, 4))
    request, catalog, prompt, output = (tmp_path / name for name in ("approval.json", "mm-catalog.json", "query.json", "out.json"))
    atomic_write(request, {"observation": asdict(record), "reason": None})
    atomic_write(catalog, [{"id": record.key.id, "modality": "image", "vectors": [], "vector_basis": None}])
    atomic_write(prompt, {"text": "rehearsal", "modalities": [], "vectors": [], "mode": "metadata", "limit": 5})
    base = ["--root", str(tmp_path)]
    assert workstation.main(base + ["multimodal-admit", "--approval", str(request)]) == 0
    assert workstation.main(base + ["multimodal-load", "--catalog", str(catalog)]) == 0
    assert workstation.main(base + ["multimodal-search", "--query-file", str(prompt), "--output", str(output)]) == 0
    assert workstation.main(base + ["multimodal-purge"]) == 0
    assert json_private(output)["hits"][0]["description"] == "private synthetic rehearsal"
    assert "rehearsal" not in capsys.readouterr().out
