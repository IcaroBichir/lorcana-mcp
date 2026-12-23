"""compare_collections: what changed between two exports, and what it means."""
from __future__ import annotations

import asyncio
import csv

import pytest

from lorcana_mcp import collection_diff as cd
from lorcana_mcp.server import mcp

from .price_helpers import flat_price_book, price_table, product

_COLUMNS = ["Product ID", "Set Name", "Product Name", "Number", "Rarity", "Condition", "Printing",
            "TCG Market Price", "Add to Quantity", "Ink Cost", "Card Type"]
_CARDS = [
    {"fullName": name, "name": name.split(" - ")[0], "setCode": "11", "number": number}
    for number, name in enumerate(
        ["Elsa - Snow Queen", "Elsa - Queen Regent", "Olaf - Friendly Snowman",
         "Héctor Rivera - Gone", "Anna - Ice Breaker"], 1)
]


@pytest.fixture(autouse=True)
def _card_data(monkeypatch):
    monkeypatch.setattr("lorcana_mcp.api.fetch_lorcana_json", lambda: _CARDS)
    monkeypatch.setattr("lorcana_mcp.collection.fetch_lorcana_json", lambda: _CARDS)
    book = flat_price_book([c["fullName"] for c in _CARDS], 2.0)
    monkeypatch.setattr("lorcana_mcp.collection.load_price_book", lambda cards: book)


def _row(name, qty, pid="1", finish="Normal", price="1.00", condition="Near Mint",
         set_name="Winterspell", number="1/204", card_type="Character"):
    return {"Product ID": pid, "Set Name": set_name, "Product Name": name, "Number": number,
            "Rarity": "Common", "Condition": condition, "Printing": finish,
            "TCG Market Price": price, "Add to Quantity": str(qty), "Ink Cost": "1",
            "Card Type": card_type}


def _export(tmp_path, name, rows, columns=_COLUMNS):
    path = tmp_path / name
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return str(path)


def _compare(tmp_path, old, new, **kwargs):
    return cd.compare_collections(_export(tmp_path, "old.csv", old),
                                  _export(tmp_path, "new.csv", new), **kwargs)


def _by_name(result):
    return {c.name: c for c in result["changes"]}


def test_every_kind_of_change_and_the_totals(tmp_path):
    old = [_row("Elsa - Snow Queen", 1, "1"), _row("Elsa - Queen Regent", 3, "2"),
           _row("Olaf - Friendly Snowman", 2, "3"), _row("Anna - Ice Breaker", 4, "4")]
    new = [_row("Elsa - Snow Queen", 2, "1"), _row("Elsa - Queen Regent", 1, "2"),
           _row("Héctor Rivera - Gone", 2, "5"), _row("Anna - Ice Breaker", 4, "4")]
    result = _compare(tmp_path, old, new)
    changes = _by_name(result)
    assert {n: (c.kind, c.old, c.new) for n, c in changes.items()} == {
        "Elsa - Snow Queen": ("more", 1, 2),
        "Elsa - Queen Regent": ("fewer", 3, 1),
        "Olaf - Friendly Snowman": ("gone", 2, 0),
        "Héctor Rivera - Gone": ("added", 0, 2),
    }
    assert (result["old_copies"], result["new_copies_total"]) == (10, 9)
    text = cd.format_comparison(result)
    assert "**Copies:** 10 → 9 (-1)" in text
    assert "## More copies — 1 card, +1 copy" in text
    assert "- Olaf - Friendly Snowman: had 2 (−2 Winterspell #1, Normal)" in text


def test_a_foil_swap_is_a_swap_not_a_new_card(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 2)],
                      [_row("Elsa - Snow Queen", 1),
                       _row("Elsa - Snow Queen", 1, finish="Cold Foil", price="5.00")])
    (change,) = result["changes"]
    assert change.kind == "swapped"
    assert sorted((h.finish, d) for h, d in change.deltas) == [("Cold Foil", 1), ("Normal", -1)]
    assert result["gains"] == []
    assert ("- Elsa - Snow Queen: 1 × Winterspell #1, Normal → Winterspell #1, Cold Foil"
            in cd.format_comparison(result))


def test_a_change_of_condition_shows_both_printings(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1)],
                      [_row("Elsa - Snow Queen", 1, condition="Lightly Played")])
    assert "→ Winterspell #1, Normal, Lightly Played" in cd.format_comparison(result)


