"""Which tournament decks a collection is closest to building, and the cost.

    lists, skipped = load_meta_lists(find_events(""))
    pool = spare_copies(owned, keep_decks, lender_owned, lender_decks)
    ranked = rank_lists(lists, pool, owned_prices)
    print(format_ranking(...))

It ranks how buildable a deck is, not how good it is. See
docs/features/meta_ranking.md for the counting rules.
"""
from __future__ import annotations

import csv
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

from .api import build_duels_lookup, card_key, fetch_duels_ink, fetch_lorcana_sets
from .collection import load_collection_csv, missing_price_notes, price_missing_entries, price_text
from .deck import analyze_deck, read_deck_file
from .pricing import Printing
from .tournaments import TOURNAMENTS, _match_event

DECK_SIZE = 60
# Lists sharing this many cards are shown as one deck. Archetype names differ
# between events ("Madrigal Midrange", "Madrigal / Gargoyles Midrange"), so
# they can't be compared. Lists of one archetype nearly always share 40 or more
# cards; the few pairs just under that show as two rows.
SIMILAR_CARDS = 40
_INKS = ("Amber", "Amethyst", "Emerald", "Ruby", "Sapphire", "Steel")
_UNPLACED = 1000
# "(⚠ only 55 cards captured)" after a player's name. The reply gives the count itself.
_CAPTURE_NOTE_RE = re.compile(r"\s*\((?:⚠|partial)[^)]*\)$")


class RankingError(Exception):
    """Bad input, with a message for the user."""


# ── Tournament lists ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class MetaList:
    """One complete tournament list, with its cards identified."""
    event: str
    date: str
    place: str
    player: str
    archetype: str
    inks: str
    cards: dict[str, int]              # full card name -> copies
    unidentified: tuple[tuple[int, str], ...]  # lines that match no single card
    core_legal: bool | None            # None: couldn't be fully checked
    not_core_legal: tuple[str, ...]

    @property
    def total(self) -> int:
        return sum(self.cards.values()) + sum(qty for qty, _ in self.unidentified)

    @property
    def title(self) -> str:
        deck = self.inks if self.archetype == self.inks else f"{self.inks} {self.archetype}"
        return f"{deck} — {self.player}"


def current_set() -> tuple[str, str]:
    """(name, release date) of the newest set that was out by the latest event."""
    latest_event = max(t["date"] for t in TOURNAMENTS.values())
    released = [(s["releaseDate"], s["name"]) for s in fetch_lorcana_sets().values()
                if s.get("type") == "expansion" and s.get("releaseDate")
                and s["releaseDate"] <= latest_event]
    day, name = max(released)
    return name, day


def find_events(event: str) -> list[str]:
    """Event keys matching `event`, or every event since the current set's release."""
    if not event.strip():
        released = current_set()[1]
        return [key for key, t in TOURNAMENTS.items() if t["date"] >= released]
    keys = _match_event(event)
    if not keys:
        raise RankingError(f'No tournament matches "{event}". Known events: {", ".join(TOURNAMENTS)}.')
    return keys


def parse_inks(ink_colors: str) -> set[str]:
    """{"Amber", "Steel"} from "amber/steel" or "Amber,Steel". Empty means any."""
    inks = {part.strip().title() for part in re.split(r"[,/]", ink_colors) if part.strip()}
    if not inks <= set(_INKS) or len(inks) > 2:
        raise RankingError(f'ink_colors takes one or two of {", ".join(_INKS)} (got "{ink_colors}").')
    return inks


def load_meta_lists(events: list[str], inks: set[str] = frozenset(),
                    duels_lookup: dict | None = None) -> tuple[list[MetaList], list[MetaList]]:
    """(complete lists, incomplete ones with under 60 cards)."""
    lists, incomplete = [], []
    for key in events:
        event = TOURNAMENTS[key]
        for entry in event["decklists"]:
            if not inks <= {ink.strip() for ink in entry["inks"].split("/")}:
                continue
            meta_list = _meta_list(event, entry, duels_lookup)
            (incomplete if meta_list.total < DECK_SIZE else lists).append(meta_list)
    return lists, incomplete


