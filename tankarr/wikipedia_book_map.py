"""Read standard collected-volume chapter lists from Wikipedia, as suggestions.

Explicit labels and initial unnumbered chapter sequences are extracted for
review. This is not edition verification and never writes to the library.
"""
from __future__ import annotations

import re
import json
from html import unescape
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from tankarr.chapter_map import canonical_label, prologue_index
from tankarr.source_numbering import prologue_ordinal

MAX_PAGE_BYTES = 12_000_000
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
    # Keep explicitly numbered prologues out of the ordinary numeric
    # parser. The generic prefix regex otherwise interprets "Prologue 1."
    # as chapter 1, colliding with the actual chapter 1 later in the work.
    if prologue_ordinal(text) is not None:
        return []
    # French tables can write "Chapitre 1 - Title" or "001 Title".
    # The initial prefixed sequence is kept numeric unless an actual reset
    # to 001 proves that a separate prefix exists (see inference below).
    prefixed = re.match(r"^(?:chapitre|chapter)\s+(\d{1,5})\s+[-–—]\s+\S", text, re.I)
    bare = re.match(r"^(\d{3,5})\s+\S", text)
    if prefixed or bare:
        return [canonical_label((prefixed or bare).group(1))]
    prefix = rf"(?:{re.escape(series_title)}|chapters?|chapitres?|ch\.?|chap\.?|episodes?|épisodes?)\s*"
    # A range is accepted only with a clear separator before the chapter
    # title. Numbers inside a title are never treated as chapter labels.
    match = re.match(
        rf"^(?:{prefix})?({_LABEL})(?:\s*[–—-]\s*({_LABEL}))?(?:\s*[.:：)](?:\s|$)|\s*[:：]\s*|\s+[\"“«])",
        text, re.I,
    )
    if not match:
        # French templates sometimes use a series prefix without whitespace.
        # Accept the article's title independently from a provider's display
        # name, which can include edition or language suffixes.
        match = re.match(rf"^[A-Za-z][A-Za-z ]{{0,60}}?\s*({_LABEL})\.(?:\s|$)", text)
        if match:
            label = canonical_label(match.group(1).replace("−", "-"))
            return [label] if label is not None else []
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


def infer_initial_prologues(books, unresolved, details):
    """Propose namespaced identities for the initial unnumbered chapter list.

    Require a continuous volume prefix from volume 1 and a first ordinary
    chapter explicitly numbered 1. Never infer a prologue after the first
    numbered chapter, nor silently convert a numbered decimal into one.
    """
    # Some lists explicitly number the opening stories in a different
    # namespace, then restart with 001. Reclassify only a complete initial
    # 1..N prefix, followed by an explicit restart, with no missing books.
    ordered = sorted(details, key=lambda e: (int(e["volume"]), e["position"]))
    prefixed = []
    for entry in ordered:
        m = re.match(r"^(?:chapitre|chapter)\s+(\d{1,5})\s+[-–—]\s+\S", entry["description"], re.I)
        if not m or int(m.group(1)) != len(prefixed) + 1:
            break
        prefixed.append(entry)
    if (
        prefixed and len(prefixed) < len(ordered)
        and ordered[len(prefixed)]["label"] == "1"
        and re.match(r"^0+1(?:\s|[.:])", ordered[len(prefixed)]["description"])
        and prefixed[0]["volume"] == "1"
        and len(prefixed) <= 1000
        and all(str(n) in books for n in range(1, int(ordered[len(prefixed)]["volume"]) + 1))
        and not any(int(e["volume"]) <= int(prefixed[-1]["volume"]) and (int(e["volume"]) < int(prefixed[-1]["volume"]) or e["position"] <= prefixed[-1]["position"]) for e in unresolved)
    ):
        for ordinal, entry in enumerate(prefixed, 1):
            label = f"prologue:{ordinal}"
            books[entry["volume"]][entry["position"]] = label
            entry["label"] = label
        return [dict(entry) for entry in prefixed]

    first = next((v for v in sorted(books, key=int) if books[v]), None)
    if first is None or books[first][0] != "1":
        return []
    prefix = [str(n) for n in range(1, int(first) + 1)]
    if any(v not in books for v in prefix):
        return []
    candidates = [entry for v in prefix for entry in unresolved if entry["volume"] == v and entry["position"] == 0]
    # An unmistakable bonus/afterword at the start is not evidence for a
    # prelude; leave the entire prefix unresolved rather than shifting ranks.
    if not candidates or any(re.search(r"\b(?:bonus|omake|extra|afterword|postface|recap|advertisement|preview|publicité)\b", entry["description"], re.I) for entry in candidates):
        return []
    if any(not any(entry["volume"] == v for entry in candidates) for v in prefix[:-1]):
        return []
    # English lists may group multiple unnumbered episodes into one
    # quoted title, e.g. a title ending "(2–6)". Count the explicit range
    # only inside the opening prefix; never parse the suffix as a number.
    expanded = []
    for entry in candidates:
        grouped = re.match(r'^["“«][^"”»]*\((\d{1,3})\s*[–—-]\s*(\d{1,3})\)["”»]', entry["description"])
        if grouped:
            lo, hi = map(int, grouped.groups())
            if not 1 <= lo <= hi or hi - lo > 30:
                return []
            expanded.extend({**entry, "part": part} for part in range(lo, hi + 1))
        else:
            expanded.append(entry)
    if len(expanded) > 1000:
        raise ValueError("Too many unnumbered initial chapters")
    # Explicitly printed prologue ordinals / 0A aliases must agree with
    # the inferred order, if present. Ambiguity remains visible.
    for ordinal, entry in enumerate(expanded, 1):
        explicit = prologue_ordinal(entry["description"])
        if explicit is not None and explicit != ordinal:
            return []
    added = []
    for ordinal, entry in enumerate(expanded, 1):
        label = f"prologue:{ordinal}"
        added.append({**entry, "label": label})
    for v in prefix:
        labels = [entry["label"] for entry in added if entry["volume"] == v]
        if not labels:
            continue
        for entry in details:
            if entry["volume"] == v:
                entry["position"] += len(labels)
        books[v][0:0] = labels
    for entry in candidates:
        unresolved.remove(entry)
    return added


