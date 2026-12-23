"""Tests for enricher.py — pure helper functions (no network calls)."""
from __future__ import annotations

import csv
import io
from unittest.mock import patch

import pytest

from lorcana_mcp.enricher import _num_str, _num_int, _build_dreamborn_rows
from lorcana_mcp.pricing import PricesUnavailable
from lorcana_mcp.server import _filter_poorcana

from .price_helpers import price_table, product


# ── number parsing ─────────────────────────────────────────────────────────────

class TestNumStr:
    def test_strips_denominator(self):
        assert _num_str("61/204") == "61"

    def test_epic_card_number(self):
        assert _num_str("206/204") == "206"

    def test_already_plain(self):
        assert _num_str("61") == "61"

    def test_empty(self):
        assert _num_str("") == ""

    def test_whitespace_stripped(self):
        assert _num_str(" 42/204 ") == "42"


class TestNumInt:
    def test_parses_with_denominator(self):
        assert _num_int("61/204") == 61

    def test_parses_plain(self):
        assert _num_int("61") == 61

    def test_returns_none_on_non_numeric(self):
        assert _num_int("abc") is None

    def test_returns_none_on_empty(self):
        assert _num_int("") is None


# ── _filter_poorcana ───────────────────────────────────────────────────────────

_BASE_ROW = {
    "Product Name": "Test Card",
    "Ink": "Amber",
    "Ink Cost": "2",
    "Rarity": "Common",
    "Add to Quantity": "1",
    "Card Type": "Character",
    "Set Name": "The First Chapter",
}


def _row(**kwargs):
    return {**_BASE_ROW, **kwargs}


class TestFilterPoorcana:
    def test_includes_common(self):
        rows = [_row(Rarity="Common")]
        result = _filter_poorcana(rows)
        assert "Test Card" in result

    def test_includes_uncommon(self):
        rows = [_row(Rarity="Uncommon")]
        result = _filter_poorcana(rows)
        assert "Test Card" in result

    def test_excludes_rare(self):
        rows = [_row(Rarity="Rare")]
        result = _filter_poorcana(rows)
        assert "Test Card" not in result

    def test_excludes_legendary(self):
        rows = [_row(Rarity="Legendary")]
        result = _filter_poorcana(rows)
        assert "Test Card" not in result

    def test_counts_unique_and_copies(self):
        rows = [
            _row(Product_Name="Card A", **{"Product Name": "Card A", "Add to Quantity": "3", "Rarity": "Common"}),
            _row(Product_Name="Card B", **{"Product Name": "Card B", "Add to Quantity": "2", "Rarity": "Uncommon"}),
            _row(Product_Name="Card C", **{"Product Name": "Card C", "Add to Quantity": "1", "Rarity": "Rare"}),
        ]
        result = _filter_poorcana(rows)
        assert "2 unique cards" in result
        assert "5 total copies" in result

    def test_empty_collection_message(self):
        rows = [_row(Rarity="Legendary"), _row(Rarity="Super Rare")]
        result = _filter_poorcana(rows)
        assert "No Common or Uncommon" in result


# ── _build_dreamborn_rows ──────────────────────────────────────────────────────

