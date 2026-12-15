import httpx
import pytest

from tankarr.cover_search import Catalogue, Edition, Options, best, origin, retry_delay
from tests.test_portable import picture

ISBN = "9781569319000"
ARCHIVE = (
    "https://archive.org/download/l_covers_0014/l_covers_0014_99.zip/0014998083-L.jpg"
)
MIRROR = ARCHIVE.replace("archive.org/download", "ia801234.us.archive.org/11/items")
VIEW_ARCHIVE = (
    "https://ia800505.us.archive.org/view_archive.php"
    "?archive=/35/items/l_covers_0014/l_covers_0014_99.zip"
    "&file=0014998083-L.jpg"
)


@pytest.mark.asyncio
@pytest.mark.parametrize("mirror", [MIRROR, VIEW_ARCHIVE])
async def test_naruto_fallback(monkeypatch, mirror):
    calls = []
    image = picture(902, 1300)
    monkeypatch.setenv("TANKARR_GOOGLE_BOOKS_API_KEY", "local-secret")
    cat = Catalogue()
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)

    def respond(request):
        cat.next_request = 0
        calls.append(request.url.host)
        if request.url.host == "www.googleapis.com":
            assert request.headers["x-goog-api-key"] == "local-secret"
            return httpx.Response(429, headers={"Retry-After": "3600"})
        assert "x-goog-api-key" not in request.headers
        if request.url.host == "openlibrary.org":
            if request.url.path == "/search.json":
                return httpx.Response(200, json={"docs": []})
            return httpx.Response(
                200,
                json={
                    "ISBN:" + ISBN: {
                        "details": {
                            "title": "Naruto, Vol. 1",
                            "isbn_13": [ISBN],
                            "publishers": ["VIZ Media"],
                            "languages": [{"key": "/languages/eng"}],
                        }
                    }
                },
            )
        if request.url.host == "covers.openlibrary.org":
            assert str(request.url).endswith(ISBN + "-L.jpg?default=false")
            return httpx.Response(302, headers={"Location": ARCHIVE})
        if str(request.url) == ARCHIVE:
            return httpx.Response(302, headers={"Location": mirror})
        assert str(request.url) == mirror
        return httpx.Response(200, content=image)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    for _ in range(2):
        rows, errors = await cat.search(
            ["Naruto"], "1", Edition(publisher="VIZ Media"), {"isbn": ISBN}, Options()
        )
        assert errors == ["Google Books"] and "429" in cat.diagnostics[0]
        assert best(rows)["width"] == 902 and cat.image(best(rows)["digest"]) == image
    assert calls == [
        "www.googleapis.com",
        "openlibrary.org",  # title search
        "openlibrary.org",  # ISBN fallback
        "covers.openlibrary.org",
        "archive.org",
        httpx.URL(mirror).host,
    ]


@pytest.mark.parametrize(
    "url",
    [
        ARCHIVE.replace("archive.org", host)
        for host in [
            "127.0.0.1",
            "archive.org@example.net",
            "archive.org:443",
            "other.archive.org",
            "archive.org.evil.test",
        ]
    ]
    + [
        ARCHIVE.replace("https:", "http:"),
        ARCHIVE + "/../x",
        ARCHIVE.replace("0014_99", "0013_99"),
    ],
)
def test_reject_hops(url):
    with pytest.raises(ValueError):
        origin(url, redirected=True)


def test_retry_date(monkeypatch):
    monkeypatch.setattr("time.time", lambda: 0)
    assert retry_delay("Thu, 01 Jan 1970 00:02:00 GMT") == 120
    assert retry_delay("unknown") == 60


@pytest.mark.asyncio
async def test_independent_lookup_requires_profile_and_matching_second_query(
    monkeypatch,
):
    cat = Catalogue()

    async def records(provider, title, vol, code):
        assert code in ("", ISBN)
        yield dict(
            title="Naruto Vol. 1",
            date="2003",
            publisher="VIZ Media",
            language="en",
            isbn=ISBN,
            url="",
        )

    monkeypatch.setattr(cat, "records", records)
    for publisher in ("VIZ Media", ""):
        rows, _ = await cat.search(
            ["Naruto"],
            "1",
            Edition(publisher=publisher),
            {},
            Options(providers=["Google Books"]),
        )
        assert rows[0]["verified"] == bool(publisher)


