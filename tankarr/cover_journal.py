"""One durable intent per book. All calls run under the library mutation lock."""

import json
import os
import re
import uuid

from tankarr.archive import fsync_directory, sha256

PREFIX = "covers.pending."


def _digest(path):
    if path.is_symlink():
        raise ValueError("Symlink in cover transaction")
    return sha256(path) if path.exists() else None


def _entries(path, state):
    token = state["token"]
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid cover transaction")
    for kind, dest in (("book", path), ("poster", path.with_suffix(".jpg"))):
        if kind in state:
            yield dest, path.with_name(f".{token}.{kind}.rollback"), state[kind]


def finish(db, key, path, *, verify=True):
    """Idempotent even if recovery itself is interrupted. Never overwrite a third version."""
    state = json.loads(db.get_setting(key))
    chapter = db.get_chapter(key.removeprefix(PREFIX))
    committed = state.get("committed", False)
    if (
        str(path) != state["path"]
        or not chapter["downloaded"]
        or chapter["library_sha256"] != state["book"][int(committed)]
    ):
        raise ValueError("Cover ledger changed")
    for dest, backup, (before, after) in _entries(path, state):
        if verify:
            current = _digest(dest)
            if current not in (before, after) or (committed and current != after):
                raise ValueError("Unexpected file during cover recovery")
            if backup.is_symlink() or (backup.exists() and _digest(backup) != before):
                raise ValueError("Unexpected cover backup")
            if not committed and current != before:
                if before is None:
                    dest.unlink()
                elif backup.exists():
                    os.replace(backup, dest)
                else:
                    raise ValueError("Missing cover backup")
        backup.unlink(missing_ok=True)
    fsync_directory(path.parent)
    db.delete_setting(key)


def recover(service):
    db = service.database
    with db.connect() as connection:
        keys = connection.execute(
            "SELECT key FROM setting WHERE key GLOB 'covers.pending.*'"
        ).fetchall()
    for (key,) in keys:
        chapter = db.get_chapter(key.removeprefix(PREFIX))
        if chapter["provider"] == "adopted":
            raise ValueError("Adopted book in journal")
        path = service._recorded_library_path(
            chapter["library_path"], service._library_root()
        )
        finish(db, key, path)


class CoverJournal:
    def __init__(self, db, chapter, poster_sha=None):
        self.db = db
        self.chapter = chapter
        self.poster_sha = poster_sha

    def publish(self, path, temp, digest, commit):
        db = self.db
        key = PREFIX + self.chapter["id"]
        before = self.chapter["library_sha256"]
        if not before or db.get_setting(key):
            raise ValueError("Missing ledger or unresolved cover transaction")
        state = dict(token=uuid.uuid4().hex, path=str(path), book=[before, digest])
        if self.poster_sha:
            state["poster"] = [_digest(path.with_suffix(".jpg")), self.poster_sha]
        # Commit intent before any file changes. A hard link retains each old inode.
        with db.write_snapshot():
            self._check()
            if db.get_setting(key):
                raise ValueError("Concurrent cover transaction")
            db.save_setting(key, json.dumps(state))
        try:
            for dest, backup, (old, _) in _entries(path, state):
                if _digest(dest) != old:
                    raise ValueError("Book or poster changed")
                if old and (dest != path or temp is not None):
                    os.link(dest, backup)
            fsync_directory(path.parent)
            if temp is not None:
                os.replace(temp, path)
                fsync_directory(path.parent)
            with db.write_snapshot():
                self._check()
                commit(digest)
                # A metadata-only refresh changes the archive hash, not the
                # verified front page. Carry its proof forward in this commit.
                evidence_key = "covers.embedded." + self.chapter["id"]
                evidence = json.loads(db.get_setting(evidence_key) or "{}")
                if evidence.get("archive") == before and digest != before:
                    evidence["archive"] = digest
                    db.save_setting(evidence_key, json.dumps(evidence))
                # The decision and ledger are committed by the same SQLite transaction.
                state["committed"] = True
                db.save_setting(key, json.dumps(state))
        except BaseException:
            finish(db, key, path)
            raise
        finish(db, key, path, verify=False)

    def _check(self):
        current = self.db.get_chapter(self.chapter["id"])
        if any(
            current[k] != self.chapter[k]
            for k in ("downloaded", "library_path", "library_sha256")
        ):
            raise ValueError("Book changed")