def parse_volume_lists(html, series_title):
    parser = VolumeRows()
    parser.feed(html)
    books = {}
    unresolved = []
    current = None
    consumed = False
    chapter_count = 0
    details = []
    for row in parser.rows:
        cells = [_text(cell) for cell in row["cells"]]
        items = [_text(item) for item in row["items"] if _text(item)]
        # Some templates put a non-breaking space, volume label, or a
        # formatting marker around the first cell.
        volume_match = re.fullmatch(r"(?:tome|volume|vol\.?|n[°o])?\s*(\d{1,3})", cells[0], re.I) if cells else None
        if len(cells) >= 3 and volume_match and _ISBN.search(" ".join(cells[1:]).replace("–", "-").replace("‑", "-")):
            volume = str(int(volume_match.group(1)))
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
                for label in labels:
                    details.append({"volume": current, "position": len(books[current]), "label": label, "description": item[:250]})
                    books[current].append(label)
            else:
                unresolved.append({"volume": current, "position": len(books[current]), "description": item[:250]})
    prologues = infer_initial_prologues(books, unresolved, details)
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
            "duplicates": duplicates, "duplicate_entries": [entry for entry in details if entry["label"] in duplicates],
            "inferred_prologues": prologues}


def _template_fields(text):
    """Split a template's top-level parameters, not nested template pipes."""
    start = 0
    depth = links = 0
    fields = []
    i = 0
    while i < len(text):
        pair = text[i:i+2]
        if pair == "{{":
            depth += 1
            i += 2
            continue
        if pair == "}}":
            depth -= 1
            i += 2
            continue
        if pair == "[[":
            links += 1
            i += 2
            continue
        if pair == "]]":
            links -= 1
            i += 2
            continue
        if text[i] == "|" and depth == 0 and links == 0:
            fields.append(text[start:i])
            start = i + 1
        i += 1
    fields.append(text[start:])
    return fields


