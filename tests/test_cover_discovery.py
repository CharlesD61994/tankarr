"""Offline catalogue fixtures, never manga chapters or external images."""

import json
import time
import zipfile
from xml.etree import ElementTree as ET

import pytest

from tankarr.archive import sha256
from tankarr.assembly_batch import BookAssemblyBatch
from tankarr.cover_routes import Covers
from tankarr.cover_search import (
    Catalogue,
    Edition,
    Options,
    best,
    google_url,
    inspect_image,
    validate_editions,
)
from tankarr.metadata.service import MetadataService
from tankarr.portable import owned
from tests.test_assemble import complete_book as complete_book
from tests.test_portable import ISBN, picture, row
from tests.test_remote_assembly import prepared


def records():
    return [
        {**row(), "provider": p, "publisher": "VIZ Media"} for p in Options().providers
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"date": "2024"},
        {"language": "fr"},
        {"isbn": "9780306406158"},
        {"title": "Example Vol 12.5"},
        {"title": "Example Vol. 12-14"},
        {"title": "Example Vol 12 Special Edition"},
        {"publisher": "VIZ Media Unofficial"},
        {"publisher": "Yen Press"},
        {"provider": "Google Books"},
    ],
)
def test_discovery_requires_independent_exact_records(change):
    rows = records()
    rows[1].update(change)
    validate_editions(rows, ["Example"], "12", Edition(), {})
    assert not any(r["verified"] for r in rows)


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Omnibus Edition", "omnibus"),
        ("3-in-1 Edition", "omnibus"),
        ("Collector’s Edition", "collector"),
        ("Deluxe", "deluxe"),
        ("Special Edition", "special"),
    ],
)
def test_explicit_edition(label, kind):
    rows = records()
    for r in rows:
        r["title"] = f"Example ({label}), Volume 012"
    rows[1].update(date="May 01, 2025", publisher="VIZ Media LLC")
    validate_editions(rows, ["Example"], "12", Edition(), {})
    assert not any(r["verified"] for r in rows)
    validate_editions(rows, ["Example"], "12", Edition(kind=kind), {})
    assert all(r["verified"] for r in rows)


def test_conflicting_isbn_even_if_no_image():
    rows = records()
    rows.append({**rows[0], "isbn": "9781569319017", "url": ""})
    validate_editions(rows, ["Example"], "12", Edition(), {})
    assert not any(r["verified"] for r in rows)


async def test_alias_and_open_library_edition_lookup(monkeypatch):
    cat = Catalogue()
    urls = []

    async def fetch(url, params=None):
        urls.append(url)
        if "googleapis" in url:
            assert (
                params["q"] == "isbn:" + ISBN
                or '"Alias"' in params["q"]
                or '"Example"' in params["q"]
            )
            if params["q"] != "isbn:" + ISBN:
                return b"{}"
            return json.dumps(
                {
                    "items": [
                        {
                            "volumeInfo": {
                                "title": "Example Vol. 12",
                                "language": "en",
                                "publisher": "VIZ Media",
                                "industryIdentifiers": [
                                    dict(type="ISBN_13", identifier=ISBN)
                                ],
                            }
                        }
                    ]
                }
            ).encode()
        if "search.json" in url:
            if "Example" not in params["q"]:
                return b"{}"
            return json.dumps(
                {
                    "docs": [
                        {
                            "isbn": ["9781569319017"],
                            "cover_i": 1,
                            "editions": {
                                "docs": [
                                    {"key": "//other.invalid"},
                                    {"key": "/books/OL42M"},
                                ]
                            },
                        }
                    ]
                }
            ).encode()
        assert url == "https://openlibrary.org/books/OL42M.json"
        return json.dumps(
            {
                "key": "/books/OL42M",
                "title": "Example Vol. 12",
                "languages": [{"key": "/languages/eng"}],
                "publishers": ["VIZ Media"],
                "isbn_13": [ISBN],
            }
        ).encode()

    monkeypatch.setattr(cat, "fetch", fetch)
    rows, errors = await cat.search(
        ["Alias", "Example"], "12", Edition(), {}, Options()
    )
    assert (
        not errors
        and len(rows) == 2
        and all(r["verified"] and r["isbn"] == ISBN for r in rows)
    )
    assert not best(rows)


