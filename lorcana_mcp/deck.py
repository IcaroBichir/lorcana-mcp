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
# "Name (4)", "Name (x4)", "Name [4x]"
_QTY_BRACKET_RE = re.compile(r"^(.*\S)\s*[(\[]\s*[xX×]?\s*(\d{1,2})\s*[xX×]?\s*[)\]]$")
# A set tag after the name: "[Whispers in the Well]", "[WHI] 133", "(WHI) 133".
_SET_TAG_RE = re.compile(
    r"(?<=\S)\s*(?:\[(?!\s*[xX×]?\s*\d+\s*[xX×]?\s*\])[^\]]*\](?:\s*#?\d+(?:/\d+)?)?"
    r"|\((?=[A-Za-z0-9]*[A-Za-wyzA-WYZ])[A-Za-z0-9]{2,5}\)\s*#?\d+(?:/\d+)?)$"
)
# A note after the name: "Name # maybe 3", "Name // from a friend". "#133" isn't one.
_COMMENT_RE = re.compile(r"\s+(?:#(?!\d)|//).*$")
_INVISIBLE_RE = re.compile("[\ufeff\u200b]")

_SIDEBOARD_WORDS = frozenset({"sideboard", "maybeboard"})
_MAIN_DECK_WORDS = frozenset({"main", "mainboard", "deck", "decklist"})
_HEADER_WORDS = _SIDEBOARD_WORDS | _MAIN_DECK_WORDS | frozenset(
    "character characters action actions song songs item items location locations total cards and".split()
)
_COST_BRACKETS = [(1, 2, "1-2"), (3, 4, "3-4"), (5, 6, "5-6"), (7, None, "7+")]


def _header_words(name: str) -> set[str]:
    """The words of a plain heading such as "Characters (24)" or "Actions &
    Songs:", or an empty set if this isn't one."""
    words = {w for w in name_key(name).split() if not w.isdigit()}
    return words if words <= _HEADER_WORDS else set()


def _clean_line(line: str) -> str:
    """The line without invisible characters, a trailing note or a set tag."""
    line = _INVISIBLE_RE.sub("", line).strip()
    return _SET_TAG_RE.sub("", _COMMENT_RE.sub("", line))


def _quantity_splits(line: str) -> list[tuple[int, str]]:
    """Every way to read a line as (quantity, name), most likely first."""
    splits = []
    m = _QTY_FIRST_RE.match(line)
    if m:
        splits.append((int(m.group(1)), m.group(2)))
    m = _QTY_LAST_RE.match(line) or _QTY_BRACKET_RE.match(line)
    if m:
        splits.append((int(m.group(2)), m.group(1)))
    return [(qty, _SET_TAG_RE.sub("", name.strip())) for qty, name in splits]


def _parse_line(line: str, is_name: Callable[[str], bool] | None) -> tuple[int, str]:
    """(quantity, name) for one line. A reading whose name is a real card wins."""
    readings = _quantity_splits(line)
    if not readings:
        return 1, line
    if is_name:
        # is_name ignores a trailing "(...)", so a bracketed quantity has to be
        # read as one before the whole line is tried as a name.
        whole = [] if _QTY_BRACKET_RE.match(line) else [(1, line)]
        for qty, name in whole + readings:
            if is_name(name):
                return qty, name
    return readings[0]


