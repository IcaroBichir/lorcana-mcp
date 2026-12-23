"""CSV enrichment pipeline, dreamborn generation, and collection audit."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from .api import (
    ENRICH_FIELDS, OUT_COLS, SETNAME_TO_LJCODE, PROMO_SETCODE,
    enrich_from_api, enrich_from_lj, pick_lj_card, load_all_data,
    resolve_promo_dreamborn_row, is_quest_set, is_quest_only_row,
    fetch_lorcana_json, fetch_lorcana_sets,
)
from .names import name_key, strip_promo_suffix
from .pricing import PricesUnavailable, fetch_price_table, product_price

_BLANK = ("", "", "", "", "", "", "", "", "", "")

PROMO_SET = "Disney Lorcana Promo Cards"
# Promo products TCGPlayer keeps in sets of their own. Card data is matched by
# name like any promo, but their dreamborn row isn't known.
_OTHER_PROMO_SETS = {"Disney100 Promos", "D23 Promos"}

# ── Utilities ──────────────────────────────────────────────────────────────────

def _set_code(set_name: str) -> str | None:
    """Set number of a regular set, as a string. A set newer than this package
    is looked up in LorcanaJSON's own set list."""
    code = SETNAME_TO_LJCODE.get(set_name)
    if code or not set_name:
        return code
    try:
        sets = fetch_lorcana_sets()
    except Exception:
        return None
    return next((c for c, s in sets.items() if s.get("name") == set_name and c.isdigit()), None)


_name_index: tuple[list, dict] = ([], {})


def _card_named(name: str, lj_cards: list) -> dict | None:
    """First regular LorcanaJSON card with this name, ignoring TCGPlayer's
    trailing "(...)" note. Quest-only cards (sets Q1, Q2, ...) are left out.
    The index is rebuilt only when the card list changes."""
    global _name_index
    if _name_index[0] is not lj_cards:
        index: dict = {}
        for c in lj_cards:
            if str(c.get("setCode", "")).startswith("Q"):
                continue
            index.setdefault(name_key(c.get("fullName", "")), c)
        _name_index = (lj_cards, index)
    return _name_index[1].get(name_key(strip_promo_suffix(name)))


def _num_str(number_field: str) -> str:
    try:
        return number_field.split("/")[0].strip()
    except AttributeError:
        return ""


def _num_int(number_field: str) -> int | None:
    try:
        return int(number_field.split("/")[0].strip())
    except (ValueError, AttributeError):
        return None

# ── Cache loader (from previous enriched CSV) ──────────────────────────────────

def load_csv_cache(path: str) -> dict:
    """Load enriched fields from an existing CSV, keyed by (Set Name, num, Product Name).

    Rows without card data are left out, so they are looked up again."""
    cache: dict = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if not (row.get("Card Type") or "").strip():
                continue
            num = _num_str(row.get("Number", ""))
            key = (row.get("Set Name", "").strip(), num, row.get("Product Name", "").strip())
            if key not in cache:
                cache[key] = tuple(row.get(col, "") for col in ENRICH_FIELDS)
    return cache

# ── Enrichment ─────────────────────────────────────────────────────────────────

