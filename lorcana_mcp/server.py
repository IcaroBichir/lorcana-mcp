from __future__ import annotations

import csv
from collections import Counter
from importlib.metadata import PackageNotFoundError, version as _pkg_version

from mcp.server.fastmcp import FastMCP

from .api import (
    match_card, card_key, card_text_from_lj, LJCODE_TO_SETNAME, SETNAME_TO_LJCODE,
    fetch_duels_ink, build_duels_lookup, duels_card_for, legal_formats, is_quest_only_card,
    DUELS_FORMAT_LABELS, lj_card_format_legal,
    fetch_lorcana_json, fetch_lorcana_sets, filter_cards, filter_by_format,
    _card_colors, resolve_card as _resolve_card,
    singer_value, is_song, find_song_singers, is_quest_only_row,
    fetch_format_coconut_cards, resolve_coconut_card,
    is_banned, banned_formats, card_full_name, BAN_LIST_DATE,
)
from .enricher import enrich_csv as _enrich_csv, audit_csv as _audit_csv
from .pricing import (
    SOURCE as PRICE_SOURCE, Printing, load_price_book, outage_notes, price_notes,
    printing_lines, saved_printing,
)
from .deck import analyze_deck as _analyze_deck, what_am_i_missing as _what_am_i_missing
from .deckbuilder import (
    build_candidate_pool, allocate_deck, rotation_safe_set_codes, preview_set_codes, summarize_picks,
    resolve_theme, compute_theme_synergy, best_theme_ink_pair, is_theme_member, is_theme_payoff,
    compute_shift_synergy, compute_coconut_synergy, ensure_coconut_associated_card,
    coconut_copy_caps, strip_associated_copy_rule, printed_copy_limit,
)
from .sealed import (
    INK_COLORS as SEALED_INKS, SEALED_DECK_SIZE, resolve_pool as resolve_sealed_pool,
    build_sealed_deck as _build_sealed_deck, card_colors_label as sealed_colors_label,
    _color_subset_ok as _sealed_subset,
)
from .meta import format_meta_snapshot
from .names import name_key, strip_promo_suffix
from .update_check import startup_stderr_notice, get_meta_notice

mcp = FastMCP(
    "Lorcana",
    instructions=(
        "Use these tools to enrich Disney Lorcana TCG collection exports from TCGPlayer, "
        "look up individual card data, resolve an informal/misspelled card name, "
        "search the full card pool by filters, find characters that can sing a given song, "
        "compare every printing of a card side by side (list_printings), "
        "filter a collection by play format, "
        "audit an enriched collection for stale or wrong card data, "
        "analyze a deck list for curve, composition, and format legality, "
        "check a deck list against your collection for what's missing and its cost to complete, "
        "or automatically build a legal decklist for an ink pair/format from your collection, "
        "an ideal deck priced to complete, or the full market-price build. "
        "For prerelease/Sealed events, build_sealed_deck turns an opened card pool "
        "(a typed list, or card names/collector numbers read from a photo) into the "
        "best 40-card deck. "
        "Also available: a hand-maintained Core Constructed metagame snapshot (tier list "
        "plus recent tournament results) for players asking what's currently strong. "
        "After a game on duels.ink, analyze_game_log reviews a pasted game log and gives "
        "tips; ask which deck the player was on if you don't know, and pass it along."
    ),
)


def _set_server_version(server: FastMCP) -> None:
    """Report this package's version instead of the MCP SDK's. FastMCP has no
    public setting for it, so a change to the private attribute or a checkout
    that isn't installed just leaves the default."""
    try:
        server._mcp_server.version = _pkg_version("lorcana-mcp")
    except (AttributeError, PackageNotFoundError):
        pass


_set_server_version(mcp)


def _load_collection_csv(csv_path: str) -> tuple[dict[str, int], dict[str, Printing]]:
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

            try:
                qty = int(float(row.get("Add to Quantity", "0") or "0"))
            except ValueError:
                qty = 0
            if qty > 0:
                counts[key] = counts.get(key, 0) + qty

            saved = saved_printing(row)
            if saved and (key not in prices or saved.price < prices[key].price):
                prices[key] = saved

    return counts, prices


def _load_owned_counts(csv_path: str) -> dict[str, int]:
    """card_key(Product Name) -> total owned quantity."""
    return _load_collection_csv(csv_path)[0]


def _price_missing_entries(entries: list[dict], owned_prices: dict[str, Printing]) -> dict:
    """Price each {"name","needed","owned","missing"} entry at its cheapest
    printing on TCGplayer. The price saved in the collection file is only used
    for a card TCGplayer has no price for.

    Order-preserving: `entries` in the result adds `printing`, `unit_price`,
    `line_cost` (None if unpriced) and `is_saved` (True for a price from the
    collection file). `owned_prices` is keyed by card_key, as
    _load_collection_csv returns it. `priced`/`unpriced` are subsets for summary counts.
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


def _price_text(entry: dict) -> str:
    """"$1.14: 3 × $0.38, Winterspell #140, Normal" for one priced entry."""
    if entry["unit_price"] is None:
        return "price unknown"
    text = (f"${entry['line_cost']:.2f}: {entry['missing']} × ${entry['unit_price']:.2f}, "
            f"{entry['printing'].label}")
    return text + (" — price saved in your collection file" if entry["is_saved"] else "")


def _price_notes(priced: dict) -> list[str]:
    """Where the prices of a _price_missing_entries result come from, and what's missing."""
    notes = []
    if any(not e["is_saved"] for e in priced["priced"]):
        notes.append(f"_{PRICE_SOURCE}, cheapest printing of each card — "
                     "a daily snapshot, not a quote._")
    if priced["live_price_failed"]:
        notes.append("_Could not fetch live TCGplayer prices"
                     + (" — saved prices from your collection file are used instead and may be old._"
                        if priced["priced"] else " — cost estimate unavailable._"))
    return notes + priced["outage_notes"]


@mcp.tool()
def enrich_csv(input_path: str, cache_path: str = "", refresh_prices: bool = False) -> str:
    """
    Enrich a raw TCGPlayer Lorcana CSV export with full card data — the
    required first step before any other tool here can read your collection
    (`filter_collection`, `audit_csv`, `what_am_i_missing`, `build_deck`, and
    `find_song_synergies`'s `collection_csv` all expect this tool's output,
    not the raw TCGPlayer export).

    Fetches card data from LorcanaJSON for every set (lorcana-api.com is only
    a fallback for a card LorcanaJSON lacks) and adds Ink color, Ink Cost,
    Card Type, Subtypes, Strength, Willpower, Lore Points, Inkable, Keywords,
    and Abilities to each row. Downloads are disk-cached 24h, so a second run
    soon after the first is fast regardless of `cache_path`.

    Behavior: writes two new files next to the input — never modifies
    `input_path` itself — and always reports fill-rate stats per column plus
    any cards it couldn't match (usually a name typo in the export, or a
    brand-new card the APIs haven't indexed yet). Promo cards (Set Name
    "Disney Lorcana Promo Cards") are matched by name against their
    non-promo equivalent for stats, and separately resolved to a
    dreamborn.ink-importable `(Set Number, Card Number)` row when this
    server's built-in promo table covers that card. Any owned row that can't
    go into the dreamborn file is listed for manual entry rather than guessed
    or dropped silently. Illumineer's
    Quest rows (co-op box cards, set "Illumineer's Quest: ...") are listed in
    their own table. Player-deck cards (incl. the alt-art foils) are reprints:
    they get the regular printing's data, count as normal legal copies, and go
    into the dreamborn file under the set/number printed on the card. Scenario/villain deck cards, Vinelings and
    tokens have no regular printing: they're classified quest-only (blank card
    data, never owned or legal in Core, Infinity, Coconut or Poorcana). `cache_path`
    copies the card data of rows already filled in that prior enriched CSV;
    new cards and rows that were blank there are looked up.

    Writes two output files next to the input (an input that is already called
    enriched_x.csv gives enriched_enriched_x.csv):
      enriched_{filename}  — enriched collection CSV
      dreamborn_{filename} — import-ready CSV for dreamborn.ink

    Usage guidelines: run this on every fresh TCGPlayer export before doing
    anything else with it. `cache_path` is optional and saves little time; leave
    it out to pick up corrected card data, because it copies the old values,
    mistakes included. Use `refresh_prices=True` to bring an existing enriched
    CSV's prices current without a fresh TCGPlayer export. Card data is looked
    up again too, unless you also pass that same file as `cache_path`. Leave
    it off for a same-day fresh export, whose prices are already current.

    Args:
        input_path: Absolute path to the raw TCGPlayer CSV export.
        cache_path: Optional path to a previous enriched CSV whose card data is
                    copied instead of looked up again.
        refresh_prices: If True, set each row's TCG Market Price to today's
                        TCGplayer market price (via tcgcsv.com) of that exact
                        printing: its own Product ID, card number and finish
                        (Normal, Holofoil, Cold Foil). A row whose finish has
                        no price keeps its old one and isn't counted as
                        refreshed. Sets that couldn't be downloaded are named.
    """
    try:
        result = _enrich_csv(input_path, cache_path=cache_path or None, refresh_prices=refresh_prices)
    except FileNotFoundError as e:
        return f"Error: {e}"
    except Exception as e:
        return f"Enrichment failed: {e}"

    fill = result["fill_rates"]
    fill_lines = "\n".join(f"  {f}: {v}" for f, v in fill.items())

    unmatched_block = ""
    if result["unmatched"]:
        unmatched_block = "\n\nUnmatched cards (no API entry found):\n" + "\n".join(
            f"  {u}" for u in result["unmatched"]
        )

    promo_block = ""
    if result["promo_skipped"]:
        rows = [f"| {p['num']} | {p['name']} | {p['printing']} | {p['count']} |"
                for p in result["promo_skipped"]]
        promo_block = (
            "\n\nPromo cards (add manually in dreamborn.ink):\n"
            "| # | Name | Printing | Qty |\n"
            "|---|------|----------|-----|\n" +
            "\n".join(rows)
        )

    dropped_block = ""
    if result.get("dreamborn_dropped"):
        dropped_block = (
            "\n\nLeft out of the dreamborn file, no usable set or card number (add manually):\n"
            "| Set | # | Name | Printing | Qty |\n"
            "|-----|---|------|----------|-----|\n" +
            "\n".join(f"| {d['set']} | {d['num'] or '—'} | {d['name']} | {d['printing']} | {d['count']} |"
                      for d in result["dreamborn_dropped"])
        )

    quest_block = ""
    if result.get("quest_only"):
        rows = [f"| {q['num']} | {q['name']} | {q['printing']} | {q['count']} | "
                f"{'playable reprint' if q['playable'] else 'quest-only'} | "
                f"{q.get('dreamborn') or 'add manually'} |"
                for q in result["quest_only"]]
        quest_block = (
            "\n\nIllumineer's Quest cards. Player-deck reprints count as normal legal "
            "copies and go into the dreamborn file under the set and number printed on "
            "the card. Quest-only cards (scenario deck, Vinelings, tokens) are not "
            "playable in Core, Infinity, Coconut or other regular formats and are never "
            "counted as owned:\n"
            "| # | Name | Printing | Qty | Status | dreamborn (Set, Card) |\n"
            "|---|------|----------|-----|--------|------------------------|\n" +
            "\n".join(rows)
        )

    prices_line = ""
    if result["prices_refreshed"] is not None:
        kept = result["total_rows"] - result["prices_refreshed"]
        failed = kept if result["prices_unavailable"] else result["prices_failed_rows"]
        reasons = []
        if failed:
            reasons.append(f"{failed} because prices could not be downloaded")
        if kept > failed:
            reasons.append(f"{kept - failed} without a TCGplayer price for that exact printing")
        prices_line = f"  Prices refreshed: {result['prices_refreshed']}/{result['total_rows']}" + (
            f" ({kept} kept the old price: {', '.join(reasons)})\n" if kept else "\n")
        prices_line += "".join(
            f"  {note}\n" for note in outage_notes(result["failed_sets"], result["stale_sets"]))

    return (
        f"Enrichment complete.\n\n"
        f"Output files:\n"
        f"  Enriched:  {result['enriched_path']}\n"
        f"  Dreamborn: {result['dreamborn_path']}\n\n"
        f"Stats:\n"
        f"  Total rows:   {result['total_rows']}\n"
        f"  Cache hits:   {result['cache_hits']}\n"
        f"  API fetches:  {result['api_fetches']}\n"
        f"  Dreamborn rows written: {result['dreamborn_rows']}\n"
        f"{prices_line}\n"
        f"Fill rates:\n{fill_lines}"
        f"{unmatched_block}"
        f"{promo_block}"
        f"{dropped_block}"
        f"{quest_block}"
    )


