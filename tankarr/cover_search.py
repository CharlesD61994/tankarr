"""Conservative, English-only edition matching. No arbitrary image URLs."""

import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
from collections import OrderedDict
from datetime import datetime
from typing import Literal
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx
from PIL import Image, ImageChops, ImageFilter, ImageStat
from pydantic import BaseModel, Field


class Options(BaseModel):
    automatic: bool = False
    assembly: bool = False
    embed: bool = False
    batch: bool = False
    retry: bool = False
    retry_hours: int = Field(24, ge=1, le=720)
    retry_limit: int = Field(3, ge=1, le=20)
    publisher: str = Field("", max_length=120)
    language: Literal["en"] = "en"
    providers: list[Literal["Google Books", "Open Library", "Penguin Random House"]] = [
        "Google Books",
        "Open Library",
    ]
    minimum: tuple[int, int] = (800, 1200)
    recommended: tuple[int, int] = (1200, 1800)
    preferred: tuple[int, int] = (1600, 2400)


class Edition(BaseModel):
    publisher: str = Field("", max_length=120)
    kind: Literal["standard", "omnibus", "collector", "special", "deluxe"] = "standard"
    english_title: str = Field("", max_length=200)


def inspect_image(data, options):
    if len(data) > 20 * 1024**2:
        raise ValueError("Image too large")
    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
        if (
            w * h > 30000000
            or im.format not in ("JPEG", "PNG", "WEBP")
            or getattr(im, "is_animated", False)
        ):
            raise ValueError("Unsupported image")
        im.load()
        gray = im.convert("L")
        edges = gray.filter(ImageFilter.FIND_EDGES)
        detail = (
            ImageStat.Stat(edges.crop((2, 2, w - 2, h - 2))).stddev[0]
            if min(w, h) > 4
            else 0
        )
        # Average hash is only a disagreement signal, never proof of identity.
        thumb = gray.resize((12, 16))
        mean = ImageStat.Stat(thumb).mean[0]
        visual = sum((value >= mean) << i for i, value in enumerate(thumb.tobytes()))
        tables = getattr(im, "quantization", {})
        defects = []
        if min(w, h) >= 64:
            # Nearest-neighbour enlargements often repeat entire pixel pairs.
            for dx, dy in ((1, 0), (0, 1)):
                diff = ImageChops.difference(gray, ImageChops.offset(gray, dx, dy))
                if diff.histogram()[0] > w * h * 0.78:
                    defects.append("possible pixelation")
                    break
        if any(
            "watermark" in str(im.info.get(k, "")).lower()
            for k in ("comment", "description", "Description")
        ):
            defects.append("watermark metadata")
        low, high = gray.getextrema()
        if low == high:
            defects.append("blank image")
        if detail < 6:
            defects.append("low detail")
        if 0 in tables and sum(tables[0]) / 64 > 70:
            defects.append("heavy compression")
        if not 0.45 < w / h < 0.95:
            defects.append("check proportions")
        level = sum(
            w >= x and h >= y
            for x, y in (options.minimum, options.recommended, options.preferred)
        )
        return dict(
            width=w,
            height=h,
            format=im.format,
            size=len(data),
            quality=["below minimum", "acceptable", "recommended", "preferred"][level],
            level=level,
            defects=defects,
            detail=round(detail, 2),
            visual=hex(visual),
            digest=hashlib.sha256(data).hexdigest(),
        )


