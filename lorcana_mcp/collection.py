"""A TCGPlayer collection export as owned counts, and what missing cards cost.

Shared by the tools that compare a deck with a collection. Nothing here
depends on server.py, so feature modules can import it directly.
"""
from __future__ import annotations

import csv
import re

from .api import card_key, fetch_lorcana_json, is_quest_only_row
from .names import strip_promo_suffix
from .pricing import SOURCE as PRICE_SOURCE, Printing, load_price_book, outage_notes, saved_printing


_THOUSANDS_RE = re.compile(r"\d{1,3}(,\d{3})+(\.0+)?")


def read_quantity(row: dict) -> int | None:
    """Copies in one collection row (Add to Quantity): 0 if blank, None if it
    isn't a whole number."""
    text = (row.get("Add to Quantity") or "").strip()
    if not text:
        return 0
    if _THOUSANDS_RE.fullmatch(text):
        text = text.replace(",", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number >= 0 and number.is_integer() else None


def load_collection_csv(csv_path: str) -> tuple[dict[str, int], dict[str, Printing]]:
    """(owned quantity, cheapest saved printing), each by card_key(Product Name).

    card_key ignores accents, punctuation and spacing, so TCGPlayer's "Hector"
    counts for LorcanaJSON's "Héctor". Look both up with card_key too.

    The printing carries the CSV's own TCG Market Price, a fallback for when
    TCGplayer prices are unavailable (see pricing.saved_printing).
    """
    counts: dict[str, int] = {}
    prices: dict[str, Printing] = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            # Quest-only Illumineer's Quest cards (scenario deck, tokens) are
            # never owned for deck building; player-deck reprints count.
            if is_quest_only_row(row):
                continue
            name = strip_promo_suffix(row.get("Product Name", ""))
            if not name:
                continue
            key = card_key(name)

            qty = read_quantity(row) or 0
            if qty > 0:
                counts[key] = counts.get(key, 0) + qty

            saved = saved_printing(row)
            if saved and (key not in prices or saved.price < prices[key].price):
                prices[key] = saved

    return counts, prices


def load_owned_counts(csv_path: str) -> dict[str, int]:
    """card_key(Product Name) -> total owned quantity."""
    return load_collection_csv(csv_path)[0]


def price_missing_entries(entries: list[dict], owned_prices: dict[str, Printing]) -> dict:
    """Price each {"name","needed","owned","missing"} entry at its cheapest
    printing on TCGplayer. The price saved in the collection file is only used
    for a card TCGplayer has no price for.

    Order-preserving: `entries` in the result adds `printing`, `unit_price`,
    `line_cost` (None if unpriced) and `is_saved` (True for a price from the
    collection file). `owned_prices` is keyed by card_key, as
    load_collection_csv returns it. `priced`/`unpriced` are subsets for summary counts.
    """
    book = None
    try:
        book = load_price_book(fetch_lorcana_json())
    except Exception:
        pass

    priced_entries: list[dict] = []
    for e in entries:
        live = book.cheapest(e["name"]) if book else None
        printing = live or owned_prices.get(card_key(e["name"]))
        priced_entries.append({
            **e, "printing": printing, "is_saved": live is None and printing is not None,
            "unit_price": printing.price if printing else None,
            "line_cost": printing.price * e["missing"] if printing else None,
        })

    priced = [e for e in priced_entries if e["unit_price"] is not None]
    return {
        "entries": priced_entries,
        "priced": priced,
        "unpriced": [e for e in priced_entries if e["unit_price"] is None],
        "total_cost": sum(e["line_cost"] for e in priced),
        "live_price_failed": book is None,
        "outage_notes": outage_notes(book.failed_sets, book.stale_sets) if book else [],
    }


def price_text(entry: dict) -> str:
    """"$1.14: 3 × $0.38, Winterspell #140, Normal" for one priced entry."""
    if entry["unit_price"] is None:
        return "price unknown"
    text = (f"${entry['line_cost']:.2f}: {entry['missing']} × ${entry['unit_price']:.2f}, "
            f"{entry['printing'].label}")
    return text + (" — price saved in your collection file" if entry["is_saved"] else "")


def missing_price_notes(priced: dict) -> list[str]:
    """Where the prices of a price_missing_entries result come from, and what's missing."""
    notes = []
    if any(not e["is_saved"] for e in priced["priced"]):
        notes.append(f"_{PRICE_SOURCE}, cheapest printing of each card — "
                     "a daily snapshot, not a quote._")
    if priced["live_price_failed"]:
        notes.append("_Could not fetch live TCGplayer prices"
                     + (" — saved prices from your collection file are used instead and may be old._"
                        if priced["priced"] else " — cost estimate unavailable._"))
    return notes + priced["outage_notes"]
