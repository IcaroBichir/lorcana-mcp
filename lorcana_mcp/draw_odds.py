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

from .api import card_full_name, card_key, fetch_lorcana_json, match_card
from .deck import analyze_deck, read_deck_file
from .names import split_compound_name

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
               on_play: bool, mulligan: int, by_turn: int = 0) -> list[dict]:
    """One row for the opening hand, each of turns 1 to 8 and `by_turn` if
    later, with the exact chance for each number of copies in `columns`."""
    turns = list(range(TABLE_TURNS + 1)) + ([by_turn] if by_turn > TABLE_TURNS else [])
    return [{
        "turn": turn,
        "draws": min(draws_by_turn(turn, on_play), deck_size - OPENING_HAND),
        "odds": [probability(deck_size, k, min_copies, turn, on_play, mulligan) for k in columns],
    } for turn in turns]


# ── Finding the wanted cards in a deck ──────────────────────────────────────────

def _character_names(card: dict) -> set[str]:
    """Keys of the names a card answers to, without the subtitle. A character
    with several names has each of them plus the printed one (Comprehensive
    Rules 5.2.6): "Lilo & Stitch" is also "Lilo" and "Stitch"."""
    printed = card.get("name") or ""
    names = [printed]
    if card.get("type") == "Character":
        parts = split_compound_name(printed)
        if len(parts) > 1:
            # "Hamish, Hubert & Harris" lists its first two with a comma.
            names += [name for part in parts for name in part.split(", ")]
    return {card_key(name) for name in names}


def _deck_card_names(full_name: str) -> set[str]:
    card = match_card(full_name, strict=True).card
    return _character_names(card) if card else set()


def _unknown_name(name: str) -> str | None:
    """A message if `name` isn't a card or character name, else None."""
    match = match_card(name)
    if match.kind in ("exact", "character"):
        return None
    if any(card_key(name) in _character_names(c) for c in fetch_lorcana_json()):
        return None
    close = [match.card] if match.card else match.suggestions
    hint = "; ".join(card_full_name(c) for c in close[:3])
    message = f'Unknown card "{name}".' + (f" Did you mean: {hint}?" if hint else "")
    return message + (' Separate several names with ";".' if "," in name else "")


def _named_cards(entries: list[dict], names: list[str]) -> tuple[list[dict], list[str]]:
    """(deck cards the names refer to, names with no copy in the deck)."""
    matched: dict[str, dict] = {}
    absent = []
    for name in names:
        key = card_key(name)
        hits = ([e for e in entries if card_key(e["name"]) == key]
                or [e for e in entries if key in _deck_card_names(e["name"])])
        if not hits:
            error = _unknown_name(name)
            if error:
                raise ValueError(error)
            absent.append(name)
        matched.update({e["name"]: e for e in hits})
    return list(matched.values()), absent


def deck_copies(deck_text: str, names: list[str], max_cost: int = -1) -> dict:
    """Count the wanted cards in a deck list.

    Each name is a card's full name, or a character name that stands for every
    version of that character in the deck. `max_cost` (-1 for none) leaves out
    cards that cost more; with no names it means every character up to it.
    Returns {deck_size, matched: [(card name, qty, cost)], too_expensive: the
    same for named cards left out, absent: [names with no copy], unrecognized:
    [deck lines], sideboard_cards: how many were left out}. Raises ValueError with a message for the user.
    """
    deck = analyze_deck(deck_text)
    deck_size = deck["total_cards"] + deck["unresolved_cards"]
    if not deck_size:
        raise ValueError("No cards found in the deck list.")
    if names:
        wanted, absent = _named_cards(deck["entries"], names)
    else:
        wanted, absent = [e for e in deck["entries"] if e["type"] == "Character"], []
    matched, too_expensive = [], []
    for e in wanted:
        fits = max_cost < 0 or (isinstance(e["cost"], int) and e["cost"] <= max_cost)
        (matched if fits else too_expensive).append((e["name"], e["qty"], e["cost"]))
    return {
        "deck_size": deck_size,
        "matched": matched,
        # With no names, the characters above the limit aren't worth listing.
        "too_expensive": too_expensive if names else [],
        "absent": absent,
        "unrecognized": [f"{u['qty']}x {u['name']}" for u in deck["unresolved"]],
        "sideboard_cards": deck["sideboard_cards"],
    }


# ── The tool ────────────────────────────────────────────────────────────────────

