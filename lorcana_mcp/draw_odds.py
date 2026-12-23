"""Exact draw odds: the chance of seeing a card by a given turn.

The model follows the Comprehensive Rules (version 2.3.0):

- 2.2.1.4: the opening hand is 7 cards.
- 2.2.2: once per game a player may alter it. Any number of cards go to the
  bottom of the deck, the player draws back up to 7, and only then shuffles.
  So the replacements can't be the cards just put back.
- 3.2.3.1: the starting player skips the draw on the first turn of the game.

A "wanted" card is any of the cards asked about. When altering, every wanted
card is kept and up to `mulligan` of the others are put back. Turns are the
player's own turns, and only the normal draw of each turn is counted.
"""
from __future__ import annotations

import re
from fractions import Fraction
from math import comb

from .api import card_full_name, card_key, match_card
from .deck import analyze_deck, read_deck_file

OPENING_HAND = 7
TABLE_TURNS = 8
_TABLE_COPIES = (1, 2, 3, 4)
_MAX_DECK_SIZE = 500


# ── Math ────────────────────────────────────────────────────────────────────────

def _hypergeometric(population: int, wanted: int, drawn: int, hits: int) -> Fraction:
    """P(exactly `hits` wanted cards among `drawn` cards out of `population`)."""
    return Fraction(comb(wanted, hits) * comb(population - wanted, drawn - hits), comb(population, drawn))


def draws_by_turn(turn: int, on_play: bool) -> int:
    """Turn draws made by the end of your turn `turn`'s draw step. Turn 0 is
    the opening hand."""
    return max(turn - 1, 0) if on_play else turn


def probability(deck_size: int, copies: int, min_copies: int = 1, turn: int = 0,
                on_play: bool = True, mulligan: int = 0) -> Fraction:
    """Exact chance of having drawn at least `min_copies` of `copies` wanted
    cards by your turn `turn`, in a deck of `deck_size`."""
    unseen = deck_size - OPENING_HAND
    draws = min(draws_by_turn(turn, on_play), unseen)
    total = Fraction(0)
    for kept in range(min(OPENING_HAND, copies) + 1):
        p_kept = _hypergeometric(deck_size, copies, OPENING_HAND, kept)
        if not p_kept:
            continue
        # The replacements come from the unseen cards, above the ones put back.
        # (A deck too small to supply them all only hands back unwanted cards.)
        replaced = min(mulligan, OPENING_HAND - kept, unseen)
        left = copies - kept
        for new in range(min(replaced, left) + 1):
            p_new = _hypergeometric(unseen, left, replaced, new)
            if not p_new:
                continue
            # After the shuffle the deck holds `unseen` cards again, and the
            # ones put back are all unwanted.
            need = max(min_copies - kept - new, 0)
            p_drawn = sum(_hypergeometric(unseen, left - new, draws, i)
                          for i in range(need, min(draws, left - new) + 1))
            total += p_kept * p_new * p_drawn
    return total


def odds_table(deck_size: int, columns: list[int], min_copies: int,
               on_play: bool, mulligan: int) -> list[dict]:
    """One row for the opening hand and each of turns 1 to 8, with the chance
    for each number of copies in `columns`."""
    return [{
        "turn": turn,
        "draws": min(draws_by_turn(turn, on_play), deck_size - OPENING_HAND),
        "odds": [float(probability(deck_size, k, min_copies, turn, on_play, mulligan)) for k in columns],
    } for turn in range(TABLE_TURNS + 1)]


# ── Finding the wanted cards in a deck ──────────────────────────────────────────

def _character_key(full_name: str) -> str:
    """Key of the name without the subtitle: "Stitch - Rock Star" -> "stitch"."""
    card = match_card(full_name, strict=True).card
    return card_key(card["name"]) if card else ""


def _unknown_name(name: str) -> str | None:
    """A message if `name` isn't a card or character name, else None."""
    match = match_card(name)
    if match.kind in ("exact", "character"):
        return None
    close = [match.card] if match.card else match.suggestions
    hint = "; ".join(card_full_name(c) for c in close[:3])
    return f'Unknown card "{name}".' + (f" Did you mean: {hint}?" if hint else "")


