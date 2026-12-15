import io
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from PIL import Image

from tankarr.archive import replace_comic_info, sha256
from tankarr.cover_routes import Covers
from tankarr.cover_search import Catalogue, Edition, Options, best, inspect_image, match
from tankarr.metadata.service import MetadataService
from tankarr.portable import edit, owned
from tankarr.service import TankarrService
from tests.test_assemble import complete_book as complete_book

ISBN = "9780306406157"


def picture(w=800, h=1200):
    out = io.BytesIO()
    Image.effect_noise((w, h), 65).save(out, "JPEG", quality=94)
    return out.getvalue()


def row():
    return dict(
        title="Example, Vol. 12",
        language="en",
        publisher="Example Press",
        isbn=ISBN,
        date="2025",
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(language="ja"),
        dict(language="fr"),
        dict(title="Example, Vol. 11"),
        dict(title="Example Omnibus Vol. 12"),
        dict(title="Example Collector Vol. 12"),
        dict(publisher="Other"),
        dict(isbn=""),
        dict(date="2023"),
    ],
)
def test_ambiguity(change):
    assert not match(
        {**row(), **change},
        ["Example"],
        "12",
        Edition(publisher="Example Press"),
        dict(isbn=ISBN, release_date="2025-05"),
    )


def test_resolution():
    def candidate(w, h):
        return dict(**inspect_image(picture(w, h), Options()), verified=True, isbn=ISBN)

    small = candidate(799, 1200)
    assert small["width"] == 799 and not best([small])
    normal = candidate(800, 1200)
    large = candidate(1600, 2400)
    large["visual"] = normal["visual"]
    assert best([normal, large]) == large
    assert best([normal, {**large, "verified": False}]) == normal
    assert best([normal, {**large, "isbn": "other"}]) is None
    assert best([]) is None


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "book.cbz"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("0001.jpg", b"original")
        z.writestr("0002.png", b"second")
        z.writestr(
            "ComicInfo.xml",
            b'<ComicInfo><Unknown>keep</Unknown><Pages><Page Image="1" Bookmark="chapter"/></Pages></ComicInfo>',
        )
    return path


def test_roundtrip(book):
    original = TankarrService._local_cbz_content_sha256(book)
    first = picture()
    second = picture(850)
    digests = []
    for data in (first, first, second):
        edit(book, data, sha256(book), digests.append)
        assert digests[-1] == sha256(book)
        with zipfile.ZipFile(book) as z:
            assert z.read(z.namelist()[0]) == data
            assert len(z.namelist()) == 4
            xml = ET.fromstring(z.read("ComicInfo.xml"))
            assert xml.findtext("PageCount") == "3"
            assert xml.find("Pages/Page[@Bookmark]").get("Image") == "2"
        assert TankarrService._local_cbz_content_sha256(book) == original
    replace_comic_info(
        book, b"<ComicInfo><PageCount>3</PageCount><Title>New</Title></ComicInfo>"
    )
    edit(book, None, sha256(book), digests.append)
    with zipfile.ZipFile(book) as z:
        assert not owned(z)
        assert [z.read(i) for i in z.namelist()[:2]] == [b"original", b"second"]
        xml = ET.fromstring(z.read("ComicInfo.xml"))
        assert xml.findtext("PageCount") == "2" and xml.findtext("Unknown") == "keep"
        assert xml.find("Pages/Page").get("Image") == "1"


def test_rollback(book):
    before = book.read_bytes()

    def fail(_):
        raise RuntimeError

    with pytest.raises(RuntimeError):
        edit(book, picture(), sha256(book), fail)
    assert book.read_bytes() == before


def test_unmarked_collision(book):
    with zipfile.ZipFile(book, "a") as z:
        z.writestr("000000.jpg", b"mine")
    before = book.read_bytes()
    with pytest.raises(ValueError):
        edit(book, picture(), sha256(book), print)
    assert book.read_bytes() == before


@pytest.mark.asyncio
async def test_unavailable(monkeypatch):
    c = Catalogue()

    async def offline(*args):
        raise OSError

    monkeypatch.setattr(c, "fetch", offline)
    assert await c.search(["Example"], "12", Edition(), {}, Options()) == (
        [],
        ["Google Books", "Open Library"],
    )


