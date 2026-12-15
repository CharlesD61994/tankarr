"""Frozen operator definitions. Only explicit, complete books can be assembled."""

import json
import re
from decimal import Decimal

from tankarr.chapter_map import MapEntry, canonical_label, entries_from_boundaries


def read_map(db, mid):
    return json.loads(db.get_setting(f"books.map.{mid}") or "[]")


def label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w.-]{1,64}", value):
        raise ValueError("Use a stable chapter ID, e.g. A, 12.5 or prologue-A")
    return canonical_label(value) or value


def compile_map(rows, known):
    books = {}
    assigned = set()
    excluded = set()
    editions = {r["edition"] for r in rows if r.get("edition")}
    if len(editions) > 1:
        raise ValueError("Do not mix book editions in one map")
    explicit_ids = set()
    for row in rows:
        excluded.update(
            label(x) for x in row.get("excluded", []) + row.get("outside", [])
        )
    for row in rows:
        volume = canonical_label(row["volume"])
        if not volume or Decimal(volume) < 1 or volume in books:
            raise ValueError("Duplicate or invalid volume")
        if books and Decimal(volume) <= Decimal(next(reversed(books))):
            raise ValueError("Volume numbers must increase")
        chapters = row.get("chapters")
        if chapters is None:
            start = canonical_label(row.get("first_chapter"))
            end = canonical_label(row.get("last_chapter"))
            if start and end:
                if Decimal(end) - Decimal(start) > 10000:
                    raise ValueError("Book interval too large")
                chapters = list(
                    entries_from_boundaries(
                        [dict(volume=volume, first_chapter=start)],
                        last_chapter=end,
                        known_chapters=known,
                    )[0].chapters
                )
            else:
                chapters = []
        ordered = {}
        for item in [*row.get("preliminary", []), *chapters, *row.get("special", [])]:
            spec = dict(item) if isinstance(item, dict) else {"id": item}
            key = label(spec["id"])
            if key in excluded:
                continue
            if key in assigned:
                raise ValueError(
                    f"Duplicate chapter {key}. Use distinct IDs and release_id for decimal collisions."
                )
            assigned.add(key)
            if len(assigned) > 10000:
                raise ValueError("Map too large")
            rid = spec.get("release_id")
            if rid and rid in explicit_ids:
                raise ValueError("Duplicate release ID")
            if rid:
                explicit_ids.add(rid)
            ordered[key] = spec
        if not ordered:
            reason = "Incomplete chapter map"
        elif not row.get("published", True):
            reason = "Book not yet published"
        elif not row.get("confirmed", False):
            reason = "Unconfirmed boundaries"
        else:
            reason = ""
        books[volume] = dict(items=ordered, reason=reason)
    return books


def freeze(rows, known):
    books = compile_map(rows, known)
    result = []
    entries = []
    for raw, (volume, book) in zip(rows, books.items(), strict=True):
        ordered = book["items"]
        row = {**raw, "volume": volume}
        if ordered:
            row["first_chapter"] = next(iter(ordered))
            row["last_chapter"] = next(reversed(ordered))
        if raw.get("chapters") is None and ordered:
            extras = {
                label(s["id"] if isinstance(s, dict) else s)
                for s in raw.get("preliminary", []) + raw.get("special", [])
            }
            row["chapters"] = [key for key in ordered if key not in extras]
        row["resolved"] = ordered
        row["reason"] = book["reason"]
        result.append(row)
        # Never expose a subset of a book as a complete numeric map.
        if not book["reason"] and all(
            canonical_label(k) and not v.get("aliases") and not v.get("release_id")
            for k, v in ordered.items()
        ):
            entries.append(MapEntry((volume,), tuple(ordered), True, source="operator"))
    return result, entries


def export_rows(rows):
    return [
        {k: v for k, v in r.items() if k not in ("resolved", "reason")} for r in rows
    ]


def resolve(rows, releases):
    index = {}

    def add(key, release):
        if key:
            index.setdefault(str(key), {})[release["id"]] = release

    for r in releases:
        if r.get("release_unit") == "volume":
            continue
        add(("id", r["id"]), r)
        if (r.get("numbering_status") or "mapped") == "mapped":
            add(canonical_label(r.get("chapter")), r)
        for field in ("source_chapter", "source_title", "title", "chapter"):
            if r.get(field) is not None:
                add(("alias", str(r[field])), r)
    used = {}
    result = {}
    for row in rows:
        volume = row["volume"]
        info = result[volume] = dict(reason=row["reason"], groups={})
        for key, spec in row["resolved"].items():
            if rid := spec.get("release_id"):
                found = index.get(str(("id", rid)), {})
            elif spec.get("aliases") or not canonical_label(key):
                found = {}
                for alias in spec.get("aliases") or [key]:
                    found.update(index.get(str(("alias", alias)), {}))
                if len(found) > 1:
                    info["reason"] = f"Ambiguous chapter {key}. Specify release_id"
            else:
                found = index.get(key, {})
            for rid in found:
                if rid in used:
                    result[used[rid]]["reason"] = info["reason"] = (
                        "Release assigned twice"
                    )
                used[rid] = volume
            if any(
                (r.get("numbering_status") or "mapped") != "mapped"
                for r in found.values()
            ) and not spec.get("release_id"):
                info["reason"] = f"Ambiguous chapter {key}. Specify release_id"
            if not found and not info["reason"]:
                info["reason"] = f"Unrecognized chapter {key}"
            info["groups"][key] = list(found.values())
    return result


