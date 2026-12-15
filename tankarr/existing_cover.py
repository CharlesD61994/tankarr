"""Read the actual first reader page, independently of any poster."""

import io
import zipfile

from PIL import Image, ImageChops, ImageStat

from tankarr.archive import MAX_COMIC_INFO_BYTES
from tankarr.assemble import _image_members
from tankarr.cover_search import inspect_image, norm, publisher
from tankarr.portable import XML, owned, parse


def sample(data):
    with Image.open(io.BytesIO(data)) as im:
        return im.convert("RGB").resize((48, 64))


def existing(path, options, reference=None, *, preview=None):
    with zipfile.ZipFile(path) as archive:
        pages = _image_members(archive)
        if not pages or pages[0].file_size > 20 * 1024**2:
            raise ValueError("Invalid first page")
        root = None
        if XML in archive.namelist():
            if archive.getinfo(XML).file_size > MAX_COMIC_INFO_BYTES:
                raise ValueError("Invalid ComicInfo")
            root = parse(archive.read(XML))
        data = archive.read(pages[0])
        try:
            image = inspect_image(data, options)
        except (OSError, ValueError, Image.DecompressionBombError):
            return {}
        if preview is not None:
            if image["digest"] != preview:
                raise ValueError("First page changed")
            with Image.open(io.BytesIO(data)) as im:
                im.thumbnail((320, 480))
                out = io.BytesIO()
                im.convert("RGB").save(out, "JPEG", quality=88)
                return out.getvalue()
        image["managed"] = bool(owned(archive))
        if root is not None:
            image["front"] = [
                p.get("Image")
                for p in root.findall("Pages/Page")
                if "FrontCover" in p.get("Type", "")
            ]
            image["metadata"] = {
                k: root.findtext(k)
                for k in ("Series", "Number", "LanguageISO", "GTIN", "Publisher")
            }
        if reference:
            other = inspect_image(reference, options)
            image["exact"] = image["digest"] == other["digest"]
            image["similar"] = image["exact"] or (
                abs(
                    image["width"]
                    * other["height"]
                    / (other["width"] * image["height"])
                    - 1
                )
                < 0.02
                and (int(image["visual"], 16) ^ int(other["visual"], 16)).bit_count()
                <= 10
                and min(image["detail"], other["detail"]) > 3
                and max(
                    ImageStat.Stat(
                        ImageChops.difference(sample(data), sample(reference))
                    ).rms
                )
                < 7
            )
        return image


def compatible(image, choice, titles, volume):
    meta = image.get("metadata", {})
    return (
        (not image.get("front") or image["front"] == ["0"])
        and (
            not meta.get("Series") or norm(meta["Series"]) in {norm(t) for t in titles}
        )
        and meta.get("Number") in (None, "", volume)
        and meta.get("LanguageISO") in (None, "", "en", "eng")
        and meta.get("GTIN") in (None, "", choice["isbn"])
        and (
            not meta.get("Publisher")
            or publisher(meta["Publisher"]) == publisher(choice["publisher"])
        )
        and (
            image["exact"]
            or (
                image["similar"]
                and meta.get("GTIN") == choice["isbn"]
                and meta.get("Number") == volume
            )
        )
    )
