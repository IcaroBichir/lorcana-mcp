"""Tests for pricing.py (every download stubbed)."""
from __future__ import annotations

import json
import threading
from unittest.mock import patch

import pytest

from lorcana_mcp import cache, pricing
from lorcana_mcp.pricing import (
    PriceBook, PricesUnavailable, fetch_price_table, outage_notes, price_notes, printing_lines,
    product_price, saved_printing,
)

from .price_helpers import price_table, product


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "_CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache, "_CACHE_FILE", tmp_path / "card_data.json")
    monkeypatch.setattr(cache, "_memory", {})


def _card(name, set_code, number, pid=None, **extra):
    return {"fullName": name, "setCode": set_code, "number": number,
            "externalLinks": {"tcgPlayerId": pid} if pid else {}, **extra}


# ── fetch_price_table ──────────────────────────────────────────────────────────

_GROUPS = [{"groupId": 1, "name": "Set One", "abbreviation": "1"},
           {"groupId": 2, "name": "Set Two", "abbreviation": "2"}]


def _many_groups(count):
    return [{"groupId": i, "name": f"Set {i}", "abbreviation": str(i)} for i in range(count)]


def _feed(down=()):
    """A fake tcgcsv.com with one card (product 10 or 20) and one sealed product per set."""
    def fetch(url, timeout):
        path = url.split("/71/")[1]
        if path in down:
            raise OSError("down")
        if path == "groups":
            return json.dumps({"results": _GROUPS}).encode()
        group, kind = path.split("/")
        pid = int(group) * 10
        if kind == "products":
            rows = [{"productId": pid, "name": f"Card {group}", "extendedData": [
                        {"name": "Number", "value": "5/204"}, {"name": "Rarity", "value": "Rare"}]},
                    {"productId": pid + 1, "name": "Booster Box", "extendedData": []}]
        else:
            rows = [{"productId": pid, "subTypeName": "Normal", "marketPrice": 0.06},
                    {"productId": pid, "subTypeName": "Cold Foil", "marketPrice": 0.26},
                    {"productId": pid, "subTypeName": "Holofoil", "marketPrice": None},
                    {"productId": pid + 1, "subTypeName": "Normal", "marketPrice": 150.0}]
        return json.dumps({"results": rows}).encode()
    return patch("lorcana_mcp.pricing._fetch", side_effect=fetch)


class TestFetchPriceTable:
    def test_keeps_each_finish_apart_and_skips_sealed_products(self):
        with _feed():
            table = fetch_price_table()
        assert set(table["products"]) == {"10", "20"}
        assert table["products"]["10"] == {
            "name": "Card 1", "set_name": "Set One", "set_code": "1", "number": "5/204",
            "rarity": "Rare", "prices": {"Normal": 0.06, "Cold Foil": 0.26}}
        assert table["failed_sets"] == []

    def test_complete_table_is_cached(self):
        with _feed() as fetch:
            fetch_price_table()
            calls = fetch.call_count
            fetch_price_table()
        assert fetch.call_count == calls

    @pytest.mark.parametrize("path", ["2/products", "2/prices"])
    def test_failed_set_is_reported_and_retried_soon(self, path):
        with patch("lorcana_mcp.cache.time") as t:
            t.time.return_value = 1_000_000.0
            with _feed(down=[path]):
                table = fetch_price_table()
            assert table["failed_sets"] == ["Set Two"]
            assert set(table["products"]) == {"10"}
            t.time.return_value += cache.SHORT_TTL + 1
            with _feed():
                assert set(fetch_price_table()["products"]) == {"10", "20"}

    @pytest.mark.parametrize("down", [["groups"], ["1/prices", "2/prices"]])
    def test_nothing_downloaded_raises_and_is_not_retried_at_once(self, down):
        with _feed(down=down) as fetch:
            with pytest.raises(PricesUnavailable):
                fetch_price_table()
            calls = fetch.call_count
            with pytest.raises(PricesUnavailable):
                fetch_price_table()
        assert fetch.call_count == calls


    @pytest.mark.parametrize("down", [
        ["2/products"], ["2/prices"], ["groups"], ["1/prices", "2/prices"]])
    def test_failed_set_keeps_its_earlier_prices(self, down):
        with patch("lorcana_mcp.cache.time") as t:
            t.time.return_value = 1_000_000.0
            with _feed():
                fetch_price_table()
            t.time.return_value += 25 * 3600
            with _feed(down=down):
                table = fetch_price_table()
            assert set(table["products"]) == {"10", "20"}
            assert table["products"]["20"]["prices"]["Normal"] == 0.06
            assert "Set Two" in table["stale_sets"] and table["failed_sets"] == []
            assert table["stale_sets"]["Set Two"].startswith("1970-01-1")
            t.time.return_value += cache.SHORT_TTL + 1
            with _feed():
                assert fetch_price_table()["stale_sets"] == {}

    def test_retry_downloads_only_the_failed_set(self):
        with patch("lorcana_mcp.cache.time") as t:
            t.time.return_value = 1_000_000.0
            with _feed(down=["2/prices"]):
                fetch_price_table()
            t.time.return_value += cache.SHORT_TTL + 1
            with _feed() as fetch:
                fetch_price_table()
            urls = [c.args[0].split("/71/")[1] for c in fetch.call_args_list]
            assert urls == ["groups", "2/products", "2/prices"]
            t.time.return_value = 1_000_000.0 + 86_401  # Set One is now a day old
            with _feed() as fetch:
                fetch_price_table()
            assert fetch.called

    def test_sets_download_in_parallel_with_a_short_timeout(self):
        together = threading.Barrier(4, timeout=5)  # breaks unless 4 sets run at once
        timeouts = []

        def fetch(url, timeout):
            timeouts.append(timeout)
            if url.endswith("groups"):
                return json.dumps({"results": _many_groups(4)}).encode()
            if url.endswith("products"):
                together.wait()
            return b'{"results": []}'

        with patch("lorcana_mcp.pricing._fetch", side_effect=fetch):
            assert len(pricing._download_sets(_many_groups(4))) == 4
            pricing._results("groups")
        assert set(timeouts) == {15}

    def test_gives_up_when_a_whole_batch_of_sets_fails(self):
        def fetch(url, timeout):
            if url.endswith("groups"):
                return json.dumps({"results": _many_groups(20)}).encode()
            raise TimeoutError

        with patch("lorcana_mcp.pricing._fetch", side_effect=fetch) as calls:
            with pytest.raises(PricesUnavailable):
                fetch_price_table()
        assert calls.call_count == 1 + 4

    def test_cache_is_written_once_from_the_calling_thread(self):
        writers = []
        with _feed(), patch("lorcana_mcp.pricing._cache.set",
                            side_effect=lambda *a, **k: writers.append(threading.current_thread())):
            fetch_price_table()
        assert writers == [threading.current_thread()]

    def test_ink_drop_tokens_have_prices_without_a_number(self):
        def fetch(url, timeout):
            if url.endswith("groups"):
                return json.dumps({"results": _GROUPS[:1]}).encode()
            return json.dumps({"results": [{"productId": 7, "name": "Ink Drop", "extendedData": [],
                                            "subTypeName": "Normal", "marketPrice": 0.2}]}).encode()
        with patch("lorcana_mcp.pricing._fetch", side_effect=fetch):
            assert product_price(fetch_price_table(), 7, "Normal", "") == 0.2


