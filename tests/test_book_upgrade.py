from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tankarr.chapter_map import entries_from_releases
from tankarr.config import Settings
from tankarr.monitor import ReleaseMonitor
from tests.test_deletion import (
    _pages_cbz,
    add_downloaded_chapter,
    chapter,
    make_service,
    manga,
)


def _series_with_book_one_as_chapters(tmp_path: Path):
    database, service, _komga = make_service(tmp_path)
    manga_data = manga()
    database.upsert_manga(manga_data, "en", "all")
    for number in ("1", "2"):
        row = {**chapter(f"c{number}", number), "volume": None}
        add_downloaded_chapter(database, tmp_path / "library", manga_data, row)
    database.replace_chapter_map(
        "manga-1",
        "operator",
        entries_from_releases(
            [{"volume": "1", "chapter": "1-2"}, {"volume": "2", "chapter": "3-4"}]
        ),
    )
    return database, service


def test_a_book_held_only_as_chapters_is_found(tmp_path: Path):
    _database, service = _series_with_book_one_as_chapters(tmp_path)

    # Book 2 has no chapters on disk: it is simply missing, not a placeholder.
    assert service.chapter_covered_books("manga-1") == [1]


def _monitor(tmp_path, database, service, *, enabled=True):
    hunted: list[tuple[str, list[int]]] = []

    async def hunt_books(manga, data, missing):
        hunted.append((str(manga["id"]), list(missing)))
        return {"grabbed": [{"volume": missing[0]}], "errors": []}

    monitor = SimpleNamespace(
        settings=Settings(
            data_dir=tmp_path / "data",
            library_dir=tmp_path / "library",
            book_upgrade_enabled=enabled,
        ),
        database=database,
        service=service,
        torrents=SimpleNamespace(
            prowlarr=SimpleNamespace(enabled=True, configured=True),
            direct_available=False,
        ),
        _book_upgrade_attempts={},
        _hunt_books=hunt_books,
    )
    monitor._proven_whole_books = lambda manga_id, items: (
        ReleaseMonitor._proven_whole_books(monitor, manga_id, items)
    )
    return monitor, hunted


@pytest.mark.asyncio
async def test_book_upgrade_is_opt_in(tmp_path: Path):
    database, service = _series_with_book_one_as_chapters(tmp_path)
    monitor, hunted = _monitor(tmp_path, database, service, enabled=False)

    assert await ReleaseMonitor.upgrade_chapters_to_books(monitor) == 0
    assert hunted == []


@pytest.mark.asyncio
async def test_book_upgrade_hunts_the_book_once_per_cooldown(tmp_path: Path):
    database, service = _series_with_book_one_as_chapters(tmp_path)
    monitor, hunted = _monitor(tmp_path, database, service)

    assert await ReleaseMonitor.upgrade_chapters_to_books(monitor) == 1
    assert await ReleaseMonitor.upgrade_chapters_to_books(monitor) == 0
    assert hunted == [("manga-1", [1])]
    # The chapters stay: replacing them is the duplicate cleanup's call.
    assert all(
        row["downloaded"]
        for row in database.list_chapters("manga-1", "en")
        if row["id"] in {"c1", "c2"}
    )


def test_book_upgrade_is_off_by_default(tmp_path: Path):
    assert (
        Settings(
            data_dir=tmp_path / "data", library_dir=tmp_path / "library"
        ).book_upgrade_enabled
        is False
    )


# End to end: candidate selection, the book's import, verified retirement.
# Chapter n holds pages with seeds 100n..100n+7; a book holds the pages of
# the chapters it really contains.

_BOOKS = {
    "1": ("1", "2"),
    "2": ("3", "4"),
    "3": ("5", "6"),
    "4": ("7", "8"),
    "6": ("11", "12"),
}


def _seeds(number: str) -> list[int]:
    return list(range(100 * int(number), 100 * int(number) + 8))


def _upgrade_series(tmp_path: Path):
    database, service, _komga = make_service(tmp_path)
    manga_data = manga()
    library = tmp_path / "library"
    database.upsert_manga(manga_data, "en", "all")
    paths: dict[str, Path] = {}
    for numbers in _BOOKS.values():
        for number in numbers:
            row = {**chapter(f"c{number}", number), "volume": None}
            paths[number], _ = add_downloaded_chapter(
                database, library, manga_data, row
            )
            _pages_cbz(paths[number], _seeds(number))
    database.replace_chapter_map(
        "manga-1",
        "operator",
        entries_from_releases(
            [
                {"volume": volume, "chapter": f"{numbers[0]}-{numbers[1]}"}
                for volume, numbers in _BOOKS.items()
            ]
        ),
    )
    return database, service, manga_data, library, paths