def _split_names(cards: list[str] | str) -> list[str]:
    """Names as a clean list. In a single string they're separated by ";" or
    new lines, since card names can contain commas."""
    if isinstance(cards, str):
        cards = re.split(r"[;\n]", cards)
    return [name.strip() for name in cards if name.strip()]


def _check_arguments(min_copies: int, by_turn: int, mulligan: int, max_cost: int) -> None:
    if max_cost < -1:
        raise ValueError("`max_cost` must be 0 or more, or -1 for no limit.")
    if min_copies < 1:
        raise ValueError("`min_copies` must be 1 or more.")
    if by_turn < 0:
        raise ValueError("`by_turn` must be 0 (opening hand) or a turn number.")
    if not 0 <= mulligan <= OPENING_HAND:
        raise ValueError(f"`mulligan` is how many cards you're willing to put back: 0 to {OPENING_HAND}.")


def _count_wanted(names: list[str], deck_text: str, deck_size: int, copies: int,
                  max_cost: int) -> dict:
    """The deck size and number of wanted cards, from the deck list if there
    is one, else from `deck_size` and `copies`."""
    if deck_text.strip():
        if not names and max_cost < 0:
            raise ValueError("Give at least one card name in `cards`, or `max_cost`.")
        if copies or deck_size != 60:
            raise ValueError("With a deck, the copies and deck size are counted from it: "
                             "leave out `copies` and `deck_size`.")
        found = deck_copies(deck_text, names, max_cost)
        found["copies"] = sum(q for _, q, _ in found["matched"])
    else:
        if max_cost >= 0:
            raise ValueError("`max_cost` needs a deck (`deck_list` or `deck_path`) "
                             "to know what each card costs.")
        if not 1 <= copies <= deck_size:
            raise ValueError("Without a deck, give `copies` (1 up to the deck size).")
        found = {"deck_size": deck_size, "copies": copies,
                 "matched": [], "too_expensive": [], "absent": [], "unrecognized": [],
                 "sideboard_cards": 0}
    if not OPENING_HAND <= found["deck_size"] <= _MAX_DECK_SIZE:
        raise ValueError(f"The deck has {found['deck_size']} cards. It must have "
                         f"{OPENING_HAND} to {_MAX_DECK_SIZE}.")
    return found


def draw_odds_report(cards: list[str] | str = "", deck_text: str = "", min_copies: int = 1,
                     by_turn: int = 0, on_play: bool = True, mulligan: int = 0,
                     deck_size: int = 60, copies: int = 0, max_cost: int = -1) -> dict:
    """Everything the reply needs, as plain data. Raises ValueError with a
    message for the user."""
    names = _split_names(cards)
    _check_arguments(min_copies, by_turn, mulligan, max_cost)
    report = _count_wanted(names, deck_text, deck_size, copies, max_cost)
    size, wanted = report["deck_size"], report["copies"]
    columns = sorted({k for k in _TABLE_COPIES + (wanted,) if 0 < k <= size})

    def asked(alter: int) -> Fraction:
        return probability(size, wanted, min_copies, by_turn, on_play, alter)

    report.update(
        names=names, max_cost=max_cost, min_copies=min_copies, by_turn=by_turn, on_play=on_play, mulligan=mulligan,
        answer=asked(mulligan), answer_without_mulligan=asked(0),
        columns=columns, table=odds_table(size, columns, min_copies, on_play, mulligan, by_turn),
    )
    return report


def _percent(chance: Fraction) -> str:
    """Two decimals, never rounding a possibility to 0% or 100%."""
    if 0 < chance < 0.00005:
        return "<0.01%"
    if 0.99995 <= chance < 1:
        return ">99.99%"
    return f"{float(chance) * 100:.2f}%"


_MAX_NAMES_IN_SENTENCE = 3


def _card_count(n: int) -> str:
    """Different cards, as opposed to copies of them."""
    return "1 card" if n == 1 else f"{n} different cards"


def _wanted_label(r: dict) -> str:
    """What was asked about, short enough for one sentence."""
    limit = f" costing {r['max_cost']} or less" if r["max_cost"] >= 0 else ""
    if not r["names"]:
        if r["max_cost"] < 0:
            return "the wanted card"
        return f"any character{limit} ({_card_count(len(r['matched']))})"
    if len(r["names"]) <= _MAX_NAMES_IN_SENTENCE:
        return " / ".join(r["names"]) + limit
    if r["matched"]:
        return f"any of the named cards{limit} ({_card_count(len(r['matched']))})"
    return f"any of {len(r['names'])} names{limit}"