def watermark_warning(data):
    """Treat visible preview stamps and third-party URLs as a reason to review."""
    binary = shutil.which("tesseract")
    if not binary:
        return "watermark check unavailable"
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((1000, 1500))
        sample = io.BytesIO()
        image.convert("L").save(sample, "PNG")
    try:
        output = subprocess.run(
            [binary, "stdin", "stdout", "-l", "eng", "--psm", "11"],
            input=sample.getvalue(),
            capture_output=True,
            check=True,
            timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return "watermark check unavailable"
    if re.search(
        rb"(?i)\b(sample|preview|watermark|unlicensed|not for sale|www[.]|https?://)|[.](com|net|org)\b",
        output.stdout,
    ):
        return "possible watermark"
    return None


def norm(value):
    return " ".join(re.findall(r"\w+", str(value or "").casefold()))


def isbn13(value):
    s = re.sub(r"[- ]", "", str(value or ""))
    if (
        re.fullmatch(r"97[89][0-9]{10}", s)
        and sum(int(c) * (1 + 2 * (i % 2)) for i, c in enumerate(s)) % 10 == 0
    ):
        return s
    return ""


# Canonical aliases only for English publishing imprints, not fuzzy substrings.
PUBLISHERS = {
    "viz": "VIZ Media",
    "viz media": "VIZ Media",
    "viz media llc": "VIZ Media",
    "kodansha comics": "Kodansha Comics",
    "kodansha usa": "Kodansha Comics",
    "kodansha usa publishing": "Kodansha Comics",
    "yen press": "Yen Press",
    "yen press llc": "Yen Press",
    "seven seas entertainment": "Seven Seas Entertainment",
    "seven seas entertainment llc": "Seven Seas Entertainment",
    "dark horse comics": "Dark Horse Comics",
    "dark horse manga": "Dark Horse Comics",
    "dark horse books": "Dark Horse Comics",
    "square enix manga books": "Square Enix Manga & Books",
}


def publisher(value):
    return PUBLISHERS.get(norm(value), norm(value))


def date_key(value):
    if not value:
        return ""
    for pattern in ("%Y-%m-%d", "%Y-%m", "%Y", "%B %d, %Y", "%b %d, %Y", "%B %Y"):
        try:
            parsed = datetime.strptime(str(value), pattern)
        except ValueError:
            continue
        precision = 10 if "%d" in pattern else 4 if pattern == "%Y" else 7
        return parsed.date().isoformat()[:precision]
    return None


def compatible_dates(*dates):
    keys = {date_key(value) for value in dates if value}
    return None not in keys and all(max(keys, key=len).startswith(key) for key in keys)


def minor_date_difference(*dates):
    """A bounded day-level discrepancy, never a different year or month."""
    keys = {date_key(value) for value in dates if value}
    if None in keys:
        return False
    exact = sorted(key for key in keys if len(key) == 10)
    if len(exact) < 2 or exact[0][:7] != exact[-1][:7]:
        return False
    if not all(exact[0].startswith(key) for key in keys if len(key) < 10):
        return False
    return (datetime.fromisoformat(exact[-1]) - datetime.fromisoformat(exact[0])).days <= 14


# Remove only a recognised edition label. Leave unknown text in place so that
# ranges, box sets, novels and spin-offs cannot collapse into a standard title.
LABELS = {
    "omnibus": r"(?:omnibus(?: edition)?|[2-9] in 1(?: edition)?)",
    "collector": r"collector(?: s)? edition",
    "deluxe": r"deluxe(?: edition)?",
    "special": r"special edition",
}


def matches_identity(row, titles, volume, edition):
    title = norm(row["title"])
    row["kind"] = "standard"
    for kind, pattern in LABELS.items():
        cleaned, count = re.subn(rf"\b{pattern}\b", " ", title, count=1)
        if count:
            row["kind"] = kind
            title = norm(cleaned)
            break
    m = re.fullmatch(r"(.+?) (?:vol|volume) 0*([0-9]+)", title)
    row["volume"] = m[2] if m else "?"
    return bool(
        m
        and m[1] in {norm(t) for t in titles if t}
        and m[2] == str(volume)
        and row["language"] in ("en", "eng")
        and row["kind"] == edition.kind
    )


def describes(row, titles, volume, edition, book):
    identity = matches_identity(row, titles, volume, edition)
    expected = publisher(edition.publisher or book.get("publisher"))
    actual = publisher(row["publisher"])
    return bool(
        identity
        and actual
        and (actual == expected if expected else actual in PUBLISHERS.values())
        and (not book.get("publisher") or publisher(book["publisher"]) == actual)
        and isbn13(row["isbn"])
        and (
            compatible_dates(book.get("release_date"), row["date"])
            or (
                (not book.get("isbn") or isbn13(book["isbn"]) == row["isbn"])
                and minor_date_difference(book.get("release_date"), row["date"])
            )
        )
        and not row.get("conflict")
    )


def match(row, titles, volume, edition, book):
    return describes(row, titles, volume, edition, book) and row["isbn"] == isbn13(
        book.get("isbn")
    )


def validate_editions(rows, titles, volume, edition, book):
    """Resolve before downloading. Low quality or missing images cannot hide a conflict."""
    reference = isbn13(book.get("isbn"))
    candidates = []

    def explain(records, reason):
        for record in records:
            record["verification_error"] = reason

    for row in rows:
        row.update(verified=False, sources=[])
        row.pop("verification_error", None)
        row.pop("verification_warning", None)
        if describes(row, titles, volume, edition, book):
            candidates.append(row)
        elif matches_identity(row, titles, volume, edition):
            row["verification_error"] = (
                "Publisher, ISBN, publication date or edition evidence does not match"
            )
    if book.get("isbn") and not reference:
        explain(candidates, "Invalid reference ISBN")
        return
    if not reference:
        if len({r["isbn"] for r in candidates}) != 1:
            explain(candidates, "No unique edition ISBN")
            return
        reference = candidates[0]["isbn"]
    same = [r for r in rows if r["isbn"] == reference]
    if not same or any(r not in candidates for r in same):
        explain(candidates, "Conflicting metadata for the reference ISBN")
        return
    if len({publisher(r["publisher"]) for r in same}) != 1:
        explain(candidates, "Catalogue publishers disagree")
        return
    dates = [book.get("release_date"), *(r["date"] for r in same)]
    sources = sorted({r["provider"] for r in same})
    date_warning = not compatible_dates(*dates)
    if date_warning and not (
        minor_date_difference(*dates) and (book.get("isbn") or len(sources) >= 2)
    ):
        explain(candidates, "Catalogue publication dates disagree")
        return
    if (
        not book.get("isbn")
        and len(sources) < 2
        and not (
            edition.publisher
            and any(r.get("confirmed_lookup") and date_key(r["date"]) for r in same)
        )
    ):
        explain(candidates, "Independent edition confirmation required")
        return
    for row in candidates:
        if row not in same:
            row["verification_error"] = "ISBN differs from reference edition"
    for row in same:
        row.update(verified=True, sources=sources)
        if date_warning:
            row["verification_warning"] = (
                "Minor publication date discrepancy (same month, up to 14 days); "
                "ISBN and edition identity agree"
            )

def blockers(row):
    return set(row["defects"]) & {
        "blank image",
        "heavy compression",
        "watermark metadata",
    }


def best(rows):
    eligible = [r for r in rows if r["verified"] and r["level"] and not blockers(r)]
    if len({r["isbn"] for r in eligible}) != 1:
        return None
    if any(
        (int(r["visual"], 16) ^ int(eligible[0]["visual"], 16)).bit_count() > 20
        for r in eligible
    ):
        return None
    return max(
        eligible, key=lambda r: (r["level"], r["width"] * r["height"], r["detail"])
    )


def google_url(links):
    for size in ("extraLarge", "large", "medium", "small", "thumbnail", "smallThumbnail"):
        raw = links.get(size)
        if not isinstance(raw, str):
            continue
        url = raw.replace("http://", "https://", 1)
        parsed = urlsplit(url)
        if (
            parsed.scheme == "https"
            and parsed.netloc in ("books.google.com", "books.googleusercontent.com")
            and "\\" not in url
        ):
            return url
    return ""


def identifiers(values):
    codes = {isbn13(code) for code in values}
    return codes.pop() if len(codes) == 1 else ""


def from_isbn10(value):
    raw = re.sub(r"[- ]", "", str(value)).upper()
    if not re.fullmatch(r"[0-9]{9}[0-9X]", raw):
        return ""
    if sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(raw)) % 11:
        return ""
    prefix = "978" + raw[:9]
    return prefix + str(
        -sum((1 + 2 * (i % 2)) * int(c) for i, c in enumerate(prefix)) % 10
    )


