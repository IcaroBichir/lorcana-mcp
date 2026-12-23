"""Tests for draw_odds.py (card list mocked, no network)."""
from __future__ import annotations

import asyncio
import random
from fractions import Fraction
from itertools import combinations
from math import comb
from unittest.mock import patch

import pytest

from lorcana_mcp.draw_odds import _percent, deck_copies, draw_odds_report, probability
from lorcana_mcp.server import mcp


# ── The rules played out literally, to check the formula against ────────────────

def _enumerate(deck_size, copies, min_copies, turn, on_play, mulligan):
    """Every opening hand, every set of replacements and every later draw.
    Cards 0..copies-1 are the wanted ones."""
    draws = turn - 1 if on_play else turn
    draws = max(draws, 0)
    cards = range(deck_size)
    total = Fraction(0)
    for hand in combinations(cards, 7):
        kept = [c for c in hand if c < copies]
        others = [c for c in hand if c >= copies]
        back = others[:mulligan]
        deck = [c for c in cards if c not in hand]
        # The top of a shuffled deck is equally likely to be any set of cards.
        # Cards put on the bottom are only reached when the rest runs out.
        take = min(len(back), len(deck))
        replacements = list(combinations(deck, take))
        for new in replacements:
            drawn = list(new) + back[:len(back) - take]
            have = kept + [c for c in drawn if c < copies]
            shuffled = [c for c in deck + back if c not in drawn]
            n = min(draws, len(shuffled))
            later = list(combinations(shuffled, n))
            good = sum(len(have) + sum(c < copies for c in got) >= min_copies for got in later)
            total += Fraction(good, len(later) * len(replacements) * comb(deck_size, 7))
    return total


@pytest.mark.parametrize("mulligan", [0, 1, 3, 7])
@pytest.mark.parametrize("on_play", [True, False])
@pytest.mark.parametrize("deck_size, copies, min_copies, turn", [
    (10, 2, 1, 1), (10, 2, 2, 3), (12, 3, 1, 0), (12, 3, 2, 3), (12, 8, 6, 2),
])
def test_matches_brute_force(deck_size, copies, min_copies, turn, on_play, mulligan):
    exact = probability(deck_size, copies, min_copies, turn, on_play, mulligan)
    assert exact == _enumerate(deck_size, copies, min_copies, turn, on_play, mulligan)


def _simulate(copies, min_copies, turn, on_play, mulligan, games):
    rng = random.Random(20261223)
    wins = 0
    for _ in range(games):
        deck = [True] * copies + [False] * (60 - copies)
        rng.shuffle(deck)
        hand, deck = deck[:7], deck[7:]
        back = [c for c in hand if not c][:mulligan]
        if back:
            hand = [c for c in hand if c] + [c for c in hand if not c][mulligan:]
            deck += back                                    # to the bottom
            hand, deck = hand + deck[:len(back)], deck[len(back):]
            rng.shuffle(deck)                               # only now
        hand += deck[:turn - 1 if on_play else turn]
        wins += sum(hand) >= min_copies
    return wins / games


@pytest.mark.parametrize("on_play", [True, False])
@pytest.mark.parametrize("mulligan", [0, 5])
def test_matches_simulation_of_a_60_card_deck(on_play, mulligan):
    games = 100_000
    exact = float(probability(60, 6, 2, 4, on_play, mulligan))
    error = 4 * (exact * (1 - exact) / games) ** 0.5
    assert abs(_simulate(6, 2, 4, on_play, mulligan, games) - exact) < error


def test_three_of_four_copies_in_the_first_14_cards():
    for turn, on_play in ((7, False), (8, True)):
        assert round(float(probability(60, 4, 3, turn, on_play)) * 100, 2) == 3.64


def test_the_starting_player_skips_the_first_draw():
    assert probability(60, 4, turn=1, on_play=True) == probability(60, 4, turn=0)
    assert probability(60, 4, turn=1, on_play=False) == probability(60, 4, turn=2, on_play=True)


def test_putting_more_back_never_hurts():
    for turn in range(9):
        odds = [probability(60, 4, 1, turn, True, m) for m in range(8)]
        assert odds == sorted(odds)


def test_drawing_past_the_end_of_the_deck_finds_everything():
    assert probability(10, 2, 2, 99, True, 7) == 1


# ── Decks and the reply ─────────────────────────────────────────────────────────

def _card(name, version, number, cost=2, kind="Character"):
    return {
        "name": name, "version": version, "fullName": f"{name} - {version}" if version else name,
        "number": number, "setCode": "1", "cost": cost, "color": "Amber", "type": kind,
        "inkwell": True,
    }


_CARDS = [
    _card("Stitch", "Rock Star", 1, cost=6), _card("Stitch", "Protector of Frogs", 2),
    _card("Lilo", "Snow Artist", 3), _card("Lilo & Stitch", "Fun-Loving Friends", 4),
    _card("Elsa", "Spirit of Winter", 5), _card("Chip 'n' Dale", "Recovery Rangers", 7),
    _card("Hamish, Hubert & Harris", "Sneaky Triplets", 8), _card("Malicious, Mean, and Scary", None, 6, cost=1, kind="Action"),
]