class TestBuildDreambornRows:
    def _make_row(self, set_name, number, printing="Normal", qty="2"):
        return {
            "Set Name": set_name,
            "Number": number,
            "Printing": printing,
            "Add to Quantity": qty,
            "Product Name": "Test Card",
            "Ink": "Amber",
        }

    def test_normal_printing(self):
        rows = [self._make_row("The First Chapter", "61/204", "Normal", "2")]
        result = _build_dreamborn_rows(rows)
        assert result["rows"][0]["Variant"] == "normal"
        assert result["rows"][0]["Count"] == 2

    def test_holofoil_printing(self):
        rows = [self._make_row("The First Chapter", "61/204", "Holofoil", "1")]
        result = _build_dreamborn_rows(rows)
        assert result["rows"][0]["Variant"] == "foil"

    def test_cold_foil_printing(self):
        rows = [self._make_row("The First Chapter", "61/204", "Cold Foil", "1")]
        result = _build_dreamborn_rows(rows)
        assert result["rows"][0]["Variant"] == "foil"

    def test_correct_set_number(self):
        rows = [self._make_row("Rise of the Floodborn", "10/204", "Normal", "1")]
        result = _build_dreamborn_rows(rows)
        assert result["rows"][0]["Set Number"] == 2

    def test_zero_quantity_excluded(self):
        rows = [self._make_row("The First Chapter", "61/204", "Normal", "0")]
        result = _build_dreamborn_rows(rows)
        assert result["rows"] == []

    def test_promo_with_known_dreamborn_row_is_resolved(self):
        # Verified against a real dreamborn.ink export (promos-only), not just the
        # card browser display — Set Number is the plain LJ set code the promo drop
        # is tied to, and Card Number is the full "N/Series" string as one field.
        rows = [{
            "Set Name": "Disney Lorcana Promo Cards",
            "Number": "57",
            "Printing": "Holofoil",
            "Add to Quantity": "1",
            "Product Name": "Buzz Lightyear - Space Ranger",
            "Ink": "Emerald",
        }]
        result = _build_dreamborn_rows(rows)
        assert result["promos"] == []
        assert result["rows"] == [{
            "Set Number": 12, "Card Number": "57/P3", "Variant": "foil", "Count": 1,
        }]

    def test_promo_disambiguated_by_tcgplayer_number(self):
        # "Minnie Mouse - Pirate Lookout" has two distinct promo prints in dreamborn's
        # export (12/P2 and 17/P3) — TCGPlayer's own promo Number ("12" here) is what
        # picks the right one.
        rows = [{
            "Set Name": "Disney Lorcana Promo Cards",
            "Number": "12",
            "Printing": "Cold Foil",
            "Add to Quantity": "1",
            "Product Name": "Minnie Mouse - Pirate Lookout",
            "Ink": "Ruby",
        }]
        result = _build_dreamborn_rows(rows)
        assert result["promos"] == []
        assert result["rows"] == [{
            "Set Number": 6, "Card Number": "12/P2", "Variant": "foil", "Count": 1,
        }]

    def test_promo_name_with_trailing_paren_suffix_is_normalized(self):
        # TCGPlayer names this printing "Woody - Jungle Guide (Store Championship
        # Participant)" — dreamborn's export just calls it "Woody - Jungle Guide".
        rows = [{
            "Set Name": "Disney Lorcana Promo Cards",
            "Number": "53",
            "Printing": "Normal",
            "Add to Quantity": "5",
            "Product Name": "Woody - Jungle Guide (Store Championship Participant)",
            "Ink": "Amber",
        }]
        result = _build_dreamborn_rows(rows)
        assert result["promos"] == []
        assert result["rows"] == [{
            "Set Number": 12, "Card Number": "53/P3", "Variant": "normal", "Count": 5,
        }]

    def test_unknown_promo_goes_to_skipped(self):
        rows = [{
            "Set Name": "Disney Lorcana Promo Cards",
            "Number": "4",
            "Printing": "Holofoil",
            "Add to Quantity": "1",
            "Product Name": "Maleficent - Not A Real Promo",
            "Ink": "Amethyst",
        }]
        result = _build_dreamborn_rows(rows)
        assert result["rows"] == []
        assert len(result["promos"]) == 1
        assert result["promos"][0]["name"] == "Maleficent - Not A Real Promo"


# ── enrich_csv — refresh_prices ─────────────────────────────────────────────────

_RAW_HEADER = [
    "Product ID", "TCGplayer Id", "Product Line", "Set Name", "Product Name",
    "Title", "Number", "Rarity", "Condition", "Printing",
    "TCG Market Price", "TCG Direct Low", "TCG Low Price With Shipping", "TCG Low Price",
    "Total Quantity", "Add to Quantity", "TCG Marketplace Price", "Photo URL",
]


def _write_raw_csv(tmp_path, product_id="692010", market_price="3.00"):
    row = {h: "" for h in _RAW_HEADER}
    row.update({
        # Product ID is TCGPlayer's actual product/listing ID — the one that
        # matches LorcanaJSON's externalLinks.tcgPlayerId and tcgcsv.com's
        # productId. TCGplayer Id is a different, unrelated secondary ID —
        # deliberately set to something that would never match, to catch any
        # regression back to keying off the wrong column.
        "Product ID": product_id, "TCGplayer Id": "9272345", "Product Line": "Disney Lorcana",
        "Set Name": "The First Chapter", "Product Name": "Goofy - Musketeer",
        "Number": "4/204", "Rarity": "Uncommon", "Condition": "Near Mint", "Printing": "Normal",
        "TCG Market Price": market_price, "Add to Quantity": "2",
    })
    path = tmp_path / "raw.csv"
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_RAW_HEADER)
        writer.writeheader()
        writer.writerow(row)
    return path


