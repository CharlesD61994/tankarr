"""Read standard collected-volume chapter lists from Wikipedia, as suggestions.

Only explicit labels are extracted. This is not an edition verification or a
source numbering correction, and never writes to the library.
"""
from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from tankarr.chapter_map import canonical_label

MAX_PAGE_BYTES = 4_000_000
MAX_BOOKS = 500
MAX_CHAPTERS = 10_000
_ISBN = re.compile(r"\b(?:97[89][\s-]?)?\d[\d\s-]{7,19}[\dX]\b", re.I)
_VOLUME = re.compile(r"^\d{1,3}$")
_LABEL = r"[-−]?\d{1,5}(?:\.\d{1,12})?"


class VolumeRows(HTMLParser):
    """Collect cells and list items of outer table rows; ignore citations."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.row = None
        self.cell = None
        self.item = None
        self.list_depth = 0
        self.sup = 0
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
        if tag == "sup":
            self.sup += 1
        if tag == "tr" and self.depth == 1:
            self.row = {"cells": [], "items": []}
            self.cell = None
            self.item = None
            self.list_depth = 0
        if self.row is None:
            return
        if tag in ("td", "th") and self.depth == 1:
            self.cell = []
            self.row["cells"].append(self.cell)
        if tag == "li":
            if self.list_depth == 0:
                self.item = []
                self.row["items"].append(self.item)
            self.list_depth += 1
        if tag == "br":
            self.handle_data(" ")

    def handle_endtag(self, tag):
        if tag == "sup":
            self.sup = max(0, self.sup - 1)
        if self.row is not None:
            if tag == "li":
                self.list_depth = max(0, self.list_depth - 1)
                if not self.list_depth:
                    self.item = None
            if tag in ("td", "th") and self.depth == 1:
                self.cell = None
            if tag == "tr" and self.depth == 1:
                self.rows.append(self.row)
                self.row = None
                self.cell = None
                self.item = None
        if tag == "table":
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self.sup or self.row is None:
            return
        if self.cell is not None:
            self.cell.append(data)
        if self.item is not None:
            self.item.append(data)


def _text(parts):
    return " ".join("".join(parts).split())


def chapter_labels(text, series_title):
    prefix = rf"(?:{re.escape(series_title)}|chapters?|chapitres?|episodes?|épisodes?)\s*"
    # A range is accepted only with a clear separator before the chapter
    # title. Numbers inside a title are never treated as chapter labels.
    match = re.match(
        rf"^(?:{prefix})?({_LABEL})(?:\s*[–—-]\s*({_LABEL}))?(?:\s*[.:：)](?:\s|$)|\s*[:：]\s*|\s+[\"“«])",
        text, re.I,
    )
    if not match:
        # A list item containing just a number is also explicit.
        match = re.fullmatch(rf"(?:{prefix})?({_LABEL})", text, re.I)
        if not match:
            return []
        start, end = match.group(1), None
    else:
        start, end = match.group(1), match.group(2)
    start = canonical_label(start.replace("−", "-"))
    if end is None:
        return [start] if start is not None else []
    end = canonical_label(end.replace("−", "-"))
    if start is None or end is None or "." in start or "." in end:
        return []
    lo, hi = int(start), int(end)
    if not 0 <= hi - lo <= 500:
        return []
    return [str(n) for n in range(lo, hi + 1)]


def parse_volume_lists(html, series_title):
    parser = VolumeRows()
    parser.feed(html)
    books = {}
    unresolved = []
    current = None
    consumed = False
    chapter_count = 0
    for row in parser.rows:
        cells = [_text(cell) for cell in row["cells"]]
        items = [_text(item) for item in row["items"] if _text(item)]
        if len(cells) >= 3 and _VOLUME.fullmatch(cells[0]) and _ISBN.search(" ".join(cells[1:])):
            volume = str(int(cells[0]))
            if not 1 <= int(volume) <= MAX_BOOKS:
                current = None
                continue
            # Repeated volume 1 after a completed run usually denotes an
            # omnibus/deluxe edition. Do not mix the two editions.
            if volume in books:
                current = None
                continue
            current = volume
            books[current] = []
            consumed = False
        if current is None or consumed or not items:
            continue
        consumed = True
        for item in items:
            labels = chapter_labels(item, series_title)
            if labels:
                chapter_count += len(labels)
                if chapter_count > MAX_CHAPTERS:
                    raise ValueError("Wikipedia map exceeds chapter limit")
                books[current].extend(labels)
            else:
                unresolved.append({"volume": current, "description": item[:250]})
    volumes = [{"volume": v, "chapters": labels} for v, labels in books.items() if labels]
    missing = [v for v, labels in books.items() if not labels]
    labels = [label for book in volumes for label in book["chapters"]]
    duplicates = sorted(label for label, count in Counter(labels).items() if count > 1)
    if len(labels) > MAX_CHAPTERS:
        raise ValueError("Wikipedia map exceeds chapter limit")
    if volumes:
        highest = max(int(book["volume"]) for book in volumes)
        missing = sorted(set(missing) | {str(n) for n in range(1, highest + 1) if str(n) not in books}, key=int)
    return {"books": volumes, "missing_volumes": missing,
            "unresolved": unresolved[:200], "unresolved_count": len(unresolved),
            "duplicates": duplicates}


async def find_wikipedia_book_map(title, expected_books=None, page=None, language=None):
    # Known hosts only, no arbitrary URL fetches or redirects to third parties.
    title = str(title).strip()[:180]
    if not title:
        raise ValueError("Series title is missing")
    if page:
        if language not in ("en", "fr"):
            raise ValueError("Wikipedia language must be en or fr")
        candidates = [(language, str(page).strip()[:240])]
    else:
        candidates = [
            ("en", f"List of {title} chapters"),
            ("fr", f"Liste des chapitres de {title}"),
            ("en", f"List of {title} volumes"),
            ("fr", f"Liste des volumes de {title}"),
        ]
    best = None
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(6.0), follow_redirects=False,
        headers={"User-Agent": "Tankarr/1.0 (manga book-map lookup; https://github.com/CharlesD61994/tankarr)"},
    ) as client:
        for lang, article in candidates:
            try:
                async with client.stream(
                    "GET", f"https://{lang}.wikipedia.org/w/api.php",
                    params={"action": "parse", "page": article, "prop": "text|revid",
                            "format": "json", "formatversion": "2", "redirects": "1"},
                ) as response:
                    response.raise_for_status()
                    chunks = bytearray()
                    async for chunk in response.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > MAX_PAGE_BYTES:
                            raise ValueError("Wikipedia response exceeds size limit")
                import json
                parsed = json.loads(chunks).get("parse", {})
                if not parsed.get("text"):
                    continue
                result = parse_volume_lists(parsed["text"], title)
            except (httpx.HTTPError, ValueError):
                continue
            if not result["books"]:
                continue
            parsed_title = str(parsed.get("title") or article)
            result.update(
                source="Wikipedia", language=lang, article=parsed_title,
                url=f"https://{lang}.wikipedia.org/wiki/{quote(parsed_title.replace(' ', '_'), safe='')}",
                revision=parsed.get("revid"), expected_books=expected_books,
            )
            count = len(result["books"])
            result["warnings"] = [
                "Community catalogue, not publisher verification. Check your English edition and chapter labels before confirming."
            ]
            if result["unresolved_count"]:
                result["warnings"].append(f'{result["unresolved_count"]} list entries have no recognized numeric label (including possible bonuses). Review them before assembly.')
            if result["missing_volumes"]:
                result["warnings"].append("No numbered chapters found for volumes: " + ", ".join(result["missing_volumes"]))
            if expected_books and count != expected_books:
                result["warnings"].append(f"Found {count} mapped books; your edition expects {expected_books}.")
            if result["duplicates"]:
                result["warnings"].append("Conflicting duplicate labels: " + ", ".join(result["duplicates"][:30]))
            result["can_import"] = not result["missing_volumes"] and not result["duplicates"] and (not expected_books or count == expected_books)
            if not expected_books:
                result["warnings"].append("No independent edition book count is available; verify that the list is complete.")
            if best is None or count > len(best["books"]):
                best = result
            if result["can_import"]:
                return result
    if best is None:
        raise ValueError("Wikipedia did not return a usable numbered volume list. Try the exact article title or import a JSON map.")
    return best