def _answer_sentence(r: dict) -> str:
    who = "going first" if r["on_play"] else "going second"
    when = f"by your turn {r['by_turn']}" if r["by_turn"] else "in your opening hand"
    alter = (f", assuming you put back every other card, up to {r['mulligan']}"
             if r["mulligan"] else ", no mulligan")
    compare = (f" ({_percent(r['answer_without_mulligan'])} with no mulligan)"
               if r["mulligan"] else "")
    return (f"{who.capitalize()}{alter}: **{_percent(r['answer'])}** to have at least "
            f"{r['min_copies']} of {_wanted_label(r)} {when}{compare}. "
            f"Copies counted: {r['copies']} in {r['deck_size']} cards.")


def _card_lines(title: str, cards: list[tuple]) -> list[str]:
    if not cards:
        return []
    return ["", title] + [f"- {qty}x {name} (cost {cost})" for name, qty, cost in cards]


def _counted_lines(r: dict) -> list[str]:
    lines = _card_lines("Counted from the deck:", r["matched"])
    lines += _card_lines(f"Left out, costing more than {r['max_cost']}:", r["too_expensive"])
    if r["absent"]:
        lines += ["", "Not in the deck: " + ", ".join(r["absent"])]
    if r["unrecognized"]:
        lines += ["", "Unrecognized deck lines (part of the deck size, never counted as wanted): "
                  + ", ".join(r["unrecognized"])]
    if r["sideboard_cards"]:
        lines += ["", f"Sideboard left out: {r['sideboard_cards']} cards."]
    if r["min_copies"] > r["copies"]:
        has = f"only {r['copies']}" if r["copies"] else "none"
        lines += ["", f"The deck has {has} of the wanted cards, so {r['min_copies']} can't happen."]
    unseen = r["deck_size"] - OPENING_HAND
    if draws_by_turn(r["by_turn"], r["on_play"]) > unseen:
        lines += ["", f"By turn {r['by_turn']} you'd have drawn the whole deck."]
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
    alter = (f"To alter it, keep every wanted card, put every other card (up to {r['mulligan']}) "
             "on the bottom, draw that many, then shuffle." if r["mulligan"] else "No mulligan.")
    model = (f"Model: {OPENING_HAND}-card opening hand. {alter} "
             "The player going first doesn't draw on turn 1. Only each turn's normal draw is "
             "counted: no card-draw effects, searches or Shift.")
    return "\n".join([_answer_sentence(r)] + _counted_lines(r) + _table_lines(r) + ["", model])


def register(mcp) -> None:
    @mcp.tool()
    def draw_odds(cards: list[str] | str = "", deck_list: str = "", deck_path: str = "",
                  min_copies: int = 1, by_turn: int = 0, on_play: bool = True,
                  mulligan: int = 0, deck_size: int = 60, copies: int = 0,
                  max_cost: int = -1) -> str:
        """
        Use this for "what are the odds I draw X by turn N?", "how many copies
        should I run?", "can I count on my Shift base?" or "do I have a turn-2
        play?".

        Exact chance of at least `min_copies` of the wanted cards, plus a table
        by turn for 1 to 4 copies and the deck's own count. Follows the official
        opening hand, mulligan and first-turn rules. Counts only normal turn
        draws. Read-only.

        Args:
            cards: Card names, counted as interchangeable; a single string is
                split on ";". With a deck, "Stitch" counts every Stitch in it,
                "Lilo & Stitch" included. Optional with max_cost or no deck.
            deck_list: Deck list text, one "4x Card Name" per line.
            deck_path: Or a path to a deck file.
            min_copies: How many of them you need.
            by_turn: Your own turn number; 0 is the opening hand.
            on_play: True if you go first (no draw on turn 1).
            mulligan: Assume up to this many unwanted cards are put back (0-7).
            deck_size: Only without a deck.
            copies: Only without a deck, and required then.
            max_cost: Only cards costing this or less (-1: no limit). Needs a
                deck. Use it for a Shift base or an early play.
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
                                      mulligan, deck_size, copies, max_cost)
        except ValueError as e:
            return f"Error: {e}"
        except OSError as e:
            return f"Error: couldn't load card data: {e}"
        return format_draw_odds(report)
