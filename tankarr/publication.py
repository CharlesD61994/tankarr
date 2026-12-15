"""A separate, opt-in reader tree. The primary library and its ledger never move."""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from pathlib import Path

from fastapi import HTTPException

from tankarr.archive import fsync_directory, sha256, validate_cbz
from tankarr.book_map import latest, modes, read_map, resolve
from tankarr.series_units import _is_book

logger = logging.getLogger(__name__)
ACTIVE = "reader.active"

PENDING = "reader.intent"


def install_events(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS reader_file(
        name TEXT PRIMARY KEY, record TEXT NOT NULL)""")
    # Same commit as the import. One outstanding generation per series.
    connection.execute("""CREATE TABLE IF NOT EXISTS book_event(
        manga_id TEXT PRIMARY KEY, generation TEXT NOT NULL)""")
    for name, event in (
        ("insert", "INSERT"),
        ("change", "UPDATE OF downloaded,library_path,library_sha256"),
    ):
        condition = (
            "NEW.downloaded=1"
            if name == "insert"
            else "(NEW.downloaded=1 OR OLD.downloaded=1) AND (NEW.downloaded IS NOT OLD.downloaded OR NEW.library_path IS NOT OLD.library_path OR NEW.library_sha256 IS NOT OLD.library_sha256)"
        )
        connection.execute(f"""CREATE TRIGGER IF NOT EXISTS book_event_{name} AFTER {event} ON chapter_release WHEN {condition}
        BEGIN INSERT INTO book_event VALUES(NEW.manga_id,hex(randomblob(16)))
        ON CONFLICT(manga_id) DO UPDATE SET generation=excluded.generation; END""")


def enqueue(db, mid):
    with db.connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO book_event VALUES(?,hex(randomblob(16)))", (mid,)
        )


def stamp(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def destination(root, name):
    path = root / name
    if (
        Path(name).is_absolute()
        or ".." in Path(name).parts
        or path.suffix.lower() != ".cbz"
        or path.resolve() != path
        or path.is_symlink()
    ):
        raise ValueError("Unsafe publication path")
    return path


def publish(source, target, expected, old):
    if validate_cbz(source)["sha256"] != expected:
        raise ValueError("Archive validation failed. Check the source ledger.")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{uuid.uuid4().hex}.partial")
    try:
        # Never share writable inodes between Tankarr and the reader.
        with source.open("rb") as src, temp.open("xb") as dst:
            shutil.copyfileobj(src, dst, 1024**2)
            dst.flush()
            os.fsync(dst.fileno())
        if sha256(temp) != expected:
            raise ValueError("Reader copy does not match the source")
        if old and target.exists():
            if target.is_symlink() or sha256(target) != old["sha"]:
                raise ValueError("Reader destination changed")
            os.replace(temp, target)
        else:
            os.link(temp, target)
        fsync_directory(target.parent)
    finally:
        temp.unlink(missing_ok=True)


class Publication:
    def __init__(self, service, batch):
        self.service = service
        self.db = service.database
        self.batch = batch
        self.root = service.settings.publication_dir or os.getenv(
            "TANKARR_PUBLICATION_DIR", ""
        )
        self.active = bool(self.db.get_setting(ACTIVE))
        self.status = ""
        self.last_scan = 0

    def directory(self):
        root = Path(self.root)
        if (
            not self.root
            or not root.is_absolute()
            or root.resolve() != root
            or not root.is_dir()
        ):
            raise ValueError("Mount a dedicated absolute TANKARR_PUBLICATION_DIR")
        for other in (
            self.service._library_root(),
            self.service.settings.data_dir,
            self.service.settings.import_dir,
        ):
            if other and (
                root.is_relative_to(other.resolve())
                or other.resolve().is_relative_to(root)
            ):
                raise ValueError("Reader and managed roots must be separate")
        return root

    def files(self):
        with self.db.connect() as c:
            return {
                r[0]: json.loads(r[1])
                for r in c.execute("SELECT name,record FROM reader_file")
            }

    def published(self, mid):
        with self.db.connect() as c:
            return [
                r[0]
                for r in c.execute(
                    """SELECT json_extract(record,'$.volume') FROM reader_file
              WHERE json_extract(record,'$.mid')=? AND json_extract(record,'$.book')=1""",
                    (mid,),
                )
            ]

    def plan(self, only=None):
        root = self.directory()
        library = self.service._library_root()
        marker = root / ".tankarr-reader"
        token = self.db.get_setting(ACTIVE)
        if token:
            if (
                marker.is_symlink()
                or not marker.is_file()
                or marker.stat().st_size > 64
                or marker.read_text() != token
            ):
                raise ValueError("Reader mount identity changed")
        elif any(root.iterdir()):
            raise ValueError(
                "Use an empty reader mount. Existing files will not be adopted."
            )
        old = self.files()
        wanted = {}
        staged = []
        with self.db.connect() as c:
            mids = [
                r[0]
                for r in c.execute(
                    "SELECT DISTINCT manga_id FROM chapter_release WHERE downloaded=1 ORDER BY manga_id"
                )
            ]
        if only is not None:
            old = {n: r for n, r in old.items() if r["mid"] in only}
            mids = [m for m in mids if m in only]
        for mid in mids:
            mode = modes(self.db, mid)["publication"]
            manga = self.db.get_manga(mid, include_logical_counts=False)
            releases = self.db.list_chapters(mid, manga["preferred_language"])
            rows = read_map(self.db, mid)
            resolved = resolve(rows, releases)
            assigned = {
                r["id"]: v
                for v, d in resolved.items()
                for group in d["groups"].values()
                for r in group
            }
            owned = {
                r["volume"]
                for r in releases
                if r["downloaded"]
                and _is_book(r)
                and r.get("provider") != "adopted"
                and r.get("library_path")
            }
            reliable = not any(b["reason"] for b in resolved.values())
            for r in releases:
                if (
                    not r["downloaded"]
                    or not r.get("library_path")
                    or r.get("provider") == "adopted"
                ):
                    continue
                path = self.service._recorded_library_path(
                    str(r["library_path"]), library
                )
                if path.suffix.lower() != ".cbz":
                    continue
                name = path.relative_to(library).as_posix()
                target = destination(root, name)
                book = _is_book(r)
                volume = assigned.get(r["id"])
                is_latest = (
                    not volume
                    and reliable
                    and latest(rows, r.get("chapter"))
                    and r.get("volume") not in owned
                )
                waiting = (
                    volume
                    and volume not in owned
                    and old.get(name, {}).get("id") == r["id"]
                )
                if not (
                    mode == "legacy"
                    or (book and mode != "chapters")
                    or (
                        not book
                        and (
                            mode == "chapters"
                            or (mode == "hybrid" and (is_latest or waiting))
                        )
                    )
                ):
                    staged.append(name)
                    continue
                digest = self.service._expected_library_digest(r)
                if not digest:
                    raise ValueError(
                        "Missing SHA-256. Verify the managed library first."
                    )
                if name in wanted or (target.exists() and name not in old):
                    raise ValueError("Collision in reader library")
                wanted[name] = dict(
                    sha=digest,
                    mid=mid,
                    id=r["id"],
                    book=book,
                    volume=r.get("volume"),
                    source=stamp(path),
                )
        changed = []
        for name, record in wanted.items():
            path = destination(root, name)
            previous = old.get(name, {})
            if not path.exists() or previous != {**record, "target": stamp(path)}:
                if path.exists() and sha256(path) != previous.get("sha"):
                    raise ValueError("Reader destination changed")
                changed.append(name)
        removed = sorted(set(old) - set(wanted))
        full = dict(
            files=wanted,
            old=old,
            write=sorted(changed, key=lambda n: not wanted[n]["book"]),
            retire=removed,
            staged=sorted(staged),
        )
        full["snapshot"] = hashlib.sha256(
            json.dumps(full, sort_keys=True).encode()
        ).hexdigest()
        return full

    def recover(self):
        raw = self.db.get_setting(PENDING)
        if not raw:
            return
        intent = json.loads(raw)
        root = self.directory()
        marker = root / ".tankarr-reader"
        if (
            marker.is_symlink()
            or not marker.is_file()
            or marker.stat().st_size > 64
            or marker.read_text() != self.db.get_setting(ACTIVE)
        ):
            raise ValueError("Reader mount identity changed")
        name = intent["name"]
        path = destination(root, name)
        record = intent["record"]
        with self.db.write_snapshot(), self.db.connect() as c:
            if record and path.exists() and sha256(path) == record["sha"]:
                c.execute(
                    "INSERT OR REPLACE INTO reader_file VALUES(?,?)",
                    (name, json.dumps({**record, "target": stamp(path)})),
                )
            elif not record and not path.exists():
                c.execute("DELETE FROM reader_file WHERE name=?", (name,))
            self.db.save_setting("reader.scan", "1")
            self.db.delete_setting(PENDING)

    def sync(self, snapshot=None, only=None):
        self.service.assert_mutations_allowed()
        self.recover()
        plan = self.plan(only)
        root = self.directory()
        if snapshot is not None and plan["snapshot"] != snapshot:
            raise ValueError("Library changed. Preview again.")
        if not self.active:
            if not snapshot:
                raise ValueError("Preview and confirm the publication first")
            token = uuid.uuid4().hex
            marker = root / ".tankarr-reader"
            with marker.open("x") as f:
                f.write(token)
                f.flush()
                os.fsync(f.fileno())
            fsync_directory(root)
            self.db.save_setting(ACTIVE, token)
            self.active = True
        for name in plan["write"] + plan["retire"]:
            target = destination(root, name)
            record = plan["files"].get(name)
            old = plan["old"].get(name)
            self.db.save_setting(PENDING, json.dumps(dict(name=name, record=record)))
            if record:
                source = destination(self.service._library_root(), name)
                publish(source, target, record["sha"], old)
            elif target.exists():
                if sha256(target) != old["sha"]:
                    raise ValueError("Cannot retire a modified reader file")
                # Only detach a managed projection. No deletion of user files.
                archive = root / ".tankarr-retired"
                if archive.is_symlink():
                    raise ValueError("Invalid retirement directory")
                archive.mkdir(exist_ok=True)
                previous = archive / (old["sha"] + ".retired")
                if previous.exists() or previous.is_symlink():
                    if previous.is_symlink() or sha256(previous) != old["sha"]:
                        raise ValueError("Retirement collision")
                    target.unlink()
                else:
                    os.replace(target, previous)
                fsync_directory(archive)
                fsync_directory(target.parent)
            self.recover()
        self.status = f"Published to library · {len(plan['files'])} files"
        return self.status

    async def scan(self):
        if (
            not self.active
            or not self.db.get_setting("reader.scan")
            or not modes(self.db, "")["scan"]
            or time.monotonic() - self.last_scan < 60
        ):
            return
        self.last_scan = time.monotonic()
        try:
            result = await self.service.komga.scan()
            if result.get("triggered"):
                self.db.delete_setting("reader.scan")
        except Exception:  # noqa: BLE001 - optional reader
            self.status = "Published to library · Komga scan pending"

    async def recover_covers(self):
        covers = self.service.covers
        if not covers.options().automatic or not covers.options().assembly:
            return
        with self.db.connect() as c:
            rows = c.execute("""SELECT manga_id,volume FROM chapter_release
              WHERE provider='assembled' AND downloaded=1 AND volume IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM setting WHERE key='covers.last.'||manga_id||'.'||volume)
              LIMIT 4""").fetchall()
        for mid, vol in rows:
            if (mid, vol) not in getattr(self.service, "assembling", set()):
                await covers.assembled(mid, vol)

    async def tick(self, full=False):
        with self.db.connect() as c:
            events = [
                tuple(r)
                for r in c.execute(
                    "SELECT manga_id,generation FROM book_event LIMIT 20"
                )
            ]
        if full or events:
            if self.batch._busy():
                return
            self.service.assert_mutations_allowed()
            if full and hasattr(self.service, "covers"):
                await self.recover_covers()
            only = (
                None
                if full or any(m == "*" for m, _ in events)
                else {m for m, _ in events}
            )
            if self.service.settings.assemble_books_automatically:
                self.status = "Assembly queued"
                result = await self.batch.run_automatic(only=only)
                self.status = (
                    f"Assembled {result['assembled']} · {len(result['errors'])} errors"
                )
                if result["assembled"] >= 4:
                    enqueue(self.db, "*")
            if self.active:
                async with self.service._mutation_lock:
                    if getattr(self.service, "assembling", set()):
                        return
                    await self.batch.assembler._finish_thread(self.sync, None, only)
            with self.db.connect() as c:
                c.executemany(
                    "DELETE FROM book_event WHERE manga_id=? AND generation=?", events
                )
        await self.scan()

    async def loop(self, ready):
        recovery = 0
        while True:
            await asyncio.sleep(5)
            if not ready():
                continue
            try:
                full = time.monotonic() >= recovery
                if full:
                    recovery = time.monotonic() + 600
                await self.tick(full)
            except Exception as exc:  # noqa: BLE001 - keep recovery alive
                logger.warning("Book publication paused (%s)", type(exc).__name__)
                self.status = "Waiting for publication · check storage, permissions and archive integrity"
                await asyncio.sleep(55)


def register_publication(app, service, batch):
    job = service.publication = Publication(service, batch)

    @app.post("/api/library/publication")
    async def publication(body: dict):
        mid = body.get("manga_id") or ""
        if not isinstance(mid, str):
            raise HTTPException(422, "Invalid series ID")
        db = job.db
        if mid:
            try:
                db.get_manga(mid)
            except KeyError as exc:
                raise HTTPException(404, "Unknown series") from exc
        key = "books.preferences" + ("." + mid if mid else "")
        action = body.get("action")
        try:
            if action == "save":
                options = body["options"]
                if (
                    not isinstance(options, dict)
                    or set(options)
                    - (
                        {"management", "publication"}
                        if mid
                        else {"management", "publication", "scan"}
                    )
                    or options.get("management", "automatic")
                    not in ("automatic", "chapters", "volumes", "hybrid")
                    or options.get("publication", "legacy")
                    not in ("legacy", "chapters", "volumes", "hybrid")
                    or not isinstance(options.get("scan", False), bool)
                ):
                    raise ValueError("Invalid publication settings")
                async with service._mutation_lock:
                    service.assert_mutations_allowed(db_only=True)
                    db.save_setting(key, json.dumps(options))
                    enqueue(db, mid or "*")
            elif action in ("preview", "activate"):
                async with service._mutation_lock:
                    if getattr(service, "assembling", set()):
                        raise ValueError("Assembling. Try again after publication.")
                    if action == "preview":
                        plan = await asyncio.to_thread(job.plan)
                        return {
                            k: plan[k]
                            for k in ("snapshot", "write", "retire", "staged")
                        }
                    await batch.assembler._finish_thread(job.sync, body["snapshot"])
            published = await asyncio.to_thread(job.published, mid) if mid else []
            return dict(
                options=json.loads(db.get_setting(key) or "{}"),
                effective=modes(db, mid),
                active=job.active,
                configured=bool(job.root),
                status=job.status,
                published=published,
            )
        except (KeyError, ValueError, OSError) as exc:
            raise HTTPException(
                409,
                str(exc)
                if isinstance(exc, ValueError)
                else "Reader mount, file or permissions unavailable",
            ) from exc

    return job