def parse_volume_wikitext(wikitext, series_title):
    """Read explicit TomeBD / Graphic novel list parameters from article source."""
    books = {}
    unresolved = []
    details = []
    for match in re.finditer(r"\{\{\s*(?:TomeBD|Graphic novel list(?:/[^|}\n]+)?)\s*\|", wikitext, re.I):
        depth = 1
        i = match.end()
        start = i
        while i < len(wikitext) and depth:
            pair = wikitext[i:i+2]
            if pair == "{{":
                depth += 1
                i += 2
            elif pair == "}}":
                depth -= 1
                if depth == 0:
                    break
                i += 2
            else:
                i += 1
        if depth:
            continue
        fields = {}
        for field in _template_fields(wikitext[start:i]):
            key, sep, value = field.partition("=")
            if sep:
                fields[key.strip().casefold()] = value.strip()
        volume = fields.get("volume") or fields.get("number")
        chapter_text = fields.get("chapitre") or fields.get("chapitres") or fields.get("chapterlist") or fields.get("chapters") or ""
        if not volume or not re.fullmatch(r"\d{1,3}", volume) or not 1 <= int(volume) <= MAX_BOOKS or not chapter_text:
            continue
        volume = str(int(volume))
        if volume in books:
            continue
        labels = []
        for line in chapter_text.splitlines():
            item = re.match(r"^\s*\*+\s*(.+)", line)
            if not item:
                continue
            text = re.sub(r"<ref\b[^>]*(?:/>|>.*?</ref>)", "", item.group(1), flags=re.I)
            text = re.sub(r"\[\[([^]|]+\|)?([^]]+)\]\]", r"\2", text)
            text = unescape(re.sub(r"<[^>]*>", "", text)).replace("'''", "").replace("''", "").strip()
            found = chapter_labels(text, series_title)
            if found:
                for label in found:
                    details.append({"volume": volume, "position": len(labels), "label": label, "description": text[:250]})
                    labels.append(label)
            elif text:
                unresolved.append({"volume": volume, "position": len(labels), "description": text[:250]})
        books[volume] = labels
        if sum(map(len, books.values())) > MAX_CHAPTERS:
            raise ValueError("Wikipedia map exceeds chapter limit")
    prologues = infer_initial_prologues(books, unresolved, details)
    volumes = [{"volume": v, "chapters": labels} for v, labels in sorted(books.items(), key=lambda pair: int(pair[0])) if labels]
    missing = [str(n) for n in range(1, max(map(int, books), default=0) + 1) if not books.get(str(n))]
    counts = Counter(label for book in volumes for label in book["chapters"])
    duplicates = sorted(label for label, count in counts.items() if count > 1)
    return {"books": volumes, "missing_volumes": missing, "unresolved": unresolved[:200],
            "unresolved_count": len(unresolved), "duplicates": duplicates,
            "duplicate_entries": [entry for entry in details if entry["label"] in duplicates],
            "inferred_prologues": prologues}


def _chapter_title_key(text):
    """Compare complete chapter titles, ignoring numbering and punctuation."""
    raw = str(text or "").strip().casefold()
    raw = re.sub(r"^(?:chapter|chapitre|episode|bleach)\s*", "", raw)
    raw = re.sub(r"^[-−]?\d+(?:\.\d+)?[a-z]?\s*[.:)\-–—]*\s*", "", raw)
    return " ".join(re.findall(r"[^\W_]+", raw))


def resolve_duplicate_labels(result, releases):
    """Resolve repeated printed numbers only against unambiguous mapped titles.

    Never invent a decimal identifier, drop a special, or change release data.
    All occurrences of a conflicting label must resolve together.
    """
    import copy

    result = copy.deepcopy(result)
    details = result.get("duplicate_entries", [])
    books = {book["volume"]: book["chapters"] for book in result["books"]}
    title_labels = {}
    for release in releases or ():
        if str(release.get("release_unit") or "chapter") == "volume" or str(release.get("numbering_status") or "mapped") != "mapped":
            continue
        title = _chapter_title_key(release.get("title"))
        label = canonical_label(release.get("canonical_chapter") or release.get("chapter"))
        if title and label is not None:
            title_labels.setdefault(title, set()).add(label)
    resolved = []
    for label in list(result["duplicates"]):
        conflicts = [entry for entry in details if entry["label"] == label]
        occurrences = sum(values.count(label) for values in books.values())
        if len(conflicts) < 2 or len(conflicts) != occurrences:
            # A cross-page collision may not have title evidence for every
            # occurrence. Do not resolve only a subset of the duplicates.
            continue
        reserved = {value for values in books.values() for value in values if value != label}
        proposed = []
        for entry in conflicts:
            key = _chapter_title_key(entry["description"])
            matches = title_labels.get(key, set()) if len(key.split()) >= 2 else set()
            if len(matches) != 1:
                break
            value = next(iter(matches))
            if value in reserved or value in proposed:
                break
            proposed.append(value)
        if len(proposed) != len(conflicts):
            continue
        for entry, value in zip(conflicts, proposed):
            books[entry["volume"]][entry["position"]] = value
            resolved.append({**entry, "matched_label": value})
        result["duplicates"].remove(label)
    result["duplicate_entries"] = [entry for entry in details if entry["label"] in result["duplicates"]]
    result["resolved_duplicates"] = resolved
    return result