def _meta_list(event: dict, entry: dict, duels_lookup: dict | None) -> MetaList:
    deck = analyze_deck("\n".join(entry["cards"]), duels_lookup)
    place, _, player = entry["label"].partition(" — ")
    return MetaList(
        event=event["name"], date=event["date"], place=place, player=_CAPTURE_NOTE_RE.sub("", player) or place,
        archetype=entry["archetype"], inks=entry["inks"].replace(" / ", "/"),
        cards={e["name"]: e["qty"] for e in deck["entries"]},
        unidentified=tuple((u["qty"], u["name"]) for u in deck["unresolved"]),
        core_legal=deck["legality"]["core_legal"],
        not_core_legal=tuple(deck["legality"]["not_core_legal"]),
    )


def finish_rank(place: str) -> int:
    """1 for a champion, 8 for a Top 8, a high number for no placement."""
    text = place.lower()
    if "champion" in text:
        return 1
    if "runner-up" in text or "finalist" in text:
        return 2
    m = re.match(r"(\d+)(?:st|nd|rd|th)\b|top (\d+)\b", text)
    return int(m.group(1) or m.group(2)) if m else _UNPLACED


# ── Copies that are free to use ────────────────────────────────────────────────

@dataclass(frozen=True)
class DeckFile:
    """The list in one deck file. `cards` is by card_key."""
    path: str
    cards: Counter
    unidentified: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class Pool:
    """Copies by card_key."""
    owned: dict[str, int]
    free: dict[str, int]                                      # owned, and no listed deck needs them
    borrowable: dict[str, int] = field(default_factory=dict)  # the lender's, and no listed deck needs them
    lent: dict[str, int] = field(default_factory=dict)        # owned, and set aside for the lender's decks
    borrowed: dict[str, int] = field(default_factory=dict)    # the lender's, and set aside for the user's decks


def load_deck_files(paths: list[str]) -> list[DeckFile]:
    """The deck in each file. A file given twice counts once, however its path is spelled."""
    decks = []
    for path in dict.fromkeys(str(Path(p).expanduser().resolve()) for p in paths if p.strip()):
        try:
            deck = analyze_deck(read_deck_file(path))
        except (OSError, UnicodeDecodeError) as e:
            raise RankingError(f"Can't read the deck file {path}: {e}") from e
        if not deck["entries"]:
            raise RankingError(f'No deck list found in {path}. Expected lines like "4x Goofy - Musketeer".')
        decks.append(DeckFile(path, Counter({card_key(e["name"]): e["qty"] for e in deck["entries"]}),
                              tuple((u["qty"], u["name"]) for u in deck["unresolved"])))
    return decks


def look_alikes(decks: list[DeckFile]) -> list[tuple[DeckFile, DeckFile, int]]:
    """(deck, deck, shared cards) for files that may be one physical deck."""
    pairs = [(a, b, (a.cards & b.cards).total()) for a, b in combinations(decks, 2)]
    return [pair for pair in pairs if pair[2] >= SIMILAR_CARDS]


def _demand(decks: list[DeckFile]) -> Counter:
    return sum((d.cards for d in decks), Counter())


def spare_copies(owned: dict[str, int], keep: list[DeckFile] = (),
                 lender_owned: dict[str, int] | None = None,
                 lender_decks: list[DeckFile] = ()) -> Pool:
    """What's left of both collections once every listed deck is built.

    A deck that needs more copies than its owner has is taken to be using the
    other person's spare ones, so those aren't free either.
    """
    mine, theirs = Counter(owned), Counter(lender_owned or {})
    keep_need, lender_need = _demand(keep), _demand(lender_decks)
    # Counter subtraction drops zero and negative counts; & takes the lower count.
    my_spare, their_spare = mine - keep_need, theirs - lender_need
    to_me = (keep_need - mine) & their_spare
    to_them = (lender_need - theirs) & my_spare
    return Pool(owned, my_spare - to_them, their_spare - to_me, to_them, to_me)