def latest(rows, number):
    """No inference across missing, provisional or unpublished boundaries."""
    value = canonical_label(number)
    if not rows or not value or "." in value:
        return False
    for i, r in enumerate(rows, 1):
        if (
            r["volume"] != str(i)
            or r["reason"]
            or value in r.get("excluded", []) + r.get("outside", [])
        ):
            return False
    end = canonical_label(rows[-1].get("last_chapter"))
    return bool(
        end and Decimal(value) > Decimal(end) and rows[-1].get("latest_after") is True
    )


def modes(db, mid):
    defaults = {"management": "automatic", "publication": "legacy", "scan": False}
    defaults.update(json.loads(db.get_setting("books.preferences") or "{}"))
    overrides = json.loads(db.get_setting("books.preferences." + mid) or "{}")
    return {**defaults, **overrides}


def apply_management(manga, units, releases):
    from tankarr.series_form import PAUSED_STATUSES, RUNNING_STATUSES, _status
    from tankarr.series_units import _file_rows, _new_slot
    from tankarr.unit_strategy import operator_chose_unit

    rows = json.loads(manga.get("book_map") or "[]")
    preferences = {
        **json.loads(manga.get("book_defaults") or "{}"),
        **json.loads(manga.get("book_preferences") or "{}"),
    }
    management = preferences.get("management", "automatic")
    if management == "automatic":
        if operator_chose_unit(manga):
            return_form = units["form"]
        elif (rows or "operator" in units.get("exact_sources", [])) and _status(
            manga
        ) in RUNNING_STATUSES | PAUSED_STATUSES:
            return_form = "hybrid"
        else:
            return_form = units["form"]
    else:
        return_form = management
    if return_form == "hybrid" or management != "automatic":
        units.update(
            form="chapters" if return_form == "chapters" else "volumes",
            hybrid=return_form == "hybrid",
            form_reason="Library management · " + return_form,
        )
    if not rows:
        for book in units["books"]:
            if book["volume"] == manga.get("open_book") and not book["owned"]:
                book.update(
                    can_assemble=False,
                    plan_text="Confirm the last chapter in an exact map",
                    plan_state="partial",
                )
        return
    definitions = resolve(rows, releases)
    groups = {b["volume"]: b for b in units["books"]}
    slots = [s for b in groups.values() for s in b["chapters"]] + units[
        "unassigned_chapters"
    ]
    assigned = set()
    numbers = set()
    for vol in groups:
        if vol not in definitions:
            groups[vol].update(
                can_assemble=False,
                chapters=[],
                chapter_range=None,
                chapter_count=0,
                missing_chapter_count=0,
                downloaded_chapter_count=0,
                plan_state="book" if groups[vol]["owned"] else "missing",
                plan_text="Incomplete chapter map",
                covered_by_chapters=False,
            )
    for vol, d in definitions.items():
        b = groups.setdefault(
            vol,
            dict(
                key="volume:" + vol,
                volume=vol,
                expected=True,
                owned=False,
                files=[],
                monitored=True,
                ignored=False,
                volume_monitor_state="automatic",
                pages=None,
                open_release_id=None,
                suspect=False,
                duplicate_release_ids=[],
                duplicate_file_count=0,
                collapsed=False,
            ),
        )
        chapters = []
        for key, items in d["groups"].items():
            files = _file_rows(items)
            assigned.update(r["id"] for r in items)
            numbers.add(key)
            slot = _new_slot(key, "chapter:" + key, True, expected=True)
            slot.update(
                releases=items,
                files=files,
                available=bool(items),
                downloaded=bool(files),
                missing=not files and not b["owned"],
                volume=vol,
                open_release_id=files[0]["id"] if files else None,
                pages=files[0]["pages"] if files else None,
            )
            chapters.append(slot)
        missing = sum(c["missing"] for c in chapters)
        ready = bool(chapters and not missing and not d["reason"] and not b["owned"])
        b.update(
            chapters=chapters,
            chapter_count=len(chapters),
            chapter_range=dict(
                first=chapters[0]["chapter"], last=chapters[-1]["chapter"]
            )
            if chapters
            else None,
            missing_chapter_count=missing,
            downloaded_chapter_count=sum(c["downloaded"] for c in chapters),
            can_assemble=ready,
            estimated=False,
            exact=not d["reason"],
            covered_by_chapters=ready,
            status="owned"
            if b["owned"]
            else "covered_by_chapters"
            if ready
            else "missing",
            plan_state="book"
            if b["owned"]
            else "assemble"
            if ready
            else "partial"
            if chapters
            else "missing",
            plan_text=d["reason"]
            or (
                "Ready to assemble"
                if ready
                else f"Waiting for chapters · {missing} missing"
            ),
        )
    loose = []
    for slot in slots:
        if slot["chapter"] in numbers or any(
            r["id"] in assigned for r in slot["releases"]
        ):
            continue
        slot.update(
            volume=None,
            latest=latest(rows, slot["chapter"])
            and not any(b["reason"] for b in definitions.values()),
        )
        loose.append(slot)
    units.update(
        books=sorted(groups.values(), key=lambda b: Decimal(b["volume"])),
        unassigned_chapters=loose,
        mode="grouped",
        extended=True,
    )
