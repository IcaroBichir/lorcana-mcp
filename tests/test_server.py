"""Tests for server.py — tool registration and format filtering (no network)."""
from __future__ import annotations

import csv
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from lorcana_mcp.names import name_key
from lorcana_mcp.pricing import PriceBook, PricesUnavailable

from .price_helpers import flat_price_book, price_table, product

_POOL_NAMES = json.loads(
    (Path(__file__).parent / "fixtures" / "coconut_pool_names.json").read_text(encoding="utf-8")
)

# ── tool registration ──────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _no_card_data_for_prices(monkeypatch):
    """Tests here patch load_price_book, so the cards passed to it don't matter."""
    monkeypatch.setattr("lorcana_mcp.collection.fetch_lorcana_json", lambda: [])


def test_all_tools_registered():
    from lorcana_mcp.server import mcp
    names = {t.name for t in mcp._tool_manager.list_tools()}
    assert names == {
        "enrich_csv", "lookup_card", "resolve_card", "list_printings", "search_cards",
        "find_song_synergies", "filter_collection", "audit_csv", "analyze_deck",
        "what_am_i_missing", "build_deck", "build_sealed_deck", "get_meta",
        "analyze_game_log", "compare_collections", "rank_meta_decks", "record_game", "summarize_history", "draw_odds",
    }


# ── lookup_card format="coconut" ───────────────────────────────────────────────

_COCONUT = [{
    "name": "Robin Hood", "subtitle": "\"Sneaky Sleuth\"", "color": "Emerald", "number": 14,
    "associatedCardName": "Robin Hood - Sneaky Sleuth",
    "abilities": [
        {"effect": "You can have up to 4 copies of Robin Hood - Sneaky Sleuth in your deck."},
        {"effect": "Whenever you play a character named Robin Hood, deal 1 damage."},
    ],
    "images": {"full": "https://example.invalid/robin.jpg"},
}]


def test_lookup_card_coconut_format():
    from lorcana_mcp import server
    with patch.object(server, "fetch_format_coconut_cards", return_value=_COCONUT):
        out = server.lookup_card("robin hood", format="coconut")
    assert "**Robin Hood - Sneaky Sleuth** (Format Coconut card)" in out
    assert "Whenever you play a character named Robin Hood" in out
    assert "up to 4 copies of Robin Hood" not in out  # deck-rule line folded into "Associated character"
    assert "Associated character (up to 4 copies allowed): Robin Hood - Sneaky Sleuth" in out


def test_lookup_card_notes_coconut_name_twin():
    from lorcana_mcp import server
    printed = {"fullName": "Robin Hood - Sneaky Sleuth", "name": "Robin Hood", "version": "Sneaky Sleuth",
               "setCode": "5", "number": 1, "cost": 3, "color": "Emerald", "type": "Character",
               "rarity": "Rare", "abilities": []}
    with patch.object(server, "fetch_format_coconut_cards", return_value=_COCONUT), \
         patch("lorcana_mcp.api.fetch_lorcana_json", return_value=[printed]), \
         patch.object(server, "_duels_lookup_card", return_value=None):
        out = server.lookup_card("Robin Hood - Sneaky Sleuth")
    assert "Format Coconut also has a card named **Robin Hood - Sneaky Sleuth**" in out


def test_lookup_card_rejects_unknown_format():
    from lorcana_mcp.server import lookup_card
    assert "format must be" in lookup_card("x", format="core")


# ── get_meta (no network needed — pure static snapshot) ────────────────────────

def test_get_meta_no_args_returns_full_snapshot():
    from lorcana_mcp.server import get_meta
    out = get_meta()
    assert "Emerald/Steel" in out
    assert "not live data" in out


def test_get_meta_filters_by_ink_colors():
    from lorcana_mcp.server import get_meta
    out = get_meta(ink_colors="Amber,Sapphire")
    # Only the tier table is filtered; the recent-results section lists every pair.
    assert "| Amber/Sapphire |" in out
    assert "| Amethyst/Steel |" not in out


# ── list_printings (network fetches all stubbed) ──────────────────────────────

def _lp_card(full_name, name, set_code, number, rarity, cost, s=None, w=None, lore=None, tcg=None):
    d = {"fullName": full_name, "name": name, "setCode": set_code, "number": number,
         "rarity": rarity, "cost": cost, "abilities": []}
    for k, v in (("strength", s), ("willpower", w), ("lore", lore)):
        if v is not None:
            d[k] = v
    if tcg is not None:
        d["externalLinks"] = {"tcgPlayerId": tcg}
    return d


_LP_CARDS = [
    _lp_card("Milo Thatch - Getting His Hands Dirty", "Milo Thatch", "12", 82, "Super Rare", 7, 5, 5, 3, tcg=111),
    _lp_card("Milo Thatch - Getting His Hands Dirty", "Milo Thatch", "12", 230, "Enchanted", 7, 5, 5, 3, tcg=112),
    _lp_card("Milo Thatch - King of Atlantis", "Milo Thatch", "3", 80, "Legendary", 7, 4, 4, 3, tcg=113),
    _lp_card("Elsa - Spirit of Winter", "Elsa", "1", 42, "Legendary", 8, 4, 6, 3, tcg=114),
]


def _lp_price_book(prices):
    by_pid = {c["externalLinks"]["tcgPlayerId"]: c for c in _LP_CARDS}
    return PriceBook(_LP_CARDS, price_table({
        pid: product(by_pid[pid]["fullName"], {"Cold Foil": price}, number=f"{by_pid[pid]['number']}/204",
                     set_name=f"Set {by_pid[pid]['setCode']}")
        for pid, price in prices.items()}))


def _duels(card_id, full_name, *legality):
    return {"id": card_id, "fullName": full_name, "legality": list(legality)}


def _patch_lp(**extra):
    from unittest.mock import patch
    patchers = [
        patch("lorcana_mcp.server.fetch_lorcana_json", return_value=extra.get("cards", _LP_CARDS)),
        patch("lorcana_mcp.server.fetch_duels_ink", return_value=extra.get("duels", [])),
        patch("lorcana_mcp.server.load_price_book", return_value=_lp_price_book(extra.get("prices", {}))),
    ]
    return patchers


def _run_lp(name, fmt="", **extra):
    import contextlib
    from lorcana_mcp.server import list_printings
    with contextlib.ExitStack() as stack:
        for p in _patch_lp(**extra):
            stack.enter_context(p)
        return list_printings(name, fmt)


def test_list_printings_bare_name_groups_all_subtitles():
    out = _run_lp("Milo Thatch")
    assert "Every card named" in out
    assert "2 card(s), 3 printing(s)" in out
    # base + Enchanted of one card collapse into a single row's Printings cell
    assert "#82 Super Rare, #230 Enchanted" in out
    assert "Milo Thatch - King of Atlantis" in out
    assert "Elsa" not in out  # different character name, not matched


def test_list_printings_full_name_matches_one_card():
    out = _run_lp("Milo Thatch - King of Atlantis")
    assert "1 card(s), 1 printing(s)" in out
    assert "Getting His Hands Dirty" not in out


def test_list_printings_fmt_column_and_ordering():
    duels = [
        _duels("12-82", "Milo Thatch - Getting His Hands Dirty", "core", "infinity"),
        _duels("3-80", "Milo Thatch - King of Atlantis", "infinity"),
    ]
    out = _run_lp("Milo Thatch", fmt="core", duels=duels)
    assert "Core EN?" in out
    lines = [l for l in out.splitlines() if l.startswith("| Milo")]
    assert lines[0].split("|")[1].strip() == "Milo Thatch - Getting His Hands Dirty"  # legal first
    assert "✓" in lines[0] and "✗" in lines[1]