async def _bounded_get(client, url, params=None):
    async with client.stream("GET", url, params=params) as response:
        response.raise_for_status()
        chunks = bytearray()
        async for chunk in response.aiter_bytes():
            chunks.extend(chunk)
            if len(chunks) > MAX_PAGE_BYTES:
                raise ValueError("response exceeds size limit")
    return bytes(chunks)


def _article_title_candidates(title):
    # MediaWiki normalizes the first character only. Do not use a source's
    # all-uppercase display title verbatim as part of an article title.
    title = " ".join(title.replace("_", " ").split())
    variants = [title.title(), title.capitalize(), title] if title.isupper() else [title, title.title(), title.capitalize()]
    return list(dict.fromkeys(variants))


def _title_key(value):
    return " ".join(value.replace("_", " ").split()).casefold()


async def _resolve_article(client, lang, article):
    """Use MediaWiki search to resolve the exact title regardless of casing.

    Never silently accept an unrelated search hit or a different edition.
    """
    payload = json.loads(await _bounded_get(
        client, f"https://{lang}.wikipedia.org/w/api.php",
        {"action": "query", "list": "search", "srsearch": article,
         "srnamespace": "0", "srlimit": "5", "srprop": "",
         "format": "json", "formatversion": "2"},
    ))
    key = _title_key(article)
    for hit in payload.get("query", {}).get("search", []):
        candidate = hit.get("title", "")
        if _title_key(candidate) == key:
            return candidate
    return article


_PART_SUFFIX = re.compile(
    r"\s*\((?:part(?:ie)?\s+[ivxlcdm\d]+(?:\s*,\s*volumes?\s+\d+\s*[-–—]\s*\d+)?"
    r"|\d+(?:re|e|ème|ère)?\s+partie|(?:volumes?|tomes?)\s+\d+\s*[-–—]\s*\d+)\)$",
    re.I,
)


def _article_family(article):
    return _title_key(_PART_SUFFIX.sub("", article))


async def _discover_parts(client, lang, article):
    """Find numbered/part subarticles of the same list, never other editions."""
    root = _PART_SUFFIX.sub("", article)
    payload = json.loads(await _bounded_get(
        client, f"https://{lang}.wikipedia.org/w/api.php",
        {"action": "query", "list": "search", "srsearch": f'intitle:"{root}"',
         "srnamespace": "0", "srlimit": "20", "srprop": "",
         "format": "json", "formatversion": "2"},
    ))
    return list(dict.fromkeys(
        hit["title"] for hit in payload.get("query", {}).get("search", [])
        if isinstance(hit.get("title"), str)
        and _PART_SUFFIX.search(hit["title"])
        and _article_family(hit["title"]) == _article_family(root)
    ))[:8]


def _merge_article_parts(parts):
    """Merge only disjoint or identical volume maps from one article family."""
    books = {}
    unresolved = []
    missing = set()
    duplicate_entries = []
    prologues = []
    count = 0
    for result in parts:
        for book in result["books"]:
            volume = book["volume"]
            if volume in books and books[volume] != book["chapters"]:
                raise ValueError(f"Conflicting book {volume} across Wikipedia parts")
            books[volume] = book["chapters"]
        missing.update(result.get("missing_volumes", []))
        unresolved.extend(result.get("unresolved", []))
        count += result.get("unresolved_count", 0)
        duplicate_entries.extend(result.get("duplicate_entries", []))
        prologues.extend(result.get("inferred_prologues", []))
    labels = Counter(label for chapters in books.values() for label in chapters)
    if sum(labels.values()) > MAX_CHAPTERS:
        raise ValueError("Wikipedia map exceeds chapter limit")
    duplicates = sorted(label for label, n in labels.items() if n > 1)
    missing.update(str(n) for n in range(1, max(map(int, books), default=0) + 1))
    return {
        "books": [{"volume": v, "chapters": books[v]} for v in sorted(books, key=int)],
        "missing_volumes": sorted(missing - books.keys(), key=int),
        "unresolved": unresolved[:200], "unresolved_count": count,
        "duplicates": duplicates,
        "duplicate_entries": list({(e["volume"], e["position"], e["label"]): e for e in duplicate_entries if e["label"] in duplicates}.values()),
        "inferred_prologues": list({(e["volume"], e["label"]): e for e in prologues}.values()),
    }


