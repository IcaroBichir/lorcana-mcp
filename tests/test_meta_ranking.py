"""rank_meta_decks: free, borrowable, in-use and missing copies, order and cost."""
from __future__ import annotations

import csv
from collections import Counter

import pytest

from lorcana_mcp import meta_ranking as mr
from lorcana_mcp.tournaments import TOURNAMENTS

from .price_helpers import flat_price_book

# 30 cards per ink pair, enough for two very different 60-card lists.
_STEEL = [f"Steel Card {i}" for i in range(30)]
_RUBY = [f"Ruby Card {i}" for i in range(30)]
_TWINS = ["Dumbo - The Flying Elephant", "Dumbo - Ninth Wonder of the Universe"]
_NAMES = [*_STEEL, *_RUBY, *_TWINS, "Olaf - Only Version"]


def _card(number: int, name: str) -> dict:
    character, _, version = name.partition(" - ")
    return {"fullName": name, "name": character, "version": version, "setCode": "14", "number": number,
            "color": "Ruby" if name in _RUBY else "Steel", "cost": 1, "type": "Action", "rarity": "Common"}


def _lines(names, qty=2):
    return [f"{qty}x {n}" for n in names]


def _entry(label, cards, inks="Amber / Steel", archetype="Songs"):
    return {"label": label, "archetype": archetype, "inks": inks, "cards": cards}