_BAN_FORMAT_LABELS = {"core": "Core Constructed", "infinity": "Infinity Constructed",
                      "coconut": "Format Coconut"}


def _ban_format_label(fmt: str) -> str:
    return _BAN_FORMAT_LABELS.get(fmt, DUELS_FORMAT_LABELS.get(fmt, fmt))


def _format_card_detail(card: dict) -> str:
    """Full stats/abilities/legality block for a single resolved card."""
    set_display = LJCODE_TO_SETNAME.get(str(card.get("setCode")), f"Set {card.get('setCode')}")
    abilities_text = card_text_from_lj(card)

    keywords = []
    for ab in card.get("abilities", []):
        if ab.get("type") == "keyword":
            keywords.append(ab.get("fullText", ab.get("keyword", "")))

    strength = card.get("strength", "")
    willpower = card.get("willpower", "")
    lore = card.get("lore", "")
    stats = " | ".join(filter(None, [
        f"STR {strength}" if strength != "" else "",
        f"WIL {willpower}" if willpower != "" else "",
        f"Lore {lore}" if lore != "" else "",
    ])) or "—"

    subtypes = ", ".join(card.get("subtypes", [])) or "—"

    lines = [
        f"**{card.get('fullName', '—')}**",
        f"Set: {set_display} (#{card.get('number')})",
        f"Ink: {card.get('color', '—')}  |  Cost: {card.get('cost', '—')}  |  Inkable: {'Yes' if card.get('inkwell') else 'No'}",
        f"Type: {card.get('type', '—')}  |  Subtypes: {subtypes}",
        f"Stats: {stats}",
        f"Rarity: {card.get('rarity', '—')}",
    ]
    if keywords:
        lines.append(f"Keywords: {', '.join(keywords)}")

    # Supplement with duels.ink: legality + image + structured abilities
    duels_card = _duels_lookup_card(card)
    bans = banned_formats(card_full_name(card))
    if bans:
        lines.append(
            "**BANNED** in: " + ", ".join(_ban_format_label(f) for f in bans)
            + f" (official ban list as of {BAN_LIST_DATE})"
        )
    if is_quest_only_card(card):
        lines.append("Legal in: no format (Illumineer's Quest co-op card)")
    if duels_card:
        legality = [f for f in duels_card.get("legality", []) if f not in bans]
        if legality:
            lines.append("Legal in: " + ", ".join(
                DUELS_FORMAT_LABELS.get(f, f) for f in legality
            ))
        else:
            lines.append("Legal in: Not legal in any tracked format")

        # Prefer duels.ink rulesText if it's richer than the LJ abilities text
        duels_rules = duels_card.get("rulesText", "").strip()
        if duels_rules and not abilities_text:
            abilities_text = duels_rules

        image = duels_card.get("imageUrl", "")
        if image:
            lines.append(f"Image: {image}")

    if abilities_text:
        lines.append(f"\n{abilities_text}")

    return "\n".join(lines)


@mcp.tool()
def lookup_card(name: str, set_name: str = "", format: str = "") -> str:
    """
    Look up one specific, already-known Lorcana card by name and return its
    full stats, abilities, and format legality in one call.

    Matching, in order (case, accents and punctuation never matter):
      1. The exact full name ("Mirage - Super Recruiter").
      2. An exact character name ("Mirage"). If that character has several
         cards, returns the newest and says how many others exist.
      3. A confident close match ("goofy musketer"), labelled as such.
    Anything else returns "No card found" with up to 3 suggestions.

    If the card was printed more than once, this shows the newest regular
    printing unless `set_name` picks another (all printings play the same;
    use `list_printings` to compare them). Card data (LorcanaJSON + duels.ink)
    is fetched live and cached on disk for 24h — see `lorcana-mcp cache stats`
    / `cache clear` if you suspect stale data right after a new set drops.

    Usage guidelines: reach for this first when you have a printed card name.
    For vague or partial names, `resolve_card` lists the candidates to choose
    from. To browse many cards by criteria, use `search_cards`.

    Format Coconut cards (the multiplayer beta's always-on "commander" cards)
    live in a separate pool. Pass format="coconut" to look one up: it returns
    the Coconut card's real ability text, its associated 4-of character, and
    its image. Several Coconut cards share a name+subtitle with an unrelated
    printed card (e.g. Ariel - Spectacular Singer, Robin Hood - Sneaky Sleuth),
    so a normal lookup of such a name returns the printed card and adds a note
    pointing at the Coconut version.

    Args:
        name: Card name, e.g. "Mirage - Super Recruiter" or just "Mirage".
        set_name: Optional set name to narrow the search, e.g. "Wilds Unknown".
        format: "" (default, regular printed cards) or "coconut" (Format Coconut cards).
    """
    fmt = (format or "").strip().lower()
    if fmt and fmt != "coconut":
        return 'format must be "" (printed cards) or "coconut".'
    if fmt == "coconut":
        try:
            pool = fetch_format_coconut_cards()
        except Exception as e:
            return f"Failed to fetch Format Coconut cards: {e}"
        coconut = resolve_coconut_card(name, pool)
        if not coconut:
            return (f'No Format Coconut card matches "{name}".\n\n'
                    + _coconut_card_menu(pool))
        return _format_coconut_detail(coconut)

    match = match_card(name, set_name)
    card = match.card
    if not card:
        return (f'No card found matching "{name}"'
                + (f' in set "{set_name}"' if set_name else "") + "."
                + _did_you_mean([card_full_name(c) for c in match.suggestions]))
    out = _format_card_detail(card)
    if match.kind == "fuzzy":
        out = _close_match_note(name) + out
    others = len(match.versions) - 1
    if others > 0:
        out += (
            f"\n\n_This is the newest {card.get('name')}. {others} other "
            f"{'version exists' if others == 1 else 'versions exist'}; "
            f"list_printings(\"{card.get('name')}\") shows them all._"
        )
    twin = _coconut_name_twin(card_full_name(card))
    if twin:
        out += (
            f"\n\n_Note: Format Coconut also has a card named **{_coconut_display_name(twin)}** "
            "with a different ability. This is the printed card; call "
            "lookup_card(name, format=\"coconut\") for the Coconut version._"
        )
    return out


def _close_match_note(name: str) -> str:
    """Printed above an answer about a card whose name isn't what was typed."""
    return f'_No card is named exactly "{name}". This is the closest match._\n\n'


def _did_you_mean(names: list[str]) -> str:
    """A " Did you mean: A; B?" sentence for these card names, or "" if none."""
    return f" Did you mean: {'; '.join(names)}?" if names else ""


def _coconut_display_name(c: dict) -> str:
    sub = (c.get("subtitle") or "").strip().strip('"').strip("\u201c\u201d")
    return f"{c.get('name', '')} - {sub}" if sub else c.get("name", "")


def _coconut_name_twin(full_name: str) -> dict | None:
    """The Coconut card whose name+subtitle equals this printed card's, if any.
    Never raises: a Coconut fetch failure just means no note."""
    try:
        pool = fetch_format_coconut_cards()
    except Exception:
        return None
    key = name_key(full_name)
    for c in pool:
        if name_key(_coconut_display_name(c)) == key:
            return c
    return None


def _format_coconut_detail(c: dict) -> str:
    lines = [
        f"**{_coconut_display_name(c)}** (Format Coconut card)",
        f"Ink: {c.get('color', '—')} · Coconut #{c.get('number', '?')}",
    ]
    assoc = c.get("associatedCardName")
    if assoc:
        lines.append(f"Associated character (up to 4 copies allowed): {assoc}")
    lines.append("")
    lines.append("**Abilities:**")
    for ab in c.get("abilities", []):
        eff = strip_associated_copy_rule(ab.get("effect") or ab.get("fullText") or "", c)
        if eff:
            lines.append(f"- {eff}")
    lines.append("")
    lines.append(
        "Coconut cards are never played: the card sits outside your deck as a passive "
        "ability for the whole game. Deck rules: up to 3 inks (including the card's "
        "own), 60+ cards, singleton except the associated character and any card an ability "
        "names, first to 25 lore. "
        "Format Coconut is in open beta, so abilities can change."
    )
    img = (c.get("images") or {}).get("full")
    if img:
        lines.append(f"Image: {img}")
    return "\n".join(lines)


@mcp.tool()
def resolve_card(name: str, set_name: str = "") -> str:
    """
    Resolve an informal, misspelled, or subtitle-less card name to specific card(s).

    An exact card name always resolves to that card. Otherwise this scores the
    query against every card's name and subtitle, tolerating missing subtitles
    ("Elsa", which lists her newest versions), word order, and minor typos
    ("musketer"). Unlike lookup_card, which picks the newest version of a bare
    character name, this lists the choices. Use it when you're not sure which
    card is meant.

    Returns one of three shapes:
      - A single exact or confident match: full card detail (same as
        lookup_card), with a note on top if the name wasn't exact.
      - Multiple plausible matches: a ranked top-3 list with confidence scores,
        for you to disambiguate (e.g. "Pete" with no further qualifier, or a
        bare character name matching several printings).
      - No match: nothing scored above the noise floor.

    Args:
        name: Informal, partial, or misspelled card name.
        set_name: Optional set name to narrow the search, e.g. "Wilds Unknown".
    """
    result = _resolve_card(name, set_name)

    if result["match_type"] == "not_found":
        return f'No card found matching "{name}"' + (f' in set "{set_name}"' if set_name else "") + "."

    if result["match_type"] == "resolved":
        note = _close_match_note(name) if result.get("close_match") else ""
        return note + _format_card_detail(result["candidates"][0][1])

    lines = [f'Multiple cards could match "{name}" — did you mean one of these?\n']
    for score, card in result["candidates"]:
        set_display = LJCODE_TO_SETNAME.get(str(card.get("setCode")), f"Set {card.get('setCode')}")
        stat_vals = [card.get("strength"), card.get("willpower"), card.get("lore")]
        stats = "/".join(str(v) if v is not None else "—" for v in stat_vals) \
            if any(v is not None for v in stat_vals) else "—"
        lines.append(
            f"- **{card.get('fullName', '—')}** ({int(score * 100)}% match) — "
            f"{set_display}, Cost {card.get('cost', '—')}, {stats}"
        )
    lines.append("\nCall lookup_card or resolve_card again with the exact name to get full details.")
    return "\n".join(lines)


def _number_int(card: dict) -> int:
    try:
        return int(card.get("number"))
    except (TypeError, ValueError):
        return 10_000


def _printings_by_set(entries: list[dict]) -> dict[str, list[dict]]:
    """One card's printings keyed by the set they belong to, newest set first
    and promos last, each sorted by number."""
    def order(c: dict) -> tuple:
        code = str(c.get("setCode"))
        recency = int(code) if code.isdigit() else -1
        return bool(c.get("promoGrouping")), -recency, code, _number_int(c)

    by_set: dict[str, list[dict]] = {}
    for c in sorted(entries, key=order):
        code = str(c.get("setCode"))
        label = LJCODE_TO_SETNAME.get(code, f"Set {code}")
        if c.get("promoGrouping"):
            label = f"{label} promo"
        by_set.setdefault(label, []).append(c)
    return by_set


def _printings_cells(by_set: dict[str, list[dict]]) -> tuple[str, str]:
    """The Set and Printings cells of a list_printings row. With several sets,
    each number is listed under its own set's name."""
    def numbers(cards: list[dict]) -> str:
        return ", ".join(
            f"#{c.get('number')}/{c['promoGrouping']}" if c.get("promoGrouping")
            else f"#{c.get('number')} {c.get('rarity', '?')}"
            for c in cards
        )

    if len(by_set) == 1:
        (label, cards), = by_set.items()
        return label, numbers(cards)
    return "; ".join(by_set), "; ".join(f"{label}: {numbers(cards)}" for label, cards in by_set.items())