@pytest.mark.asyncio
async def test_automatic(complete_book, monkeypatch):
    db, service, assembler, _ = complete_book
    meta = MetadataService(service.settings, db, None, {}, [])
    covers = service.covers = Covers(service, meta)
    db.save_setting(
        "covers.options",
        Options(
            automatic=True,
            assembly=True,
            embed=True,
            publisher="Example Press",
            providers=["Google Books"],
        ).model_dump_json(),
    )
    db.save_volume_metadata("manga-1", "12", dict(isbn=ISBN))
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    image = picture()

    async def records(*args):
        yield dict(**row(), url="fixture")

    async def fetch(*args):
        covers.catalogue.cache["fixture"] = (time.monotonic() + 60, image)
        return image

    monkeypatch.setattr(covers.catalogue, "records", records)
    monkeypatch.setattr(covers.catalogue, "fetch", fetch)
    preview = assembler.preview("manga-1", "12")
    result = await assembler.assemble("manga-1", "12", preview["confirmation_snapshot"])
    if result["cover_status"] == "failed":
        await covers.apply("manga-1", "12", "auto")
    assert result["cover_status"] == "embedded"
    path = Path(result["path"])
    chapter = db.get_chapter(result["chapter"]["id"])
    assert chapter["library_sha256"] == sha256(path)
    assert service._local_cbz_content_sha256(path) == chapter["local_import_sha256"]
    with zipfile.ZipFile(path) as z:
        assert z.read(owned(z)) == image
    assert await covers.apply("manga-1", "12", "auto") == "protected"


@pytest.mark.asyncio
async def test_manual_and_rollback(complete_book, monkeypatch):
    db, service, assembler, _ = complete_book
    meta = MetadataService(service.settings, db, None, {}, [])
    covers = service.covers = Covers(service, meta)
    preview = assembler.preview("manga-1", "12")
    result = await assembler.assemble("manga-1", "12", preview["confirmation_snapshot"])
    assert result["cover_status"] == "disabled"
    path = Path(result["path"])
    raw = picture(1300, 1960)
    await meta.upload_volume_artwork("manga-1", "12", raw)
    assert await covers.apply("manga-1", "12", "auto") == "protected"
    before = path.read_bytes()
    previous = path.with_suffix(".jpg").read_bytes()
    replacement = picture()
    covers.catalogue.cache["fixture"] = (time.monotonic() + 60, replacement)
    db.save_setting("covers.options", Options(embed=True).model_dump_json())

    def fail(*args):
        raise OSError("disk")

    with monkeypatch.context() as patch:
        patch.setattr(db, "mark_chapter_downloaded", fail)
        with pytest.raises(OSError):
            await covers.apply(
                "manga-1",
                "12",
                "select",
                inspect_image(replacement, Options())["digest"],
            )
    assert (
        path.read_bytes() == before
        and path.with_suffix(".jpg").read_bytes() == previous
    )
    await covers.apply("manga-1", "12", "embed")
    with zipfile.ZipFile(path) as z:
        assert z.read(owned(z)) == raw
    assert db.get_chapter(result["chapter"]["id"])["pages"] == 7
    await covers.apply("manga-1", "12", "restore")
    assert db.get_chapter(result["chapter"]["id"])["pages"] == 6


@pytest.mark.asyncio
async def test_provider_details(monkeypatch):
    import json

    c = Catalogue()
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    data = picture()

    async def fetch(url, params=None):
        if "googleapis" in url:
            return json.dumps(
                {
                    "items": [
                        {
                            "volumeInfo": {
                                "title": "Example Vol. 12",
                                "publisher": "Example Press",
                                "language": "en",
                                "industryIdentifiers": [
                                    {"type": "ISBN_13", "identifier": ISBN}
                                ],
                                "imageLinks": {
                                    "thumbnail": "https://books.google.com/small",
                                    "large": "https://books.google.com/full",
                                },
                            }
                        }
                    ]
                }
            ).encode()
        if "search.json" in url:
            return b'{"docs":[]}'
        if "api/books" in url:
            return json.dumps(
                {
                    "ISBN:" + ISBN: {
                        "details": {
                            "title": "Example Vol. 12",
                            "publishers": ["Example Press"],
                            "languages": [{"key": "/languages/eng"}],
                            "isbn_13": [ISBN],
                            "covers": [4],
                        }
                    }
                }
            ).encode()
        assert url.endswith(("/full", "4-L.jpg?default=false"))
        return data

    monkeypatch.setattr(c, "fetch", fetch)
    rows, errors = await c.search(
        ["Example"],
        "12",
        Edition(publisher="Example Press"),
        dict(isbn=ISBN),
        Options(),
    )
    assert not errors and len(rows) == 2 and all(r["verified"] for r in rows)
    assert best(rows)["provider"] == "Google Books"


