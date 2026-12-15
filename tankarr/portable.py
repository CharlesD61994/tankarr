"""Reversible CBZ cover edits. A name alone never grants ownership."""

import hashlib
import json
import os
import shutil
import uuid
import zipfile
from copy import copy
from pathlib import Path
from xml.etree import ElementTree as ET

from tankarr.archive import (
    IMAGE_SUFFIXES,
    MAX_COMIC_INFO_BYTES,
    fsync_directory,
    sha256,
    validate_cbz,
)
from tankarr.cover_search import Options, inspect_image

MARK = b"Tankarr:front:v1:"
XML = "ComicInfo.xml"
ORIGINAL = "Tankarr.original-page"


def original_page(archive, cover):
    if not cover or b"|" not in cover.comment:
        return None
    data = json.loads(cover.comment.split(b"|", 1)[1])
    if not isinstance(data, dict) or "_first" not in data:
        return None
    name = data["_first"]
    if (
        not isinstance(name, str)
        or Path(name).name != name
        or "\\" in name
        or Path(name).suffix.lower() not in IMAGE_SUFFIXES
        or name in archive.namelist()
        or ORIGINAL not in archive.namelist()
    ):
        raise ValueError("Invalid cover signature")
    item = archive.getinfo(ORIGINAL)
    if item.file_size > 20 * 1024**2 or hashlib.sha256(
        archive.read(item)
    ).hexdigest() != data.get("_sha"):
        raise ValueError("Invalid cover signature")
    return item


def replace_xml(data, count, displaced, restore):
    root = parse(data)
    pages = root.find("Pages")
    if pages is None:
        pages = ET.SubElement(root, "Pages")
    seen = set()
    first = None
    for page in pages.findall("Page"):
        index = int(page.attrib["Image"])
        if (
            index in seen
            or not 0 <= index < count
            or (index and "FrontCover" in page.get("Type", ""))
        ):
            raise ValueError("Invalid page index")
        seen.add(index)
        if index == 0:
            first = page
    if restore:
        if first is None:
            raise ValueError("Invalid page index")
        pages.remove(first)
        if displaced["_attrs"]:
            pages.insert(0, ET.Element("Page", json.loads(displaced["_attrs"])))
    else:
        if "_attrs" not in displaced:
            displaced["_attrs"] = json.dumps(first.attrib) if first is not None else ""
        if first is not None:
            pages.remove(first)
        pages.insert(0, ET.Element("Page", Image="0", Type="FrontCover"))
    if not len(pages):
        root.remove(pages)
    total = root.find("PageCount")
    if total is None:
        total = ET.SubElement(root, "PageCount")
    total.text = str(count)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def owned(archive):
    marked = [i for i in archive.infolist() if i.comment.startswith(MARK)]
    if not marked:
        return None
    item = marked[0]
    if (
        len(marked) != 1
        or item.file_size > 20 * 1024**2
        or item.filename not in ("000000.jpg", "000000.png", "000000.webp")
        or item
        is not next(
            (
                i
                for i in archive.infolist()
                if Path(i.filename).suffix.lower() in IMAGE_SUFFIXES
            ),
            None,
        )
        or item.comment.split(b"|", 1)[0]
        != MARK + hashlib.sha256(archive.read(item)).hexdigest().encode()
    ):
        raise ValueError("Invalid cover signature")
    return item


def parse(data):
    if len(data) > MAX_COMIC_INFO_BYTES or b"<!DOCTYPE" in data.replace(b"\0", b""):
        raise ValueError("Unsafe ComicInfo")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("Invalid ComicInfo") from exc
    if len(root.findall("Pages")) > 1 or len(root.findall("PageCount")) > 1:
        raise ValueError("Duplicate ComicInfo sections")
    if root.tag != "ComicInfo":
        raise ValueError("Unexpected ComicInfo")
    return root


