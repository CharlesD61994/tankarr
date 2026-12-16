from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from PIL import Image

from tankarr.archive import (
    install_atomically,
    package_cbz,
    replace_comic_info,
    stage_volume_cover,
    validate_cbz,
)


def test_package_and_atomically_install_cbz(tmp_path: Path, monkeypatch):
    page_1 = tmp_path / "0001.jpg"
    page_2 = tmp_path / "0002.png"
    page_1.write_bytes(b"fake-jpeg-content")
    page_2.write_bytes(b"fake-png-content")
    manga = {
        "title": "Example Manga",
        "description": "Summary",
        "authors": ["Author"],
        "metadata": {
            "description": "Enriched summary",
            "authors": ["Author"],
            "creators": [
                {"name": "Author", "role": "writer"},
                {"name": "Artist", "role": "penciller"},
            ],
            "publisher": "Example Press",
            "genres": ["Drama"],
            "tags": ["Manga"],
            "year": 2020,
            "chapter_count": 20,
            "volume_count": 3,
            "work_type": "Manga",
            "reading_direction": "RIGHT_TO_LEFT",
        },
    }
    chapter = {
        "title": "Arrival",
        "chapter": "1",
        "volume": "1",
        "language": "en",
        "provider": "mangadex",
        "source_url": "https://example.test/chapter/1",
        "metadata": {"title": "Volume 1", "isbn": "9780000000001"},
    }
    staging = tmp_path / "staging.cbz"
    package_cbz(staging, [page_1, page_2], manga, chapter)
    info = validate_cbz(staging)
    assert info["page_count"] == 2
    assert len(info["sha256"]) == 64
    with ZipFile(staging) as archive:
        comic_info = archive.read("ComicInfo.xml").decode()
        assert "<LanguageISO>en</LanguageISO>" in comic_info
        assert "<Series>Example Manga</Series>" in comic_info
        assert "<Title>Chapter 1</Title>" in comic_info
        assert "A provider-specific title" not in comic_info
        assert "<Publisher>Example Press</Publisher>" in comic_info
        assert "<Manga>YesAndRightToLeft</Manga>" in comic_info

    destination = tmp_path / "library" / "Example Manga" / "Chapter 1 [en].cbz"
    synced_directories: list[Path] = []
    monkeypatch.setattr("tankarr.archive.fsync_directory", synced_directories.append)
    install_atomically(staging, destination)
    assert destination.exists()
    assert validate_cbz(destination)["sha256"] == info["sha256"]
    assert synced_directories == [destination.parent]


def test_atomic_install_verifies_expected_staging_hash(tmp_path: Path):
    source = tmp_path / "source.cbz"
    source.write_bytes(b"prepared archive")
    destination = tmp_path / "library" / "book.cbz"

    with pytest.raises(ValueError, match="changed before publication"):
        install_atomically(source, destination, expected_sha256="0" * 64)

    assert destination.exists() is False
    assert list(destination.parent.glob("*.partial")) == []


def test_replace_comic_info_adopts_page_only_zip_atomically(tmp_path: Path):
    archive_path = tmp_path / "hand-imported.cbz"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("001.jpg", b"page-one")
        archive.writestr("002.png", b"page-two")

    result = replace_comic_info(
        archive_path,
        b"<ComicInfo><Volume>1</Volume></ComicInfo>",
        allow_missing=True,
    )

    assert result["changed"] is True
    assert validate_cbz(archive_path)["page_count"] == 2
    with ZipFile(archive_path) as archive:
        assert (
            archive.read("ComicInfo.xml")
            == b"<ComicInfo><Volume>1</Volume></ComicInfo>"
        )
        assert archive.read("001.jpg") == b"page-one"
        assert archive.read("002.png") == b"page-two"


def test_replace_comic_info_rejects_missing_metadata_by_default(tmp_path: Path):
    archive_path = tmp_path / "untrusted.cbz"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("001.jpg", b"page-one")

    with pytest.raises(ValueError, match="has no ComicInfo"):
        replace_comic_info(archive_path, b"<ComicInfo />")


def _cover_bytes(color: str = "navy") -> bytes:
    output = BytesIO()
    Image.new("RGB", (321, 456), color).save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize(
    "filename,kind,identical,inserted",
    [
        ("0000.jpg", "Story", False, True),
        ("0000.jpg", "FrontCover", False, False),
        ("0000-cover.jpg", "", False, False),
        ("cover.jpg", "", False, False),
        ("0000.png", "", True, False),
    ],
)
def test_stage_volume_cover_preserves_pages_and_annotations(
    tmp_path: Path, filename: str, kind: str, identical: bool, inserted: bool
):
    from tankarr.native_reader import archive_page_names

    path = tmp_path / "book.cbz"
    partial = tmp_path / "new.partial"
    cover = _cover_bytes()
    with ZipFile(path, "w") as book:
        book.comment = b"original"
        book.writestr(
            "ComicInfo.xml",
            f"""<ComicInfo>
          <Title>Custom title</Title><PageCount>3</PageCount><Notes>source</Notes>
          <Extension code="test">keep</Extension><Pages>
          <Page Image="0" Type="{kind}" />
          <Page Image="2" Bookmark="special" Type="Story"/>
          </Pages></ComicInfo>""",
        )
        book.writestr(filename, cover if identical else b"first")
        book.writestr("2.jpg", b"second")
        book.writestr("10.jpg", b"third")
        book.writestr("extras/source.txt", b"provenance")
    original = path.read_bytes()
    result = stage_volume_cover(path, partial, cover)
    assert path.read_bytes() == original
    assert result == {**validate_cbz(partial), "inserted": inserted}
    with ZipFile(partial) as book:
        names = archive_page_names(book)
        assert names[0] == "0-cover.png"
        assert [book.read(name) for name in names] == [
            cover,
            *([b"first"] if inserted else []),
            b"second",
            b"third",
        ]
        assert book.comment == b"original"
        assert book.read("extras/source.txt") == b"provenance"
        root = ET.fromstring(book.read("ComicInfo.xml"))
        assert root.findtext("Title") == "Custom title"
        assert root.findtext("Notes") == "source"
        assert root.findtext("Extension[@code='test']") == "keep"
        assert root.findtext("PageCount") == str(len(names))
        assert root.find("Pages/Page[@Image='0']").attrib["Type"] == "FrontCover"
        assert root.find("Pages/Page[@Bookmark='special']").attrib["Image"] == str(
            2 + inserted
        )
    assert stage_volume_cover(partial, tmp_path / "repeat", cover) is None
    again = tmp_path / "again"
    updated = stage_volume_cover(partial, again, _cover_bytes("red"))
    assert updated["page_count"] == len(names)
    assert not updated["inserted"]


@pytest.mark.parametrize(
    "xml", [b"<broken>", b'<ComicInfo><Pages><Page Image="99"/></Pages></ComicInfo>']
)
def test_cover_rejects_invalid_metadata_without_overwrite(tmp_path: Path, xml: bytes):
    path = tmp_path / "book.cbz"
    with ZipFile(path, "w") as book:
        book.writestr("ComicInfo.xml", xml)
        book.writestr("1.jpg", b"page")
    original = path.read_bytes()
    with pytest.raises((ET.ParseError, ValueError)):
        stage_volume_cover(path, tmp_path / "partial", _cover_bytes())
    assert path.read_bytes() == original
