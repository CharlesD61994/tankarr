"""Read the actual first reader page, independently of any poster."""

import io
import zipfile

from PIL import Image, ImageChops, ImageOps, ImageStat

from tankarr.archive import MAX_COMIC_INFO_BYTES
from tankarr.assemble import _image_members
from tankarr.cover_search import blockers, inspect_image, norm, publisher
from tankarr.portable import XML, owned, parse


def sample(data):
    with Image.open(io.BytesIO(data)) as im:
        return im.convert("RGB").resize((48, 64))


def normalized_samples(data):
    """Bounded grayscale alignment variants; never used as edition proof."""
    with Image.open(io.BytesIO(data)) as im:
        gray = im.convert("L")
        gray.thumbnail((160, 240))
    w, h = gray.size
    boxes = {(0, 0, w, h)}
    # Try modest crops for scanner borders and framing differences.
    for fraction in (0.025, 0.05, 0.075):
        x, y = round(w * fraction), round(h * fraction)
        boxes.update(((x, y, w-x, h-y), (0, y, w, h-y),
                      (x, 0, w-x, h), (0, 0, w, h-y), (0, y, w, h)))
    variants = []
    for box in sorted(boxes):
        sample = ImageOps.autocontrast(gray.crop(box), cutoff=1).resize((48, 64))
        thumb = sample.resize((13, 16))
        pixels = list(thumb.getdata())
        dhash = sum(
            (pixels[y*13+x] > pixels[y*13+x+1]) << (y*12+x)
            for y in range(16) for x in range(12)
        )
        variants.append((sample, dhash))
    return variants


def normalized_comparison(left, right):
    scores = []
    for a, ah in normalized_samples(left):
        for b, bh in normalized_samples(right):
            distance = (ah ^ bh).bit_count()
            rms = ImageStat.Stat(ImageChops.difference(a, b)).rms[0]
            scores.append((distance, rms))
    # Require BOTH complementary measures for the same alignment.
    distance, rms = min(scores, key=lambda score: max(score[0]/28, score[1]/30))
    return {"normalized_hash_distance": distance, "normalized_gray_rms": round(rms, 2)}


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
            aspect = abs(
                image["width"] * other["height"]
                / (other["width"] * image["height"]) - 1
            )
            distance = (int(image["visual"], 16) ^ int(other["visual"], 16)).bit_count()
            rms = max(
                ImageStat.Stat(
                    ImageChops.difference(sample(data), sample(reference))
                ).rms
            )
            detail = min(image["detail"], other["detail"])
            image["comparison"] = {
                "aspect_difference_pct": round(aspect * 100, 2),
                "hash_distance": distance,
                "rgb_rms": round(rms, 2),
                "reference_width": other["width"],
                "reference_height": other["height"],
            }
            image["similar"] = image["exact"] or (
                aspect < 0.02 and distance <= 10 and detail > 3 and rms < 7
            )
            # Advisory only: resized, mildly cropped or differently coloured scans.
            # These are heuristic thresholds, not a calibrated probability.
            normalized = normalized_comparison(data, reference)
            image["comparison"].update(normalized)
            image["likely_similar"] = image["similar"] or (
                aspect < 0.05 and distance <= 24 and detail > 3 and rms < 24
            ) or (
                aspect < 0.05 and detail > 6 and distance <= 40
                and normalized["normalized_hash_distance"] <= 28
                and normalized["normalized_gray_rms"] <= 30
            )
        return image


def metadata_conflicts(image, choice, titles, volume):
    meta = image.get("metadata", {})
    conflicts = []
    if image.get("front") and image["front"] != ["0"]:
        conflicts.append("FrontCover does not identify the first page")
    if meta.get("Series") and norm(meta["Series"]) not in {norm(t) for t in titles}:
        conflicts.append("CBZ series differs from catalogue")
    if meta.get("Number") not in (None, "", volume):
        conflicts.append("CBZ volume number differs from catalogue")
    if meta.get("LanguageISO") not in (None, "", "en", "eng"):
        conflicts.append("CBZ language differs from English edition")
    if meta.get("GTIN") not in (None, "", choice["isbn"]):
        conflicts.append("CBZ ISBN differs from catalogue")
    if meta.get("Publisher") and publisher(meta["Publisher"]) != publisher(choice["publisher"]):
        conflicts.append("CBZ publisher differs from catalogue")
    return conflicts


def compatible(image, choice, titles, volume):
    meta = image.get("metadata", {})
    return not metadata_conflicts(image, choice, titles, volume) and (
        image["exact"]
        or (
            image["similar"]
            and meta.get("GTIN") == choice["isbn"]
            and meta.get("Number") == volume
        )
    )