def test_settings_api(tmp_path):
    from fastapi.testclient import TestClient

    from tankarr.app import create_app
    from tankarr.config import Settings
    from tests.test_deletion import manga, provision_library_identity

    settings = Settings(
        data_dir=tmp_path / "data",
        library_dir=tmp_path / "library",
        reader_kind="none",
        auth_required=False,
    )
    provision_library_identity(settings)
    app = create_app(settings)
    app.state.database.upsert_manga(manga(), "en", "none")
    client = TestClient(app)
    url = "/api/manga/manga-1/covers"
    initial = client.post(url, json={"action": "status"}).json()
    assert not initial["options"]["embed"]
    initial["edition"]["publisher"] = "Example Press"
    body = {**initial, "action": "save"}
    assert client.post(url, json=body).status_code == 200
    assert (
        client.post(url, json={"action": "status"}).json()["edition"]["publisher"]
        == "Example Press"
    )
    body["options"]["minimum"] = [0, -1]
    assert client.post(url, json=body).status_code == 409
    client.close()


@pytest.mark.asyncio
async def test_batch(complete_book, monkeypatch):
    db, service, _, _ = complete_book
    covers = Covers(service, MetadataService(service.settings, db, None, {}, []))
    db.save_setting("covers.options", Options(batch=True).model_dump_json())

    async def apply(mid, vol, action):
        if vol == "2":
            raise OSError
        return "missing"

    monkeypatch.setattr(covers, "apply", apply)
    await covers.run("manga-1", ["1", "2", "3"])
    assert covers.history("manga-1")[0]["results"] == {
        "1": "missing",
        "2": "failed",
        "3": "missing",
    }


def test_watermark(monkeypatch):
    from types import SimpleNamespace

    from tankarr.cover_search import watermark_warning

    monkeypatch.setattr("tankarr.cover_search.shutil.which", lambda _: "tesseract")
    monkeypatch.setattr(
        "tankarr.cover_search.subprocess.run",
        lambda *a, **k: SimpleNamespace(stdout=b"SAMPLE PREVIEW"),
    )
    assert watermark_warning(picture()) == "possible watermark"


def test_blurry():
    out = io.BytesIO()
    Image.new("RGB", (800, 1200), "gray").save(out, "PNG")
    info = inspect_image(out.getvalue(), Options())
    assert "low detail" in info["defects"]
    assert not best([{**info, "verified": True, "isbn": ISBN}])


@pytest.mark.asyncio
async def test_assembly_survives_search_failure(complete_book, monkeypatch):
    db, service, assembler, _ = complete_book
    covers = service.covers = Covers(
        service, MetadataService(service.settings, db, None, {}, [])
    )
    db.save_setting(
        "covers.options",
        Options(automatic=True, assembly=True, embed=True).model_dump_json(),
    )

    async def unavailable(*args):
        raise TimeoutError

    monkeypatch.setattr(covers, "search", unavailable)
    preview = assembler.preview("manga-1", "12")
    result = await assembler.assemble("manga-1", "12", preview["confirmation_snapshot"])
    assert result["cover_status"] == "failed"
    with zipfile.ZipFile(result["path"]) as z:
        assert not owned(z)
        assert ET.fromstring(z.read("ComicInfo.xml")).findtext("PageCount") == "6"


def test_legacy_without_xml(tmp_path):
    path = tmp_path / "legacy.cbz"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("1.jpg", b"page")
    edit(
        path,
        picture(),
        sha256(path),
        lambda _: None,
        lambda _: b"<ComicInfo><Series>Legacy</Series></ComicInfo>",
    )
    with zipfile.ZipFile(path) as z:
        assert z.read("1.jpg") == b"page"
        assert ET.fromstring(z.read("ComicInfo.xml")).findtext("Series") == "Legacy"