def _api_card():
    return {
        "Color": "Amber", "Cost": 5, "Type": "Character", "Classifications": "Dreamborn/Hero",
        "Strength": 3, "Willpower": 6, "Lore": 1, "Inkable": True, "Body_Text": "",
    }


def _prices(by_pid, finish="Normal", number="4/204"):
    return patch("lorcana_mcp.enricher.fetch_price_table", return_value=price_table({
        pid: product("Goofy - Musketeer", {finish: price}, number=number)
        for pid, price in by_pid.items()}))


class TestEnrichCsvRefreshPrices:
    @pytest.mark.parametrize("table", [
        dict(finish="Cold Foil"),    # the row is Normal, only the foil has a price
        dict(number="5/204"),        # the product has another card number
    ])
    def test_another_printings_price_is_never_used(self, tmp_path, table):
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="692010", market_price="3.00")
        with patch("lorcana_mcp.enricher.load_all_data", return_value=({}, {}, [])), \
             _prices({692010: 9.99}, **table):
            result = enrich_csv(str(raw), refresh_prices=True)
        assert result["prices_refreshed"] == 0
        with open(result["enriched_path"]) as f:
            assert next(csv.DictReader(f))["TCG Market Price"] == "3.00"

    def test_price_outage_keeps_old_prices_and_still_enriches(self, tmp_path):
        from lorcana_mcp.server import enrich_csv
        raw = _write_raw_csv(tmp_path)
        with patch("lorcana_mcp.enricher.load_all_data",
                   return_value=({("The First Chapter", 4): _api_card()}, {}, [])), \
             patch("lorcana_mcp.enricher.fetch_price_table", side_effect=PricesUnavailable("down")):
            out = enrich_csv(str(raw), refresh_prices=True)
        assert "Enrichment complete" in out
        assert "0/1 (1 kept the old price: 1 because prices could not be downloaded)" in out

    def test_failed_and_stale_sets_are_named(self, tmp_path):
        from lorcana_mcp.server import enrich_csv
        raw = _write_raw_csv(tmp_path)
        with patch("lorcana_mcp.enricher.load_all_data", return_value=({}, {}, [])), \
             patch("lorcana_mcp.enricher.fetch_price_table", return_value=price_table(
                 {}, failed_sets=["The First Chapter"], stale_sets={"Fabled": "2026-12-22"})):
            out = enrich_csv(str(raw), refresh_prices=True)
        assert "0/1 (1 kept the old price: 1 because prices could not be downloaded)" in out
        assert "Prices are missing for these sets, because the download failed: The First Chapter" in out
        assert "Fabled (2026-12-22)" in out

    def test_price_keeps_two_decimals(self, tmp_path):
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="692010")
        with patch("lorcana_mcp.enricher.load_all_data", return_value=({}, {}, [])), \
             _prices({692010: 0.2}):
            result = enrich_csv(str(raw), refresh_prices=True)
        with open(result["enriched_path"]) as f:
            assert next(csv.DictReader(f))["TCG Market Price"] == "0.20"

    def test_refresh_prices_overwrites_market_price(self, tmp_path):
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="692010", market_price="3.00")

        with patch("lorcana_mcp.enricher.load_all_data",
                   return_value=({("The First Chapter", 4): _api_card()}, {}, [])), \
             _prices({692010: 9.99}):
            result = enrich_csv(str(raw), refresh_prices=True)

        assert result["prices_refreshed"] == 1
        with open(result["enriched_path"]) as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["TCG Market Price"] == "9.99"

    def test_refresh_prices_false_leaves_original_price(self, tmp_path):
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="692010", market_price="3.00")

        with patch("lorcana_mcp.enricher.load_all_data",
                   return_value=({("The First Chapter", 4): _api_card()}, {}, [])), \
             patch("lorcana_mcp.enricher.fetch_price_table") as mock_prices:
            result = enrich_csv(str(raw), refresh_prices=False)

        mock_prices.assert_not_called()
        assert result["prices_refreshed"] is None
        with open(result["enriched_path"]) as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["TCG Market Price"] == "3.00"

    def test_refresh_prices_no_match_keeps_original(self, tmp_path):
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="692010", market_price="3.00")

        with patch("lorcana_mcp.enricher.load_all_data",
                   return_value=({("The First Chapter", 4): _api_card()}, {}, [])), \
             _prices({99999: 1.0}):
            result = enrich_csv(str(raw), refresh_prices=True)

        assert result["prices_refreshed"] == 0
        with open(result["enriched_path"]) as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["TCG Market Price"] == "3.00"

    def test_refresh_prices_missing_product_id_skipped(self, tmp_path):
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="", market_price="3.00")

        with patch("lorcana_mcp.enricher.load_all_data",
                   return_value=({("The First Chapter", 4): _api_card()}, {}, [])), \
             _prices({692010: 9.99}):
            result = enrich_csv(str(raw), refresh_prices=True)

        assert result["prices_refreshed"] == 0
        with open(result["enriched_path"]) as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["TCG Market Price"] == "3.00"

    def test_refresh_prices_does_not_match_on_tcgplayer_id_column(self, tmp_path):
        # regression guard: "TCGplayer Id" (9272345) must NOT be used for matching
        from lorcana_mcp.enricher import enrich_csv
        raw = _write_raw_csv(tmp_path, product_id="692010", market_price="3.00")

        with patch("lorcana_mcp.enricher.load_all_data",
                   return_value=({("The First Chapter", 4): _api_card()}, {}, [])), \
             _prices({9272345: 9.99}):
            result = enrich_csv(str(raw), refresh_prices=True)

        assert result["prices_refreshed"] == 0
        with open(result["enriched_path"]) as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["TCG Market Price"] == "3.00"


