"""Small stand-ins for the TCGplayer price table, shared by the tests."""
from __future__ import annotations

from lorcana_mcp.pricing import PriceBook


def product(name, prices, number="1/204", set_name="Winterspell", set_code="11", rarity="Common"):
    """One entry of fetch_price_table()["products"]."""
    return {"name": name, "set_name": set_name, "set_code": set_code, "number": number,
            "rarity": rarity, "prices": prices}


def price_table(products, failed_sets=(), stale_sets=None):
    return {"products": {str(pid): p for pid, p in products.items()},
            "failed_sets": list(failed_sets), "stale_sets": stale_sets or {}}


def flat_price_book(names, price):
    """A PriceBook where every named card has one Normal printing at `price`."""
    cards = [{"fullName": n, "setCode": "11", "number": i} for i, n in enumerate(names, 1)]
    return PriceBook(cards, price_table({
        i: product(n, {"Normal": price}, number=f"{i}/204") for i, n in enumerate(names, 1)}))