def test_rows_of_one_printing_add_up_and_order_or_spelling_do_not_matter(tmp_path):
    result = _compare(tmp_path,
                      [_row("Héctor Rivera - Gone", 3), _row("Elsa - Snow Queen", 1, "2")],
                      [_row("Elsa - Snow Queen", 1, "2"), _row("Hector Rivera - Gone", 1),
                       _row("Hector Rivera - Gone (Store Championship)", 2),
                       _row("Olaf - Friendly Snowman", 0, "3")])
    assert result["changes"] == []
    assert "No card or printing changed." in cd.format_comparison(result)


def test_new_copies_are_listed_by_the_value_of_their_exact_printing(tmp_path):
    result = _compare(tmp_path, [_row("Anna - Ice Breaker", 1, "9")],
                      [_row("Anna - Ice Breaker", 1, "9"), _row("Elsa - Snow Queen", 2, "1"),
                       _row("Elsa - Queen Regent", 1, "2", price="30.00", finish="Holofoil")])
    text = cd.format_comparison(result)
    assert [g.name for g in result["gains"]] == ["Elsa - Queen Regent", "Elsa - Snow Queen"]
    assert "- 1 × Elsa - Queen Regent: $30.00 each — Winterspell #1, Holofoil" in text
    assert "All new copies together: $32.00." in text


def test_a_printing_without_a_saved_price_gets_todays_price(tmp_path, monkeypatch):
    table = price_table({7: product("Elsa - Snow Queen", {"Normal": 1.0, "Cold Foil": 9.0})})
    monkeypatch.setattr(cd, "fetch_price_table", lambda: table)
    result = _compare(tmp_path, [_row("Anna - Ice Breaker", 1, "9")],
                      [_row("Elsa - Snow Queen", 1, "7", finish="Cold Foil", price="")])
    assert "$9.00 each (today's price)" in cd.format_comparison(result)


def test_no_price_anywhere_is_said(tmp_path, monkeypatch):
    def fail():
        raise OSError("offline")
    monkeypatch.setattr(cd, "fetch_price_table", fail)
    result = _compare(tmp_path, [_row("Anna - Ice Breaker", 1, "9")],
                      [_row("Elsa - Snow Queen", 1, price="")])
    text = cd.format_comparison(result)
    assert "not counting 1 without a price" in text
    assert "Could not fetch TCGplayer prices" in text


def test_deck_shows_filled_lost_and_still_missing(tmp_path):
    deck = tmp_path / "frozen.md"
    deck.write_text("## Import\n```\n4x Elsa - Snow Queen\n2x Olaf - Friendly Snowman\n"
                    "1x Anna - Ice Breaker\n```\n")
    result = _compare(tmp_path,
                      [_row("Elsa - Snow Queen", 1, "1"), _row("Anna - Ice Breaker", 1, "4")],
                      [_row("Elsa - Snow Queen", 3, "1"), _row("Olaf - Friendly Snowman", 2, "3")],
                      deck_paths=[str(deck)])
    (progress,) = result["decks"]
    assert (progress["needed"], progress["had"], progress["have"]) == (7, 2, 5)
    assert progress["filled"] == [("Elsa - Snow Queen", 2), ("Olaf - Friendly Snowman", 2)]
    assert progress["lost"] == [("Anna - Ice Breaker", 1)]
    text = cd.format_comparison(result)
    assert "Elsa - Snow Queen (3 of 4 owned) — $2.00: 1 × $2.00, Winterspell #1, Normal" in text
    assert "- Cost to finish: $4.00" in text


def test_a_missing_deck_file_does_not_stop_the_rest(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1)], [_row("Elsa - Snow Queen", 2)],
                      deck_paths=[str(tmp_path / "nope.md")])
    text = cd.format_comparison(result)
    assert "Could not read the deck file" in text
    assert "## More copies" in text


