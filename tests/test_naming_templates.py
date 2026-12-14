from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

import pytest
from pydantic import ValidationError

from tankarr.archive import sha256
from tankarr.config import Settings
from tankarr.naming import (
    NamingTemplates,
    chapter_filename,
    final_library_path,
    series_directory_name,
    validate_template,
)
from tankarr.readers import resolve_reader_link, template_url
from tankarr.service import LibraryRenameError
from tests.test_organization import add_legacy_download, chapter, make_service, manga

MANGA = {"id": "m1", "title": "Example Series", "authors": ["Example Author"]}
VOLUME = {
    "id": "v",
    "volume": "7",
    "chapter": None,
    "language": "en",
    "provider": "local",
}
CHAPTER = {"id": "c", "volume": None, "chapter": "12.5", "language": "en"}
BOTH = {"id": "b", "volume": "2", "chapter": "9", "language": "en"}
CUSTOM = NamingTemplates(
    folder="{Series}", file="{Series} {Volume} {Chapter} ({Language})"
)


@pytest.mark.parametrize("item", [VOLUME, CHAPTER, BOTH])
def test_default_templates_keep_naming_v2_byte_for_byte(item):
    root = Path("/library")
    assert final_library_path(root, MANGA, item, NamingTemplates()) == (
        final_library_path(root, MANGA, item)
    )


def test_custom_templates_drop_empty_tokens_without_gaps():
    assert series_directory_name(MANGA, CUSTOM) == "Example Series"
    assert (
        chapter_filename(MANGA, VOLUME, "en", CUSTOM) == "Example Series v007 (en).cbz"
    )
    assert chapter_filename(MANGA, CHAPTER, "en", CUSTOM) == (
        "Example Series c012.5 (en).cbz"
    )
    assert chapter_filename(MANGA, BOTH, "en", CUSTOM) == (
        "Example Series v002 c009 (en).cbz"
    )


def test_empty_bracketed_token_is_removed():
    naming = NamingTemplates(file="{Series} [{Volume}] [{Chapter}] {Language}")
    assert chapter_filename(MANGA, CHAPTER, "en", naming) == (
        "Example Series [c012.5] en.cbz"
    )


def test_long_names_keep_every_identifying_token():
    long = {**MANGA, "title": "T" * 400, "authors": ["A" * 400]}
    naming = NamingTemplates(
        folder="{Authors} - {Series}",
        file="{Series} - {Volume} - {Chapter} - {Language} - " + "x" * 10,
    )
    name = chapter_filename(long, BOTH, "en", naming)
    assert len(name.encode()) <= 255
    assert "v002" in name and "c009" in name and " en " in name
    assert len(series_directory_name(long, naming).encode()) <= 240


@pytest.mark.parametrize(
    ("template", "kind", "message"),
    [
        ("{Series} {Volume}", "file", "must contain {Chapter}, {Language}"),
        ("{Volume} {Chapter}", "folder", "Unknown folder template token"),
        ("{Authors}", "folder", "must contain {Series}"),
        ("{Series}/{Volume} {Chapter} {Language}", "file", "not allowed"),
        ("{Series {Volume} {Chapter} {Language}", "file", "not allowed"),
        ("{Volume} {Chapter} {Language} {Volume}", "file", "only once"),
        ("{Volume} {Chapter} {Language} " + "x" * 41, "file", "limited to 40"),
        ("{Authors} {Series}", "file", "Unknown file template token: {Authors}"),
    ],
)
def test_invalid_templates_are_refused(template, kind, message):
    with pytest.raises(
        ValueError, match=message.replace("{", r"\{").replace("}", r"\}")
    ):
        validate_template(template, kind=kind)


def test_settings_refuse_an_invalid_template(tmp_path):
    with pytest.raises(ValidationError):
        Settings(data_dir=tmp_path, library_file_template="{Series}")


def test_reader_folder_placeholder_follows_the_folder_template():
    url = template_url("https://reader.example/{folder}", MANGA, CUSTOM)
    assert url == "https://reader.example/Example%20Series"


SERIES_ONLY = ("{Series}", "{Series} {Volume} {Chapter} {Language}")


def configure(service, folder: str, file: str) -> None:
    service.settings.library_folder_template = folder
    service.settings.library_file_template = file


def with_artwork(destination: Path) -> None:
    destination.with_suffix(".jpg").write_bytes(b"poster")
    (destination.parent / "cover.jpg").write_bytes(b"cover")