@mcp.tool()
def list_printings(name: str, fmt: str = "") -> str:
    """
    List every printed version of a Lorcana card — or every card sharing a
    character name — side by side: the set, number and rarity of each
    printing, plus cost, stats, per-format legality, and its cheapest printing
    on TCGplayer (price, set, number and finish). For a single card it also
    lists the price of every printing and finish.

    Reach for this whenever the answer depends on *which* printing:
    "is any Milo Thatch legal in Core?", "which Elsa is cheapest?", "did this
    card ever get an Enchanted?", "what's the current-set version vs. the
    rotated-out one?". `lookup_card` shows just the newest printing; this
    shows them all.

    Matching, in order: exact full name ("Elsa - Spirit of Winter"); exact
    character name ("Elsa" → every distinct Elsa card); full-name substring;
    then a fuzzy resolve. A bare character name lists every subtitle; a full
    name lists that one card's base + Enchanted/Epic printings. Enchanted and
    Epic printings are gameplay-identical to the base — they only change the
    number, rarity, and price, which is exactly what this tool compares.

    Legality is per card, not per printing: an old printing or a promo is legal
    if any printing with the same name is. Illumineer's Quest co-op cards are
    never legal.

    `fmt` (optional): one of core, infinity, core_ja, core_zh, poorcana,
    coconut. When given, adds a legality column for just that format and lists
    legal cards first. Legality/images come from duels.ink. Prices are
    TCGplayer market prices (via tcgcsv.com, a daily mirror), each for one
    exact printing. Both are fetched live, cached 24h, and shown as "?" / omitted (never errored) when unavailable.

    Args:
        name: A card's full name, or a bare character name.
        fmt: Optional play format to flag legality for.
    """
    try:
        lj_cards = fetch_lorcana_json()
    except Exception as e:
        return f"Failed to fetch card data: {e}"

    q = card_key(name)
    if not q:
        return "Give a card name or a character name."

    matches = [c for c in lj_cards if card_key(card_full_name(c)) == q]
    scope = "full"
    if not matches:
        matches = [c for c in lj_cards if card_key(c.get("name") or "") == q]
        scope = "character"
    if not matches:
        matches = [c for c in lj_cards if q in card_key(card_full_name(c))]
        scope = "substring"
    note = ""
    if not matches:
        res = _resolve_card(name)
        if res["match_type"] == "not_found":
            return f'No card found matching "{name}".'
        if res["match_type"] == "resolved":
            resolved = res["candidates"][0][1]
            char = card_key(resolved.get("name") or "")
            matches = [c for c in lj_cards if card_key(c.get("name") or "") == char]
            scope = "character"
            if res.get("close_match"):
                note = _close_match_note(name)
                name = resolved.get("name") or name
        else:
            lines = [f'"{name}" is ambiguous — did you mean one of these? '
                     f"Call list_printings again with a full name:\n"]
            for score, card in res["candidates"]:
                lines.append(f"- **{card.get('fullName', '—')}** ({int(score * 100)}% match)")
            return "\n".join(lines)

    fmt = fmt.strip().lower()
    valid_fmts = {"core", "infinity", "core_ja", "core_zh", "poorcana", "coconut"}
    if fmt and fmt not in valid_fmts:
        return f'Unknown fmt "{fmt}". Use one of: {", ".join(sorted(valid_fmts))}.'

    try:
        duels_lookup = build_duels_lookup(fetch_duels_ink())
    except Exception:
        duels_lookup = {}

    try:
        price_book = load_price_book(lj_cards)
    except Exception:
        price_book = None

    # group the matched entries by card (reprints, Enchanted/Epic and promos share a name)
    groups: dict[str, list[dict]] = {}
    for c in matches:
        groups.setdefault(card_key(card_full_name(c)), []).append(c)

    rows = []
    for entries in groups.values():
        by_set = _printings_by_set(entries)
        # The newest set's lowest number stands for the card.
        base = next(iter(by_set.values()))[0]
        full_name = card_full_name(base)
        set_code = str(base.get("setCode"))
        set_display, printings = _printings_cells(by_set)
        stat_vals = [base.get("strength"), base.get("willpower"), base.get("lore")]
        stats = "/".join(str(v) if v is not None else "—" for v in stat_vals) \
            if any(v is not None for v in stat_vals) else "—"

        formats = set() if is_quest_only_card(base) else legal_formats(base, duels_lookup)
        legal_str = ", ".join(
            label for f, label in DUELS_FORMAT_LABELS.items()
            if f in (formats or ()) and not is_banned(full_name, f)
        ) or ("?" if formats is None else "—")
        fmt_ok = ""
        if fmt:
            legal = any(lj_card_format_legal(e, fmt, duels_lookup) for e in entries)
            unknown = formats is None and fmt in DUELS_FORMAT_LABELS and not is_banned(full_name, fmt)
            fmt_ok = "✓" if legal else "?" if unknown else "✗"

        cheapest = price_book.cheapest(full_name) if price_book else None
        price_str = f"${cheapest.price:.2f} ({cheapest.label})" if cheapest else "—"

        rows.append({
            "full_name": full_name, "set": set_display, "set_code": set_code,
            "printings": printings, "cost": base.get("cost", "—"),
            "stats": stats, "legal": legal_str, "fmt_ok": fmt_ok, "price": price_str,
        })

    def _recency(r):
        try:
            return int(r["set_code"])
        except ValueError:
            return -1

    if fmt:
        rows.sort(key=lambda r: (r["fmt_ok"] != "✓", -_recency(r), r["full_name"]))
    else:
        rows.sort(key=lambda r: (-_recency(r), r["full_name"]))

    total_printings = sum(len(e) for e in groups.values())
    if scope == "character":
        header = f"**Every card named “{name}” — {len(groups)} card(s), {total_printings} printing(s)**"
    else:
        header = f"**{name} — {len(groups)} card(s), {total_printings} printing(s)**"

    out = [note + header, ""]
    any_price = any(r["price"] != "—" for r in rows)
    fmt_col = f" {DUELS_FORMAT_LABELS.get(fmt, fmt)}? |" if fmt else ""
    fmt_sep = " --- |" if fmt else ""
    out.append(f"| Card | Set | Printings | Cost | STR/WIL/Lore | Legal in |{fmt_col} Cheapest |")
    out.append(f"|---|---|---|---|---|---|{fmt_sep}---|")
    for r in rows:
        fmt_cell = f" {r['fmt_ok']} |" if fmt else ""
        out.append(
            f"| {r['full_name']} | {r['set']} | {r['printings']} | {r['cost']} "
            f"| {r['stats']} | {r['legal']} |{fmt_cell} {r['price']} |"
        )

    notes = []
    if not duels_lookup:
        notes.append("_Legality unavailable (duels.ink fetch failed) — shown as \"?\"._")
    if not any_price:
        notes.append("_No TCGplayer price data (tcgcsv.com fetch failed or no match)._")
    if price_book:
        if len(groups) == 1:
            out += printing_lines(price_book, next(iter(groups)))
        notes += price_notes(price_book, list(groups))
    if notes:
        out += ["", *notes]

    return "\n".join(out)


@mcp.tool()
def search_cards(
    colors: str = "",
    card_type: str = "",
    rarity: str = "",
    set_name: str = "",
    cost_min: int = -1,
    cost_max: int = -1,
    keyword: str = "",
    ability_text: str = "",
    subtype: str = "",
    offset: int = 0,
    limit: int = 25,
) -> str:
    """
    Search the full Lorcana card pool (all sets, every printed card) by any
    combination of filters — not your collection. This is a discovery tool for
    "what cards fit X criteria", independent of what you own or have priced.

    All filters are optional and ANDed together, except colors: a card matches
    if it has ANY of the given colors, so dual-ink cards surface for either half.
    Calling with no filters at all returns the entire card pool, paginated.

    Behavior: always fetches from a live, in-process-cached copy of
    LorcanaJSON (see the "Card data APIs" reference) — never reads a local CSV,
    so results always include the newest released set. A card that has no
    Strength/Willpower/Lore (Action, Item, Location) shows "—" for those
    stats rather than being excluded. Results are grouped and displayed by ink
    color, then returned as one or more Markdown tables; when more results
    exist than `limit`, the response tells you the exact `offset` to pass next
    — call again with that offset rather than guessing pages.

    Usage guidelines: use this to browse/filter by criteria (e.g. "every
    Evasive Sapphire character costing 3 or less") — if you already have a
    specific (possibly misspelled or subtitle-less) card name in mind, use
    `resolve_card` or `lookup_card` instead, they're cheaper and more precise
    for a single known card. Results carry no ownership or price information;
    to check what you already own, cross-reference the card names against an
    enriched collection CSV yourself, or use `what_am_i_missing` /
    `find_song_synergies`'s `collection_csv` param for tools that do that
    automatically. To narrow to a specific play format's legal pool, combine
    with `set_name`, or post-filter the result against `filter_collection`'s
    format logic.

    Args:
        colors: Comma-separated ink color(s), e.g. "Amber,Steel". Case-insensitive.
        card_type: "Character", "Action", "Item", "Location", or "Song" (Action
                   cards with the Song subtype).
        rarity: "Common", "Uncommon", "Rare", "Super Rare", "Legendary", "Enchanted",
                "Epic", "Iconic", or "Special".
        set_name: Set name substring, e.g. "Wilds Unknown".
        cost_min: Minimum ink cost, inclusive. Pass -1 (default) for no minimum.
        cost_max: Maximum ink cost, inclusive. Pass -1 (default) for no maximum.
        keyword: Keyword ability name, e.g. "Evasive", "Rush", "Bodyguard", "Shift".
        ability_text: Phrase to search for in full ability text (ignores case, line
                      breaks and extra spaces).
        subtype: Subtype/classification, e.g. "Toy", "Hero", "Villain", "Princess".
        offset: Pagination offset, 0-based.
        limit: Max results in this page (default 25, capped at 200).
    """
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    color_list = [c.strip() for c in colors.split(",") if c.strip()]

    try:
        lj_cards = fetch_lorcana_json()
    except Exception as e:
        return f"Failed to fetch card data: {e}"

    matches = filter_cards(
        lj_cards,
        colors=color_list or None,
        card_type=card_type,
        rarity=rarity,
        set_name=set_name,
        cost_min=None if cost_min < 0 else cost_min,
        cost_max=None if cost_max < 0 else cost_max,
        keyword=keyword,
        ability_text=ability_text,
        subtype=subtype,
    )

    if not matches:
        return "No cards matched the given filters."

    total = len(matches)
    page = matches[offset: offset + limit]

    if not page:
        return f"No results at offset {offset} — {total} total match(es) (try a smaller offset)."

    by_ink: dict[str, list] = {}
    for card in page:
        ink = "/".join(_card_colors(card)) or "Unknown"
        by_ink.setdefault(ink, []).append(card)

    lines = [
        f"**Search results** — {total} match(es) (showing {offset + 1}-{offset + len(page)})\n",
    ]

    for ink in sorted(by_ink):
        lines.append(f"### {ink}")
        lines.append("| Card | Cost | Type | STR/WIL/Lore | Keywords |")
        lines.append("|------|------|------|------|------|")
        for card in by_ink[ink]:
            ctype = card.get("type", "—")
            if ctype == "Action" and "Song" in (card.get("subtypes") or []):
                ctype = "Action - Song"

            stat_vals = [card.get("strength"), card.get("willpower"), card.get("lore")]
            stats = "/".join(str(v) if v is not None else "—" for v in stat_vals) \
                if any(v is not None for v in stat_vals) else "—"

            keywords = [
                ab.get("fullText", ab.get("keyword", ""))
                for ab in card.get("abilities", [])
                if ab.get("type") == "keyword"
            ]

            lines.append(
                f"| {card.get('fullName', '—')} "
                f"| {card.get('cost', '—')} "
                f"| {ctype} "
                f"| {stats} "
                f"| {', '.join(keywords) or '—'} |"
            )
        lines.append("")

    if offset + limit < total:
        lines.append(
            f"_{total - offset - limit} more match(es) — pass offset={offset + limit} for the next page._"
        )

    return "\n".join(lines)