_DECK = """4x Stitch - Rock Star
3x Stitch - Protector of Frogs
2x Lilo - Snow Artist
4x Lilo & Stitch - Fun-Loving Friends
4x Malicious, Mean, and Scary
43x Not A Real Card
"""


@pytest.fixture(autouse=True)
def _cards():
    with patch("lorcana_mcp.api.fetch_lorcana_json", return_value=_CARDS), \
            patch("lorcana_mcp.draw_odds.fetch_lorcana_json", return_value=_CARDS):
        yield


def test_a_character_name_counts_every_version():
    found = deck_copies(_DECK, ["stitch", "Lilo - Snow Artist"])
    assert found["deck_size"] == 60
    assert found["matched"] == [
        ("Stitch - Rock Star", 4, 6), ("Stitch - Protector of Frogs", 3, 2),
        ("Lilo & Stitch - Fun-Loving Friends", 4, 2), ("Lilo - Snow Artist", 2, 2),
    ]
    assert found["unrecognized"] == ["43x Not A Real Card"]


def test_a_two_name_card_counts_once_for_both_of_its_names():
    assert draw_odds_report(["Lilo", "Stitch"], _DECK)["copies"] == 13


def test_the_printed_two_name_counts_only_that_card():
    found = deck_copies(_DECK, ["Lilo & Stitch"])
    assert found["matched"] == [("Lilo & Stitch - Fun-Loving Friends", 4, 2)]


@pytest.mark.parametrize("name, card", [
    ("Chip", "Chip 'n' Dale - Recovery Rangers"), ("Dale", "Chip 'n' Dale - Recovery Rangers"),
    ("Hubert", "Hamish, Hubert & Harris - Sneaky Triplets"),
])
def test_other_multi_name_cards(name, card):
    assert deck_copies(f"4x {card}\n56x Filler", [name])["matched"] == [(card, 4, 2)]
    # Not in the deck is not the same as unknown.
    assert deck_copies(_DECK, [name])["absent"] == [name]


def test_a_card_named_twice_is_counted_once():
    report = draw_odds_report(["Stitch", "Stitch - Rock Star"], _DECK)
    assert report["copies"] == 11
    assert report["columns"] == [1, 2, 3, 4, 11]


def test_a_single_string_keeps_the_commas_in_a_name():
    assert draw_odds_report("Malicious, Mean, and Scary; Lilo", _DECK)["copies"] == 10


def test_a_real_card_that_is_not_in_the_deck():
    report = draw_odds_report(["Elsa"], _DECK)
    assert report["copies"] == 0 and report["answer"] == 0
    assert report["absent"] == ["Elsa"]


def test_max_cost_counts_only_the_cheap_versions():
    report = draw_odds_report(["Stitch", "Lilo"], _DECK, max_cost=2)
    assert report["matched"] == [
        ("Stitch - Protector of Frogs", 3, 2), ("Lilo & Stitch - Fun-Loving Friends", 4, 2),
        ("Lilo - Snow Artist", 2, 2),
    ]
    assert report["too_expensive"] == [("Stitch - Rock Star", 4, 6)]
    assert report["copies"] == 9 and report["absent"] == []


def test_max_cost_alone_counts_every_character_up_to_it():
    # The cost-1 Action is left out.
    report = draw_odds_report(deck_text=_DECK, max_cost=2)
    assert [name for name, _, _ in report["matched"]] == [
        "Stitch - Protector of Frogs", "Lilo - Snow Artist",
        "Lilo & Stitch - Fun-Loving Friends",
    ]
    assert report["copies"] == 9 and report["too_expensive"] == []


def test_nothing_cheap_enough():
    report = draw_odds_report(["Stitch"], _DECK, max_cost=1)
    assert report["copies"] == 0 and report["answer"] == 0


def test_reply_uses_a_short_label_for_many_cards():
    reply = _call(deck_list=_DECK, max_cost=2, by_turn=2)
    assert "at least 1 of any character costing 2 or less (3 different cards) by your turn 2." in reply
    assert reply.count("Lilo - Snow Artist") == 1

    names = ["Stitch", "Lilo", "Elsa", "Malicious, Mean, and Scary"]
    reply = _call(cards=names, deck_list=_DECK)
    assert "of any of the named cards (5 different cards) in your opening hand." in reply

    reply = _call(cards=["Stitch"], deck_list=_DECK, max_cost=2)
    assert "of Stitch costing 2 or less in your opening hand." in reply
    assert "Left out, costing more than 2:" in reply and "- 4x Stitch - Rock Star (cost 6)" in reply


def test_an_unknown_card_is_reported():
    with pytest.raises(ValueError, match='Unknown card "Stich - Rock Star".*Stitch - Rock Star'):
        draw_odds_report(["Stich - Rock Star"], _DECK)