def open_edition(b, requested=""):
    covers = list(dict.fromkeys(
        c for c in (b.get("covers") or [])
        if type(c) is int and 0 < c < 10**15
    ))[:3]
    publishers = b.get("publishers") or []
    languages = b.get("languages") or []
    code = identifiers(
        [*(b.get("isbn_13") or []), *(from_isbn10(v) for v in b.get("isbn_10") or [])]
    )
    title = " ".join(filter(None, [b.get("title"), b.get("subtitle")]))
    label = norm(b.get("edition_name"))
    return dict(
        title=title,
        publisher=publishers[0] if len(publishers) == 1 else "",
        language=languages[0]["key"].split("/")[-1] if len(languages) == 1 else "",
        date=b.get("publish_date", ""),
        isbn=code,
        conflict=bool(
            (requested and requested != code)
            or (
                label
                and label not in norm(title)
                and label not in ("first edition", "1st edition", "1 edition")
            )
        ),
        url=f"https://covers.openlibrary.org/b/id/{covers[0]}-L.jpg?default=false"
        if covers
        else f"https://covers.openlibrary.org/b/isbn/{code}-L.jpg?default=false"
        if code and requested
        else "",
        alternate_urls=[
            f"https://covers.openlibrary.org/b/id/{c}-L.jpg?default=false"
            for c in covers[1:]
        ],
    )


def open_edition_variants(b, requested=""):
    record = open_edition(b, requested)
    alternatives = record.pop("alternate_urls")
    yield record
    for url in alternatives:
        yield {**record, "url": url}


PRH = "Penguin Random House"
PRH_API = "https://api.penguinrandomhouse.com/resources/v2/title/domains/PRH.US/titles/"
PRH_IMAGES = "https://images.randomhouse.com/cover/m/"
PRH_PUBLIC_IMAGES = "https://images.penguinrandomhouse.com/cover/m/"
PRH_PUBLIC_PUBLISHERS = {
    "Dark Horse Comics", "Kodansha Comics", "Seven Seas Entertainment",
    "Square Enix Manga & Books",
}