@pytest.mark.parametrize(
    "url",
    [
        "https://books.google.com@127.0.0.1/",
        "https://books.google.com.invalid",
        "https://localhost",
        "file:///etc/passwd",
        "https://books.google.com:443@other.invalid/",
    ],
)
async def test_only_known_catalogue_hosts(url):
    assert not google_url({"large": url})
    with pytest.raises(ValueError, match="origin"):
        await Catalogue().fetch(url)


def test_minimalist_art_and_unavailable_ocr_are_advisory():
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    im = Image.new("L", (1300, 1200), 180)
    im.putpixel((400, 400), 0)
    im.save(buf, "PNG")
    info = inspect_image(buf.getvalue(), Options())
    assert {"check proportions", "possible pixelation", "low detail"} <= set(
        info["defects"]
    )
    info["defects"].extend(["watermark check unavailable", "possible watermark"])
    assert best([{**info, "verified": True, "isbn": ISBN}])


def workflow(complete_book, monkeypatch):
    db, service, _, _ = complete_book
    covers = service.covers = Covers(
        service, MetadataService(service.settings, db, None, {}, [])
    )
    options = Options(
        automatic=True,
        assembly=True,
        embed=True,
        retry=True,
        batch=True,
        retry_hours=2,
        retry_limit=2,
    )
    db.save_setting("covers.options", options.model_dump_json())
    image = picture()
    calls = []

    async def catalogue(provider, title, volume, isbn):
        calls.append((provider, isbn))
        yield {
            **row(),
            "publisher": "VIZ Media",
            "url": "fixture" if provider == "Google Books" else "",
        }

    async def fetch(*args):
        covers.catalogue.cache["fixture"] = (time.monotonic() + 120, image)
        return image

    monkeypatch.setattr(covers.catalogue, "records", catalogue)
    monkeypatch.setattr(covers.catalogue, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    return covers, image, calls


@pytest.mark.parametrize("mode", ["manual", "batch", "automatic", "remote"])
async def test_discover_through_assembly(mode, complete_book, tmp_path, monkeypatch):
    db, service, assembler, _ = complete_book
    covers, image, calls = workflow(complete_book, monkeypatch)
    mid = "manga-1"
    if mode == "remote":
        preview, session, _ = prepared(complete_book, tmp_path)
        result = await assembler.assemble(
            mid, "12", preview["confirmation_snapshot"], prepared_upload_id=session
        )
    elif mode == "automatic":
        service.settings.assemble_books_automatically = True
        assert (await BookAssemblyBatch(assembler).run_automatic())["assembled"] == 1
        result = None
    elif mode == "batch":
        batch = BookAssemblyBatch(assembler)
        result = (
            await batch.assemble(mid, batch.preview(mid)["confirmation_snapshot"])
        )["assembled"][0]
    else:
        result = await assembler.assemble(
            mid, "12", assembler.preview(mid, "12")["confirmation_snapshot"]
        )
    if result:
        assert result["cover_status"] == "embedded" and result["pages"] == 7
    chapter, path = covers.book(mid, "12")
    assert chapter["library_sha256"] == sha256(path)
    assert chapter["local_import_sha256"] == service._local_cbz_content_sha256(path)
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None and z.read(owned(z)) == image
        xml = ET.fromstring(z.read("ComicInfo.xml"))
        assert xml.findtext("GTIN") == ISBN and xml.findtext("Publisher") == "VIZ Media"
        assert (
            xml.findtext("PageCount") == "7"
            and "official" not in xml.findtext("Notes", "").lower()
        )
    assert calls == [("Google Books", ""), ("Open Library", "")]
    db.close()
    new = Covers(service, covers.meta)
    state = new.state(mid, "12")
    assert state["discovery"]["sources"] == ["Google Books", "Open Library"]
    assert state["embedded"]["verified"] and new.summary(mid)["12"]["verified"]
    await covers.search(mid, "12")
    assert calls[-2:] == [("Google Books", ""), ("Open Library", "")]


async def test_retry_survives_restart_expires_and_is_bounded(
    complete_book, monkeypatch
):
    db, service, assembler, _ = complete_book
    covers, _, _ = workflow(complete_book, monkeypatch)

    async def missing(*args, **kwargs):
        return "missing"

    monkeypatch.setattr(covers, "apply", missing)
    mid = "manga-1"
    await assembler.assemble(
        mid, "12", assembler.preview(mid, "12")["confirmation_snapshot"]
    )
    key = "covers.retry.manga-1.12"
    due = json.loads(db.get_setting(key))["due"]
    assert due >= time.time() + 7190
    db.close()
    new = Covers(service, covers.meta)
    monkeypatch.setattr(new, "apply", missing)
    await new.retry_due()
    assert json.loads(db.get_setting(key))["attempt"] == 1
    for attempt in (2, None):
        entry = json.loads(db.get_setting(key))
        entry["due"] = 0
        db.save_setting(key, json.dumps(entry))
        await new.retry_due()
        assert json.loads(db.get_setting(key) or "{}").get("attempt") == attempt


async def test_no_image_still_persists_proof_and_detects_changed_profile(
    complete_book, monkeypatch
):
    db, service, _, _ = complete_book
    covers, _, _ = workflow(complete_book, monkeypatch)

    async def unavailable(*args):
        raise OSError

    monkeypatch.setattr(covers.catalogue, "fetch", unavailable)
    rows, errors = await covers.search("manga-1", "12")
    assert not best(rows) and errors
    new = Covers(service, covers.meta)
    assert new.reference("manga-1", "12")["isbn"] == ISBN
    db.save_setting("covers.edition.manga-1", Edition(kind="deluxe").model_dump_json())
    assert not new.reference("manga-1", "12").get("isbn")


async def test_throttle_and_redirect_are_not_followed(monkeypatch):
    import httpx

    calls = []

    async def respond(request):
        calls.append(request.url.host)
        if request.url.host == "openlibrary.org":
            return httpx.Response(429, headers={"retry-after": "120"})
        return httpx.Response(302, headers={"location": "https://example.invalid"})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    cat = Catalogue()
    with pytest.raises(httpx.HTTPStatusError):
        await cat.fetch("https://openlibrary.org/search.json")
    with pytest.raises(ValueError, match="cooling"):
        await cat.fetch("https://openlibrary.org/api/books")
    cat.next_request = 0
    with pytest.raises(httpx.HTTPStatusError):
        await cat.fetch("https://books.google.com/image")
    assert calls == ["openlibrary.org", "books.google.com"]


def test_conflicting_same_isbn_dates_are_explained():
    rows = records()
    rows[0]["date"] = "2025-05-06"
    rows[1]["date"] = "May 26, 2025"
    validate_editions(rows, ["Example"], "12", Edition(), {})
    assert all(not r["verified"] for r in rows)
    assert all(
        r["verification_error"] == "Catalogue publication dates disagree"
        for r in rows
    )


@pytest.mark.parametrize("book", [{}, {"isbn": "9781569319000", "release_date": "2003-08-16"}])
def test_naruto_minor_date_discrepancy_is_advisory(book):
    rows = [
        dict(title="Naruto, Vol. 1", publisher="VIZ Media LLC", isbn="9781569319000",
             language="en", date="2003-08-16", provider="Google Books"),
        dict(title="Naruto, Vol. 1", publisher="VIZ Media LLC", isbn="9781569319000",
             language="eng", date="August 6, 2003", provider="Open Library"),
    ]
    validate_editions(rows, ["Naruto"], "1", Edition(publisher="VIZ Media"), book)
    assert all(r["verified"] and r.get("verification_warning") for r in rows)
    assert all(not r.get("verification_error") for r in rows)


@pytest.mark.parametrize("change", [
    {"date": "2003-09-01"},
    {"date": "2004-08-06"},
    {"date": "2003-08-31"},
    {"date": "unparseable"},
    {"language": "ja"},
    {"publisher": "Other"},
    {"title": "Naruto Omnibus Vol. 1"},
    {"conflict": True},
    {"isbn": "9781569319017"},
])
def test_minor_date_policy_does_not_override_edition_conflicts(change):
    rows = [
        dict(title="Naruto, Vol. 1", publisher="VIZ Media LLC", isbn="9781569319000",
             language="en", date="2003-08-16", provider="Google Books"),
        dict(title="Naruto, Vol. 1", publisher="VIZ Media LLC", isbn="9781569319000",
             language="eng", date="August 6, 2003", provider="Open Library"),
    ]
    rows[1].update(change)
    validate_editions(rows, ["Naruto"], "1", Edition(publisher="VIZ Media"), {})
    assert not any(r["verified"] for r in rows)


def test_date_span_includes_reference_date():
    rows = records()
    rows[0]["date"] = "2025-05-06"
    rows[1]["date"] = "2025-05-20"
    validate_editions(rows, ["Example"], "12", Edition(), {
        "isbn": ISBN, "release_date": "2025-05-27"
    })
    assert not any(r["verified"] for r in rows)


def test_open_library_first_edition_label():
    from tankarr.cover_search import open_edition

    data = dict(title="Naruto, Vol. 1", edition_name="1 edition",
                isbn_13=["9781569319000"], publishers=["VIZ Media LLC"],
                languages=[{"key": "/languages/eng"}])
    assert not open_edition(data, "9781569319000")["conflict"]
    assert open_edition({**data, "edition_name": "Deluxe"}, "9781569319000")["conflict"]


@pytest.mark.asyncio
async def test_naruto_discovery_remains_stable_after_isbn_is_saved(monkeypatch):
    """Reproduce the different title and ISBN results observed on the VPS."""
    cat = Catalogue()
    code = "9781569319000"
    calls = []
    google = dict(title="Naruto, Vol. 1", isbn=code, publisher="VIZ Media LLC",
                  language="en", date="2003-08-16", url="")
    library = dict(title="Naruto, Vol. 1", isbn=code, publisher="VIZ Media LLC",
                   language="eng", date="August 6, 2003", url="fixture", conflict=False)

    async def catalogue(provider, title, volume, isbn):
        calls.append((provider, isbn))
        if not isbn:
            yield dict(google if provider == "Google Books" else library)
        elif provider == "Google Books":
            yield dict(google)
            yield {**google, "title": "Naruto", "date": "2003-07-09"}
            yield {**google, "title": "Naruto: The new opponents",
                   "publisher": "", "date": "2003"}
            yield {**google, "date": "2003-07-09"}
        else:
            yield {**library, "title": "Naruto, Vol. 1 The tests of the Ninja",
                   "publisher": "VIZ", "date": "2014"}

    async def fetch(url):
        assert url == "fixture"
        return picture(343, 500)

    monkeypatch.setattr(cat, "records", catalogue)
    monkeypatch.setattr(cat, "fetch", fetch)
    edition = Edition(publisher="VIZ Media")
    for book in ({}, {"isbn": code, "publisher": "VIZ Media", "release_date": "2003-08"}):
        rows, errors = await cat.search(["Naruto"], "1", edition, book, Options())
        assert not errors and len(rows) == 2
        assert all(r["verified"] and r["isbn"] == code for r in rows)
        assert all(r.get("verification_warning") for r in rows)
        assert next(r for r in rows if r["provider"] == "Open Library")["width"] == 343
        assert not best(rows)  # Reference image is not eligible for replacement.
    assert calls == [("Google Books", ""), ("Open Library", "")] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", [False, True])
async def test_known_isbn_title_search_falls_back_without_hiding_conflicts(monkeypatch, conflict):
    cat = Catalogue()
    code = "9781569319000"
    calls = []
    good = dict(title="Naruto Vol. 1", isbn=code, publisher="VIZ Media",
                language="en", date="2003-08-16", url="")

    async def catalogue(provider, title, volume, isbn):
        calls.append((provider, title, isbn))
        if provider == "Google Books":
            yield dict(good)
            if conflict:
                yield {**good, "title": "Naruto Vol. 2"}
        elif isbn:
            yield {**good, "publisher": "VIZ", "language": "eng"}

    monkeypatch.setattr(cat, "records", catalogue)
    rows, errors = await cat.search(["Naruto"], "1", Edition(publisher="VIZ Media"),
                                    {"isbn": code}, Options())
    assert not errors
    assert calls == [("Google Books", "Naruto", ""),
                     ("Open Library", "Naruto", ""),
                     ("Open Library", "Naruto", code)]
    assert any(r["verified"] for r in rows) == (not conflict)


@pytest.mark.asyncio
async def test_title_search_does_not_stop_at_another_isbn(monkeypatch):
    cat = Catalogue()
    code = "9781569319000"
    calls = []

    async def catalogue(provider, title, volume, isbn):
        calls.append((title, isbn))
        yield dict(title=title + " Vol. 1", publisher="VIZ Media", language="en",
                   date="2003", isbn=code if title == "Naruto" else "9781569319017", url="")

    monkeypatch.setattr(cat, "records", catalogue)
    rows, errors = await cat.search(["Alias", "Naruto"], "1", Edition(publisher="VIZ Media"),
                                    {"isbn": code}, Options(providers=["Google Books"]))
    assert not errors and calls == [("Alias", ""), ("Naruto", "")]
    assert [r["isbn"] for r in rows if r["verified"]] == [code]


@pytest.mark.asyncio
async def test_multiple_open_library_covers_stay_tied_to_same_edition(monkeypatch):
    cat = Catalogue()
    urls = []
    images = [picture(343, 500), picture(600, 900), picture(800, 1200)]

    async def fetch(url, params=None):
        if "googleapis" in url:
            return json.dumps({"items": [{"volumeInfo": {
                "title": "Example Vol. 12", "publisher": "VIZ Media",
                "language": "en", "industryIdentifiers": [{"type": "ISBN_13", "identifier": ISBN}],
                "publishedDate": "2025"
            }}]}).encode()
        if "search.json" in url:
            return json.dumps({"docs": [{"editions": {"docs": [{"key": "/books/OL42M"}]}}]}).encode()
        if "OL42M.json" in url:
            return json.dumps({"key": "/books/OL42M", "title": "Example Vol. 12",
                "isbn_13": [ISBN], "publishers": ["VIZ Media"],
                "languages": [{"key": "/languages/eng"}], "publish_date": "2025",
                "covers": [-1, 11, 11, 12, 13, 14]}).encode()
        urls.append(url)
        return images[int(url.split("/id/")[1].split("-")[0]) - 11]

    monkeypatch.setattr(cat, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    rows, errors = await cat.search(["Example"], "12", Edition(), {}, Options())
    assert not errors and len(urls) == 3
    assert len(rows) == 4
    assert all(r["verified"] and r["isbn"] == ISBN for r in rows)
    assert {r["width"] for r in rows if r["provider"] == "Open Library"} == {343, 600, 800}
    assert all(set(r["sources"]) == {"Google Books", "Open Library"} for r in rows)