def test_front_cover_type_and_metadata_refresh(book):
    replace_comic_info(
        book,
        b'<ComicInfo><Pages><Page Image="0" Type="FrontCover" Bookmark="original"/></Pages></ComicInfo>',
    )
    edit(book, picture(), sha256(book), lambda _: None)
    replace_comic_info(book, b"<ComicInfo><PageCount>99</PageCount></ComicInfo>")
    with zipfile.ZipFile(book) as z:
        assert owned(z).filename == z.namelist()[0]
        root = ET.fromstring(z.read("ComicInfo.xml"))
        assert root.findtext("PageCount") == "3"
        assert [
            p.get("Image") for p in root.findall("Pages/Page[@Type='FrontCover']")
        ] == ["0"]
    edit(book, None, sha256(book), lambda _: None)
    with zipfile.ZipFile(book) as z:
        assert ET.fromstring(z.read("ComicInfo.xml")).find("Pages/Page").attrib == dict(
            Image="0", Type="FrontCover", Bookmark="original"
        )


@pytest.mark.parametrize("stage", ["before", "after", "external"])
async def test_interrupted_transaction(complete_book, monkeypatch, stage):
    from tankarr import cover_journal

    db, service, assembler, _ = complete_book
    covers = Covers(service, MetadataService(service.settings, db, None, {}, []))
    result = await assembler.assemble(
        "manga-1", "12", assembler.preview("manga-1", "12")["confirmation_snapshot"]
    )
    path = Path(result["path"])
    poster = path.with_suffix(".jpg")
    poster.write_bytes(b"previous")
    original = sha256(path)
    image = picture()
    covers.catalogue.cache["fixture"] = (time.monotonic() + 60, image)
    db.save_setting("covers.options", Options(embed=True).model_dump_json())

    def interrupted(*args, **kwargs):
        raise RuntimeError("power loss")

    with monkeypatch.context() as patch:
        # Simulate process death by suppressing both normal cleanup and exception recovery.
        patch.setattr(cover_journal, "finish", interrupted)
        if stage != "after":
            patch.setattr(db, "mark_chapter_downloaded", interrupted)
        with pytest.raises(RuntimeError, match="power loss"):
            await covers.apply(
                "manga-1", "12", "select", inspect_image(image, Options())["digest"]
            )
    assert sha256(path) != original and poster.read_bytes() != b"previous"
    db.close()
    if stage == "external":
        path.write_bytes(b"external change")
        with pytest.raises(ValueError, match="Unexpected file"):
            cover_journal.recover(service)
        assert path.read_bytes() == b"external change"
        assert list(path.parent.glob(".*.book.rollback"))
        return
    await service.recover_file_quarantines()
    cover_journal.recover(service)
    assert (sha256(path) == original) == (stage == "before")
    assert (poster.read_bytes() == b"previous") == (stage == "before")
    assert db.get_chapter(result["chapter"]["id"])["library_sha256"] == sha256(path)
    assert not list(path.parent.glob(".*.rollback"))


async def test_concurrent_embed_and_refresh(complete_book):
    import asyncio

    db, service, assembler, _ = complete_book
    meta = MetadataService(service.settings, db, None, {}, [])
    covers = Covers(service, meta)
    result = await assembler.assemble(
        "manga-1", "12", assembler.preview("manga-1", "12")["confirmation_snapshot"]
    )
    image = picture()
    await meta.upload_volume_artwork("manga-1", "12", image)
    await asyncio.gather(
        covers.apply("manga-1", "12", "embed"),
        service.publish_metadata_to_library("manga-1"),
        covers.apply("manga-1", "12", "embed"),
    )
    path = Path(result["path"])
    with zipfile.ZipFile(path) as z:
        assert z.read(owned(z)) == image and z.testzip() is None
        assert ET.fromstring(z.read("ComicInfo.xml")).findtext("PageCount") == "7"
    assert db.get_chapter(result["chapter"]["id"])["library_sha256"] == sha256(path)


async def test_original_identity_and_bookmark_survive_roundtrip(complete_book):
    import hashlib

    from tankarr.portable import save_original

    db, service, assembler, _ = complete_book
    meta = MetadataService(service.settings, db, None, {}, [])
    covers = Covers(service, meta)
    result = await assembler.assemble(
        "manga-1", "12", assembler.preview("manga-1", "12")["confirmation_snapshot"]
    )
    path = Path(result["path"])
    db.save_reader_bookmark("manga-1", result["chapter"]["id"], page_index=3)
    raw = picture()
    other = raw + b"extra"
    assert (
        meta.artwork.prepare_bytes(raw)["content"]
        == meta.artwork.prepare_bytes(other)["content"]
    )
    await meta.upload_volume_artwork("manga-1", "12", raw)
    save_original(meta.settings, other)
    await covers.apply("manga-1", "12", "embed")
    with zipfile.ZipFile(path) as z:
        assert z.read(owned(z)) == raw
    assert db.reader_bookmark("manga-1")["page_index"] == 4
    await covers.apply("manga-1", "12", "restore")
    assert db.reader_bookmark("manga-1")["page_index"] == 3
    before = sha256(path)
    (
        meta.settings.data_dir / "cover-originals" / hashlib.sha256(raw).hexdigest()
    ).write_bytes(other)
    with pytest.raises(ValueError, match="changed"):
        await covers.apply("manga-1", "12", "embed")
    assert sha256(path) == before