def deck_copies(deck_text: str, names: list[str]) -> dict:
    """Count the wanted cards in a deck list.

    Each name is a card's full name, or a character name that stands for every
    version of that character in the deck. Returns {deck_size, matched:
    [(card name, qty)], absent: [names with no copy], unrecognized: [deck
    lines]}. Raises ValueError with a message for the user.
    """
    deck = analyze_deck(deck_text)
    deck_size = deck["total_cards"] + deck["unresolved_cards"]
    if not deck_size:
        raise ValueError("No cards found in the deck list.")
    entries = [(e["name"], e["qty"], _character_key(e["name"])) for e in deck["entries"]]
    matched: dict[str, int] = {}
    absent = []
    for name in names:
        key = card_key(name)
        hits = ([(n, q) for n, q, _ in entries if card_key(n) == key]
                or [(n, q) for n, q, character in entries if character == key])
        if not hits:
            error = _unknown_name(name)
            if error:
                raise ValueError(error)
            absent.append(name)
        matched.update(hits)
    return {
        "deck_size": deck_size,
        "matched": list(matched.items()),
        "absent": absent,
        "unrecognized": [f"{u['qty']}x {u['name']}" for u in deck["unresolved"]],
    }


# ── The tool ────────────────────────────────────────────────────────────────────

def _split_names(cards: list[str] | str) -> list[str]:
    """Names as a clean list. In a single string they're separated by ";" or
    new lines, since card names can contain commas."""
    if isinstance(cards, str):
        cards = re.split(r"[;\n]", cards)
    return [name.strip() for name in cards if name.strip()]


def _check_arguments(names: list[str], min_copies: int, by_turn: int, mulligan: int) -> None:
    if not names:
        raise ValueError("Give at least one card name in `cards`.")
    if min_copies < 1:
        raise ValueError("`min_copies` must be 1 or more.")
    if by_turn < 0:
        raise ValueError("`by_turn` must be 0 (opening hand) or a turn number.")
    if not 0 <= mulligan <= OPENING_HAND:
        raise ValueError(f"`mulligan` is how many cards you're willing to put back: 0 to {OPENING_HAND}.")


def _count_wanted(names: list[str], deck_text: str, deck_size: int, copies: int) -> dict:
    """The deck size and number of wanted cards, from the deck list if there
    is one, else from `deck_size` and `copies`."""
    if deck_text.strip():
        if copies or deck_size != 60:
            raise ValueError("With a deck, the copies and deck size are counted from it: "
                             "leave out `copies` and `deck_size`.")
        found = deck_copies(deck_text, names)
        found["copies"] = sum(q for _, q in found["matched"])
    else:
        if not 1 <= copies <= deck_size:
            raise ValueError("Without a deck, give `copies` (1 up to the deck size).")
        found = {"deck_size": deck_size, "copies": copies,
                 "matched": [], "absent": [], "unrecognized": []}
    if not OPENING_HAND <= found["deck_size"] <= _MAX_DECK_SIZE:
        raise ValueError(f"The deck has {found['deck_size']} cards. It must have "
                         f"{OPENING_HAND} to {_MAX_DECK_SIZE}.")
    return found


def draw_odds_report(cards: list[str] | str, deck_text: str = "", min_copies: int = 1,
                     by_turn: int = 0, on_play: bool = True, mulligan: int = 0,
                     deck_size: int = 60, copies: int = 0) -> dict:
    """Everything the reply needs, as plain data. Raises ValueError with a
    message for the user."""
    names = _split_names(cards)
    _check_arguments(names, min_copies, by_turn, mulligan)
    report = _count_wanted(names, deck_text, deck_size, copies)
    size, wanted = report["deck_size"], report["copies"]
    columns = sorted({k for k in _TABLE_COPIES + (wanted,) if 0 < k <= size})

    def asked(alter: int) -> float:
        return float(probability(size, wanted, min_copies, by_turn, on_play, alter))

    report.update(
        names=names, min_copies=min_copies, by_turn=by_turn, on_play=on_play, mulligan=mulligan,
        answer=asked(mulligan), answer_without_mulligan=asked(0),
        columns=columns, table=odds_table(size, columns, min_copies, on_play, mulligan),
    )
    return report


def _percent(chance: float) -> str:
    """Two decimals, never rounding a possibility to 0% or 100%."""
    if 0 < chance < 0.00005:
        return "<0.01%"
    if 0.99995 <= chance < 1:
        return ">99.99%"
    return f"{chance * 100:.2f}%"


