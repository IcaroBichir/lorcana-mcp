"""What changed between two exports of the same collection.

A card is counted by name (api.card_key). A printing is one TCGplayer product
in one finish and condition, so swapping a Normal copy for a foil shows as a
swap, not as a new card. Several rows for one printing are added up.
"""
from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .api import card_full_name, card_index, card_key, is_card_name, is_quest_only_row, match_card
from .collection import missing_price_notes, price_missing_entries, price_text
from .deck import parse_deck_list, read_deck_file, what_am_i_missing
from .names import name_key, strip_promo_suffix
from .pricing import Printing, fetch_price_table, outage_notes, product_price, saved_printing

#: Columns a file needs to be read at all, and those only an enriched one has.
_REQUIRED = ("Product Name", "Add to Quantity")
_ENRICHED = ("Card Type", "Ink Cost")
#: Below this share of the old copies still present, the files probably aren't
#: two exports of one collection.
_SAME_COLLECTION = 0.8
_THOUSANDS_RE = re.compile(r"\d{1,3}(,\d{3})+")
_NUMBERING_RE = re.compile(r"(?m)^\s*\d+[.)]\s+")  # "1. Elsa", "2) Anna"
_TOP_VALUE = 10
_MAX_LINES = 40  # per list in the reply


class CompareError(Exception):
    """A file that can't be compared; the message is meant for the user."""


@dataclass(frozen=True)
class Holding:
    """The copies of one printing in one file."""
    set_name: str
    number: str
    finish: str
    condition: str
    product_id: str
    qty: int
    price: float | None  # the file's TCG Market Price, per copy

    @property
    def label(self) -> str:
        """e.g. "Winterspell #137, Cold Foil"; condition only if not Near Mint."""
        number = self.number.split("/")[0].strip()
        text = f"{self.set_name} #{number}" if number else self.set_name
        text += f", {self.finish}" if self.finish else ""
        if self.condition and self.condition != "Near Mint":
            text += f", {self.condition}"
        return text


@dataclass
class Card:
    name: str
    printings: dict[tuple, Holding] = field(default_factory=dict)

    @property
    def qty(self) -> int:
        return sum(h.qty for h in self.printings.values())


@dataclass(frozen=True)
class NewCopies:
    """Copies of one printing that the newer file has and the older one didn't."""
    name: str
    holding: Holding
    qty: int
    price: float | None
    is_live: bool = False  # True: today's price, because the file had none


@dataclass(frozen=True)
class Change:
    """One card whose copies differ. `deltas` is [(Holding, +/- copies)]."""
    key: str
    name: str
    old: int
    new: int
    deltas: tuple

    @property
    def kind(self) -> str:
        if self.old == 0:
            return "added"
        if self.new == 0:
            return "gone"
        if self.new > self.old:
            return "more"
        return "fewer" if self.new < self.old else "swapped"

    def split(self) -> tuple[list[tuple], list[tuple]]:
        """(swaps, new): swaps are (Holding left, Holding arrived, copies) and
        new are (Holding, copies) that replaced nothing. A change of condition
        alone is paired first; other lost copies are then matched with the
        cheapest arrivals."""
        out = [[h, -delta] for h, delta in self.deltas if delta < 0]
        arrived = sorted(([h, delta] for h, delta in self.deltas if delta > 0),
                         key=lambda a: a[0].price or 0)
        swaps = []
        for same_printing_only in (True, False):
            for left in out:
                for right in arrived:
                    a, b = left[0], right[0]
                    if same_printing_only and (_printing_id(a)[:2] != _printing_id(b)[:2]):
                        continue
                    copies = min(left[1], right[1])
                    if copies:
                        swaps.append((a, b, copies))
                        left[1] -= copies
                        right[1] -= copies
        return swaps, [(h, copies) for h, copies in arrived if copies]


# ── Reading the files ──────────────────────────────────────────────────────────

def _cell(row: dict, column: str) -> str:
    return (row.get(column) or "").strip()