def assert_untouched(database, chapter_id: str, destination: Path) -> None:
    assert destination.read_bytes() == b"tracked archive"
    assert destination.with_suffix(".jpg").read_bytes() == b"poster"
    assert (destination.parent / "cover.jpg").read_bytes() == b"cover"
    assert database.get_chapter(chapter_id)["library_path"] == str(destination)


async def organized(tmp_path):
    database, service, _komga = make_service(tmp_path)
    _manga, chapter_data, _old, destination = add_legacy_download(database, service)
    await service.organize_library()
    assert destination.exists()
    with_artwork(destination)
    return database, service, chapter_data, destination


@pytest.mark.asyncio
async def test_a_template_change_alone_renames_nothing(tmp_path):
    database, service, chapter_data, destination = await organized(tmp_path)
    configure(service, *SERIES_ONLY)

    result = await service.organize_library()

    assert result["organization_blocked"] is False
    assert result["naming_change_pending"] is True
    assert_untouched(database, chapter_data["id"], destination)


@pytest.mark.asyncio
async def test_preview_lists_book_and_artwork_moves_then_apply_moves_them(tmp_path):
    database, service, chapter_data, destination = await organized(tmp_path)
    configure(service, *SERIES_ONLY)
    moved = (
        service.settings.library_dir
        / "Example Series"
        / "Example Series v001 c001 en.cbz"
    )

    preview = await service.rename_library()

    assert preview["dry_run"] is True
    assert preview["organization_blocked"] is False
    assert preview["naming_change_pending"] is True
    assert preview["proposed_moves"] == [
        {
            "chapter_id": chapter_data["id"],
            "path": str(destination),
            "destination": str(moved),
        }
    ]
    artwork = {
        (action["path"], action["destination"])
        for action in preview["actions"]
        if action["kind"] == "artwork"
    }
    assert artwork == {
        (str(destination.with_suffix(".jpg")), str(moved.with_suffix(".jpg"))),
        (str(destination.parent / "cover.jpg"), str(moved.parent / "cover.jpg")),
    }
    assert_untouched(database, chapter_data["id"], destination)

    result = await service.rename_library(snapshot=preview["snapshot"])

    assert result["moved"] == 1
    assert moved.read_bytes() == b"tracked archive"
    assert moved.with_suffix(".jpg").read_bytes() == b"poster"
    assert (moved.parent / "cover.jpg").read_bytes() == b"cover"
    assert not destination.parent.exists()
    assert database.get_chapter(chapter_data["id"])["library_path"] == str(moved)
    assert result["naming_format"] == (
        "{Series}/{Series} {Volume} {Chapter} {Language}.cbz"
    )
    assert result["naming_change_pending"] is False
    # Later startups keep the new layout.
    again = await service.organize_library()
    assert again["organization_blocked"] is False
    assert moved.exists()


@pytest.mark.asyncio
async def test_apply_refuses_a_stale_preview(tmp_path):
    database, service, chapter_data, destination = await organized(tmp_path)
    configure(service, *SERIES_ONLY)
    preview = await service.rename_library()
    configure(service, "{Series}", "{Volume} {Chapter} {Language}")

    with pytest.raises(ValueError, match="stale"):
        await service.rename_library(snapshot=preview["snapshot"])
    assert_untouched(database, chapter_data["id"], destination)


@pytest.mark.asyncio
async def test_two_series_sharing_a_folder_are_a_collision(tmp_path):
    database, service, chapter_data, destination = await organized(tmp_path)
    other = {**manga(authors=["Other Author"]), "id": "manga-2"}
    database.upsert_manga(other, "en", "none")
    other_chapter = {**chapter(), "id": "chapter-2", "manga_id": "manga-2"}
    database.upsert_chapters("manga-2", [other_chapter])
    other_path = final_library_path(service.settings.library_dir, other, other_chapter)
    other_path.parent.mkdir(parents=True)
    other_path.write_bytes(b"other archive")
    (other_path.parent / "cover.jpg").write_bytes(b"other cover")
    database.mark_chapter_downloaded("chapter-2", other_path, sha256(other_path))
    configure(service, *SERIES_ONLY)

    preview = await service.rename_library()

    assert preview["organization_blocked"] is True
    assert any(
        "manga-1, manga-2 would share the folder" in warning
        for warning in preview["warnings"]
    )
    assert len(preview["proposed_moves"]) == 2
    with pytest.raises(ValueError):
        await service.rename_library(snapshot=preview.get("snapshot") or "x")
    assert_untouched(database, chapter_data["id"], destination)
    assert other_path.read_bytes() == b"other archive"
    assert (other_path.parent / "cover.jpg").read_bytes() == b"other cover"