@pytest.mark.parametrize("as_file", [False, True])
def test_watchlist_from_text_or_file(tmp_path, as_file):
    wanted = "Elsa\nAnna - Ice Breaker\nOlaf - Friendly Snowman\nElsa - Snow Qeen"
    if as_file:
        (tmp_path / "wanted.txt").write_text(wanted)
        wanted = str(tmp_path / "wanted.txt")
    result = _compare(tmp_path, [_row("Anna - Ice Breaker", 1, "4")],
                      [_row("Anna - Ice Breaker", 1, "4"), _row("Elsa - Snow Queen", 2, "1"),
                       _row("Elsa - Queen Regent", 1, "2")], watchlist=wanted)
    text = cd.format_comparison(result)
    assert "- Elsa - Snow Queen: found, 2 new (now 2)" in text
    assert "- Elsa - Queen Regent: found, 1 new (now 1)" in text
    assert "- Anna - Ice Breaker: no new copies (you have 1)" in text
    assert "- Olaf - Friendly Snowman: not found, you don't own it" in text
    assert "- Elsa - Snow Qeen: no card by that name" in text


def test_warns_when_the_files_look_like_different_collections(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 4)],
                      [_row("Olaf - Friendly Snowman", 4, "3")])
    assert "Are these two exports of the same collection" in cd.format_comparison(result)


def test_warns_when_a_file_is_not_enriched_and_keeps_quest_rows_in_both(tmp_path):
    quest = _row("Elsa - Snow Queen", 1, set_name="Illumineer's Quest: Deep Trouble",
                 card_type="Character")
    raw = _export(tmp_path, "raw.csv", [quest], columns=_COLUMNS[:-2])
    result = cd.compare_collections(raw, _export(tmp_path, "new.csv", [quest]))
    assert result["changes"] == []
    assert "raw.csv isn't enriched" in cd.format_comparison(result)


def test_quest_only_cards_are_not_counted(tmp_path):
    quest_only = _row("Olaf - Friendly Snowman", 1, "8", card_type="",
                      set_name="Illumineer's Quest: Deep Trouble")
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1)],
                      [_row("Elsa - Snow Queen", 1), quest_only])
    assert result["changes"] == []


def _call(**arguments):
    reply = asyncio.run(mcp.call_tool("compare_collections", arguments))
    reply = reply[0] if isinstance(reply, tuple) else reply
    return reply[0].text


def test_tool_gives_a_message_for_bad_input_and_writes_nothing(tmp_path):
    good = _export(tmp_path, "good.csv", [_row("Elsa - Snow Queen", 1)])
    other = _export(tmp_path, "other.csv", [], columns=["Set Number", "Card Number"])
    empty = _export(tmp_path, "empty.csv", [])
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert _call(old_csv=str(tmp_path / "no.csv"), new_csv=good).startswith("Error: File not found")
    assert "isn't a TCGPlayer collection export" in _call(old_csv=good, new_csv=other)
    assert "No owned cards" in _call(old_csv=good, new_csv=empty)
    assert "Watchlist file not found" in _call(old_csv=good, new_csv=good,
                                               watchlist=str(tmp_path / "w.txt"))
    assert "No card or printing changed." in _call(old_csv=good, new_csv=good)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_a_raw_export_keeps_quest_reprints_in_deck_counts(tmp_path):
    reprint = _row("Elsa - Snow Queen", 1, set_name="Illumineer's Quest: Deep Trouble")
    deck = tmp_path / "deck.txt"
    deck.write_text("1x Elsa - Snow Queen\n")
    enriched = _export(tmp_path, "old.csv", [reprint])
    raw = _export(tmp_path, "new.csv", [reprint], columns=_COLUMNS[:-2])
    for old, new in ((enriched, raw), (raw, enriched)):
        (progress,) = cd.compare_collections(old, new, deck_paths=[str(deck)])["decks"]
        assert (progress["had"], progress["have"]) == (1, 1)
        assert (progress["filled"], progress["lost"], progress["missing"]) == ([], [], [])


def test_watchlist_character_with_several_versions_and_none_owned(tmp_path):
    rows = [_row("Anna - Ice Breaker", 1, "4")]
    text = cd.format_comparison(_compare(tmp_path, rows, rows, watchlist="Elsa"))
    assert "- Elsa: not found, you don't own it" in text


def test_a_quantity_with_a_thousands_comma_is_read(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", "1,000")],
                      [_row("Elsa - Snow Queen", "1,001")])
    assert (result["old_copies"], result["new_copies_total"]) == (1000, 1001)


