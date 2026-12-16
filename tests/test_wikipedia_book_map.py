from tankarr.wikipedia_book_map import chapter_labels, parse_volume_lists


def volume(n, entries):
    # Wikipedia graphic novel lists use a volume/date/ISBN row and an
    # immediately following spanning cell containing the chapter list.
    return (
        f'<tr><th>{n}</th><td>2008<sup>[1]</sup></td>'
        '<td>978-1-59116-441-8</td></tr>'
        '<tr><td colspan="3"><ul>'
        + "".join(f"<li>{entry}</li>" for entry in entries)
        + "</ul></td></tr>"
        '<tr><td colspan="3"><p>Summary, not chapter numbers.</p></td></tr>'
    )


def test_numbered_chapters_and_ranges():
    assert chapter_labels('002–005. "Nosferatu Zodd (1–4)"', "Berserk") == ["2", "3", "4", "5"]
    assert chapter_labels('Bleach-108. Turn Back the Pendulum', "Bleach") == ["-108"]
    assert chapter_labels('Bleach0.8. a wonderful error', "Bleach") == ["0.8"]
    assert chapter_labels('Gaiden. "The Military Festival"', "Fullmetal Alchemist") == []
    assert chapter_labels('"The Golden Age (2–6)"', "Berserk") == []


def test_order_and_bonus_warning():
    html = "<table>" + volume(1, ["Bleach2. A", "Bleach-108. B", "Bleach0.8. C", "Bonus"]) + "</table>"
    result = parse_volume_lists(html, "Bleach")
    assert result["books"] == [{"volume": "1", "chapters": ["2", "-108", "0.8"]}]
    assert result["unresolved_count"] == 1
    assert result["unresolved"][0]["volume"] == "1"


def test_standard_and_deluxe_tables_are_not_mixed():
    html = "<table>" + volume(1, ['001. "A"']) + volume(2, ['002. "B"']) + "</table>"
    html += "<table>" + volume(1, ['003. "Deluxe"']) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert [b["chapters"] for b in result["books"]] == [["1"], ["2"]]


def test_unnumbered_first_book_and_duplicate_are_reported():
    html = "<table>" + volume(1, ['"Unnumbered"']) + volume(2, ['002. "A"']) + volume(3, ['002. "B"']) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert result["missing_volumes"] == ["1"]
    assert result["duplicates"] == ["2"]


def test_nested_list_cells_and_signed_chapters():
    html = '<table><tr><th>1</th><td>2008</td><td>978-1-59116-441-8</td></tr><tr><td colspan="3"><table><tr><td><ul><li>Bleach-108. A<sup>[2]</sup></li><li>Bleach-107. B</li></ul></td></tr></table></td></tr></table>'
    assert parse_volume_lists(html, "Bleach")["books"] == [{"volume": "1", "chapters": ["-108", "-107"]}]



def test_french_tomebd_source_with_nested_templates():
    from tankarr.wikipedia_book_map import parse_volume_wikitext

    source = """
{{TomeBD
 |volume=1
 |sortie_1={{Date rapide|5|janvier|2002}}
 |isbn_1=4-08-873213-8
 |chapitre=<div>
* Bleach1. A
* Bleach2. B
* Bleach0.8. C
</div>
 |extra={{Poème Bleach|Some text|Other text}}
}}
{{TomeBD
 |volume=2
 |chapitre=<div>
* Bleach-108. A
* Bleach-107. B<ref name="test"/>
* Bleach3. C
</div>
}}
"""
    result = parse_volume_wikitext(source, "Bleach")
    assert result["books"] == [
        {"volume": "1", "chapters": ["1", "2", "0.8"]},
        {"volume": "2", "chapters": ["-108", "-107", "3"]},
    ]
    assert not result["duplicates"]
    assert not result["missing_volumes"]


def test_volume_prefix_independent_from_provider_title():
    assert chapter_labels("Bleach-108. A", "BLEACH (Digital)") == ["-108"]


def test_uppercase_provider_title_is_normalized():
    from tankarr.wikipedia_book_map import _article_title_candidates

    assert _article_title_candidates("BLEACH")[0] == "Bleach"
    assert _article_title_candidates("FULLMETAL ALCHEMIST")[0] == "Fullmetal Alchemist"
    assert _article_title_candidates("Hunter × Hunter")[0] == "Hunter × Hunter"