@mcp.tool()
def find_song_synergies(
    song_name: str = "",
    cost: int = -1,
    colors: str = "",
    collection_csv: str = "",
    limit: int = 50,
) -> str:
    """
    Find every Character that can sing a given song — the tool for building or
    checking a Singer/song combo (e.g. the Amber/Steel Steelsong package), not
    for general card search (use `search_cards` for that).

    A character can sing a song if its printed ink cost meets the song's cost
    outright, OR it has a "Singer X" keyword with X meeting the song's cost —
    Singer lets a cheap character punch above its actual cost for singing
    purposes only (see the Steelsong package: Amber Singers unlocking
    expensive Steel songs for free). Provide either song_name (resolved the
    same fuzzy way as resolve_card, so "beauty and beast" or a slight typo
    still works) or a raw cost threshold — exactly one is required; passing
    neither, or both, returns an error message instead of guessing.

    Results are grouped: Singer-keyword characters first (the actual
    "discount" picks — highest Singer value, then cheapest actual cost),
    followed by characters that simply cost enough to sing it outright,
    cheapest first. This only tells you who *can* sing — it doesn't check
    whether that character is otherwise good (stats, other abilities) or
    whether you own enough copies to make the combo consistent unless you
    pass `collection_csv`, in which case each result is annotated with owned
    quantity so you can see the combo's real consistency at a glance.

    Args:
        song_name: Name of a Song card, e.g. "Be Our Guest". Fuzzy-matched.
        cost: Raw song cost threshold to use instead of song_name, e.g. 5.
        colors: Optional comma-separated ink color(s) to restrict characters to,
                e.g. "Amber,Steel".
        collection_csv: Optional path to an enriched collection CSV — when given,
                        each character is flagged with how many copies you own.
        limit: Max characters to list (default 50, capped at 200).
    """
    if song_name and cost >= 0:
        return "Provide either song_name or cost, not both."

    note = ""

    if song_name:
        result = _resolve_card(song_name)
        if result["match_type"] == "not_found":
            return f'No card found matching "{song_name}".'
        if result["match_type"] == "ambiguous":
            lines = [f'Multiple cards could match "{song_name}" — did you mean one of these?\n']
            for score, card in result["candidates"]:
                lines.append(f"- **{card.get('fullName', '—')}** ({int(score * 100)}% match)")
            lines.append("\nCall find_song_synergies again with the exact song name.")
            return "\n".join(lines)

        song_card = result["candidates"][0][1]
        if not is_song(song_card):
            return f'"{song_card.get("fullName")}" is not a Song card.'
        song_cost = song_card.get("cost")
        song_display = song_card.get("fullName", song_name)
        if result.get("close_match"):
            note = _close_match_note(song_name)
    elif cost >= 0:
        song_cost = cost
        song_display = f"cost {cost}"
    else:
        return "Provide either song_name or cost."

    limit = max(1, min(limit, 200))
    color_list = [c.strip() for c in colors.split(",") if c.strip()]

    try:
        lj_cards = fetch_lorcana_json()
    except Exception as e:
        return f"Failed to fetch card data: {e}"

    matches = find_song_singers(song_cost, lj_cards, colors=color_list or None)

    if not matches:
        return f"{note}No characters can sing a song costing {song_cost}."

    owned = _load_owned_counts(collection_csv) if collection_csv else None

    total = len(matches)
    page = matches[:limit]

    header = ["Card", "Ink", "Cost", "Singer"]
    if owned is not None:
        header.append("Owned")

    singers = [c for c in page if singer_value(c) is not None]
    plain = [c for c in page if singer_value(c) is None]

    lines = [f"{note}**Characters that can sing \"{song_display}\"** (cost {song_cost}) — {total} match(es)\n"]

    def _row(card: dict) -> str:
        ink = "/".join(_card_colors(card)) or "—"
        sv = singer_value(card)
        cells = [
            card.get("fullName", "—"), ink, str(card.get("cost", "—")),
            f"Singer {sv}" if sv is not None else "—",
        ]
        if owned is not None:
            qty = owned.get(card_key(card_full_name(card)), 0)
            cells.append(f"{qty}x" if qty else "Not owned")
        return "| " + " | ".join(cells) + " |"

    if singers:
        lines.append("### Singer keyword (best discount)")
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join("---" for _ in header) + "|")
        lines.extend(_row(c) for c in singers)
        lines.append("")

    if plain:
        lines.append("### Cost alone qualifies")
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "|".join("---" for _ in header) + "|")
        lines.extend(_row(c) for c in plain)
        lines.append("")

    if total > limit:
        lines.append(f"_{total - limit} more match(es) not shown — raise limit to see them._")

    return "\n".join(lines)