def test_legacy_isbn_requires_valid_and_consistent_checksums():
    from tankarr.cover_search import open_edition

    assert open_edition({"isbn_10": ["1-56931-900-6"]})["isbn"] == ISBN
    assert not open_edition({"isbn_10": ["1569319005"]})["isbn"]
    assert not open_edition({"isbn_10": ["1569319006"], "isbn_13": ["9780306406157"]})[
        "isbn"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 403, 404, 429])
async def test_forbidden_redirect_or_error_at_second_hop(status, monkeypatch, tmp_path):
    from tankarr.database import Database

    db = Database(tmp_path / "test.sqlite")
    db.initialize()
    calls = []
    cat = Catalogue(database=db)
    url = "https://covers.openlibrary.org/b/isbn/" + ISBN + "-L.jpg?default=false"

    def respond(request):
        calls.append(request.url.host)
        cat.next_request = 0
        if len(calls) == 1:
            return httpx.Response(302, headers={"Location": ARCHIVE})
        return httpx.Response(
            status, headers={"Location": "https://127.0.0.1/", "Retry-After": "120"}
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    with pytest.raises(httpx.HTTPStatusError) as err:
        await cat.fetch(url)
    assert err.value.response.status_code == status
    if status == 429:
        db.close()
        with pytest.raises(ValueError, match="cooling"):
            await Catalogue(database=db).fetch(url)
    assert calls == ["covers.openlibrary.org", "archive.org"]


@pytest.mark.asyncio
async def test_no_extra_images_in_metadata_only_mode(monkeypatch):
    cat = Catalogue()

    async def records(provider, title, vol, code):
        yield dict(
            title="Naruto Vol. 1",
            date="2003",
            publisher="VIZ Media",
            language="eng",
            isbn=ISBN,
            url="",
        )

    async def fetch(*args):
        pytest.fail("A metadata-only request must not fetch an image")

    monkeypatch.setattr(cat, "records", records)
    monkeypatch.setattr(cat, "fetch", fetch)
    rows, _ = await cat.search(
        ["Naruto"],
        "1",
        Edition(publisher="VIZ Media"),
        {},
        Options(providers=["Open Library"]),
    )
    assert rows[0]["verified"] and not rows[0]["digest"]


def test_view_archive_only_as_redirect():
    assert origin(VIEW_ARCHIVE, redirected=True) == "ia800505.us.archive.org"
    encoded = VIEW_ARCHIVE.replace("/35/items/", "%2F35%2Fitems%2F")
    assert origin(encoded, redirected=True) == "ia800505.us.archive.org"
    with pytest.raises(ValueError):
        origin(VIEW_ARCHIVE)


@pytest.mark.parametrize(
    "url",
    [
        VIEW_ARCHIVE.replace("https:", "http:"),
        VIEW_ARCHIVE.replace("ia800505.us.archive.org", "archive.org"),
        VIEW_ARCHIVE.replace("ia800505.us.archive.org", "127.0.0.1"),
        VIEW_ARCHIVE.replace(
            "ia800505.us.archive.org", "ia800505.us.archive.org.evil.test"
        ),
        VIEW_ARCHIVE.replace(
            "ia800505.us.archive.org", "ia800505.us.archive.org:443"
        ),
        VIEW_ARCHIVE.replace("/view_archive.php", "/other.php"),
        VIEW_ARCHIVE.replace("/35/items/", "/35/items/../"),
        VIEW_ARCHIVE.replace("/35/items/", "/35/items/%2e%2e/"),
        VIEW_ARCHIVE.replace("l_covers_0014_99.zip", "l_covers_0015_99.zip"),
        VIEW_ARCHIVE.replace("l_covers_0014_99.zip", "arbitrary.zip"),
        VIEW_ARCHIVE.replace("0014998083-L.jpg", "../0014998083-L.jpg"),
        VIEW_ARCHIVE.replace("0014998083-L.jpg", "%2Fetc%2Fpasswd"),
        VIEW_ARCHIVE.replace("0014998083-L.jpg", "0014998083-S.jpg"),
        VIEW_ARCHIVE.split("&")[0],
        VIEW_ARCHIVE + "&file=0014998083-L.jpg",
        VIEW_ARCHIVE + "&extra=1",
        VIEW_ARCHIVE + "#fragment",
        VIEW_ARCHIVE.replace("&file=", "&archive="),
    ],
)
def test_reject_unsafe_view_archive(url):
    with pytest.raises(ValueError):
        origin(url, redirected=True)


LEGACY_ARCHIVE = (
    "https://archive.org/download/olcovers86/olcovers86-L.zip/863160-L.jpg"
)
LEGACY_VIEW = (
    "https://ia801407.us.archive.org/view_archive.php"
    "?archive=/11/items/olcovers86/olcovers86-L.zip&file=863160-L.jpg"
)
LEGACY_COVER = "https://covers.openlibrary.org/b/id/863160-L.jpg?default=false"


@pytest.mark.asyncio
async def test_legacy_cover_redirect_chain(monkeypatch):
    cat = Catalogue()
    calls = []
    image = picture(902, 1300)

    def respond(request):
        cat.next_request = 0
        calls.append(str(request.url))
        if str(request.url) == LEGACY_COVER:
            return httpx.Response(302, headers={"Location": LEGACY_ARCHIVE})
        if str(request.url) == LEGACY_ARCHIVE:
            return httpx.Response(302, headers={"Location": LEGACY_VIEW})
        assert str(request.url) == LEGACY_VIEW
        return httpx.Response(200, content=image)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    assert await cat.fetch(LEGACY_COVER) == image
    assert calls == [LEGACY_COVER, LEGACY_ARCHIVE, LEGACY_VIEW]


@pytest.mark.parametrize("url", [LEGACY_ARCHIVE, LEGACY_VIEW])
def test_legacy_archive_only_as_redirect(url):
    assert origin(url, redirected=True) == httpx.URL(url).host
    with pytest.raises(ValueError):
        origin(url)


@pytest.mark.parametrize(
    "url",
    [
        LEGACY_ARCHIVE.replace("olcovers86-L.zip", "olcovers87-L.zip"),
        LEGACY_ARCHIVE.replace("863160-L.jpg", "../863160-L.jpg"),
        LEGACY_ARCHIVE.replace("863160-L.jpg", "863160-M.jpg"),
        LEGACY_ARCHIVE.replace("archive.org", "127.0.0.1"),
        LEGACY_VIEW.replace("olcovers86-L.zip", "olcovers87-L.zip"),
        LEGACY_VIEW.replace("olcovers86-L.zip", "other.zip"),
        LEGACY_VIEW.replace("863160-L.jpg", "%2e%2e%2f863160-L.jpg"),
        LEGACY_VIEW.replace("863160-L.jpg", "863160-M.jpg"),
        LEGACY_VIEW.replace("ia801407.us.archive.org", "other.archive.org"),
        LEGACY_VIEW + "&extra=1",
        LEGACY_VIEW + "&file=863160-L.jpg",
        LEGACY_VIEW.replace("https:", "http:"),
    ],
)
def test_reject_unsafe_legacy_archive(url):
    with pytest.raises(ValueError):
        origin(url, redirected=True)


@pytest.mark.asyncio
async def test_wrong_series_volume_language_and_edition_skip_image_requests(monkeypatch):
    cat = Catalogue()
    calls = []
    image = picture(902, 1300)
    correct = dict(
        title="Naruto Vol. 2",
        date="2003",
        publisher="VIZ Media",
        language="en",
        isbn="9781591161783",
        url="correct",
    )

    async def records(provider, title, volume, isbn):
        yield {
            **correct,
            "title": "Boruto Naruto Next Generations Vol. 2",
            "url": "boruto",
        }
        yield {**correct, "title": "Naruto Itachi's Story Vol. 2", "url": "novel"}
        yield {**correct, "title": "Naruto Vol. 3", "url": "wrong-volume"}
        yield {**correct, "title": "Naruto 3-in-1 Vol. 2", "url": "omnibus"}
        yield {**correct, "language": "ja", "url": "japanese"}
        yield correct

    async def fetch(url):
        calls.append(url)
        return image

    monkeypatch.setattr(cat, "records", records)
    monkeypatch.setattr(cat, "fetch", fetch)
    rows, _ = await cat.search(
        ["Naruto"],
        "2",
        Edition(publisher="VIZ Media"),
        {},
        Options(providers=["Open Library"]),
    )
    # Contradictory ISBN metadata still blocks automatic verification, but the
    # matching title remains first for manual review and only its image is fetched.
    assert calls == ["correct"]
    assert rows[0]["title"] == "Naruto Vol. 2" and rows[0]["relevant"]
    assert not rows[0]["verified"]
    assert all(not r["relevant"] and not r["digest"] for r in rows[1:])


@pytest.mark.asyncio
async def test_prh_exact_isbn_and_native_large_cover(monkeypatch):
    from tankarr.cover_search import PRH, PRH_API, PRH_IMAGES

    code = "9781593070205"
    monkeypatch.setenv("TANKARR_PRH_API_KEY", "private-test-key")
    cat = Catalogue()
    image = picture(1300, 1960)
    calls = []
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)

    def respond(request):
        cat.next_request = 0
        calls.append(request.url.host)
        if request.url.host == "api.penguinrandomhouse.com":
            assert str(request.url).split("?")[0] == PRH_API + code
            assert request.url.params["api_key"] == "private-test-key"
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "data": {
                        "title": {
                            "isbn": int(code),
                            "title": "Berserk Volume 1",
                            "language": "E",
                            "consumerImprint": "Dark Horse Manga",
                            "onsale": "2003-11-04",
                            "_links": [
                                {
                                    "rel": "icon",
                                    "href": "https://images.randomhouse.com/cover/" + code,
                                }
                            ],
                        }
                    },
                },
            )
        assert str(request.url) == PRH_IMAGES + code + "?alt=none"
        assert "api_key" not in request.url.params
        return httpx.Response(200, content=image)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    rows, errors = await cat.search(
        ["Berserk"],
        "1",
        Edition(publisher="Dark Horse Comics"),
        {"isbn": code},
        Options(providers=[PRH]),
    )
    assert not errors
    assert best(rows)["width"] == 1300
    assert cat.image(best(rows)["digest"]) == image
    assert calls == ["api.penguinrandomhouse.com", "images.randomhouse.com"]