@pytest.mark.parametrize("bad", ["two", "nan", "-3", "inf", "1e400", "1,5", "2.5"])
def test_an_unreadable_quantity_is_named_in_a_warning(tmp_path, bad):
    deck = tmp_path / "deck.txt"
    deck.write_text("2x Olaf - Friendly Snowman\n")
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 4), _row("Olaf - Friendly Snowman", 1, "3")],
                      [_row("Elsa - Snow Queen", bad), _row("Olaf - Friendly Snowman", 1, "3")],
                      deck_paths=[str(deck)])
    text = cd.format_comparison(result)
    assert f"new.csv line 2, Elsa - Snow Queen: '{bad}'" in text
    assert "counted as 0" in text


def test_a_blank_quantity_is_zero_without_a_warning(tmp_path):
    rows = [_row("Elsa - Snow Queen", 1), _row("Olaf - Friendly Snowman", "", "3")]
    assert _compare(tmp_path, rows, rows)["bad_quantities"] == []


def test_the_same_card_in_another_product_is_a_swap(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1, "1")],
                      [_row("Elsa - Snow Queen", 1, "99", set_name="Fabled", number="216/204")])
    (change,) = result["changes"]
    assert change.kind == "swapped"
    assert sorted((h.set_name, d) for h, d in change.deltas) == [("Fabled", 1), ("Winterspell", -1)]


def test_more_copies_are_priced_from_the_newer_file(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1, price="1.00")],
                      [_row("Elsa - Snow Queen", 2, price="5.00")])
    assert [(g.qty, g.price) for g in result["gains"]] == [(1, 5.0)]


def test_each_deck_gets_its_own_missing_cards_and_unrecognized_lines(tmp_path):
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text("2x Elsa - Queen Regent\n3x Not A Card\n")
    second.write_text("1x Olaf - Friendly Snowman\n")
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1)], [_row("Elsa - Snow Queen", 1)],
                      deck_paths=[str(first), str(second)])
    assert [[e["name"] for e in d["missing"]] for d in result["decks"]] == [
        ["Elsa - Queen Regent"], ["Olaf - Friendly Snowman"]]
    assert "- Lines not recognized: 3 × Not A Card" in cd.format_comparison(result)


def test_a_file_with_a_byte_order_mark_is_read(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text("Product Name,Add to Quantity\nElsa - Snow Queen,2\n", encoding="utf-8-sig")
    result = cd.compare_collections(str(path), str(path))
    assert result["new_copies_total"] == 2


def test_a_promo_note_is_not_part_of_the_card_name(tmp_path):
    result = _compare(tmp_path, [_row("Anna - Ice Breaker", 1, "4")],
                      [_row("Anna - Ice Breaker", 1, "4"),
                       _row("Elsa - Snow Queen (Store Championship)", 1, "7")])
    assert [c.name for c in result["changes"]] == ["Elsa - Snow Queen"]


def test_a_long_list_is_cut_and_says_how_many_are_left(tmp_path):
    new = [_row(f"Card {i}", 1, str(i)) for i in range(cd._MAX_LINES + 3)]
    text = cd.format_comparison(_compare(tmp_path, [_row("Anna - Ice Breaker", 1, "999")], new))
    added = text.split("## New cards")[1].split("## ")[0]
    assert added.count("\n- ") == cd._MAX_LINES + 1
    assert "…and 3 more" in added
    assert cd._MAX_LINES == 40


def test_swaps_and_condition_changes_are_not_new_cards(tmp_path):
    old = [_row("Elsa - Snow Queen", 1, "1"), _row("Olaf - Friendly Snowman", 1, "3")]
    new = [_row("Elsa - Snow Queen", 1, "1", condition="Lightly Played"),
           _row("Olaf - Friendly Snowman", 1, "33", finish="Holofoil", price="40.00")]
    result = _compare(tmp_path, old, new)
    text = cd.format_comparison(result)
    assert result["gains"] == []
    assert "Most valuable new copies" not in text and "All new copies" not in text
    assert "## Printings swapped — 2 cards" in text
    assert "- Olaf - Friendly Snowman: 1 × Winterspell #1, Normal → Winterspell #1, Holofoil" in text


def test_only_the_extra_copies_of_a_swap_count_as_new(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 1)],
                      [_row("Elsa - Snow Queen", 1, finish="Cold Foil", price="1.00"),
                       _row("Elsa - Snow Queen", 1, "2", finish="Holofoil", price="50.00")])
    assert [(g.holding.finish, g.qty) for g in result["gains"]] == [("Holofoil", 1)]
    assert "## Printings swapped — 1 card" in cd.format_comparison(result)