def _event(name, date, decklists):
    return {"name": name, "date": date, "decklists": decklists}


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Fake cards, sets, prices ($1 each) and events; returns helpers."""
    cards = [_card(i, n) for i, n in enumerate(_NAMES, 1)]
    events = {
        "new-cup": _event("New Cup", "2026-11-01", [
            _entry("1st — Ann", _lines(_STEEL)),
            _entry("Top 8 — Bob", _lines(_RUBY), inks="Amber / Ruby", archetype="Aggro"),
            _entry("Top 16 — Cut", _lines(_STEEL[:20])),
        ]),
        "old-cup": _event("Old Cup", "2026-08-01", [_entry("Champion — Old", _lines(_STEEL))]),
    }
    sets = {
        "13": {"name": "Older Set", "type": "expansion", "releaseDate": "2026-07-24"},
        "14": {"name": "Newest Set", "type": "expansion", "releaseDate": "2026-10-23"},
        "15": {"name": "Future Set", "type": "expansion", "releaseDate": "2027-02-12"},
        "16": {"name": "Undated Set", "type": "expansion", "releaseDate": None},
    }
    monkeypatch.setattr("lorcana_mcp.api.fetch_lorcana_json", lambda: cards)
    monkeypatch.setattr("lorcana_mcp.collection.fetch_lorcana_json", lambda: cards)
    monkeypatch.setattr("lorcana_mcp.collection.load_price_book", lambda _: flat_price_book(_NAMES, 1.0))
    monkeypatch.setattr(mr, "fetch_lorcana_sets", lambda: sets)
    monkeypatch.setattr(mr, "fetch_duels_ink", lambda: [])
    monkeypatch.setattr(mr, "build_duels_lookup", lambda _: _Duels(_NAMES))
    monkeypatch.setattr(mr, "TOURNAMENTS", events)
    monkeypatch.setattr("lorcana_mcp.tournaments.TOURNAMENTS", events)
    return World(tmp_path, events)


class _Duels(dict):
    """Stands in for DuelsLookup: the named cards are legal in Core."""

    def __init__(self, legal):
        super().__init__({"loaded": True})
        self.by_name = {mr.card_key(n): [{"legality": ["core"]}] for n in legal}


class World:
    def __init__(self, folder, events):
        self.folder, self.events = folder, events

    def collection(self, copies: dict[str, int], name="mine.csv") -> str:
        path = self.folder / name
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Product Name", "Add to Quantity"])
            writer.writerows(copies.items())
        return str(path)

    def deck(self, copies: dict[str, int], name="deck.md") -> str:
        path = self.folder / name
        body = "\n".join(f"{q}x {n}" for n, q in copies.items())
        path.write_text(f"## Import list\n```\n{body}\n```\n", encoding="utf-8")
        return str(path)


def _deck_file(copies, path="d.md"):
    return mr.DeckFile(path, Counter(copies))


# ── Free and borrowable copies ─────────────────────────────────────────────────

class TestSpareCopies:
    def test_keep_decks_add_up(self):
        pool = mr.spare_copies({"a": 5}, [_deck_file({"a": 2}), _deck_file({"a": 2})])
        assert pool.free["a"] == 1

    def test_lender_only_offers_copies_outside_their_decks(self):
        pool = mr.spare_copies({}, [], {"a": 4, "b": 2}, [_deck_file({"a": 3, "b": 4})])
        assert pool.borrowable == {"a": 1}

    def test_copies_a_keep_deck_already_borrows_are_not_offered_again(self):
        # The kept deck needs 4, the user has 1: three of the lender's are in it.
        pool = mr.spare_copies({"a": 1}, [_deck_file({"a": 4})], {"a": 4}, [])
        assert pool.borrowable == {"a": 1}
        assert pool.borrowed == {"a": 3}

    def test_copies_lent_to_the_lender_are_not_free(self):
        pool = mr.spare_copies({"a": 4}, [], {"a": 1}, [_deck_file({"a": 3})])
        assert pool.free == {"a": 2}
        assert pool.lent == {"a": 2}

    def test_without_a_lender_nothing_is_borrowable(self):
        pool = mr.spare_copies({"a": 1}, [_deck_file({"a": 4})])
        assert (pool.free, pool.borrowable, pool.borrowed) == ({}, {}, {})


# ── Comparing and ordering ─────────────────────────────────────────────────────

def _meta(cards, place="Top 8", date="2026-11-01", inks="Amber/Steel", unidentified=()):
    return mr.MetaList("Cup", date, place, "P", "Songs", inks, cards, unidentified, True, ())


def test_every_copy_lands_in_exactly_one_bucket():
    pool = mr.Pool(owned={"a": 4}, free={"a": 1}, borrowable={"a": 1}, lent={"a": 1})
    need = mr.compare_list(_meta({"A": 7}), pool).needs[0]
    assert (need.free, need.borrow, need.in_use, need.lent, need.missing) == (1, 1, 2, 1, 2)
    assert (need.tied_up, need.to_get) == (3, 5)


@pytest.mark.parametrize("place, rank", [
    ("1st", 1), ("Champion", 1), ("2nd", 2), ("Runner-up", 2), ("Finalist", 2), ("3rd", 3),
    ("Top 4", 4), ("Top 16", 16), ("Registered", mr._UNPLACED), ("Deck 1", mr._UNPLACED),
])
def test_finish_rank(place, rank):
    assert mr.finish_rank(place) == rank


def test_order_prefers_finish_over_date_then_the_newest_event():
    old_win = _ranked(_meta({"A": 60}, place="1st", date="2026-10-25"))
    new_top8 = _ranked(_meta({"A": 60}, date="2026-12-01"))
    old_top8 = _ranked(_meta({"A": 60}, date="2026-11-01"))
    assert sorted([old_top8, new_top8, old_win], key=mr._sort_key) == [old_win, new_top8, old_top8]


def _ranked(meta, free=0, unit_price=1.0):
    r = mr.compare_list(meta, mr.Pool({"a": free}, {"a": free}))
    r.prices = {n: {"unit_price": unit_price} for n in meta.cards}
    return r


def test_order_is_cards_then_cost_then_finish():
    closest = _ranked(_meta({"A": 60}), free=10, unit_price=9.0)
    cheap_first = _ranked(_meta({"A": 60}, place="1st"), free=5)
    cheap_last = _ranked(_meta({"A": 60}, place="Top 16"), free=5)
    dear = _ranked(_meta({"A": 60}, place="1st"), free=5, unit_price=2.0)
    unpriced = _ranked(_meta({"A": 60}, place="1st"), free=5, unit_price=None)
    order = sorted([unpriced, dear, cheap_last, cheap_first, closest], key=mr._sort_key)
    assert order == [closest, cheap_first, cheap_last, dear, unpriced]


def test_group_similar_needs_the_same_inks_and_most_cards():
    first, twin = _ranked(_meta({"A": 40, "B": 20})), _ranked(_meta({"A": 40, "C": 20}))
    other_inks = _ranked(_meta({"A": 40, "B": 20}, inks="Amber/Ruby"))
    different = _ranked(_meta({"A": 39, "D": 21}))
    groups = mr.group_similar([first, twin, other_inks, different])
    assert groups == [[first, twin], [other_inks], [different]]
    assert [r.similar for r in mr.pick_lists(groups)] == [1, 0, 0]


def test_max_cost_picks_an_affordable_list_and_still_counts_the_group():
    dear = _ranked(_meta({"A": 60}), free=10, unit_price=2.0)       # $100
    cheap = _ranked(_meta({"A": 60}), free=5)                       # $55
    other = _ranked(_meta({"B": 60}, inks="Amber/Ruby"), unit_price=2.0)  # $120
    assert mr.pick_lists([[dear, cheap], [other]], max_cost=60) == [cheap]
    assert cheap.similar == 1


def test_order_holds_when_max_cost_swaps_in_a_farther_list():
    dear, far = _ranked(_meta({"A": 60}), free=30, unit_price=9.0), _ranked(_meta({"A": 60}), free=5)
    middle = mr.compare_list(_meta({"B": 60}, inks="Amber/Ruby"), mr.Pool({"b": 10}, {"b": 10}))
    middle.prices = {"B": {"unit_price": 1.0}}
    assert mr.pick_lists([[dear, far], [middle]], max_cost=60) == [middle, far]


# ── Reading the lists ──────────────────────────────────────────────────────────

class TestMetaLists:
    def test_default_events_are_those_since_the_newest_set(self, world):
        assert mr.find_events("") == ["new-cup"]
        assert mr.find_events("old") == ["old-cup"]

    def test_incomplete_lists_are_counted_not_ranked(self, world):
        lists, skipped = mr.load_meta_lists(["new-cup"])
        assert [m.player for m in lists] == ["Ann", "Bob"]
        assert [(m.player, m.total) for m in skipped] == [("Cut", 40)]

    def test_ink_filter(self, world):
        lists, skipped = mr.load_meta_lists(["new-cup"], mr.parse_inks("ruby/Amber"))
        assert [m.player for m in lists] == ["Bob"]
        assert skipped == []

    def test_bare_name_is_used_only_when_one_card_has_it(self, world):
        world.events["new-cup"]["decklists"] = [
            _entry("1st — Ann", [*_lines(_STEEL[:28]), "2x Dumbo", "2x Olaf"])]
        meta = mr.load_meta_lists(["new-cup"])[0][0]
        assert meta.unidentified == ((2, "Dumbo"),)
        assert meta.cards["Olaf - Only Version"] == 2
        assert meta.total == 60

    def test_titles_repeat_neither_inks_nor_the_card_count_note(self, world):
        world.events["new-cup"]["decklists"] = [
            _entry("Top 8 — Ann (⚠ transcribes to 62)", _lines(_STEEL), archetype="Amber/Steel")]
        assert mr.load_meta_lists(["new-cup"])[0][0].title == "Amber/Steel — Ann"

    def test_every_bundled_list_has_a_place_and_player(self):
        for event in TOURNAMENTS.values():
            for entry in event["decklists"]:
                place, sep, player = entry["label"].partition(" — ")
                assert place and sep and player


# ── The tool ───────────────────────────────────────────────────────────────────

class TestTool:
    def test_ranks_prices_and_lists_what_to_buy(self, world):
        mine = world.collection({n: 2 for n in _STEEL[:25]})
        result = mr.rank_meta_decks(mine)
        row = next(l for l in result.splitlines() if l.startswith("| 1 |"))
        assert "Ann" in row and "**50/60** | 0 | 10 | $10.00 | yes | 0 |" in row
        assert "not how good it is" in result
        assert "since Newest Set came out" in result and "Skipped 1 incomplete list(s): Cut (Top 16, New Cup, 40 cards)." in result
        assert f"- 2x {_STEEL[25]} ($2.00: 2 × $1.00, Winterspell #26, Normal)" in result
        assert result.index("Ann") < result.index("Bob")

    def test_keep_decks_and_lender(self, world):
        mine = world.collection({_STEEL[0]: 2, _STEEL[1]: 2})
        theirs = world.collection({_STEEL[2]: 2, _STEEL[3]: 2}, "theirs.csv")
        result = mr.rank_meta_decks(
            mine, keep_deck_paths=[world.deck({_STEEL[0]: 2}, "kept.md")],
            lender_csv=theirs, lender_deck_paths=[world.deck({_STEEL[2]: 1}, "lent.md")])
        assert "**5/60** (2 yours + 3 borrowed) | 2 | 53 | $55.00" in result
        assert f"- 1x {_STEEL[2]}\n- 2x {_STEEL[3]}" in result
        assert "2 you own are in your other decks" in result
        assert "Using the 2 copies in your other decks would save $2.00" in result
        assert "set aside" not in result.lower()
        assert "kept.md" in result and "lent.md" in result
        assert "Check this first" not in result

    def test_copies_lent_to_the_lender_are_not_called_the_users_decks(self, world):
        mine = world.collection({_STEEL[0]: 2})
        theirs = world.collection({_STEEL[1]: 2}, "theirs.csv")
        result = mr.rank_meta_decks(mine, lender_csv=theirs, lender_deck_paths=[world.deck({_STEEL[0]: 2})])
        assert "your other decks" not in result
        assert "2 you own are set aside for the lender's decks" in result
        assert "Using the 2 copies set aside for the lender's decks would save $2.00" in result
        assert "0 of the lender's for your decks, 2 of yours for the lender's" in result

    def test_warns_when_both_sides_list_the_same_deck(self, world):
        deck = {n: 2 for n in _STEEL}
        result = mr.rank_meta_decks(
            world.collection(deck), keep_deck_paths=[world.deck(deck, "a.md")],
            lender_csv=world.collection(deck, "theirs.csv"), lender_deck_paths=[world.deck(deck, "b.md")])
        assert "Check this first:** a.md and b.md share 60 cards" in result

    def test_warns_about_two_versions_of_a_deck_on_one_side(self, world):
        decks = [world.deck({n: 2 for n in _STEEL[:k]}, f"v{k}.md") for k in (30, 25)]
        result = mr.rank_meta_decks(world.collection({_STEEL[0]: 1}), keep_deck_paths=decks)
        assert "v30.md and v25.md share 50 cards" in result

    def test_says_when_no_decks_were_given(self, world):
        mine, theirs = world.collection({_STEEL[0]: 1}), world.collection({_STEEL[1]: 1}, "theirs.csv")
        no_keep, no_lender = "No decks to keep were given", "No lender decks were given"
        alone = mr.rank_meta_decks(mine)
        assert no_keep in alone and no_lender not in alone
        assert no_lender in mr.rank_meta_decks(mine, lender_csv=theirs)
        deck = world.deck({_STEEL[0]: 1})
        both = mr.rank_meta_decks(mine, keep_deck_paths=[deck], lender_csv=theirs, lender_deck_paths=[deck])
        assert no_keep not in both and no_lender not in both

    def test_a_file_given_twice_counts_once(self, world):
        path = world.deck({_STEEL[0]: 1})
        (world.folder / "sub").mkdir()
        assert len(mr.load_deck_files([path, path, str(world.folder / "sub" / ".." / "deck.md")])) == 1

    def test_unknown_cards_in_a_kept_deck_are_named(self, world):
        deck = world.deck({_STEEL[0]: 1, "Dumbo": 3})
        result = mr.rank_meta_decks(world.collection({_STEEL[0]: 1}), keep_deck_paths=[deck])
        assert "Unknown cards in deck.md, so not set aside: 3x Dumbo." in result

    def test_unidentified_cards_are_reported_and_never_priced(self, world):
        world.events["new-cup"]["decklists"] = [_entry("1st — Ann", [*_lines(_STEEL[:28]), "4x Dumbo"])]
        result = mr.rank_meta_decks(world.collection({n: 2 for n in _STEEL}))
        assert "**56/60** | 0 | 4 | $0.00 + 4 unpriced | not confirmed" in result
        assert "#1 has unidentified cards, counted as missing and not priced: 4x Dumbo." in result
        assert "Nothing to buy" not in result

    def test_illegal_cards_are_named(self, world, monkeypatch):
        lookup = _Duels(_NAMES)
        lookup.by_name[mr.card_key(_STEEL[4])] = [{"legality": ["infinity"]}]
        monkeypatch.setattr(mr, "build_duels_lookup", lambda _: lookup)
        result = mr.rank_meta_decks(world.collection({_STEEL[0]: 1}), ink_colors="Steel")
        assert f"#1 has cards that aren't Core-legal today: {_STEEL[4]}." in result

    def test_no_legality_data_is_not_called_legal(self, world, monkeypatch):
        def down():
            raise OSError("down")
        monkeypatch.setattr(mr, "fetch_duels_ink", down)
        assert "| not confirmed |" in mr.rank_meta_decks(world.collection({_STEEL[0]: 1}))

    def test_closest_list_comes_first_whatever_the_published_order(self, world):
        result = mr.rank_meta_decks(world.collection({n: 2 for n in _RUBY}))
        assert result.index("Bob") < result.index("Ann")

    def test_the_closest_of_a_similar_group_stands_for_it(self, world):
        swapped = [*_lines(_STEEL[:25]), *_lines(_RUBY[:5])]
        world.events["new-cup"]["decklists"] = [_entry("1st — Ann", _lines(_STEEL)), _entry("Top 8 — Cy", swapped)]
        result = mr.rank_meta_decks(world.collection({n: 2 for n in [*_STEEL[:25], *_RUBY[:5]]}))
        assert "Cy" in result and "Ann" not in result and "| $0.00 | yes | 1 |" in result

    def test_a_61_card_list_needs_all_61(self, world):
        world.events["new-cup"]["decklists"] = [_entry("1st — Ann", ["3x " + _STEEL[0], *_lines(_STEEL[1:])])]
        result = mr.rank_meta_decks(world.collection({n: 2 for n in _STEEL}))
        assert "**60/61** | 0 | 1 | $1.00" in result
        assert "#1 has 61 cards as published." in result

    def test_61_card_list_ranks_after_a_60_card_one_with_the_same_usable_count(self):
        long, exact = _ranked(_meta({"A": 61}, place="1st"), free=10), _ranked(_meta({"A": 60}), free=10)
        assert (long.short, exact.short) == (51, 50)

    def test_max_cost_and_limit(self, world):
        mine = world.collection({n: 2 for n in _STEEL[:25]})
        within = mr.rank_meta_decks(mine, max_cost=10)
        assert "Bob" not in within and "Only lists that cost $10.00 or less to finish" in within
        assert "The cheapest is Amber/Steel Songs — Ann, at $10.00" in mr.rank_meta_decks(mine, max_cost=9)
        limited = mr.rank_meta_decks(mine, limit=1)
        assert "Bob" not in limited and "1 more deck(s) not shown" in limited

    def test_prices_unavailable(self, world, monkeypatch):
        def down(_):
            raise OSError("down")
        monkeypatch.setattr("lorcana_mcp.collection.load_price_book", down)
        result = mr.rank_meta_decks(world.collection({n: 2 for n in _STEEL[:29]}))
        assert "$0.00 + 2 unpriced" in result and "Could not fetch live TCGplayer prices" in result

    def test_bad_input_is_explained(self, world):
        mine = world.collection({_STEEL[0]: 1})
        empty = world.folder / "notes.md"
        empty.write_text("no deck here", encoding="utf-8")
        cases = [
            (dict(collection_csv=" "), "collection_csv is empty"),
            (dict(collection_csv="/nope.csv"), "Can't read the collection file"),
            (dict(collection_csv=world.collection({}, "empty.csv")), "No owned cards found"),
            (dict(collection_csv=mine, event="atlantis"), 'No tournament matches "atlantis"'),
            (dict(collection_csv=mine, ink_colors="Purple"), "ink_colors takes"),
            (dict(collection_csv=mine, ink_colors="Emerald"), "No complete list to compare"),
            (dict(collection_csv=mine, keep_deck_paths=["/nope.md"]), "Can't read the deck file"),
            (dict(collection_csv=mine, keep_deck_paths=[str(empty)]), "No deck list found"),
            (dict(collection_csv=mine, max_cost=float("nan")), "max_cost must be"),
            (dict(collection_csv=mine, lender_deck_paths=["/x.md"]), "needs lender_csv"),
        ]
        for kwargs, message in cases:
            result = mr.rank_meta_decks(**kwargs)
            assert result.startswith("Error: ") and message in result
