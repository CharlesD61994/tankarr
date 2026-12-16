"""Official volume artwork workflow shared by assembly, series and book controls."""

import asyncio
import hashlib
import json
import logging
import time
import uuid
import zipfile
from collections import OrderedDict

import httpx
from fastapi import HTTPException, Response
from PIL import Image

from tankarr.archive import count_archive_pages, replace_comic_info, sha256
from tankarr.assemble import BookAssembler
from tankarr.comicinfo import build_comic_info
from tankarr.cover_journal import CoverJournal
from tankarr.cover_search import (
    Catalogue,
    Edition,
    Options,
    best,
    date_key,
    describe_error,
    inspect_image,
    isbn13,
    publisher,
    public_cover_source,
)
from tankarr.existing_cover import assess_reference, compatible, existing
from tankarr.portable import XML, edit, original_page, owned, parse, save_original

logger = logging.getLogger(__name__)
RETRYABLE = (
    "missing",
    "rate limited",
    "provider unavailable",
    "failed",
    "image unavailable",
    "Low-resolution cover",
)
REVIEW = "review edition or quality"


class Covers:
    def __init__(self, service, metadata):
        self.service = service
        self.meta = metadata
        self.db = metadata.database
        self.catalogue = Catalogue(
            getattr(service.settings, "google_books_api_key", None), database=self.db
        )
        self.queue = asyncio.Lock()
        self.jobs = {}
        self.previews = OrderedDict()
        self.preview_slots = asyncio.Semaphore(1)

    def options(self):
        return Options.model_validate_json(
            self.db.get_setting("covers.options") or "{}"
        )

    def edition(self, mid):
        return Edition.model_validate_json(
            self.db.get_setting("covers.edition." + mid) or "{}"
        )

    def record(self, mid, vol):
        return (self.meta._volume_metadata_record(mid, vol) or {}).get("data") or {}

    def profile(self, mid):
        edition = self.edition(mid)
        edition.publisher = edition.publisher or self.options().publisher
        return edition

    def discovery(self, mid, vol):
        result = json.loads(
            self.db.get_setting(f"covers.discovery.{mid}.{vol}") or "{}"
        )
        if (
            result.get("profile") != self.profile(mid).model_dump()
            or result.get("series") != self.db.get_manga(mid)["title"]
        ):
            return {}
        return result

    def reference(self, mid, vol):
        book = dict(self.record(mid, vol))
        canonical = (self.db.get_series_metadata(mid) or {}).get("data") or {}
        # Tankarr falls back to the Japanese series publisher for a volume
        # without its own imprint. It is not evidence for an English edition.
        if (
            not book.get("isbn")
            and book.get("publisher") == canonical.get("publisher")
            and not book.get("external_ids")
        ):
            book.pop("publisher", None)
        if (
            book.get("cover_edition")
            and book.get("cover_profile") != self.profile(mid).model_dump()
        ):
            for field in ("isbn", "publisher", "release_date"):
                book.pop(field, None)
        reference = self.db.get_setting(f"covers.isbn.{mid}.{vol}")
        if reference:
            book["isbn"] = reference
        elif not book.get("isbn"):
            proof = self.discovery(mid, vol)
            if proof:
                book["isbn"] = proof["isbn"]
                book["publisher"] = book.get("publisher") or proof["publisher"]
                book["release_date"] = book.get("release_date") or proof["date"]
        return book

    def snapshot(self, mid, vol):
        return (
            self.options(),
            self.edition(mid),
            self.db.get_manga(mid)["title"],
            self.record(mid, vol),
            self.db.get_setting(f"covers.isbn.{mid}.{vol}"),
        )

    def protected(self, manga, vol):
        chapter, _ = self.book(manga["id"], vol)
        evidence = json.loads(
            self.db.get_setting("covers.embedded." + chapter["id"]) or "{}"
        )
        if evidence.get("archive") == chapter["library_sha256"] and (
            evidence.get("approved") or evidence.get("verified")
        ):
            return True
        record = self.meta._volume_metadata_record(manga["id"], vol) or {}
        data = record.get("data") or {}
        if data.get("artwork_selection_mode") == "manual" or data.get(
            "artwork_source"
        ) in ("upload", "sidecar"):
            return True
        sidecar = self.meta._volume_cover_files(manga, vol)["sidecar"]
        return bool(sidecar and sidecar["sha256"] != record.get("artwork_sha256"))

    def distributor(self, mid, vol):
        book = self.reference(mid, vol)
        profile = self.profile(mid)
        if book.get("publisher") and profile.publisher and (
            publisher(book["publisher"]) != publisher(profile.publisher)
        ):
            return {}
        return public_cover_source(book.get("isbn"), profile.publisher or book.get("publisher"))

    def saved_distributor_image(self, mid, vol, source):
        """Read a bounded, content-addressed original from this volume's saved lookup."""
        key = f"covers.distributor.{mid}.{vol}"
        saved = json.loads(self.db.get_setting(key) or "{}")
        digest = saved.get("digest")
        if saved.get("source") != source or not self.service._valid_sha256(digest or ""):
            return None
        if source.get("provider") == "PRH public image" and not saved.get("source_url"):
            # Legacy JPEG-only preview: allow one new lookup for the native TIFF.
            return None
        path = self.meta.settings.data_dir / "cover-originals" / digest
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or path.stat().st_size > 20 * 1024**2:
            return None
        data = path.read_bytes()
        return data if hashlib.sha256(data).hexdigest() == digest else None

    async def public_image(self, mid, vol):
        chapter, _ = self.book(mid, vol)
        if chapter["language"] != "en":
            raise ValueError("English books only")
        source = self.distributor(mid, vol)
        if source.get("provider") not in ("PRH public image", "Simon & Schuster"):
            raise ValueError("Unsupported public image source")
        self.service.assert_mutations_allowed()
        snapshot = self.snapshot(mid, vol)
        content = await asyncio.to_thread(self.saved_distributor_image, mid, vol, source)
        if content is None:
            row = await self.catalogue.public_distributor_preview(
                source["isbn"], source["publisher"], self.options()
            )
            content = self.catalogue.image(row["digest"])
        else:
            saved = json.loads(self.db.get_setting(f"covers.distributor.{mid}.{vol}") or "{}")
            row = await asyncio.to_thread(
                self.catalogue.distributor_image_info, content, source, self.options(),
                saved.get("source_url"),
            )
        async with self.meta._series_lock(mid), self.service._mutation_lock:
            self.service.assert_mutations_allowed()
            if self.snapshot(mid, vol) != snapshot or self.distributor(mid, vol) != source:
                raise ValueError("Edition changed during search")
            await BookAssembler._finish_thread(save_original, self.meta.settings, content)
            self.db.save_setting(f"covers.distributor.{mid}.{vol}", json.dumps({
                "source": source, "digest": row["digest"], "source_url": row["source_url"],
            }))
        # Keep the preview accessible through the existing digest endpoint.
        async with self.catalogue.lock:
            cache_key = ("saved-distributor", row["digest"])
            self.catalogue.cache[cache_key] = (time.monotonic() + 3600, content)
            self.catalogue.digests[cache_key] = row["digest"]
            while len(self.catalogue.cache) > 128 or sum(len(v) for _, v in self.catalogue.cache.values()) > 64 * 1024**2:
                evicted, _ = self.catalogue.cache.popitem(last=False)
                self.catalogue.digests.pop(evicted, None)
        row["saved_on_server"] = True
        row.update(title=f"ISBN {source['isbn']} — distributor image",
                   language="", date="", kind=self.profile(mid).kind, volume=vol)
        self.previews[mid, vol, row["digest"]] = row
        while len(self.previews) > 128:
            self.previews.popitem(last=False)
        return row

    async def search(self, mid, vol):
        manga = self.db.get_manga(mid)
        snapshot = self.snapshot(mid, vol)
        edition = self.profile(mid)
        options = self.options()
        data = (self.db.get_series_metadata(mid) or {}).get("data") or {}
        titles = [
            edition.english_title or manga["title"],
            manga["title"],
            data.get("title"),
            manga.get("source_title"),
            *(data.get("alternate_titles") or []),
            *(manga.get("alternate_titles") or []),
        ]
        book = self.reference(mid, vol)
        rows, errors = await self.catalogue.search(titles, vol, edition, book, options)
        self.service.assert_mutations_allowed()
        self.db.save_setting(
            f"covers.check.{mid}.{vol}",
            json.dumps(dict(time=int(time.time()), errors=self.catalogue.diagnostics)),
        )
        if self.snapshot(mid, vol) != snapshot:
            raise ValueError("Edition changed during search")
        proof = next((r for r in rows if r["verified"]), None)
        if proof and not book.get("isbn"):
            self.service.assert_mutations_allowed()
            self.db.save_setting(
                f"covers.discovery.{mid}.{vol}",
                json.dumps(
                    {
                        "profile": edition.model_dump(),
                        "series": manga["title"],
                        "isbn": proof["isbn"],
                        "publisher": publisher(proof["publisher"]),
                        "sources": proof["sources"],
                        "title": proof["title"],
                        # Do not promote a disputed day to the reference date.
                        "date": (
                            next(
                                date_key(r["date"])[:7]
                                for r in rows
                                if r["verified"] and len(date_key(r["date"]) or "") == 10
                            )
                            if proof.get("verification_warning")
                            else max(
                                (r["date"] for r in rows if r["verified"]), key=len
                            )
                        ),
                    }
                ),
            )
        for row in rows:
            if row["digest"]:
                self.previews[mid, vol, row["digest"]] = row
        while len(self.previews) > 128:
            self.previews.popitem(last=False)
        return rows, errors

    def book(self, mid, vol):
        books = self.meta._volume_books(self.db.get_manga(mid), vol)
        if len(books) != 1 or books[0][0]["provider"] == "adopted":
            raise ValueError("Need one managed volume")
        chapter, path = books[0]
        if (
            self.service._recorded_library_path(
                str(chapter["library_path"]), self.service._library_root()
            )
            != path
        ):
            raise ValueError("Unsafe path")
        return chapter, path

    def change(
        self,
        mid,
        vol,
        content,
        automatic,
        artwork=None,
        embed=True,
        replace_first=False,
    ):
        chapter, path = self.book(mid, vol)
        if automatic and chapter["language"] != "en":
            raise ValueError("English books only")
        with zipfile.ZipFile(path) as archive:
            had = bool(owned(archive))
            swapped = bool(original_page(archive, owned(archive)))
        delta = 0 if swapped or replace_first else int(content is not None) - int(had)

        volume_metadata = dict(self.record(mid, vol))
        if automatic and artwork:
            volume_metadata.update(artwork["edition_fields"])
        poster = path.with_suffix(".jpg")

        if content:
            import io

            from PIL import Image

            content_digest = hashlib.sha256(content).hexdigest()
            with Image.open(io.BytesIO(content)) as image:
                dimensions = image.size

        def commit(digest):
            if artwork:
                self.meta._save_volume_artwork(mid, vol, artwork, base=volume_metadata)
                self.service._replace_artwork_sidecar(
                    self.meta._stored_artwork_file(artwork), poster
                )
                self.db.save_setting(
                    f"covers.poster.{mid}.{vol}", json.dumps(artwork["evidence"])
                )
            if not embed:
                return
            if content:
                evidence = json.loads(
                    self.db.get_setting(f"covers.poster.{mid}.{vol}") or "{}"
                )
                if evidence.get("digest") != content_digest:
                    evidence = dict(
                        provider="Personal / local",
                        verified=False,
                        digest=content_digest,
                        width=dimensions[0],
                        height=dimensions[1],
                    )
                evidence["archive"] = digest
                self.db.save_setting(
                    "covers.embedded." + chapter["id"], json.dumps(evidence)
                )
            else:
                self.db.delete_setting("covers.embedded." + chapter["id"])
            self.db.mark_chapter_downloaded(chapter["id"], path, digest)
            self.db.set_release_pages(chapter["id"], count_archive_pages(path))
            position = self.db.reader_bookmark(mid)
            if delta and position and position["chapter_id"] == chapter["id"]:
                self.db.save_reader_bookmark(
                    mid,
                    chapter["id"],
                    page_index=max(0, position["page_index"] + delta),
                )

        journal = CoverJournal(self.db, chapter, artwork["sha256"] if artwork else None)
        if not embed:
            journal.publish(path, None, chapter["library_sha256"], commit)
            return None
        edit(
            path,
            content,
            chapter.get("library_sha256"),
            commit,
            lambda count: build_comic_info(
                {
                    **self.db.get_manga(mid),
                    "metadata": (self.db.get_series_metadata(mid) or {}).get("data")
                    or {},
                },
                {**chapter, "metadata": volume_metadata},
                count,
            ),
            edition_verified=automatic,
            journal=journal,
            replace_first=replace_first,
        )
        return path

    def original(self, mid, vol):
        _, _, key = self.meta.artwork_response(mid, vol)
        if not key or not self.service._valid_sha256(key):
            raise ValueError("Missing artwork hash")
        expected = self.record(mid, vol).get("artwork_original_sha256")
        if expected and not self.service._valid_sha256(expected):
            raise ValueError("Invalid original digest")
        # Phase 1 used the poster hash as a filename.
        original = self.meta.settings.data_dir / "cover-originals" / (expected or key)
        if (
            not original.is_file()
            or original.parent.is_symlink()
            or original.is_symlink()
            or original.stat().st_size > 20 * 1024**2
        ):
            raise ValueError("Missing original artwork")
        content = original.read_bytes()
        if expected and hashlib.sha256(content).hexdigest() != expected:
            raise ValueError("Original artwork changed")
        return content

    def keep(self, mid, vol, choice, digest):
        chapter, path = self.book(mid, vol)
        image = existing(path, self.options())
        if (
            not image
            or image["digest"] != digest
            or sha256(path) != chapter["library_sha256"]
        ):
            raise ValueError("Archive differs from ledger")
        evidence = {k: image[k] for k in ("width", "height", "digest")}
        evidence.update(
            archive=chapter["library_sha256"],
            verified=bool(choice),
            approved=not choice,
            provider="Existing first page",
        )
        if choice:
            evidence.update(
                {k: choice.get(k) for k in ("provider", "publisher", "isbn", "sources")}
            )
        status = (
            "Existing cover verified" if choice else "Existing cover manually approved"
        )
        if choice and image["width"] > choice["width"]:
            status = "Existing cover retained — higher quality"
        self.db.apply_setting_changes(
            {
                "covers.embedded." + chapter["id"]: json.dumps(evidence),
                f"covers.last.{mid}.{vol}": status,
            },
            delete_keys=[f"covers.retry.{mid}.{vol}"],
        )
        return status

    def revoke_approval(self, mid, vol, digest):
        """Remove only an explicit first-page approval; never rewrite the archive."""
        chapter, path = self.book(mid, vol)
        key = "covers.embedded." + chapter["id"]
        evidence = json.loads(self.db.get_setting(key) or "{}")
        first = existing(path, self.options())
        if (
            not evidence.get("approved")
            or evidence.get("verified")
            or not first
            or not digest
            or first["digest"] != digest
            or evidence.get("digest") != digest
            or evidence.get("archive") != chapter["library_sha256"]
            or sha256(path) != chapter["library_sha256"]
        ):
            raise ValueError("No current manual approval. Refresh the cover first.")
        self.db.apply_setting_changes(
            {f"covers.last.{mid}.{vol}": "Manual review required"},
            delete_keys=[key, f"covers.retry.{mid}.{vol}"],
        )
        return "Manual review required"

    def edition_repair(self, mid, vol, chapter, first):
        proof = self.discovery(mid, vol)
        canonical = ((self.db.get_series_metadata(mid) or {}).get("data") or {}).get("publisher")
        metadata = first.get("metadata", {})
        if (
            chapter["provider"] != "assembled" or chapter["language"] != "en"
            or not chapter.get("local_import_sha256")
            or not canonical or not metadata.get("Publisher") or metadata.get("GTIN")
            or publisher(metadata["Publisher"]) != publisher(canonical)
            or metadata.get("Number") != vol
            or metadata.get("LanguageISO") not in ("en", "eng")
            or not isbn13(proof.get("isbn"))
            or len(set(proof.get("sources", []))) < 2
            or not proof.get("publisher")
            or publisher(proof["publisher"]) == publisher(canonical)
            or self.reference(mid, vol).get("isbn") != proof["isbn"]
        ):
            return {}
        titles = [self.db.get_manga(mid)["title"], self.profile(mid).english_title]
        from tankarr.cover_search import norm

        if norm(metadata.get("Series")) not in {norm(t) for t in titles if t}:
            return {}
        record = self.record(mid, vol)
        if record.get("isbn") and record["isbn"] != proof["isbn"]:
            return {}
        return {"isbn": proof["isbn"], "publisher": proof["publisher"],
                "original_publisher": metadata["Publisher"], "sources": proof["sources"]}

    def repair_edition(self, mid, vol, digest):
        """Explicit user attestation of the CONTENT edition, not cover approval."""
        from xml.etree import ElementTree as ET

        chapter, path = self.book(mid, vol)
        first = existing(path, self.options())
        proof = self.edition_repair(mid, vol, chapter, first)
        if not proof or not digest or first.get("digest") != digest:
            raise ValueError("Edition repair unavailable. Search the volume again.")
        if path.is_symlink() or sha256(path) != chapter["library_sha256"]:
            raise ValueError("Archive differs from ledger")
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len({n.casefold() for n in names}) != len(names):
                raise ValueError("Duplicate archive entries")
            if archive.getinfo(XML).file_size > 2 * 1024**2:
                raise ValueError("Invalid ComicInfo")
            root = parse(archive.read(XML))
        if not chapter.get("local_import_sha256"):
            raise ValueError("Edition repair unavailable. Search the volume again.")
        for field, value in (("Publisher", proof["publisher"]), ("GTIN", proof["isbn"])):
            nodes = root.findall(field)
            if len(nodes) > 1:
                raise ValueError("Invalid ComicInfo")
            node = nodes[0] if nodes else ET.SubElement(root, field)
            node.text = value
        notes = root.find("Notes")
        if notes is None:
            notes = ET.SubElement(root, "Notes")
        marker = ("Series catalogue publisher: " + proof["original_publisher"]
                  + " (work-level metadata); English content edition manually confirmed by user.")
        notes.text = "\n".join(filter(None, (notes.text, marker)))
        record = self.meta._volume_metadata_record(mid, vol) or {}
        data = dict(record.get("data") or {})
        data.update(publisher=proof["publisher"], isbn=proof["isbn"],
                    content_edition_confirmation={
                        **proof, "content_sha256": chapter["local_import_sha256"],
                    },
                    cover_profile=self.profile(mid).model_dump(),
                    cover_edition=proof["sources"])
        def commit(new_digest):
            self.db.mark_chapter_downloaded(chapter["id"], path, new_digest)
            self.db.save_volume_metadata(
                mid, vol, data,
                artwork_path=record.get("artwork_path"),
                artwork_sha256=record.get("artwork_sha256"),
                artwork_media_type=record.get("artwork_media_type"),
            )
            self.db.delete_setting(f"covers.check.{mid}.{vol}")
        replace_comic_info(
            path, ET.tostring(root, encoding="utf-8", xml_declaration=True),
            journal=CoverJournal(self.db, chapter), commit=commit, journal_all=True,
        )
        return "English edition metadata corrected — manually confirmed"

    async def apply(self, mid, vol, action, digest=None, *, notify=True, replace_digest=None):
        options = self.options()
        manga = self.db.get_manga(mid)
        automatic = action == "auto"
        choice = self.previews.get((mid, vol, digest), {})
        self.service.assert_mutations_allowed()
        if automatic:
            initial, initial_path = self.book(mid, vol)
            initial_first = await asyncio.to_thread(existing, initial_path, options)
            if initial["language"] != "en":
                return "review language"
            if await asyncio.to_thread(self.protected, manga, vol):
                return "protected"
            if not options.providers:
                return "disabled"
            snapshot = self.snapshot(mid, vol)
            async with asyncio.timeout(105):
                rows, errors = await self.search(mid, vol)
            choice = best(rows)
            # Recognition is not conditional on finding replacement-quality artwork.
            async with self.meta._series_lock(mid), self.service._mutation_lock:
                self.service.assert_mutations_allowed()
                if self.snapshot(mid, vol) != snapshot or self.book(mid, vol)[0] != initial:
                    return REVIEW
                if await asyncio.to_thread(self.protected, manga, vol):
                    return "protected"
                report, match = await asyncio.to_thread(
                    assess_reference,
                    initial_path,
                    options,
                    rows,
                    [manga["title"], self.profile(mid).english_title],
                    vol,
                    self.catalogue.image,
                    series_publisher=(
                        ((self.db.get_series_metadata(mid) or {}).get("data") or {}).get("publisher")
                        if initial["provider"] == "assembled" else None
                    ),
                )
                check_key = f"covers.check.{mid}.{vol}"
                check = json.loads(self.db.get_setting(check_key) or "{}")
                report["replacement_available"] = bool(choice)
                check["comparison"] = report
                check["comparison_archive"] = initial["library_sha256"]
                check["comparison_first"] = initial_first.get("digest")
                check["comparison_profile"] = self.profile(mid).model_dump()
                check["comparison_isbn"] = self.reference(mid, vol).get("isbn")
                self.db.save_setting(check_key, json.dumps(check))
                if match:
                    first, reference = match
                    if first["level"] and (not choice or reference["level"]):
                        return await asyncio.to_thread(
                            self.keep, mid, vol, reference, first["digest"]
                        )
                if report["metadata_conflict"]:
                    return REVIEW
                if report["status"] == "Existing cover likely correct":
                    # Never auto-replace or mark verified based on advisory evidence.
                    return report["status"]
            if not choice:
                verified = [r for r in rows if r["verified"]]
                if any(r["digest"] and not r["level"] for r in verified):
                    return REVIEW if report["comparisons"] else "Low-resolution cover"
                if verified and not any(r["level"] for r in verified):
                    return "image unavailable"
                if rows:
                    if (
                        not verified
                        and not any(r.get("relevant") for r in rows)
                        and any(
                            r.get("kind") != self.profile(mid).kind
                            or r.get("language") not in ("en", "eng")
                            for r in rows
                        )
                    ):
                        return "Wrong edition"
                    return REVIEW
                if any("429" in e for e in self.catalogue.diagnostics):
                    return "rate limited"
                return "provider unavailable" if errors else "missing"
            digest = choice["digest"]
        path = None
        async with self.meta._series_lock(mid), self.service._mutation_lock:
            self.service.assert_mutations_allowed()
            if automatic:
                if (
                    self.snapshot(mid, vol) != snapshot
                    or self.book(mid, vol)[0] != initial
                ):
                    return "review edition or quality"
                if await asyncio.to_thread(self.protected, manga, vol):
                    return "protected"
                if self.book(mid, vol)[0]["language"] != "en":
                    return "review language"
            prepared = None
            if action in ("auto", "select", "select_embed"):
                if action == "select_embed":
                    source = self.distributor(mid, vol)
                    if not choice or choice.get("provider") != source.get("provider") or choice.get("isbn") != source.get("isbn"):
                        raise ValueError("Edition changed during search")
                    content = await asyncio.to_thread(self.saved_distributor_image, mid, vol, source)
                    if not content or hashlib.sha256(content).hexdigest() != digest:
                        raise ValueError("Preview expired. Search again.")
                else:
                    content = self.catalogue.image(digest)
                prepared = await asyncio.to_thread(
                    self.meta.artwork.prepare_bytes, content
                )
            elif action == "embed":
                content = await asyncio.to_thread(self.original, mid, vol)
            elif action == "repair_edition":
                return await asyncio.to_thread(self.repair_edition, mid, vol, digest)
            elif action == "approve":
                return await asyncio.to_thread(self.keep, mid, vol, None, digest)
            elif action == "unapprove":
                return await asyncio.to_thread(self.revoke_approval, mid, vol, digest)
            elif action == "restore":
                content = None
            else:
                raise ValueError("Unknown action")
            replace_first = False
            if content and (automatic or options.embed or action in ("embed", "select_embed")):
                chapter, book_path = self.book(mid, vol)
                first = await asyncio.to_thread(existing, book_path, options, content)
                if first:
                    if action == "select_embed" and replace_digest and first["digest"] != replace_digest:
                        raise ValueError("First page changed")
                    candidate = await asyncio.to_thread(inspect_image, content, options)
                    smaller = (
                        candidate["width"] < first["width"]
                        or candidate["height"] < first["height"]
                    )
                    if first["similar"]:
                        if automatic and (
                            report["status"] != "Existing cover verified"
                            or not compatible(
                                first,
                                choice,
                                [manga["title"], self.profile(mid).english_title],
                                vol,
                            )
                        ):
                            return REVIEW
                        if first["exact"] or smaller or (automatic and first["level"]):
                            return await asyncio.to_thread(
                                self.keep,
                                mid,
                                vol,
                                choice if automatic else None,
                                first["digest"],
                            )
                        replace_first = not first["managed"]
                    elif automatic:
                        if smaller:
                            return "Existing cover retained — higher quality"
                        if first.get("front"):
                            return REVIEW
                    if action == "select_embed" and replace_digest and not first["managed"]:
                        replace_first = True
                elif action == "select_embed" and replace_digest:
                    raise ValueError("First page changed")
            artwork = None
            if prepared:
                stored = await asyncio.to_thread(
                    self.meta.artwork.store_prepared,
                    mid,
                    f"volume-{vol}-{digest}",
                    prepared,
                )
                await asyncio.to_thread(save_original, self.meta.settings, content)
                artwork = {
                    **stored,
                    "original_sha256": digest,
                    "evidence": {
                        **{
                            k: choice.get(k)
                            for k in (
                                "provider",
                                "isbn",
                                "width",
                                "height",
                                "kind",
                                "publisher",
                                "sources",
                            )
                        },
                        "digest": digest,
                        "verified": automatic,
                    },
                    "edition_fields": {
                        "isbn": choice["isbn"],
                        "cover_edition": choice["sources"],
                        "cover_profile": self.profile(mid).model_dump(),
                        "publisher": choice["publisher"],
                    }
                    if automatic
                    else {},
                    "source": choice.get("provider", "upload"),
                    "source_url": "isbn:" + choice["isbn"]
                    if automatic
                    else choice.get("source_url", "user-upload"),
                    "selection_mode": "manual",
                    "score": 0,
                    "source_priority": 0,
                    "candidates_evaluated": 1,
                }
            path = await BookAssembler._finish_thread(
                self.change,
                mid,
                vol,
                content,
                automatic,
                artwork,
                options.embed or action in ("embed", "restore", "select_embed"),
                replace_first,
            )
        self.db.delete_setting(f"covers.retry.{mid}.{vol}")
        confirmation = None
        if action == "select_embed" and path:
            confirmed = await asyncio.to_thread(existing, path, options)
            if confirmed.get("digest") != digest:
                raise ValueError("Embedded cover could not be confirmed")
            confirmation = f"Cover embedded and confirmed — {confirmed['width']} × {confirmed['height']}"
        try:
            if path and notify:
                await self.service._sync_imported_path_with_komga(path)
            if (
                prepared
                and self.meta.komga is not None
                and not getattr(
                    getattr(self.service, "publication", None), "active", False
                )
            ):
                await self.meta.sync_to_komga(mid, force=True)
        except Exception as exc:  # noqa: BLE001 - the local transaction already succeeded
            logger.warning(
                "Cover committed, reader sync failed (%s)", type(exc).__name__
            )
        if action == "restore":
            return "Restored CBZ. Separate poster retained."
        return confirmation or ("embedded" if path else "separate")

    def history(self, mid):
        return json.loads(self.db.get_setting("covers.history." + mid) or "[]")

    def history_update(self, mid, run):
        previous = [h for h in self.history(mid) if h.get("id") != run["id"]]
        self.db.save_setting("covers.history." + mid, json.dumps([run, *previous[:9]]))

    def volumes(self, mid):
        return [
            c
            for c in self.db.list_all_chapters(mid)
            if c.get("downloaded")
            and c.get("volume")
            and not c.get("chapter")
            and c["language"] == "en"
            and c["provider"] != "adopted"
        ]

    def summary(self, mid):
        with self.db.read_snapshot():
            return self._summary(mid)

    def _summary(self, mid):
        result = {}
        for chapter in self.volumes(mid):
            vol = str(chapter["volume"])
            embedded = json.loads(
                self.db.get_setting("covers.embedded." + chapter["id"]) or "{}"
            )
            current = embedded.get("archive") == chapter["library_sha256"]
            result[vol] = {
                "verified": bool(
                    (embedded.get("verified") or embedded.get("approved")) and current
                ),
                "approved": bool(embedded.get("approved") and current),
                "width": embedded.get("width") if current else None,
                "height": embedded.get("height") if current else None,
                "last": self.db.get_setting(f"covers.last.{mid}.{vol}"),
                "retry": bool(self.db.get_setting(f"covers.retry.{mid}.{vol}")),
            }
        return result

    async def attempt(self, mid, vol, origin, attempt=0):
        try:
            if origin == "assembly":
                status = await self.apply(mid, vol, "auto", notify=bool(attempt))
            else:
                status = await self.apply(mid, vol, "auto")
        except Exception as exc:  # noqa: BLE001 - artwork must never fail assembly
            logger.warning("Cover attempt failed (%s)", type(exc).__name__)
            status = "failed"
        self.db.save_setting(f"covers.last.{mid}.{vol}", status)
        key = f"covers.retry.{mid}.{vol}"
        options = self.options()
        if options.retry and attempt < options.retry_limit and status in RETRYABLE:
            try:
                chapter, _ = self.book(mid, vol)
            except (ValueError, KeyError, OSError):
                return status
            self.db.save_setting(
                key,
                json.dumps(
                    dict(
                        mid=mid,
                        vol=vol,
                        origin=origin,
                        attempt=attempt + 1,
                        chapter=chapter["id"],
                        sha=chapter["library_sha256"],
                        due=time.time() + options.retry_hours * 3600,
                    )
                ),
            )
        else:
            self.db.delete_setting(key)
        return status

    async def retry_due(self):
        options = self.options()
        if not options.retry:
            return
        self.service.assert_mutations_allowed()
        with self.db.connect() as conn:
            entries = conn.execute(
                "SELECT key,value FROM setting WHERE key GLOB 'covers.retry.*'"
            ).fetchall()
        for key, value in entries:
            entry = json.loads(value)
            if entry["due"] > time.time():
                continue
            async with self.queue:
                self.service.assert_mutations_allowed()
                options = self.options()
                if not options.retry or self.db.get_setting(key) != value:
                    continue
                mid, vol, origin = entry["mid"], entry["vol"], entry["origin"]
                if not (
                    options.batch
                    if origin == "batch"
                    else options.automatic and options.assembly
                ):
                    continue
                try:
                    chapter, _ = self.book(mid, vol)
                except (ValueError, KeyError, OSError):
                    self.db.delete_setting(key)
                    continue
                if (chapter["id"], chapter["library_sha256"]) != (
                    entry["chapter"],
                    entry["sha"],
                ) or entry["attempt"] > options.retry_limit:
                    self.db.delete_setting(key)
                    continue
                status = await self.attempt(mid, vol, origin, entry["attempt"])
                self.history_update(
                    mid, dict(id=uuid.uuid4().hex, total=1, results={vol: status})
                )
                return  # at most one remote search per tick

    async def retry_loop(self):
        while True:
            await asyncio.sleep(60)
            try:
                await self.retry_due()
            except Exception as exc:  # noqa: BLE001 - storage may be offline
                logger.warning("Cover retries deferred (%s)", type(exc).__name__)

    async def assembled(self, mid, vol):
        options = self.options()
        if options.automatic and options.assembly:
            status = await self.attempt(mid, vol, "assembly")
            self.history_update(
                mid, dict(id=uuid.uuid4().hex, total=1, results={vol: status})
            )
            return status
        return "disabled"

    async def run(self, mid, volumes):
        async with self.queue:
            run = dict(id=uuid.uuid4().hex, total=len(volumes), results={})
            self.history_update(mid, run)
            for vol in volumes:
                if not self.options().batch:
                    return
                run["results"][vol] = await self.attempt(mid, vol, "batch")
                self.history_update(mid, run)

    def state(self, mid, vol):
        chapter, path = self.book(mid, vol)
        discovery = self.discovery(mid, vol)
        reference = self.db.get_setting(f"covers.isbn.{mid}.{vol}")
        first = existing(path, self.options())
        evidence = json.loads(
            self.db.get_setting("covers.embedded." + chapter["id"]) or "{}"
        )
        if (
            not first
            or evidence.get("digest") != first["digest"]
            or (
                not first["managed"]
                and evidence.get("archive") != chapter["library_sha256"]
            )
        ):
            evidence = {}
        try:
            self.original(mid, vol)
            ready = True
        except (ValueError, OSError):
            ready = False
        status = "Manual review required" if first else "No readable cover found"
        if first and not first["level"]:
            status = "Low-resolution cover"
        if evidence.get("approved"):
            status = "Existing cover manually approved"
        elif first.get("managed"):
            status = (
                "Official cover embedded"
                if evidence.get("verified")
                else "Manual cover embedded"
            )
        elif evidence.get("verified"):
            status = "Existing cover verified"
        check = json.loads(self.db.get_setting(f"covers.check.{mid}.{vol}") or "{}")
        if (
            check.get("comparison_archive") != chapter["library_sha256"]
            or check.get("comparison_profile") != self.profile(mid).model_dump()
            or check.get("comparison_first") != first.get("digest")
            or check.get("comparison_isbn") != self.reference(mid, vol).get("isbn")
        ):
            check.pop("comparison", None)
        if (
            not evidence
            and check.get("comparison", {}).get("status") == "Existing cover likely correct"
        ):
            status = "Existing cover likely correct"
        return dict(
            isbn=reference or "",
            discovery=discovery if not reference else {},
            embedded=evidence,
            status=status,
            first=first,
            ready=ready,
            edition_repair=self.edition_repair(mid, vol, chapter, first),
            distributor=self.distributor(mid, vol) if chapter["language"] == "en" else {},
            check=check,
        )


