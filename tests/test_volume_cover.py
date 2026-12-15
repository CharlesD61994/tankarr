from __future__ import annotations

import asyncio
import json
import sqlite3
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tankarr.archive import package_cbz, sha256, validate_cbz
from tankarr.database import Database
from tankarr.metadata.service import MetadataService
from tankarr.native_reader import archive_page_names
from tankarr.service import COVER_PENDING, TankarrService
from tests.test_deletion import chapter, make_service
from tests.test_metadata import (
    ComicVineFakeMetadataSource,
    _add_volume_file,
    fake_record,
    image_bytes,
    seed,
)


def _volume(tmp_path: Path):
    database, library, _ = make_service(tmp_path)
    seed(database)
    _, path = _add_volume_file(library.settings, database)
    database.save_reader_bookmark("manga-1", "volume-1", page_index=0)
    digest = library._local_cbz_content_sha256(path)
    with database.connect() as connection:
        connection.execute(
            "UPDATE chapter_release SET local_import_sha256=?, pages=1 WHERE id='volume-1'",
            (digest,),
        )
        connection.execute(
            """INSERT INTO download_job(manga_id,chapter_id,requested_language,status,
               result_path,language_evidence_json,created_at,updated_at)
               VALUES ('manga-1','volume-1','en','completed',?,?,'now','now')""",
            (str(path), json.dumps({"archive": validate_cbz(path), "language": "en"})),
        )
    metadata = MetadataService(
        library.settings,
        database,
        None,
        {},
        [],
        library_publisher=library.publish_metadata_to_library,
    )
    return database, library, metadata, path


def _pages(path):
    with zipfile.ZipFile(path) as cbz:
        return [cbz.read(name) for name in archive_page_names(cbz)]


def _check_ledger(database, library, path):
    book = database.get_chapter("volume-1")
    after = validate_cbz(path)
    assert book["library_sha256"] == after["sha256"]
    assert database.chapter_archive_sha256("volume-1") == after["sha256"]
    assert book["pages"] == after["page_count"]
    assert book["local_import_sha256"] == library._local_cbz_content_sha256(path)
    assert database.reader_bookmark("manga-1")["page_index"] == book["pages"] - 1
    assert database.get_setting(COVER_PENDING) is None
    assert not list(path.parent.glob(".tankarr-cover-*"))


@pytest.mark.asyncio
async def test_uploaded_volume_cover_changes_only_its_book_and_keeps_original(tmp_path):
    database, library, metadata, path = _volume(tmp_path)
    story = _pages(path)
    other = chapter("ch-1", "1")
    database.upsert_chapters("manga-1", [other])
    page = tmp_path / "1.png"
    page.write_bytes(story[0])
    single = path.parent / "chapter.cbz"
    package_cbz(single, [page], database.get_manga("manga-1"), other)
    unchanged = sha256(single)
    database.mark_chapter_downloaded(other["id"], single, unchanged)
    upload = image_bytes((1500, 2150), image_format="PNG")
    try:
        result = await metadata.upload_volume_artwork("manga-1", "1", upload)
        assert not result["library"]["errors"]
        assert result["library"]["embedded"] == 1
        assert result["artwork_sha256"] == sha256(path.with_suffix(".jpg"))
        assert _pages(path) == [upload, *story]
        assert sha256(single) == unchanged
        _check_ledger(database, library, path)
        first = sha256(path)
        again = await metadata.upload_volume_artwork("manga-1", "1", upload)
        assert again["library"]["embedded"] == 1 and sha256(path) == first
        new = image_bytes((1111, 1666), color="blue")
        await metadata.upload_volume_artwork("manga-1", "1", new)
        assert _pages(path) == [new, *story]
        await metadata._enrich_volumes(
            database.get_manga("manga-1"), fake_record(), force=True
        )
        refresh = await library.publish_metadata_to_library("manga-1")
        assert not refresh["errors"]
        assert _pages(path) == [new, *story]
        with zipfile.ZipFile(path) as cbz:
            xml = ET.fromstring(cbz.read("ComicInfo.xml"))
            assert xml.find("Pages/Page[@Image='0']").get("Type") == "FrontCover"
            assert xml.findtext("PageCount") == "2"
        _check_ledger(database, library, path)
    finally:
        await metadata.stop()