# ── Ranking ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CardNeed:
    """Where the copies of one card come from. The five counts add up to `needed`."""
    name: str
    needed: int
    free: int       # owned and not in a listed deck
    borrow: int     # spare in the lender's collection
    in_use: int     # owned, but in one of the user's listed decks
    lent: int       # owned, but set aside for the lender's listed decks
    missing: int    # not available from either collection

    @property
    def tied_up(self) -> int:
        """Owned copies that a listed deck needs."""
        return self.in_use + self.lent

    @property
    def to_get(self) -> int:
        """Copies to buy if every listed deck stays together."""
        return self.tied_up + self.missing


@dataclass
class RankedList:
    """One tournament list compared with the pool."""
    meta: MetaList
    needs: list[CardNeed]
    prices: dict[str, dict] = field(default_factory=dict)  # card name -> priced entry
    similar: int = 0  # other lists this one stands for

    def count(self, bucket: str) -> int:
        return sum(getattr(n, bucket) for n in self.needs)

    @property
    def usable(self) -> int:
        return self.count("free") + self.count("borrow")

    @property
    def short(self) -> int:
        return self.meta.total - self.usable

    def cost_of(self, bucket: str) -> float:
        """Price of the copies in one bucket, leaving out cards with no price."""
        return sum(getattr(n, bucket) * (self.prices[n.name]["unit_price"] or 0)
                   for n in self.needs if getattr(n, bucket))

    @property
    def cost(self) -> float:
        return self.cost_of("to_get")

    @property
    def unpriced(self) -> int:
        """Copies the cost leaves out: no price, or not identified."""
        return (sum(n.to_get for n in self.needs if n.to_get and self.prices[n.name]["unit_price"] is None)
                + sum(qty for qty, _ in self.meta.unidentified))


def compare_list(meta: MetaList, pool: Pool) -> RankedList:
    """Split every card of one list into the CardNeed counts."""
    needs = []
    for name, needed in meta.cards.items():
        key = card_key(name)
        free = min(needed, pool.free.get(key, 0))
        borrow = min(needed - free, pool.borrowable.get(key, 0))
        rest = needed - free - borrow
        lent = pool.lent.get(key, 0)
        in_use = min(rest, pool.owned.get(key, 0) - pool.free.get(key, 0) - lent)
        lent = min(rest - in_use, lent)
        needs.append(CardNeed(name, needed, free, borrow, in_use, lent, rest - in_use - lent))
    return RankedList(meta, needs)


def add_prices(ranked: list[RankedList], owned_prices: dict[str, Printing]) -> dict:
    """Price every card any list still needs, once. Returns the
    price_missing_entries result, for its notes."""
    names = dict.fromkeys(n.name for r in ranked for n in r.needs if n.to_get)
    priced = price_missing_entries([{"name": name, "missing": 1} for name in names], owned_prices)
    by_name = {e["name"]: e for e in priced["entries"]}
    for r in ranked:
        r.prices = by_name
    return priced


def _sort_key(r: RankedList) -> tuple:
    newest_first = -int(r.meta.date.replace("-", ""))
    return r.short, r.unpriced > 0, round(r.cost, 2), finish_rank(r.meta.place), newest_first


def group_similar(ranked: list[RankedList]) -> list[list[RankedList]]:
    """Groups of near-identical lists. Each list is compared with a group's first."""
    groups: list[list[RankedList]] = []
    for r in ranked:
        cards = Counter(r.meta.cards)
        for group in groups:
            first = group[0].meta
            if first.inks == r.meta.inks and (cards & Counter(first.cards)).total() >= SIMILAR_CARDS:
                group.append(r)
                break
        else:
            groups.append([r])
    return groups