@mcp.tool()
def filter_collection(csv_path: str, format: str = "core") -> str:
    """
    Filter an enriched collection CSV down to the cards you own that are legal
    in a specific play format — answers "which of my cards can I actually play
    in format X", grouped by ink color with owned quantities.

    Legality data comes from a live duels.ink fetch, which tracks Core EN,
    Infinity, Core ZH, and Core JA rotation. Poorcana (Common/Uncommon only,
    50-card min) is the one exception: it's derived purely from the CSV's own
    Rarity column, no external lookup, so it still works offline and always
    reflects the CSV's rarity data exactly.

    Behavior: a card is matched to duels.ink by name, and is legal if any
    printing with that name is, so old printings of a reprinted card count.
    Promo rows (Set Name == "Disney Lorcana Promo Cards") are always left out
    of Core/Infinity/regional results, not flagged as illegal. Illumineer's
    Quest player-deck reprints count like the regular card. Quest-only
    Illumineer's Quest cards (scenario deck, tokens) are excluded from every
    format, Poorcana included. Any other row duels.ink doesn't recognize
    (usually a card from a set duels.ink hasn't indexed yet) is skipped and
    counted in a "rows skipped" footer — that's a data-lag note, not a
    legality verdict, so don't read a skipped
    row as "illegal". Requires the enriched CSV's columns (Set Name, Number,
    Ink, Ink Cost, Add to Quantity, etc.) — running this against the raw
    TCGPlayer export (pre-`enrich_csv`) will silently undercount or return
    nothing useful.

    Usage guidelines: run this when you want to see your full legal card pool
    for a format before hand-building a deck, or to sanity-check whether a
    deck idea is even feasible with what you own. If you want a finished
    decklist rather than just the eligible pool, use `build_deck` with
    `mode="collection"` instead — it already applies this same legality
    filter internally as part of assembling a curve-balanced list, so you
    don't need to call both.

    Args:
        csv_path: Absolute path to an enriched Lorcana collection CSV.
        format:   "core", "infinity", "core_zh", "core_ja", or "poorcana".
    """
    fmt = format.lower().strip()
    valid = {"core", "infinity", "core_zh", "core_ja", "poorcana"}
    if fmt not in valid:
        return f'Unknown format "{format}". Valid options: {", ".join(sorted(valid))}.'

    try:
        with open(csv_path, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError as e:
        return f"Error: {e}"

    if fmt == "poorcana":
        return _filter_poorcana(rows)

    # Core / Infinity / regional — need duels.ink legality
    try:
        duels_cards = fetch_duels_ink()
    except Exception as e:
        return f"Failed to fetch duels.ink data: {e}"

    duels = build_duels_lookup(duels_cards)
    format_label = DUELS_FORMAT_LABELS.get(fmt, fmt)

    legal_rows = []
    not_found = 0

    for row in rows:
        set_name = row.get("Set Name", "").strip()
        if set_name == "Disney Lorcana Promo Cards" or is_quest_only_row(row):
            continue
        name = row.get("Product Name", "")
        formats = legal_formats({"fullName": name}, duels)
        if formats is None:
            not_found += 1
            continue

        if fmt in formats and not is_banned(name, fmt):
            try:
                qty = int(float(row.get("Add to Quantity", "0") or "0"))
            except ValueError:
                qty = 0
            legal_rows.append((row, qty))

    if not legal_rows:
        return f"No cards in your collection are legal in {format_label}."

    total_unique = len(legal_rows)
    total_copies = sum(qty for _, qty in legal_rows)

    # Group by ink color
    by_ink: dict[str, list] = {}
    for row, qty in legal_rows:
        ink = row.get("Ink", "Unknown").replace(", ", "-")  # "Amber, Steel" in older files
        by_ink.setdefault(ink, []).append((row, qty))

    lines = [
        f"**{format_label} legal cards in your collection**",
        f"{total_unique} unique cards · {total_copies} total copies\n",
    ]

    for ink in sorted(by_ink):
        ink_rows = sorted(by_ink[ink], key=lambda x: (
            int(x[0].get("Ink Cost", "99") or "99"),
            x[0].get("Product Name", ""),
        ))
        lines.append(f"### {ink}")
        lines.append("| Card | Cost | Type | Qty |")
        lines.append("|------|------|------|-----|")
        for row, qty in ink_rows:
            lines.append(
                f"| {row.get('Product Name', '—')} "
                f"| {row.get('Ink Cost', '—')} "
                f"| {row.get('Card Type', '—')} "
                f"| {qty} |"
            )
        lines.append("")

    if not_found:
        lines.append(f"_{not_found} rows skipped (no duels.ink match — may be newer set cards)._")

    return "\n".join(lines)


def _filter_poorcana(rows: list[dict]) -> str:
    legal_rarities = {"Common", "Uncommon"}
    legal_rows = []
    for row in rows:
        if is_quest_only_row(row):
            continue
        rarity = row.get("Rarity", "").strip()
        if rarity not in legal_rarities:
            continue
        try:
            qty = int(float(row.get("Add to Quantity", "0") or "0"))
        except ValueError:
            qty = 0
        legal_rows.append((row, qty))

    if not legal_rows:
        return "No Common or Uncommon cards found in your collection."

    total_unique = len(legal_rows)
    total_copies = sum(qty for _, qty in legal_rows)

    by_ink: dict[str, list] = {}
    for row, qty in legal_rows:
        ink = row.get("Ink", "Unknown").replace(", ", "-")  # "Amber, Steel" in older files
        by_ink.setdefault(ink, []).append((row, qty))

    lines = [
        "**Poorcana legal cards in your collection** (Common + Uncommon)",
        f"{total_unique} unique cards · {total_copies} total copies\n",
    ]

    for ink in sorted(by_ink):
        ink_rows = sorted(by_ink[ink], key=lambda x: (
            int(x[0].get("Ink Cost", "99") or "99"),
            x[0].get("Product Name", ""),
        ))
        lines.append(f"### {ink}")
        lines.append("| Card | Cost | Rarity | Qty |")
        lines.append("|------|------|--------|-----|")
        for row, qty in ink_rows:
            lines.append(
                f"| {row.get('Product Name', '—')} "
                f"| {row.get('Ink Cost', '—')} "
                f"| {row.get('Rarity', '—')} "
                f"| {qty} |"
            )
        lines.append("")

    return "\n".join(lines)


@mcp.tool()
def audit_csv(csv_path: str) -> str:
    """
    Audit an already-enriched Lorcana collection CSV against current card data and
    report exactly which fields drifted from the current source of truth —
    a correctness check on data already in the CSV, not a re-enrichment.

    Checks Ink color, Ink Cost, Card Type, Subtypes, Inkable, and stats
    (Strength / Willpower / Lore Points) for every non-promo card against
    LorcanaJSON, the same way `enrich_csv` fills them. Promo and Illumineer's
    Quest rows are skipped (counted as "promos skipped"). Ability/Keyword text
    is not checked — only the structured fields above.

    Behavior: reports every field-level mismatch, blank fields included, as
    `"csv_value" → "api_value"`, grouped by card, and lists cards it found no
    data for. A CSV enriched by an older version can also show harmless
    formatting differences: Subtypes separators (`"Storyborn/Ally/Toy"` vs
    `"Storyborn, Ally, Toy"`) and dual ink (`"Amber, Ruby"` vs `"Amber-Ruby"`).
    A clean CSV returns a short "no discrepancies found" summary.

    Usage guidelines: run this after a new set releases, after any manual CSV
    edits, or whenever enrichment output looks suspicious. Running it right
    after `enrich_csv` finds nothing new: both read the same card data, one
    bulk download cached 24h. If it turns up real discrepancies, re-run
    `enrich_csv` without `cache_path` rather than hand-editing the CSV — this
    tool only reports drift, it does not write any changes back to the file.

    Args:
        csv_path: Absolute path to an enriched Lorcana collection CSV.
    """
    try:
        result = _audit_csv(csv_path)
    except FileNotFoundError as e:
        return f"Error: {e}"
    except Exception as e:
        return f"Audit failed: {e}"

    issues = result["issues"]
    unresolved_block = ""
    if result["unresolved"]:
        unresolved_block = "\n\nNo card data found, not checked:\n" + "\n".join(
            f"  {u}" for u in result["unresolved"]
        )

    if not issues:
        return (
            f"Audit complete — no discrepancies found.\n"
            f"Reviewed {result['reviewed']} cards ({result['skipped_promos']} promos skipped)."
            f"{unresolved_block}"
        )

    lines = [
        f"Audit complete: {result['reviewed']} cards reviewed, "
        f"{result['skipped_promos']} promos skipped.\n"
        f"**{len(issues)} discrepancies found:**\n",
    ]

    current_card = None
    for issue in issues:
        if issue["card"] != current_card:
            current_card = issue["card"]
            lines.append(f"\n{current_card}")
        lines.append(f"  {issue['field']}: \"{issue['csv_value']}\" → \"{issue['api_value']}\"")

    return "\n".join(lines) + unresolved_block


def _unresolved_hint(entry: dict) -> str:
    """The suggestions to print after an unrecognized deck line, or ""."""
    hint = _did_you_mean(entry["suggestions"])
    return f" —{hint}" if hint else ""


def _check_line(verdict: bool | None, label: str, problems: list[str]) -> str:
    """One legality line. An unconfirmed check (None) gets "?", never "✓"."""
    mark = {True: "✓", False: "✗", None: "?"}[verdict]
    return f"  {mark} {label}" + (" — " + "; ".join(problems) if problems else "")


def _legality_lines(result: dict) -> list[str]:
    """analyze_deck's Core Constructed legality section."""
    legality = result["legality"]
    names, cards = len(result["unresolved"]), result["unresolved_cards"]
    unchecked = [f"{names} unrecognized name(s) not checked"] if names else []

    over = ", ".join(f"{n}x {c} (max {legality['copy_limits'][c]})" for c, n in legality["over_limit_cards"])
    banned = ", ".join(legality["banned_cards"])
    inks = ", ".join(legality["ink_colors_used"]) or "—"
    illegal, unknown = ", ".join(legality["not_core_legal"]), ", ".join(legality["core_unknown"])
    if legality["core_checked"]:
        core = _check_line(
            legality["core_legal"], "Every card is Core-legal today",
            [f"not legal: {illegal}"] * bool(illegal)
            + [f"not in the legality data, so not checked: {unknown}"] * bool(unknown) + unchecked)
    else:
        core = "  ? Core-legal cards: not checked (couldn't get duels.ink legality data)"
    return [
        _check_line(legality["min_60_cards"], f"Minimum 60 cards ({result['total_cards']} counted)",
                    [f"{cards} unrecognized card(s) not counted"] * bool(names)),
        _check_line(legality["max_4_copies"], "Copy limits (4 per card unless the card says otherwise)",
                    [f"over limit: {over}"] * bool(over) + unchecked),
        _check_line(legality["two_ink_colors_or_fewer"], f"At most 2 ink colors (used: {inks})", unchecked),
        _check_line(legality["no_banned_cards"], "No banned cards",
                    [f"banned: {banned}"] * bool(banned) + unchecked),
        core,
    ]


def _sideboard_note(count: int) -> str:
    return f"_Left out {count} card(s) listed under a Sideboard/Maybeboard header._"


@mcp.tool()
def analyze_deck(deck_list: str) -> str:
    """
    Analyze a raw deck list (a list of card names, not a collection CSV) and
    return its ink curve, composition, and Core Constructed legality — the
    tool for "is this decklist actually good/legal", independent of what you
    own or can afford.

    Accepts one card per line. "4x Goofy - Musketeer", "4 Goofy - Musketeer",
    "4xGoofy - Musketeer", "4× Goofy - Musketeer", "Goofy - Musketeer x4" and
    "Goofy - Musketeer (4)" all work; the quantity is optional and defaults to 1.
    Set tags ("[TFC] 4", "(TFC) 4"), "#" or "//" comments and section headers
    such as "Characters (24)" are ignored. Cards under a Sideboard or Maybeboard
    header are left out, and the reply says how many.

    Reports: ink curve (1-2/3-4/5-6/7+ cost brackets), inkable vs. uninkable count,
    color split, card type split, an estimated lore-per-turn (sum of Character lore
    values), a Core Constructed legality check, and any card names that weren't
    recognized. The legality check covers the 60-card minimum, each card's copy
    limit (4 unless the card says otherwise), at most 2 ink colors, the official
    Core ban list, and whether every card is Core-legal today, naming the ones
    that aren't. If duels.ink's legality data can't be fetched, that last check
    is reported as not done, never as passed.

    Behavior: a line counts only if it is a card's exact full name (case,
    accents and punctuation don't matter), or a character name that belongs to
    a single card. Anything else is listed as unrecognized with up to 3
    suggestions, never swapped for a similar card. Unrecognized lines aren't
    counted in any stat, and while there are any, a check that finds no problem
    shows "?" instead of "✓". The check is Core only and doesn't say whether
    cards survive the *next* rotation; for that, build with
    `build_deck(rotation_safe=True)`.

    Usage guidelines: use this on a decklist you already have — hand-written,
    pasted from elsewhere, or `build_deck`'s output — to sanity-check curve
    and legality before playtesting or buying anything. It never touches your
    collection, so it can't tell you what's missing or what it costs; for
    that, feed the same deck list to `what_am_i_missing` instead.

    Args:
        deck_list: Raw deck list text, one card per line.
    """
    try:
        duels_lookup = build_duels_lookup(fetch_duels_ink())
    except Exception:
        duels_lookup = None
    result = _analyze_deck(deck_list, duels_lookup)

    if not (result["entries"] or result["unresolved"] or result["sideboard_cards"]):
        return "No cards found in deck list. Expected one card per line, e.g. \"4x Goofy - Musketeer\"."

    curve = result["curve"]
    curve_line = " | ".join(f"{b}: {curve[b]}" for b in ("1-2", "3-4", "5-6", "7+"))

    color_lines = "\n".join(
        f"  {c}: {n}" for c, n in sorted(result["color_counts"].items(), key=lambda x: -x[1])
    ) or "  —"
    type_lines = "\n".join(
        f"  {t}: {n}" for t, n in sorted(result["type_counts"].items(), key=lambda x: -x[1])
    ) or "  —"

    lines = [
        f"**Deck analysis** — {result['total_cards']} cards ({result['unique_cards']} unique)\n",
        f"Ink curve: {curve_line}",
        f"Inkable: {result['inkable_count']}  |  Uninkable: {result['uninkable_count']}",
        f"Estimated lore/turn (all questors): {result['lore_per_turn']}\n",
        "Color split:",
        color_lines,
        "\nCard types:",
        type_lines,
        "\nCore Constructed legality:",
        "\n".join(_legality_lines(result)),
    ]

    if result["unresolved"]:
        lines.append(
            "\nUnrecognized card names (not counted or checked above):\n" +
            "\n".join(f"  {u['qty']}x {u['name']}{_unresolved_hint(u)}" for u in result["unresolved"])
        )
    if result["sideboard_cards"]:
        lines.append("\n" + _sideboard_note(result["sideboard_cards"]))

    return "\n".join(lines)


@mcp.tool()
def what_am_i_missing(deck_list: str, collection_csv: str) -> str:
    """
    Compare a deck list against your collection: what you already own, what's
    missing or short, and the estimated cost to complete it — the shopping-list
    counterpart to `analyze_deck`, which checks curve/legality but never looks
    at ownership.

    Cross-references a raw deck list (same format as `analyze_deck`: `4x Card
    Name` per line) against an enriched collection CSV. Names must be exact, as
    in `analyze_deck` (case, accents and punctuation don't matter, so TCGPlayer
    spellings match). Anything else is listed under "Unrecognized card names"
    with suggestions and left out of the tallies, and cards under a Sideboard
    or Maybeboard header are left out too. Every card you're short on is priced at its cheapest printing on
    TCGplayer today, whichever printing you own, and the line names that
    printing (set, number, finish) — gameplay is identical regardless of
    rarity or art. Prices come via tcgcsv.com, a daily mirror cached 24h, so
    the total is a snapshot, not a quote. If a set can't be downloaded, its
    last prices are used and dated. A card without any TCGplayer price uses the
    price saved in the collection CSV, marked as such, but never that of an
    Enchanted, Epic, Iconic or promo copy.

    Usage guidelines: use this once you have a specific decklist in hand
    (hand-written, or `build_deck`'s output) and want to know what to buy or
    borrow before playtesting it. It doesn't check Core Constructed legality
    or curve — run `analyze_deck` on the same list for that. If instead you
    want a deck built around what you can realistically complete rather than
    checking a fixed list, use `build_deck(mode="ideal")`, which folds this
    same ownership/pricing logic into deck construction itself.

    Args:
        deck_list: Raw deck list text, one card per line (e.g. "4x Goofy - Musketeer").
        collection_csv: Absolute path to an enriched Lorcana collection CSV.
    """
    try:
        owned_counts, owned_prices = _load_collection_csv(collection_csv)
    except FileNotFoundError as e:
        return f"Error: {e}"

    result = _what_am_i_missing(deck_list, owned_counts)

    if not (result["entries"] or result["unresolved"] or result["sideboard_cards"]):
        return 'No cards found in deck list. Expected one card per line, e.g. "4x Goofy - Musketeer".'

    have_fully = [e for e in result["entries"] if e["missing"] == 0]
    short = [e for e in result["entries"] if e["missing"] > 0]

    lines = [f"**Deck completion check** — {len(result['entries'])} unique card(s)\n"]

    if have_fully:
        lines.append(f"### Already have ({len(have_fully)})")
        for e in have_fully:
            lines.append(f"- {e['name']} — need {e['needed']}, own {e['owned']}")
        lines.append("")

    if short:
        lines.append(f"### Missing or short ({len(short)})")

        priced = _price_missing_entries(short, owned_prices)
        for e in priced["entries"]:
            lines.append(
                f"- {e['name']} — need {e['needed']}, own {e['owned']}, "
                f"missing {e['missing']} ({_price_text(e)})"
            )
        lines.append("")

        priced_count = len(priced["priced"])
        if priced_count:
            note = "" if priced_count == len(short) else f" ({len(short) - priced_count} card(s) had no price data)"
            lines.append(f"**Estimated cost to complete: ${priced['total_cost']:.2f}**{note}")
        lines.extend(_price_notes(priced))
        lines.append("")

    if result["unresolved"]:
        lines.append("### Unrecognized card names")
        for u in result["unresolved"]:
            lines.append(f"- {u['qty']}x {u['name']}{_unresolved_hint(u)}")

    if result["sideboard_cards"]:
        lines.append("\n" + _sideboard_note(result["sideboard_cards"]))

    return "\n".join(lines)


_BUILD_DECK_DISCLAIMER = (
    "_This is a heuristic curve/keyword-value deck builder — it optimizes ink curve, "
    "stat efficiency, and keyword value. It has scoped synergy awareness for named "
    "Shift/Duo Shift/Combo Shift/Potato Shift payoffs (boosted alongside their matching "
    "enablers — see \"Shift synergies built together\" above, if any landed) and, for "
    "format=\"coconut\", a hand-curated tag per Coconut card, but it still does not detect "
    "general multi-card combos or synergy packages (e.g. bounce loops, song packages, "
    "subtype-targeted Shift like Floodborn/Madrigal/Puppy/Red Panda Shift). Review the "
    "decklist before playing; swap in known synergy pieces manually._"
)


# Short, hand-written archetype hint per Coconut, keyed by its `name` —
# presentation only, to help a caller pick from _coconut_card_menu. Kept apart
# from deckbuilder._COCONUT_SYNERGY_TAGS (which drives scoring): phrasing
# generated from those mechanical tags reads badly.
_COCONUT_FOCUS: dict[str, str] = {
    "Scar": "Ally cost reduction",
    "Ariel": "Princess + Song lore burst",
    "Winnie the Pooh": "characters with no ability, draw as you play them",
    "Stitch": "free cheap characters, Lilo and Stitch bonus",
    "Ursula": "Sing Together / big songs",
    "Mickey Mouse": "Mickey Mouse Shift chain",
    "Mufasa": "inkwell ramp into big finishers",
    "Nick Wilde": "items-matter, 4-item lore burst",
    "Snow White": "Snow White + Seven Dwarfs combo",
    "Donald Duck": "Boost payoff",
    "Mr. Incredible": "Super challenge/removal",
    "Moana": "Moana/Heihei/Pua ramp",
    "John Silver": "quest from Locations to refill your hand",
    "Robin Hood": "Robin Hood characters that ping damage",
    "Tinker Bell": "damage amplifier",
    "Sisu": "high-¤ characters that quest right away",
    "Pocahontas": "quest without challenging",
    "Dumbo": "turn-1 activated (⟳) abilities",
    "Woody & Buzz Lightyear": "Toy cost reduction and draw",
    "Belle & Beast": "draw when cost-5+ characters ready",
    "Peter Pan & Tinker Bell": "Evasive questing",
    "The Madrigal Family": "remove damage to ready characters",
    "Aladdin & Genie": "third-card-drawn lore",
    "The Vine": "Floodborn cost reduction",
    "Darkwing Duck & Launchpad": "lore from winning challenges",
    "Pete": "two actions a turn to lock a character",
    "The Black Cauldron": "replay banished characters from the Cauldron",
    "Merida": "characters entering exerted for lore",
    "Judy Hopps": "Detective card filtering",
    "Maui": "cheaper big actions",
}
_FOCUS_BY_KEY = {name_key(n): focus for n, focus in _COCONUT_FOCUS.items()}


def _coconut_card_menu(coconut_cards: list[dict], filter_colors: set[str] | None = None) -> str:
    """Markdown listing of the Format Coconut cards, grouped by ink,
    for build_deck(format="coconut") calls made with no coconut_card.

    filter_colors (e.g. {"Amber"}), if given, restricts the listing to only
    those ink(s) instead of showing them all — used when the caller passed
    ink_colors without a coconut_card yet.
    """
    scope = ""
    if filter_colors:
        coconut_cards = [c for c in coconut_cards if filter_colors & set(_card_colors(c))]
        scope = f"{'/'.join(sorted(filter_colors))} "
    lines = [
        f'**Format Coconut** needs a `coconut_card` — pick one of the {len(coconut_cards)} '
        f'{scope}beta card(s) below, then call build_deck again with format="coconut" '
        'and coconut_card="<name>".\n',
    ]
    by_color: dict[str, list[dict]] = {}
    for c in coconut_cards:
        by_color.setdefault(c.get("color", "—"), []).append(c)
    for color in sorted(by_color):
        lines.append(f"**{color}**")
        for c in sorted(by_color[color], key=lambda c: c.get("name", "")):
            effects = (strip_associated_copy_rule(ab.get("effect", ""), c) for ab in c.get("abilities", []))
            effect = " ".join(e for e in effects if e)
            focus = _FOCUS_BY_KEY.get(name_key(c.get("name") or ""), "")
            focus_suffix = f" _(Focus: {focus})_" if focus else ""
            lines.append(f"- **{_coconut_display_name(c)}** — {effect}{focus_suffix}")
        lines.append("")
    if not coconut_cards:
        lines.append("_No Coconut cards found for that ink — this shouldn't happen; try again with no ink filter._")
    return "\n".join(lines)


@mcp.tool()
def build_deck(
    ink_colors: str = "",
    mode: str = "ideal",
    format: str = "core",
    collection_csv: str = "",
    rotation_safe: bool = False,
    coconut_card: str = "",
    include_preview: bool = False,
    theme: str = "",
) -> str:
    """
    Automatically assemble a legal, curve-balanced ~60-card decklist for an
    ink pair and format, in one of 3 modes:

    - "collection": build only from cards you own (capped at owned quantity
      per card). If fewer than 60 legal owned cards exist, reports the
      shortfall honestly instead of padding with irrelevant fillers.
    - "ideal": build the best deck regardless of ownership. If
      collection_csv is given, also shows what you already own, what's
      missing, and the price to complete it (via tcgcsv.com).
    - "market": build the best deck ignoring any collection, and prices
      every card in it (not just the gap) via tcgcsv.com.

    This is a heuristic curve/keyword-value builder — it optimizes ink
    curve, stat efficiency, and keyword value, not multi-card combos or
    synergy packages. See the disclaimer at the bottom of every result.

    format="coconut" builds for Format Coconut (Ravensburger's multiplayer
    singleton beta, open since 2026-07-28 — rules/card pool may still
    change; 60+ cards, played to 25 lore). It needs
    coconut_card, allows up to 3 ink colors (they must include the Coconut's
    own ink, or both inks for a dual-ink Coconut), has no rotation, and every released card is legal except the
    Coconut beta ban list (currently Bend to My Will, banned 2026-11-03), and every card in the build is capped at 1
    copy except the Coconut's associated real character, which may run up
    to 4, as may any other card its text names (Pawpsicle for Nick Wilde) — this replaces the usual max-4-of-anything rule entirely. Call
    with format="coconut" and no coconut_card to get the full list of the
    beta Coconuts to choose from.

    Args:
        ink_colors: Comma-separated ink color(s), e.g. "Amber,Sapphire".
                    1-2 colors for core/core_zh/core_ja/poorcana/infinity,
                    1-3 for coconut (must include the Coconut
                    card's own ink or inks — see coconut_card). May be omitted
                    entirely when format="coconut" and coconut_card is also
                    omitted — that combination just lists the beta
                    Coconut cards (filtered to the given ink(s), if any) and
                    doesn't build anything yet.
        mode: "collection", "ideal", or "market".
        format: "core", "infinity", "core_zh", "core_ja", "poorcana", or "coconut".
        collection_csv: Absolute path to an enriched collection CSV. Required
                        for mode="collection"; optional for "ideal"; ignored for "market".
        rotation_safe: If True and format="core", restrict to the rotation
                       group that will still be legal after the next
                       rotation event. No-op (with a note) for other formats.
        coconut_card: Required when format="coconut" — fuzzy name of one of
                      the beta Coconut cards (e.g. "Ariel", "Mickey
                      Mouse", "snow white"). Ignored for every other format.
        include_preview: If True and format is "core" or "infinity", also
                         admit cards from announced sets that aren't legal
                         yet (e.g. Hyperia City before its release date) —
                         whatever LorcanaJSON has revealed so far, which may
                         be a partial set. Preview cards are marked in the
                         decklist and usually have no TCGPlayer price yet.
                         No-op (with a note) for other formats.
        theme: Optional deck theme — a classification ("princess",
               "detective", "seven dwarfs", "villain", ...) or a character
               name ("mickey mouse", "stitch"). Cards of that classification/
               name, and cards whose text references it (payoffs like "your
               Princess characters get +1 ¤"), are strongly preferred. If
               ink_colors is omitted, the two-ink pair with the most theme
               cards in the legal pool is chosen automatically (not for
               coconut, which needs its Coconut's ink).
    """
    valid_inks = {
        "amber": "Amber", "amethyst": "Amethyst", "emerald": "Emerald",
        "ruby": "Ruby", "sapphire": "Sapphire", "steel": "Steel",
    }
    valid_modes = {"collection", "ideal", "market"}
    valid_formats = {"core", "infinity", "core_zh", "core_ja", "poorcana", "coconut"}

    mode = mode.lower().strip()
    fmt = format.lower().strip()

    if mode not in valid_modes:
        return f'Unknown mode "{mode}". Valid options: {", ".join(sorted(valid_modes))}.'
    if fmt not in valid_formats:
        return f'Unknown format "{format}". Valid options: {", ".join(sorted(valid_formats))}.'

    raw_colors = [c.strip().lower() for c in ink_colors.split(",") if c.strip()]
    unknown = [c for c in raw_colors if c not in valid_inks]

    if fmt == "coconut" and not coconut_card:
        # Listing mode: ink_colors is optional here (unlike every other
        # path below) — show the full menu, or just the cards for
        # the given ink(s) if any were passed, so the caller can pick one
        # before calling again with coconut_card to actually build.
        if unknown:
            return f'Unknown ink color(s): {", ".join(unknown)}. Valid: {", ".join(sorted(valid_inks.values()))}.'
        try:
            coconut_pool = fetch_format_coconut_cards()
        except Exception as e:
            return f"Failed to fetch Format Coconut card data: {e}"
        filter_colors = {valid_inks[c] for c in raw_colors} if raw_colors else None
        return _coconut_card_menu(coconut_pool, filter_colors)

    auto_inks = bool(theme.strip()) and not raw_colors and fmt != "coconut"
    if not raw_colors and not auto_inks:
        return 'Provide at least one ink color, e.g. "Amber,Sapphire" (or pass theme to auto-pick).'
    if unknown:
        return f'Unknown ink color(s): {", ".join(unknown)}. Valid: {", ".join(sorted(valid_inks.values()))}.'

    max_colors = 3 if fmt == "coconut" else 2
    if len(raw_colors) > max_colors:
        return (
            f'{DUELS_FORMAT_LABELS.get(fmt, fmt)} allows at most {max_colors} '
            f'ink color(s), got {len(raw_colors)}.'
        )

    colors = [valid_inks[c] for c in raw_colors]
    colors_display = "/".join(colors)
    fmt_label = DUELS_FORMAT_LABELS.get(fmt, fmt.capitalize() if fmt in ("poorcana", "coconut") else fmt)

    coconut: dict | None = None
    coconut_caps: dict[str, int] = {}
    if fmt == "coconut":
        # coconut_card is guaranteed non-empty here — the no-coconut_card
        # case already returned the card menu above.
        try:
            coconut_pool = fetch_format_coconut_cards()
        except Exception as e:
            return f"Failed to fetch Format Coconut card data: {e}"
        coconut = resolve_coconut_card(coconut_card, coconut_pool)
        if coconut is None:
            return (
                f'Could not match "{coconut_card}" to any of the {len(coconut_pool)} beta '
                'Format Coconut cards. Call build_deck(format="coconut") with no coconut_card to see the full list.'
            )
        coconut_inks = _card_colors(coconut)
        if any(ink.lower() not in raw_colors for ink in coconut_inks):
            needed = " and ".join(coconut_inks)
            return (
                f'"{_coconut_display_name(coconut)}" is {"/".join(coconut_inks)} — ink_colors '
                f'must include {needed} (your chosen colors have to cover the Coconut\'s ink).'
            )
        coconut_caps = coconut_copy_caps(coconut)

    if mode == "collection" and not collection_csv:
        return 'mode="collection" requires collection_csv (absolute path to your enriched collection CSV).'

    owned_counts: dict[str, int] = {}
    owned_prices: dict[str, float] = {}
    if collection_csv and mode != "market":
        try:
            owned_counts, owned_prices = _load_collection_csv(collection_csv)
        except FileNotFoundError as e:
            return f"Error: {e}"

    try:
        lj_cards = fetch_lorcana_json()
    except Exception as e:
        return f"Failed to fetch card data: {e}"

    duels_lookup = None
    if fmt not in ("poorcana", "coconut"):
        try:
            duels_lookup = build_duels_lookup(fetch_duels_ink())
        except Exception as e:
            return f"Failed to fetch duels.ink legality data: {e}"

    rotation_note = ""
    rotation_safe_codes = None
    if rotation_safe:
        if fmt == "core":
            try:
                rotation_safe_codes = rotation_safe_set_codes(fetch_lorcana_sets())
            except Exception as e:
                return f"Failed to fetch rotation data: {e}"
            if not rotation_safe_codes:
                return "Could not determine a rotation-safe set pool from current rotation data."
        else:
            rotation_note = f"_rotation_safe is a Core-only concept — ignored for {fmt_label}._\n"

    theme_spec: tuple[str, str] | None = None
    theme_note = ""
    if theme.strip():
        theme_spec = resolve_theme(theme, lj_cards)
        if theme_spec is None:
            return (
                f'No classification or character name matches theme "{theme}". Try a '
                'classification like "Princess", "Detective", "Villain", "Pirate", "Toy", '
                '"Seven Dwarfs", or a character name like "Mickey Mouse".'
            )
        if auto_inks:
            all_inks = list(valid_inks.values())
            all_pool = build_candidate_pool(
                lj_cards, all_inks, fmt, duels_lookup=duels_lookup,
                rotation_safe_codes=rotation_safe_codes,
            )
            picked, n = best_theme_ink_pair(all_pool, theme_spec)
            if not picked:
                return f'No {theme_spec[1]} cards are legal in {fmt_label}.'
            colors = picked
            colors_display = "/".join(colors)
            theme_note = (
                f"_Inks auto-picked for theme: {colors_display} has the most {theme_spec[1]} "
                f"cards legal in {fmt_label} ({n} distinct)._\n"
            )

    preview_note = ""
    preview_codes: set[str] = set()
    if include_preview:
        if fmt in ("core", "infinity"):
            try:
                sets_meta = fetch_lorcana_sets()
            except Exception as e:
                return f"Failed to fetch set data: {e}"
            preview_codes = preview_set_codes(sets_meta)
            if preview_codes:
                counts = Counter(str(c.get("setCode")) for c in lj_cards)
                described = ", ".join(
                    f"{sets_meta[code].get('name', code)} ({counts.get(code, 0)} cards revealed"
                    + (f", releases {sets_meta[code]['releaseDate']}" if sets_meta[code].get("releaseDate") else "")
                    + ")"
                    for code in sorted(preview_codes, key=lambda x: int(x) if x.isdigit() else 0)
                    if counts.get(code, 0)
                )
                preview_note = (
                    f"_Preview mode: includes not-yet-legal cards from {described or 'no revealed cards'}. "
                    "Card pool may be incomplete until release._\n"
                )
            else:
                preview_note = "_include_preview: no upcoming sets found — built from currently legal cards only._\n"
        else:
            preview_note = f"_include_preview applies to Core and Infinity only — ignored for {fmt_label}._\n"

    pool = build_candidate_pool(
        lj_cards, colors, fmt,
        duels_lookup=duels_lookup,
        rotation_safe_codes=rotation_safe_codes,
        owned_counts=owned_counts if mode == "collection" else None,
        preview_codes=preview_codes,
    )

    if not pool:
        owned_note = " from your collection" if mode == "collection" else ""
        return f"No {colors_display} cards are legal in {fmt_label}{owned_note}."

    caps_by_key = {name_key(n): cap for n, cap in coconut_caps.items()}

    def _max_copies(card: dict) -> int:
        # Coconut is singleton except the cards its Coconut names — this
        # replaces the normal "up to 4" rule rather than adding to it.
        cap = printed_copy_limit(card)
        if fmt == "coconut":
            cap = min(cap, caps_by_key.get(name_key(card.get("fullName") or ""), 1))
        if mode == "collection":
            cap = min(cap, owned_counts.get(card_key(card_full_name(card)), 0))
        return cap

    max_copies_fn = _max_copies if (mode == "collection" or fmt == "coconut") else None
    synergy_bonus, synergy_info = compute_shift_synergy(pool)
    if theme_spec is not None:
        for name, bonus in compute_theme_synergy(pool, theme_spec).items():
            synergy_bonus[name] = synergy_bonus.get(name, 0.0) + bonus
    if coconut is not None:
        for name, bonus in compute_coconut_synergy(pool, coconut).items():
            synergy_bonus[name] = max(synergy_bonus.get(name, 0.0), bonus)
    picks = allocate_deck(
        pool, max_copies_fn=max_copies_fn,
        synergy_bonus=synergy_bonus, synergy_info=synergy_info,
    )
    if coconut is not None:
        for name in coconut_caps:
            picks = ensure_coconut_associated_card(
                picks, pool, name, max_copies_fn, protected=coconut_caps,
            )
    total_cards = sum(qty for _, qty in picks)

    if not picks:
        return f"Could not assemble any legal cards for {colors_display} {fmt_label}."

    sorted_picks = sorted(picks, key=lambda p: (p[0].get("cost") or 0, p[0].get("fullName", "")))

    lines = [f"**Built deck** — {colors_display} · {fmt_label} · {mode} mode\n"]

    if coconut is not None:
        lines.append(f"### Coconut: {_coconut_display_name(coconut)} ({coconut.get('color')})")
        for ability in coconut.get("abilities", []):
            effect = strip_associated_copy_rule(ability.get("effect", ""), coconut)
            if effect:
                lines.append(f"- {effect}")
        lines.append(
            "- " + "; ".join(f"Up to {cap} copies of **{n}** allowed" for n, cap in coconut_caps.items())
            + "; every other card in this deck is singleton (1 copy max)."
        )
        lines.append(
            "- Format Coconut plays to 25 lore (not 20) and is designed for 3-4 players. "
            "Open beta since 2026-07-28 — rules and the Coconut card pool may still change."
        )
        lines.append("")

    if rotation_note:
        lines.append(rotation_note)
    if preview_note:
        lines.append(preview_note)
    if theme_note:
        lines.append(theme_note)

    lines.append(f"### Decklist ({total_cards} cards)")
    lines.append("| Cost | Card | Type | Qty |")
    lines.append("|------|------|------|-----|")
    for card, qty in sorted_picks:
        ctype = card.get("type", "—")
        if ctype == "Action" and "Song" in (card.get("subtypes") or []):
            ctype = "Action - Song"
        preview_tag = " _(preview)_" if str(card.get("setCode")) in preview_codes else ""
        lines.append(f"| {card.get('cost', '—')} | {card.get('fullName', '—')}{preview_tag} | {ctype} | {qty} |")
    lines.append("")

    lines.append("### duels.ink import")
    lines.append("```")
    lines.extend(f"{qty}x {card.get('fullName', '')}" for card, qty in sorted_picks)
    lines.append("```")
    lines.append("")

    picked_names = {card.get("fullName") for card, _ in sorted_picks}
    landed_synergies = [
        s for s in synergy_info
        if s["payoff"] in picked_names and any(e in picked_names for e in s["enablers_found"])
    ]
    if landed_synergies:
        lines.append("### Shift synergies built together")
        for s in landed_synergies:
            enablers_in = [e for e in s["enablers_found"] if e in picked_names]
            lines.append(f"- **{s['payoff']}** ← {', '.join(enablers_in)}")
        lines.append("")

    stats = summarize_picks(sorted_picks)
    curve = stats["curve"]
    lines.append("### Stats")
    lines.append(
        f"- Curve: 1-2⬡ {curve['1-2']} · 3-4⬡ {curve['3-4']} · "
        f"5-6⬡ {curve['5-6']} · 7+⬡ {curve['7+']}"
    )
    lines.append(f"- Inkable: {stats['inkable_count']} · Uninkable: {stats['uninkable_count']}")
    lines.append(f"- Colors: {', '.join(f'{k} {v}' for k, v in stats['color_counts'].items())}")
    lines.append(f"- Types: {', '.join(f'{k} {v}' for k, v in stats['type_counts'].items())}")
    lines.append(f"- Estimated lore/turn (all questors): {stats['lore_per_turn']}")
    if theme_spec is not None:
        label = theme_spec[1]
        members = sum(q for c, q in sorted_picks if is_theme_member(c, theme_spec))
        payoffs = [c.get("fullName", "") for c, _ in sorted_picks if is_theme_payoff(c, theme_spec)]
        lines.append(
            f"- Theme ({label}): {members}/{total_cards} cards are {label} "
            f"{'characters' if theme_spec[0] == 'subtype' else 'cards'}"
            + (f"; payoffs: {', '.join(payoffs)}" if payoffs else "; no payoff cards available")
        )
        if members < 20:
            lines.append(
                f"- THIN THEME: only {members} {label} cards made the deck — the legal "
                f"{colors_display} pool doesn't have enough. "
                + ("This is already the best pair for it — try" if auto_inks
                   else "Try omitting ink_colors to auto-pick the best pair, or")
                + " a non-rotating format like infinity."
            )

    format_min_cards = 50 if fmt == "poorcana" else 60
    lines.append(
        f"- {'OK' if total_cards >= format_min_cards else 'SHORT'}: "
        f"minimum {format_min_cards} cards ({total_cards} built)"
    )
    lines.append(
        f"- {'OK' if len(colors) <= max_colors else 'OVER'}: "
        f"at most {max_colors} ink color(s) ({len(colors)} used)"
    )
    if fmt == "coconut":
        over_singleton = [
            card.get("fullName", "") for card, qty in sorted_picks
            if qty > caps_by_key.get(name_key(card.get("fullName") or ""), 1)
        ]
        lines.append(
            f"- {'OK' if not over_singleton else 'OVER'}: singleton respected "
            f"(only {' and '.join(coconut_caps)} may exceed 1 copy)"
        )
    lines.append("")

    if mode == "collection":
        lines.append("### Collection coverage")
        if total_cards >= 60:
            lines.append(f"All {total_cards} cards drawn from your collection — nothing to buy.")
        else:
            lines.append(
                f"Built {total_cards}/60 cards — no more legal, owned {colors_display} cards "
                f"available for {fmt_label}. Buy "
                + ("other legal cards" if fmt == "coconut" else "more copies of cards above, or other legal cards,")
                + " to reach 60."
            )
        lines.append("")

    elif mode == "ideal":
        if collection_csv:
            # Built directly from sorted_picks rather than deck.what_am_i_missing() —
            # we already have the exact resolved card dicts, so there's no fuzzy
            # name resolution to redo (unlike the what_am_i_missing tool, which has
            # to fuzzy-resolve a user's raw pasted decklist text).
            diff_entries = [
                {
                    "name": card.get("fullName", ""),
                    "needed": qty,
                    "owned": owned_counts.get(card_key(card_full_name(card)), 0),
                    "missing": max(qty - owned_counts.get(card_key(card_full_name(card)), 0), 0),
                }
                for card, qty in sorted_picks
            ]
            have_fully = [e for e in diff_entries if e["missing"] == 0]
            short = [e for e in diff_entries if e["missing"] > 0]

            lines.append("### Ownership & cost to complete")
            lines.append(f"Already own {len(have_fully)}/{len(diff_entries)} unique cards in full.")
            if short:
                priced = _price_missing_entries(short, owned_prices)
                lines.append(f"\n**Missing or short ({len(short)}):**")
                for e in priced["entries"]:
                    lines.append(
                        f"- {e['name']} — need {e['needed']}, own {e['owned']}, "
                        f"missing {e['missing']} ({_price_text(e)})"
                    )
                priced_count = len(priced["priced"])
                if priced_count:
                    note = "" if priced_count == len(short) else (
                        f" ({len(short) - priced_count} card(s) had no price data)"
                    )
                    lines.append(f"\n**Estimated cost to complete: ${priced['total_cost']:.2f}**{note}")
                lines.extend(_price_notes(priced))
            else:
                lines.append("You already own every card in this deck.")
            lines.append("")
        else:
            lines.append(
                "_Pass collection_csv to see what you already own and the price to complete this deck._\n"
            )

    else:  # market
        if collection_csv:
            lines.append(
                "_collection_csv was ignored — market mode prices the full deck "
                "regardless of ownership._\n"
            )
        entries = [
            {"name": card.get("fullName", ""), "needed": qty, "owned": 0, "missing": qty}
            for card, qty in sorted_picks
        ]
        priced = _price_missing_entries(entries, {})
        lines.append("### Full deck cost")
        if priced["priced"]:
            note = "" if not priced["unpriced"] else f" ({len(priced['unpriced'])} card(s) had no price data)"
            lines.append(f"**Estimated total: ${priced['total_cost']:.2f}**{note}")
            lines += ["", *(f"- {e['name']} ({_price_text(e)})" for e in priced["priced"]), ""]
            if priced["unpriced"]:
                lines.append("No price data: " + ", ".join(e["name"] for e in priced["unpriced"]))
        elif not priced["live_price_failed"]:
            lines.append("_No price data available for any card in this deck._")
        lines.extend(_price_notes(priced))
        lines.append("")

    lines.append("---")
    lines.append(_BUILD_DECK_DISCLAIMER)

    return "\n".join(lines)


@mcp.tool()
def build_sealed_deck(pool: str, ink_colors: str = "", set_name: str = "Hyperia City") -> str:
    """
    Build the best 40-card Sealed (prerelease) deck from a player's opened
    card pool — for prerelease events, where everyone opens 6 booster packs
    (~72 cards) on-site and has ~45 minutes to build.

    Sealed rules applied: 40-card minimum; NO ink-color limit; NO copy limit
    (every copy you opened is playable, even 5+); the stamped prerelease
    promo is allowed; unused cards are the sideboard (swappable between
    games). No format-legality or rotation check — the set doesn't need to
    be released yet.

    Strategy: ranks every two-ink pair by pool depth and builds around the
    best one (or `ink_colors`), splashing a third/fourth ink only when the
    core pair can't reach 40 on its own — common from 6 packs. Ink is
    colorless in Lorcana, so a splash costs synergy, not consistency.

    Input — `pool` is one card per line, quantity optional ("2x Card Name",
    "2 Card Name", or just "Card Name"; repeats are summed). Each line can be:
      - a card name, informal or misspelled is fine ("mickey best in town");
      - the collector number printed at the card's bottom ("123", "123/204",
        "123/204 EN 14") — matched within `set_name`.

    If the user sends a PHOTO of their pool: read every visible card from the
    image and pass one line per card. Prefer the collector number when it's
    legible (most reliable); otherwise the name + subtitle. Count duplicates.
    Then tell the user which cards came back ambiguous/unrecognized so they
    can confirm, and re-call with corrected lines.

    Output: ink-pair ranking, the 40-card list by cost, splash notes, stats
    (curve, inkable count, lore), the strongest sideboard cards, and any
    ambiguous/unrecognized lines (excluded from the build — never guessed).
    Heuristic curve/keyword-value scoring with Shift-chain awareness, not a
    full synergy engine: review the list before sleeving it.

    Args:
        pool: The opened cards, one per line (names and/or collector numbers).
        ink_colors: Optional comma-separated core inks to force, e.g.
                    "Amber,Steel" (any number allowed in Sealed). Empty =
                    auto-pick the deepest pair.
        set_name: The prerelease set, used to scope name matching and to
                  read collector numbers. Default "Hyperia City" (Set 14).
    """
    valid_inks = {c.lower(): c for c in SEALED_INKS}
    raw_colors = [c.strip().lower() for c in ink_colors.split(",") if c.strip()]
    unknown = [c for c in raw_colors if c not in valid_inks]
    if unknown:
        return f'Unknown ink color(s): {", ".join(unknown)}. Valid: {", ".join(SEALED_INKS)}.'

    set_code = SETNAME_TO_LJCODE.get(set_name) if set_name else None
    if set_name and set_code is None:
        set_code = next(
            (code for name, code in SETNAME_TO_LJCODE.items() if set_name.strip().lower() in name.lower()), None
        )
        if set_code is None:
            return f'Unknown set "{set_name}". Pass e.g. "Hyperia City" or leave empty to search every set.'

    try:
        lj_cards = fetch_lorcana_json()
    except Exception as e:
        return f"Failed to fetch card data: {e}"

    resolved = resolve_sealed_pool(pool, lj_cards, set_code)
    card_pool = resolved["pool"]
    pool_total = sum(q for _, q in card_pool)
    if pool_total == 0:
        msg = "No cards recognized in the pool. Expected one card per line, e.g. \"2x Mickey Mouse - Best in Town\" or \"123/204\"."
        return msg + _sealed_problem_lines(resolved)

    result = _build_sealed_deck(card_pool, [valid_inks[c] for c in raw_colors] or None)
    picks = sorted(result["picks"], key=lambda cq: (cq[0].get("cost") or 0, cq[0].get("fullName", "")))
    total = result["total"]
    inks_label = "/".join(result["core"])

    lines = [f"## Sealed deck — {inks_label}" + (f" + {'/'.join(result['splashes'])} splash" if result["splashes"] else "")]
    lines.append(
        f"_Pool: {pool_total} cards resolved. Sealed rules: 40-card minimum, no ink limit, "
        "no copy limit; everything not in the deck is your sideboard._\n"
    )

    lines.append("### Ink pairs by pool depth")
    lines.append("| Pair | Playables | Strength |")
    lines.append("|------|-----------|----------|")
    for row in result["pair_ranking"][:5]:
        lines.append(f"| {'/'.join(row['colors'])} | {row['playables']} | {row['strength']} |")
    lines.append("")

    if result["splashes"]:
        core_count = sum(q for c, q in card_pool if _sealed_subset(c, set(result["core"])))
        lines.append(
            f"_{inks_label} has only {core_count} playable cards in your pool, so "
            f"{'/'.join(result['splashes'])} fills the rest. Ink is colorless in Lorcana — "
            "a splash costs synergy, not consistency._\n"
        )

    if total < SEALED_DECK_SIZE:
        lines.append(
            f"**SHORT: only {total} playable cards in the recognized pool, under {SEALED_DECK_SIZE}. "
            "Check the ambiguous/unrecognized lines below.**\n"
        )

    lines.append(f"### Decklist ({total} cards)")
    lines.append("| Cost | Card | Ink | Type | Qty |")
    lines.append("|------|------|-----|------|-----|")
    for card, qty in picks:
        ctype = card.get("type", "—")
        if ctype == "Action" and "Song" in (card.get("subtypes") or []):
            ctype = "Action - Song"
        ink_tag = "" if card.get("inkwell") else " ⊘"
        lines.append(
            f"| {card.get('cost', '—')} | {card.get('fullName', '—')}{ink_tag} | "
            f"{sealed_colors_label(card)} | {ctype} | {qty} |"
        )
    lines.append("_⊘ = uninkable_\n")

    stats = summarize_picks(picks)
    curve = stats["curve"]
    lines.append("### Stats")
    lines.append(
        f"- Curve: 1-2⬡ {curve['1-2']} · 3-4⬡ {curve['3-4']} · "
        f"5-6⬡ {curve['5-6']} · 7+⬡ {curve['7+']}"
    )
    lines.append(f"- Inkable: {stats['inkable_count']} · Uninkable: {stats['uninkable_count']}")
    if total and stats["uninkable_count"] > 12:
        lines.append(
            f"- HEAVY ON UNINKABLES ({stats['uninkable_count']}) — risk of missing ink drops; "
            "consider swapping a weak uninkable for an inkable sideboard card."
        )
    lines.append(f"- Types: {', '.join(f'{k} {v}' for k, v in stats['type_counts'].items())}")
    lines.append(f"- Estimated lore/turn (all questors): {stats['lore_per_turn']}")

    picked_names = {c.get("fullName") for c, _ in picks}
    sideboard = result["sideboard"][:8]
    if sideboard:
        lines.append("\n### Best sideboard cards")
        for card, qty in sideboard:
            note = "" if card.get("fullName") not in picked_names else " (extra copy)"
            lines.append(
                f"- {qty}x {card.get('fullName', '—')} — {sealed_colors_label(card)}, "
                f"{card.get('cost', '—')}⬡{note}"
            )

    lines.append("\n### Plain list")
    lines.append("```")
    lines.extend(f"{qty}x {card.get('fullName', '')}" for card, qty in picks)
    lines.append("```")

    lines.append(_sealed_problem_lines(resolved))
    lines.append(
        "\n_Heuristic curve/keyword-value builder with Shift-chain awareness — not a "
        "synergy engine. Review removal, Evasive answers, and tribal payoffs before sleeving._"
    )
    return "\n".join(line for line in lines if line is not None)


def _sealed_problem_lines(resolved: dict) -> str:
    out = []
    if resolved["ambiguous"]:
        out.append("\n### Ambiguous — not included (re-send with the full name or collector number)")
        for line, qty, cands in resolved["ambiguous"]:
            names = "; ".join(
                f"{c.get('fullName', '—')} (#{c.get('number', '?')})" for c in cands
            )
            out.append(f"- {qty}x \"{line}\" → {names}")
    if resolved["unresolved"]:
        out.append("\n### Unrecognized — not included")
        out.extend(f"- {qty}x \"{line}\"" for line, qty in resolved["unresolved"])
    return "\n".join(out)


def _duels_lookup_card(lj_card: dict) -> dict | None:
    """The duels.ink entry for a LorcanaJSON card (see api.duels_card_for)."""
    try:
        duels_cards = fetch_duels_ink()
    except Exception:
        return None
    return duels_card_for(lj_card, build_duels_lookup(duels_cards))


@mcp.tool()
def analyze_game_log(log: str, deck_list: str = "", deck_path: str = "", player: str = "") -> str:
    """
    Review a finished (or conceded) duels.ink game from its pasted game log:
    what happened turn by turn, why the game was won or lost, and concrete
    tips for next time.

    How the player gets the log: in duels.ink, open the in-game log panel and
    copy all of it. Paste it as `log` exactly as copied. It works with one
    event per line or with everything run together on one line (some copies
    lose the line breaks). "You" in the log is the player asking. Some logs
    name both players instead ("Player 1"/"Player 2", or their usernames).
    Then pass `player`; without it the tool doesn't guess, it returns a
    question naming both players. **Ask the user which one they were.**

    What it does: replays the log to track lore, ink, your hand (you see your
    own draws), both boards and every banish with its cause. It rolls back
    undone actions first, including undone quests that show up only as lore
    jumping back. If parts of the log can't be understood, the report starts
    with a warning; pass it on. Reports:
      - result, turns, on the play/draw, mulligans;
      - a per-turn table of your ink, plays (ink paid vs. available), songs,
        quests and the lore race;
      - the opponent's inks, cards seen, and the closest known tournament
        list (from get_meta's bundled decklists, same inks only);
      - key moments (multi-kill turns, top opposing questers);
      - tips: damage-sweeper exposure, board collapses to challenges,
        questing into a challenge, threats left alive too long, missed ink,
        unspent ink, ink choice, losing challenges, slow starts.

    Deck-specific tips need the player's deck. Pass it as `deck_list`
    ("4x Card Name" per line, the duels.ink import format) or `deck_path` (a
    file containing such a list, e.g. a deck .md with a duels.ink import
    block; the first current import block is used). **If neither is given and you don't
    already know which deck the player was on, ask them which deck they
    played before (or after) calling this**, since the deck comparison flags
    inked low-count payoffs, key 3–4-ofs never seen, and log cards that
    aren't in the list.

    Limits: the opponent's hand is usually hidden; when the log does show their
    opening hand and draws, those cards count as seen. Activated-ability costs
    and ink-drop payments aren't itemised in duels.ink logs, so ink math counts
    card costs paid. Tips are heuristics. Present them as things to check, not
    verdicts.

    Args:
        log: The full duels.ink game log text.
        deck_list: Optional deck list the player used ("4x Card Name" per line).
        deck_path: Optional path to a file containing the deck list.
        player: Which side the user was, only for logs that name both players:
                "1", "2" or the name. "1" and "2" mean Player 1 and Player 2;
                with usernames, "1" is whoever took the first turn. Ignored
                when the log says "You".
    """
    from .gamelog import analyze_game_log as _analyze_log, format_game_review, read_deck_file
    deck_text = deck_list
    if not deck_text.strip() and deck_path.strip():
        try:
            deck_text = read_deck_file(deck_path.strip())
        except OSError as e:
            return f"Couldn't read deck_path: {e}"
    try:
        result = _analyze_log(log, deck_text, player=player)
    except Exception as e:
        return f"Failed to analyze the log: {e}"
    return format_game_review(result)


@mcp.tool()
def get_meta(ink_colors: str = "", event: str = "") -> str:
    """
    Return a hand-maintained Core Constructed metagame snapshot: a tier list
    of every two-ink pair (archetype name, tier, rough meta share, playstyle)
    plus a summary of recent notable tournament results — for answering
    "what's strong right now" or "how does my ink pair compare". With `event`
    set, returns that tournament's full standings and decklists instead.

    Unlike every other tool here, this is NOT a live fetch. There is no free,
    structured feed for competitive metagame share or tournament decklists —
    inkDecks.com and lorcana.gg publish this as HTML, and tournament results
    circulate as social-media images, not an API. This tool instead returns a
    versioned snapshot bundled into the package at release time (see
    `lorcana_mcp/meta.py` / `tournaments.py` and the CHANGELOG for when it was
    last refreshed). The response states its own snapshot date and sources up
    front, and flags which rows have actually been checked against a real
    recent tournament result versus older, unverified metagame-tracker data
    — don't treat an old row's tier/meta-share as more current than it is.
    Tournament decklists are transcribed from card-grid images: counts/art
    are reliable, but a few 1-of tech slots and some subtitles are best-effort
    (per-list notes flag where).

    Usage guidelines: reach for this when a player asks what's currently
    good, whether a given ink pair is competitive, or wants context before
    calling `build_deck`. For a specific event's lists, pass `event` (the
    plain snapshot output lists which events are available). It complements
    `build_deck`/`analyze_deck`, which build or evaluate one concrete deck.

    Args:
        ink_colors: Optional pair of ink colors to filter to one tier-list
                    row, comma- or slash-separated, e.g. "Emerald,Steel" or
                    "Amber/Sapphire" (order doesn't matter). Ignored if
                    `event` is set.
        event: Optional tournament key or name fragment (e.g. "nac",
               "kobe", "asia-championship-2026") to get that event's full
               standings + decklists instead of the tier list.
    """
    return format_meta_snapshot(ink_colors, event) + get_meta_notice()


def main() -> None:
    startup_stderr_notice()
    mcp.run()