def test_search_resolves_case_without_accepting_unrelated_articles(monkeypatch):
    import asyncio
    import json
    from tankarr import wikipedia_book_map as wiki

    async def fake_get(client, url, params):
        assert params["list"] == "search"
        return json.dumps({"query": {"search": [
            {"title": "Liste des épisodes de Bleach"},
            {"title": "Liste des chapitres de Bleach"},
        ]}}).encode()

    monkeypatch.setattr(wiki, "_bounded_get", fake_get)
    assert asyncio.run(wiki._resolve_article(None, "fr", "Liste des chapitres de BLEACH")) == "Liste des chapitres de Bleach"
    assert asyncio.run(wiki._resolve_article(None, "fr", "Liste des chapitres de Naruto")) == "Liste des chapitres de Naruto"


def test_automatic_lookup_uses_normalized_title(monkeypatch):
    import asyncio
    import json
    from tankarr import wikipedia_book_map as wiki

    async def fake_get(client, url, params=None):
        if params["action"] == "query":
            return b'{"query":{"search":[{"title":"Liste des chapitres de Bleach"}]}}'
        assert params["page"] == "Liste des chapitres de Bleach"
        assert params["prop"] == "wikitext|revid"
        return json.dumps({"parse": {"title": params["page"], "revid": 123,
            "wikitext": "{{TomeBD|volume=1|chapitre=\\n* Bleach1. A\\n}}".replace("\\n", "\n")}}).encode()

    monkeypatch.setattr(wiki, "_bounded_get", fake_get)
    result = asyncio.run(wiki.find_wikipedia_book_map("BLEACH", 1))
    assert result["can_import"]
    assert result["books"] == [{"volume": "1", "chapters": ["1"]}]



def test_same_printed_number_resolves_only_with_distinct_source_titles():
    from tankarr.wikipedia_book_map import parse_volume_lists, resolve_duplicate_labels

    html = "<table>" + volume(23, ["Bleach205. A", "Bleach0. Side-A the sand", "Bleach0. Side-B the rotator"]) + "</table>"
    result = parse_volume_lists(html, "Bleach")
    assert result["duplicates"] == ["0"]
    assert len(result["duplicate_entries"]) == 2
    rows = [
        {"chapter": "0.1", "title": "Side-A the sand"},
        {"chapter": "0.2", "title": "Side-B the rotator"},
    ]
    # These numeric labels are synthetic fixture values, not assumed
    # Bleach provider numbering.
    matched = resolve_duplicate_labels(result, rows)
    assert matched["duplicates"] == []
    assert matched["books"][0]["chapters"] == ["205", "0.1", "0.2"]
    assert len(matched["resolved_duplicates"]) == 2
    assert resolve_duplicate_labels(result, rows[:1])["duplicates"] == ["0"]
    assert resolve_duplicate_labels(result, rows + [{"chapter": "0.3", "title": "Side-A the sand"}])["duplicates"] == ["0"]
    assert result["books"][0]["chapters"] == ["205", "0", "0"]



def test_initial_unnumbered_chapters_across_books_are_proposed_as_prologues():
    html = "<table>" + volume(1, ['"The Black Swordsman"', '"The Brand"']) + volume(2, ['"Guardians of Desire"', '001. "First chapter"', '001.5. "A numbered extra"']) + volume(3, ['205.5. "Decimal chapter"', '"Afterword"']) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert result["books"] == [
        {"volume": "1", "chapters": ["prologue:1", "prologue:2"]},
        {"volume": "2", "chapters": ["prologue:3", "1", "1.5"]},
        {"volume": "3", "chapters": ["205.5"]},
    ]
    assert result["missing_volumes"] == []
    assert result["unresolved_count"] == 1
    assert len(result["inferred_prologues"]) == 3


def test_prologues_do_not_collide_with_normal_chapter_or_bonus():
    html = "<table>" + volume(1, ["Prologue 1. Start", "0B. Next", "1. A", "205.5. A decimal", "Bonus"]) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert result["books"][0]["chapters"] == ["prologue:1", "prologue:2", "1", "205.5"]
    assert not result["duplicates"]
    assert result["unresolved_count"] == 1