def pick_lists(groups: list[list[RankedList]], max_cost: float = -1) -> list[RankedList]:
    """The best list of each group whose known cost is within max_cost (negative:
    no limit), best first. `similar` counts the whole group, whatever it costs."""
    picked = []
    for group in groups:
        best = next((r for r in group if max_cost < 0 or round(r.cost, 2) <= max_cost), None)
        if best:
            best.similar = len(group) - 1
            picked.append(best)
    return sorted(picked, key=_sort_key)


def rank_lists(lists: list[MetaList], pool: Pool,
               owned_prices: dict[str, Printing]) -> tuple[list[RankedList], dict]:
    """(every list, closest to finished first; the price data, for its notes)."""
    ranked = [compare_list(meta, pool) for meta in lists]
    priced = add_prices(ranked, owned_prices)
    return sorted(ranked, key=_sort_key), priced


# ── Text ───────────────────────────────────────────────────────────────────────

def _cost_text(r: RankedList) -> str:
    if not r.unpriced:
        return f"${r.cost:.2f}"
    return f"${r.cost:.2f} + {r.unpriced} unpriced"


def _legal_text(meta: MetaList) -> str:
    if meta.not_core_legal:
        return "no"
    return "yes" if meta.core_legal else "not confirmed"


def _usable_text(r: RankedList) -> str:
    text = f"**{r.usable}/{r.meta.total}**"
    if r.count("borrow"):
        text += f" ({r.count('free')} yours + {r.count('borrow')} borrowed)"
    return text


