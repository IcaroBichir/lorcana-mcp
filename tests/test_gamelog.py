"""Tests for gamelog.py: duels.ink game-log parsing and review tips.

Fixtures are three real duels.ink logs: a win copied with line breaks, a loss
whose copy lost every line break (one long line), and a win that shows both
hands. Card data comes from a small JSON snapshot or the one bundled with the
package, so no network is needed.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

import lorcana_mcp
from lorcana_mcp.deck import read_deck_file
from lorcana_mcp.gamelog import (
    OPP, YOU, analyze_game_log, format_game_review, player_labels,
    split_card_list, split_log_lines,
)

from lorcana_mcp.names import name_key

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def cards():
    return json.loads((FIX / "gamelog_cards.json").read_text())


@pytest.fixture(scope="module")
def win_log():
    return (FIX / "duels_log_win_multiline.txt").read_text()


@pytest.fixture(scope="module")
def loss_log():
    return (FIX / "duels_log_loss_oneline.txt").read_text()


@pytest.fixture(scope="module")
def all_cards():
    """Every card, from the offline snapshot shipped with the package."""
    path = Path(lorcana_mcp.__file__).parent / "data" / "allcards_fallback.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return {c["fullName"]: c for c in json.load(f)["cards"]}


@pytest.fixture(scope="module")
def open_log():
    return (FIX / "duels_log_open_hands_you.txt").read_text()


@pytest.fixture(scope="module")
def open_r(open_log, all_cards):
    return analyze_game_log(open_log, card_index=all_cards)


def turn(r, number):
    return next(t for t in r["turns"] if t.number == number)


def tip(r, start):
    return next((t for t in r["tips"] if t.startswith(f"**{start}")), "")


def replay(cards, *events, side="Your"):
    """Analyze a one-turn log made of the given event lines."""
    return analyze_game_log("\n".join(["--- Turn 1 ---", f"{side} turn begins", *events]), card_index=cards)


class TestSplitting:
    def test_multiline_kept_as_is(self, win_log):
        lines = split_log_lines(win_log)
        assert lines[0].startswith("Your starting hand:")
        assert "--- Turn 1 ---" in lines

    def test_one_line_log_is_split_into_events(self, loss_log):
        assert loss_log.count("\n") <= 1
        lines = split_log_lines(loss_log)
        assert len(lines) > 400
        assert "Grandmother Willow - Ancient Advisor was banished" in lines
        assert "Opponent added Swooping Strike to ink" in lines
        assert "--- Turn 25 ---" in lines

    def test_one_line_split_matches_multiline_split(self, win_log):
        multi = split_log_lines(win_log)
        glued = split_log_lines("".join(multi))
        assert glued == multi

    def test_open_hands_log_splits_the_same_either_way(self, open_log, all_cards):
        multi = split_log_lines(open_log)
        assert split_log_lines("".join(multi), names=all_cards) == multi

    def test_every_card_name_survives_a_one_line_paste(self, all_cards):
        names = list(all_cards)
        assert len(names) > 2500
        for name, neighbour in zip(names, names[1:] + names[:1]):
            events = [
                "--- Turn 1 ---", "Your turn begins", "Draw step",
                f"You drew {name}",
                f"You added {name} to ink",
                f"You played {name} (cost 3)",
                f"You sang Smash with {name}",
                f"{name} was banished",
                f"You chose {name}",
                f"{neighbour} dealt 2 damage to {name}",
                f"{name}'s ABILITY draws a card",
                f"Opponent drew {name}",
                "--- Turn 2 ---", "Opponent's turn begins",
            ]
            assert split_log_lines("".join(events), names=all_cards) == events, name

    def test_awkward_names_replay_the_same_on_one_line(self, all_cards):
        log = "\n".join([
            "--- Turn 1 ---", "Your turn begins", "Ready step: cards readied",
            "You drew Nobody Like U", "You added Nobody Like U to ink",
            "You drew Do You Want to Build A Snowman?", "You added I2I to ink",
            "You played MegaBot (cost 1)", "You played HeiHei - Boat Snack (cost 1)",
            "You quested with HeiHei - Boat Snack (+1 [LORE], 0 -> 1)", "You ended your turn",
        ])
        for text in (log, log.replace("\n", "")):
            t = turn(analyze_game_log(text, card_index=all_cards), 1)
            assert t.inked == ["Nobody Like U", "I2I"]
            assert t.played == [("MegaBot", 1), ("HeiHei - Boat Snack", 1)]
            assert t.quests == [("HeiHei - Boat Snack", 1)]

    def test_opening_quote_not_split(self):
        text = ('--- Turn 1 ---Opponent\'s turn beginsHades - Looking for a Deal\'s WHAT D\'YA SAY? '
                'chose "Let them draw"Opponent drew 2 cards' * 3) + "x" * 400
        lines = split_log_lines(text)
        assert any(l.endswith('chose "Let them draw"') for l in lines)

    def test_mcduck_not_split(self):
        lines = split_log_lines(("--- Turn 1 ---You played Scrooge McDuck - Ghostly Ebenezer (cost 4)" * 5) + "y" * 400)
        assert "You played Scrooge McDuck - Ghostly Ebenezer (cost 4)" in lines

    def test_card_list_with_commas(self, cards):
        known = dict(cards, **{"Malicious, Mean, and Scary": {}})
        assert split_card_list("Rex - Protective Dinosaur, Malicious, Mean, and Scary, RC - Remote-Controlled Car",
                               known) == ["Rex - Protective Dinosaur", "Malicious, Mean, and Scary",
                                          "RC - Remote-Controlled Car"]


@pytest.fixture(scope="module")
def win_r(win_log, cards):
    return analyze_game_log(win_log, card_index=cards)


@pytest.fixture(scope="module")
def loss_r(loss_log, cards):
    return analyze_game_log(loss_log, card_index=cards)


class TestWinGame:
    @pytest.fixture
    def r(self, win_r):
        return win_r

    def test_result_and_lore(self, r):
        s = r["state"]
        assert s.winner == YOU
        assert s.lore == {YOU: 21, OPP: 12}
        assert s.first_player == YOU
        assert s.unparsed == 0

    def test_undo_rolled_back(self, r):
        s = r["state"]
        assert s.undo_count == 2
        t9 = next(t for t in s.turns if t.number == 9)
        assert [c for c, _ in t9.played] == ["Woody - Helping a Friend", "Rex - Protective Dinosaur"]
        t13 = next(t for t in s.turns if t.number == 13)
        assert [c for c, _ in t13.played].count("Piercing Attack") == 1

    def test_mulligan_and_hand(self, r):
        s = r["state"]
        assert s.mulligan[YOU]["out"] == ["Merida - Gifted Archer", "Tod - Nimble Fox"]
        assert s.mulligan[OPP]["count"] == 4

    def test_ink_and_spend(self, r):
        t7 = next(t for t in r["state"].turns if t.number == 7)
        assert t7.ink_after == 4
        assert sum(p for _, p in t7.played) == 3

    def test_unanswered_quester_tip(self, r):
        assert any("Genie - Of the Lamp quested for 6 lore and was never removed" in t for t in r["tips"])

    def test_missed_ink_only_where_meaningful(self, r):
        missed = [t for t in r["tips"] if t.startswith("**Missed ink")]
        assert missed and "T9" in missed[0] and "T15" not in missed[0]

    def test_no_unspent_ink_tip_on_winning_turn(self, r):
        assert not any("T17:" in t for t in r["tips"] if t.startswith("**Unspent ink"))

    def test_opponent_inks(self, r):
        assert set(r["opp_colors"][:2]) == {"Amber", "Emerald"}


class TestLossGame:
    @pytest.fixture
    def r(self, loss_r):
        return loss_r

    def test_result(self, r):
        s = r["state"]
        assert s.winner == OPP
        assert s.lore == {YOU: 16, OPP: 20}
        assert s.first_player == OPP
        assert s.unparsed == 0

    def test_location_lore_counted_for_you(self, r):
        t10 = next(t for t in r["state"].turns if t.number == 10)
        assert t10.lore_after[YOU] == 4

    def test_damage_sweeper_tip(self, r):
        tip = next(t for t in r["tips"] if t.startswith("**Played into their damage removal"))
        assert "Three Arrows (4)" in tip and "Windstorm (2)" in tip

    def test_late_removal_tip(self, r):
        assert any("Demona - Scourge of the Wyvern Clan quested for 10 lore before you removed it (turn 22)" in t
                   for t in r["tips"])

    def test_quest_into_challenge(self, r):
        tip = next(t for t in r["tips"] if t.startswith("**Quested into a challenge"))
        assert "T12 Woody - Jungle Guide" in tip

    def test_no_wrong_ink_archetype_guess(self, r):
        # A guess is fine (DLC London added an Amethyst/Steel list); it must
        # just never come from a different ink pair.
        if r["opp_guess"] is not None:
            assert r["opp_guess"][0].startswith("Amethyst / Steel")
        assert set(r["opp_colors"][:2]) == {"Amethyst", "Steel"}

    def test_rendered_review(self, r):
        out = format_game_review(r)
        assert out.startswith("# Game review — **Loss 16–20**")
        assert "## Tips" in out and "No deck list given" in out


class TestDeck:
    DECK = "\n".join([
        "4x Woody - Waiting for a Friend", "4x Alien - True Believer", "4x Rex - Protective Dinosaur",
        "4x Merida - Defiant Daughter", "1x Gaston - Superior Archer", "4x Woody - Jungle Guide",
        "4x Hamm - Piggy Bank",
    ])

    def test_deck_notes(self, win_log, cards):
        r = analyze_game_log(win_log, deck_text=self.DECK, card_index=cards)
        notes = " ".join(r["deck_notes"])
        assert "Hamm - Piggy Bank" in notes          # 4-of never seen
        assert "Elinor - Renowned Diplomat" in notes  # in the log, not in the list
        assert any("Gaston - Superior Archer (only 1 in the deck)" in t for t in r["tips"])
        assert "No deck list given" not in format_game_review(r)

    @pytest.mark.parametrize("respell", [
        str.lower,
        lambda d: d.replace(" - ", " – "),
        lambda d: d.replace("e", "é"),
    ])
    def test_deck_spelling_does_not_matter(self, win_log, cards, respell):
        exact = analyze_game_log(win_log, deck_text=self.DECK, card_index=cards)
        other = analyze_game_log(win_log, deck_text=respell(self.DECK), card_index=cards)
        assert other["deck_notes"][0] == exact["deck_notes"][0]
        assert name_key(other["deck_notes"][1]) == name_key(exact["deck_notes"][1])
        assert other["tips"] == exact["tips"]

    def test_read_deck_file_skips_retired_blocks(self, tmp_path):
        f = tmp_path / "deck.md"
        f.write_text(
            "# Deck\n\n## Reference list\n\n```\n4x Old Card - A\n```\n\n"
            "## duels.ink Import List\n\n```\n4x Current Card - B\n```\n\n"
            "## v1 Import List (retired)\n\n```\n4x Retired Card - C\n```\n"
        )
        assert read_deck_file(str(f)).strip() == "4x Current Card - B"


def test_not_a_log(cards):
    r = analyze_game_log("hello there", card_index=cards)
    assert "error" in r


def test_deck_counts_reads_odd_names_and_leaves_the_sideboard_out():
    from lorcana_mcp.gamelog import _deck_counts
    counts, names, sideboard = _deck_counts("99 Puppies\n4 Break\nSideboard\n3 Smash", {"99 Puppies": {}, "Break": {}})
    assert {names[key]: n for key, n in counts.items()} == {"99 Puppies": 1, "Break": 4}
    assert sideboard == 3


class TestDiscountedShift:
    def test_paid_ink_and_hand(self, open_r):
        t5 = turn(open_r, 5)
        assert ("Lilo & Stitch - Fun-Loving Friends", 2) in t5.played
        assert sum(p for _, p in t5.played) == t5.ink_after == 3
        assert t5.hand_after["Lilo & Stitch - Fun-Loving Friends"] == 1

    def test_no_false_ink_choice_tip(self, open_r):
        assert not tip(open_r, "Ink choice")

    def test_discount_with_a_reason(self, all_cards):
        r = replay(all_cards, "You shifted Stitch - Rock Star onto Stitch - New Dog (Shift 4 → 3, SOME ABILITY)")
        assert turn(r, 1).played == [("Stitch - Rock Star", 3)]


class TestUndo:
    def test_unmarked_undo_drops_the_undone_quests(self, open_r):
        s = open_r["state"]
        assert (s.undo_count, s.unmarked_undos) == (1, 1)
        assert turn(open_r, 7).quests == [("Lilo & Stitch - Fun-Loving Friends", 3)] * 2
        assert open_r["quests"] == (8, 2)
        assert sum(g for _, side, _, g in s.quest_log if side == YOU) == 20
        assert sum(s.quest_lore_by_card[YOU].values()) == 20

    def test_unmarked_undo_restores_everything_after_the_quest(self, all_cards):
        r = replay(all_cards,
                   "You quested with Stitch - Rock Star (+3 [LORE], 0 -> 3)",
                   "You added Smash to ink",
                   "You played Stitch - New Dog (cost 1)",
                   "You quested with Stitch - Rock Star (+3 [LORE], 0 -> 3)")
        s = r["state"]
        assert turn(r, 1).quests == [("Stitch - Rock Star", 3)]
        assert turn(r, 1).inked == turn(r, 1).played == []
        assert s.ink[YOU] == 0 and s.board[YOU]["Stitch - New Dog"] == 0

    @pytest.mark.parametrize("loss", [
        "Gyro-Evac's ESCAPE each player loses 2 lore",
        "Gyro-Evac's ESCAPE loses 2 [LORE] (2 -> 0)",
        "You lost 2 [LORE]",
        "Gyro-Evac's ESCAPE gives You -2 [LORE] (2 -> 0)",
    ])
    def test_lore_lost_to_a_card_is_not_an_undo(self, all_cards, loss):
        r = replay(all_cards,
                   "You quested with Stitch - Rock Star (+2 [LORE], 0 -> 2)",
                   loss,
                   "You quested with Stitch - New Dog (+1 [LORE], 0 -> 1)")
        assert len(turn(r, 1).quests) == 2
        assert r["state"].undo_count == 0
        assert r["state"].lore[YOU] == 1

    @pytest.mark.parametrize("loss", [
        "Jasmine - Rebellious Princess's YOU'LL NEVER MISS IT loses 1 [LORE] (2 -> 1)",
        "Opponent lost 1 [LORE]",
    ])
    def test_undo_found_when_the_quest_cost_the_opponent_lore(self, all_cards, loss):
        quest = "You quested with Jasmine - Rebellious Princess (+1 [LORE], 0 -> 1)"
        log = "\n".join(["--- Turn 1 ---", "Opponent's turn begins",
                         "Opponent quested with Stitch - Rock Star (+2 [LORE], 0 -> 2)",
                         "--- Turn 2 ---", "Your turn begins", quest, loss, quest, loss])
        r = analyze_game_log(log, card_index=all_cards)
        assert len(turn(r, 2).quests) == 1 and r["state"].undo_count == 1

    def test_unclear_loss_counts_for_both_players(self, all_cards):
        r = replay(all_cards,
                   "You quested with Stitch - Rock Star (+2 [LORE], 0 -> 2)",
                   "Some Card's ABILITY loses 2 [LORE]",
                   "You quested with Stitch - New Dog (+1 [LORE], 0 -> 1)")
        assert r["state"].lore_losses == {YOU: 1, OPP: 1}
        assert r["state"].undo_count == 0

    def test_lower_start_lore_without_a_matching_quest_is_not_an_undo(self, all_cards):
        r = replay(all_cards,
                   "You quested with Stitch - Rock Star (+3 [LORE], 2 -> 5)",
                   "You quested with Stitch - New Dog (+1 [LORE], 4 -> 5)")
        assert len(turn(r, 1).quests) == 2 and r["state"].undo_count == 0

    def test_two_undos_in_a_row(self, all_cards):
        r = replay(all_cards,
                   "You added Smash to ink",
                   "You played Stitch - New Dog (cost 1)",
                   "You took back their action (free undo)",
                   "You took back their action (free undo)")
        assert r["state"].undo_count == 2
        assert r["state"].ink[YOU] == 0 and turn(r, 1).inked == turn(r, 1).played == []

    def test_undo_never_reaches_into_the_previous_turn(self, all_cards):
        r = replay(all_cards,
                   "You added Smash to ink",
                   "--- Turn 2 ---", "Opponent's turn begins",
                   "Opponent took back their action (free undo)")
        assert [t.number for t in r["turns"]] == [1, 2]
        assert r["state"].ink[YOU] == 1


def test_quest_into_challenge_counts_each_lost_copy_once(open_r):
    t = tip(open_r, "Quested into a challenge")
    assert t.startswith("**Quested into a challenge 2×.**")
    assert t.count("T7 Lilo & Stitch") == t.count("T11 Lilo & Stitch") == 1


def test_no_missed_ink_tip_on_the_winning_turn(open_r):
    t = tip(open_r, "Missed ink drops")
    assert "T9 " in t and "T13" not in t


def test_tips_come_whole_and_in_parts(open_r):
    assert open_r["tips"] == [f"{t.fact} {t.advice}" for t in open_r["tip_parts"]]
    quested = next(t for t in open_r["tip_parts"] if t.kind == "quest_into_challenge")
    assert quested.fact.endswith("(+3 lore → killed by Angel - Experiment 624).")
    assert quested.advice.startswith("Questing exerts the character,")


def test_lore_moves_keep_the_logged_scores(open_r):
    assert turn(open_r, 9).lore_moves == [(YOU, 11, 14)]


class TestPlayerNames:
    @pytest.fixture
    def named_log(self):
        """The open-hands log as duels.ink wrote it, with "Player 1"/"Player 2"."""
        return (FIX / "duels_log_open_hands_players.txt").read_text()

    @pytest.fixture(params=["multi-line", "one line"])
    def layout(self, request):
        return (lambda t: t) if request.param == "multi-line" else (lambda t: t.replace("\n", ""))

    def test_true_result(self, open_r):
        s = open_r["state"]
        assert (s.winner, s.lore, s.first_player) == (YOU, {YOU: 20, OPP: 6}, YOU)
        assert len(s.turns) == 13
        assert open_r["quests"] == (8, 2)
        yours, theirs = open_r["challenges"]
        assert sum(c["defender_died"] for c in yours) == 1
        assert sum(c["defender_died"] for c in theirs) == 2
        assert open_r["warnings"] == [] and s.unparsed == 0

    @pytest.mark.parametrize("player", ["1", "Player 1", "player 1"])
    def test_named_log_gives_the_same_review(self, named_log, open_r, all_cards, layout, player):
        r = analyze_game_log(layout(named_log), card_index=all_cards, player=player)
        assert format_game_review(r) == format_game_review(open_r)

    @pytest.mark.parametrize("names", [("Mary Ann", "Ann"), ("James", "xX_LeBron23X_Xx"), ("Stitch", "Lilo"),
                                       ("Ann", "Ann b"), ("Ann b", "Ann"), ("ted", "ed"), ("d", "e")])
    def test_any_pair_of_names(self, named_log, open_r, all_cards, layout, names):
        log = named_log.replace("Player 1", names[0]).replace("Player 2", names[1])
        assert player_labels(layout(log)) == list(names)
        r = analyze_game_log(layout(log), card_index=all_cards, player=names[0].lower())
        assert format_game_review(r) == format_game_review(open_r)

    def test_reviewing_the_other_side(self, named_log, all_cards):
        r = analyze_game_log(named_log, card_index=all_cards, player="2")
        s = r["state"]
        assert (s.winner, s.lore, s.first_player) == (OPP, {YOU: 6, OPP: 20}, OPP)
        assert format_game_review(r).startswith("# Game review — **Loss 6–20**")

    @pytest.mark.parametrize("player", ["", "3", "Bob"])
    def test_asks_which_player_instead_of_guessing(self, named_log, all_cards, player):
        out = format_game_review(analyze_game_log(named_log, card_index=all_cards, player=player))
        assert "Which one were you?" in out and "Tips" not in out
        assert 'player="1" for Player 1 or player="2" for Player 2' in out

    def test_numbers_follow_the_names_not_the_turn_order(self, named_log, all_cards):
        log = named_log.replace("Player 1", "X").replace("Player 2", "Player 1").replace("X", "Player 2")
        r = analyze_game_log(log, card_index=all_cards, player="2")
        assert r["state"].winner == YOU

    def test_exact_name_beats_the_number(self, named_log, all_cards):
        log = named_log.replace("Player 1", "X").replace("Player 2", "1").replace("X", "2")
        assert analyze_game_log(log, card_index=all_cards, player="2")["state"].winner == YOU
        assert analyze_game_log(log, card_index=all_cards, player="1")["state"].winner == OPP
        assert 'player="1" for 1 or player="2" for 2' in analyze_game_log(log, card_index=all_cards)["error"]

    def test_only_the_opponent_is_named(self, open_log, open_r, all_cards):
        log = open_log.replace("Opponent", "Player 2")
        assert format_game_review(analyze_game_log(log, card_index=all_cards)) == format_game_review(open_r)

    def test_player_is_ignored_when_the_log_says_you(self, open_log, open_r, all_cards):
        r = analyze_game_log(open_log, card_index=all_cards, player="2")
        assert format_game_review(r) == format_game_review(open_r)

    def test_warns_about_unknown_turn_owner(self, open_log, all_cards):
        log = open_log.replace("--- Turn 6 ---\nOpponent's turn begins", "--- Turn 6 ---")
        r = analyze_game_log(log, card_index=all_cards)
        assert "whose turn it was on turn(s) 6" in format_game_review(r)

    def test_warns_when_many_lines_are_not_understood(self, open_log, all_cards):
        log = open_log.replace("Draw step", "Draw step\nMystery event\nMystery event\nMystery event")
        assert "lines weren't understood" in format_game_review(analyze_game_log(log, card_index=all_cards))

    def test_no_turn_owner_at_all_is_an_error(self, all_cards):
        assert "Couldn't tell who is playing" in analyze_game_log("--- Turn 1 ---\nfoo", card_index=all_cards)["error"]


def test_tool_asks_for_the_player_and_takes_it(all_cards, monkeypatch):
    from lorcana_mcp import gamelog, server
    monkeypatch.setattr(gamelog, "default_card_index", lambda: all_cards)
    log = (FIX / "duels_log_open_hands_players.txt").read_text()
    assert "Which one were you?" in server.analyze_game_log(log)
    assert "**Win 20–6**" in server.analyze_game_log(log, player="1")


class TestOpponentHand:
    def test_shown_hand_counts_as_seen(self, open_r):
        s = open_r["state"]
        assert s.opp_hand_shown
        assert s.seen_opp["Meilin Lee - Losing Control"] == 1   # only ever in the opening hand
        assert s.seen_opp["Angel - Experiment 624"] == 3        # two in the mulligan, one drawn
        assert s.seen_opp["Chief Powhatan - Protective Leader"] == 1
        out = format_game_review(open_r)
        assert "Meilin Lee - Losing Control" in out and "hand is hidden" not in out

    def test_hidden_hand_still_says_so(self, win_r):
        s = win_r["state"]
        assert not s.opp_hand_shown and s.seen_opp == s.revealed_opp
        out = format_game_review(win_r)
        assert "the opponent's hand is hidden" in out
        assert "×N = times played, inked or discarded" in out

    def test_partly_shown_hand(self, all_cards):
        r = replay(all_cards, "Opponent drew a card", "Opponent drew 2 cards: Smash, Stitch - New Dog",
                   side="Opponent's")
        s = r["state"]
        assert s.drawn[OPP] == 3 and s.opp_hidden_draws == 1
        assert set(s.seen_opp) == {"Smash", "Stitch - New Dog"}
        assert "shows only some of the opponent's hand" in format_game_review(r)
