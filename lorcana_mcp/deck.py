"""Deck list parsing and analysis: curve, color split, legality, lore estimate."""
from __future__ import annotations

import re
from collections.abc import Callable

from .api import (
    _card_colors, card_full_name, card_key, is_banned, is_card_name,
    is_quest_only_card, legal_formats, lj_card_format_legal, match_card, max_copies,
)
from .names import name_key

# "4x Name", "4xName", "4 x Name", "4× Name", "4 Name". The x needs a digit
# right before it or a space after it, so "4 Xerxes" keeps its X.
_QTY_FIRST_RE = re.compile(r"^(\d+)(?:[xX×]\s*|\s+[xX]\s+|\s*×\s*|\s+)(\S.*)$")
# "Name x4", "Name x 4", "Name ×4"
_QTY_LAST_RE = re.compile(r"^(.*\S)(?:\s+[xX]|\s*×)\s*(\d+)$")
_HEADER_WORDS = frozenset(
    "character characters action actions song songs item items location locations "
    "deck decklist main mainboard sideboard maybeboard total card cards and".split()
)
_COST_BRACKETS = [(1, 2, "1-2"), (3, 4, "3-4"), (5, 6, "5-6"), (7, None, "7+")]


def _is_section_header(name: str) -> bool:
    """True for a plain heading such as "Characters (24)" or "Actions & Songs:"."""
    words = [w for w in name_key(name).split() if not w.isdigit()]
    return bool(words) and all(w in _HEADER_WORDS for w in words)


def _quantity_splits(line: str) -> list[tuple[int, str]]:
    """Every way to read a line as (quantity, name), most likely first."""
    splits = []
    m = _QTY_FIRST_RE.match(line)
    if m:
        splits.append((int(m.group(1)), m.group(2).strip()))
    m = _QTY_LAST_RE.match(line)
    if m:
        splits.append((int(m.group(2)), m.group(1).strip()))
    return splits


def _parse_line(line: str, is_name: Callable[[str], bool] | None) -> tuple[int, str]:
    """(quantity, name) for one line. A reading whose name is a real card wins."""
    readings = _quantity_splits(line)
    if not readings:
        return 1, line
    if is_name:
        for qty, name in [(1, line), *readings]:
            if is_name(name):
                return qty, name
    return readings[0]


def parse_deck_list(
    text: str, is_name: Callable[[str], bool] | None = None,
) -> list[tuple[int, str]]:
    """Parse a raw deck list into (quantity, card_name) pairs.

    Accepts "4x Card Name", "4xCard Name", "4× Card Name", "4 Card Name",
    "Card Name x4", and "Card Name" (implicit qty 1). Skips blank lines, lines
    starting with "#" or "//", and plain section headers ("Characters (24)").

    `is_name` tells whether some text is a real card name. Pass it so a card
    such as "99 Puppies" isn't read as 99 copies of "Puppies".
    """
    entries: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        qty, name = _parse_line(line, is_name)
        if not _is_section_header(name):
            entries.append((qty, name))
    return entries


def _cost_bracket(cost: int) -> str:
    for lo, hi, label in _COST_BRACKETS:
        if hi is None:
            if cost >= lo:
                return label
        elif lo <= cost <= hi:
            return label
    return "7+"


def _card_type_display(card: dict) -> str:
    ctype = card.get("type", "")
    if ctype == "Action" and "Song" in (card.get("subtypes") or []):
        return "Action - Song"
    return ctype


def combine_deck_lines(parsed: list[tuple[int, str]]) -> tuple[dict[str, int], dict[str, str]]:
    """Combine duplicate deck-list lines (case-insensitive) into total quantities.

    Returns (qty_by_key, display_name_by_key), keyed by lowercased card name.
    Dict insertion order is preserved, so callers can iterate in original
    deck-list order.
    """
    combined: dict[str, int] = {}
    name_by_key: dict[str, str] = {}
    for qty, name in parsed:
        key = name.strip().lower()
        if key not in combined:
            combined[key] = 0
            name_by_key[key] = name.strip()
        combined[key] += qty
    return combined, name_by_key


def _resolve_deck(deck_text: str) -> tuple[list[tuple[dict, int]], list[dict]]:
    """Match every deck line to a card.

    Returns ([(card, qty)], unresolved). Lines that name the same card are
    added together. Only exact names count (see match_card's strict mode);
    everything else is returned as {"name", "qty", "suggestions"}, where
    suggestions holds up to 3 full names.
    """
    combined, name_by_key = combine_deck_lines(parse_deck_list(deck_text, is_card_name))
    resolved: dict[str, list] = {}
    unresolved: list[dict] = []
    for key, qty in combined.items():
        match = match_card(name_by_key[key], strict=True)
        if match.card is None:
            unresolved.append({
                "name": name_by_key[key],
                "qty": qty,
                "suggestions": [card_full_name(c) for c in match.suggestions],
            })
            continue
        resolved.setdefault(card_key(card_full_name(match.card)), [match.card, 0])[1] += qty
    return [(card, qty) for card, qty in resolved.values()], unresolved


