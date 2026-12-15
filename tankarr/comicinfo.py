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
    add(
        "Publisher",
        book_metadata.get("publisher") or series_metadata.get("publisher"),
    )
    add("Genre", ", ".join(series_metadata.get("genres") or []))
    add("Tags", ", ".join(series_metadata.get("tags") or []))
    release_date = str(book_metadata.get("release_date") or "")
    add(
        "Year",
        release_date[:4] if len(release_date) >= 4 else series_metadata.get("year"),
    )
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
    add("Notes", chapter.get("notes") or (provenance or {}).get("notes"))
    add(
        "ScanInformation",
        "Downloaded via Tankarr from "
        f"{chapter.get('source_provider') or chapter['provider']}",
    )
    add("AgeRating", series_metadata.get("age_rating"))
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def cover_comic_info(
    original: bytes,
    page_count: int,
    *,
    first_is_cover: bool,
    image_size: int,
    dimensions: tuple[int, int],
    refreshed: bytes | None = None,
) -> tuple[bytes, bool]:
    """Preserve page annotations and private metadata when installing a front cover."""

    root = _book_info_root(original, refreshed)
    pages = root.find("Pages")
    if pages is None:
        pages = ET.SubElement(root, "Pages")
    indexed: dict[int, ET.Element] = {}
    for page in pages.findall("Page"):
        index = int(page.get("Image", "-1"))
        if index < 0 or index >= page_count or index in indexed:
            raise ValueError("Invalid ComicInfo page index")
        indexed[index] = page
    front = indexed.get(0)
    if front is not None and "frontcover" in front.get("Type", "").lower().split(","):
        first_is_cover = True
    if not first_is_cover:
        for index, page in indexed.items():
            page.set("Image", str(index + 1))
        front = None
    if front is None:
        front = ET.Element("Page", Image="0")
        pages.insert(0, front)
    front.set("Type", "FrontCover")
    front.set("ImageSize", str(image_size))
    front.set("ImageWidth", str(dimensions[0]))
    front.set("ImageHeight", str(dimensions[1]))
    count = root.find("PageCount")
    if count is None:
        count = ET.SubElement(root, "PageCount")
    count.text = str(page_count + int(not first_is_cover))
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), first_is_cover


def refresh_book_info(original: bytes, refreshed: bytes) -> bytes:
    """Keep the page map on a later metadata-only publication."""
    root = _book_info_root(original, refreshed)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _book_info_root(original: bytes, refreshed: bytes | None) -> ET.Element:
    if b"<!DOCTYPE" in original.replace(b"\0", b"").upper():
        raise ValueError("Unexpected ComicInfo document type")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    root = ET.fromstring(original, parser=parser)
    if root.tag != "ComicInfo" or len(root.findall("Pages")) > 1:
        raise ValueError("Invalid ComicInfo document")
    if refreshed is not None:
        # A normal metadata refresh can still update Tankarr's fields. An
        # explicit cover save only changes page information.
        for field in ET.fromstring(refreshed):
            existing = root.find(field.tag)
            if existing is None:
                root.append(field)
            elif field.tag not in {"Notes", "ScanInformation"}:
                existing.text = field.text
    return root