# Dragon Fire's promo #9 sits on Moana's number in duels.ink's set 1.
_DRAGON_FIRE = [
    _lp_card("Dragon Fire", "Dragon Fire", "1", 130, "Uncommon", 5),
    {**_lp_card("Dragon Fire", "Dragon Fire", "1", 9, "Special", 5), "promoGrouping": "C2"},
    _lp_card("Dragon Fire", "Dragon Fire", "10", 133, "Common", 5),
    _lp_card("Vine Tendril", "Vine Tendril", "Q3", 1, "Special", 0),
]
_DRAGON_FIRE_DUELS = [
    _duels("1-9", "Moana - Of Motunui", "infinity"),
    _duels("1-130", "Dragon Fire", "core", "infinity"),
    _duels("10-133", "Dragon Fire", "core", "infinity"),
]


def test_list_printings_shows_each_printings_own_set():
    out = _run_lp("dragon fire", cards=_DRAGON_FIRE, duels=_DRAGON_FIRE_DUELS)
    row = next(l for l in out.splitlines() if l.startswith("| Dragon Fire"))
    assert row.split("|")[3].strip() == (
        "Whispers in the Well: #133 Common; The First Chapter: #130 Uncommon; "
        "The First Chapter promo: #9/C2"
    )


def test_list_printings_promo_does_not_take_another_cards_legality():
    out = _run_lp("Dragon Fire", fmt="core", cards=_DRAGON_FIRE, duels=_DRAGON_FIRE_DUELS)
    row = next(l for l in out.splitlines() if l.startswith("| Dragon Fire"))
    assert "Core EN, Infinity" in row and "✓" in row


def test_list_printings_quest_card_never_legal():
    out = _run_lp("Vine Tendril", fmt="coconut", cards=_DRAGON_FIRE, duels=_DRAGON_FIRE_DUELS)
    assert "✗" in out and "✓" not in out


def test_list_printings_quest_card_is_illegal_in_every_format():
    for fmt in ("core", "infinity", "core_ja", "core_zh", "poorcana", "coconut"):
        out = _run_lp("Vine Tendril", fmt=fmt, cards=[{**_DRAGON_FIRE[-1], "rarity": "Common"}],
                      duels=[_duels("Q3-1", "Vine Tendril", "core", "infinity", "core_ja", "core_zh")])
        row = next(l for l in out.splitlines() if l.startswith("| Vine Tendril"))
        assert "✗" in row and "✓" not in row, fmt


def test_list_printings_unknown_legality_is_not_shown_as_illegal():
    out = _run_lp("Dragon Fire", fmt="core", cards=_DRAGON_FIRE, duels=[])
    row = next(l for l in out.splitlines() if l.startswith("| Dragon Fire"))
    assert "✗" not in row and "?" in row


def test_list_printings_close_match_is_labelled():
    cards = [_lp_card("Vitalisphere", "Vitalisphere", "4", 1, "Common", 1)]
    with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=cards):
        out = _run_lp("Vitalisfere", cards=cards)
    assert out.startswith('_No card is named exactly "Vitalisfere"')
    assert "Every card named “Vitalisphere”" in out


def test_list_printings_prices_shown():
    out = _run_lp("Milo Thatch", prices={111: 4.03, 112: 80.0, 113: 0.5})
    assert "$4.03 (Set 12 #82, Cold Foil)" in out
    assert "$0.50 (Set 3 #80, Cold Foil)" in out
    assert "$80.00" not in out  # several cards: only the cheapest printing of each


def test_list_printings_single_card_lists_every_price():
    out = _run_lp("Milo Thatch - Getting His Hands Dirty", prices={111: 4.03, 112: 80.0})
    assert "| Set 12 | #82 | Common | Cold Foil | $4.03 |" in out
    assert "| Set 12 | #230 | Common | Cold Foil | $80.00 |" in out


def test_list_printings_unknown_fmt_rejected():
    out = _run_lp("Milo Thatch", fmt="standard")
    assert "Unknown fmt" in out


def test_list_printings_not_found():
    out = _run_lp("Totally Not A Card 9000")
    assert "No card found" in out


# ── filter_collection — poorcana (no network needed) ──────────────────────────

_ENRICHED_HEADER = [
    "Product ID", "TCGplayer Id", "Product Line", "Set Name", "Product Name",
    "Ink", "Ink Cost", "Card Type", "Subtypes", "Strength", "Willpower", "Lore Points",
    "Inkable", "Keywords", "Abilities",
    "Title", "Number", "Rarity", "Condition", "Printing",
    "TCG Market Price", "TCG Direct Low", "TCG Low Price With Shipping", "TCG Low Price",
    "Total Quantity", "Add to Quantity", "TCG Marketplace Price", "Photo URL",
]


def _make_csv(*card_rows: dict) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_ENRICHED_HEADER, extrasaction="ignore")
    writer.writeheader()
    for r in card_rows:
        row = {h: "" for h in _ENRICHED_HEADER}
        row.update(r)
        writer.writerow(row)
    return buf.getvalue()


@pytest.fixture()
def csv_file(tmp_path):
    def _make(cards):
        p = tmp_path / "collection.csv"
        p.write_text(_make_csv(*cards))
        return str(p)
    return _make


class TestFilterCollectionPoorcana:
    def test_common_cards_included(self, csv_file):
        from lorcana_mcp.server import filter_collection
        path = csv_file([{
            "Product Name": "Goofy - Musketeer", "Ink": "Steel", "Ink Cost": "2",
            "Card Type": "Character", "Rarity": "Common",
            "Set Name": "The First Chapter", "Add to Quantity": "4",
        }])
        result = filter_collection(path, "poorcana")
        assert "Goofy - Musketeer" in result

    def test_legendary_cards_excluded(self, csv_file):
        from lorcana_mcp.server import filter_collection
        path = csv_file([{
            "Product Name": "Elsa - Spirit of Winter", "Ink": "Amethyst", "Ink Cost": "8",
            "Card Type": "Character", "Rarity": "Legendary",
            "Set Name": "The First Chapter", "Add to Quantity": "1",
        }])
        result = filter_collection(path, "poorcana")
        assert "Elsa - Spirit of Winter" not in result

    def test_mixed_rarities(self, csv_file):
        from lorcana_mcp.server import filter_collection
        path = csv_file([
            {"Product Name": "Common Card", "Ink": "Amber", "Ink Cost": "1",
             "Card Type": "Character", "Rarity": "Common",
             "Set Name": "The First Chapter", "Add to Quantity": "2"},
            {"Product Name": "Rare Card", "Ink": "Ruby", "Ink Cost": "4",
             "Card Type": "Character", "Rarity": "Rare",
             "Set Name": "The First Chapter", "Add to Quantity": "1"},
        ])
        result = filter_collection(path, "poorcana")
        assert "Common Card" in result
        assert "Rare Card" not in result

    def test_invalid_format_returns_error(self, csv_file):
        from lorcana_mcp.server import filter_collection
        path = csv_file([])
        result = filter_collection(path, "standard")
        assert "Unknown format" in result

    def test_missing_file_returns_error(self):
        from lorcana_mcp.server import filter_collection
        result = filter_collection("/nonexistent/path.csv", "poorcana")
        assert "Error" in result


