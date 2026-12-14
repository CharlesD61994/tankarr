"""Conservative, English-only edition matching. No arbitrary image URLs."""

import asyncio
import hashlib
import io
import re
import shutil
import subprocess
import time
from collections import OrderedDict
from typing import Literal
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageChops, ImageFilter, ImageStat
from pydantic import BaseModel, Field


class Options(BaseModel):
    automatic: bool = False
    assembly: bool = False
    embed: bool = False
    batch: bool = False
    retry: bool = False
    publisher: str = Field("", max_length=120)
    language: Literal["en"] = "en"
    providers: list[Literal["Google Books", "Open Library"]] = [
        "Google Books",
        "Open Library",
    ]
    minimum: tuple[int, int] = (800, 1200)
    recommended: tuple[int, int] = (1200, 1800)
    preferred: tuple[int, int] = (1600, 2400)


class Edition(BaseModel):
    publisher: str = Field("", max_length=120)
    kind: Literal["standard", "omnibus", "collector", "special"] = "standard"
    english_title: str = Field("", max_length=200)


def inspect_image(data, options):
    if len(data) > 20 * 1024**2:
        raise ValueError("Image too large")
    with Image.open(io.BytesIO(data)) as im:
        w, h = im.size
        if (
            w * h > 40000000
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
            defects.append("possible watermark")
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


def match(row, titles, volume, edition, book):
    title = norm(row["title"])
    row["kind"] = "standard"
    for token, kind in (
        ("omnibus", "omnibus"),
        ("in 1", "omnibus"),
        ("collector", "collector"),
        ("deluxe", "special"),
        ("edition", "special"),
        ("box set", "special"),
        ("special", "special"),
    ):
        if token in title:
            row["kind"] = kind
            break
    m = re.fullmatch(r"(.+?) (?:vol|volume) 0*([0-9]+)", title)
    row["volume"] = m[2] if m else "?"
    # A title is never evidence of an authorised edition by itself.
    return bool(
        m
        and m[1] in {norm(t) for t in titles}
        and m[2] == str(volume)
        and row["language"] in ("en", "eng")
        and norm(edition.publisher)
        and (
            not book.get("publisher")
            or norm(book["publisher"]) == norm(edition.publisher)
        )
        and norm(row["publisher"]) == norm(edition.publisher)
        and row["kind"] == edition.kind == "standard"
        and row["isbn"]
        and row["isbn"] == isbn13(book.get("isbn"))
        and not (
            book.get("release_date")
            and row["date"]
            and not str(book["release_date"]).startswith(row["date"])
            and not row["date"].startswith(str(book["release_date"]))
        )
    )


def best(rows):
    eligible = [r for r in rows if r["verified"] and r["level"] and not r["defects"]]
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


class Catalogue:
    def __init__(self):
        self.cache = OrderedDict()
        self.lock = asyncio.Lock()
        self.next_request = 0
        self.cooldown = {}

    async def fetch(self, url, params=None):
        key = (url, str(params))
        async with self.lock:
            now = time.monotonic()
            if key in self.cache and self.cache[key][0] > now:
                return self.cache[key][1]
            host = urlsplit(url).hostname
            if self.cooldown.get(host, 0) > now:
                raise ValueError("Provider cooling down")
            await asyncio.sleep(max(0, self.next_request - now))
            self.next_request = time.monotonic() + 1.1
            async with (
                httpx.AsyncClient(
                    timeout=10,
                    headers={
                        "User-Agent": "Tankarr/1.0 (https://github.com/Renzodef/tankarr)"
                    },
                ) as client,
                client.stream("GET", url, params=params) as res,
            ):
                if res.status_code == 429:
                    delay = res.headers.get("retry-after", "")
                    self.cooldown[host] = time.monotonic() + max(
                        60, int(delay) if delay.isdecimal() else 60
                    )
                res.raise_for_status()
                data = bytearray()
                async for chunk in res.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 20 * 1024**2:
                        raise ValueError("Oversize response")
            value = bytes(data)
            self.cache[key] = (now + 3600, value)
            while sum(len(v) for _, v in self.cache.values()) > 64 * 1024**2:
                self.cache.popitem(last=False)
            return value

    async def records(self, provider, title, volume, isbn):
        import json

        query = f"isbn:{isbn}" if isbn else f'"{title}" "Vol. {volume}"'
        if provider == "Google Books":
            data = json.loads(
                await self.fetch(
                    "https://www.googleapis.com/books/v1/volumes",
                    dict(q=query, maxResults=5, langRestrict="en"),
                )
            )
            for item in data.get("items", []):
                b = item["volumeInfo"]
                links = b.get("imageLinks", {})
                url = next(
                    (
                        links[k]
                        for k in ("extraLarge", "large", "medium", "small", "thumbnail")
                        if links.get(k)
                    ),
                    "",
                ).replace("http://", "https://", 1)
                if urlsplit(url).scheme != "https" or urlsplit(url).netloc not in (
                    "books.google.com",
                    "books.googleusercontent.com",
                ):
                    continue
                yield dict(
                    title=b.get("title", "") + " " + b.get("subtitle", ""),
                    publisher=b.get("publisher", ""),
                    language=b.get("language", ""),
                    date=b.get("publishedDate", ""),
                    isbn=next(
                        (
                            isbn13(i["identifier"])
                            for i in b.get("industryIdentifiers", [])
                            if i["type"] == "ISBN_13"
                        ),
                        "",
                    ),
                    url=url,
                )
        elif isbn:
            # Request one exact bibliographic record, never combine fields from a work.
            key = "ISBN:" + isbn
            records = json.loads(
                await self.fetch(
                    "https://openlibrary.org/api/books",
                    dict(bibkeys=key, format="json", jscmd="details"),
                )
            )
            b = records.get(key, {}).get("details", {})
            covers = b.get("covers", [])
            if not covers or not isinstance(covers[0], int) or covers[0] <= 0:
                return
            publishers = b.get("publishers", [])
            languages = b.get("languages", [])
            yield dict(
                title=b.get("title", "") + " " + b.get("subtitle", ""),
                publisher=publishers[0] if len(publishers) == 1 else "",
                language=languages[0]["key"].split("/")[-1]
                if len(languages) == 1
                else "",
                date=b.get("publish_date", ""),
                isbn=isbn if isbn in b.get("isbn_13", []) else "",
                url=f"https://covers.openlibrary.org/b/id/{covers[0]}-L.jpg?default=false",
            )
        else:
            data = json.loads(
                await self.fetch(
                    "https://openlibrary.org/search.json",
                    dict(q=query, fields="title,cover_i,edition_key", limit=3),
                )
            )
            for item in data.get("docs", []):
                if not isinstance(item.get("cover_i"), int):
                    continue
                # Work-level records can mix editions. Never infer an ISBN from them.
                yield dict(
                    title=item["title"],
                    publisher="",
                    language="",
                    date="",
                    isbn="",
                    url=f"https://covers.openlibrary.org/b/id/{item['cover_i']}-L.jpg?default=false",
                )

    async def search(self, titles, volume, edition, book, options):
        rows = []
        errors = []
        for provider in dict.fromkeys(options.providers):
            try:
                async for row in self.records(
                    provider, titles[0], volume, isbn13(book.get("isbn"))
                ):
                    row["provider"] = provider
                    row["verified"] = match(row, titles, volume, edition, book)
                    try:
                        content = await self.fetch(row.pop("url"))
                        row.update(
                            await asyncio.to_thread(inspect_image, content, options)
                        )
                        if row["verified"] and row["level"] and not row["defects"]:
                            warning = await asyncio.to_thread(
                                watermark_warning, content
                            )
                            if warning:
                                row["defects"].append(warning)
                        rows.append(row)
                    except (ValueError, OSError, httpx.HTTPError):
                        errors.append(provider)
            except (
                ValueError,
                OSError,
                httpx.HTTPError,
                KeyError,
                TypeError,
                AttributeError,
            ):
                errors.append(provider)
        rows.sort(
            key=lambda r: (
                r["verified"],
                not r["defects"],
                r["level"],
                r["width"] * r["height"],
            ),
            reverse=True,
        )
        return rows, sorted(set(errors))

    def image(self, digest):
        for expires, data in self.cache.values():
            if expires <= time.monotonic():
                continue
            if hashlib.sha256(data).hexdigest() == digest:
                return data
        raise ValueError("Preview expired. Search again.")
