"""Official volume artwork workflow shared by assembly, series and book controls."""

import asyncio
import json
import os
import uuid
import zipfile
from contextlib import contextmanager

from fastapi import HTTPException, Response

from tankarr.archive import count_archive_pages
from tankarr.assemble import BookAssembler
from tankarr.comicinfo import build_comic_info
from tankarr.cover_search import (
    Catalogue,
    Edition,
    Options,
    best,
    inspect_image,
    isbn13,
)
from tankarr.portable import edit, owned, save_original


@contextmanager
def rollback_poster(path):
    """Keep the old JPEG until the SQLite transaction has committed."""
    backup = path.with_name(f".{uuid.uuid4().hex}.poster-rollback")
    if path.is_symlink():
        raise ValueError("Unsafe poster")
    existed = path.exists()
    if existed:
        os.link(path, backup)
    try:
        yield
    except BaseException:
        if existed:
            os.replace(backup, path)
            backup.unlink(missing_ok=True)
        else:
            path.unlink(missing_ok=True)
        raise
    else:
        backup.unlink(missing_ok=True)


class Covers:
    def __init__(self, service, metadata):
        self.service = service
        self.meta = metadata
        self.db = metadata.database
        self.catalogue = Catalogue()
        self.queue = asyncio.Lock()
        self.jobs = {}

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

    def reference(self, mid, vol):
        book = dict(self.record(mid, vol))
        reference = self.db.get_setting(f"covers.isbn.{mid}.{vol}")
        if reference:
            book["isbn"] = reference
        return book

    def protected(self, manga, vol):
        record = self.meta._volume_metadata_record(manga["id"], vol) or {}
        data = record.get("data") or {}
        if data.get("artwork_selection_mode") == "manual" or data.get(
            "artwork_source"
        ) in ("upload", "sidecar"):
            return True
        sidecar = self.meta._volume_cover_files(manga, vol)["sidecar"]
        return bool(sidecar and sidecar["sha256"] != record.get("artwork_sha256"))

    async def search(self, mid, vol):
        manga = self.db.get_manga(mid)
        edition = self.edition(mid)
        options = self.options()
        edition.publisher = edition.publisher or options.publisher
        data = (self.db.get_series_metadata(mid) or {}).get("data") or {}
        titles = [
            edition.english_title or manga["title"],
            manga.get("source_title"),
            *(data.get("alternate_titles") or []),
            *(manga.get("alternate_titles") or []),
        ]
        return await self.catalogue.search(
            titles, vol, edition, self.reference(mid, vol), options
        )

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

    def change(self, mid, vol, content, automatic, artwork=None, embed=True):
        chapter, path = self.book(mid, vol)
        if automatic and chapter["language"] != "en":
            raise ValueError("English books only")
        with zipfile.ZipFile(path) as archive:
            had = bool(owned(archive))
        delta = int(content is not None) - int(had)

        volume_metadata = dict(self.record(mid, vol))
        if automatic and artwork:
            volume_metadata.update(artwork["edition_fields"])
        poster = path.with_suffix(".jpg")

        def commit(digest):
            from contextlib import nullcontext

            with (
                rollback_poster(poster) if artwork else nullcontext(),
                self.db.write_snapshot(),
            ):
                current = self.db.get_chapter(chapter["id"])
                if (
                    current["library_sha256"] != chapter["library_sha256"]
                    or current["library_path"] != chapter["library_path"]
                ):
                    raise ValueError("Book changed")
                if artwork:
                    self.meta._save_volume_artwork(
                        mid, vol, artwork, base=volume_metadata
                    )
                    self.service._replace_artwork_sidecar(
                        self.meta._stored_artwork_file(artwork), poster
                    )
                if not embed:
                    return
                self.db.mark_chapter_downloaded(chapter["id"], path, digest)
                self.db.set_release_pages(chapter["id"], count_archive_pages(path))
                position = self.db.reader_bookmark(mid)
                if delta and position and position["chapter_id"] == chapter["id"]:
                    self.db.save_reader_bookmark(
                        mid,
                        chapter["id"],
                        page_index=max(0, position["page_index"] + delta),
                    )

        if not embed:
            commit(None)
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
        )
        return path

    async def apply(self, mid, vol, action, digest=None):
        options = self.options()
        manga = self.db.get_manga(mid)
        automatic = action == "auto"
        if automatic:
            if self.book(mid, vol)[0]["language"] != "en":
                return "review language"
            if await asyncio.to_thread(self.protected, manga, vol):
                return "protected"
            book_reference = self.reference(mid, vol)
            edition = self.edition(mid)
            async with asyncio.timeout(40):
                rows, errors = await self.search(mid, vol)
            choice = best(rows)
            if not choice:
                if rows:
                    return "review edition or quality"
                return "provider unavailable" if errors else "missing"
            digest = choice["digest"]
        path = None
        async with self.meta._series_lock(mid), self.service._mutation_lock:
            self.service.assert_mutations_allowed()
            if automatic:
                if (
                    self.options() != options
                    or self.reference(mid, vol) != book_reference
                    or self.edition(mid) != edition
                ):
                    return "review edition or quality"
                if await asyncio.to_thread(self.protected, manga, vol):
                    return "protected"
                if self.book(mid, vol)[0]["language"] != "en":
                    return "review language"
            prepared = None
            if action in ("auto", "select"):
                content = self.catalogue.image(digest)
                prepared = await asyncio.to_thread(
                    self.meta.artwork.prepare_bytes, content
                )
            elif action == "embed":
                source, _, key = self.meta.artwork_response(mid, vol)
                if not key or not self.service._valid_sha256(key):
                    raise ValueError("Missing artwork hash")
                original = self.meta.settings.data_dir / "cover-originals" / key
                content = (original if original.is_file() else source).read_bytes()
            elif action == "restore":
                content = None
            else:
                raise ValueError("Unknown action")
            artwork = None
            if prepared:
                stored = await asyncio.to_thread(
                    self.meta.artwork.store_prepared,
                    mid,
                    f"volume-{vol}-{digest}",
                    prepared,
                )
                await asyncio.to_thread(
                    save_original, self.meta.settings, stored, content
                )
                artwork = {
                    **stored,
                    "edition_fields": {
                        "isbn": choice["isbn"],
                        "publisher": choice["publisher"],
                    }
                    if automatic
                    else {},
                    "source": choice["provider"] if automatic else "upload",
                    "source_url": "isbn:" + choice["isbn"]
                    if automatic
                    else "user-upload",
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
                options.embed or action in ("embed", "restore"),
            )
        if path:
            await self.service._sync_imported_path_with_komga(path)
        if prepared and self.meta.komga is not None:
            await self.meta.sync_to_komga(mid, force=True)
        if action == "restore":
            return "Restored CBZ. Separate poster retained."
        return "embedded" if path else "separate"

    async def assembled(self, mid, vol):
        options = self.options()
        if options.automatic and options.assembly:
            try:
                status = await self.apply(mid, vol, "auto")
            except Exception:  # noqa: BLE001 - preserve successful assembly
                status = "failed"
            history = [{"total": 1, "results": {vol: status}}, *self.history(mid)[:9]]
            self.db.save_setting("covers.history." + mid, json.dumps(history))
            return status
        return "disabled"

    def history(self, mid):
        return json.loads(self.db.get_setting("covers.history." + mid) or "[]")

    async def run(self, mid, volumes):
        async with self.queue:
            history = self.history(mid)
            run = {"total": len(volumes), "results": {}}
            history = [run, *history[:9]]
            self.db.save_setting("covers.history." + mid, json.dumps(history))
            for attempt in range(2):
                if attempt:
                    if not self.options().retry:
                        break
                    volumes = [
                        v
                        for v, s in run["results"].items()
                        if s in ("missing", "provider unavailable", "failed")
                    ]
                    if not volumes:
                        break
                    await asyncio.sleep(60)
                    self.catalogue.cache.clear()
                for vol in volumes:
                    if not self.options().batch:
                        return
                    try:
                        status = await self.apply(mid, vol, "auto")
                    except Exception:  # noqa: BLE001 - isolate a failed volume
                        status = "failed"
                    run["results"][vol] = status
                    self.db.save_setting("covers.history." + mid, json.dumps(history))