@pytest.mark.asyncio
async def test_automatic_catalogue_cover_embeds_and_local_fallback_never_duplicates(
    tmp_path, monkeypatch
):
    database, library, metadata, path = _volume(tmp_path)
    story = _pages(path)
    remote = image_bytes((1420, 2015), color="green")
    issue = fake_record(
        source="comicvine",
        issue_number="1",
        cover={"url": "https://comicvine.gamespot.com/cover.jpg"},
    )

    async def fetch(source, url):
        assert source == "comicvine"
        return metadata.artwork.prepare_bytes(remote)

    try:
        await metadata._enrich_volumes(
            database.get_manga("manga-1"), fake_record(), force=True
        )
        await library.publish_metadata_to_library("manga-1")
        assert _pages(path) == story
        metadata.sources = [ComicVineFakeMetadataSource([], {"1": [issue]})]
        monkeypatch.setattr(metadata.artwork, "prepare_remote", fetch)
        records = await metadata._enrich_volumes(
            database.get_manga("manga-1"), fake_record(content_kind="comic"), force=True
        )
        assert records[0]["data"]["artwork_source"] == "comicvine"
        summary = await library.publish_metadata_to_library("manga-1")
        assert not summary["errors"]
        assert summary["embedded"] == 1
        assert _pages(path) == [remote, *story]
        assert path.with_suffix(".jpg").exists()
        _check_ledger(database, library, path)
    finally:
        await metadata.stop()


@pytest.mark.asyncio
async def test_rollback_on_failed_sql_write_keeps_poster(tmp_path, monkeypatch):
    database, library, metadata, path = _volume(tmp_path)
    original = path.read_bytes()
    record = database.record_volume_cover

    def fail(*args):
        record(*args)
        assert path.read_bytes() != original
        raise sqlite3.OperationalError("full disk")

    monkeypatch.setattr(database, "record_volume_cover", fail)
    try:
        result = await metadata.upload_volume_artwork(
            "manga-1", "1", image_bytes((320, 480))
        )
        assert result["library"]["embedded"] == 0
        assert "full disk" in result["library"]["errors"][0]["error"]
        assert path.with_suffix(".jpg").exists()
        assert path.read_bytes() == original
        _check_ledger(database, library, path)
    finally:
        await metadata.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("committed", [False, True])
async def test_startup_recovers_interrupted_cover_swap(
    tmp_path, monkeypatch, committed
):
    database, library, metadata, path = _volume(tmp_path)
    original = path.read_bytes()
    cover = image_bytes((600, 900))

    def crash(*args):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(library, "_recover_volume_cover", crash)
    if not committed:
        monkeypatch.setattr(database, "record_volume_cover", crash)
    try:
        await metadata.upload_volume_artwork("manga-1", "1", cover)
        assert path.read_bytes() != original
        assert database.get_setting(COVER_PENDING)
        reopened = Database(database.path)
        reopened.initialize()
        restarted = TankarrService(library.settings, reopened, {}, library.komga)
        await restarted.recover_file_quarantines()
        assert (path.read_bytes() != original) == committed
        _check_ledger(reopened, restarted, path)
    finally:
        await metadata.stop()


@pytest.mark.asyncio
async def test_concurrent_saves_never_duplicate_the_cover(tmp_path):
    database, library, metadata, path = _volume(tmp_path)
    pages = _pages(path)
    try:
        images = [image_bytes((400, 600), color=color) for color in ("red", "orange")]
        results = await asyncio.gather(
            *(metadata.upload_volume_artwork("manga-1", "1", image) for image in images)
        )
        assert all(result["library"]["embedded"] == 1 for result in results)
        assert _pages(path) == [images[-1], *pages]
        _check_ledger(database, library, path)
    finally:
        await metadata.stop()


@pytest.mark.asyncio
async def test_do_not_adopt_an_external_change_as_a_cover_update(tmp_path):
    database, _, metadata, path = _volume(tmp_path)
    before = sha256(path)
    with zipfile.ZipFile(path, "a") as book:
        book.writestr("unexpected.txt", "changed")
    modified = sha256(path)
    try:
        saved = await metadata.upload_volume_artwork(
            "manga-1", "1", image_bytes((500, 750))
        )
        assert saved["library"]["embedded"] == 0
        assert saved["library"]["errors"]
        assert sha256(path) == modified
        assert database.get_chapter("volume-1")["library_sha256"] == before
    finally:
        await metadata.stop()