def register_covers(app, service, metadata, validate):
    covers = Covers(service, metadata)
    service.covers = covers

    @app.get("/api/manga/{manga_id}/covers/{volume}/first/{digest}")
    async def first_page(manga_id: str, volume: str, digest: str):
        try:
            async with covers.preview_slots:
                _, path = covers.book(
                    manga_id, metadata._resolve_volume_key(manga_id, validate(volume))
                )
                thumb = await asyncio.to_thread(
                    existing, path, covers.options(), preview=digest
                )
                if not thumb:
                    raise ValueError("Unreadable first page")
                return Response(
                    thumb,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store"},
                )
        except (ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
            raise HTTPException(
                404, "Refresh the book to inspect its first page"
            ) from exc

    @app.get("/api/covers/preview/{digest}")
    async def preview_cover(digest: str):
        try:
            async with covers.preview_slots:
                content = covers.catalogue.image(digest)
                info = await asyncio.to_thread(inspect_image, content, covers.options())
            return Response(content, media_type="image/" + info["format"].lower())
        except (ValueError, OSError) as exc:
            raise HTTPException(404, "Search again") from exc

    @app.post("/api/manga/{manga_id}/covers")
    async def cover_action(manga_id: str, body: dict):
        mid = manga_id
        action = body.get("action")
        try:
            covers.db.get_manga(mid)
            if action == "save":
                service.assert_mutations_allowed()
                options = Options.model_validate(body["options"])
                edition = Edition.model_validate(body["edition"])
                if any(
                    not 0 < a <= b <= c <= 20000
                    for a, b, c in zip(
                        options.minimum,
                        options.recommended,
                        options.preferred,
                        strict=True,
                    )
                ):
                    raise ValueError("Invalid dimensions")
                covers.db.apply_setting_changes(
                    {
                        "covers.options": options.model_dump_json(),
                        "covers.edition." + mid: edition.model_dump_json(),
                    }
                )
            if action in ("batch", "retry"):
                service.assert_mutations_allowed()
                if not covers.options().batch:
                    raise ValueError("Enable batch processing")
                if mid not in covers.jobs or covers.jobs[mid].done():
                    summary = covers.summary(mid)
                    volumes = sorted(summary)
                    if action == "retry":
                        last = {}
                        for run in reversed(covers.history(mid)):
                            last.update(run["results"])
                        volumes = [
                            v
                            for v in volumes
                            if (summary[v]["last"] or last.get(v))
                            in (*RETRYABLE, REVIEW, "Wrong edition")
                        ]
                    covers.jobs[mid] = asyncio.create_task(covers.run(mid, volumes))
            if action in ("status", "save", "batch", "retry"):
                return dict(
                    options=covers.options(),
                    edition=covers.edition(mid),
                    history=covers.history(mid),
                    volumes=await asyncio.to_thread(covers.summary, mid),
                    running=mid in covers.jobs and not covers.jobs[mid].done(),
                )
            vol = metadata._resolve_volume_key(mid, validate(body["volume"]))
            if action == "isbn":
                service.assert_mutations_allowed()
                raw = str(body.get("isbn", "")).strip()
                if raw and not isbn13(raw):
                    raise HTTPException(422, "Check the ISBN-13 checksum")
                covers.db.apply_setting_changes(
                    {f"covers.isbn.{mid}.{vol}": isbn13(raw)},
                    delete_keys=[f"covers.discovery.{mid}.{vol}"],
                )
                return {
                    "status": "Reference ISBN saved" if raw else "Using catalogue ISBN"
                }
            if action == "state":
                async with covers.preview_slots:
                    return await asyncio.to_thread(covers.state, mid, vol)
            if action == "public_image":
                try:
                    row = await covers.public_image(mid, vol)
                    return dict(rows=[row], errors=[], diagnostics=[])
                except (ValueError, OSError, httpx.HTTPError, Image.DecompressionBombError, SyntaxError) as exc:
                    provider = covers.distributor(mid, vol).get("provider", "Distributor")
                    return dict(rows=[], errors=[provider],
                                diagnostics=[provider + " · " + describe_error(exc)])
            if action == "search":
                _, path = covers.book(mid, vol)
                await asyncio.to_thread(existing, path, covers.options())
                rows, errors = await covers.search(mid, vol)
                return dict(
                    rows=rows, errors=errors, diagnostics=covers.catalogue.diagnostics,
                    distributor=covers.distributor(mid, vol),
                )
            if (
                action in ("select", "select_embed")
                and (mid, vol, body.get("digest")) not in covers.previews
            ):
                raise HTTPException(
                    409, "Search this volume again before choosing a cover"
                )
            if action == "select_embed":
                status = await covers.apply(mid, vol, action, body.get("digest"),
                                            replace_digest=body.get("replace_digest"))
            else:
                status = await covers.apply(mid, vol, action, body.get("digest"))
            covers.db.save_setting(f"covers.last.{mid}.{vol}", status)
            return {
                "status": status,
                "diagnostics": covers.catalogue.diagnostics if action == "auto" else [],
            }
        except TimeoutError as exc:
            raise HTTPException(504, "Catalogue search timed out") from exc
        except PermissionError as exc:
            raise HTTPException(
                409, "Write permission denied. Check the library and config UID/GID."
            ) from exc
        except FileNotFoundError as exc:
            raise HTTPException(
                409, "Archive or poster missing. Choose or upload an original first."
            ) from exc
        except zipfile.BadZipFile as exc:
            raise HTTPException(409, "Archive validation failed (ZIP or CRC).") from exc
        except ValueError as exc:
            reason = str(exc)
            if reason in {
                "Need one managed volume",
                "Archive differs from ledger",
                "Book changed",
                "Missing artwork hash",
                "Original artwork changed",
                "Invalid dimensions",
                "Preview expired. Search again.",
                "Invalid cover signature",
                "Cannot safely sort cover first",
                "Duplicate archive entries",
                "Invalid page index",
                "Invalid ComicInfo",
                "First original page already contains this cover",
                "Missing ledger or unresolved cover transaction",
                "Missing original artwork",
                "Edition repair unavailable. Search the volume again.",
                "First page changed",
                "Embedded cover could not be confirmed",
                "Edition changed during search",
            }:
                raise HTTPException(409, reason) from exc
            raise HTTPException(
                409,
                "Invalid settings, edition or unsupported image. Check the file and resolution limits.",
            ) from exc
        except OSError as exc:
            raise HTTPException(
                409,
                f"Archive or cache I/O failed (errno {exc.errno}). Check storage and permissions.",
            ) from exc
        except (KeyError, TypeError) as exc:
            raise HTTPException(
                409,
                "Missing volume or incomplete artwork metadata. Refresh the volume and select an image.",
            ) from exc