@pytest.mark.asyncio
async def test_an_existing_destination_is_a_collision(tmp_path):
    database, service, chapter_data, destination = await organized(tmp_path)
    configure(service, *SERIES_ONLY)
    taken = (
        service.settings.library_dir
        / "Example Series"
        / "Example Series v001 c001 en.cbz"
    )
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"someone else's file")

    preview = await service.rename_library()

    assert preview["organization_blocked"] is True
    assert any("Refusing to overwrite" in w for w in preview["warnings"])
    assert preview["proposed_moves"][0]["destination"] == str(taken)
    with pytest.raises(ValueError):
        await service.rename_library(snapshot=preview.get("snapshot") or "x")
    assert taken.read_bytes() == b"someone else's file"
    assert_untouched(database, chapter_data["id"], destination)


@pytest.mark.asyncio
async def test_an_existing_artwork_destination_is_a_collision(tmp_path):
    database, service, chapter_data, destination = await organized(tmp_path)
    configure(service, *SERIES_ONLY)
    cover = service.settings.library_dir / "Example Series" / "cover.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(b"stray cover")

    preview = await service.rename_library()

    assert preview["organization_blocked"] is True
    assert any("Artwork collision" in w for w in preview["warnings"])
    assert cover.read_bytes() == b"stray cover"
    assert_untouched(database, chapter_data["id"], destination)


@pytest.mark.asyncio
async def test_an_artwork_failure_rolls_back_and_the_rename_can_be_retried(
    tmp_path, monkeypatch
):
    database, service, chapter_data, destination = await organized(tmp_path)
    configure(service, *SERIES_ONLY)
    preview = await service.rename_library()
    real_move = service._move_series_sidecars

    def failing_move(pairs):
        # The books have moved; moving their artwork fails. The rollback
        # pass has no artwork to move back.
        if pairs:
            raise OSError("disk full")
        return []

    monkeypatch.setattr(service, "_move_series_sidecars", failing_move)

    with pytest.raises(LibraryRenameError, match="rolled back"):
        await service.rename_library(snapshot=preview["snapshot"])

    assert_untouched(database, chapter_data["id"], destination)
    assert not (service.settings.library_dir / "Example Series").exists()
    assert service.last_library_organization["organization_blocked"] is False
    assert service._naming().is_default

    monkeypatch.setattr(service, "_move_series_sidecars", real_move)
    retry = await service.rename_library()
    result = await service.rename_library(snapshot=retry["snapshot"])
    moved = (
        service.settings.library_dir
        / "Example Series"
        / "Example Series v001 c001 en.cbz"
    )
    assert result["moved"] == 1
    assert moved.with_suffix(".jpg").read_bytes() == b"poster"
    assert (moved.parent / "cover.jpg").read_bytes() == b"cover"


@pytest.mark.asyncio
async def test_a_new_library_takes_the_configured_templates(tmp_path):
    database, service, _komga = make_service(tmp_path)
    configure(service, *SERIES_ONLY)
    assert service._naming() == NamingTemplates(*SERIES_ONLY)
    assert database.get_setting("__library_naming_templates") is None

    await service.organize_library()

    assert database.get_setting("__library_naming_templates") == (
        NamingTemplates(*SERIES_ONLY).stamp
    )


@pytest.mark.asyncio
async def test_reader_follows_the_applied_folder_only(tmp_path):
    db, service, ch, path = await organized(tmp_path)
    service.settings.reader_kind = "url"
    service.settings.reader_series_url_template = "https://reader.example/{folder}"
    configure(service, *SERIES_ONLY)
    preview = await service.rename_library()

    async def current_url():
        link = await resolve_reader_link(service.settings, db, None, ch["manga_id"])
        return unquote(link["url"])

    assert await current_url() == f"https://reader.example/{path.parent.name}"
    await service.rename_library(snapshot=preview["snapshot"])
    assert await current_url() == "https://reader.example/Example Series"


@pytest.mark.asyncio
@pytest.mark.parametrize("cover", [True, False])
async def test_changed_artwork_invalidates_preview(tmp_path, cover):
    db, service, ch, path = await organized(tmp_path)
    configure(service, *SERIES_ONLY)
    preview = await service.rename_library()
    artwork = path.parent / "cover.jpg" if cover else path.with_suffix(".jpg")
    artwork.write_bytes(b"changed after preview")

    with pytest.raises(ValueError, match="stale"):
        await service.rename_library(snapshot=preview["snapshot"])
    assert artwork.read_bytes() == b"changed after preview"
    assert path.is_file()
    assert db.get_chapter(ch["id"])["library_path"] == str(path)
