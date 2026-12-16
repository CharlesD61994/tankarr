from __future__ import annotations

from xml.etree import ElementTree as ET

from tankarr.assembly_provenance import assembly_provenance
from tankarr.metadata.base import creator_roles

_CREDIT_FIELDS = {
    "writer": "Writer",
    "penciller": "Penciller",
    "inker": "Inker",
    "colorist": "Colorist",
    "letterer": "Letterer",
    "cover": "CoverArtist",
    "editor": "Editor",
    "translator": "Translator",
}


def build_comic_info(manga: dict, chapter: dict, page_count: int) -> bytes:
    root = ET.Element("ComicInfo")
    series_metadata = manga.get("metadata") or {}
    volume_metadata = chapter.get("metadata") or {}

    def add(name: str, value: object | None) -> None:
        if value is None or value == "":
            return
        ET.SubElement(root, name).text = str(value)

    chapter_number = chapter.get("chapter")
    volume_number = chapter.get("volume")
    is_chapter = chapter_number not in (None, "")
    is_comic = str(series_metadata.get("content_kind") or "").casefold() == "comic"
    book_metadata = volume_metadata if not is_chapter or is_comic else {}
    confirmation = book_metadata.get("content_edition_confirmation")
    # A manual attestation belongs to the confirmed content, not a later assembly.
    if confirmation and (
        not confirmation.get("content_sha256")
        or confirmation["content_sha256"] != chapter.get("local_import_sha256")
    ):
        book_metadata = dict(book_metadata)
        for field in ("publisher", "isbn", "content_edition_confirmation"):
            book_metadata.pop(field, None)
    if is_chapter:
        book_title = (
            f"Issue {chapter_number}" if is_comic else f"Chapter {chapter_number}"
        )
    elif volume_number not in (None, ""):
        book_title = f"Volume {volume_number}"
    else:
        book_title = "Special"
    add(
        "Title",
        book_metadata.get("title") or book_title,
    )
    add("Series", manga["title"])
    add("Number", chapter_number if chapter_number not in (None, "") else volume_number)
    add("Volume", volume_number)
    add(
        "Count",
        series_metadata.get("chapter_count")
        if is_chapter
        else series_metadata.get("book_count") or series_metadata.get("volume_count"),
    )
    add(
        "Summary",
        book_metadata.get("description")
        or series_metadata.get("description")
        or manga.get("description"),
    )
    creators = book_metadata.get("creators") or series_metadata.get("creators") or []
    credits: dict[str, dict[str, None]] = {}
    for item in creators:
        name = str(item.get("name") or "").strip()
        if not name or not item.get("role"):
            continue
        for role in creator_roles(item["role"]):
            if role in _CREDIT_FIELDS:
                credits.setdefault(role, {})[name] = None
    for role, field in _CREDIT_FIELDS.items():
        names = credits.get(role)
        if names:
            add(field, ", ".join(names))
        elif role == "writer":
            add(
                field,
                ", ".join(series_metadata.get("authors") or manga.get("authors", [])),
            )
    series_publisher = series_metadata.get("publisher")
    book_publisher = book_metadata.get("publisher")
    # An English chapter assembly is not proof of a particular commercial edition.
    # Keep the work-level imprint in provenance rather than labelling it as the book.
    assembled_english = (
        chapter.get("provider") == "assembled"
        and chapter.get("language") == "en"
        and not is_chapter
    )
    publisher = book_publisher or series_publisher
    if assembled_english and not book_metadata.get("isbn") and publisher == series_publisher:
        publisher = None
    add("Publisher", publisher)
    add("Genre", ", ".join(series_metadata.get("genres") or []))
    add("Tags", ", ".join(series_metadata.get("tags") or []))
    release_date = str(book_metadata.get("release_date") or "")
    add(
        "Year",
        release_date[:4] if len(release_date) >= 4 else series_metadata.get("year"),
    )
    if release_date:
        from datetime import date

        try:
            issued = date.fromisoformat(release_date[:10])
        except ValueError:
            pass
        else:
            add("Month", issued.month)
            add("Day", issued.day)
    add("LanguageISO", chapter["language"])
    links = book_metadata.get("links") or series_metadata.get("links") or []
    add(
        "Web",
        chapter.get("source_url")
        or next((item.get("url") for item in links if item.get("url")), None),
    )
    add("GTIN", book_metadata.get("isbn"))
    reading_direction = series_metadata.get("reading_direction")
    if reading_direction == "RIGHT_TO_LEFT":
        add("Manga", "YesAndRightToLeft")
    elif str(series_metadata.get("work_type") or "").casefold() == "manga":
        add("Manga", "Yes")
    add("PageCount", page_count)
    provenance = assembly_provenance(chapter.get("assembled_from"))
    notes = chapter.get("notes") or (provenance or {}).get("notes")
    if assembled_english and series_publisher and series_publisher != publisher:
        note = f"Series catalogue publisher: {series_publisher} (work-level metadata)"
        notes = "\n".join(filter(None, (notes, note)))
    confirmation = book_metadata.get("content_edition_confirmation")
    if assembled_english and confirmation:
        original = confirmation.get("original_publisher")
        marker = (
            f"Series catalogue publisher: {original} (work-level metadata); "
            "English content edition manually confirmed by user."
        )
        notes = "\n".join(filter(None, (notes, marker)))
    add("Notes", notes)
    add(
        "ScanInformation",
        "Downloaded via Tankarr from "
        f"{chapter.get('source_provider') or chapter['provider']}",
    )
    add("AgeRating", series_metadata.get("age_rating"))
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
