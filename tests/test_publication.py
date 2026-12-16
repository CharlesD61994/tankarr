import json
from unittest.mock import AsyncMock

import pytest

from tankarr.archive import sha256
from tankarr.assembly_batch import BookAssemblyBatch
from tankarr.publication import Publication, enqueue
from tests.test_assemble import complete_book as complete_book
from tests.test_book_map import save


@pytest.fixture
def reader(complete_book, tmp_path, monkeypatch):
    db, service, assembler, _ = complete_book
    reader = tmp_path / "published"
    reader.mkdir()
    monkeypatch.setenv("TANKARR_PUBLICATION_DIR", str(reader))
    db.save_setting(
        "books.preferences",
        json.dumps(dict(management="hybrid", publication="volumes", scan=True)),
    )
    service.publication = job = Publication(service, BookAssemblyBatch(assembler))
    return job, reader


@pytest.mark.asyncio
async def test_publish_after_import_and_restart(complete_book, reader, monkeypatch):
    db, service, assembler, paths = complete_book
    job, root = reader
    scan = AsyncMock(return_value=dict(triggered=True))
    monkeypatch.setattr(service.komga, "scan", scan, raising=False)
    db.forget_duplicate_download("chapter-56")
    plan = job.plan()
    assert len(plan["staged"]) == 2 and not plan["write"]
    job.sync(plan["snapshot"])
    service.settings.assemble_books_automatically = True
    await job.tick()
    assert not list(root.rglob("*.cbz"))
    scan.assert_not_called()
    db.mark_chapter_downloaded("chapter-56", paths[2], sha256(paths[2]))
    db.close()
    job = Publication(service, BookAssemblyBatch(assembler))
    await job.tick()
    published = list(root.rglob("*.cbz"))
    assert len(published) == 1
    assert sha256(published[0]) == next(iter(job.files().values()))["sha"]
    scan.assert_awaited_once()
    await job.tick()
    scan.assert_awaited_once()


@pytest.mark.asyncio
async def test_hybrid_and_replacement(complete_book, reader, monkeypatch):
    db, service, _, paths = complete_book
    job, root = reader
    db.save_setting("books.preferences.manga-1", '{"publication":"hybrid"}')
    rows = [
        dict(volume="1", chapters=["55", "55.5"], confirmed=True, latest_after=True)
    ]
    save(complete_book, rows)
    job.sync(job.plan()["snapshot"])
    assert (
        len(job.files()) == 1 and next(iter(job.files().values()))["id"] == "chapter-56"
    )
    assert all(path.exists() for path in paths)
    rows.append(dict(volume="2", chapters=["56"], confirmed=True, latest_after=True))
    save(complete_book, rows)
    job.sync()
    assert len(job.files()) == 1
    service.settings.assemble_books_automatically = True
    monkeypatch.setattr(
        service.komga, "scan", AsyncMock(side_effect=OSError), raising=False
    )
    await job.tick()
    assert len(job.files()) == 2 and all(r["book"] for r in job.files().values())
    assert len(list(root.rglob("*.cbz"))) == 2 and db.get_setting("reader.scan")


def test_collision_and_interrupted_publication(complete_book, reader, monkeypatch):
    db, service, _, paths = complete_book
    job, root = reader
    db.save_setting("books.preferences", '{"publication":"chapters"}')
    plan = job.plan()
    assert len(plan["write"]) == 3 and not list(root.iterdir())
    (root / "foreign.cbz").write_bytes(b"protected")
    with pytest.raises(ValueError, match="empty"):
        job.sync(plan["snapshot"])
    (root / "foreign.cbz").rename(root.parent / "foreign.cbz")
    from tankarr import publication

    atomic = publication.publish

    def interrupt(*args):
        atomic(*args)
        raise OSError

    with monkeypatch.context() as m:
        m.setattr(publication, "publish", interrupt)
        with pytest.raises(OSError):
            job.sync(plan["snapshot"])
    job = Publication(service, job.batch)
    job.sync()
    assert len(job.files()) == 3
    target = root / next(iter(job.files()))
    target.write_bytes(b"modified")
    enqueue(db, "manga-1")
    with pytest.raises(ValueError, match="changed"):
        job.sync()
    assert all(path.exists() for path in paths)


def test_preferences_preview_activation_and_persistence(reader, complete_book):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from tankarr.publication import register_publication

    job, root = reader
    db, service, *_ = complete_book
    app = FastAPI()
    register_publication(app, service, job.batch)
    with TestClient(app) as client:
        url = "/api/library/publication"
        mid = "manga-1"
        preferences = {"management": "volumes", "publication": "chapters"}
        saved = client.post(
            url, json=dict(action="save", manga_id=mid, options=preferences)
        )
        assert saved.status_code == 200 and saved.json()["options"] == preferences
        db.close()
        assert (
            client.post(url, json=dict(action="status", manga_id=mid)).json()[
                "effective"
            ]["management"]
            == "volumes"
        )
        preview = client.post(url, json=dict(action="preview")).json()
        assert len(preview["write"]) == 3 and not list(root.iterdir())
        assert (
            client.post(
                url, json=dict(action="activate", snapshot="invalid")
            ).status_code
            == 409
        )
        assert not list(root.iterdir())
        assert client.post(
            url, json=dict(action="activate", snapshot=preview["snapshot"])
        ).json()["active"]
        assert len(list(root.rglob("*.cbz"))) == 3