async def find_wikipedia_book_map(title, expected_books=None, page=None, language=None, releases=None):
    # Known hosts only, no arbitrary URL fetches or redirects to third parties.
    title = str(title).strip()[:180]
    if not title:
        raise ValueError("Series title is missing")
    if page:
        if language not in ("en", "fr"):
            raise ValueError("Wikipedia language must be en or fr")
        candidates = [(language, str(page).strip()[:240])]
    else:
        # Prefer the single French article before the English volume index,
        # which sometimes links to several chapter-list subpages.
        candidates = list(dict.fromkeys(
            (lang, pattern.format(name=name))
            for lang, pattern in (
                ("fr", "Liste des chapitres de {name}"),
                ("en", "List of {name} chapters"),
                ("en", "List of {name} volumes"),
                ("fr", "Liste des volumes de {name}"),
            )
            for name in _article_title_candidates(title)
        ))
    best = None
    attempts = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(6.0), follow_redirects=False,
        headers={"User-Agent": "Tankarr/1.0 (manga book-map lookup; https://github.com/CharlesD61994/tankarr)"},
    ) as client:
        visited = set()
        discovered = set()
        families = {}
        pending_parts = {}
        failed_parts = {}
        for index, (lang, article) in enumerate(candidates):
            key = (lang, _title_key(article))
            if key in visited:
                continue
            original_article = article
            try:
                article = await _resolve_article(client, lang, article)
            except (httpx.HTTPError, ValueError):
                # Search is a convenience, not a dependency. Try the direct
                # normalized title when MediaWiki search is unavailable.
                article = original_article
            resolved = article != original_article
            if resolved:
                attempts.append(f"{lang}: resolved {original_article} to {article}")
            # Only mark the case-folded title visited when search actually
            # resolves it, or the article is found (see below).
            # Try the source template first: much smaller than expanded
            # HTML and unaffected by nested/row-spanning table layouts.
            parsed = {}
            result = {"books": []}
            host = f"https://{lang}.wikipedia.org"
            api_url = f"{host}/w/api.php"
            base = {"action": "parse", "page": article, "format": "json",
                    "formatversion": "2", "redirects": "1"}
            for prop in ("wikitext", "text"):
                try:
                    payload = json.loads(await _bounded_get(client, api_url, {**base, "prop": f"{prop}|revid"}))
                    candidate = payload.get("parse") or {}
                    if not candidate.get(prop):
                        attempts.append(f"{lang}: {article} ({prop}): {payload.get('error', {}).get('code', 'missing content')}")
                        continue
                    parsed = candidate
                    visited.add(key)
                    article_title = str(candidate.get("title") or article)
                    prefix = re.sub(r"^(?:List of |Liste des chapitres de |Liste des volumes de )", "", article_title, flags=re.I)
                    prefix = re.sub(r"\s+(?:chapters|volumes)(?:\s.*)?$", "", prefix, flags=re.I)
                    extracted = parse_volume_wikitext(candidate[prop], prefix) if prop == "wikitext" else parse_volume_lists(candidate[prop], prefix)
                    attempts.append(f"{lang}: {article} ({prop}): {len(extracted['books'])} books")
                    if len(extracted["books"]) > len(result["books"]):
                        result = extracted
                    if result["books"] and not result.get("duplicates") and not result.get("missing_volumes") and (not expected_books or len(result["books"]) == expected_books):
                        break
                except httpx.HTTPStatusError as exc:
                    attempts.append(f"{lang}: {article} ({prop}): HTTP {exc.response.status_code}")
                except (httpx.HTTPError, ValueError) as exc:
                    attempts.append(f"{lang}: {article} ({prop}): {type(exc).__name__}")
            if not result["books"]:
                # The ordinary article may be accessible when /w/api.php
                # is rate limited or blocked. Do not follow external redirects.
                try:
                    page_url = f"{host}/wiki/{quote(article.replace(' ', '_'), safe='')}"
                    html = (await _bounded_get(client, page_url)).decode("utf-8", errors="replace")
                    result = parse_volume_lists(html, title)
                    visited.add(key)
                    attempts.append(f"{lang}: {article} (HTML page): {len(result['books'])} books")
                except httpx.HTTPStatusError as exc:
                    attempts.append(f"{lang}: {article} (HTML page): HTTP {exc.response.status_code}")
                except (httpx.HTTPError, ValueError) as exc:
                    attempts.append(f"{lang}: {article} (HTML page): {type(exc).__name__}")
            if resolved:
                visited.add(key)
            family = (lang, _article_family(article))
            if not page and family not in discovered and (not result["books"] or (expected_books and len(result["books"]) < expected_books) or result.get("missing_volumes")):
                discovered.add(family)
                try:
                    parts = await _discover_parts(client, lang, article)
                    fresh = [(lang, part) for part in parts if (lang, _title_key(part)) not in visited and _title_key(part) != _title_key(article)]
                    if fresh:
                        candidates[index + 1:index + 1] = fresh
                        pending_parts[family] = {_title_key(part) for _, part in fresh}
                        attempts.append(f"{lang}: found {len(fresh)} chapter-list subarticles")
                except (httpx.HTTPError, ValueError):
                    pass
            pending = pending_parts.get(family, set())
            if _title_key(article) in pending and not result["books"]:
                failed_parts.setdefault(family, set()).add(article)
            pending.discard(_title_key(article))
            parsed_title = str(parsed.get("title") or article)
            if result["books"]:
                families.setdefault(family, {})[parsed_title] = result
            if not families.get(family):
                continue
            sources = families[family]
            if len(sources) > 1:
                try:
                    result = _merge_article_parts(sources.values())
                except ValueError as exc:
                    attempts.append(f"{lang}: {exc}")
                    continue
            elif not result["books"]:
                result = next(iter(sources.values()))
            result = resolve_duplicate_labels(result, releases)
            result.update(
                source="Wikipedia", language=lang, article=parsed_title,
                url=f"https://{lang}.wikipedia.org/wiki/{quote(parsed_title.replace(' ', '_'), safe='')}",
                revision=parsed.get("revid"), expected_books=expected_books,
            )
            count = len(result["books"])
            result["attempts"] = list(attempts)
            result["warnings"] = [
                "Community catalogue, not publisher verification. Check your English edition and chapter labels before confirming."
            ]
            if len(sources) > 1:
                result["warnings"].append("Combined Wikipedia articles: " + " | ".join(sources))
            if failed_parts.get(family):
                result["warnings"].append("Could not extract all subarticles: " + " | ".join(sorted(failed_parts[family])))
            if result.get("inferred_prologues"):
                ordinals = set()
                for release in releases or ():
                    if str(release.get("release_unit") or "chapter") == "volume":
                        continue
                    ordinal = prologue_ordinal(release.get("title"), release.get("source_chapter"))
                    if ordinal:
                        ordinals.add(ordinal)
                inferred = result["inferred_prologues"]
                matched = sum(prologue_index(entry["label"]) in ordinals for entry in inferred)
                result["warnings"].append(f"{len(inferred)} initial unnumbered chapters proposed as prologues; {matched} have matching explicit source ordinals. Verify their order before confirming. No decimal labels were changed.")
                if matched != len(inferred):
                    result["warnings"].append("Some prologues have no matching source ordinal. They remain separate missing chapters rather than being guessed from decimal numbers.")
            if result["unresolved_count"]:
                result["warnings"].append(f'{result["unresolved_count"]} list entries have no recognized numeric label (including possible bonuses). Review them before assembly.')
            if result["missing_volumes"]:
                result["warnings"].append("No numbered chapters found for volumes: " + ", ".join(result["missing_volumes"]))
            if expected_books and count != expected_books:
                result["warnings"].append(f"Found {count} mapped books; your edition expects {expected_books}.")
            if result["resolved_duplicates"]:
                result["warnings"].append("Repeated printed numbers matched to distinct existing source chapter labels by title. Review the matches.")
            if result["duplicates"]:
                result["warnings"].append("Conflicting duplicate labels: " + ", ".join(result["duplicates"][:30]) + ". These are not necessarily duplicate stories; review their titles and export source chapters to identify each one.")
            result["can_import"] = not pending and not failed_parts.get(family) and not result["missing_volumes"] and not result["duplicates"] and (not expected_books or count == expected_books)
            if not expected_books:
                result["warnings"].append("No independent edition book count is available; verify that the list is complete.")
            if best is None or count > len(best["books"]):
                best = result
            if result["can_import"]:
                return result
    if best is None:
        raise ValueError("Wikipedia lookup found no usable book list. " + " | ".join(attempts)[:1800])
    best["attempts"] = attempts
    return best