# ── resolve_card ───────────────────────────────────────────────────────────────

def _lj(name, version, setCode="1", **extra):
    full_name = f"{name} - {version}" if version else name
    card = {"name": name, "version": version, "fullName": full_name, "setCode": setCode,
            "cost": extra.pop("cost", 3), "strength": None, "willpower": None, "lore": None,
            "inkwell": True, "color": "Amber", "type": "Character", "subtypes": [], "abilities": []}
    card.update(extra)
    return card


_RESOLVE_CARDS = [
    _lj("Goofy", "Musketeer", setCode="1"),
    _lj("Goofy", "Musketeer Swordsman", setCode="4"),
    _lj("Elsa", "Snow Queen", setCode="9"),
    _lj("Elsa", "Spirit of Winter", setCode="5"),
    _lj("Pete", "Bad Guy", setCode="1"),
    _lj("Pete", "Freebooter", setCode="6"),
]


class TestResolveCard:
    def test_unambiguous_query_returns_full_detail(self):
        from lorcana_mcp.server import resolve_card
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_RESOLVE_CARDS), \
             patch("lorcana_mcp.server._duels_lookup_card", return_value=None):
            result = resolve_card("goofy musketeer")
        assert "Goofy - Musketeer" in result
        assert "Goofy - Musketeer Swordsman" not in result

    def test_ambiguous_query_lists_top_candidates_with_confidence(self):
        from lorcana_mcp.server import resolve_card
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_RESOLVE_CARDS):
            result = resolve_card("elsa")
        assert "Multiple cards could match" in result
        assert "% match" in result
        assert "Elsa - Snow Queen" in result
        assert "Elsa - Spirit of Winter" in result

    def test_close_match_is_labelled(self):
        from lorcana_mcp.server import resolve_card
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_RESOLVE_CARDS), \
             patch("lorcana_mcp.server._duels_lookup_card", return_value=None):
            assert "closest match" in resolve_card("Goofy - Musketer")
            assert "closest match" not in resolve_card("goofy musketeer")

    def test_nonsense_query_not_found(self):
        from lorcana_mcp.server import resolve_card
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_RESOLVE_CARDS):
            result = resolve_card("xyzabc123")
        assert "No card found" in result


# ── lookup_card matching ───────────────────────────────────────────────────────

class TestLookupCardMatching:
    def _run(self, name, set_name=""):
        from lorcana_mcp.server import lookup_card
        cards = _RESOLVE_CARDS + [_lj("Sabotage", None, setCode="12"),
                                  _lj("The Sabotage Crew", None, setCode="13")]
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=[]), \
             patch("lorcana_mcp.server._duels_lookup_card", return_value=None):
            return lookup_card(name, set_name)

    def test_exact_name_beats_newer_partial_match(self):
        assert self._run("sabotage").startswith("**Sabotage**")

    def test_bare_character_returns_newest_and_counts_the_rest(self):
        out = self._run("Elsa")
        assert out.startswith("**Elsa - Snow Queen**")
        assert "1 other version exists" in out

    def test_close_match_is_labelled(self):
        out = self._run("Goofy - Musketer")
        assert "closest match" in out.splitlines()[0]
        assert "**Goofy - Musketeer**" in out

    def test_unknown_name_gives_suggestions_not_a_card(self):
        out = self._run("Zorp Elsa")
        assert out.startswith('No card found matching "Zorp Elsa".')
        assert "Did you mean: Elsa - Snow Queen; Elsa - Spirit of Winter?" in out


def test_lookup_card_promo_does_not_take_another_cards_legality():
    from lorcana_mcp import server
    promo = _lj("Stitch", "Abomination", setCode="1", number=21, rarity="Special")
    duels = [_duels("1-21", "Stitch - Carefree Surfer", "core"),
             _duels("1-125", "Stitch - Abomination", "infinity")]
    with patch.object(server, "fetch_duels_ink", return_value=duels):
        out = server._format_card_detail(promo)
    assert "Legal in: Infinity" in out and "Core EN" not in out


# ── filter_collection — duels.ink legality ─────────────────────────────────────

def test_filter_collection_matches_by_name(csv_file):
    from lorcana_mcp.server import filter_collection
    path = csv_file([
        # an old printing of a card reprinted in a Core set, in TCGPlayer spelling
        {"Set Name": "The First Chapter", "Product Name": "Mama  Imelda", "Number": "130/204",
         "Ink": "Ruby", "Ink Cost": "5", "Add to Quantity": "2"},
        {"Set Name": "The First Chapter", "Product Name": "Rotated Out", "Number": "1/204",
         "Ink": "Ruby", "Ink Cost": "5", "Add to Quantity": "1"},
        {"Set Name": "Hyperia City", "Product Name": "Ink Drop", "Ink": "", "Add to Quantity": "1"},
    ])
    duels = [_duels("10-133", "Mamá Imelda", "core"), _duels("1-1", "Rotated Out", "infinity")]
    with patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
        out = filter_collection(path, "core")
    assert "1 unique cards · 2 total copies" in out
    assert "Rotated Out" not in out
    assert "1 rows skipped" in out


# ── search_cards ────────────────────────────────────────────────────────────────

def _lj_card(name, cost, ctype, color, rarity="Common", setCode="12",
             strength=None, willpower=None, lore=None, subtypes=None,
             colors=None, abilities=None, fullText=""):
    return {
        "fullName": name, "cost": cost, "type": ctype, "color": color, "colors": colors,
        "rarity": rarity, "setCode": setCode, "strength": strength, "willpower": willpower,
        "lore": lore, "subtypes": subtypes or [], "abilities": abilities or [], "fullText": fullText,
    }


_SEARCH_CARDS = [
    _lj_card("Goofy - Musketeer", 2, "Character", "Steel", strength=2, willpower=3, lore=1),
    _lj_card("Elsa - Spirit of Winter", 8, "Character", "Amethyst",
             rarity="Legendary", strength=6, willpower=8, lore=3,
             abilities=[{"type": "keyword", "keyword": "Evasive", "fullText": "Evasive"}]),
    _lj_card("Rhino - Motivational Speaker", 3, "Character", "Amber-Steel",
             colors=["Amber", "Steel"], strength=2, willpower=2, lore=1),
]


class TestSearchCards:
    def test_no_filters_lists_all_grouped_by_ink(self):
        from lorcana_mcp.server import search_cards
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SEARCH_CARDS):
            result = search_cards()
        assert "Goofy - Musketeer" in result
        assert "Elsa - Spirit of Winter" in result
        assert "Rhino - Motivational Speaker" in result
        assert "### Steel" in result
        assert "### Amethyst" in result
        assert "### Amber/Steel" in result

    def test_filter_by_color(self):
        from lorcana_mcp.server import search_cards
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SEARCH_CARDS):
            result = search_cards(colors="Amethyst")
        assert "Elsa - Spirit of Winter" in result
        assert "Goofy - Musketeer" not in result

    def test_no_matches(self):
        from lorcana_mcp.server import search_cards
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SEARCH_CARDS):
            result = search_cards(rarity="Epic")
        assert "No cards matched" in result

    def test_pagination_limit(self):
        from lorcana_mcp.server import search_cards
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SEARCH_CARDS):
            result = search_cards(limit=1)
        assert "3 match(es)" in result
        assert "more match(es)" in result

    def test_fetch_failure_returns_error(self):
        from lorcana_mcp.server import search_cards
        with patch("lorcana_mcp.server.fetch_lorcana_json", side_effect=RuntimeError("network down")):
            result = search_cards()
        assert "Failed to fetch card data" in result


