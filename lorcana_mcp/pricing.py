"""TCGplayer market prices, one price per exact printing.

A card can have many printings (Normal, Cold Foil, Enchanted, promos...), each
with its own price. A price here always belongs to one of them: set + card
number + finish. Prices of different printings are never merged.

Source: tcgcsv.com, a daily mirror of TCGplayer's own product and price feeds.
LorcanaJSON links most cards to a TCGplayer product id. A product is used only
if its number and name also match the card it's linked to.

    book = load_price_book(fetch_lorcana_json())
    book.printings("Elsa - Spirit of Winter")   # every priced printing, cheapest first
    book.cheapest("Elsa - Spirit of Winter")    # one Printing, or None

    table = fetch_price_table()                 # when the product id is already known
    product_price(table, 676220, "Cold Foil", "137/204")
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date

from . import cache as _cache
from .api import _fetch, is_quest_set
from .names import name_key, strip_promo_suffix

SOURCE = "TCGplayer market price (via tcgcsv.com)"

_BASE_URL = "https://tcgcsv.com/tcgplayer/71"  # 71 = Disney Lorcana
_TABLE_KEY = "tcgplayer_price_table"
_TIMEOUT = 15  # seconds per request; these files are small
_PARALLEL = 4  # sets downloaded at the same time
_NOTE_RE = re.compile(r"\(([^)]*)\)\s*$")
# Notes on set products that are still the same playable card. "(Oversized)",
# for one, is not.
_PLAYABLE_NOTES = {"", "Foil", "Enchanted", "Epic", "Iconic", "Errata Version"}


class PricesUnavailable(Exception):
    """No TCGplayer prices could be downloaded."""


@dataclass(frozen=True)
class Printing:
    """One printing of a card and its price."""
    name: str
    set_name: str     # TCGplayer's set name
    number: str       # as printed, e.g. "74/207"
    rarity: str
    finish: str       # Normal, Holofoil or Cold Foil
    price: float      # USD
    product_id: int

    @property
    def label(self) -> str:
        """Set, number and finish, e.g. "Winterspell #137, Cold Foil"."""
        return f"{self.set_name} #{_number(self.number)}, {self.finish}"


# Rarities whose price is a fair stand-in for a missing copy. Enchanted, Epic,
# Iconic and promo copies cost far more than the regular card.
_REGULAR_RARITIES = {"Common", "Uncommon", "Rare", "Super Rare", "Legendary"}


def saved_printing(row: dict) -> Printing | None:
    """The printing and price saved in one collection CSV row, for when there
    is no TCGplayer price. None if the row has no price, or is an alt-art,
    promo or Illumineer's Quest foil."""
    def cell(column: str) -> str:
        return (row.get(column) or "").strip()

    set_name = cell("Set Name")
    if cell("Rarity") not in _REGULAR_RARITIES or is_quest_set(set_name) or not (
            set_name and cell("Number") and cell("Printing")):
        return None
    try:
        price = float(cell("TCG Market Price"))
    except ValueError:
        return None
    product_id = cell("Product ID")
    return Printing(cell("Product Name"), set_name, cell("Number"), cell("Rarity"), cell("Printing"),
                    price, int(product_id) if product_id.isdigit() else 0)


# ── Download ───────────────────────────────────────────────────────────────────

def _results(path: str) -> list[dict]:
    return json.loads(_fetch(f"{_BASE_URL}/{path}", timeout=_TIMEOUT))["results"]


def _set_products(group: dict) -> dict[str, dict]:
    """Every card product of one TCGplayer set, with its prices per finish.
    Products without a card number (sealed boxes, inserts) are left out, apart
    from the Ink Drop tokens, which never have one."""
    products: dict[str, dict] = {}
    for p in _results(f"{group['groupId']}/products"):
        extra = {e.get("name"): e.get("value") for e in p.get("extendedData") or []}
        name = p.get("name") or ""
        if extra.get("Number") or name.startswith("Ink Drop"):
            products[str(p["productId"])] = {
                "name": name, "set_name": group["name"],
                "set_code": group.get("abbreviation") or "",
                "number": extra.get("Number") or "", "rarity": extra.get("Rarity") or "", "prices": {},
            }
    for row in _results(f"{group['groupId']}/prices"):
        product = products.get(str(row.get("productId")))
        if product and row.get("marketPrice") is not None:
            product["prices"][row.get("subTypeName") or "Normal"] = row["marketPrice"]
    return products


def _try_set(group: dict) -> dict[str, dict] | None:
    try:
        return _set_products(group)
    except Exception:
        return None