def read_rows(path: str) -> tuple[list[dict], bool]:
    """(rows, is it enriched) of a collection export. Raises CompareError."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            columns = reader.fieldnames or []
            rows = list(reader)
    except FileNotFoundError:
        raise CompareError(f"File not found: {path}") from None
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise CompareError(f"Could not read {path}: {e}") from None
    missing = [c for c in _REQUIRED if c not in columns]
    if missing:
        raise CompareError(f"{path} isn't a TCGPlayer collection export: it has no "
                           f"{' or '.join(repr(c) for c in missing)} column.")
    return rows, all(c in columns for c in _ENRICHED)


def _quantity(row: dict) -> int | None:
    """Copies in one row: 0 if blank, None if it isn't a whole number."""
    text = _cell(row, "Add to Quantity")
    if not text:
        return 0
    if _THOUSANDS_RE.fullmatch(text):
        text = text.replace(",", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number >= 0 and number.is_integer() else None


def bad_quantities(path: str, rows: list[dict]) -> list[str]:
    """One "file line N, name: 'value'" for every quantity that can't be read."""
    return [f"{Path(path).name} line {line}, {_cell(row, 'Product Name')}: "
            f"'{_cell(row, 'Add to Quantity')}'"
            for line, row in enumerate(rows, 2) if _quantity(row) is None]


def _usable(price: float) -> bool:
    return math.isfinite(price) and price >= 0


def _price(row: dict) -> float | None:
    try:
        price = float(_cell(row, "TCG Market Price"))
    except ValueError:
        return None
    return price if _usable(price) else None


def _holding(row: dict) -> Holding:
    return Holding(_cell(row, "Set Name"), _cell(row, "Number"), _cell(row, "Printing"),
                   _cell(row, "Condition"), _cell(row, "Product ID"), _quantity(row) or 0, _price(row))


def _printing_id(h: Holding) -> tuple:
    product = h.product_id or (h.set_name, h.number)
    return product, h.finish, h.condition


def group_cards(rows: list[dict], skip_quest_only: bool = True) -> dict[str, Card]:
    """{card key: Card} for the rows that hold at least one copy."""
    cards: dict[str, Card] = {}
    for row in rows:
        name = strip_promo_suffix(row.get("Product Name") or "")
        holding = _holding(row)
        if not name or not holding.qty or (skip_quest_only and is_quest_only_row(row)):
            continue
        card = cards.setdefault(card_key(name), Card(name))
        pid = _printing_id(holding)
        held = card.printings.get(pid)
        if held:
            holding = replace(held, qty=held.qty + holding.qty,
                              price=held.price if held.price is not None else holding.price)
        card.printings[pid] = holding
    return cards


# ── Comparing ──────────────────────────────────────────────────────────────────

def diff_cards(old: dict[str, Card], new: dict[str, Card]) -> list[Change]:
    """One Change for every card whose printings or counts differ."""
    changes = []
    for key in old.keys() | new.keys():
        before, after = old.get(key, Card("")), new.get(key, Card(""))
        deltas = []
        for pid in before.printings.keys() | after.printings.keys():
            was, now = before.printings.get(pid), after.printings.get(pid)
            delta = (now.qty if now else 0) - (was.qty if was else 0)
            if delta:
                deltas.append((now or was, delta))
        if deltas:
            deltas.sort(key=lambda d: (d[1], d[0].label))
            changes.append(Change(key, after.name or before.name, before.qty, after.qty,
                                  tuple(deltas)))
    return sorted(changes, key=lambda c: c.name.casefold())


def kept_share(old: dict[str, Card], new: dict[str, Card]) -> float:
    """Share of the old file's copies still in the new one, counted by card."""
    total = sum(c.qty for c in old.values())
    kept = sum(min(c.qty, new[k].qty) for k, c in old.items() if k in new)
    return kept / total if total else 1.0


def new_copies(changes: list[Change]) -> tuple[list[NewCopies], list[str]]:
    """Every copy that replaced nothing (see Change.split), most valuable first, priced from the new file.
    A printing the file has no price for gets today's TCGplayer price of that
    exact product and finish. Also returns notes about price problems."""
    gains = [NewCopies(c.name, h, copies, h.price)
             for c in changes for h, copies in c.split()[1]]
    notes: list[str] = []
    if any(g.price is None for g in gains):
        try:
            table = fetch_price_table()
            gains = [_priced_today(g, table) for g in gains]
            notes = outage_notes(table["failed_sets"], table["stale_sets"])
        except Exception:
            notes = ["_Could not fetch TCGplayer prices for the copies your file has none for._"]
    gains.sort(key=lambda g: (-(g.price or 0), g.name.casefold(), g.holding.label))
    return gains, notes


def _priced_today(gain: NewCopies, table: dict) -> NewCopies:
    if gain.price is not None:
        return gain
    h = gain.holding
    price = product_price(table, h.product_id, h.finish, h.number)
    return gain if price is None else replace(gain, price=price, is_live=True)


# ── Decks and watchlist ────────────────────────────────────────────────────────

def _saved_prices(rows: list[dict]) -> dict[str, Printing]:
    """The cheapest printing saved in the file, by card key: the fallback when
    TCGplayer prices can't be fetched."""
    prices: dict[str, Printing] = {}
    for row in rows:
        saved = saved_printing(row)
        key = card_key(row.get("Product Name") or "")
        if saved and _usable(saved.price) and (key not in prices or saved.price < prices[key].price):
            prices[key] = saved
    return prices


def _counts(cards: dict[str, Card]) -> dict[str, int]:
    return {key: card.qty for key, card in cards.items()}


def deck_progress(path: str, old_owned: dict[str, int], new_owned: dict[str, int]) -> dict:
    """Which missing copies of one deck file the new export fills, which it
    lost, and what is still missing. {"path", "error"} if it can't be read."""
    try:
        text = read_deck_file(path)
        before = what_am_i_missing(text, old_owned)
        after = what_am_i_missing(text, new_owned)
    except (OSError, UnicodeDecodeError) as e:
        return {"path": path, "error": f"Could not read the deck file: {e}"}
    except Exception as e:
        return {"path": path, "error": f"Could not check this deck: {e}"}
    if not after["entries"] and not after["unresolved"]:
        return {"path": path, "error": "No deck list found in this file."}
    pairs = list(zip(before["entries"], after["entries"]))
    return {
        "path": path,
        "needed": sum(a["needed"] for _, a in pairs),
        "had": sum(b["needed"] - b["missing"] for b, _ in pairs),
        "have": sum(a["needed"] - a["missing"] for _, a in pairs),
        "filled": [(a["name"], b["missing"] - a["missing"])
                   for b, a in pairs if b["missing"] > a["missing"]],
        "lost": [(a["name"], a["missing"] - b["missing"])
                 for b, a in pairs if a["missing"] > b["missing"]],
        "missing": [a for _, a in pairs if a["missing"]],
        "unresolved": after["unresolved"],
        "sideboard_cards": after["sideboard_cards"],
    }


def _is_file(text: str) -> bool:
    try:
        return Path(text).is_file()
    except OSError:  # e.g. a list too long to be a file name
        return False


def _is_known_name(text: str) -> bool:
    return is_card_name(text) or bool(card_index().versions(text))


def _split_commas(line: str) -> list[str]:
    """The names in "Elsa, Anna". Some card names have commas, so the longest
    run that is a known name wins; a line with no known name stays whole."""
    if "," not in line or _is_known_name(line):
        return [line]
    parts = [p.strip() for p in line.split(",") if p.strip()]
    names, known, start = [], False, 0
    while start < len(parts):
        end = next((e for e in range(len(parts), start, -1)
                    if _is_known_name(", ".join(parts[start:e]))), None)
        known = known or end is not None
        end = end or start + 1
        names.append(", ".join(parts[start:end]))
        start = end
    return names if known else [line]


def read_watchlist(watchlist: str) -> list[str]:
    """Card names from a file path, or from the text itself (one per line)."""
    text = watchlist
    single = "\n" not in watchlist.strip()
    if single and _is_file(watchlist.strip()):
        try:
            text = Path(watchlist.strip()).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as e:
            raise CompareError(f"Could not read the watchlist: {e}") from None
    elif single and ("/" in watchlist or watchlist.strip().lower().endswith((".txt", ".md", ".csv"))):
        raise CompareError(f"Watchlist file not found: {watchlist.strip()}")
    text = _NUMBERING_RE.sub("", text)
    try:
        names = [part for _, name in parse_deck_list(text, is_card_name)
                 for part in _split_commas(name)]
    except Exception:  # no card data: take the lines as they are
        names = [name for _, name in parse_deck_list(text)]
    return list(dict.fromkeys(names))


def _suggestions(name: str) -> list[str] | None:
    """None if this is a card or character name, else up to 3 "did you mean"."""
    try:
        # A character with several versions is a known name, though strict
        # matching can't pick one card for it.
        if card_index().versions(name):
            return None
        match = match_card(name, strict=True)
    except Exception:
        return None
    if match.card is not None:
        return None
    return [card_full_name(c) for c in match.suggestions]


def check_watchlist(names: list[str], old: dict[str, Card], new: dict[str, Card]) -> list[dict]:
    """For each wanted name, the matching cards owned now as (name, new copies,
    copies now). A bare character name matches every version of the character."""
    results = []
    for wanted in names:
        keys = [card_key(wanted)] if card_key(wanted) in new else [
            k for k, c in new.items()
            if name_key(c.name.split(" - ")[0]) == name_key(wanted)]
        matches = [(new[k].name, max(new[k].qty - (old[k].qty if k in old else 0), 0), new[k].qty)
                   for k in sorted(keys)]
        results.append({"wanted": wanted, "matches": matches,
                        "suggestions": None if matches else _suggestions(wanted)})
    return results


def compare_collections(old_csv: str, new_csv: str, deck_paths: list[str] | None = None,
                        watchlist: str = "") -> dict:
    """Everything format_comparison needs. Reads the files, writes nothing."""
    old_rows, old_enriched = read_rows(old_csv)
    new_rows, new_enriched = read_rows(new_csv)
    wanted = read_watchlist(watchlist) if watchlist.strip() else []
    # Quest-only cards can only be told apart in an enriched file, so leave them
    # out of both or neither.
    skip_quest = old_enriched and new_enriched
    old, new = group_cards(old_rows, skip_quest), group_cards(new_rows, skip_quest)
    if not old or not new:
        empty = old_csv if not old else new_csv
        raise CompareError(f"No owned cards in {empty} (every 'Add to Quantity' is empty).")
    changes = diff_cards(old, new)
    gains, price_problems = new_copies(changes)

    decks: list[dict] = []
    if deck_paths:
        # The same cards as the totals: group_cards on its own would drop every
        # quest reprint from a file that isn't enriched.
        decks = [deck_progress(p, _counts(old), _counts(new)) for p in deck_paths]
    missing = [e for d in decks for e in d.get("missing", [])]
    priced = None
    if missing:
        priced = price_missing_entries(missing, _saved_prices(new_rows))
        entries = iter(priced["entries"])
        for deck in decks:
            if "missing" in deck:
                deck["missing"] = [next(entries) for _ in deck["missing"]]

    return {
        "old_csv": old_csv, "new_csv": new_csv,
        "not_enriched": [p for p, ok in ((old_csv, old_enriched), (new_csv, new_enriched)) if not ok],
        "kept_share": kept_share(old, new),
        "bad_quantities": bad_quantities(old_csv, old_rows) + bad_quantities(new_csv, new_rows),
        "old_copies": sum(c.qty for c in old.values()),
        "new_copies_total": sum(c.qty for c in new.values()),
        "old_cards": len(old), "new_cards": len(new),
        "changes": changes, "gains": gains, "price_problems": price_problems,
        "decks": decks, "priced": priced,
        "watchlist": check_watchlist(wanted, old, new),
    }


# ── Text ───────────────────────────────────────────────────────────────────────

_SECTIONS = (("added", "New cards"), ("more", "More copies"), ("fewer", "Fewer copies"),
             ("gone", "Gone"))


def _warnings(result: dict) -> list[str]:
    notes = []
    lost = result["old_copies"] - result["new_copies_total"]
    if result["kept_share"] < _SAME_COLLECTION:
        notes.append(f"⚠️ Only {result['kept_share']:.0%} of the older file's copies are in the "
                     "newer one. Are these two exports of the same collection, in the right "
                     "order (old, new)?")
    elif lost > 0 and not result["gains"]:
        notes.append(f"⚠️ Nothing is new and {lost} {'copy is' if lost == 1 else 'copies are'} "
                     "gone. If you didn't sell or trade them, check the order: the older file "
                     "goes first.")
    notes += [f"⚠️ {Path(p).name} isn't enriched (run enrich_csv): counts and prices still "
              "work, but quest-only cards can't be told apart."
              for p in result["not_enriched"]]
    bad = result["bad_quantities"]
    if bad:
        notes.append(f"⚠️ {len(bad)} quantities couldn't be read and were counted as 0, so "
                     "cards may wrongly show as gone or missing: " + "; ".join(bad[:5])
                     + (f"; and {len(bad) - 5} more" if len(bad) > 5 else "") + ".")
    return notes


def _gain_text(gain: NewCopies) -> str:
    if gain.price is None:
        price = "price unknown"
    else:
        price = f"${gain.price:.2f} each" + (" (today's price)" if gain.is_live else "")
    return f"- {gain.qty} × {gain.name}: {price} — {gain.holding.label}"


def _value_lines(result: dict) -> list[str]:
    gains = result["gains"]
    priced = [g for g in gains if g.price is not None]
    if not gains:
        return []
    total = sum(g.price * g.qty for g in priced)
    unpriced = sum(g.qty for g in gains if g.price is None)
    lines = ["", "## Most valuable new copies", "",
             *map(_gain_text, priced[:_TOP_VALUE]), "",
             f"All new copies together: ${total:.2f}"
             + (f", not counting {unpriced} without a price." if unpriced else "."),
             "_TCGplayer market price of each exact printing, as saved in the newer file"
             + (" unless marked otherwise" if any(g.is_live for g in gains) else "")
             + ". A snapshot, not a quote._"]
    return lines + result["price_problems"]


def _capped(lines: list[str], indent: str = "") -> list[str]:
    if len(lines) <= _MAX_LINES:
        return lines
    return [*lines[:_MAX_LINES], f"{indent}- …and {len(lines) - _MAX_LINES} more"]


def _listed(pairs: list[tuple[str, int]]) -> str:
    text = ", ".join(f"{qty} × {name}" for name, qty in pairs[:_MAX_LINES])
    more = len(pairs) - _MAX_LINES
    return text + (f", and {more} more" if more > 0 else "")


def _deck_lines(deck: dict) -> list[str]:
    lines = ["", f"### {Path(deck['path']).name}", ""]
    if "error" in deck:
        return lines + [deck["error"]]
    if deck["needed"]:
        lines.append(f"You had {deck['had']} of {deck['needed']} cards, now {deck['have']}.")
    if deck["filled"]:
        lines.append(f"- Filled by the new export: {_listed(deck['filled'])}")
    if deck["lost"]:
        lines.append(f"- No longer covered, copies left the collection: {_listed(deck['lost'])}")
    if deck["needed"] and not deck["missing"]:
        lines.append("- Nothing missing." if not deck["unresolved"]
                     else "- Nothing missing among the recognized cards.")
    elif deck["missing"]:
        lines.append(f"- Still missing {sum(e['missing'] for e in deck['missing'])}:")
        lines += _capped([f"  - {e['name']} ({e['owned']} of {e['needed']} owned) — "
                          f"{price_text(e)}" for e in deck["missing"]], indent="  ")
        costs = [e["line_cost"] for e in deck["missing"] if e["line_cost"] is not None]
        if costs:
            unpriced = len(deck["missing"]) - len(costs)
            lines.append(f"- Cost to finish: ${sum(costs):.2f}"
                         + (f", not counting {unpriced} cards without a price" if unpriced else ""))
    if deck["unresolved"]:
        lines.append("- Lines not recognized: "
                     + _listed([(u["name"], u["qty"]) for u in deck["unresolved"]]))
    if deck["sideboard_cards"]:
        lines.append(f"- Sideboard not checked ({deck['sideboard_cards']} cards).")
    return lines


def _watch_lines(entry: dict) -> list[str]:
    wanted = entry["wanted"]
    if not entry["matches"]:
        if entry["suggestions"] is None:
            return [f"- {wanted}: not found, you don't own it"]
        hint = f"; did you mean {', '.join(entry['suggestions'])}?" if entry["suggestions"] else ""
        return [f"- {wanted}: no card by that name{hint}"]
    return [f"- {name}: " + (f"found, {new} new (now {now})" if new
                             else f"no new copies (you have {now})")
            for name, new, now in entry["matches"]]


def _change_value(change: Change) -> float:
    return sum((h.price or 0) * abs(delta) for h, delta in change.deltas)


def _change_text(change: Change) -> str:
    moves = "; ".join(f"{'+' if delta > 0 else '−'}{abs(delta)} {h.label}"
                      for h, delta in change.deltas)
    count = {"added": f"{change.new}", "gone": f"had {change.old}"}.get(
        change.kind, f"{change.old} → {change.new}")
    return f"- {change.name}: {count} ({moves})"


def _section_lines(changes: list[Change], kind: str, title: str) -> list[str]:
    found = sorted((c for c in changes if c.kind == kind), key=lambda c: -_change_value(c))
    if not found:
        return []
    copies = sum(c.new - c.old for c in found)
    count = f"{len(found)} card{'s' if len(found) != 1 else ''}"
    if copies:
        count += f", {copies:+d} {'copy' if abs(copies) == 1 else 'copies'}"
    lines = ["", f"## {title} — {count}", "",
             *_capped([_change_text(c) for c in found])]
    return lines


def _swap_lines(changes: list[Change]) -> list[str]:
    lines = []
    for change in changes:
        swaps = change.split()[0]
        if swaps:
            lines.append(f"- {change.name}: " + "; ".join(
                f"{copies} × {left.label} → {arrived.label}" for left, arrived, copies in swaps))
    if not lines:
        return []
    count = f"{len(lines)} card{'s' if len(lines) != 1 else ''}"
    return ["", f"## Printings swapped — {count}", "",
            "_The same card in another printing or condition, not counted as new._", "",
            *_capped(lines)]


def format_comparison(result: dict) -> str:
    old, new = result["old_copies"], result["new_copies_total"]
    warnings = _warnings(result)
    lines = [*warnings, *([""] if warnings else []),
             f"# Collection changes: {Path(result['old_csv']).name} → "
             f"{Path(result['new_csv']).name}", "",
             f"**Copies:** {old} → {new} ({new - old:+d}). "
             f"**Different cards:** {result['old_cards']} → {result['new_cards']}."]
    if not result["changes"]:
        lines.append("No card or printing changed.")
    lines += _value_lines(result)
    if result["decks"]:
        lines += ["", "## Your decks", "",
                  "_Each deck is checked on its own, so one copy can count for several._"]
        for deck in result["decks"]:
            lines += _deck_lines(deck)
        if result["priced"]:
            lines += ["", *missing_price_notes(result["priced"])]
    if result["watchlist"]:
        lines += ["", "## Watchlist", ""]
        lines += _capped([line for entry in result["watchlist"] for line in _watch_lines(entry)])
    for kind, title in _SECTIONS:
        lines += _section_lines(result["changes"], kind, title)
    lines += _swap_lines(result["changes"])
    return "\n".join(lines)


def register(mcp) -> None:
    @mcp.tool(name="compare_collections")
    def compare_collections_tool(old_csv: str, new_csv: str, deck_paths: list[str] | None = None,
                                 watchlist: str = "") -> str:
        """
        Use after a new TCGPlayer export (opened packs, trades, sales) to see
        what changed since an older one, and what that does for your decks.

        Lists new cards, more copies, swapped printings (e.g. Normal for Cold
        Foil), fewer copies and cards gone, with totals and the most valuable
        new copies. Prices are the exact printing's TCG Market Price in the new
        file (today's TCGplayer price if the file has none). A printing is one
        product in one finish and condition. Read-only: writes no files.

        Args:
            old_csv: Absolute path to the older collection CSV (enriched, ideally).
            new_csv: Absolute path to the newer one.
            deck_paths: Deck files (.md/.txt with "4x Card Name" lines). For each:
                        which missing copies the new cards fill, what is still
                        missing and its cost.
            watchlist: Cards you hoped to get, one name per line (commas and "1."
                       numbering also work): the text itself or the path of a
                       file. A character name matches every version.
        """
        try:
            return format_comparison(compare_collections(old_csv, new_csv, deck_paths, watchlist))
        except CompareError as e:
            return f"Error: {e}"