@pytest.mark.asyncio
async def test_prh_missing_key_never_makes_request(monkeypatch):
    from tankarr.cover_search import PRH

    monkeypatch.delenv("TANKARR_PRH_API_KEY", raising=False)
    cat = Catalogue()

    async def fetch(*args):
        pytest.fail("No request without a configured key")

    monkeypatch.setattr(cat, "fetch", fetch)
    rows, errors = await cat.search(
        ["Berserk"],
        "1",
        Edition(),
        {"isbn": "9781593070205"},
        Options(providers=[PRH]),
    )
    assert not rows and errors == [PRH]
    assert "Publisher API key not configured" in cat.diagnostics[0]


def test_prh_never_uses_arbitrary_image_url():
    from tankarr.cover_search import prh_record

    code = "9781593070205"
    data = {
        "isbn": code,
        "title": "Berserk Volume 1",
        "language": "E",
        "_links": [{"rel": "icon", "href": "https://127.0.0.1/cover/" + code}],
    }
    assert not prh_record(data, code)["url"]
    with pytest.raises(ValueError, match="ISBN"):
        prh_record(data, ISBN)
    for url in [
        "https://images.randomhouse.com.evil.test/cover/m/" + code,
        "https://images.randomhouse.com/cover/m/../" + code,
        "https://api.penguinrandomhouse.com/other/" + code,
        "http://images.randomhouse.com/cover/m/" + code,
    ]:
        with pytest.raises(ValueError):
            origin(url)


