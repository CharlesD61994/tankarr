import httpx
import pytest

from tankarr.cover_search import Catalogue, Edition, Options, best, origin, retry_delay
from tests.test_portable import picture

ISBN = "9781569319000"
ARCHIVE = (
    "https://archive.org/download/l_covers_0014/l_covers_0014_99.zip/0014998083-L.jpg"
)
MIRROR = ARCHIVE.replace("archive.org/download", "ia801234.us.archive.org/11/items")


@pytest.mark.asyncio
async def test_naruto_fallback(monkeypatch):
    calls = []
    cat = Catalogue()
    image = picture(902, 1300)
    monkeypatch.setenv("TANKARR_GOOGLE_BOOKS_API_KEY", "local-secret")
    monkeypatch.setattr("tankarr.cover_search.watermark_warning", lambda _: None)

    def respond(request):
        cat.next_request = 0
        calls.append(request.url.host)
        if request.url.host == "www.googleapis.com":
            assert request.headers["x-goog-api-key"] == "local-secret"
            return httpx.Response(429, headers={"Retry-After": "3600"})
        assert "x-goog-api-key" not in request.headers
        if request.url.host == "openlibrary.org":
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
            return httpx.Response(302, headers={"Location": MIRROR})
        assert str(request.url) == MIRROR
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
        "openlibrary.org",
        "covers.openlibrary.org",
        "archive.org",
        "ia801234.us.archive.org",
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