# ── Illumineer's Quest rows: playable reprints vs quest-only cards ─────────────

_IQ = "Illumineer's Quest: The Great Hunny Rescue"
_FOIL = {"Set Name": _IQ, "Number": "243/204", "Printing": "Cold Foil", "Add to Quantity": "1",
         "Product Name": "Mr. Incredible - Super Strong", "Ink": "Ruby", "Card Type": "Character",
         "Rarity": "Common"}
_VINE = {"Set Name": _IQ, "Number": "7/37", "Printing": "Normal", "Add to Quantity": "1",
         "Product Name": "Yzma - Made by the Vine", "Ink": "", "Card Type": "", "Rarity": "Common"}


class TestQuestCards:
    def test_set_and_row_classification(self):
        from lorcana_mcp.api import is_quest_set, is_quest_only_row
        assert is_quest_set(_IQ) and is_quest_set("Illumineer's Quest: Deep Trouble")
        assert not is_quest_set("Hyperia City") and not is_quest_set("")
        assert not is_quest_only_row(_FOIL)
        assert is_quest_only_row(_VINE)
        assert not is_quest_only_row({"Set Name": "Hyperia City", "Card Type": ""})

    def test_raw_export_without_card_types_keeps_quest_reprints(self):
        from lorcana_mcp.api import is_quest_only_row
        raw = {k: v for k, v in _FOIL.items() if k != "Card Type"}
        assert not is_quest_only_row(raw)

    def test_dreamborn_rows(self):
        lj = [{"fullName": "Mr. Incredible - Super Strong", "setCode": "12", "number": 127},
              {"fullName": "Mr. Incredible - Super Strong", "setCode": "12", "number": 243}]
        result = _build_dreamborn_rows([_FOIL, _VINE], lj)
        # Reprint filed under the set/number printed on the card; quest-only card left out.
        assert result["rows"] == [{"Set Number": 12, "Card Number": 243, "Variant": "foil", "Count": 1}]
        status = {q["name"]: (q["playable"], q["dreamborn"]) for q in result["quest"]}
        assert status == {"Mr. Incredible - Super Strong": (True, "12, 243"),
                          "Yzma - Made by the Vine": (False, "")}

    def test_reprint_without_exact_number_is_listed_not_guessed(self):
        lj = [{"fullName": "Mr. Incredible - Super Strong", "setCode": "12", "number": 127}]
        result = _build_dreamborn_rows([_FOIL], lj)
        assert result["rows"] == [] and result["quest"][0]["dreamborn"] == ""

    def test_foil_borrows_regular_printing_stats(self):
        from lorcana_mcp.enricher import _resolve_quest
        lj = [{"fullName": "Mr. Incredible - Super Strong", "color": "Ruby", "cost": 5,
               "type": "Character", "strength": 5, "willpower": 5, "lore": 2, "inkwell": True}]
        unmatched = []
        out = _resolve_quest(_IQ, "243", "Mr. Incredible - Super Strong", lj, unmatched)
        assert out[0] == "Ruby" and str(out[1]) == "5" and not unmatched

    def test_vine_card_reported_quest_only(self):
        from lorcana_mcp.enricher import _resolve_quest
        unmatched = []
        _resolve_quest(_IQ, "7", "Yzma - Made by the Vine", [], unmatched)
        assert "quest-only" in unmatched[0]

    def test_poorcana(self):
        assert "1 unique" in _filter_poorcana([_FOIL]) or "Mr. Incredible" in _filter_poorcana([_FOIL])
        assert "No Common or Uncommon" in _filter_poorcana([_VINE])

    def test_owned_counts(self, tmp_path):
        from lorcana_mcp.collection import load_collection_csv
        p = tmp_path / "c.csv"
        cols = ["Set Name", "Product Name", "Card Type", "Add to Quantity", "TCG Market Price"]
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerow({"Set Name": "Wilds Unknown", "Product Name": "Mr. Incredible - Super Strong",
                        "Card Type": "Character", "Add to Quantity": "3", "TCG Market Price": "1.00"})
            w.writerow({k: _FOIL.get(k, "7.53") for k in cols})
            w.writerow({k: _VINE.get(k, "0.50") for k in cols})
        counts, _ = load_collection_csv(str(p))
        assert counts["mr incredible super strong"] == 4
        assert "yzma made by the vine" not in counts