# ── find_song_synergies ──────────────────────────────────────────────────────────

def _character(name, cost, color="Amber", singer=None):
    abilities = []
    if singer is not None:
        abilities.append({"type": "keyword", "keyword": "Singer", "keywordValueNumber": singer,
                           "fullText": f"Singer {singer}"})
    base, _, version = name.partition(" - ")
    return {"fullName": name, "name": base, "version": version or None, "type": "Character",
            "cost": cost, "color": color, "colors": None, "abilities": abilities}


def _song(name, cost, setCode="11"):
    return {"fullName": name, "name": name, "version": None, "type": "Action",
            "subtypes": ["Song"], "cost": cost, "abilities": [], "setCode": setCode}


_SONG_POOL = [
    _character("Cheap Singer - Big Voice", 2, singer=5),
    _character("Plain Expensive - Heavy Hitter", 6),
    _character("Too Cheap - Small Fry", 1),
    _song("Be Our Guest", 5),
]


class TestFindSongSynergies:
    def test_resolve_by_song_name(self):
        from lorcana_mcp.server import find_song_synergies
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SONG_POOL), \
             patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_SONG_POOL):
            result = find_song_synergies(song_name="Be Our Guest")
        assert "Be Our Guest" in result
        assert "Cheap Singer - Big Voice" in result
        assert "Plain Expensive - Heavy Hitter" in result
        assert "Too Cheap - Small Fry" not in result

    def test_resolve_by_cost_threshold(self):
        from lorcana_mcp.server import find_song_synergies
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SONG_POOL):
            result = find_song_synergies(cost=5)
        assert "Cheap Singer - Big Voice" in result
        assert "Plain Expensive - Heavy Hitter" in result
        assert "Too Cheap - Small Fry" not in result

    def test_song_name_and_cost_both_given_errors(self):
        from lorcana_mcp.server import find_song_synergies
        result = find_song_synergies(song_name="Be Our Guest", cost=5)
        assert "not both" in result

    def test_neither_song_name_nor_cost_errors(self):
        from lorcana_mcp.server import find_song_synergies
        result = find_song_synergies()
        assert "Provide either" in result

    def test_resolved_non_song_card_errors(self):
        from lorcana_mcp.server import find_song_synergies
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_SONG_POOL):
            result = find_song_synergies(song_name="Plain Expensive - Heavy Hitter")
        assert "is not a Song card" in result

    def test_song_not_found(self):
        from lorcana_mcp.server import find_song_synergies
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_SONG_POOL):
            result = find_song_synergies(song_name="Xyzabc123")
        assert "No card found" in result

    def test_no_matching_characters(self):
        from lorcana_mcp.server import find_song_synergies
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SONG_POOL):
            result = find_song_synergies(cost=99)
        assert "No characters can sing" in result

    def test_color_filter(self):
        from lorcana_mcp.server import find_song_synergies
        pool = _SONG_POOL + [_character("Steel Body - Tank", 6, color="Steel")]
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=pool):
            result = find_song_synergies(cost=5, colors="Steel")
        assert "Steel Body - Tank" in result
        assert "Cheap Singer - Big Voice" not in result

    def test_ownership_flagged_when_collection_given(self, csv_file):
        from lorcana_mcp.server import find_song_synergies
        path = csv_file([
            {"Product Name": "Cheap Singer - Big Voice", "Add to Quantity": "3"},
        ])
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_SONG_POOL):
            result = find_song_synergies(cost=5, collection_csv=path)
        assert "3x" in result
        assert "Not owned" in result  # Plain Expensive isn't in the CSV

    def test_close_song_match_is_labelled(self):
        from lorcana_mcp.server import find_song_synergies
        pool = _SONG_POOL + [_song("Let It Go", 5)]
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=pool), \
             patch("lorcana_mcp.api.fetch_lorcana_json", return_value=pool):
            assert find_song_synergies(song_name="Let It Goo").startswith("_No card is named exactly")
            assert "closest match" not in find_song_synergies(song_name="Let It Go")

    def test_exact_song_name_with_capitalisation_twin(self):
        from lorcana_mcp.server import find_song_synergies
        pool = _SONG_POOL + [_song("Let It Go", 5), _song("Let it Go", 5)]
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=pool), \
             patch("lorcana_mcp.api.fetch_lorcana_json", return_value=pool):
            result = find_song_synergies(song_name="Let It Go")
        assert "Characters that can sing" in result

    def test_ownership_ignores_spelling_differences(self, csv_file):
        from lorcana_mcp.server import find_song_synergies
        path = csv_file([{"Product Name": "Hector Rivera - Star", "Add to Quantity": "3"}])
        pool = [_character("Héctor Rivera - Star", 5)]
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=pool):
            assert "3x" in find_song_synergies(cost=5, collection_csv=path)

    def test_fetch_failure_returns_error(self):
        from lorcana_mcp.server import find_song_synergies
        with patch("lorcana_mcp.server.fetch_lorcana_json", side_effect=RuntimeError("network down")):
            result = find_song_synergies(cost=5)
        assert "Failed to fetch card data" in result


# ── what_am_i_missing ─────────────────────────────────────────────────────────────

def _wam_card(name, cost=2):
    return {"fullName": name, "type": "Character", "cost": cost, "color": "Steel", "colors": None,
            "inkwell": True, "subtypes": [], "abilities": []}