def assess_reference(path, options, rows, titles, volume, image_for_digest, *, series_publisher=None):
    """Assess recognition independently of replacement resolution. Never write the CBZ."""
    verified = [r for r in rows if r.get("verified")]
    candidates = [r for r in verified if r.get("digest")]
    report = {
        "status": "review edition or quality",
        "reasons": [],
        "comparisons": [],
        "metadata_conflict": False,
    }
    reasons = report["reasons"]
    if not verified:
        reasons.append("No catalogue edition verified")
        reasons.extend(sorted({
            r["verification_error"] for r in rows if r.get("verification_error")
        }))
        return report, None
    if not candidates:
        reasons.append("Edition confirmed, but no reference image available")
        return report, None
    if len({r["isbn"] for r in verified}) != 1:
        reasons.append("Conflicting reference ISBNs")
        return report, None
    matched = None
    likely = False
    compared_digests = set()
    for row in candidates:
        # Identical bytes in multiple catalogues are not independent visual evidence.
        if row["digest"] in compared_digests:
            continue
        compared_digests.add(row["digest"])
        if blockers(row) or row["width"] < 256 or row["height"] < 384:
            reasons.append("Reference image has defects or is too small for comparison")
            continue
        try:
            first = existing(path, options, image_for_digest(row["digest"]))
        except (ValueError, OSError, zipfile.BadZipFile):
            reasons.append("Reference or first page could not be read")
            continue
        if not first or blockers(first):
            reasons.append("Existing first page is unreadable or has blocking image defects")
            continue
        report["comparisons"].append({
            "provider": row.get("provider", "Catalogue"),
            **first["comparison"],
        })
        conflicts = metadata_conflicts(first, row, titles, volume)
        meta = first.get("metadata", {})
        # Only known assembly fallback, without a conflicting ISBN, is advisory.
        # This does not make compatible() true or certify the edition.
        fallback = "CBZ publisher differs from catalogue"
        if (fallback in conflicts and series_publisher and not meta.get("GTIN")
                and publisher(meta.get("Publisher")) == publisher(series_publisher)):
            conflicts.remove(fallback)
            reasons.append("CBZ publisher is the work-level catalogue imprint; edition unconfirmed")
        if conflicts:
            report["comparisons"][-1]["outcome"] = "Metadata conflict"
            report["metadata_conflict"] = True
            reasons.extend(conflicts)
            continue
        if not first["likely_similar"]:
            report["comparisons"][-1]["outcome"] = "Not recognized"
            reasons.append("Visual comparison did not establish a strong match")
            continue
        if not compatible(first, row, titles, volume):
            report["comparisons"][-1]["outcome"] = "Likely match"
            likely = True
            meta = first.get("metadata", {})
            if not meta.get("GTIN"):
                reasons.append("CBZ ISBN missing")
            if not meta.get("Number"):
                reasons.append("CBZ volume number missing")
            if not first["similar"]:
                reasons.append("Images look similar but differ beyond strict verification thresholds")
        else:
            report["comparisons"][-1]["outcome"] = "Strict match"
            matched = first, row
    # A disagreement from any usable reference must not be hidden by another match.
    hard = any(
        reason not in (
            "CBZ ISBN missing", "CBZ volume number missing",
            "CBZ publisher is the work-level catalogue imprint; edition unconfirmed",
            "Images look similar but differ beyond strict verification thresholds",
        )
        for reason in reasons
    )
    if hard:
        outcomes = {c.get("outcome") for c in report["comparisons"]}
        if not report["metadata_conflict"] and outcomes == {"Not recognized"}:
            report["status"] = "Existing cover not recognized"
            reasons.append("An inconclusive image comparison does not prove the cover is incorrect")
        elif "Not recognized" in outcomes and outcomes & {"Strict match", "Likely match"}:
            reasons.append("Reference images disagree; manual review remains required")
        return report, None
    if likely:
        report["status"] = "Existing cover likely correct"
        return report, None
    if matched:
        report["status"] = "Existing cover verified"
        return report, matched
    return report, None


def matching_reference(path, options, rows, titles, volume, image_for_digest):
    """Use small verified images only as evidence, never as replacement art."""
    candidates = [r for r in rows if r.get("verified") and r.get("digest")]
    if not candidates or len({r["isbn"] for r in candidates}) != 1:
        return None
    # Do not override a higher-resolution disagreement or an uncertain reference.
    if any(
        r["level"] or blockers(r) or r["width"] < 256 or r["height"] < 384
        for r in candidates
    ):
        return None
    matched = None
    for row in candidates:
        try:
            first = existing(path, options, image_for_digest(row["digest"]))
        except (ValueError, OSError, zipfile.BadZipFile):
            return None
        if (
            not first
            or not first["level"]
            or blockers(first)
            or first["width"] < row["width"]
            or first["height"] < row["height"]
            or not compatible(first, row, titles, volume)
        ):
            return None
        if matched and matched[0]["digest"] != first["digest"]:
            return None
        matched = first, row
    return matched