# ── product_price ──────────────────────────────────────────────────────────────

def test_product_price_needs_the_same_finish_and_number():
    table = price_table({676220: product("Mickey Mouse - Tiny Tim's Father",
                                         {"Normal": 0.06, "Cold Foil": 0.26}, number="140/204")})
    assert product_price(table, "676220", "Cold Foil", "140/204") == 0.26
    assert product_price(table, 676220, "Normal", "140/207") == 0.06  # set size may differ
    assert product_price(table, 676220, "Holofoil", "140/204") is None
    assert product_price(table, 676220, "Normal", "141/204") is None
    assert product_price(table, "", "Normal", "140/204") is None


# ── PriceBook ──────────────────────────────────────────────────────────────────

_NAME = "Doc - Taking Notes"
_WU = {"set_name": "Wilds Unknown", "set_code": "12"}
_PROMO = {"set_name": "Disney Lorcana Promo Cards", "set_code": "DLPC", "rarity": "Promo"}


class TestPriceBook:
    def test_lists_every_printing_and_names_the_cheapest(self):
        cards = [_card(_NAME, "12", 40, 1), _card(_NAME, "12", 210, 2)]
        book = PriceBook(cards, price_table({
            1: product(_NAME, {"Normal": 0.10}, number="40/204", **_WU),
            2: product(f"{_NAME} (Epic)", {"Holofoil": 9.0}, number="210/204", rarity="Epic", **_WU),
            # TCGplayer lists this foil as its own product; LorcanaJSON has no link to it
            3: product(f"{_NAME} (Foil)", {"Cold Foil": 1.0}, number="40/204", **_WU),
        }))
        assert [(p.label, p.rarity, p.price, p.product_id) for p in book.printings(_NAME)] == [
            ("Wilds Unknown #40, Normal", "Common", 0.10, 1),
            ("Wilds Unknown #40, Cold Foil", "Common", 1.0, 3),
            ("Wilds Unknown #210, Holofoil", "Epic", 9.0, 2),
        ]
        assert book.cheapest("doc – taking  notes").price == 0.10  # any spelling

    def test_linked_product_with_another_number_is_not_used(self):
        book = PriceBook([_card(_NAME, "12", 40, 1)],
                         price_table({1: product(_NAME, {"Normal": 0.01}, number="41/204", **_WU)}))
        assert book.cheapest(_NAME) is None

    def test_wrong_link_is_replaced_by_the_product_at_that_number(self):
        book = PriceBook([_card(_NAME, "12", 40, 1)], price_table({
            1: product("Happy - Joyful Adventurer", {"Normal": 0.01}, number="43/204", **_WU),
            2: product(_NAME, {"Normal": 0.10}, number="40/204", **_WU)}))
        assert book.cheapest(_NAME).product_id == 2

    def test_same_number_with_another_name_is_not_used(self):
        book = PriceBook([_card(_NAME, "12", 40)],
                         price_table({1: product("Someone Else", {"Normal": 0.01}, number="40/204", **_WU)}))
        assert book.cheapest(_NAME) is None

    def test_oversized_card_is_not_a_printing(self):
        book = PriceBook([_card(_NAME, "12", 40)],
                         price_table({1: product(f"{_NAME} (Oversized)", {"Cold Foil": 0.01},
                                                 number="40/204", **_WU)}))
        assert book.cheapest(_NAME) is None

    def test_promo_is_used_only_when_linked(self):
        linked = price_table({1: product(_NAME, {"Holofoil": 5.0}, number="40", **_PROMO)})
        book = PriceBook([_card(_NAME, "12", 40, 1)], linked)
        assert book.cheapest(_NAME).label == "Disney Lorcana Promo Cards #40, Holofoil"
        book = PriceBook([_card(_NAME, "12", 40)], linked)
        assert book.cheapest(_NAME) is None
        assert book.unmatched(_NAME) == [f"{_NAME}, Disney Lorcana Promo Cards #40"]

    def test_letter_variants_match_their_own_product(self):
        name = "Dalmatian Puppy - Tail Wagger"
        cards = [_card(name, "3", 4, 1, variant="a"), _card(name, "3", 4, 2, variant="b")]
        book = PriceBook(cards, price_table({
            1: product(f"{name} (4a/204)", {"Normal": 0.2}, number="4a/204", set_code="3"),
            2: product(f"{name} (4b/204)", {"Normal": 0.1}, number="4b/204", set_code="3")}))
        assert [(p.product_id, p.price) for p in book.printings(name)] == [(2, 0.1), (1, 0.2)]