def test_numeric_zero_page_collision(book):
    with zipfile.ZipFile(book, "a") as z:
        z.writestr("000000.png", b"my cover")
    before = sha256(book)
    with pytest.raises(ValueError, match="sort cover"):
        edit(book, picture(), before, lambda _: None)
    assert sha256(book) == before


def test_replace_first_and_restore_without_duplicate(book):
    from tankarr.existing_cover import existing

    first = picture(500, 750)
    better = picture()
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("0001.jpg", first)
        z.writestr("0002.jpg", b"story")
        z.writestr(
            "ComicInfo.xml",
            '<ComicInfo><Pages><Page Image="0" Type="FrontCover" Bookmark="first"/></Pages></ComicInfo>',
        )
    fingerprint = TankarrService._local_cbz_content_sha256(book)
    assert existing(book, Options(), first)["exact"]
    edit(book, better, sha256(book), lambda _: None, replace_first=True)
    assert fingerprint == TankarrService._local_cbz_content_sha256(book)
    with zipfile.ZipFile(book) as z:
        assert z.read(owned(z)) == better
        assert len([n for n in z.namelist() if n.endswith(".jpg")]) == 2
        assert ET.fromstring(z.read("ComicInfo.xml")).findtext("PageCount") == "2"
    edit(book, None, sha256(book), lambda _: None)
    with zipfile.ZipFile(book) as z:
        assert z.read("0001.jpg") == first and z.read("0002.jpg") == b"story"
        assert b'Bookmark="first"' in z.read("ComicInfo.xml")