def public_cover_source(code, imprint):
    """Return fixed distributor routes only for a valid ISBN and known imprint."""
    code = isbn13(code)
    if not code:
        return {}
    imprint = publisher(imprint)
    if imprint == "VIZ Media":
        return {
            "isbn": code, "publisher": imprint, "provider": "Simon & Schuster",
            # Fixed public file link; not a verified edition or catalogue API.
            "url": f"https://d28hgpri8am2if.cloudfront.net/book_images/cvr{code}_{code}_hr.jpg",
        }
    if imprint in PRH_PUBLIC_PUBLISHERS:
        return {
            "isbn": code, "publisher": imprint, "provider": "PRH public image",
            "url": f"https://prhcomics.com/book/?isbn={code}",
        }
    return {}


def prh_record(data, code):
    """Parse the ISBN-specific publisher record, never infer language or title."""
    if isinstance(data, dict) and "data" in data:
        if data.get("status") not in (None, "ok") or data.get("error"):
            raise ValueError("Publisher returned an error")
        data = data["data"]
        if isinstance(data, dict) and isinstance(data.get("title"), dict):
            data = data["title"]
        elif isinstance(data, dict) and isinstance(data.get("titles"), list):
            records = data["titles"]
            if len(records) != 1:
                raise ValueError("Publisher returned ambiguous ISBN records")
            data = records[0]
    if not isinstance(data, dict) or isbn13(data.get("isbn")) != code:
        raise ValueError("Publisher ISBN mismatch")
    imprint = data.get("imprint") or {}
    title = " ".join(
        part
        for part in (data.get("title"), data.get("subtitle"))
        if isinstance(part, str) and part.strip()
    )
    language = data.get("language")
    if language == "E":
        language = "en"
    # The image URL is constructed from the verified ISBN, never from an
    # arbitrary API-provided link. The native large JPEG is not upscaled.
    icon = any(
        isinstance(link, dict)
        and link.get("rel") == "icon"
        and link.get("href") == "https://images.randomhouse.com/cover/" + code
        for link in (data.get("_links") or [])
    )
    return dict(
        title=title,
        publisher=data.get("consumerImprint") or imprint.get("description") or "",
        language=language if isinstance(language, str) else "",
        date=data.get("onsale") or "",
        isbn=code,
        url=(
            PRH_IMAGES + code + "?alt=none"
            if icon and data.get("hasCoverImage") is not False
            else ""
        ),
    )


def origin(url, *, redirected=False):
    """An archive URL is only a hop in an Open Library cover request."""
    parsed = urlsplit(url)
    paths = {
        "openlibrary.org": r"/(?:api/books|search\.json|books/OL[0-9]{1,15}M\.json)",
        "www.googleapis.com": r"/books/v1/volumes",
        "api.penguinrandomhouse.com": r"/resources/v2/title/domains/PRH\.US/titles/97[89][0-9]{10}",
        "images.randomhouse.com": r"/cover/m/97[89][0-9]{10}",
        "images.penguinrandomhouse.com": r"/cover/(?:m|d|tif)/97[89][0-9]{10}",
        "d28hgpri8am2if.cloudfront.net": r"/book_images/cvr(97[89][0-9]{10})_\1_hr\.jpg",
        "books.google.com": r"/(?:books/content|books|image)",
        "books.googleusercontent.com": r"/(?:books/content|books|image|content)",
        "covers.openlibrary.org": r"/b/(?:id|isbn)/[0-9]+-L\.jpg",
    }
    if redirected and re.fullmatch(
        r"(?:archive\.org|(?:ia|dn)[0-9]{3,8}\.us\.archive\.org)", parsed.netloc
    ):
        paths[parsed.netloc] = (
            r"/(?:download|[0-9]{1,3}/items)/"
            r"(?:l_covers_([0-9]{4})/l_covers_\1_[0-9]{2}\.zip/[0-9]{10}-L\.jpg"
            r"|olcovers([0-9]{1,6})/olcovers\2-L\.zip/[0-9]{1,10}-L\.jpg)"
        )
    # Internet Archive may redirect a ZIP member to its mirror extraction
    # endpoint. Permit only the two cover-specific parameters, never arbitrary
    # archive paths, additional options, or this endpoint as an initial URL.
    if (
        redirected
        and re.fullmatch(r"(?:ia|dn)[0-9]{3,8}\.us\.archive\.org", parsed.netloc)
        and parsed.path == "/view_archive.php"
    ):
        try:
            pairs = parse_qsl(
                parsed.query, strict_parsing=True, max_num_fields=2, errors="strict"
            )
        except ValueError as exc:
            raise ValueError("Unexpected catalogue origin") from exc
        query = dict(pairs)
        if (
            len(pairs) != 2
            or set(query) != {"archive", "file"}
            or not (
                (
                    re.fullmatch(
                        r"/[0-9]{1,3}/items/l_covers_([0-9]{4})/l_covers_\1_[0-9]{2}\.zip",
                        query["archive"],
                    )
                    and re.fullmatch(r"[0-9]{10}-L\.jpg", query["file"])
                )
                or (
                    re.fullmatch(
                        r"/[0-9]{1,3}/items/olcovers([0-9]{1,6})/olcovers\1-L\.zip",
                        query["archive"],
                    )
                    and re.fullmatch(r"[0-9]{1,10}-L\.jpg", query["file"])
                )
            )
        ):
            raise ValueError("Unexpected catalogue origin")
        paths[parsed.netloc] = r"/view_archive\.php"
    if (
        parsed.scheme != "https"
        or parsed.netloc not in paths
        or parsed.fragment
        or (parsed.netloc == "d28hgpri8am2if.cloudfront.net" and parsed.query)
        or not re.fullmatch(paths[parsed.netloc], parsed.path)
        or any(ord(c) < 33 or c == "\\" for c in url)
    ):
        raise ValueError("Unexpected catalogue origin")
    return parsed.netloc