def _download_sets(groups: list[dict]) -> dict[str, dict]:
    """{set name: products} for every set that could be downloaded, a few at a
    time. Stops early once a whole batch fails, since the rest would too."""
    downloaded: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=_PARALLEL) as pool:
        for start in range(0, len(groups), _PARALLEL):
            batch = groups[start:start + _PARALLEL]
            results = list(pool.map(_try_set, batch))
            if all(products is None for products in results):
                break
            downloaded.update((group["name"], products) for group, products in zip(batch, results)
                              if products is not None)
    return downloaded


def _products_of(table: dict, set_name: str) -> dict[str, dict]:
    return {pid: p for pid, p in table["products"].items() if p["set_name"] == set_name}


def _refresh_table(old: dict) -> dict:
    """A new table: sets downloaded within 24h are kept, the others downloaded
    again. A set that fails keeps its older prices, if there are any."""
    now = _cache.now()
    try:
        groups = [g for g in _results("groups") if g.get("name")]
        due = [g for g in groups if now - old["fetched"].get(g["name"], 0) > _cache._TTL]
        downloaded = _download_sets(due)
    except Exception:
        groups, downloaded = old["groups"], {}
    table = {"groups": groups, "products": {}, "fetched": {}, "stale_sets": {}, "failed_sets": []}
    for name in (g["name"] for g in groups):
        fetched = old["fetched"].get(name)
        if name in downloaded:
            table["products"].update(downloaded[name])
            table["fetched"][name] = now
        elif fetched is None:
            table["failed_sets"].append(name)
        else:
            table["products"].update(_products_of(old, name))
            table["fetched"][name] = fetched
            if now - fetched > _cache._TTL:
                table["stale_sets"][name] = date.fromtimestamp(fetched).isoformat()
    return table


def fetch_price_table() -> dict:
    """Every Lorcana product and price, downloaded once a day.

    The keys to use are "products" ({product id: product}), "failed_sets"
    ([set without prices]) and "stale_sets" ({set: day its prices are from},
    for sets whose download failed today). If any set failed, only those are
    tried again after a few minutes. Raises PricesUnavailable if there are no
    prices at all.
    """
    table = _cache.get(_TABLE_KEY)
    if table is None:
        table = _refresh_table(_cache.get(_TABLE_KEY, allow_expired=True)
                               or {"groups": [], "products": {}, "fetched": {}})
        if table["failed_sets"] or table["stale_sets"] or not table["products"]:
            ttl = _cache.SHORT_TTL
        else:
            oldest = min(table["fetched"].values())
            ttl = max(_cache._TTL - (_cache.now() - oldest), _cache.SHORT_TTL)
        _cache.set(_TABLE_KEY, table, ttl=ttl)
    if not table["products"]:
        raise PricesUnavailable("could not download TCGplayer prices from tcgcsv.com")
    return table


# ── Lookup ─────────────────────────────────────────────────────────────────────

def _number(number: str) -> str:
    """"74/207" -> "74"; "4a/204" -> "4a"."""
    return str(number).split("/")[0].strip().lower()


def product_price(table: dict, product_id: int | str, finish: str, number: str) -> float | None:
    """Price of one TCGplayer product in one finish. None if there is no price
    for that finish, or if the product has a different card number."""
    product = table["products"].get(str(product_id).strip())
    if product is None or _number(product["number"]) != _number(number):
        return None
    return product["prices"].get(finish)


def _card_number(card: dict) -> str:
    """LorcanaJSON keeps the letter of "4a" in a separate `variant` field."""
    return _number(f"{card.get('number')}{card.get('variant') or ''}")


def _match_products(lj_cards: list[dict], products: dict[str, dict]) -> tuple[dict, list[dict]]:
    """Match products to cards. Returns ({product id: card}, [unmatched products]).

    The candidates are the cards LorcanaJSON links to the product id, then the
    card in the same set at the same number. (TCGplayer lists some foils as a
    product of their own, which LorcanaJSON doesn't link.) Number and name must
    match in both cases. An unlinked promo stays unmatched: promo numbers
    repeat across series, so its number alone doesn't identify it.
    """
    by_id: dict[str, list[dict]] = {}
    by_slot: dict[tuple[str, str], list[dict]] = {}
    for card in lj_cards:
        pid = (card.get("externalLinks") or {}).get("tcgPlayerId")
        if pid is not None:
            by_id.setdefault(str(pid), []).append(card)
        by_slot.setdefault((str(card.get("setCode")), _card_number(card)), []).append(card)

    matched, unmatched = {}, []
    for pid, product in products.items():
        number, key = _number(product["number"]), name_key(strip_promo_suffix(product["name"]))
        note = _NOTE_RE.search(product["name"])
        note = note.group(1) if note else ""
        candidates = list(by_id.get(pid, []))
        if note in _PLAYABLE_NOTES or note == product["number"]:
            candidates += by_slot.get((product["set_code"], number), [])
        card = next((c for c in candidates
                     if _card_number(c) == number and name_key(c.get("fullName", "")) == key), None)
        if card:
            matched[pid] = card
        else:
            unmatched.append(product)
    return matched, unmatched