def _table(groups: list[RankedList]) -> list[str]:
    lines = ["| # | Deck | Finish | Can use | Own, in use | Missing "
             "| Cost to finish | Core-legal | Similar lists |",
             "|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(groups, 1):
        m = r.meta
        missing = r.count("missing") + sum(qty for qty, _ in m.unidentified)
        lines.append(
            f"| {i} | {m.title} | {m.place}, {m.event} ({m.date}) | {_usable_text(r)} "
            f"| {r.count('tied_up')} | {missing} "
            f"| {_cost_text(r)} | {_legal_text(m)} | {r.similar} |")
    return lines


def _buy_line(r: RankedList, need: CardNeed) -> str:
    price = r.prices[need.name]
    unit = price["unit_price"]
    entry = {**price, "missing": need.to_get, "line_cost": None if unit is None else unit * need.to_get}
    in_use = f"; {need.in_use} you own are in your other decks" if need.in_use else ""
    lent = f"; {need.lent} you own are set aside for the lender's decks" if need.lent else ""
    return f"- {need.to_get}x {need.name} ({price_text(entry)}{in_use}{lent})"


def _top_details(r: RankedList) -> list[str]:
    lines = ["", f"## Finishing #1: {r.meta.title}"]
    to_get = [n for n in r.needs if n.to_get]
    if to_get:
        lines += ["", f"**To buy ({sum(n.to_get for n in to_get)} cards, {_cost_text(r)})**",
                  *(_buy_line(r, n) for n in to_get)]
        lines += [f"\nUsing the {r.count(bucket)} copies {where} would save ${r.cost_of(bucket):.2f}."
                  for bucket, where in (("in_use", "in your other decks"),
                                        ("lent", "set aside for the lender's decks")) if r.count(bucket)]
    elif not r.meta.unidentified:
        lines += ["", "Nothing to buy."]
    borrow = [n for n in r.needs if n.borrow]
    if borrow:
        lines += ["", f"**To borrow ({r.count('borrow')} cards)**",
                  *(f"- {n.borrow}x {n.name}" for n in borrow)]
    return lines


def _card_lines(cards: tuple[tuple[int, str], ...]) -> str:
    return ", ".join(f"{qty}x {name}" for qty, name in cards)


def _list_notes(groups: list[RankedList]) -> list[str]:
    """What's odd about the lists shown: unknown, illegal or extra cards."""
    notes = []
    for i, r in enumerate(groups, 1):
        m = r.meta
        if m.unidentified:
            notes.append(f"- #{i} has unidentified cards, counted as missing and not priced: "
                         f"{_card_lines(m.unidentified)}.")
        if m.not_core_legal:
            notes.append(f"- #{i} has cards that aren't Core-legal today: {', '.join(m.not_core_legal)}.")
        if m.total != DECK_SIZE:
            notes.append(f"- #{i} has {m.total} cards as published.")
    return notes


def format_ranking(groups: list[RankedList], scope: str, priced: dict, notes: list[str],
                   warnings: list[str] = ()) -> str:
    """The reply: warnings, the table, how to finish the top deck, and what was assumed."""
    return "\n".join([
        "# Tournament decks you're closest to building", "",
        "**This ranks how buildable each deck is with your cards, not how good it is.** " + scope, "",
        *(line for w in warnings for line in (w, "")),
        *_table(groups), "",
        "_Can use leaves out cards that a listed deck needs. Cost to finish covers the \"own, in use\" and \"missing\" copies, "
        "so the listed decks stay together._",
        *_top_details(groups[0]), "",
        *_list_notes(groups), *(f"- {n}" for n in notes), "",
        *missing_price_notes(priced),
    ])


# ── Tool ───────────────────────────────────────────────────────────────────────

def _load_csv(path: str) -> tuple[dict[str, int], dict[str, Printing]]:
    if not path.strip():
        raise RankingError("collection_csv is empty. Pass the path of the collection file.")
    try:
        counts, prices = load_collection_csv(str(Path(path).expanduser()))
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise RankingError(f"Can't read the collection file {path}: {e}") from e
    if not counts:
        raise RankingError(f"No owned cards found in {path}. Expected a TCGPlayer export with "
                           '"Product Name" and "Add to Quantity" columns.')
    return counts, prices


def _duels_lookup() -> dict | None:
    try:
        return build_duels_lookup(fetch_duels_ink())
    except Exception:
        return None


def _names(decks: list[DeckFile]) -> str:
    return ", ".join(Path(d.path).name for d in decks)


def _pool_notes(keep: list[DeckFile], lender: list[DeckFile], pool: Pool, has_lender: bool) -> list[str]:
    """Which decks were left whole, and what that assumed."""
    notes = [f"Your decks left whole: {_names(keep)}." if keep else
             "No decks to keep were given, so cards in your built decks count as free."]
    if lender:
        notes.append(f"Lender decks left whole: {_names(lender)}.")
    elif has_lender:
        notes.append("No lender decks were given, so every copy the lender owns counts as spare.")
    if pool.borrowed or pool.lent:
        notes.append("Set aside to complete those decks, because they need more copies than their owner has: "
                     f"{sum(pool.borrowed.values())} of the lender's for your decks, "
                     f"{sum(pool.lent.values())} of yours for the lender's.")
    notes += [f"Unknown cards in {_names([d])}, so not set aside: {_card_lines(d.unidentified)}."
              for d in [*keep, *lender] if d.unidentified]
    return notes


def _shared_deck_warnings(decks: list[DeckFile]) -> list[str]:
    return [f"**Check this first:** {_names([a])} and {_names([b])} share {shared} cards and were counted "
            "as two decks. If they are one physical deck, run this again with only one of the files; "
            "the ranking can change."
            for a, b, shared in look_alikes(decks)]


def _scope(event: str, events: list[str], lists: int, skipped: list[MetaList], inks: set[str]) -> str:
    names = ", ".join(TOURNAMENTS[k]["name"] for k in events)
    era = "" if event.strip() else f" since {current_set()[0]} came out"
    text = f"Compared {lists} complete {'/'.join(sorted(inks)) + ' ' if inks else ''}list(s){era}, from: {names}."
    if skipped:
        text += f" Skipped {len(skipped)} incomplete list(s): " + "; ".join(
            f"{m.player} ({m.place}, {m.event}, {m.total} cards)" for m in skipped) + "."
    return text


def _run(collection_csv: str, event: str, ink_colors: str, keep_deck_paths: list[str],
         lender_csv: str, lender_deck_paths: list[str], max_cost: float, limit: int) -> str:
    if not math.isfinite(max_cost):
        raise RankingError("max_cost must be an amount in USD, or -1 for no limit.")
    if lender_deck_paths and not lender_csv.strip():
        raise RankingError("lender_deck_paths needs lender_csv, the lender's collection file.")
    inks, events = parse_inks(ink_colors), find_events(event)
    owned, owned_prices = _load_csv(collection_csv)
    lender_owned = _load_csv(lender_csv)[0] if lender_csv.strip() else {}
    keep, lender = load_deck_files(keep_deck_paths), load_deck_files(lender_deck_paths)
    pool = spare_copies(owned, keep, lender_owned, lender)

    lists, skipped = load_meta_lists(events, inks, _duels_lookup())
    scope = _scope(event, events, len(lists), skipped, inks)
    if not lists:
        raise RankingError(f"No complete list to compare. {scope}")
    ranked, priced = rank_lists(lists, pool, owned_prices)
    notes = _pool_notes(keep, lender, pool, bool(lender_owned))
    if max_cost >= 0:
        notes.append(f"Only lists that cost ${max_cost:.2f} or less to finish. Unpriced cards "
                     "aren't counted, so a list with some may cost more.")
    picked = pick_lists(group_similar(ranked), max_cost)
    if not picked:
        cheapest = min(ranked, key=lambda r: r.cost)
        raise RankingError(f"No list costs ${max_cost:.2f} or less to finish. The cheapest is "
                           f"{cheapest.meta.title}, at {_cost_text(cheapest)}.")
    shown = picked[:max(limit, 1)]
    if len(shown) < len(picked):
        notes.append(f"{len(picked) - len(shown)} more deck(s) not shown; raise `limit` to see them.")
    return format_ranking(shown, scope, priced, notes, _shared_deck_warnings(keep + lender))


def rank_meta_decks(collection_csv: str, event: str = "", ink_colors: str = "",
                    keep_deck_paths: list[str] = [], lender_csv: str = "",
                    lender_deck_paths: list[str] = [], max_cost: float = -1, limit: int = 10) -> str:
    """
    Use this for "which tournament deck can I build, and what would it cost?".
    Compares the bundled tournament lists with a collection and ranks them by
    how many cards the user can already use, then by cost to finish.

    It ranks how buildable a deck is, not how good; use `get_meta` for that,
    and `what_am_i_missing` for one specific list. Near-identical lists show
    as one row. The top deck gets a shopping list, each card at its cheapest
    exact TCGplayer printing. Writes no files.

    Ask which decks the user (and the lender) want to keep built, and pass
    their files: otherwise cards already in those decks count as free.

    Args:
        collection_csv: Absolute path to the collection CSV (TCGPlayer export, raw or enriched).
        event: Event key or name part ("worlds", "tampa"). Empty: every event since the newest set.
        ink_colors: One or two inks, e.g. "Amber,Steel". Empty: all.
        keep_deck_paths: The user's deck files whose cards must stay put. List a
            deck shared with the lender on one side only.
        lender_csv: Collection CSV of someone who lends cards.
        lender_deck_paths: The lender's deck files. Copies in them are never offered.
        max_cost: Hide lists that cost more USD than this to finish. -1: no limit.
        limit: How many decks to show.
    """
    try:
        return _run(collection_csv, event, ink_colors, keep_deck_paths,
                    lender_csv, lender_deck_paths, max_cost, limit)
    except RankingError as e:
        return f"Error: {e}"


def register(mcp) -> None:
    mcp.tool()(rank_meta_decks)