def enrich_csv(
    input_path: str,
    output_dir: str | None = None,
    cache_path: str | None = None,
    refresh_prices: bool = False,
) -> dict:
    """
    Enrich a raw TCGPlayer CSV export with LorcanaJSON card data
    (lorcana-api.com only for cards LorcanaJSON doesn't have).

    If refresh_prices is True, each row's "TCG Market Price" becomes today's
    price of its own Product ID in its own Printing. A row keeps its old price
    if TCGplayer has none for that finish or the card number doesn't match.

    Returns a dict with keys: enriched_path, dreamborn_path, total_rows,
    cache_hits, api_fetches, unmatched, fill_rates, prices_refreshed
    (None if refresh_prices was False), prices_unavailable (True if there were
    no prices at all), failed_sets and stale_sets (see pricing.fetch_price_table)
    and prices_failed_rows (rows kept as they were because their set failed).
    """
    inp = Path(input_path)
    out_dir = Path(output_dir) if output_dir else inp.parent
    enriched_out = out_dir / f"enriched_{inp.name}"
    dreamborn_out = out_dir / f"dreamborn_{inp.name}"

    cache: dict = {}
    if cache_path:
        cache = load_csv_cache(cache_path)

    price_table = None
    if refresh_prices:
        try:
            price_table = fetch_price_table()
        except PricesUnavailable:
            pass

    with open(inp, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    # Determine which rows need fresh API data
    cache_hits = 0
    needs_api = False
    for row in rows:
        key = (row["Set Name"].strip(), _num_str(row["Number"]), row["Product Name"].strip())
        if key in cache:
            cache_hits += 1
        else:
            needs_api = True

    api_lookup, lj_lookup, lj_cards = load_all_data() if needs_api else ({}, {}, [])

    unmatched: list[str] = []
    out_rows: list[dict] = []
    prices_refreshed = 0
    prices_failed_rows = 0

    for row in rows:
        set_name = row["Set Name"].strip()
        num_s = _num_str(row["Number"])
        num_i = _num_int(row["Number"])
        name = row["Product Name"].strip()
        key = (set_name, num_s, name)

        if key in cache:
            enriched = cache[key]
        else:
            enriched = _resolve(row, set_name, num_s, num_i, name,
                                api_lookup, lj_lookup, lj_cards, unmatched)
            cache[key] = enriched

        (ink, cost, ctype, subtypes, strength, willpower, lore, inkable, keywords, abilities) = enriched

        out = {k: row.get(k, "") for k in OUT_COLS}
        out.update({
            "Ink": ink, "Ink Cost": cost, "Card Type": ctype, "Subtypes": subtypes,
            "Strength": "" if strength in ("", "None") else strength,
            "Willpower": "" if willpower in ("", "None") else willpower,
            "Lore Points": "" if lore in ("", "None") else lore,
            "Inkable": inkable, "Keywords": keywords, "Abilities": abilities,
        })

        if price_table:
            # "Product ID" is TCGplayer's product id. "TCGplayer Id" is a
            # different, secondary id that no price feed uses.
            price = product_price(price_table, row.get("Product ID") or "",
                                  (row.get("Printing") or "").strip(), row["Number"])
            if price is not None:
                out["TCG Market Price"] = f"{price:.2f}"
                prices_refreshed += 1
            elif set_name in price_table["failed_sets"]:
                prices_failed_rows += 1

        out_rows.append(out)

    with open(enriched_out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUT_COLS)
        writer.writeheader()
        writer.writerows(out_rows)

    quest_lj = lj_cards
    if not quest_lj and any(is_quest_set(r.get("Set Name", "")) for r in out_rows):
        quest_lj = fetch_lorcana_json()  # cache-hit run: still need set/number for reprints
    dreamborn_rows = _build_dreamborn_rows(out_rows, quest_lj)
    with open(dreamborn_out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["Set Number", "Card Number", "Variant", "Count"])
        writer.writeheader()
        writer.writerows(dreamborn_rows["rows"])

    fill = _fill_rates(out_rows)

    return {
        "enriched_path": str(enriched_out),
        "dreamborn_path": str(dreamborn_out),
        "total_rows": len(out_rows),
        "cache_hits": cache_hits,
        "api_fetches": len(out_rows) - cache_hits,
        "unmatched": unmatched,
        "dreamborn_rows": len(dreamborn_rows["rows"]),
        "promo_skipped": dreamborn_rows["promos"],
        "dreamborn_dropped": dreamborn_rows["dropped"],
        "quest_only": dreamborn_rows["quest"],
        "fill_rates": fill,
        "prices_refreshed": prices_refreshed if refresh_prices else None,
        "prices_unavailable": refresh_prices and price_table is None,
        "prices_failed_rows": prices_failed_rows,
        "failed_sets": price_table["failed_sets"] if price_table else [],
        "stale_sets": price_table["stale_sets"] if price_table else {},
    }


def _resolve(
    row: dict, set_name: str, num_s: str, num_i: int | None,
    name: str, api_lookup: dict, lj_lookup: dict, lj_cards: list, unmatched: list,
) -> tuple:
    if set_name == PROMO_SET or set_name in _OTHER_PROMO_SETS:
        return _resolve_promo(name, num_i, lj_lookup, lj_cards, unmatched)

    if is_quest_set(set_name):
        return _resolve_quest(set_name, num_s, name, lj_cards, unmatched)

    # LorcanaJSON has every set. lorcana-api.com covers sets 1-11 only and has
    # wrong Inkable flags in several of them, so it's the last resort.
    lettered = re.fullmatch(r"(\d+)[a-z]", num_s)  # "4a": LorcanaJSON files 4a-4e under 4
    slot = int(lettered.group(1)) if lettered else num_i
    candidates = lj_lookup.get((_set_code(set_name), slot), []) if slot is not None else []
    lj_card = pick_lj_card(candidates, name)
    if lj_card:
        return enrich_from_lj(lj_card)
    api_card = api_lookup.get((set_name, num_i))
    if api_card:
        return enrich_from_api(api_card)

    unmatched.append(f"[{set_name} #{num_s}] {name}")
    return _BLANK


def _resolve_promo(
    name: str, num_i: int | None,
    lj_lookup: dict, lj_cards: list, unmatched: list,
) -> tuple:
    sc = PROMO_SETCODE.get(name)
    lj_card = None
    if sc and num_i is not None:
        candidates = lj_lookup.get((sc, num_i), [])
        candidate = pick_lj_card(candidates, name)
        if candidate and name_key(candidate.get("fullName", "")) == name_key(name):
            lj_card = candidate
    lj_card = lj_card or _card_named(name, lj_cards)
    if lj_card:
        return enrich_from_lj(lj_card)
    unmatched.append(f"[Promo] {name}")
    return _BLANK


def _resolve_quest(
    set_name: str, num_s: str, name: str, lj_cards: list, unmatched: list,
) -> tuple:
    """Illumineer's Quest row: borrow the stats of the regular printing with the
    same full name (the alt-art foils). Quest-only cards with no regular
    printing (bosses, vines) stay blank and are listed as unmatched."""
    lj_card = _card_named(name, lj_cards)
    if lj_card:
        return enrich_from_lj(lj_card)
    unmatched.append(f"[{set_name} #{num_s}] {name} (quest-only card, no regular printing)")
    return _BLANK


def _fill_rates(rows: list[dict]) -> dict:
    total = len(rows)
    if not total:
        return {}
    return {
        field: f"{sum(1 for r in rows if r.get(field, '').strip())}/{total}"
        for field in ENRICH_FIELDS
    }

# ── Dreamborn generation ───────────────────────────────────────────────────────

def _quest_dreamborn_row(name: str, num_str: str, lj_cards: list) -> tuple[int, int] | None:
    """dreamborn files an Illumineer's Quest player-deck reprint under the set
    and number printed on the card (e.g. Mr. Incredible - Super Strong 243/204
    from The Great Hunny Rescue is Wilds Unknown #243). LorcanaJSON has that
    exact (setCode, number) entry, so require a match on both name and number."""
    try:
        num = int(num_str)
    except ValueError:
        return None
    for c in lj_cards or []:
        if c.get("number") == num and name_key(c.get("fullName", "")) == name_key(name):
            try:
                return int(c.get("setCode")), num
            except (TypeError, ValueError):
                return None
    return None


def _build_dreamborn_rows(enriched_rows: list[dict], lj_cards: list | None = None) -> dict:
    """Import rows, plus every owned row left out of them: `promos` without a
    known dreamborn row, `quest` cards, and `dropped` for anything else."""
    rows = []
    promos = []
    quest = []
    dropped = []
    for row in enriched_rows:
        set_name = row.get("Set Name", "").strip()
        num_str = row.get("Number", "").strip().split("/")[0].strip()
        printing = row.get("Printing", "").strip()
        name = row.get("Product Name", "").strip()
        count_str = row.get("Add to Quantity", "").strip()

        try:
            count = int(float(count_str)) if count_str else 0
        except ValueError:
            count = 0

        if is_quest_set(set_name):
            if count <= 0:
                continue
            playable = not is_quest_only_row(row)
            db = _quest_dreamborn_row(name, num_str, lj_cards) if playable else None
            if db:
                rows.append({
                    "Set Number": db[0],
                    "Card Number": db[1],
                    "Variant": "foil" if printing.lower() in ("holofoil", "cold foil") else "normal",
                    "Count": count,
                })
            quest.append({"num": row.get("Number", "").strip(), "name": name,
                          "set": set_name, "printing": printing, "count": count,
                          "playable": playable,
                          "dreamborn": f"{db[0]}, {db[1]}" if db else ""})
            continue

        if set_name == PROMO_SET or set_name in _OTHER_PROMO_SETS:
            if count <= 0:
                continue
            dreamborn_row = resolve_promo_dreamborn_row(name, num_str) if set_name == PROMO_SET else None
            if dreamborn_row is None:
                promos.append({"num": num_str, "name": name,
                               "printing": printing, "count": count})
                continue
            promo_set_num, promo_card_num = dreamborn_row
            rows.append({
                "Set Number": promo_set_num,
                "Card Number": promo_card_num,
                "Variant": "foil" if printing.lower() in ("holofoil", "cold foil") else "normal",
                "Count": count,
            })
            continue

        if count <= 0:
            continue
        set_code, card_num = _set_code(set_name), _num_int(num_str)
        if set_code is None or card_num is None:
            dropped.append({"set": set_name, "num": num_str, "name": name,
                            "printing": printing, "count": count})
            continue

        rows.append({
            "Set Number": int(set_code),
            "Card Number": card_num,
            "Variant": "foil" if printing.lower() in ("holofoil", "cold foil") else "normal",
            "Count": count,
        })
    return {"rows": rows, "promos": promos, "quest": quest, "dropped": dropped}

# ── Audit ──────────────────────────────────────────────────────────────────────

def audit_csv(csv_path: str) -> dict:
    """
    Compare an enriched CSV against current card data and return discrepancies.

    Returns a dict with keys: reviewed, skipped_promos, issues (list of dicts
    with card, field, csv_value, api_value) and unresolved (cards the current
    data doesn't have, so nothing could be compared).
    """
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    api_lookup, lj_lookup, lj_cards = load_all_data()

    issues: list[dict] = []
    unresolved: list[str] = []
    reviewed = 0
    skipped = 0

    for row in rows:
        set_name = row.get("Set Name", "").strip()
        num_s = _num_str(row.get("Number", ""))
        num_i = _num_int(row.get("Number", ""))
        name = row.get("Product Name", "").strip()

        if set_name == PROMO_SET or set_name in _OTHER_PROMO_SETS or is_quest_set(set_name):
            skipped += 1
            continue

        reviewed += 1

        # Get ground truth
        truth_tuple = _resolve(
            row, set_name, num_s, num_i, name,
            api_lookup, lj_lookup, lj_cards, unresolved,
        )
        if truth_tuple == _BLANK:
            continue

        truth = dict(zip(ENRICH_FIELDS, truth_tuple))
        card_label = f"[{set_name} #{num_s}] {name}"

        for field in ("Ink", "Ink Cost", "Card Type", "Subtypes", "Inkable",
                      "Strength", "Willpower", "Lore Points"):
            csv_val = row.get(field, "").strip()
            api_val = truth.get(field, "").strip()
            if csv_val != api_val:
                issues.append({
                    "card": card_label,
                    "field": field,
                    "csv_value": csv_val,
                    "api_value": api_val,
                })

    return {"reviewed": reviewed, "skipped_promos": skipped, "issues": issues,
            "unresolved": unresolved}