def test_prh_envelope_rejects_multiple_records():
    from tankarr.cover_search import prh_record

    with pytest.raises(ValueError, match="ambiguous"):
        prh_record({"status": "ok", "data": {"titles": [{}, {}]}}, ISBN)


def test_distributor_routes_restrict_isbn_and_publisher():
    from tankarr.cover_search import public_cover_source

    assert public_cover_source(ISBN, "VIZ Media LLC")["url"].endswith(
        f"cvr{ISBN}_{ISBN}_hr.jpg"
    )
    assert public_cover_source("9781593070205", "Dark Horse Manga")["url"] == (
        "https://prhcomics.com/book/?isbn=9781593070205"
    )
    assert not public_cover_source("9781593070206", "Dark Horse Manga")
    assert not public_cover_source("https://example.com", "Dark Horse Manga")
    assert not public_cover_source(ISBN, "Unknown publisher")


@pytest.mark.asyncio
async def test_public_prh_preview_is_one_request_without_credentials(monkeypatch):
    cat = Catalogue(api_key="google-secret")
    monkeypatch.setattr(cat, "prh_key", None)
    calls = []
    image = picture(1200, 1800)
    async def fetch(url, params=None):
        calls.append((url, params))
        return image
    monkeypatch.setattr(cat, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    code = "9781593070205"
    row = await cat.public_prh_preview(code, "Dark Horse Manga", Options())
    assert calls == [("https://images.penguinrandomhouse.com/cover/tif/" + code, {"alt": "none"})]
    assert row["width"] == 1200 and row["height"] == 1800
    assert row["verified"] is False and not best([row])
    with pytest.raises(ValueError):
        await cat.public_prh_preview(ISBN, "VIZ Media", Options())
    assert len(calls) == 1
    assert origin(calls[0][0]) == "images.penguinrandomhouse.com"
    with pytest.raises(ValueError):
        origin("https://images.penguinrandomhouse.com/author/123")


@pytest.mark.asyncio
async def test_explicit_viz_public_download_uses_fixed_url(monkeypatch):
    from tankarr.cover_search import public_cover_source
    cat = Catalogue()
    source = public_cover_source(ISBN, "VIZ Media")
    calls = []
    async def fetch(url, params=None):
        calls.append((url, params))
        return picture(1500, 2241)
    monkeypatch.setattr(cat, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    row = await cat.public_distributor_preview(ISBN, "VIZ Media", Options())
    assert calls == [(source["url"], None)]
    assert row["width"] == 1500 and not row["verified"]
    assert origin(source["url"]) == "d28hgpri8am2if.cloudfront.net"
    for url in (source["url"] + "?x=1", source["url"].replace("_" + ISBN, "_9781593070205")):
        with pytest.raises(ValueError):
            origin(url)


@pytest.mark.asyncio
async def test_prh_tiff_download_keeps_native_dimensions(monkeypatch):
    import io
    from PIL import Image
    cat = Catalogue()
    source = io.BytesIO()
    with Image.open(io.BytesIO(picture(1500, 2200))) as im:
        im.save(source, "TIFF", compression="tiff_lzw")
    calls = []
    async def fetch(url, params=None):
        calls.append(url)
        return source.getvalue()
    monkeypatch.setattr(cat, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    code = "9781612620244"
    row = await cat.public_distributor_preview(code, "Kodansha Comics", Options())
    assert calls == ["https://images.penguinrandomhouse.com/cover/tif/" + code]
    assert row["source_url"] == calls[0]
    assert (row["width"], row["height"]) == (1500, 2200)
    assert not row["verified"]
    with Image.open(io.BytesIO(cat.image(row["digest"]))) as im:
        assert im.format == "PNG"
        assert im.size == (1500, 2200)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 429, 404])
async def test_prh_native_fallback_only_on_missing_format(monkeypatch, status):
    cat = Catalogue()
    calls = []
    async def fetch(url, params=None):
        calls.append(url)
        if "/tif/" in url:
            raise httpx.HTTPStatusError(
                "fixture", request=httpx.Request("GET", url),
                response=httpx.Response(status),
            )
        return picture(1300, 1900)
    monkeypatch.setattr(cat, "fetch", fetch)
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)
    if status != 404:
        with pytest.raises(httpx.HTTPStatusError):
            await cat.public_distributor_preview("9781593070205", "Dark Horse Manga", Options())
        assert len(calls) == 1
    else:
        row = await cat.public_distributor_preview("9781593070205", "Dark Horse Manga", Options())
        assert len(calls) == 2
        assert "/m/" in row["source_url"]
