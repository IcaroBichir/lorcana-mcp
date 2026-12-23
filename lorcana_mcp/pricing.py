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
from dataclasses import dataclass

from . import cache as _cache
from .api import _fetch
from .names import name_key, strip_promo_suffix

SOURCE = "TCGplayer market price (via tcgcsv.com)"

_BASE_URL = "https://tcgcsv.com/tcgplayer/71"  # 71 = Disney Lorcana
_TABLE_KEY = "tcgplayer_price_table"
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


# ── Download ───────────────────────────────────────────────────────────────────

def _results(path: str) -> list[dict]:
    return json.loads(_fetch(f"{_BASE_URL}/{path}"))["results"]


def _set_products(group: dict) -> dict[str, dict]:
    """Every numbered card product of one TCGplayer set, with its prices per
    finish. Sealed products have no number and are left out."""
    products: dict[str, dict] = {}
    for p in _results(f"{group['groupId']}/products"):
        extra = {e.get("name"): e.get("value") for e in p.get("extendedData") or []}
        if extra.get("Number"):
            products[str(p["productId"])] = {
                "name": p.get("name", ""), "set_name": group.get("name", ""),
                "set_code": group.get("abbreviation") or "",
                "number": extra["Number"], "rarity": extra.get("Rarity") or "", "prices": {},
            }
    for row in _results(f"{group['groupId']}/prices"):
        product = products.get(str(row.get("productId")))
        if product and row.get("marketPrice") is not None:
            product["prices"][row.get("subTypeName") or "Normal"] = row["marketPrice"]
    return products


def fetch_price_table() -> dict:
    """Download every Lorcana product and price (cached 24h).

    Returns {"products": {product id: product}, "failed_sets": [set name]}. If
    some sets failed, the rest is still used, but only cached for a few
    minutes. Raises PricesUnavailable if nothing could be downloaded.
    """
    table = _cache.get(_TABLE_KEY)
    if table is None:
        table = {"products": {}, "failed_sets": []}
        try:
            groups = _results("groups")
        except Exception:
            groups = []
        for group in groups:
            try:
                table["products"].update(_set_products(group))
            except Exception:
                table["failed_sets"].append(group.get("name", ""))
        incomplete = table["failed_sets"] or not table["products"]
        _cache.set(_TABLE_KEY, table, **({"ttl": _cache.SHORT_TTL} if incomplete else {}))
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
        #: Sets whose prices could not be downloaded this time.
        self.failed_sets: list[str] = table["failed_sets"]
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