def retry_delay(value):
    from email.utils import parsedate_to_datetime

    try:
        if value.strip().isascii() and value.strip().isdigit():
            return max(1, min(int(value), 2**53))
        return max(1, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 60


def describe_error(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return f"HTTP {code}" + (
            {429: " rate limited", 403: " forbidden", 404: " not found"}.get(
                code, " redirect refused" if 300 <= code < 400 else ""
            )
        )
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, ValueError) and str(exc).startswith("Provider cooling"):
        return str(exc)
    if isinstance(exc, ValueError) and str(exc) in (
        "Publisher API key not configured", "No usable PRH high-resolution image",
    ):
        return str(exc)
    if isinstance(exc, httpx.HTTPError):
        return "connection failed"
    return "invalid or oversized response"


class Catalogue:
    def __init__(self, api_key=None, database=None):
        self.database = database
        self.api_key = api_key or os.getenv("TANKARR_GOOGLE_BOOKS_API_KEY")
        self.prh_key = os.getenv("TANKARR_PRH_API_KEY")
        self.cache = OrderedDict()
        self.search_lock = asyncio.Lock()
        self.lock = asyncio.Lock()
        self.next_request = 0
        self.cooldown = {}
        self.digests = {}
        self.diagnostics = []

    async def _download(self, url, params):
        initial = origin(url)
        metadata = initial in (
            "www.googleapis.com",
            "openlibrary.org",
            "api.penguinrandomhouse.com",
        )
        visited = set()
        async with httpx.AsyncClient(
            timeout=8,
            follow_redirects=False,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "Tankarr/1.0 (https://github.com/Renzodef/tankarr)",
            },
        ) as client:
            for hop in range(5):
                host = origin(url, redirected=hop > 0)
                now = time.monotonic()
                if self.database and host not in self.cooldown:
                    expiry = float(
                        self.database.get_setting("covers.quota." + host) or 0
                    )
                    self.cooldown[host] = now + max(0, expiry - time.time())
                remaining = max(self.cooldown.get(h, 0) for h in (host, initial)) - now
                if remaining > 0:
                    raise ValueError(
                        f"Provider cooling down ({int(remaining) + 1}s)"
                        if initial in ("images.penguinrandomhouse.com", "d28hgpri8am2if.cloudfront.net")
                        else f"Provider cooling down (HTTP 429, {int(remaining) + 1}s)"
                    )
                await asyncio.sleep(max(0, self.next_request - now))
                self.next_request = time.monotonic() + 1.1
                headers = {}
                if host == "www.googleapis.com" and self.api_key:
                    headers["X-Goog-Api-Key"] = self.api_key
                async with client.stream(
                    "GET", url, params=params, headers=headers
                ) as res:
                    if res.status_code == 429 or (
                        initial in ("images.penguinrandomhouse.com", "d28hgpri8am2if.cloudfront.net")
                        and res.status_code == 403
                    ):
                        until = time.monotonic() + (
                            max(3600, retry_delay(res.headers.get("Retry-After", "")))
                            if res.status_code == 403
                            else retry_delay(res.headers.get("Retry-After", ""))
                        )
                        self.cooldown[host] = self.cooldown[initial] = until
                        if self.database:
                            self.database.apply_setting_changes(
                                {
                                    "covers.quota." + name: str(
                                        time.time() + until - time.monotonic()
                                    )
                                    for name in {host, initial}
                                }
                            )
                    if (
                        res.is_redirect
                        and initial == "covers.openlibrary.org"
                        and hop < 4
                    ):
                        next_url = urljoin(
                            str(res.url), res.headers.get("location", "")
                        )
                        try:
                            target = origin(next_url, redirected=True)
                        except ValueError:
                            res.raise_for_status()
                        if (
                            target == "covers.openlibrary.org"
                            or target.endswith(".archive.org")
                            or target == "archive.org"
                        ) and next_url not in visited:
                            visited.add(url)
                            url, params = next_url, None
                            continue
                    res.raise_for_status()
                    limit = (2 if metadata else 20) * 1024**2
                    if int(res.headers.get("content-length", "0")) > limit:
                        raise ValueError("Oversize response")
                    if res.headers.get("content-encoding", "identity").lower() not in (
                        "identity",
                        "gzip",
                        "deflate",
                    ):
                        raise ValueError("Unexpected response encoding")
                    data = bytearray()
                    async for chunk in res.aiter_bytes(65536):
                        if len(data) + len(chunk) > limit:
                            raise ValueError("Oversize response")
                        data.extend(chunk)
                    return bytes(data)
        raise ValueError("Redirect limit")

    async def fetch(self, url, params=None):
        key = (url, str(params))
        async with self.lock:
            now = time.monotonic()
            if key in self.cache and self.cache[key][0] > now:
                self.cache.move_to_end(key)
                return self.cache[key][1]
            async with asyncio.timeout(18):
                value = await self._download(url, params)
            self.cache[key] = (now + 3600, value)
            self.digests[key] = hashlib.sha256(value).hexdigest()
            while (
                len(self.cache) > 128
                or sum(len(v) for _, v in self.cache.values()) > 64 * 1024**2
            ):
                evicted, _ = self.cache.popitem(last=False)
                self.digests.pop(evicted, None)
            return value

    async def public_prh_preview(self, code, imprint, options):
        if public_cover_source(code, imprint).get("provider") != "PRH public image":
            raise ValueError("Unsupported public image source")
        return await self.public_distributor_preview(code, imprint, options)

    async def public_distributor_preview(self, code, imprint, options):
        """Fetch one explicitly requested public image; never crawl or retry."""
        source = public_cover_source(code, imprint)
        provider = source.get("provider")
        if provider not in ("PRH public image", "Simon & Schuster"):
            raise ValueError("Unsupported public image source")
        code = source["isbn"]
        if provider != "PRH public image":
            content = await self.fetch(source["url"])
            return await asyncio.to_thread(self.distributor_image_info, content, source, options)
        # Prefer the exact high-resolution download advertised on the public
        # PRH catalogue, then native JPEG alternatives if the format is missing
        # or unusable. Never retry a forbidden/rate-limited/network response.
        last_error = None
        for variant in ("tif", "m", "d"):
            url = f"https://images.penguinrandomhouse.com/cover/{variant}/{code}"
            try:
                raw = await self.fetch(url, {"alt": "none"})
                content = await asyncio.to_thread(self.portable_prh_image, raw)
                row = await asyncio.to_thread(
                    self.distributor_image_info, content, source, options, url
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (404, 410):
                    raise
                last_error = exc
                continue
            except (ValueError, OSError, Image.DecompressionBombError, SyntaxError) as exc:
                if isinstance(exc, ValueError) and str(exc).startswith("Provider cooling"):
                    raise
                last_error = exc
                continue
            async with self.lock:
                key = ("distributor-portable", row["digest"])
                self.cache[key] = (time.monotonic() + 3600, content)
                self.digests[key] = row["digest"]
                while len(self.cache) > 128 or sum(len(v) for _, v in self.cache.values()) > 64 * 1024**2:
                    evicted, _ = self.cache.popitem(last=False)
                    self.digests.pop(evicted, None)
            return row
        raise ValueError("No usable PRH high-resolution image") from last_error

    @staticmethod
    def portable_prh_image(raw):
        """Convert a single TIFF to a reader-compatible image at native dimensions."""
        if not raw or len(raw) > 20 * 1024**2:
            raise ValueError("Image too large")
        with Image.open(io.BytesIO(raw)) as im:
            if im.width * im.height > 30000000 or getattr(im, "n_frames", 1) != 1:
                raise ValueError("Unsupported image")
            if im.format != "TIFF":
                return raw
            im.load()
            rgb = im.convert("RGB")
            out = io.BytesIO()
            profile = im.info.get("icc_profile")
            if im.mode == "RGB" and profile:
                rgb.save(out, "PNG", icc_profile=profile)
            else:
                rgb.save(out, "PNG")
            if out.tell() <= 20 * 1024**2:
                return out.getvalue()
            # The archive accepts only bounded image files. Preserve dimensions
            # if the lossless encoding would exceed the existing size limit.
            out = io.BytesIO()
            rgb.save(out, "JPEG", quality=97, subsampling=0)
            if out.tell() > 20 * 1024**2:
                raise ValueError("Image too large")
            return out.getvalue()

    @staticmethod
    def distributor_image_info(content, source, options, source_url=None):
        provider = source["provider"]
        code = source["isbn"]
        url = source_url or (PRH_PUBLIC_IMAGES + code if provider == "PRH public image" else source["url"])
        info = inspect_image(content, options)
        if info["width"] < 256 or info["height"] < 384 or blockers(info):
            raise ValueError("Public image missing or unusable")
        warning = watermark_warning(content)
        if warning:
            info["defects"].append(warning)
        return {
            **info, "provider": provider, "isbn": code,
            "publisher": source["publisher"], "verified": False,
            "relevant": True, "sources": [], "source_url": url,
            "verification_warning": "Image-only result. Confirm the actual artwork and edition manually.",
        }

    async def records(self, provider, title, volume, isbn):
        query = f"isbn:{isbn}" if isbn else f'"{title}" "Vol. {volume}"'
        if provider == PRH:
            if not self.prh_key:
                raise ValueError("Publisher API key not configured")
            code = isbn13(isbn)
            if not code:
                return
            try:
                data = json.loads(
                    await self.fetch(PRH_API + code, {"api_key": self.prh_key})
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    return
                raise
            yield prh_record(data, code)
        elif provider == "Google Books":
            data = json.loads(
                await self.fetch(
                    "https://www.googleapis.com/books/v1/volumes",
                    dict(q=query, maxResults=5, langRestrict="en"),
                )
            )
            for item in data.get("items", [])[:5]:
                b = item.get("volumeInfo") or {}
                yield dict(
                    title=" ".join(filter(None, [b.get("title"), b.get("subtitle")])),
                    publisher=b.get("publisher", ""),
                    language=b.get("language", ""),
                    date=b.get("publishedDate", ""),
                    isbn=identifiers(
                        i.get("identifier")
                        for i in b.get("industryIdentifiers", [])
                        if i.get("type") == "ISBN_13"
                    ),
                    url=google_url(b.get("imageLinks") or {}),
                )
        elif provider == "Open Library" and isbn:
            key = "ISBN:" + isbn
            data = json.loads(
                await self.fetch(
                    "https://openlibrary.org/api/books",
                    dict(bibkeys=key, format="json", jscmd="details"),
                )
            )
            b = data.get(key, {}).get("details")
            if b:
                for record in open_edition_variants(b, isbn):
                    yield record
        elif provider == "Open Library":
            data = json.loads(
                await self.fetch(
                    "https://openlibrary.org/search.json",
                    dict(
                        q=query, fields="key,editions,editions.key", limit=3, lang="en"
                    ),
                )
            )
            # Only follow edition IDs. Never join titles/ISBNs/covers on a work.
            keys = dict.fromkeys(
                e.get("key", "")
                for work in data.get("docs", [])[:3]
                for e in work.get("editions", {}).get("docs", [])[:3]
            )
            for key in list(keys)[:3]:
                if re.fullmatch(r"/books/OL[0-9]{1,15}M", key):
                    b = json.loads(
                        await self.fetch(f"https://openlibrary.org{key}.json")
                    )
                    if b.get("key") == key:
                        for record in open_edition_variants(b):
                            yield record

    async def search(self, titles, volume, edition, book, options):
        async with self.search_lock, asyncio.timeout(100):
            return await self._search(titles, volume, edition, book, options)

    async def _search(self, titles, volume, edition, book, options):
        titles = list(
            dict.fromkeys(
                t.strip()
                for t in titles
                if isinstance(t, str) and t.strip() and len(t) <= 200
            )
        )
        self.diagnostics = []
        if not titles:
            return [], []
        reference = isbn13(book.get("isbn"))
        providers = list(dict.fromkeys(options.providers))
        errors = set()
        rows = []
        seen = {}

        async def collect(provider, title, code):
            try:
                async for row in self.records(provider, title, volume, code):
                    if not all(
                        isinstance(row[k], str) and len(row[k]) <= 512
                        for k in ("title", "publisher", "language", "date", "isbn")
                    ):
                        continue
                    key = (
                        provider,
                        *[
                            row[k]
                            for k in (
                                "title",
                                "publisher",
                                "language",
                                "date",
                                "isbn",
                                "url",
                            )
                        ],
                        row.get("conflict", False),
                    )
                    # An ISBN lookup can add a cover URL to an identical notice.
                    # Keep both images for comparison, but require the same edition.
                    if (
                        code
                        and row["isbn"] == code
                        and any(k[:-2] == key[:-2] and k[-1] == key[-1] for k in seen)
                    ):
                        row["confirmed_lookup"] = True
                    if key in seen:
                        if code and row["isbn"] == code:
                            seen[key]["confirmed_lookup"] = True
                        continue
                    seen[key] = row
                    row.update(
                        provider=provider,
                        digest="",
                        defects=[],
                        level=0,
                        width=0,
                        height=0,
                    )
                    rows.append(row)
            except (
                ValueError,
                OSError,
                httpx.HTTPError,
                KeyError,
                TypeError,
                AttributeError,
                IndexError,
            ) as exc:
                self.diagnostics.append(
                    f"{provider} · metadata · {describe_error(exc)}"
                )
                errors.add(provider)

        def has_matching_title(provider):
            return any(
                r["provider"] == provider
                and (not reference or r["isbn"] == reference)
                and describes(r, titles, volume, edition, book)
                for r in rows
            )

        # A known ISBN is a constraint, not a reason to abandon a more
        # specific title/volume query. Broad ISBN endpoints can return
        # unrelated or incomplete notices and inconsistent reprint dates.
        # Keep title search stable across initial discovery and later checks.
        for provider in providers:
            if provider == PRH:
                if reference:
                    await collect(provider, titles[0], reference)
                continue  # Publisher API is ISBN-only.
            for title in titles[:3]:
                await collect(provider, title, "")
                if provider in errors or has_matching_title(provider):
                    break
            # Exact ISBN lookup is still useful when a provider cannot
            # identify the requested edition using title and volume.
            if reference and provider not in errors and not has_matching_title(provider):
                await collect(provider, titles[0], reference)
        if not reference:
            codes = {
                r["isbn"] for r in rows if describes(r, titles, volume, edition, book)
            }
            if len(codes) == 1:
                code = codes.pop()
                for provider in providers:
                    if provider not in errors and (
                        not any(
                            r["isbn"] == code and r["provider"] == provider
                            for r in rows
                        )
                        or (
                            edition.publisher
                            and len({r["provider"] for r in rows if r["isbn"] == code})
                            == 1
                        )
                    ):
                        await collect(provider, titles[0], code)
        validate_editions(rows, titles, volume, edition, book)
        for row in rows:
            row["relevant"] = matches_identity(row, titles, volume, edition)
        rows.sort(
            key=lambda r: (
                not r["verified"],
                not r["relevant"],
                not describes(r, titles, volume, edition, book),
                providers.index(r["provider"]),
            )
        )
        # Prefer a first image from every verified provider before spending
        # the existing request budget on alternate covers from one catalogue.
        ranked = {}
        for row in rows:
            group = (row["verified"], row["relevant"], row["provider"])
            row["_image_rank"] = ranked.get(group, 0)
            if row["url"]:
                ranked[group] = row["_image_rank"] + 1
        rows.sort(key=lambda r: (
            not r["verified"], not r["relevant"], r["_image_rank"],
            providers.index(r["provider"]),
        ))
        budget = 6
        remaining = 64 * 1024**2
        for row in rows:
            row.pop("_image_rank", None)
            url = row.pop("url")
            if not row["relevant"]:
                row["image_error"] = "Excluded: series, volume, language or edition mismatch"
                continue
            if not url or budget <= 0 or remaining < 20 * 1024**2:
                continue
            budget -= 1
            try:
                content = await self.fetch(url)
                remaining -= len(content)
                row.update(await asyncio.to_thread(inspect_image, content, options))
                if row["verified"] and row["level"] and not blockers(row):
                    warning = await asyncio.to_thread(watermark_warning, content)
                    if warning:
                        row["defects"].append(warning)
            except (
                ValueError,
                OSError,
                httpx.HTTPError,
                Image.DecompressionBombError,
                SyntaxError,
            ) as exc:
                row["image_error"] = describe_error(exc)
                self.diagnostics.append(
                    f"{row['provider']} · image · {describe_error(exc)}"
                )
                errors.add(row["provider"])
        rows.sort(
            key=lambda r: (
                r["relevant"],
                bool(r["digest"]),
                r["verified"],
                describes(r, titles, volume, edition, book),
                not blockers(r),
                r["level"],
                r["width"] * r["height"],
            ),
            reverse=True,
        )
        return rows, sorted(errors)

    def image(self, digest):
        for key, (expires, data) in self.cache.items():
            if expires <= time.monotonic():
                continue
            if (self.digests.get(key) or hashlib.sha256(data).hexdigest()) == digest:
                return data
        raise ValueError("Preview expired. Search again.")