def test_files_in_the_wrong_order_are_warned_about_first(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 10)], [_row("Elsa - Snow Queen", 9)])
    text = cd.format_comparison(result)
    assert text.startswith("⚠️ Nothing is new and 1 copy is gone.")
    assert "check the order" in text


def test_the_different_collections_warning_comes_first(tmp_path):
    result = _compare(tmp_path, [_row("Elsa - Snow Queen", 4)],
                      [_row("Olaf - Friendly Snowman", 4, "3")])
    assert cd.format_comparison(result).startswith("⚠️ Only 0% of the older file's copies")


def test_every_list_stops_at_40(tmp_path):
    many = range(45)
    deck = tmp_path / "deck.txt"
    deck.write_text("".join(f"1x Unknown {i}\n" for i in many))
    old = [_row(f"Card {i}", 1, str(i)) for i in many]
    new = [_row(f"Card {i}", 1, str(i), finish="Cold Foil") for i in many]
    text = cd.format_comparison(_compare(
        tmp_path, old, new, deck_paths=[str(deck)],
        watchlist="\n".join(f"Wanted {i}" for i in many)))
    swaps = text.split("## Printings swapped")[1]
    assert swaps.count("\n- ") == 41 and "- …and 5 more" in swaps
    watched = text.split("## Watchlist")[1].split("## ")[0]
    assert watched.count("\n- ") == 41 and "- …and 5 more" in watched
    assert "1 × Unknown 39, and 5 more" in text and "Unknown 40" not in text


def test_a_watchlist_too_long_to_be_a_file_name_is_read_as_names(monkeypatch):
    def too_long(path):
        raise OSError(36, "File name too long")
    monkeypatch.setattr("pathlib.Path.is_file", too_long)
    assert cd.read_watchlist("Elsa - Snow Queen") == ["Elsa - Snow Queen"]


@pytest.mark.parametrize("bad", ["nan", "inf", "-2"])
def test_an_impossible_saved_price_is_treated_as_missing(tmp_path, monkeypatch, bad):
    def fail():
        raise OSError("offline")
    monkeypatch.setattr(cd, "fetch_price_table", fail)
    monkeypatch.setattr("lorcana_mcp.collection.load_price_book", lambda cards: fail())
    deck = tmp_path / "deck.txt"
    deck.write_text("2x Elsa - Snow Queen\n")
    result = _compare(tmp_path, [_row("Anna - Ice Breaker", 1, "4")],
                      [_row("Elsa - Snow Queen", 1, price=bad)], deck_paths=[str(deck)])
    assert [g.price for g in result["gains"]] == [None]
    assert [e["unit_price"] for e in result["decks"][0]["missing"]] == [None]


def test_a_deck_with_no_recognized_line_only_lists_those_lines(tmp_path):
    deck = tmp_path / "deck.txt"
    deck.write_text("4x Not A Card\n")
    text = cd.format_comparison(_compare(tmp_path, [_row("Elsa - Snow Queen", 1)],
                                         [_row("Elsa - Snow Queen", 1)], deck_paths=[str(deck)]))
    section = text.split("### deck.txt")[1]
    assert "- Lines not recognized: 4 × Not A Card" in section
    assert "0 of 0" not in section and "Nothing missing" not in section


@pytest.mark.parametrize("written, names", [
    ("Elsa, Anna", ["Elsa", "Anna"]),
    ("1. Elsa\n2) Anna - Ice Breaker", ["Elsa", "Anna - Ice Breaker"]),
    ("Elsa, Anna - Ice Breaker, Elza", ["Elsa", "Anna - Ice Breaker", "Elza"]),
    ("Malicious, Mean, and Scary, Elsa", ["Malicious, Mean, and Scary", "Elsa"]),
    ("Nobody, Nothing", ["Nobody, Nothing"]),
])
def test_watchlist_accepts_commas_and_numbering(monkeypatch, written, names):
    cards = _CARDS + [{"fullName": "Malicious, Mean, and Scary", "name": "Malicious, Mean, and Scary",
                       "setCode": "11", "number": 9}]
    monkeypatch.setattr("lorcana_mcp.api.fetch_lorcana_json", lambda: cards)
    assert cd.read_watchlist(written) == names