# ── enrich_csv / audit_csv — card data sources and edge cases ──────────────────

_LJ = [
    {"fullName": "Chomp!", "name": "Chomp!", "setCode": "10", "number": 129, "color": "Ruby",
     "cost": 2, "type": "Action", "subtypes": [], "inkwell": True},
    {"fullName": "Héctor Rivera - Gone to Pieces", "name": "Héctor Rivera", "setCode": "14",
     "number": 121, "color": "Emerald", "cost": 3, "type": "Character", "subtypes": ["Storyborn"],
     "strength": 2, "willpower": 3, "lore": 1, "inkwell": True},
    {"fullName": "Woody - Jungle Guide", "name": "Woody", "setCode": "12", "number": 24,
     "color": "Amber", "cost": 5, "type": "Character", "subtypes": ["Toy"],
     "strength": 1, "willpower": 5, "lore": 2, "inkwell": False},
]
# lorcana-api.com really does say Inkable: False for every Whispers in the Well card.
_API = {("Whispers in the Well", 129): {"Color": "Ruby", "Cost": 2, "Type": "Action", "Inkable": False}}


def _raw_row(set_name, number, name, **extra):
    return {"Product ID": "1", "Set Name": set_name, "Number": number, "Product Name": name,
            "Printing": "Normal", "Add to Quantity": "1", **extra}


def _enrich(tmp_path, rows, encoding="utf-8", **kwargs):
    from lorcana_mcp.api import build_lj_lookup
    from lorcana_mcp.enricher import enrich_csv
    path = tmp_path / "raw.csv"
    _write_csv(path, rows, _RAW_HEADER, encoding)
    with patch("lorcana_mcp.enricher.load_all_data", return_value=(_API, build_lj_lookup(_LJ), _LJ)), \
         patch("lorcana_mcp.enricher.fetch_lorcana_sets",
               return_value={"15": {"name": "Into the Inkdark"}, "Q1": {"name": "Some Quest"}}):
        result = enrich_csv(str(path), **kwargs)
    with open(result["enriched_path"], encoding="utf-8") as f:
        return result, list(csv.DictReader(f))


def _write_csv(path, rows, header, encoding="utf-8"):
    with open(path, "w", newline="", encoding=encoding) as f:
        writer = csv.DictWriter(f, fieldnames=header)
        writer.writeheader()
        writer.writerows({h: r.get(h, "") for h in header} for r in rows)


def _audit(path):
    from lorcana_mcp.api import build_lj_lookup
    from lorcana_mcp.enricher import audit_csv
    with patch("lorcana_mcp.enricher.load_all_data", return_value=(_API, build_lj_lookup(_LJ), _LJ)):
        return audit_csv(str(path))


