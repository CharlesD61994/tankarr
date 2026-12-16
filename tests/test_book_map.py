import pytest

from tankarr.assemble import AssemblyConflict
from tankarr.book_map import freeze, latest, read_map
from tankarr.operator_map import OperatorChapterMap
from tankarr.series_units import load_series_units
from tests.test_assemble import complete_book as complete_book


def save(fixture, rows):
    db, service, *_ = fixture
    editor = OperatorChapterMap(db, service)
    preview = editor.preview("manga-1", rows, "replace")
    return editor.commit("manga-1", rows, preview["confirmation_snapshot"], "replace")


@pytest.mark.asyncio
async def test_exact_running_book_with_preliminary(complete_book):
    db, service, assembler, paths = complete_book
    mid = "manga-1"
    db.save_setting("books.preferences." + mid, '{"management":"hybrid"}')
    db.update_manga(mid, {"status_override": "continuing"})
    rows = [
        dict(
            volume="12",
            first_chapter="55",
            last_chapter="90",
            confirmed=True,
            chapters=["55", "55.5", "56"],
            preliminary=[dict(id="A", release_id="chapter-55")],
            excluded=["55", "55.5"],
        )
    ]
    save(complete_book, rows)
    db.close()
    units = load_series_units(db, mid)
    assert units["form"] == "volumes" and units["hybrid"]
    assert next(b for b in units["books"] if b["volume"] == "12")["can_assemble"]
    p = assembler.preview(mid, "12")
    assert [r["chapter"] for r in p["chapters"]] == ["A", "56"]
    result = await assembler.assemble(mid, "12", p["confirmation_snapshot"])
    assert result["pages"] == 4 and paths[1].exists()
    assert read_map(db, mid)[0]["resolved"]["A"]["release_id"] == "chapter-55"


@pytest.mark.parametrize(
    "change,reason",
    [
        (dict(preliminary=["A"]), "Unrecognized"),
        (dict(confirmed=False), "Unconfirmed"),
        (dict(published=False), "not yet published"),
        (dict(chapters=[]), "Incomplete"),
    ],
)
def test_incomplete_book_is_blocked(complete_book, change, reason):
    db, _, assembler, paths = complete_book
    save(
        complete_book,
        [
            {
                **dict(
                    volume="12", first_chapter="55", last_chapter="56", confirmed=True
                ),
                **change,
            }
        ],
    )
    with pytest.raises(AssemblyConflict, match=reason):
        assembler.preview("manga-1", "12")
    assert all(p.exists() for p in paths)


def test_latest_exclusions_and_decimal_collisions():
    row = dict(
        volume="1",
        first_chapter="1",
        last_chapter="3",
        confirmed=True,
        excluded=["2", "4"],
        latest_after=True,
    )
    rows, _ = freeze([row], ["1", "2", "3", "4", "5"])
    assert list(rows[0]["resolved"]) == ["1", "3"]
    assert not latest(rows, "4") and latest(rows, "5") and not latest(rows, "3.5")
    with pytest.raises(ValueError, match="Duplicate"):
        freeze([{**row, "chapters": ["0.1", "0.10"]}], [])