class PriceBook:
    """Every priced printing, looked up by card name in any spelling."""

    def __init__(self, lj_cards: list[dict], table: dict):
        #: Sets without prices, and sets with prices from an earlier day.
        self.failed_sets: list[str] = table["failed_sets"]
        self.stale_sets: dict[str, str] = table["stale_sets"]
        self._printings: dict[str, list[Printing]] = {}
        self._unmatched: dict[str, list[str]] = {}
        matched, unmatched = _match_products(lj_cards, table["products"])
        for pid, card in matched.items():
            product = table["products"][pid]
            self._printings.setdefault(name_key(card["fullName"]), []).extend(
                Printing(card["fullName"], product["set_name"], product["number"],
                         product["rarity"], finish, price, int(pid))
                for finish, price in product["prices"].items()
            )
        for printings in self._printings.values():
            printings.sort(key=lambda p: (p.price, p.set_name, p.number, p.finish))
        for product in unmatched:
            if product["prices"]:
                self._unmatched.setdefault(name_key(strip_promo_suffix(product["name"])), []).append(
                    f"{product['name']}, {product['set_name']} #{_number(product['number'])}")

    def printings(self, name: str) -> list[Printing]:
        """Every priced printing of a card, cheapest first."""
        return list(self._printings.get(name_key(name), []))

    def cheapest(self, name: str) -> Printing | None:
        """The cheapest printing of a card, or None if none has a price."""
        return next(iter(self._printings.get(name_key(name), [])), None)

    def unmatched(self, name: str) -> list[str]:
        """TCGplayer products with this card's name that have a price but
        couldn't be tied to an exact printing, so they aren't used."""
        return list(self._unmatched.get(name_key(name), []))


def load_price_book(lj_cards: list[dict]) -> PriceBook:
    """Today's prices for the given LorcanaJSON cards. Raises PricesUnavailable."""
    return PriceBook(lj_cards, fetch_price_table())


# ── Text for the tools ─────────────────────────────────────────────────────────

def outage_notes(failed_sets: list[str], stale_sets: dict[str, str]) -> list[str]:
    """Notes naming the sets whose prices are missing or from an earlier day."""
    notes = []
    if stale_sets:
        listed = ", ".join(f"{name} ({day})" for name, day in stale_sets.items())
        notes.append(f"_Today's prices could not be downloaded for these sets, so theirs are "
                     f"from an earlier day: {listed}._")
    if failed_sets:
        notes.append(f"_Prices are missing for these sets, because the download failed: "
                     f"{', '.join(failed_sets)}. Try again in a few minutes._")
    return notes


def printing_lines(book: PriceBook, name: str) -> list[str]:
    """Markdown table of every priced printing of one card, cheapest first.
    Empty if none has a price."""
    printings = book.printings(name)
    if not printings:
        return []
    return ["", "**Price of every printing**", "",
            "| Set | # | Rarity | Finish | Price |", "|---|---|---|---|---|",
            *(f"| {p.set_name} | #{_number(p.number)} | {p.rarity} | {p.finish} | ${p.price:.2f} |"
              for p in printings)]


def price_notes(book: PriceBook, names: list[str]) -> list[str]:
    """Where the prices of these cards come from, and what they leave out."""
    unmatched = [product for name in names for product in book.unmatched(name)]
    gaps = outage_notes(book.failed_sets, book.stale_sets)
    if unmatched:
        gaps.insert(0, "_Not priced, because the exact printing couldn't be confirmed: "
                       + "; ".join(unmatched) + "._")
    if not any(book.cheapest(name) for name in names):
        return gaps
    complete = "" if gaps else " No other printing or finish is cheaper."
    return [f"_{SOURCE}, a daily snapshot, not a quote. \"Cheapest\" names the exact "
            f"printing.{complete}_", *gaps]