def test_load_price_book_reads_the_table():
    with _feed():
        book = pricing.load_price_book([_card("Card 1", "1", 5, 10)])
    assert book.cheapest("Card 1").price == 0.06


# ── saved_printing ─────────────────────────────────────────────────────────────

_SAVED = {"Product ID": "5", "Product Name": _NAME, "Set Name": "Wilds Unknown", "Number": "40/204",
          "Rarity": "Uncommon", "Printing": "Cold Foil", "TCG Market Price": "1.25"}


def test_saved_printing_names_the_exact_printing():
    saved = saved_printing(_SAVED)
    assert (saved.label, saved.price) == ("Wilds Unknown #40, Cold Foil", 1.25)


@pytest.mark.parametrize("change", [
    {"Rarity": "Enchanted"}, {"Rarity": "Epic"}, {"Rarity": "Iconic"}, {"Rarity": "Promo"},
    {"Set Name": "Illumineer's Quest: The Great Hunny Rescue"}, {"TCG Market Price": ""}, {"Number": ""},
])
def test_saved_printing_skips_copies_that_cost_more_than_the_card(change):
    assert saved_printing({**_SAVED, **change}) is None


# ── text ───────────────────────────────────────────────────────────────────────

def _book(products, **table):
    return PriceBook([_card(_NAME, "12", 40, 1)], price_table(products, **table))


def test_printing_lines_lists_every_finish():
    book = _book({1: product(_NAME, {"Normal": 0.1, "Cold Foil": 1.0}, number="40/204", **_WU)})
    assert printing_lines(book, _NAME)[-2:] == [
        "| Wilds Unknown | #40 | Common | Normal | $0.10 |",
        "| Wilds Unknown | #40 | Common | Cold Foil | $1.00 |"]
    assert printing_lines(book, "Someone Else") == []


def test_price_notes_claims_cheapest_only_when_nothing_is_left_out():
    card = {1: product(_NAME, {"Normal": 0.1}, number="40/204", **_WU)}
    promo = {2: product(_NAME, {"Holofoil": 9.0}, number="4", **_PROMO)}
    claim = "No other printing or finish is cheaper"
    assert claim in price_notes(_book(card), [_NAME])[0]
    for book in (_book({**card, **promo}), _book(card, failed_sets=["Fabled"]),
                 _book(card, stale_sets={"Fabled": "2026-12-22"})):
        assert claim not in " ".join(price_notes(book, [_NAME]))


def test_outage_notes_name_and_date_the_sets():
    notes = outage_notes(["Fabled"], {"Winterspell": "2026-12-22"})
    assert "from an earlier day: Winterspell (2026-12-22)" in notes[0]
    assert "Fabled" in notes[1]
    assert outage_notes([], {}) == []