def _answer_sentence(r: dict) -> str:
    who = "going first" if r["on_play"] else "going second"
    when = f"by your turn {r['by_turn']}" if r["by_turn"] else "in your opening hand"
    alter = f", putting back up to {r['mulligan']}" if r["mulligan"] else ", no mulligan"
    compare = (f" ({_percent(r['answer_without_mulligan'])} with no mulligan)"
               if r["mulligan"] else "")
    return (f"{who.capitalize()}{alter}: **{_percent(r['answer'])}** to have at least "
            f"{r['min_copies']} of {' / '.join(r['names'])} {when}{compare}. "
            f"Copies counted: {r['copies']} in {r['deck_size']} cards.")


def _counted_lines(r: dict) -> list[str]:
    lines = []
    if r["matched"]:
        lines += ["", "Counted from the deck:"] + [f"- {q}x {name}" for name, q in r["matched"]]
    if r["absent"]:
        lines += ["", "Not in the deck: " + ", ".join(r["absent"])]
    if r["unrecognized"]:
        lines += ["", "Unrecognized deck lines (part of the deck size, never counted as wanted): "
                  + ", ".join(r["unrecognized"])]
    if r["min_copies"] > r["copies"]:
        lines += ["", f"The deck has only {r['copies']} wanted, so {r['min_copies']} can't happen."]
    return lines


def _table_lines(r: dict) -> list[str]:
    heads = [f"{k} (yours)" if k == r["copies"] else str(k) for k in r["columns"]]
    lines = ["", f"Chance of at least {r['min_copies']}, by number of copies in the deck:", "",
             "| Your turn | Turn draws | " + " | ".join(heads) + " |",
             "|---" * (len(heads) + 2) + "|"]
    for row in r["table"]:
        cells = [str(row["turn"] or "Opening hand"), str(row["draws"])] + [_percent(p) for p in row["odds"]]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def format_draw_odds(r: dict) -> str:
    alter = (f"To alter it, keep every wanted card, put up to {r['mulligan']} others on the "
             "bottom, draw that many, then shuffle." if r["mulligan"] else "No mulligan.")
    model = (f"Model: {OPENING_HAND}-card opening hand. {alter} "
             "The player going first doesn't draw on turn 1. Only each turn's normal draw is "
             "counted: no card-draw effects, searches or Shift.")
    return "\n".join([_answer_sentence(r)] + _counted_lines(r) + _table_lines(r) + ["", model])


def register(mcp) -> None:
    @mcp.tool()
    def draw_odds(cards: list[str] | str, deck_list: str = "", deck_path: str = "",
                  min_copies: int = 1, by_turn: int = 0, on_play: bool = True,
                  mulligan: int = 0, deck_size: int = 60, copies: int = 0) -> str:
        """
        Use this for "what are the odds I draw X by turn N?", "how many copies
        should I run?" or "can I count on my Shift base early?".

        Exact chance of having at least `min_copies` of the wanted cards, plus
        a table for the opening hand and turns 1-8 with 1 to 4 copies (and the
        deck's own count). Follows the official opening hand, mulligan and
        first-turn rules. Counts only normal turn draws, not card draw or
        searching. Read-only.

        Args:
            cards: One or more card names, counted as interchangeable. With a
                deck, a name without a subtitle ("Stitch") counts every version
                of that character in it. A single string is split on ";".
            deck_list: Deck list text, one "4x Card Name" per line.
            deck_path: Or a path to a deck file.
            min_copies: How many of them you need.
            by_turn: Your own turn number; 0 is the opening hand.
            on_play: True if you go first (no draw on turn 1).
            mulligan: Most other cards you'd put back (0-7). Wanted cards are
                always kept.
            deck_size: Deck size, only without a deck.
            copies: Copies in the deck, only without a deck (required then).
        """
        try:
            if not deck_list.strip() and deck_path.strip():
                deck_list = read_deck_file(deck_path.strip())
                if not deck_list.strip():
                    return f"No deck list found in {deck_path.strip()}."
        except (OSError, UnicodeDecodeError) as e:
            return f"Couldn't read deck_path: {e}"
        try:
            report = draw_odds_report(cards, deck_list, min_copies, by_turn, on_play,
                                      mulligan, deck_size, copies)
        except ValueError as e:
            return f"Error: {e}"
        except OSError as e:
            return f"Error: couldn't load card data: {e}"
        return format_draw_odds(report)
