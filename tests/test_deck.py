"""Tests for deck.py — deck list parsing and analysis (card list mocked, no network)."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from lorcana_mcp.api import build_duels_lookup
from lorcana_mcp.deck import read_deck_file, parse_deck_list, parse_deck_sections, analyze_deck, combine_deck_lines, what_am_i_missing


# ── parse_deck_list ─────────────────────────────────────────────────────────────

class TestParseDeckList:
    def test_x_suffix_format(self):
        assert parse_deck_list("4x Goofy - Musketeer") == [(4, "Goofy - Musketeer")]

    def test_space_format(self):
        assert parse_deck_list("4 Goofy - Musketeer") == [(4, "Goofy - Musketeer")]

    def test_implicit_qty_one(self):
        assert parse_deck_list("Goofy - Musketeer") == [(1, "Goofy - Musketeer")]

    def test_blank_lines_skipped(self):
        result = parse_deck_list("4x Goofy - Musketeer\n\n\n2x Elsa - Spirit of Winter")
        assert result == [(4, "Goofy - Musketeer"), (2, "Elsa - Spirit of Winter")]

    def test_comment_lines_skipped(self):
        text = "# My deck\n4x Goofy - Musketeer\n// another comment\n2x Elsa - Spirit of Winter"
        result = parse_deck_list(text)
        assert result == [(4, "Goofy - Musketeer"), (2, "Elsa - Spirit of Winter")]

    def test_uppercase_x(self):
        assert parse_deck_list("3X Mickey Mouse - True Friend") == [(3, "Mickey Mouse - True Friend")]

    @pytest.mark.parametrize("line", [
        "4xGoofy - Musketeer", "4 x Goofy - Musketeer", "4× Goofy - Musketeer", "4×Goofy - Musketeer",
        "Goofy - Musketeer x4", "Goofy - Musketeer x 4", "Goofy - Musketeer ×4",
        "Goofy - Musketeer (4)", "Goofy - Musketeer (x4)", "Goofy - Musketeer [4]",
        "\ufeff4 Goofy - Musketeer", "\u200b4 Goofy - Musketeer",
    ])
    def test_other_quantity_formats(self, line):
        assert parse_deck_list(line) == [(4, "Goofy - Musketeer")]

    def test_leading_x_of_a_name_is_kept(self):
        assert parse_deck_list("4 Xerxes") == [(4, "Xerxes")]

    @pytest.mark.parametrize("name", ["99 Puppies", "4*Town - Hottest Band of the Year"])
    def test_names_starting_with_a_number(self, name):
        def is_name(text):
            return text == name
        assert parse_deck_list(name, is_name) == [(1, name)]
        for line in (f"4x {name}", f"4 {name}", f"4x{name}", f"{name} x4"):
            assert parse_deck_list(line, is_name) == [(4, name)]

    def test_section_headers_skipped(self):
        text = "Characters (24)\n4x Goofy - Musketeer\nActions & Songs:\n2x Dragon Fire\nTotal: 60 cards\n24 Characters"
        assert parse_deck_list(text) == [(4, "Goofy - Musketeer"), (2, "Dragon Fire")]

    @pytest.mark.parametrize("line", [
        "4 {} [WHI] 133", "4 {} [Whispers in the Well]", "4 {} (WHI) 133", "4x {} (P3) 57/204",
        "{} [WHI] 133 x4", "{} x4 (WHI) 133", "4 {} # maybe 3", "4 {} // 2 from a friend",
        "4 {} (WHI) 133 # note",
    ])
    @pytest.mark.parametrize("name", ["Dragon Fire", "99 Puppies", "4*Town - Made by the Vine"])
    def test_set_tags_and_trailing_notes_dropped(self, line, name):
        assert parse_deck_list(line.format(name), lambda text: text == name) == [(4, name)]

    def test_bracketed_quantity_with_a_suffix_blind_name_check(self):
        # is_card_name ignores a trailing "(...)", which must not hide the 4.
        def is_name(text):
            return text in ("Dragon Fire", "Dragon Fire (4)")
        assert parse_deck_list("Dragon Fire (4)", is_name) == [(4, "Dragon Fire")]

    def test_zero_copies_skipped(self):
        assert parse_deck_list("0x Dragon Fire\n1x Smash") == [(1, "Smash")]

    def test_unknown_line_starting_with_card_is_kept(self):
        assert parse_deck_list("2 Card 45\nCard 46") == [(2, "Card 45"), (1, "Card 46")]

    def test_sideboard_kept_apart_until_a_main_deck_header(self):
        text = "4 Dragon Fire\nSideboard (3)\n3 Break\nMaybeboard:\n2 Smash\nMain deck\n1 Goofy"
        main, side = parse_deck_sections(text)
        assert main == parse_deck_list(text) == [(4, "Dragon Fire"), (1, "Goofy")]
        assert side == [(3, "Break"), (2, "Smash")]

    def test_empty_text(self):
        assert parse_deck_list("") == []


# ── analyze_deck ─────────────────────────────────────────────────────────────────

def _card(name, cost, ctype, inkwell, colors, lore=0, strength=0, willpower=0, subtypes=None):
    return {
        "fullName": name,
        "cost": cost,
        "type": ctype,
        "inkwell": inkwell,
        "colors": colors if len(colors) > 1 else None,
        "color": "-".join(colors),
        "lore": lore,
        "strength": strength,
        "willpower": willpower,
        "subtypes": subtypes or [],
    }


@pytest.fixture
def use_cards():
    """use_cards(card, ...) makes those the whole card pool; returns the mock."""
    with patch("lorcana_mcp.api.fetch_lorcana_json") as fetch:
        def _use(*cards):
            fetch.return_value = list(cards)
            return fetch
        yield _use


class TestAnalyzeDeck:
    def test_empty_deck(self):
        result = analyze_deck("")
        assert result["total_cards"] == 0

    def test_basic_curve_and_composition(self, use_cards):
        use_cards(
            _card("Goofy - Musketeer", 2, "Character", True, ["Steel"], lore=1),
            _card("Elsa - Spirit of Winter", 8, "Character", False, ["Amethyst"], lore=3),
        )
        result = analyze_deck("4x Goofy - Musketeer\n2x Elsa - Spirit of Winter")

        assert result["total_cards"] == 6
        assert result["unique_cards"] == 2
        assert result["curve"]["1-2"] == 4
        assert result["curve"]["7+"] == 2
        assert result["inkable_count"] == 4
        assert result["uninkable_count"] == 2
        assert result["color_counts"] == {"Steel": 4, "Amethyst": 2}
        assert result["lore_per_turn"] == 4 * 1 + 2 * 3

    def test_dual_ink_card_tracked_as_combined_key(self, use_cards):
        use_cards(_card("Rhino - Motivational Speaker", 3, "Character", True, ["Amber", "Steel"]))
        result = analyze_deck("4x Rhino - Motivational Speaker")
        assert result["color_counts"] == {"Amber/Steel": 4}
        assert result["legality"]["ink_colors_used"] == ["Amber", "Steel"]

    def test_banned_card_flagged(self, use_cards):
        use_cards(_card("My Adventure Book", 2, "Item", True, ["Amber"]))
        result = analyze_deck("4x My Adventure Book")
        assert result["legality"]["no_banned_cards"] is False
        assert result["legality"]["banned_cards"] == ["My Adventure Book"]

    def test_no_banned_cards_passes(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = analyze_deck("4x Goofy - Musketeer")
        assert result["legality"]["no_banned_cards"] is True

    def test_song_type_display(self, use_cards):
        use_cards(_card("Be Our Guest", 5, "Action", True, ["Amber"], subtypes=["Song"]))
        result = analyze_deck("4x Be Our Guest")
        assert result["type_counts"] == {"Action - Song": 4}

    def test_unresolved_card_flagged(self, use_cards):
        use_cards()
        result = analyze_deck("4x Totally Fake Card")
        assert result["unresolved"] == [{"name": "Totally Fake Card", "qty": 4, "suggestions": []}]
        assert result["total_cards"] == 0
        assert result["unresolved_cards"] == 4
        assert result["curve"] == {"1-2": 0, "3-4": 0, "5-6": 0, "7+": 0}

    def test_over_4_copies_flagged(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = analyze_deck("5x Goofy - Musketeer")
        assert result["legality"]["max_4_copies"] is False
        assert result["legality"]["over_limit_cards"] == [("Goofy - Musketeer", 5)]

    def test_duplicate_lines_combined(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = analyze_deck("2x Goofy - Musketeer\n2x Goofy - Musketeer")
        assert result["unique_cards"] == 1
        assert result["total_cards"] == 4

    def test_three_ink_colors_fails_legality(self, use_cards):
        use_cards(
            _card("A", 1, "Character", True, ["Amber"]),
            _card("B", 1, "Character", True, ["Ruby"]),
            _card("C", 1, "Character", True, ["Sapphire"]),
        )
        result = analyze_deck("4x A\n4x B\n4x C")
        assert result["legality"]["two_ink_colors_or_fewer"] is False
        assert result["legality"]["ink_colors_used"] == ["Amber", "Ruby", "Sapphire"]

    def test_copy_limit_counts_every_spelling_of_a_card(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = analyze_deck("4x Goofy - Musketeer\n4x Goofy Musketeer")
        assert result["unique_cards"] == 1
        assert result["legality"]["over_limit_cards"] == [("Goofy - Musketeer", 8)]

    def test_copy_limit_uses_the_cards_own_limit(self, use_cards):
        use_cards(
            {**_card("The Glass Slipper", 2, "Item", True, ["Sapphire"]), "maxCopiesInDeck": 2},
            {**_card("Dalmatian Puppy - Tail Wagger", 2, "Character", True, ["Amber"]), "maxCopiesInDeck": 99},
            {**_card("Microbots", 2, "Item", True, ["Sapphire"]), "maxCopiesInDeck": None},
        )
        result = analyze_deck("3x The Glass Slipper\n20x Dalmatian Puppy - Tail Wagger\n20x Microbots")
        assert result["legality"]["over_limit_cards"] == [("The Glass Slipper", 3)]

    def test_similar_name_is_never_substituted(self, use_cards):
        use_cards(
            {**_card("Elsa - Ice Artisan", 6, "Character", True, ["Ruby"]), "name": "Elsa"},
            {**_card("Elsa - Snow Queen", 3, "Character", True, ["Amethyst"]), "name": "Elsa"},
            {**_card("Mirage - Super Recruiter", 3, "Character", True, ["Amber"]), "name": "Mirage"},
        )
        result = analyze_deck("4x Zorp Elsa\n4x Elsa\n4x Elsa - Snow Quen\n4x Mirage")
        assert [e["name"] for e in result["entries"]] == ["Mirage - Super Recruiter"]
        assert [u["name"] for u in result["unresolved"]] == ["Zorp Elsa", "Elsa", "Elsa - Snow Quen"]
        assert set(result["unresolved"][1]["suggestions"]) == {"Elsa - Ice Artisan", "Elsa - Snow Queen"}
        assert result["unresolved"][2]["suggestions"] == ["Elsa - Snow Queen"]

    def test_core_legality_states(self, use_cards):
        use_cards(
            _card("Legal", 2, "Item", True, ["Steel"]),
            _card("Rotated", 2, "Item", True, ["Steel"]),
            _card("Brand New", 2, "Item", True, ["Steel"]),
        )
        duels = build_duels_lookup([
            {"id": "9-1", "fullName": "Legal", "legality": ["core"]},
            {"id": "1-1", "fullName": "Rotated", "legality": ["infinity"]},
        ])
        assert analyze_deck("4x Legal", duels)["legality"]["core_legal"] is True
        rotated = analyze_deck("4x Legal\n4x Rotated", duels)["legality"]
        assert rotated["core_legal"] is False and rotated["not_core_legal"] == ["Rotated"]
        new = analyze_deck("4x Brand New", duels)["legality"]
        assert new["core_legal"] is None and new["core_unknown"] == ["Brand New"]
        assert analyze_deck("4x Legal")["legality"]["core_checked"] is False

    @pytest.mark.parametrize("deck", ["4x Legal\n4x Not A Card", "★"])
    def test_unrecognized_lines_never_give_a_pass(self, use_cards, deck):
        use_cards(_card("Legal", 2, "Item", True, ["Steel"]))
        duels = build_duels_lookup([{"id": "9-1", "fullName": "Legal", "legality": ["core"]}])
        legality = analyze_deck(deck, duels)["legality"]
        for check in ("core_legal", "max_4_copies", "two_ink_colors_or_fewer", "no_banned_cards"):
            assert legality[check] is None, check

    def test_known_failure_wins_over_unrecognized_lines(self, use_cards):
        use_cards(_card("My Adventure Book", 2, "Item", True, ["Amber"]))
        duels = build_duels_lookup([{"id": "9-1", "fullName": "My Adventure Book", "legality": ["core"]}])
        legality = analyze_deck("5x My Adventure Book\n1x Not A Card", duels)["legality"]
        for check in ("core_legal", "max_4_copies", "no_banned_cards"):
            assert legality[check] is False, check

    def test_unrecognized_lines_do_not_count_toward_60(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        def minimum(deck):
            return analyze_deck(deck)["legality"]["min_60_cards"]
        assert minimum("My Deck\n59 Goofy - Musketeer") is None
        assert minimum("My Deck\n60 Goofy - Musketeer") is True
        assert minimum("My Deck\n40 Goofy - Musketeer") is False

    def test_sideboard_left_out_and_counted(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = analyze_deck("4 Goofy - Musketeer\nSideboard\n2 Goofy - Musketeer")
        assert (result["total_cards"], result["sideboard_cards"]) == (4, 2)

    def test_60_card_minimum(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = analyze_deck("4x Goofy - Musketeer")
        assert result["legality"]["min_60_cards"] is False


# ── combine_deck_lines ────────────────────────────────────────────────────────────

class TestCombineDeckLines:
    def test_combines_duplicate_case_insensitive_lines(self):
        combined, name_by_key = combine_deck_lines([(2, "Goofy - Musketeer"), (2, "goofy - musketeer")])
        assert combined == {"goofy - musketeer": 4}
        assert name_by_key == {"goofy - musketeer": "Goofy - Musketeer"}  # first-seen casing wins

    def test_preserves_insertion_order(self):
        combined, _ = combine_deck_lines([(1, "B"), (1, "A"), (1, "B")])
        assert list(combined.keys()) == ["b", "a"]

    def test_empty_input(self):
        combined, name_by_key = combine_deck_lines([])
        assert combined == {} and name_by_key == {}


# ── what_am_i_missing ───────────────────────────────────────────────────────────

class TestWhatAmIMissing:
    def test_fully_owned_card_has_zero_missing(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = what_am_i_missing("4x Goofy - Musketeer", {"goofy musketeer": 4})
        assert result["entries"] == [{"name": "Goofy - Musketeer", "needed": 4, "owned": 4, "missing": 0}]

    def test_owned_more_than_needed_still_zero_missing(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = what_am_i_missing("2x Goofy - Musketeer", {"goofy musketeer": 6})
        assert result["entries"][0]["missing"] == 0

    def test_partially_owned_reports_missing_count(self, use_cards):
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = what_am_i_missing("4x Goofy - Musketeer", {"goofy musketeer": 1})
        assert result["entries"][0] == {"name": "Goofy - Musketeer", "needed": 4, "owned": 1, "missing": 3}

    def test_not_owned_at_all(self, use_cards):
        use_cards(_card("Elsa - Spirit of Winter", 8, "Character", False, ["Amethyst"]))
        result = what_am_i_missing("2x Elsa - Spirit of Winter", {})
        assert result["entries"][0] == {"name": "Elsa - Spirit of Winter", "needed": 2, "owned": 0, "missing": 2}

    def test_unresolved_card_flagged_separately(self, use_cards):
        use_cards()
        result = what_am_i_missing("3x Totally Fake Card", {})
        assert result["entries"] == []
        assert result["unresolved"] == [{"name": "Totally Fake Card", "qty": 3, "suggestions": []}]

    def test_owned_lookup_uses_resolved_full_name_not_raw_query(self, use_cards):
        # user typed an informal name, but ownership must match the resolved fullName
        use_cards(_card("Goofy - Musketeer", 2, "Character", True, ["Steel"]))
        result = what_am_i_missing("4x goofy musketeer", {"goofy musketeer": 4})
        assert result["entries"][0]["owned"] == 4

    def test_empty_deck_list(self, use_cards):
        fetch = use_cards()
        result = what_am_i_missing("", {})
        assert result == {"entries": [], "unresolved": [], "sideboard_cards": 0}
        fetch.assert_not_called()


class TestReadDeckFile:
    """A file has to give the same deck as its text pasted in."""

    LIST = "4x Elsa - Ice Maker\n3 Goofy - Musketeer\n"

    def _sections(self, tmp_path, text, name="deck.txt"):
        f = tmp_path / name
        f.write_text(text, encoding="utf-8")
        return parse_deck_sections(read_deck_file(str(f)))

    @pytest.mark.parametrize("wrap", ["{}", "# My deck\n\nSome notes.\n\n## Import\n\n```\n{}```\n"])
    def test_sideboard_stays_out_of_the_main_deck(self, tmp_path, wrap):
        text = wrap.format(self.LIST + "\nSideboard\n2x Dale - Ready for His Shot\n")
        main, side = self._sections(tmp_path, text)
        assert main == [(4, "Elsa - Ice Maker"), (3, "Goofy - Musketeer")]
        assert side == [(2, "Dale - Ready for His Shot")]

    @pytest.mark.parametrize("line", [
        "Dale - Ready for His Shot x4", "4× Dale - Ready for His Shot",
        "4xDale - Ready for His Shot", "Dale - Ready for His Shot (4)",
    ])
    @pytest.mark.parametrize("wrap", ["{}", "Import\n```\n{}```\n", "## Notes\n\nIt likes to go wide.\nMulligan hard.\n\n{}"])
    def test_every_quantity_style(self, tmp_path, line, wrap):
        main, _ = self._sections(tmp_path, wrap.format(line + "\n"))
        assert main == [(4, "Dale - Ready for His Shot")]

    @pytest.mark.parametrize("wrap", ["{}", "```\n{}```\n"])
    def test_a_line_without_a_quantity_is_one_copy(self, tmp_path, wrap):
        main, _ = self._sections(tmp_path, wrap.format(self.LIST + "Dale - Ready for His Shot\n"))
        assert main[-1] == (1, "Dale - Ready for His Shot")

    def test_byte_order_mark(self, tmp_path):
        assert self._sections(tmp_path, "\ufeff" + self.LIST)[0][0] == (4, "Elsa - Ice Maker")

    def test_markdown_headings_mark_the_sideboard(self, tmp_path):
        text = f"# My deck\n\nGoes wide.\n\n## Main deck\n{self.LIST}\n## Sideboard\n2x Dale - Ready for His Shot\n"
        main, side = self._sections(tmp_path, text, "deck.md")
        assert sum(q for q, _ in main) == 7
        assert side == [(2, "Dale - Ready for His Shot")]

    def test_other_code_blocks_and_tables_are_ignored(self, tmp_path):
        text = ("# Deck\n\n```sh\nlorcana-mcp serve\n```\n\n| 4x Table Card | 3 |\n\n"
                f"## List\n\n```\n{self.LIST}```\n")
        assert sum(q for q, _ in self._sections(tmp_path, text, "deck.md")[0]) == 7

    def test_prose_is_not_a_deck(self, tmp_path):
        assert self._sections(tmp_path, "# Notes\n\nNothing here yet.\nSoon.\n", "n.md") == ([], [])

    @pytest.mark.parametrize("notes", [
        "**Elsa - Ice Maker (4)**\nGood.", "- Goofy - Musketeer x3", "**Elsa - Ice Maker** (x4)", "Elsa - Ice Maker (4)",
    ])
    def test_notes_that_repeat_a_card_do_not_count_twice(self, tmp_path, notes):
        text = f"# Deck\n\n{self.LIST}\n## Why\n\n{notes}\n"
        assert self._sections(tmp_path, text, "deck.md") == ([(4, "Elsa - Ice Maker"), (3, "Goofy - Musketeer")], [])

    @pytest.mark.parametrize("heading", ["## Import list", "## Characters", "## Main deck (7)", "# Deck"])
    def test_the_next_heading_ends_the_sideboard(self, tmp_path, heading):
        text = f"# Notes\n## Sideboard\n2x Dale - Ready for His Shot\n\n{heading}\n{self.LIST}"
        main, side = self._sections(tmp_path, text, "deck.md")
        assert sum(q for q, _ in main) == 7
        assert side == [(2, "Dale - Ready for His Shot")]

    def test_a_subheading_stays_in_the_sideboard(self, tmp_path):
        text = f"# Deck\n{self.LIST}\n## Sideboard\n### Characters\n2x Dale - Ready for His Shot\n"
        assert self._sections(tmp_path, text, "deck.md")[1] == [(2, "Dale - Ready for His Shot")]

    @pytest.mark.parametrize("junk", [
        "2x Elsa - Ice Maker\n2x Goofy - Musketeer\nfor\n4x Dale - Ready for His Shot\n",
        "3 ink spent\n2 lore\nok\n",
    ])
    def test_a_clean_block_beats_a_mixed_one(self, tmp_path, junk):
        text = f"## Changes\n```\n{junk}```\n\n## Deck\n```\n{self.LIST}```\n"
        assert sum(q for q, _ in self._sections(tmp_path, text, "deck.md")[0]) == 7

    def test_table_rows_are_not_cards(self, tmp_path):
        assert len(self._sections(tmp_path, self.LIST + "| Elsa - Ice Maker | 4 |\n")[0]) == 2