class TestWhatAmIMissing:
    def test_missing_collection_file_returns_error(self):
        from lorcana_mcp.server import what_am_i_missing
        result = what_am_i_missing("4x Goofy - Musketeer", "/nonexistent/path.csv")
        assert "Error" in result

    def test_empty_deck_list(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([])
        result = what_am_i_missing("", path)
        assert "No cards found" in result

    def test_fully_owned_card_listed_under_already_have(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([{"Product Name": "Goofy - Musketeer", "Add to Quantity": "4"}])
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=[_wam_card("Goofy - Musketeer")]):
            result = what_am_i_missing("4x Goofy - Musketeer", path)
        assert "Already have" in result
        assert "Missing or short" not in result
        assert "Goofy - Musketeer" in result

    def test_missing_card_priced_and_totaled(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([])  # own nothing
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=[_wam_card("Goofy - Musketeer")]), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=[]), \
             patch("lorcana_mcp.collection.load_price_book", return_value=flat_price_book(["Goofy - Musketeer"], 2.5)):
            result = what_am_i_missing("4x Goofy - Musketeer", path)
        assert "Missing or short" in result
        assert "missing 4" in result
        assert "$10.00" in result  # 4 * $2.50
        assert "Estimated cost to complete: $10.00" in result

    def test_unpriceable_card_shows_unknown_price(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([])
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=[_wam_card("Goofy - Musketeer")]), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=[]), \
             patch("lorcana_mcp.collection.load_price_book", return_value=flat_price_book([], 0)):
            result = what_am_i_missing("4x Goofy - Musketeer", path)
        assert "price unknown" in result
        assert "Could not fetch live TCGplayer prices" not in result

    def test_price_fetch_failure_does_not_crash(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([])
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=[_wam_card("Goofy - Musketeer")]), \
             patch("lorcana_mcp.collection.fetch_lorcana_json", side_effect=RuntimeError("network down")):
            result = what_am_i_missing("4x Goofy - Musketeer", path)
        assert "Could not fetch live TCGplayer prices" in result

    def test_tcgplayer_spelling_counts_as_owned(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([
            {"Product Name": "Hector Rivera - Gone to Pieces", "Add to Quantity": "1"},
            {"Product Name": "Hector Rivera - Gone to Pieces (Promo)", "Add to Quantity": "1"},
            {"Product Name": "Chien-Po  - Snow Warrior", "Add to Quantity": "2"},
        ])
        pool = [_wam_card("Héctor Rivera - Gone to Pieces"), _wam_card("Chien-Po - Snow Warrior")]
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=pool):
            result = what_am_i_missing(
                "2x Héctor Rivera - Gone to Pieces\n2x Chien Po – Snow Warrior", path)
        assert "Already have (2)" in result
        assert "Missing or short" not in result

    def test_unresolved_card_listed_separately(self, csv_file):
        from lorcana_mcp.server import what_am_i_missing
        path = csv_file([])
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=[]):
            result = what_am_i_missing("2x Totally Fake Card", path)
        assert "Unrecognized card names" in result
        assert "2x Totally Fake Card" in result

    def _run(self, path, deck, **price_book):
        from lorcana_mcp.server import what_am_i_missing
        pool = [_wam_card("Goofy - Musketeer"), _wam_card("Elsa - Spirit of Winter")]
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=pool), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=[]), \
             patch("lorcana_mcp.collection.load_price_book", **price_book):
            return what_am_i_missing(deck, path)

    def test_live_cheapest_printing_beats_the_owned_printings_price(self, csv_file):
        # Owning an Enchanted copy must not price the missing ones as Enchanted.
        path = csv_file([
            {"Product Name": "Goofy - Musketeer", "Add to Quantity": "1", "TCG Market Price": "58.73"},
        ])
        result = self._run(path, "4x Goofy - Musketeer",
                           return_value=flat_price_book(["Goofy - Musketeer"], 0.37))
        assert "missing 3 ($1.11: 3 × $0.37, Winterspell #1, Normal)" in result
        assert "TCGplayer market price (via tcgcsv.com)" in result

    _OWNED = {"Product Name": "Goofy - Musketeer", "Set Name": "Winterspell", "Number": "9/204",
              "Rarity": "Common", "Printing": "Normal", "Add to Quantity": "1"}

    def test_saved_csv_price_used_and_marked_when_live_prices_are_down(self, csv_file):
        path = csv_file([
            {**self._OWNED, "Printing": "Cold Foil", "TCG Market Price": "5.00"},
            {**self._OWNED, "TCG Market Price": "1.25"},
        ])
        result = self._run(path, "4x Goofy - Musketeer", side_effect=PricesUnavailable("down"))
        assert "$2.50: 2 × $1.25, Winterspell #9, Normal — price saved in your collection file" in result
        assert "Could not fetch live TCGplayer prices" in result
        assert "TCGplayer market price (via" not in result

    def test_saved_price_is_found_under_tcgplayers_spelling(self, csv_file):
        path = csv_file([{**self._OWNED, "Product Name": "Hector Rivera - Gone to Pieces (Promo Note)",
                          "TCG Market Price": "1.25"}])
        pool = [_wam_card("Héctor Rivera - Gone to Pieces")]
        with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=pool), \
             patch("lorcana_mcp.collection.load_price_book", side_effect=PricesUnavailable("down")):
            from lorcana_mcp.server import what_am_i_missing
            result = what_am_i_missing("2x Héctor Rivera - Gone to Pieces", path)
        assert "$1.25" in result and "price unknown" not in result

    def test_enchanted_copy_never_prices_the_missing_ones(self, csv_file):
        path = csv_file([{**self._OWNED, "Rarity": "Enchanted", "TCG Market Price": "58.73"}])
        result = self._run(path, "4x Goofy - Musketeer", side_effect=PricesUnavailable("down"))
        assert "missing 3 (price unknown)" in result
        assert "58.73" not in result

    def test_card_without_live_price_falls_back_alone(self, csv_file):
        path = csv_file([{**self._OWNED, "TCG Market Price": "2.50"}])
        result = self._run(path, "4x Goofy - Musketeer\n2x Elsa - Spirit of Winter",
                           return_value=flat_price_book(["Elsa - Spirit of Winter"], 1.0))
        assert "3 × $2.50, Winterspell #9, Normal — price saved" in result
        assert "2 × $1.00, Winterspell #1, Normal)" in result

    def test_sets_without_prices_are_named(self, csv_file):
        book = PriceBook([], price_table({}, failed_sets=["Fabled"]))
        result = self._run(csv_file([]), "1x Goofy - Musketeer", return_value=book)
        assert "Prices are missing for these sets" in result and "Fabled" in result


# ── enrich_csv — missing file ──────────────────────────────────────────────────

def test_enrich_csv_missing_file():
    from lorcana_mcp.server import enrich_csv
    result = enrich_csv("/nonexistent/path.csv")
    assert "Error" in result


# ── audit_csv — missing file ───────────────────────────────────────────────────

def test_audit_csv_missing_file():
    from lorcana_mcp.server import audit_csv
    result = audit_csv("/nonexistent/path.csv")
    assert "Error" in result


# ── analyze_deck — empty list (no network needed) ──────────────────────────────

def _analyze(deck_list, duels):
    from lorcana_mcp.server import analyze_deck
    pool = [{**_wam_card("Goofy - Musketeer"), "name": "Goofy", "version": "Musketeer"},
            _wam_card("Dragon Fire"),
            {**_wam_card("The Glass Slipper"), "maxCopiesInDeck": 2}]
    fetch = patch("lorcana_mcp.server.fetch_duels_ink",
                  **({"side_effect": duels} if isinstance(duels, Exception) else {"return_value": duels}))
    with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=pool), fetch:
        return analyze_deck(deck_list)


class TestAnalyzeDeckOutput:
    _DUELS = [_duels("1-4", "Goofy - Musketeer", "infinity"), _duels("10-133", "Dragon Fire", "core"),
              _duels("3-1", "The Glass Slipper", "core")]

    def test_names_cards_that_are_not_core_legal(self):
        out = _analyze("4x Goofy - Musketeer\n4x Dragon Fire", self._DUELS)
        assert "✗ Every card is Core-legal today — not legal: Goofy - Musketeer" in out

    def test_passes_when_every_card_is_core_legal(self):
        assert "✓ Every card is Core-legal today" in _analyze("4x Dragon Fire", self._DUELS)

    def test_missing_legality_data_is_not_a_pass(self):
        for duels in (RuntimeError("down"), []):
            out = _analyze("4x Dragon Fire", duels)
            assert "not checked" in out
            assert "Every card is Core-legal" not in out

    def test_copy_limit_shows_the_cards_own_limit(self):
        assert "3x The Glass Slipper (max 2)" in _analyze("3x The Glass Slipper", self._DUELS)

    def test_unrecognized_line_turns_passes_into_question_marks(self):
        out = _analyze("4x Dragon Fire\n4x Goofy Musketer", self._DUELS)
        assert "✓" not in out
        assert "? Every card is Core-legal today — 1 unrecognized name(s) not checked" in out
        assert "4 unrecognized card(s) not counted" in out

    def test_sideboard_count_shown(self):
        out = _analyze("4x Dragon Fire\nSideboard\n3x Dragon Fire", self._DUELS)
        assert "Left out 3 card(s)" in out

    def test_unrecognized_line_shows_suggestion(self):
        out = _analyze("4x Goofy - Musketer", self._DUELS)
        assert "4x Goofy - Musketer — Did you mean: Goofy - Musketeer?" in out


