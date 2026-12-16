from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tankarr.chapter_map import MapEntry
from tankarr.operator_map import OperatorChapterMap, register_chapter_map_routes
from tests.test_deletion import chapter, make_service, manga


@pytest.fixture
def mapped_series(tmp_path):
    database, service, _reader = make_service(tmp_path)
    database.upsert_manga(manga(), "en", "all")
    database.update_manga("manga-1", {"series_unit_override": "volumes"})
    database.upsert_chapters(
        "manga-1",
        [chapter(f"ch-{n}", n, volume="99") for n in ("0", "1", "2", "2.5", "3", "4")]
        + [
            {
                **chapter(f"book-{n}", "", volume=n),
                "chapter": None,
                "release_unit": "volume",
            }
            for n in ("1", "2")
        ],
    )
    database.mark_chapter_downloaded("book-1", tmp_path / "book-1.cbz")
    database.replace_chapter_map(
        "manga-1",
        "mangabaka",
        [MapEntry(volumes=("9",), chapters=("2",), exact=False, source="mangabaka")],
    )
    app = FastAPI()
    register_chapter_map_routes(app, database, service)
    with TestClient(app) as client:
        yield database, service, client


BOUNDARIES = {
    "boundaries": [{"volume": 1, "first_chapter": 0}, {"volume": 2, "first_chapter": 2}]
}
URL = "/api/manga/manga-1/chapter-map"