def register_covers(app, service, metadata, validate):
    covers = Covers(service, metadata)
    service.covers = covers

    @app.get("/api/covers/preview/{digest}")
    async def preview_cover(digest: str):
        try:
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
                covers.db.save_setting("covers.options", options.model_dump_json())
                covers.db.save_setting(
                    "covers.edition." + mid, edition.model_dump_json()
                )
            if action in ("batch", "retry"):
                service.assert_mutations_allowed()
                if not covers.options().batch:
                    raise ValueError("Enable batch processing")
                if mid not in covers.jobs or covers.jobs[mid].done():
                    volumes = sorted(
                        {
                            str(c["volume"])
                            for c in covers.db.list_all_chapters(mid)
                            if c.get("downloaded")
                            and c.get("volume")
                            and not c.get("chapter")
                            and c["language"] == "en"
                        }
                    )
                    if action == "retry":
                        last = {}
                        for run in reversed(covers.history(mid)):
                            last.update(run["results"])
                        volumes = [
                            v
                            for v in volumes
                            if last.get(v)
                            in (
                                "failed",
                                "missing",
                                "provider unavailable",
                                "review edition or quality",
                            )
                        ]
                    covers.jobs[mid] = asyncio.create_task(covers.run(mid, volumes))
            if action in ("status", "save", "batch", "retry"):
                return dict(
                    options=covers.options(),
                    edition=covers.edition(mid),
                    history=covers.history(mid),
                    running=mid in covers.jobs and not covers.jobs[mid].done(),
                )
            vol = metadata._resolve_volume_key(mid, validate(body["volume"]))
            if action == "isbn":
                service.assert_mutations_allowed()
                raw = str(body.get("isbn", "")).strip()
                if raw and not isbn13(raw):
                    raise HTTPException(422, "Check the ISBN-13 checksum")
                covers.db.save_setting(f"covers.isbn.{mid}.{vol}", isbn13(raw))
                return {
                    "status": "Reference ISBN saved" if raw else "Using catalogue ISBN"
                }
            if action == "state":
                _, path = covers.book(mid, vol)
                with zipfile.ZipFile(path) as archive:
                    return {
                        "isbn": covers.db.get_setting(f"covers.isbn.{mid}.{vol}") or "",
                        "status": "embedded"
                        if owned(archive)
                        else "no embedded Tankarr cover",
                    }
            if action == "search":
                rows, errors = await covers.search(mid, vol)
                return dict(rows=rows, errors=errors)
            return {"status": await covers.apply(mid, vol, action, body.get("digest"))}
        except (KeyError, ValueError, TypeError, OSError, zipfile.BadZipFile) as exc:
            raise HTTPException(
                409,
                "Check edition settings, managed book, archive integrity and cached artwork.",
            ) from exc