def parse_deck_sections(
    text: str, is_name: Callable[[str], bool] | None = None,
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Parse a raw deck list into (main deck, sideboard), each a list of
    (quantity, card_name) pairs.

    Accepts "4x Card Name", "4xCard Name", "4× Card Name", "4 Card Name",
    "Card Name x4", "Card Name (4)", and "Card Name" (implicit qty 1). Set tags
    after the name ("[WHI] 133", "(WHI) 133", "[Fabled]") and trailing
    "# note" or "// note" comments are dropped. Skips blank lines, lines
    starting with "#" or "//", lines with quantity 0, and plain section headers
    ("Characters (24)"). Cards under a Sideboard or Maybeboard header go to the
    sideboard, until a main-deck header.

    `is_name` tells whether some text is a real card name. Pass it so a card
    such as "99 Puppies" isn't read as 99 copies of "Puppies".
    """
    main: list[tuple[int, str]] = []
    side: list[tuple[int, str]] = []
    section = main
    for raw_line in text.splitlines():
        line = _clean_line(raw_line)
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        qty, name = _parse_line(line, is_name)
        header = _header_words(name)
        if header & _SIDEBOARD_WORDS:
            section = side
        elif header & _MAIN_DECK_WORDS:
            section = main
        if not header and qty > 0:
            section.append((qty, name))
    return main, side


def parse_deck_list(
    text: str, is_name: Callable[[str], bool] | None = None,
) -> list[tuple[int, str]]:
    """The main deck of a raw deck list as (quantity, card_name) pairs. See
    parse_deck_sections for the accepted formats."""
    return parse_deck_sections(text, is_name)[0]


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


def _resolve_deck(deck_text: str) -> tuple[list[tuple[dict, int]], list[dict], int]:
    """Match every main-deck line to a card.

    Returns ([(card, qty)], unresolved, sideboard card count). Lines that name the same card are
    added together. Only exact names count (see match_card's strict mode);
    everything else is returned as {"name", "qty", "suggestions"}, where
    suggestions holds up to 3 full names.
    """
    main, side = parse_deck_sections(deck_text, is_card_name)
    combined, name_by_key = combine_deck_lines(main)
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
    return [(card, qty) for card, qty in resolved.values()], unresolved, sum(q for q, _ in side)


def _verdict(ok: bool, complete: bool) -> bool | None:
    """A check's result: False if it failed on the cards we know, None if it
    didn't but some lines are unknown, True only when everything was checked."""
    return False if not ok else (True if complete else None)


def _core_check(cards: list[dict], duels_lookup: dict | None, complete: bool) -> dict:
    """Which cards are legal in Core today. `core_legal` is None when that
    can't be fully confirmed: no legality data, a card duels.ink doesn't list,
    or deck lines that weren't recognized (`complete` is False)."""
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
        "core_legal": _verdict(not illegal, complete and not unknown),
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
    entries (list of resolved card rows), unresolved (list of {name, qty,
    suggestions}), unresolved_cards and sideboard_cards (card counts). Nothing
    but the last three includes unresolved lines or the sideboard.

    Each legality check is True, False, or None when it can't be confirmed
    because some lines weren't recognized.
    """
    resolved, unresolved, sideboard_cards = _resolve_deck(deck_text)
    complete = bool(resolved) and not unresolved

    total_cards = sum(q for _, q in resolved)
    unresolved_cards = sum(u["qty"] for u in unresolved)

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
        # Enough unrecognized cards could still make a legal 60.
        "min_60_cards": total_cards >= 60 or (None if total_cards + unresolved_cards >= 60 else False),
        "max_4_copies": _verdict(not over_limit, complete),
        "over_limit_cards": over_limit,
        "copy_limits": copy_limits,
        "two_ink_colors_or_fewer": _verdict(len(all_colors) <= 2, complete),
        "ink_colors_used": sorted(all_colors),
        "no_banned_cards": _verdict(not banned, complete),
        "banned_cards": banned,
        **_core_check([card for card, _ in resolved], duels_lookup, complete),
    }

    return {
        "total_cards": total_cards,
        "unique_cards": len(resolved),
        "curve": curve,
        "inkable_count": inkable_count,
        "uninkable_count": uninkable_count,
        "color_counts": color_counts,
        "type_counts": type_counts,
        "lore_per_turn": lore_per_turn,
        "legality": legality,
        "unresolved": unresolved,
        "unresolved_cards": unresolved_cards,
        "sideboard_cards": sideboard_cards,
        "entries": entries,
    }


def what_am_i_missing(deck_text: str, owned_counts: dict[str, int]) -> dict:
    """
    Compare a deck list against owned card quantities.

    owned_counts maps api.card_key(card name) to total copies owned (see
    collection.load_owned_counts). Pricing isn't computed here — this stays
    price-free so it's easily testable; the caller cross-references missing
    entries against live prices.

    Returns a dict with keys: entries (list of {name, needed, owned, missing}),
    unresolved (list of {name, qty, suggestions}), sideboard_cards (count of
    cards left out because they're under a Sideboard/Maybeboard header).
    """
    resolved, unresolved, sideboard_cards = _resolve_deck(deck_text)
    entries: list[dict] = []
    for card, needed in resolved:
        name = card_full_name(card)
        owned = owned_counts.get(card_key(name), 0)
        entries.append({
            "name": name,
            "needed": needed,
            "owned": owned,
            "missing": max(needed - owned, 0),
        })
    return {"entries": entries, "unresolved": unresolved, "sideboard_cards": sideboard_cards}


_STALE_HEADING = re.compile(r"\b(retired|archived|old|previous|superseded|budget|alt)\b", re.I)


# In a file that also holds prose, a line has to start like a list entry
# ("4x Name", "4× Name") or be nothing but "Name x4" / "Name (4)".
_PROSE_QTY_RE = re.compile(r"^\d+\s*[xX×]?\s+\S|^\d+[xX×]\S")
_HEADING_RE = re.compile(r"^\s*#+\s*")


def _line_kind(line: str) -> str:
    """"skip" (blank or a comment), "header", "card" (has a quantity) or "other"."""
    line = _clean_line(line)
    if not line or line.startswith("#") or line.startswith("//"):
        return "skip"
    splits = _quantity_splits(line)
    if _header_words(splits[0][1] if splits else line):
        return "header"
    return "card" if splits else "other"


def _is_deck_block(text: str) -> bool:
    """True if most lines are cards with a quantity. The odd line without one
    is allowed: it may be a single copy, and the parser reports it if it isn't
    a card."""
    kinds = [_line_kind(line) for line in text.splitlines()]
    return kinds.count("card") > kinds.count("other")


def _deck_lines_in_prose(text: str) -> str:
    """The list-shaped lines and section headers of a file that is mostly
    something else.

    Markdown headings such as "## Sideboard" count as headers, and the next
    heading of the same or a higher level ends that sideboard. "Name x4" lines
    are used only when nothing in the file is written as "4x Name", because
    notes often repeat a card with its count."""
    kept, loose = [], []
    side_level = 0
    for raw in text.splitlines():
        line = _HEADING_RE.sub("", raw).strip()
        level = len(raw.strip()) - len(raw.strip().lstrip("#"))
        kind = _line_kind(line)
        ends_side = side_level and level and level <= side_level
        if kind == "header":
            words = _header_words(_quantity_splits(line)[0][1] if _quantity_splits(line) else line)
            if words & _SIDEBOARD_WORDS:
                side_level = level or 7
            elif ends_side or words & _MAIN_DECK_WORDS:
                line, side_level = "Deck", 0
            kept.append(line)
            loose.append(line)
        elif level:
            if ends_side:
                kept.append("Deck")
                loose.append("Deck")
                side_level = 0
        elif kind == "card":
            if _PROSE_QTY_RE.match(line):
                kept.append(line)
            elif " - " in line and len(line) <= 80 and line[0] not in "-*>":
                loose.append(line)
    return "\n".join(kept if any(_line_kind(k) == "card" for k in kept) else loose)


def read_deck_file(path: str) -> str:
    """The deck list in a file such as a deck .md or .txt, as text for
    parse_deck_sections. This only finds the list: quantities, section headers
    and sideboards are left for the parser, so a file and the same text pasted
    in give the same deck.

    Deck notes often keep several lists (an official reference list, the
    current import list, retired versions). Picks the first code block holding
    a deck list whose nearest heading mentions "import" and isn't marked
    retired/archived/old/budget. Falls back to the first such block of any
    heading, then to the whole file if it is a deck list, then to every
    list-shaped line in it."""
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    blocks = []
    for m in re.finditer(r"```[^\n]*\n(.*?)```", text, re.S):
        if _is_deck_block(m.group(1)):
            heads = re.findall(r"^#+\s*(.+)$", text[:m.start()], re.M)
            blocks.append((heads[-1] if heads else "", m.group(1)))
    # Blocks where every line is a card come first (the sort is stable).
    blocks.sort(key=lambda b: any(_line_kind(line) == "other" for line in b[1].splitlines()))
    for head, body in blocks:
        if "import" in head.lower() and not _STALE_HEADING.search(head):
            return body
    fresh = [b for h, b in blocks if not _STALE_HEADING.search(h)]
    if fresh:
        return fresh[0]
    if blocks:
        return blocks[0][1]
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("|"))
    has_headings = any(_HEADING_RE.match(line) for line in text.splitlines())
    return text if _is_deck_block(text) and not has_headings else _deck_lines_in_prose(text)