def test_analyze_deck_empty_list():
    from lorcana_mcp.server import analyze_deck
    result = analyze_deck("")
    assert "No cards found" in result


# ── build_deck ──────────────────────────────────────────────────────────────────

def _bd_card(name, cost, ctype, color, set_code="9", number=1, rarity="Common",
             strength=1, willpower=1, lore=1, subtypes=None, keywords=None, full_text=""):
    abilities = [{"type": "keyword", "keyword": kw} for kw in (keywords or [])]
    return {
        "fullName": name, "cost": cost, "type": ctype, "color": color, "colors": None,
        "inkwell": True, "strength": strength, "willpower": willpower, "lore": lore,
        "subtypes": subtypes or [], "abilities": abilities, "fullText": full_text,
        "setCode": set_code, "number": number, "rarity": rarity,
    }


def _bd_duels(set_code, number, legality=("core", "infinity")):
    return {"id": f"{set_code}-{number}", "legality": list(legality)}


def _bd_abundant_pool(color="Amber", set_code="9"):
    """Enough cards spread across cost buckets and types for allocate_deck
    to reach a full 60-card deck on its own, all format-legal."""
    cards, duels = [], []
    n = 1
    for cost in (1, 2, 3, 4, 5, 6, 7):
        for ctype in ("Character", "Action", "Item", "Location"):
            for i in range(6):
                cards.append(_bd_card(f"{color} {ctype} {cost}-{i}", cost, ctype, color,
                                       set_code=set_code, number=n))
                duels.append(_bd_duels(set_code, n))
                n += 1
    return cards, duels


class TestBuildDeckValidation:
    def test_unknown_mode(self):
        from lorcana_mcp.server import build_deck
        assert "Unknown mode" in build_deck("Amber", mode="bogus")

    def test_unknown_format(self):
        from lorcana_mcp.server import build_deck
        assert "Unknown format" in build_deck("Amber", format="bogus")

    def test_unknown_ink_color(self):
        from lorcana_mcp.server import build_deck
        assert "Unknown ink color" in build_deck("NotAColor")

    def test_too_many_colors_for_core(self):
        from lorcana_mcp.server import build_deck
        result = build_deck("Amber,Ruby,Steel", format="core")
        assert "allows at most 2" in result

    def test_infinity_is_limited_to_2_inks(self):
        from lorcana_mcp.server import build_deck
        result = build_deck("Amber,Ruby,Steel", format="infinity")
        assert "allows at most 2" in result

    def test_collection_mode_requires_csv(self):
        from lorcana_mcp.server import build_deck
        result = build_deck("Amber", mode="collection")
        assert "collection_csv" in result


class TestBuildDeckIdealMode:
    def test_no_csv_builds_deck_without_ownership_section(self):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="ideal", format="core")
        assert "Decklist (60 cards)" in result
        assert "duels.ink import" in result
        assert "Ownership & cost to complete" not in result
        assert "Pass collection_csv" in result
        assert "heuristic curve/keyword-value deck builder" in result

    def test_with_csv_shows_ownership_and_cost_to_complete(self, csv_file):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        path = csv_file([])  # own nothing

        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels), \
             patch("lorcana_mcp.collection.load_price_book", return_value=flat_price_book([c["fullName"] for c in cards], 1.5)):
            result = build_deck("Amber", mode="ideal", format="core", collection_csv=path)
        assert "Ownership & cost to complete" in result
        assert "Missing or short" in result
        assert "Estimated cost to complete" in result


class TestBuildDeckCollectionMode:
    def test_owned_cards_match_across_spellings(self, csv_file):
        from lorcana_mcp.server import build_deck
        cards = [_bd_card("Héctor - Star", 3, "Character", "Amber", number=1)]
        path = csv_file([{"Product Name": "Hector - Star", "Add to Quantity": "3"}])
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=[_bd_duels("9", 1)]):
            result = build_deck("Amber", mode="collection", format="core", collection_csv=path)
        assert "3x Héctor - Star" in result

    def test_never_exceeds_owned_quantity_and_reports_honest_shortfall(self, csv_file):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        # Own only a handful of copies across a few unique cards -> real ceiling well under 60.
        owned_rows = [
            {"Product Name": "Amber Character 1-0", "Add to Quantity": "4"},
            {"Product Name": "Amber Character 1-1", "Add to Quantity": "2"},
            {"Product Name": "Amber Item 1-0", "Add to Quantity": "1"},
        ]
        path = csv_file(owned_rows)
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="collection", format="core", collection_csv=path)
        assert "Decklist (7 cards)" in result  # 4 + 2 + 1
        assert "Collection coverage" in result
        assert "Built 7/60" in result
        assert "Amber Character 1-2" not in result  # not owned, must not appear

    def test_full_collection_reaches_60_with_no_shortfall_note(self, csv_file):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        owned_rows = [{"Product Name": c["fullName"], "Add to Quantity": "4"} for c in cards]
        path = csv_file(owned_rows)
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="collection", format="core", collection_csv=path)
        assert "Decklist (60 cards)" in result
        assert "nothing to buy" in result


class TestBuildDeckMarketMode:
    def test_prices_every_card_not_just_missing(self, csv_file):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        path = csv_file([{"Product Name": "Amber Character 1-0", "Add to Quantity": "4"}])
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels), \
             patch("lorcana_mcp.collection.load_price_book", return_value=flat_price_book([c["fullName"] for c in cards], 2.0)):
            result = build_deck("Amber", mode="market", format="core", collection_csv=path)
        assert "Full deck cost" in result
        assert "collection_csv was ignored" in result
        assert "Estimated total: $120.00" in result  # 60 cards * $2.00
        assert "4 × $2.00, Winterspell #1, Normal" in result


class TestBuildDeckRotationSafe:
    def test_restricts_to_newest_legal_group(self):
        from lorcana_mcp.server import build_deck
        safe_cards, safe_duels = _bd_abundant_pool(set_code="9")
        unsafe_card = _bd_card("Amber Old Set Card", 3, "Character", "Amber", set_code="5", number=999)
        unsafe_duels = _bd_duels("5", 999)
        sets_meta = {
            "9": {"allowedInFormats": {"Core": {"allowed": True, "rotationGroup": 3}}},
            "5": {"allowedInFormats": {"Core": {"allowed": True, "rotationGroup": 2}}},
        }
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=safe_cards + [unsafe_card]), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=safe_duels + [unsafe_duels]), \
             patch("lorcana_mcp.server.fetch_lorcana_sets", return_value=sets_meta):
            result = build_deck("Amber", mode="ideal", format="core", rotation_safe=True)
        assert "Amber Old Set Card" not in result

    def test_noop_for_non_core_format_with_note(self):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="ideal", format="infinity", rotation_safe=True)
        assert "rotation_safe is a Core-only concept" in result