@pytest.mark.parametrize("kwargs, message", [
    ({"cards": []}, "give `copies`"),
    ({"cards": ["x"], "copies": 4, "max_cost": 2}, "needs a deck"),
    ({"max_cost": 2}, "needs a deck"),
    ({"deck_text": _DECK}, "at least one card"),
    ({"cards": ["Lilo"], "deck_text": _DECK, "max_cost": -2}, "max_cost"),
    ({"cards": ["x"]}, "give `copies`"),
    ({"cards": ["x"], "copies": 61}, "give `copies`"),
    ({"cards": ["x"], "copies": 4, "deck_size": 6}, "7 to 500"),
    ({"cards": ["x"], "copies": 4, "deck_size": 10_000}, "7 to 500"),
    ({"cards": ["x"], "copies": 4, "mulligan": 8}, "mulligan"),
    ({"cards": ["x"], "copies": 4, "by_turn": -1}, "by_turn"),
    ({"cards": ["x"], "copies": 4, "min_copies": 0}, "min_copies"),
    ({"cards": ["Lilo"], "deck_text": _DECK, "copies": 4}, "leave out"),
    ({"cards": ["Lilo"], "deck_text": "4x Lilo - Snow Artist"}, "has 4 cards"),
])
def test_bad_arguments(kwargs, message):
    with pytest.raises(ValueError, match=message):
        draw_odds_report(**kwargs)


def _call(**arguments) -> str:
    content = asyncio.run(mcp.call_tool("draw_odds", arguments))
    content = content[0] if isinstance(content, tuple) else content
    return content[0].text


def test_tool_reply_from_a_deck_file(tmp_path):
    path = tmp_path / "deck.md"
    path.write_text(f"## Import\n\n```\n{_DECK}```\n", encoding="utf-8")
    before = path.read_bytes()
    reply = _call(cards=["Stitch"], deck_path=str(path), by_turn=2, mulligan=5)
    assert "Going first, assuming you put back every other card, up to 5:" in reply
    assert "Copies counted: 11 in 60 cards." in reply
    assert "- 4x Stitch - Rock Star (cost 6)" in reply
    assert "| Opening hand | 0 |" in reply and "| 8 | 7 |" in reply
    assert "11 (yours)" in reply
    assert path.read_bytes() == before


def test_tool_without_a_deck():
    reply = _call(cards="a four-of", copies=4, by_turn=7, min_copies=3, on_play=False)
    assert "**3.64%**" in reply
    assert "4 (yours)" in reply


def test_names_separated_by_commas_get_a_hint():
    with pytest.raises(ValueError, match='Separate several names with ";"'):
        draw_odds_report("Stitch, Lilo", _DECK)


def test_the_reply_says_what_cannot_happen_and_what_was_left_out():
    reply = _call(cards=["Elsa"], deck_list=_DECK + "Sideboard\n2x Elsa - Spirit of Winter\n")
    assert "Sideboard left out: 2 cards." in reply
    assert "The deck has none of the wanted cards, so 1 can't happen." in reply
    reply = _call(cards=["Lilo - Snow Artist"], deck_list=_DECK, min_copies=3)
    assert "The deck has only 2 of the wanted cards, so 3 can't happen." in reply


def test_deck_list_wins_over_deck_path(tmp_path):
    reply = _call(cards=["Stitch"], deck_list=_DECK, deck_path=str(tmp_path / "missing.md"))
    assert "Copies counted: 11 in 60 cards." in reply


@pytest.mark.parametrize("chance, shown", [
    (Fraction(0), "0.00%"), (Fraction(1), "100.00%"),
    (Fraction(1, 10**9), "<0.01%"), (1 - Fraction(1, 10**20), ">99.99%"),
])
def test_a_possibility_is_never_rounded_away(chance, shown):
    assert _percent(chance) == shown


def test_a_near_certainty_is_not_shown_as_certain():
    reply = _call(copies=42, mulligan=7, on_play=False, by_turn=8)
    assert "**>99.99%**" in reply and "100.00%" not in reply


def test_a_late_turn_gets_its_own_row():
    reply = _call(copies=4, by_turn=12)
    assert "| 12 | 11 |" in reply and "| 9 |" not in reply
    assert "whole deck" not in reply
    assert "drawn the whole deck" in _call(copies=4, by_turn=1_000_000_000)


def test_the_headline_uses_the_mulligan():
    reply = _call(copies=4, by_turn=3, mulligan=7)
    headline = reply.splitlines()[0]
    assert "**71.44%** to have at least 1 of the wanted card by your turn 3 (48.75% with no mulligan)" in headline
    assert "| 3 | 2 | 26.23% | 45.90% | 60.57% | 71.44% |" in reply


def test_tool_reports_a_missing_file(tmp_path):
    assert _call(cards=["Stitch"], deck_path=str(tmp_path / "no.md")).startswith("Couldn't read deck_path")