def refresh_xml(old, new, count):
    root = parse(old)
    for node in parse(new):
        if node.tag in ("GTIN", "Publisher") and root.findtext("GTIN"):
            continue
        if node.tag == "Pages":
            continue
        existing = root.find(node.tag)
        if existing is None:
            root.append(node)
        else:
            existing.text = node.text
    total = root.find("PageCount")
    if total is None:
        total = ET.SubElement(root, "PageCount")
    total.text = str(count)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def adjust(data, count, had, add, displaced):
    root = parse(data)
    pages = root.find("Pages")
    if pages is None:
        pages = ET.SubElement(root, "Pages")
    seen = set()
    for page in list(pages.findall("Page")):
        index = int(page.attrib["Image"])
        if index in seen or not 0 <= index < count + had:
            raise ValueError("Invalid page index")
        seen.add(index)
        if had and index == 0:
            if page.get("Type") != "FrontCover":
                raise ValueError("Missing cover page metadata")
            pages.remove(page)
        else:
            original = str(index - had)
            page.set("Image", str(index + add - had))
            if add and "FrontCover" in (
                part.strip() for part in page.get("Type", "").split(",")
            ):
                displaced[original] = page.attrib["Type"]
                page.set("Type", "Other")
            if not add and original in displaced:
                page.set("Type", displaced[original])
    if add:
        pages.insert(0, ET.Element("Page", Image="0", Type="FrontCover"))
    if not len(pages):
        root.remove(pages)
    total = root.find("PageCount")
    if total is None:
        total = ET.SubElement(root, "PageCount")
    total.text = str(count + add)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def edit(
    path,
    content,
    expected,
    commit,
    fallback=None,
    *,
    edition_verified=False,
    replace_first=False,
    journal=None,
):
    if path.is_symlink() or not expected or sha256(path) != expected:
        raise ValueError("Archive differs from ledger")
    temp = path.with_name(f".{uuid.uuid4().hex}.partial")
    backup = temp.with_suffix(".rollback")
    try:
        with zipfile.ZipFile(path) as src:
            previous = owned(src)
            if previous is None and content is None:
                return expected
            names = src.namelist()
            if len({n.casefold() for n in names}) != len(names) or any(
                n.casefold() == XML.casefold() and n != XML for n in names
            ):
                raise ValueError("Duplicate archive entries")
            items = [
                i for i in src.infolist() if i is not previous and i.filename != XML
            ]
            images = [
                i.filename
                for i in items
                if Path(i.filename).suffix.lower() in IMAGE_SUFFIXES
            ]
            original = original_page(src, previous)
            displaced = {}
            if replace_first:
                if (
                    previous
                    or not content
                    or not images
                    or any(n.casefold() == ORIGINAL.casefold() for n in names)
                ):
                    raise ValueError("Invalid cover signature")
                name = images[0]
                if (
                    name != min(images, key=str.casefold)
                    or Path(name).name != name
                    or "\\" in name
                    or src.getinfo(name).file_size > 20 * 1024**2
                ):
                    raise ValueError("Cannot safely sort cover first")
                original = src.getinfo(name)
                displaced = {
                    "_first": name,
                    "_sha": hashlib.sha256(src.read(original)).hexdigest(),
                }
                images.remove(name)
            if original:
                items.remove(original)
            if not images and not original:
                raise ValueError("No original pages")
            if XML in names:
                if src.getinfo(XML).file_size > MAX_COMIC_INFO_BYTES:
                    raise ValueError("Metadata too large")
                data = src.read(XML)
                if fallback and content:
                    root = parse(data)
                    for field in parse(fallback(len(images))):
                        if root.find(field.tag) is None:
                            root.append(field)
                        elif edition_verified and field.tag in ("GTIN", "Publisher"):
                            root.find(field.tag).text = field.text
                    data = ET.tostring(root, encoding="utf-8")
            elif fallback:
                data = fallback(len(images))
            else:
                raise ValueError("Missing metadata")
            if previous and b"|" in previous.comment:
                displaced = json.loads(previous.comment.split(b"|", 1)[1])
                if not isinstance(displaced, dict) or not all(
                    isinstance(v, str) for v in displaced.values()
                ):
                    raise ValueError("Invalid original page types")
            xml = (
                replace_xml(data, len(images) + 1, displaced, content is None)
                if original
                else adjust(
                    data,
                    len(images),
                    previous is not None,
                    content is not None,
                    displaced,
                )
            )
            with zipfile.ZipFile(temp, "x") as dst:
                dst.comment = src.comment
                if content is not None:
                    info = inspect_image(content, Options())
                    suffix = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[
                        info["format"]
                    ]
                    cover = zipfile.ZipInfo("000000." + suffix)
                    if (
                        images and cover.filename >= min(n.casefold() for n in images)
                    ) or any(Path(n).stem.strip("0") == "" for n in images):
                        raise ValueError("Cannot safely sort cover first")
                    first = min(images, key=str.casefold, default=None)
                    if (
                        first
                        and src.getinfo(first).file_size == len(content)
                        and src.read(first) == content
                    ):
                        raise ValueError(
                            "First original page already contains this cover"
                        )
                    cover.comment = MARK + info["digest"].encode()
                    if displaced:
                        cover.comment += b"|" + json.dumps(displaced).encode()
                        if len(cover.comment) > 65535:
                            raise ValueError("Too many page types")
                    dst.writestr(cover, content)
                if original:
                    dst.writestr(
                        ORIGINAL if content else displaced["_first"], src.read(original)
                    )
                for i in items:
                    with (
                        src.open(i) as reader,
                        dst.open(copy(i), "w", force_zip64=True) as writer,
                    ):
                        shutil.copyfileobj(reader, writer, 1024**2)
                dst.writestr(XML, xml)
        digest = validate_cbz(temp)["sha256"]
        with zipfile.ZipFile(temp) as check:
            parse(check.read(XML))
            original_page(check, owned(check))
            if bool(owned(check)) != (content is not None):
                raise ValueError("Invalid cover")
        shutil.copymode(path, temp)
        with temp.open("rb") as handle:
            os.fsync(handle.fileno())
        if journal:
            journal.publish(path, temp, digest, commit)
            return digest
        os.link(path, backup)
        try:
            if sha256(path) != expected:
                raise ValueError("Book changed")
            os.replace(temp, path)
            try:
                fsync_directory(path.parent)
                commit(digest)
            except BaseException:
                os.replace(backup, path)
                raise
        finally:
            if temp.exists():
                backup.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)
        return digest
    finally:
        temp.unlink(missing_ok=True)


def save_original(settings, content):
    import tempfile

    directory = settings.data_dir / "cover-originals"
    directory.mkdir(exist_ok=True)
    # Two byte-distinct originals can render to the same canonical JPEG.
    key = hashlib.sha256(content).hexdigest()
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            temporary.replace(directory / key)
            fsync_directory(directory)
        finally:
            temporary.unlink(missing_ok=True)