class TestBuildDeckIncludePreview:
    _SETS = {
        "9": {"name": "Fabled", "allowedInFormats": {"Core": {"allowed": True, "rotationGroup": 4}}},
        "14": {"name": "Hyperia City", "releaseDate": "2026-10-23",
               "allowedInFormats": {"Core": {"allowed": False, "rotationGroup": 4}}},
    }

    def _preview_card(self):
        # Strong enough to always make the cut; absent from duels.ink.
        return _bd_card("Amber Preview Star", 3, "Character", "Amber", set_code="14", number=1,
                        strength=5, willpower=6, lore=3, keywords=["Evasive", "Ward"])

    def test_off_by_default(self):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards + [self._preview_card()]), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="ideal", format="core")
        assert "Amber Preview Star" not in result

    def test_includes_and_marks_preview_cards(self):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards + [self._preview_card()]), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels), \
             patch("lorcana_mcp.server.fetch_lorcana_sets", return_value=self._SETS):
            result = build_deck("Amber", mode="ideal", format="core", include_preview=True)
        assert "Amber Preview Star _(preview)_" in result
        assert "x Amber Preview Star\n" in result  # import block stays clean
        assert "Hyperia City (1 cards revealed, releases 2026-10-23)" in result

    def test_noop_for_other_formats_with_note(self):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        duels = [{**d, "legality": ["core_ja"]} for d in duels]
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards + [self._preview_card()]), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="ideal", format="core_ja", include_preview=True)
        assert "include_preview applies to Core and Infinity only" in result
        assert "Amber Preview Star" not in result


class TestBuildDeckTheme:
    def _pool(self):
        cards, duels = _bd_abundant_pool("Amber")
        ruby, ruby_duels = _bd_abundant_pool("Ruby", set_code="10")
        n = 5000
        for i, color in enumerate(["Ruby", "Ruby", "Ruby", "Amber"]):
            cards.append(_bd_card(f"{color} Princess {i}", 1 + i % 2, "Character", color, set_code="9", number=n,
                                  subtypes=["Storyborn", "Princess"], strength=0, willpower=1, lore=1))
            duels.append(_bd_duels("9", n))
            n += 1
        return cards + ruby, duels + ruby_duels

    def test_theme_cards_preferred_and_reported(self):
        from lorcana_mcp.server import build_deck
        cards, duels = self._pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber,Ruby", mode="ideal", format="core", theme="princess")
        for i in range(4):
            assert f"Princess {i}" in result
        assert "Theme (Princess): 16/60" in result
        assert "THIN THEME" in result

    def test_auto_picks_inks_when_omitted(self):
        from lorcana_mcp.server import build_deck
        cards, duels = self._pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck(mode="ideal", format="core", theme="princess")
        assert "Inks auto-picked for theme: Amber/Ruby" in result
        assert "Built deck** — Amber/Ruby" in result

    def test_unknown_theme(self):
        from lorcana_mcp.server import build_deck
        cards, duels = self._pool()
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels):
            result = build_deck("Amber", mode="ideal", format="core", theme="wizard")
        assert 'No classification or character name matches theme "wizard"' in result

    def test_no_inks_and_no_theme_still_errors(self):
        from lorcana_mcp.server import build_deck
        assert "Provide at least one ink color" in build_deck(mode="ideal", format="core")


class TestBuildDeckDualInkRegression:
    def test_dual_ink_card_excluded_when_second_color_outside_pair(self):
        from lorcana_mcp.server import build_deck
        cards, duels = _bd_abundant_pool()
        dual = _bd_card("Ruby Emerald Dual", 3, "Character", "Ruby-Emerald", set_code="9", number=9001)
        dual["colors"] = ["Ruby", "Emerald"]
        dual_duels = _bd_duels("9", 9001)
        with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards + [dual]), \
             patch("lorcana_mcp.server.fetch_duels_ink", return_value=duels + [dual_duels]):
            result = build_deck("Amber", mode="ideal", format="core")
        assert "Ruby Emerald Dual" not in result


# ── build_deck: Format Coconut (beta) ────────────────────────────────────────

def _coconut_card(name, subtitle, color, associated_card_name, effect="Some passive effect."):
    return {
        "name": name,
        "subtitle": f'"{subtitle}"',
        "fullName": f'{name} - "{subtitle}"',
        "color": color,
        "associatedCardName": associated_card_name,
        "abilities": [
            {"effect": f"You can have up to 4 copies of {associated_card_name} in your deck."},
            {"effect": effect},
        ],
    }


_COCONUT_POOL = [
    _coconut_card("Scar", "Finally King", "Steel", "Steel Character 1-0"),
    _coconut_card("Ariel", "Spectacular Singer", "Amber", "Amber Character 1-0"),
]