def _import_book(database, library: Path, volume: str, seeds: list[int] | None):
    """What a verified import leaves behind: a downloaded volume release."""

    row = {**chapter(f"vol-{volume}", volume), "provider": "mangapill", "volume": None}
    database.upsert_chapters("manga-1", [row])
    with database.connect() as connection:
        connection.execute(
            "UPDATE chapter_release SET volume=?, chapter=NULL, release_unit='volume' "
            "WHERE id=?",
            (volume, f"vol-{volume}"),
        )
    path = library / "Example (Unknown Author)" / f"Example - v00{volume} [en].cbz"
    if seeds is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a readable book")
    else:
        _pages_cbz(path, seeds)
    database.mark_chapter_downloaded(f"vol-{volume}", path)
    return path


def _readable(database, paths, numbers) -> bool:
    return all(
        paths[number].exists() and database.get_chapter(f"c{number}")["downloaded"]
        for number in numbers
    )


@pytest.mark.asyncio
async def test_book_upgrade_end_to_end_keeps_chapters_until_the_book_is_proven(
    tmp_path: Path,
):
    database, service, _manga, library, paths = _upgrade_series(tmp_path)
    # Book 3: the operator excluded it. Book 4: a pack is already downloading.
    database.set_volume_monitor_override("manga-1", "3", "ignored")
    database.create_torrent_download(
        "manga-1",
        {
            "id": "release-4",
            "provider": "prowlarr",
            "info_hash": "0123456789abcdef0123456789abcdef01234567",
            "title": "Example v04 (Digital)",
            "category": "books",
            "language": "en",
            "size_bytes": 1024,
            "source_url": "https://indexer.example.test/release-4",
            "volume": "4",
        },
    )
    assert service.chapter_covered_books("manga-1") == [1, 2, 3, 4, 6]

    # An active automatic assembly will make these books: nothing to hunt.
    assembling, hunted = _monitor(tmp_path, database, service)
    assembling.settings.assemble_books_automatically = True
    assert await ReleaseMonitor.upgrade_chapters_to_books(assembling) == 0
    assert hunted == []

    monitor, hunted = _monitor(tmp_path, database, service)
    await ReleaseMonitor.upgrade_chapters_to_books(monitor)
    assert hunted == [("manga-1", [1, 2, 6])]

    # The books arrive. Book 1 holds both chapters; book 2 lacks chapter 4's
    # pages; book 6 cannot be read, so nothing can be verified.
    book_1 = _import_book(database, library, "1", _seeds("1") + _seeds("2"))
    _import_book(database, library, "2", [*_seeds("3"), 900, 901, 902])
    _import_book(database, library, "6", None)
    # A bookmark on page 3 of chapter 3, in the incomplete book.
    database.save_reader_bookmark("manga-1", "c3", page_index=2)

    outcome = await ReleaseMonitor.retire_duplicate_chapter_files(monitor)

    assert outcome["deleted"] == 2
    assert not paths["1"].exists() and not paths["2"].exists() and book_1.exists()
    # Coverage or verification failed: every chapter of those books stays.
    assert _readable(database, paths, ["3", "4", "11", "12"])
    # Not replaced at all: excluded, pending.
    assert _readable(database, paths, ["5", "6", "7", "8"])
    bookmark = database.reader_bookmark("manga-1")
    assert (bookmark["chapter_id"], bookmark["page_index"]) == ("c3", 2)

    # A complete book 2 replaces the incomplete one; the bookmark follows
    # its page into the book.
    _import_book(database, library, "2", _seeds("3") + _seeds("4"))
    database.save_reader_bookmark("manga-1", "c4", page_index=5)

    outcome = await ReleaseMonitor.retire_duplicate_chapter_files(monitor)

    assert outcome["deleted"] == 2
    assert not paths["3"].exists() and not paths["4"].exists()
    assert _readable(database, paths, ["11", "12"])
    bookmark = database.reader_bookmark("manga-1")
    assert (bookmark["chapter_id"], bookmark["page_index"]) == ("vol-2", 8 + 5)