def _core_check(cards: list[dict], duels_lookup: dict | None) -> dict:
    """Which cards are legal in Core today. `core_legal` is None when that
    can't be fully confirmed: no legality data, or a card duels.ink doesn't list."""
    if not duels_lookup:
        return {"core_checked": False, "core_legal": None, "not_core_legal": [], "core_unknown": []}
    illegal, unknown = [], []
    for card in cards:
        if lj_card_format_legal(card, "core", duels_lookup):
            continue
        name = card_full_name(card)
        known = legal_formats(card, duels_lookup) is not None
        if known or is_quest_only_card(card) or is_banned(name, "core"):
            illegal.append(name)
        else:
            unknown.append(name)
    return {
        "core_checked": True,
        "core_legal": False if illegal else (None if unknown else True),
        "not_core_legal": illegal,
        "core_unknown": unknown,
    }


def analyze_deck(deck_text: str, duels_lookup: dict | None = None) -> dict:
    """
    Analyze a raw deck list and return curve, composition, and legality stats.

    duels_lookup (api.build_duels_lookup) is needed for the Core legality check;
    without it `core_checked` is False and `core_legal` is None.

    Returns a dict with keys: total_cards, unique_cards, curve (dict bracket->qty),
    inkable_count, uninkable_count, color_counts (dict color->qty),
    type_counts (dict type->qty), lore_per_turn, legality (dict of checks),
    unresolved (list of {name, qty, suggestions}), entries (list of resolved
    card rows). total_cards and unique_cards include unresolved lines; the
    other stats don't.
    """
    resolved, unresolved = _resolve_deck(deck_text)

    total_cards = sum(q for _, q in resolved) + sum(u["qty"] for u in unresolved)
    unique_cards = len(resolved) + len(unresolved)

    curve: dict[str, int] = {"1-2": 0, "3-4": 0, "5-6": 0, "7+": 0}
    inkable_count = 0
    uninkable_count = 0
    color_counts: dict[str, int] = {}
    type_counts: dict[str, int] = {}
    lore_per_turn = 0
    over_limit: list[tuple[str, int]] = []
    copy_limits: dict[str, int] = {}
    entries: list[dict] = []
    all_colors: set[str] = set()
    banned: list[str] = []

    for card, qty in resolved:
        name = card_full_name(card)
        limit = max_copies(card)
        if limit is not None and qty > limit:
            over_limit.append((name, qty))
            copy_limits[name] = limit
        if is_banned(name, "core"):
            banned.append(name)

        cost = card.get("cost")
        inkwell = bool(card.get("inkwell"))
        ctype = _card_type_display(card)
        colors = _card_colors(card)
        lore = card.get("lore")

        if isinstance(cost, int):
            curve[_cost_bracket(cost)] += qty
        if inkwell:
            inkable_count += qty
        else:
            uninkable_count += qty

        color_key = "/".join(colors) if colors else "Unknown"
        color_counts[color_key] = color_counts.get(color_key, 0) + qty
        all_colors.update(colors)

        type_counts[ctype] = type_counts.get(ctype, 0) + qty

        if card.get("type") == "Character" and isinstance(lore, int):
            lore_per_turn += lore * qty

        entries.append({
            "name": name,
            "qty": qty,
            "cost": cost,
            "type": ctype,
            "inkwell": inkwell,
            "colors": colors,
        })

    legality = {
        "min_60_cards": total_cards >= 60,
        "max_4_copies": not over_limit,
        "over_limit_cards": over_limit,
        "copy_limits": copy_limits,
        "two_ink_colors_or_fewer": len(all_colors) <= 2,
        "ink_colors_used": sorted(all_colors),
        "no_banned_cards": not banned,
        "banned_cards": banned,
        **_core_check([card for card, _ in resolved], duels_lookup),
    }

    return {
        "total_cards": total_cards,
        "unique_cards": unique_cards,
        "curve": curve,
        "inkable_count": inkable_count,
        "uninkable_count": uninkable_count,
        "color_counts": color_counts,
        "type_counts": type_counts,
        "lore_per_turn": lore_per_turn,
        "legality": legality,
        "unresolved": unresolved,
        "entries": entries,
    }


def what_am_i_missing(deck_text: str, owned_counts: dict[str, int]) -> dict:
    """
    Compare a deck list against owned card quantities.

    owned_counts maps a lowercased card fullName to total copies owned (see
    server._load_owned_counts). Pricing isn't computed here — this stays
    price-free so it's easily testable; the caller cross-references missing
    entries against live prices.

    Returns a dict with keys: entries (list of {name, needed, owned, missing}),
    unresolved (list of {name, qty, suggestions}).
    """
    resolved, unresolved = _resolve_deck(deck_text)
    entries: list[dict] = []
    for card, needed in resolved:
        name = card_full_name(card)
        owned = owned_counts.get(name.lower(), 0)
        entries.append({
            "name": name,
            "needed": needed,
            "owned": owned,
            "missing": max(needed - owned, 0),
        })
    return {"entries": entries, "unresolved": unresolved}