class TestBuildDeckCoconutValidation:
    def test_no_ink_colors_no_coconut_card_lists_everything(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck(format="coconut")
        assert "Scar - Finally King" in result
        assert "Ariel - Spectacular Singer" in result
        assert "coconut_card" in result

    def test_ink_colors_with_no_coconut_card_filters_the_menu(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck("Amber", format="coconut")
        assert "Ariel - Spectacular Singer" in result
        assert "Scar - Finally King" not in result  # Steel, filtered out
        assert "coconut_card" in result

    def test_menu_includes_short_ability_and_focus_hint(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck("Amber", format="coconut")
        assert "Some passive effect." in result  # the short ability text
        assert "Focus:" in result  # the decision-aiding highlight

    def test_unknown_ink_color_in_listing_mode_still_errors(self):
        from lorcana_mcp.server import build_deck
        result = build_deck("NotAColor", format="coconut")
        assert "Unknown ink color" in result

    def test_unresolvable_coconut_card_name(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck("Amber", format="coconut", coconut_card="totally not a coconut")
        assert "Could not match" in result

    def test_ink_colors_must_include_coconuts_own_ink(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck("Ruby,Emerald", format="coconut", coconut_card="Scar")
        assert "must include Steel" in result

    def test_up_to_3_colors_allowed(self):
        from lorcana_mcp.server import build_deck
        cards, _ = _bd_abundant_pool(set_code="9")
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards):
            result = build_deck("Steel,Amber,Ruby", format="coconut", coconut_card="Scar")
        assert "allows at most" not in result

    def test_4_colors_rejected(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck("Steel,Amber,Ruby,Sapphire", format="coconut", coconut_card="Scar")
        assert "allows at most 3" in result

    def test_fetch_failure_returns_error(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", side_effect=RuntimeError("boom")):
            result = build_deck("Amber", format="coconut")
        assert "Failed to fetch Format Coconut card data" in result


class TestBuildDeckCoconutBuild:
    def test_associated_card_runs_4_copies_rest_singleton(self):
        from lorcana_mcp.server import build_deck
        cards, _ = _bd_abundant_pool(color="Steel", set_code="9")
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards):
            result = build_deck("Steel", format="coconut", coconut_card="Scar", mode="ideal")

        assert "Coconut: Scar - Finally King (Steel)" in result
        assert "Decklist (60 cards)" in result
        assert "OK: singleton respected" in result
        assert "4x Steel Character 1-0" in result
        # every other listed card should be a single copy
        for line in result.splitlines():
            if line.startswith("| ") and "Steel Character 1-0" not in line:
                cols = [c.strip() for c in line.strip("| ").split("|")]
                if len(cols) == 4 and cols[3].isdigit():
                    assert cols[3] == "1", line

    def test_collection_mode_caps_associated_card_at_owned_quantity(self, csv_file):
        from lorcana_mcp.server import build_deck
        cards, _ = _bd_abundant_pool(color="Steel", set_code="9")
        owned_rows = [
            {"Product Name": "Steel Character 1-0", "Add to Quantity": "2"},
            {"Product Name": "Steel Character 2-0", "Add to Quantity": "1"},
        ]
        path = csv_file(owned_rows)
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards):
            result = build_deck(
                "Steel", format="coconut", coconut_card="Scar",
                mode="collection", collection_csv=path,
            )
        assert "Decklist (3 cards)" in result
        assert "2x Steel Character 1-0" in result
        assert "1x Steel Character 2-0" in result

    def test_no_legality_restriction_keeps_old_set_cards(self):
        from lorcana_mcp.server import build_deck
        old_card = _bd_card("Steel Old Set Card", 3, "Character", "Steel", set_code="1", number=999)
        cards, _ = _bd_abundant_pool(color="Steel", set_code="9")
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards + [old_card]), \
             patch("lorcana_mcp.server.fetch_duels_ink") as mock_duels:
            result = build_deck("Steel", format="coconut", coconut_card="Scar", mode="ideal")
        mock_duels.assert_not_called()  # coconut needs no legality lookup at all
        assert "Decklist (60 cards)" in result


class TestBuildDeckDualInkCoconut:
    _POOL = [_coconut_card("Duo", "Friends", "Amber-Emerald", "Amber Character 1-0")]

    def test_needs_both_inks(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=self._POOL):
            result = build_deck("Amber", format="coconut", coconut_card="Duo")
        assert "must include Amber and Emerald" in result

    def test_builds_with_both_inks(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=self._POOL), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_bd_abundant_pool()[0]):
            result = build_deck("Amber,Emerald", format="coconut", coconut_card="Duo", mode="ideal")
        assert "Coconut: Duo - Friends" in result

    def test_menu_filtered_by_either_ink_includes_it(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=self._POOL):
            assert "Duo - Friends" in build_deck("Emerald", format="coconut")


class TestCoconutPoolData:
    def test_focus_hints_match_pool_names(self):
        from lorcana_mcp.server import _COCONUT_FOCUS
        keys = {name_key(n) for n in _POOL_NAMES}
        assert {name_key(n) for n in _COCONUT_FOCUS} <= keys

    def test_soft_hyphen_name_resolves_and_is_cleaned(self):
        from lorcana_mcp import api
        raw = [{"name": "Poca\xadhontas", "subtitle": "Peacekeeper", "color": "Amber",
                "associatedCardName": "Poca\xadhontas - Peacekeeper"}]
        with patch.object(api._cache, "get", return_value=raw):
            pool = api.fetch_format_coconut_cards()
        assert pool[0]["name"] == "Pocahontas"
        assert pool[0]["associatedCardName"] == "Pocahontas - Peacekeeper"
        for coconuts in (pool, raw):
            assert api.resolve_coconut_card("Pocahontas", coconuts) is coconuts[0]

    def test_unmatched_name_reports_the_real_pool_size(self):
        from lorcana_mcp.server import build_deck
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=_COCONUT_POOL):
            result = build_deck("Amber", format="coconut", coconut_card="zzz")
        assert f"any of the {len(_COCONUT_POOL)} beta" in result

    def test_coconut_without_tags_still_builds(self):
        from lorcana_mcp.server import build_deck
        pool = [_coconut_card("Brand New", "Card", "Amber", "Amber Character 1-0")]
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=pool), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=_bd_abundant_pool()[0]):
            result = build_deck("Amber", format="coconut", coconut_card="Brand New", mode="ideal")
        assert "Coconut: Brand New - Card" in result


class TestServerVersion:
    def test_reports_the_package_version(self):
        from importlib.metadata import version
        from lorcana_mcp.server import mcp
        options = mcp._mcp_server.create_initialization_options()
        assert options.server_version == version("lorcana-mcp")

    def test_missing_private_attribute_is_ignored(self):
        from lorcana_mcp.server import _set_server_version
        _set_server_version(object())


def test_user_visible_text_is_self_contained():
    import asyncio
    from lorcana_mcp.server import _BUILD_DECK_DISCLAIMER, mcp
    texts = [_BUILD_DECK_DISCLAIMER, mcp.instructions]
    texts += [t.description for t in asyncio.run(mcp.list_tools())]
    assert not any("CLAUDE.md" in t for t in texts)
    assert "list_printings" in mcp.instructions


class TestCoconutNamedCopies:
    _RULES = [
        {"effect": "You can have up to 4 copies of Fox - Wily in your deck."},
        {"effect": "You can have up to 4 copies of an item card named Pawpsicle in your deck."},
        {"effect": "Once during your turn, you may banish 4 of your items."},
    ]

    def _coconut(self):
        card = _coconut_card("Fox", "Wily", "Amber", "Fox - Wily")
        card["abilities"] = self._RULES
        return card

    def test_named_card_fills_to_4_beside_the_associated_card(self):
        from lorcana_mcp.server import build_deck
        cards = _bd_abundant_pool()[0]
        # Both deliberately too weak and expensive to be picked on score.
        for n, (name, ctype) in enumerate([("Fox - Wily", "Character"), ("Pawpsicle", "Item")]):
            card = _bd_card(name, 7, ctype, "Amber", number=900 + n)
            card.update(strength=0, willpower=0, lore=0)
            cards.append(card)
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=[self._coconut()]), \
             patch("lorcana_mcp.server.fetch_lorcana_json", return_value=cards):
            result = build_deck("Amber", format="coconut", coconut_card="Fox", mode="ideal")
        assert "4x Fox - Wily" in result and "4x Pawpsicle" in result
        assert "Decklist (60 cards)" in result
        assert "Up to 4 copies of **Pawpsicle** allowed" in result
        assert "OK: singleton respected (only Fox - Wily and Pawpsicle" in result
        assert "item card named Pawpsicle" in result  # its own sentence stays
        assert "up to 4 copies of Fox - Wily in your deck" not in result

    def test_menu_and_lookup_hide_only_the_associated_sentence(self):
        from lorcana_mcp.server import build_deck, lookup_card
        with patch("lorcana_mcp.server.fetch_format_coconut_cards", return_value=[self._coconut()]):
            outputs = [build_deck(format="coconut"), lookup_card("Fox", format="coconut")]
        for out in outputs:
            assert "item card named Pawpsicle" in out
            assert "copies of Fox - Wily in your deck" not in out


def test_collection_build_respects_printed_copy_limit(csv_file):
    from lorcana_mcp.server import build_deck
    card = _bd_card("Glass Slipper", 2, "Item", "Amber")
    card["maxCopiesInDeck"] = 2
    path = csv_file([{"Product Name": "Glass Slipper", "Add to Quantity": "4"}])
    with patch("lorcana_mcp.server.fetch_lorcana_json", return_value=[card]), \
         patch("lorcana_mcp.server.fetch_duels_ink", return_value=[_bd_duels("9", 1)]):
        result = build_deck("Amber", mode="collection", collection_csv=path)
    assert "2x Glass Slipper" in result


def test_the_alone_matches_no_coconut_card():
    from lorcana_mcp.api import resolve_coconut_card
    pool = [_coconut_card("The Black Cauldron", "", "Amber", "The Black Cauldron")]
    assert resolve_coconut_card("the", pool) is None
    assert resolve_coconut_card("the black cauldron", pool) is pool[0]