def test_no_inference_from_incomplete_prefix():
    html = "<table>" + volume(2, ["Unnumbered", "1. A"]) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert not result["inferred_prologues"]



def test_french_explicit_initial_numbering_reset():
    html = "<table>" + volume(1, ["Chapitre 1 - A", "Chapitre 2 - B"]) + volume(2, ["Chapitre 3 - C", "001 Main", "002 Next"]) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert result["books"] == [
        {"volume": "1", "chapters": ["prologue:1", "prologue:2"]},
        {"volume": "2", "chapters": ["prologue:3", "1", "2"]},
    ]
    assert not result["duplicates"]


def test_english_grouped_initial_episode_titles():
    html = "<table>" + volume(1, ['"Story (1–3)" (other text)']) + volume(2, ['"Story (4–5)"', '001. "Main"', '205.5. "Decimal"']) + "</table>"
    result = parse_volume_lists(html, "Example")
    assert result["books"] == [
        {"volume": "1", "chapters": ["prologue:1", "prologue:2", "prologue:3"]},
        {"volume": "2", "chapters": ["prologue:4", "prologue:5", "1", "205.5"]},
    ]


def test_numbered_prefix_without_restart_stays_numeric():
    html = "<table>" + volume(1, ["Chapitre 1 - A", "Chapitre 2 - B"]) + "</table>"
    assert parse_volume_lists(html, "Example")["books"][0]["chapters"] == ["1", "2"]



def test_abbreviated_chapter_prefix_keeps_decimals():
    assert chapter_labels("Ch. 1 : Title", "Naruto") == ["1"]
    assert chapter_labels("Ch. 205.5 : Extra", "Naruto") == ["205.5"]
    assert chapter_labels("Ch. -108 : Title", "Example") == ["-108"]


def test_split_article_discovery_merges_parts_without_mixing_editions(monkeypatch):
    import asyncio
    import json
    from tankarr import wikipedia_book_map as wiki

    root = "Liste des chapitres de Naruto"
    first, second = root + " (1re partie)", root + " (2e partie)"
    titles = [root, first, second, root + " (édition deluxe)", "Liste des épisodes de Naruto"]

    async def fake_get(client, url, params=None):
        if params and params["action"] == "query":
            return json.dumps({"query": {"search": [{"title": title} for title in titles]}}).encode()
        if not params:
            return b"<html></html>"
        article = params["page"]
        text = {
            root: "",
            first: "{{TomeBD|volume=1|chapitre=\n* Ch. 1 : A\n* Ch. 2 : B\n}}",
            second: "{{TomeBD|volume=2|chapitre=\n* Ch. 3 : C\n}}",
        }[article]
        prop = params["prop"].split("|")[0]
        return json.dumps({"parse": {"title": article, prop: text if prop == "wikitext" else "<html></html>"}}).encode()

    monkeypatch.setattr(wiki, "_bounded_get", fake_get)
    result = asyncio.run(wiki.find_wikipedia_book_map("NARUTO", 2))
    assert result["can_import"]
    assert result["books"] == [
        {"volume": "1", "chapters": ["1", "2"]},
        {"volume": "2", "chapters": ["3"]},
    ]
    assert not result["missing_volumes"]
    assert any("Combined Wikipedia articles" in warning for warning in result["warnings"])


def test_split_maps_with_conflicting_volume_are_not_combined():
    import pytest
    from tankarr.wikipedia_book_map import _merge_article_parts

    first = parse_volume_lists("<table>" + volume(1, ["Ch. 1 : A"]) + "</table>", "Example")
    other = parse_volume_lists("<table>" + volume(1, ["Ch. 2 : B"]) + "</table>", "Example")
    with pytest.raises(ValueError, match="Conflicting book 1"):
        _merge_article_parts([first, other])


def test_cross_page_chapter_collision_stays_unresolved():
    from tankarr.wikipedia_book_map import _merge_article_parts, resolve_duplicate_labels

    first = parse_volume_lists("<table>" + volume(1, ["Ch. 1 : A"]) + "</table>", "Example")
    second = parse_volume_lists("<table>" + volume(2, ["Ch. 1 : B"]) + "</table>", "Example")
    merged = _merge_article_parts([first, second])
    assert merged["duplicates"] == ["1"]
    assert resolve_duplicate_labels(merged, [])["duplicates"] == ["1"]