@pytest.mark.asyncio
async def test_approve_first_page_without_rewriting(complete_book):
    db, service, assembler, _ = complete_book
    mid = "manga-1"
    result = await assembler.assemble(
        mid, "12", assembler.preview(mid, "12")["confirmation_snapshot"]
    )
    path = Path(result["path"])
    with zipfile.ZipFile(path) as z:
        items = [(i.filename, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(path, "w") as z:
        for name, data in items:
            z.writestr(name, picture() if name != "ComicInfo.xml" else data)
    digest = sha256(path)
    db.mark_chapter_downloaded(result["chapter"]["id"], path, digest)
    meta = MetadataService(service.settings, db, None, {}, [])
    covers = Covers(service, meta)
    state = covers.state(mid, "12")
    assert not state["ready"]
    assert (
        await covers.apply(mid, "12", "approve", state["first"]["digest"])
        == "Existing cover manually approved"
    )
    db.close()
    covers = Covers(service, meta)
    assert covers.summary(mid)["12"]["verified"]
    assert not covers.state(mid, "12")["embedded"]["verified"]
    assert await covers.apply(mid, "12", "auto") == "protected"
    assert sha256(path) == digest
    state = covers.state(mid, "12")
    with pytest.raises(ValueError, match="Refresh"):
        await covers.apply(mid, "12", "unapprove", "stale")
    assert covers.summary(mid)["12"]["approved"]
    assert (
        await covers.apply(mid, "12", "unapprove", state["first"]["digest"])
        == "Manual review required"
    )
    assert not covers.summary(mid)["12"]["verified"]
    assert not covers.state(mid, "12")["embedded"]
    assert sha256(path) == digest


@pytest.mark.parametrize(
    "lang,volume,verified", [("ja", "1", False), ("en", "2", False), ("en", "1", True)]
)
def test_recompressed_front_requires_matching_edition(book, lang, volume, verified):
    from PIL import ImageDraw

    from tankarr.existing_cover import compatible, existing

    image = Image.new("RGB", (1200, 1800), "red")
    draw = ImageDraw.Draw(image)
    for i in range(20):
        draw.ellipse(
            (i * 28, i * 40, 1200 - i * 28, 1800 - i * 40),
            fill="black" if i % 2 else "white",
        )
    full = io.BytesIO()
    small = io.BytesIO()
    image.save(full, "JPEG", quality=95)
    image.resize((600, 900)).save(small, "JPEG", quality=85)
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("1.jpg", small.getvalue())
        z.writestr(
            "ComicInfo.xml",
            f"<ComicInfo><Series>Example</Series><LanguageISO>{lang}</LanguageISO><Number>{volume}</Number><GTIN>{ISBN}</GTIN></ComicInfo>",
        )
    current = existing(book, Options(), full.getvalue())
    assert current["similar"] and not current["exact"] and current["level"] == 0
    assert compatible(current, row(), ["Example"], "1") == verified



@pytest.mark.parametrize("edition_ok", [True, False])
def test_small_reference_never_replaces_existing_cover(book, edition_ok):
    from PIL import ImageDraw

    from tankarr.existing_cover import matching_reference

    image = Image.new("RGB", (1200, 1800), "red")
    draw = ImageDraw.Draw(image)
    for i in range(20):
        draw.ellipse(
            (i * 28, i * 40, 1200 - i * 28, 1800 - i * 40),
            fill="black" if i % 2 else "white",
        )
    full = io.BytesIO()
    small = io.BytesIO()
    image.save(full, "JPEG", quality=95)
    image.resize((333, 500)).save(small, "JPEG", quality=95)
    options = Options()
    reference = {
        **row(),
        **inspect_image(small.getvalue(), options),
        "verified": True,
    }
    assert reference["level"] == 0 and not best([reference])
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("1.jpg", full.getvalue())
        language = "en" if edition_ok else "ja"
        z.writestr(
            "ComicInfo.xml",
            f"<ComicInfo><Series>Example</Series><LanguageISO>{language}</LanguageISO>"
            f"<Number>12</Number><GTIN>{ISBN}</GTIN></ComicInfo>",
        )
    before = sha256(book)
    matched = matching_reference(
        book, options, [reference], ["Example"], "12", lambda _: small.getvalue()
    )
    assert bool(matched) == edition_ok
    assert sha256(book) == before
    assert not matching_reference(
        book, options, [{**reference, "verified": False}],
        ["Example"], "12", lambda _: small.getvalue()
    )



@pytest.mark.asyncio
@pytest.mark.parametrize("with_isbn", [True, False])
async def test_automatic_keeps_high_resolution_original_with_small_reference(
    complete_book, monkeypatch, with_isbn
):
    from PIL import ImageDraw

    db, service, assembler, _ = complete_book
    mid = "manga-1"
    result = await assembler.assemble(
        mid, "12", assembler.preview(mid, "12")["confirmation_snapshot"]
    )
    path = Path(result["path"])
    im = Image.new("RGB", (1200, 1800), "red")
    draw = ImageDraw.Draw(im)
    for i in range(20):
        draw.ellipse(
            (i * 28, i * 40, 1200 - i * 28, 1800 - i * 40),
            fill="black" if i % 2 else "white",
        )
    full, small = io.BytesIO(), io.BytesIO()
    im.save(full, "JPEG", quality=95)
    im.resize((333, 500)).save(small, "JPEG", quality=95)
    with zipfile.ZipFile(path) as z:
        items = [(i.filename, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(path, "w") as z:
        for name, data in items:
            if name == "ComicInfo.xml":
                data = (
                    b"<ComicInfo><Series>Example</Series><Number>12</Number>"
                    b"<LanguageISO>en</LanguageISO>"
                    + (b"<GTIN>" + ISBN.encode() + b"</GTIN>" if with_isbn else b"")
                    + b"</ComicInfo>"
                )
            else:
                data = full.getvalue()
            z.writestr(name, data)
    before = sha256(path)
    db.mark_chapter_downloaded(result["chapter"]["id"], path, before)
    covers = Covers(service, MetadataService(service.settings, db, None, {}, []))
    reference = {
        **row(),
        **inspect_image(small.getvalue(), Options()),
        "provider": "Open Library",
        "verified": True,
        "sources": ["Google Books", "Open Library"],
    }

    async def search(*args):
        return [reference], []

    monkeypatch.setattr(covers, "search", search)
    monkeypatch.setattr(covers.catalogue, "image", lambda _: small.getvalue())
    assert (
        await covers.apply(mid, "12", "auto")
        == (
            "Existing cover retained — higher quality"
            if with_isbn else "Existing cover likely correct"
        )
    )
    assert sha256(path) == before
    state = covers.state(mid, "12")
    assert bool(state["embedded"].get("verified")) == with_isbn
    assert covers.summary(mid)["12"]["verified"] == with_isbn
    assert state["check"]["comparison"]["replacement_available"] is False
    if not with_isbn:
        assert state["status"] == "Existing cover likely correct"
        assert "CBZ ISBN missing" in state["check"]["comparison"]["reasons"]
        assert not covers.protected(db.get_manga(mid), "12")


@pytest.mark.parametrize(
    "metadata,expected",
    [
        ("<Number>12</Number><GTIN>"+ISBN+"</GTIN>", "Existing cover verified"),
        ("<Number>12</Number>", "Existing cover likely correct"),
        ("<Number>99</Number>", "review edition or quality"),
        ("<Number>12</Number><LanguageISO>ja</LanguageISO>", "review edition or quality"),
    ],
)
def test_recognition_independent_of_replacement_quality(book, metadata, expected):
    from PIL import ImageDraw

    from tankarr.existing_cover import assess_reference

    im = Image.new("RGB", (1200, 1800), "red")
    draw = ImageDraw.Draw(im)
    for i in range(20):
        draw.ellipse(
            (i * 28, i * 40, 1200 - i * 28, 1800 - i * 40),
            fill="black" if i % 2 else "white",
        )
    full, small = io.BytesIO(), io.BytesIO()
    im.save(full, "JPEG", quality=95)
    im.resize((333, 500)).save(small, "JPEG", quality=95)
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("1.jpg", full.getvalue())
        z.writestr("ComicInfo.xml", "<ComicInfo><Series>Example</Series>" + metadata + "</ComicInfo>")
    before = sha256(book)
    reference = {
        **row(), **inspect_image(small.getvalue(), Options()),
        "provider": "Open Library", "verified": True,
    }
    assert not best([reference])
    report, match = assess_reference(
        book, Options(), [reference], ["Example"], "12", lambda _: small.getvalue()
    )
    assert report["status"] == expected
    assert bool(match) == (expected == "Existing cover verified")
    assert report["comparisons"]
    assert sha256(book) == before


def test_recognition_requires_reference_image(book):
    from tankarr.existing_cover import assess_reference

    report, match = assess_reference(
        book, Options(), [{**row(), "digest": "", "verified": True}],
        ["Example"], "12", lambda _: pytest.fail("No image to read")
    )
    assert match is None
    assert report["status"] == "review edition or quality"
    assert "no reference image" in report["reasons"][0]


def test_work_level_publisher_is_advisory_only_for_known_assembly(book):
    from PIL import ImageDraw
    from tankarr.existing_cover import assess_reference

    im = Image.new("RGB", (800, 1200), "red")
    draw = ImageDraw.Draw(im)
    for i in range(16):
        draw.ellipse((i*20, i*28, 800-i*20, 1200-i*28),
                     fill="black" if i % 2 else "white")
    full, small = io.BytesIO(), io.BytesIO()
    im.save(full, "JPEG", quality=95)
    im.resize((333, 500)).save(small, "JPEG", quality=95)
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("1.jpg", full.getvalue())
        z.writestr("ComicInfo.xml", "<ComicInfo><Series>Example</Series><Number>12</Number>"
                   "<LanguageISO>en</LanguageISO><Publisher>Original Press</Publisher></ComicInfo>")
    ref = {**row(), **inspect_image(small.getvalue(), Options()), "verified": True}
    args = (book, Options(), [ref], ["Example"], "12", lambda _: small.getvalue())
    before = sha256(book)
    report, match = assess_reference(*args, series_publisher="Original Press")
    assert report["status"] == "Existing cover likely correct"
    assert match is None and not report["metadata_conflict"]
    report, match = assess_reference(*args)
    assert report["metadata_conflict"] and match is None
    assert sha256(book) == before


@pytest.mark.asyncio
async def test_confirmed_edition_repair_preserves_pages_and_updates_ledger(complete_book, monkeypatch):
    db, service, assembler, _ = complete_book
    mid = "manga-1"
    result = await assembler.assemble(mid, "12", assembler.preview(mid, "12")["confirmation_snapshot"])
    path = Path(result["path"])
    with zipfile.ZipFile(path) as z:
        items = [(i.filename, z.read(i)) for i in z.infolist()]
    with zipfile.ZipFile(path, "w") as z:
        for name, payload in items:
            if name == "ComicInfo.xml":
                payload = (b"<ComicInfo><Series>Example</Series><Number>12</Number>"
                           b"<LanguageISO>en</LanguageISO><Publisher>Original Press</Publisher>"
                           b"<Notes>Source provenance</Notes></ComicInfo>")
            elif name.lower().endswith((".jpg", ".png", ".webp")):
                payload = picture()
            z.writestr(name, payload)
    db.mark_chapter_downloaded(result["chapter"]["id"], path, sha256(path))
    covers = Covers(service, MetadataService(service.settings, db, None, {}, []))
    proof = dict(isbn=ISBN, publisher="Example Press", original_publisher="Original Press",
                 sources=["Google Books", "Open Library"])
    monkeypatch.setattr(covers, "edition_repair", lambda *args: proof)
    with zipfile.ZipFile(path) as z:
        before = [(name, z.read(name)) for name in z.namelist() if name != "ComicInfo.xml"]
    first = covers.state(mid, "12")["first"]
    with pytest.raises(ValueError, match="Edition repair unavailable"):
        covers.repair_edition(mid, "12", "wrong digest")
    status = await covers.apply(mid, "12", "repair_edition", first["digest"])
    assert status == "English edition metadata corrected — manually confirmed"
    with zipfile.ZipFile(path) as z:
        assert [(name, z.read(name)) for name in z.namelist() if name != "ComicInfo.xml"] == before
        root = ET.fromstring(z.read("ComicInfo.xml"))
    assert root.findtext("Publisher") == "Example Press"
    assert root.findtext("GTIN") == ISBN
    assert "Source provenance" in root.findtext("Notes")
    assert "Original Press" in root.findtext("Notes")
    assert db.get_chapter(result["chapter"]["id"])["library_sha256"] == sha256(path)
    confirmation = covers.record(mid, "12")["content_edition_confirmation"]
    assert confirmation == {
        **proof, "content_sha256": db.get_chapter(result["chapter"]["id"])["local_import_sha256"],
    }
    assert not covers.state(mid, "12")["embedded"].get("verified")


def test_normalized_comparison_tolerates_brightness_change_but_not_unrelated_art():
    from PIL import ImageDraw, ImageEnhance
    from tankarr.existing_cover import normalized_comparison

    im = Image.new("RGB", (400, 600), "white")
    draw = ImageDraw.Draw(im)
    for i in range(8):
        draw.rectangle((20+i*35, 40+i*45, 50+i*35, 180+i*45), fill=(25*i, 0, 255-25*i))
    other = im.transpose(Image.Transpose.ROTATE_180)
    def encode(image):
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()
    a = encode(im)
    b = encode(ImageEnhance.Brightness(im).enhance(0.65))
    match = normalized_comparison(a, b)
    mismatch = normalized_comparison(a, encode(other))
    assert match["normalized_hash_distance"] <= 28
    assert match["normalized_gray_rms"] <= 30
    assert mismatch["normalized_hash_distance"] > 28 or mismatch["normalized_gray_rms"] > 30


@pytest.mark.asyncio
async def test_distributor_original_reused_after_cache_reset(complete_book, monkeypatch):
    db, service, assembler, _ = complete_book
    mid, vol = "manga-1", "12"
    result = await assembler.assemble(mid, vol, assembler.preview(mid, vol)["confirmation_snapshot"])
    meta = MetadataService(service.settings, db, None, {}, [])
    covers = Covers(service, meta)
    from tankarr.cover_search import public_cover_source
    source = public_cover_source("9781569319000", "VIZ Media")
    monkeypatch.setattr(covers, "distributor", lambda *_: source)
    content = picture(1500, 2241)
    calls = []
    async def fetch(url, params=None):
        calls.append(url)
        key = (url, str(params))
        covers.catalogue.cache[key] = (time.monotonic() + 120, content)
        return content
    monkeypatch.setattr(covers.catalogue, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    first = await covers.public_image(mid, vol)
    covers.catalogue.cache.clear()
    covers.catalogue.digests.clear()
    covers.previews.clear()
    second = await covers.public_image(mid, vol)
    assert first["digest"] == second["digest"] and second["saved_on_server"]
    assert calls == [source["url"]]
    assert sha256(Path(result["path"])) == result["chapter"]["library_sha256"]