class TestEnrichCardData:
    def test_lorcana_json_wins_over_lorcana_api(self, tmp_path):
        _, rows = _enrich(tmp_path, [_raw_row("Whispers in the Well", "129/204", "Chomp!")])
        assert rows[0]["Inkable"] == "Yes"

    def test_blank_rows_in_cache_file_are_looked_up_again(self, tmp_path):
        from lorcana_mcp.api import OUT_COLS
        row = _raw_row("Hyperia City", "121/204", "Hector Rivera - Gone to Pieces")
        old = tmp_path / "old.csv"
        _write_csv(old, [row], OUT_COLS)
        result, rows = _enrich(tmp_path, [row], cache_path=str(old))
        assert rows[0]["Card Type"] == "Character"
        assert result["cache_hits"] == 0

    def test_promo_with_suffix_gets_base_card_data(self, tmp_path):
        result, rows = _enrich(tmp_path, [_raw_row(
            "Disney Lorcana Promo Cards", "53", "Woody - Jungle Guide (Store Championship Participant)")])
        assert rows[0]["Card Type"] == "Character"
        assert result["unmatched"] == []

    def test_utf8_bom_does_not_blank_the_first_column(self, tmp_path):
        _, rows = _enrich(tmp_path, [_raw_row("Whispers in the Well", "129/204", "Chomp!",
                                              **{"Product ID": "650000"})], encoding="utf-8-sig")
        assert rows[0]["Product ID"] == "650000"

    def test_every_row_left_out_of_dreamborn_is_reported(self, tmp_path):
        result, _ = _enrich(tmp_path, [
            _raw_row("Into the Inkdark", "5/204", "New Card"),   # set known only to LorcanaJSON
            _raw_row("D23 Promos", "1", "Woody - Jungle Guide"),
            _raw_row("Hyperia City", "", "Ink Drop"),
            _raw_row("Unknown Set", "7/204", "Mystery"),
        ])
        with open(result["dreamborn_path"]) as f:
            assert [(r["Set Number"], r["Card Number"]) for r in csv.DictReader(f)] == [("15", "5")]
        assert [p["name"] for p in result["promo_skipped"]] == ["Woody - Jungle Guide"]
        assert [d["name"] for d in result["dreamborn_dropped"]] == ["Ink Drop", "Mystery"]


class TestAudit:
    def test_reports_wrong_and_blank_fields_and_unresolved_cards(self, tmp_path):
        from lorcana_mcp.api import OUT_COLS
        path = tmp_path / "enriched.csv"
        _write_csv(path, [
            _raw_row("Whispers in the Well", "129/204", "Chomp!", Ink="Ruby", Inkable="No",
                     **{"Ink Cost": "2", "Card Type": "Action", "Strength": "0"}),
            _raw_row("Hyperia City", "121/204", "Hector Rivera - Gone to Pieces"),
            _raw_row("Hyperia City", "", "Ink Drop"),
        ], OUT_COLS)
        result = _audit(path)
        found = {(i["card"].split("] ")[1], i["field"], i["csv_value"], i["api_value"])
                 for i in result["issues"]}
        assert ("Chomp!", "Inkable", "No", "Yes") in found
        assert ("Chomp!", "Strength", "0", "") in found
        assert ("Hector Rivera - Gone to Pieces", "Card Type", "", "Character") in found
        assert result["unresolved"] == ["[Hyperia City #] Ink Drop"]


def test_quest_only_card_stays_blank_although_lorcana_json_has_it():
    from lorcana_mcp.enricher import _BLANK, _resolve_quest
    lj = [{"fullName": "Yzma - Made by the Vine", "setCode": "Q3", "number": 7, "type": "Character"}]
    unmatched = []
    assert _resolve_quest(_IQ, "7", "Yzma - Made by the Vine", lj, unmatched) == _BLANK
    assert "quest-only" in unmatched[0]


def test_lettered_number_gets_card_data():
    from lorcana_mcp.api import build_lj_lookup
    from lorcana_mcp.enricher import _resolve
    lj = [{"fullName": "Dalmatian Puppy - Tail Wagger", "name": "Dalmatian Puppy", "setCode": "3",
           "number": 4, "variant": v, "type": "Character"} for v in "ab"]
    out = _resolve({}, "Into the Inklands", "4b", None, "Dalmatian Puppy - Tail Wagger (4b/204)",
                   {}, build_lj_lookup(lj), lj, [])
    assert out[2] == "Character"


def test_poorcana_groups_old_and_new_dual_ink_spelling_together():
    out = _filter_poorcana([_row(Ink="Amber, Steel"), _row(Ink="Amber-Steel")])
    assert out.count("### Amber") == 1


def test_pick_lj_card_ignores_accents_at_a_shared_number():
    from lorcana_mcp.api import pick_lj_card
    other = {"fullName": "Belle - Always Reading", "name": "Belle"}
    assert pick_lj_card([other, _LJ[1]], "Hector Rivera - Gone to Pieces") is _LJ[1]