def save(client, body=BOUNDARIES):
    preview = client.put(URL, params={"dry_run": "true"}, json=body)
    assert preview.status_code == 200, preview.text
    response = client.put(
        URL,
        params={"confirmation_snapshot": preview.json()["confirmation_snapshot"]},
        json=body,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_preview_apply_and_reset_preserve_other_sources(mapped_series):
    database, _service, client = mapped_series
    before = database.chapter_map("manga-1", raw=True)
    state = client.get(URL).json()
    assert state["boundaries"] == []
    assert state["suggestions"] == [{"volume": "9", "first_chapter": "2"}]
    assert state["last_known_chapter"] == "4"
    preview = client.put(URL, params={"dry_run": "true"}, json=BOUNDARIES).json()
    assert database.chapter_map("manga-1", raw=True) == before
    assert preview["intervals"][0]["chapters"] == ["0", "1"]
    assert preview["intervals"][1]["chapters"] == ["2", "2.5", "3", "4"]
    assert client.put(URL, json=BOUNDARIES).status_code == 409
    result = save(client)
    assert result["chapter_index"]["unit"] == "volume"
    slots = {
        slot["chapter"]: slot
        for slot in result["chapter_index"]["mapped_chapter_slots"]
    }
    assert slots["1"]["covered_by_volume"] == "1"
    assert slots["2"]["downloaded"] is False
    assert {entry.source for entry in database.chapter_map("manga-1", raw=True)} == {
        "operator",
        "mangabaka",
    }
    assert client.delete(URL).status_code == 409
    reset = client.delete(URL, params={"dry_run": "true"}).json()
    assert (
        client.delete(
            URL, params={"confirmation_snapshot": reset["confirmation_snapshot"]}
        ).status_code
        == 200
    )
    assert database.chapter_map("manga-1", raw=True) == before


@pytest.mark.parametrize("change", ["release", "metadata", "map", "monitoring"])
def test_changed_inputs_refuse_confirmation_without_writing(mapped_series, change):
    database, _service, client = mapped_series
    preview = client.put(URL, params={"dry_run": "true"}, json=BOUNDARIES).json()
    if change == "release":
        database.mark_chapter_downloaded("ch-2", database.path.parent / "ch2.cbz")
    elif change == "metadata":
        database.save_series_metadata(
            "manga-1",
            {"chapter_count": 5},
            artwork_path=None,
            artwork_sha256=None,
            artwork_media_type=None,
            source_status=[],
        )
    elif change == "map":
        database.replace_chapter_map(
            "manga-1",
            "official",
            [
                MapEntry(
                    volumes=("2",), chapters=("3", "4"), exact=True, source="official"
                )
            ],
        )
    else:
        database.update_manga("manga-1", {"monitor_mode": "none"})
    response = client.put(
        URL,
        params={"confirmation_snapshot": preview["confirmation_snapshot"]},
        json=BOUNDARIES,
    )
    assert response.status_code == 409
    assert not any(
        entry.source == "operator"
        for entry in database.chapter_map("manga-1", raw=True)
    )


@pytest.mark.parametrize(
    "body",
    [
        {"boundaries": []},
        {"boundaries": [{"volume": 0, "first_chapter": 1}]},
        {"boundaries": [{"volume": 1, "first_chapter": "NaN"}]},
        {
            "boundaries": [
                {"volume": 2, "first_chapter": 2},
                {"volume": 1, "first_chapter": 3},
            ]
        },
        {
            "boundaries": [
                {"volume": 1, "first_chapter": 3},
                {"volume": 2, "first_chapter": 3},
            ]
        },
        {"boundaries": [{"volume": 1, "first_chapter": 5}]},
    ],
)
def test_invalid_boundaries_fail_without_mutation(mapped_series, body):
    database, _service, client = mapped_series
    before = database.chapter_map("manga-1", raw=True)
    assert client.put(URL, params={"dry_run": "true"}, json=body).status_code == 422
    assert database.chapter_map("manga-1", raw=True) == before


def test_only_operator_map_enables_missing_book_chapters(mapped_series):
    database, _service, client = mapped_series
    assert not any(
        row["id"].startswith("ch-")
        for row in database.preferred_missing_releases("manga-1")
    )
    save(client)
    wanted = database.preferred_missing_releases("manga-1")
    assert {row["chapter"] for row in wanted if row["id"].startswith("ch-")} == {
        "2",
        "2.5",
        "3",
        "4",
    }
    assert all(row["volume"] == "2" for row in wanted if row["id"].startswith("ch-"))
    database.mark_chapter_downloaded("ch-2", database.path.parent / "ch-2.cbz")
    assert "ch-2" not in {
        row["id"] for row in database.preferred_missing_releases("manga-1")
    }
    database.mark_chapter_downloaded("book-2", database.path.parent / "book-2.cbz")
    assert database.preferred_missing_releases("manga-1") == []


def test_operator_fallback_respects_ignored_volume_and_explicit_completion(
    mapped_series,
):
    database, _service, client = mapped_series
    save(client)
    database.set_volume_monitor_override("manga-1", "2", "ignored")
    assert database.preferred_missing_releases("manga-1") == []
    database.set_volume_monitor_override("manga-1", "2", "automatic")
    assert database.preferred_missing_releases("manga-1")
    database.update_manga("manga-1", {"library_status_override": "up_to_date"})
    assert database.preferred_missing_releases("manga-1") == []


def test_confirmation_cannot_be_reused_for_different_boundaries(mapped_series):
    database, _service, client = mapped_series
    preview = client.put(URL, params={"dry_run": "true"}, json=BOUNDARIES).json()
    changed = {"boundaries": [{"volume": 1, "first_chapter": 1}]}
    response = client.put(
        URL,
        params={"confirmation_snapshot": preview["confirmation_snapshot"]},
        json=changed,
    )
    assert response.status_code == 409
    assert not any(
        entry.source == "operator"
        for entry in database.chapter_map("manga-1", raw=True)
    )


def test_refresh_keeps_operator_boundaries_and_reports_changed_range(mapped_series):
    database, service, client = mapped_series
    save(client)
    before = [
        entry
        for entry in database.chapter_map("manga-1", raw=True)
        if entry.source == "operator"
    ]
    database.upsert_chapters("manga-1", [chapter("ch-5", "5")])
    database.replace_chapter_map(
        "manga-1",
        "mangabaka",
        [
            MapEntry(
                volumes=("7",),
                chapters=("1", "2", "3", "4", "5"),
                exact=True,
                source="mangabaka",
            )
        ],
    )
    assert [
        entry
        for entry in database.chapter_map("manga-1", raw=True)
        if entry.source == "operator"
    ] == before
    state = OperatorChapterMap(database, service).read("manga-1")
    assert state["boundaries"] == [
        {"volume": "1", "first_chapter": "0"},
        {"volume": "2", "first_chapter": "2"},
    ]
    assert any("not been extended" in warning for warning in state["warnings"])


def test_safe_mode_blocks_apply_but_allows_preview(mapped_series):
    _database, service, client = mapped_series
    preview = client.put(URL, params={"dry_run": "true"}, json=BOUNDARIES).json()
    service.settings.restored_safe_mode = True
    assert client.get(URL).status_code == 200
    assert (
        client.put(
            URL,
            params={"confirmation_snapshot": preview["confirmation_snapshot"]},
            json=BOUNDARIES,
        ).status_code
        == 503
    )


def test_missing_series_is_404(mapped_series):
    _database, _service, client = mapped_series
    assert client.get("/api/manga/unknown/chapter-map").status_code == 404
    assert (
        client.put(
            "/api/manga/unknown/chapter-map",
            params={"dry_run": "true"},
            json=BOUNDARIES,
        ).status_code
        == 404
    )


def test_write_snapshot_rolls_back_nested_map_write(mapped_series):
    database, _service, _client = mapped_series
    before = database.chapter_map("manga-1", raw=True)
    with pytest.raises(RuntimeError, match="abort"):
        with database.write_snapshot():
            database.replace_chapter_map(
                "manga-1",
                "operator",
                [
                    MapEntry(
                        volumes=("1",), chapters=("1",), exact=True, source="operator"
                    )
                ],
            )
            raise RuntimeError("abort")
    assert database.chapter_map("manga-1", raw=True) == before


def test_a_reading_of_the_books_is_stored_as_its_own_source(mapped_series):
    database, _service, client = mapped_series
    url = "/api/manga/manga-1/chapter-map/ocr"
    body = {
        "books": [
            {"volume": "1", "first_chapter": "0", "last_chapter": "1"},
            {"volume": "2", "first_chapter": "2", "last_chapter": "4"},
        ]
    }
    assert client.put(url, json=body).json()["books"] == 2
    sources = {
        (e.source, e.volumes, e.chapters) for e in database.chapter_map("manga-1")
    }
    assert ("ocr", ("1",), ("0", "1")) in sources and (
        "ocr",
        ("2",),
        ("2", "3", "4"),
    ) in sources
    overlapping = {
        "books": [
            {"volume": "1", "first_chapter": "1", "last_chapter": "3"},
            {"volume": "2", "first_chapter": "3", "last_chapter": "4"},
        ]
    }
    assert client.put(url, json=overlapping).status_code == 422
    backwards = {"books": [{"volume": "1", "first_chapter": "5", "last_chapter": "3"}]}
    assert client.put(url, json=backwards).status_code == 422


def test_mapped_chapter_monitoring_survives_late_sources(tmp_path):
    from tankarr.series_units import load_series_units

    database, _service, _reader = make_service(tmp_path)
    database.upsert_manga(manga(), "en", "all")
    database.update_manga("manga-1", {"series_unit_override": "volumes"})
    database.replace_chapter_map("manga-1", "operator", [
        MapEntry(volumes=("1",), chapters=("1", "2"), exact=True, source="operator"),
    ])
    assert database.set_mapped_chapter_monitored("manga-1", "1", False) == 0
    assert database.set_mapped_chapter_monitored("manga-1", "2", True) == 0
    with pytest.raises(ValueError):
        database.set_mapped_chapter_monitored("manga-1", "99", True)

    def slots():
        units = load_series_units(database, "manga-1")
        return {row["chapter"]: row for book in units["books"] for row in book["chapters"]}

    assert slots()["1"]["operator_selectable"]
    assert not slots()["1"]["monitored"]
    assert slots()["2"]["monitored"]
    database.upsert_chapters("manga-1", [chapter("late-1", "1", volume="1")], monitor_new=True)
    database.upsert_chapters("manga-1", [chapter("late-2", "2", volume="1")], monitor_new=False)
    assert not database.get_chapter("late-1")["monitored"]
    assert database.get_chapter("late-2")["monitored"]
    assert not slots()["1"]["monitored"]
    assert slots()["2"]["monitored"]
    database.configure_monitor_mode("manga-1", "none")
    assert database.chapter_monitor_choices("manga-1", "en") == {}


def test_verified_map_round_trip_and_catalogue_refresh(mapped_series):
    database, service, client = mapped_series
    expected = [{"volume": "1", "first_chapter": "1"}, {"volume": "2", "first_chapter": "6"}]
    body = {"boundaries": expected, "mode": "replace", "last_chapter": "10"}
    result = save(client, body)
    assert result["boundaries"] == expected
    assert result["intervals"][-1]["last_chapter"] == "10"
    database.replace_chapter_map(
        "manga-1", "mangabaka",
        [MapEntry(volumes=("1",), chapters=("2",), exact=False, source="mangabaka")],
    )
    app = FastAPI()
    register_chapter_map_routes(app, database, service)
    with TestClient(app) as reopened:
        response = reopened.get(URL)
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["boundaries"] == expected
        assert response.json()["saved_last_chapter"] == "10"



def test_explicit_ordered_signed_book_map(mapped_series):
    from tankarr.chapter_map import ordered_book_chapters

    database, _service, client = mapped_series
    books = [
        {"volume": "1", "chapters": ["1", "2"]},
        {"volume": "2", "chapters": ["-108", "-107"]},
        {"volume": "3", "chapters": ["-99", "3", "4"]},
    ]
    result = save(client, {"books": books, "mode": "replace"})
    assert result["books"] == books
    reopened = client.get(URL).json()
    assert reopened["books"] == books
    assert reopened["requires_exact_map"] is True
    assert ordered_book_chapters(database.chapter_map("manga-1"), "3") == ["-99", "3", "4"]
    assert client.put(URL, params={"dry_run": "true"}, json={"books": [
        {"volume": "1", "chapters": ["-1"]},
        {"volume": "2", "chapters": ["-1"]},
    ]}).status_code == 422
    exported = client.get(URL + "/source-chapters").json()
    assert exported["books"] == books
    assert exported["releases"]



def test_catalogue_count_does_not_silently_extend_new_map(mapped_series):
    database, _service, client = mapped_series
    database.upsert_chapters("manga-1", [chapter(f"ch-{n}", str(n)) for n in range(5, 11)])
    database.save_series_metadata(
        "manga-1", {"chapter_count": 174, "provenance": {"chapter_count": "test catalogue"}},
        artwork_path=None, artwork_sha256=None, artwork_media_type=None, source_status=[],
    )
    diagnostics = client.get(URL).json()["diagnostics"]
    assert diagnostics["catalogue_count"] == 174
    assert diagnostics["observed_last_chapter"] == "10"
    assert diagnostics["suspect_count"] is True
    assert client.put(URL, params={"dry_run": "true"}, json=BOUNDARIES).status_code == 422
    result = save(client, {**BOUNDARIES, "last_chapter": "10"})
    assert result["saved_last_chapter"] == "10"



def test_prologue_book_map_roundtrip(mapped_series):
    from tankarr.chapter_map import ordered_book_chapters, coverage_for_chapter
    from tankarr.assembly_provenance import assembly_provenance

    database, _service, client = mapped_series
    books = [
        {"volume": "1", "chapters": ["prologue:1", "prologue:2"]},
        {"volume": "2", "chapters": ["prologue:3", "1", "205.5"]},
    ]
    assert save(client, {"books": books, "mode": "replace"})["books"] == books
    assert client.get(URL).json()["books"] == books
    assert client.get(URL).json()["requires_exact_map"]
    entries = database.chapter_map("manga-1")
    assert ordered_book_chapters(entries, "2") == ["prologue:3", "1", "205.5"]
    assert coverage_for_chapter("prologue:1", entries, {"1"}).covered
    assert not coverage_for_chapter("1", entries, {"1"}).covered
    proof = {"version": 1, "chapter_ids": ["a", "b"], "chapters": ["prologue:1", "prologue:2"], "volume": "1", "sources": ["test"], "notes": "test"}
    assert assembly_provenance(proof)["chapters"] == proof["chapters"]


def test_prologue_selection_uses_confirmed_identity_not_decimal():
    from tankarr.chapter_map import entries_from_exact_books
    from tankarr.chapter_mapping import canonical_decimal_labels
    from tankarr.numbering_reconciliation import reconcile_numbering
    from tankarr.series_unit import normalize_chapter_releases

    entries = entries_from_exact_books([{"volume": "1", "chapters": ["prologue:1", "1", "205.5"]}])
    releases = [
        {"id": "p", "provider": "test", "source_chapter": "1", "title": "Prologue 1", "release_unit": "chapter"},
        {"id": "c", "provider": "test", "source_chapter": "1", "title": "Chapter 1", "release_unit": "chapter"},
        {"id": "d", "provider": "test", "source_chapter": "205.5", "title": "Chapter 205.5", "release_unit": "chapter"},
    ]
    labels = canonical_decimal_labels(entries, releases)
    decisions = reconcile_numbering(releases, canonical_labels=labels)
    assert decisions["p"]["canonical_chapter"] == "prologue:1"
    assert decisions["c"]["canonical_chapter"] == "1"
    assert decisions["d"]["canonical_chapter"] == "205.5"
    mapped = [{**row, **decisions[row["id"]], "chapter": decisions[row["id"]]["canonical_chapter"]} for row in releases]
    kept, _ = normalize_chapter_releases(mapped, labels)
    assert {row["id"] for row in kept} == {"p", "c", "d"}


def test_source_named_prologue_run_is_recognized_without_book_map():
    from tankarr.chapter_mapping import canonical_decimal_labels
    from tankarr.numbering_reconciliation import reconcile_numbering
    from tankarr.series_unit import normalize_chapter_releases

    rows = [
        {"id": "p1", "provider": "test", "source_chapter": "1", "title": "Prologue 1", "release_unit": "chapter"},
        {"id": "p2", "provider": "test", "source_chapter": "2", "title": "Prologue 2", "release_unit": "chapter"},
        {"id": "c1", "provider": "test", "source_chapter": "1", "title": "Chapter 1", "release_unit": "chapter"},
        {"id": "d", "provider": "test", "source_chapter": "205.5", "title": "Chapter 205.5", "release_unit": "chapter"},
    ]
    labels = canonical_decimal_labels([], rows)
    assert {"prologue:1", "prologue:2"} <= labels
    assert "205.5" not in labels
    decisions = reconcile_numbering(rows, canonical_labels=labels)
    assert decisions["p1"]["canonical_chapter"] == "prologue:1"
    assert decisions["p2"]["canonical_chapter"] == "prologue:2"
    assert decisions["c1"]["canonical_chapter"] == "1"
    mapped = [{**row, **decisions[row["id"]], "chapter": decisions[row["id"]]["canonical_chapter"]} for row in rows]
    kept, _ = normalize_chapter_releases(mapped, labels)
    assert {"p1", "p2", "c1"} <= {row["id"] for row in kept}
    assert "prologue:1" not in canonical_decimal_labels([], [rows[0], rows[2]])
    assert "prologue:1" not in canonical_decimal_labels([], rows[:2])
