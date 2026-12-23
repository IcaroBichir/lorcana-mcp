# compare_collections

For after you open packs (or trade, or sell) and export your collection again:
what's new, and what does it change for your decks?

## Example

A made-up collection, after opening a few packs.

> Compare my March export with April's, and check my Frozen deck.

```
compare_collections(
    old_csv="/path/march.csv",
    new_csv="/path/april.csv",
    deck_paths=["/path/frozen.md"],
    watchlist="Mickey Mouse\nStitch")
```

Output:

```
# Collection changes: march.csv → april.csv

**Copies:** 7 → 11 (+4). **Different cards:** 4 → 5.

## Most valuable new copies

- 1 × Mickey Mouse - Brave Little Tailor: $12.00 each — The First Chapter #115, Normal
- 1 × Maui - Hero to All: $1.25 each — The First Chapter #114, Normal
- 2 × Elsa - Snow Queen: $0.50 each — The First Chapter #41, Normal
- 1 × Simba - Protective Cub: $0.40 each — The First Chapter #20, Cold Foil

All new copies together: $14.65.
_TCGplayer market price of each exact printing, as saved in the newer file. A snapshot, not a quote._

## Your decks

_Each deck is checked on its own, so one copy can count for several._

### frozen.md

You had 5 of 10 cards, now 7.
- Filled by the new export: 2 × Elsa - Snow Queen
- Still missing 3:
  - Olaf - Friendly Snowman (3 of 4 owned) — $0.10: 1 × $0.10, The First Chapter #52, Normal
  - Stitch - Rock Star (0 of 2 owned) — $6.00: 2 × $3.00, The First Chapter #23, Normal
- Cost to finish: $6.10

_TCGplayer market price (via tcgcsv.com), cheapest printing of each card — a daily snapshot, not a quote._

## Watchlist

- Mickey Mouse - Brave Little Tailor: found, 1 new (now 1)
- Stitch: not found, you don't own it

## New cards — 1 card, +1 copy

- Mickey Mouse - Brave Little Tailor: 1 (+1 The First Chapter #115, Normal)

## More copies — 2 cards, +3 copies

- Maui - Hero to All: 1 → 2 (+1 The First Chapter #114, Normal)
- Elsa - Snow Queen: 2 → 4 (+2 The First Chapter #41, Normal)

## Printings swapped — 1 card

- Simba - Protective Cub: still 1 (−1 The First Chapter #20, Normal; +1 The First Chapter #20, Cold Foil)
```

## Arguments

| Argument | Meaning |
|---|---|
| `old_csv`, `new_csv` | The two collection files. Enriched ones are best; a raw TCGPlayer export also works, with a warning. |
| `deck_paths` | Optional deck files. For each: the missing copies the new export fills, any it no longer covers, what is still missing and its cost. |
| `watchlist` | Optional card names, one per line (commas and "1." numbering also work): the text itself or a file path. A character name ("Elsa") matches every version you own. |

## How it counts

- A **card** is counted by name, whatever the printing. Spelling differences
  (accents, punctuation, capitals) and TCGPlayer's trailing "(...)" note are
  ignored.
- A **printing** is one TCGplayer product in one finish and condition. The same
  number of copies in a different printing is listed under "Printings swapped".
- A swapped copy, or one whose condition changed, is not new: it is left out of
  "Most valuable new copies" and its total. If a card both swapped and gained
  copies, the swapped-in ones are taken to be the cheapest.
- Copies are the "Add to Quantity" column. Rows of one printing are added up.

## Prices

- New copies: the TCG Market Price of that exact printing as saved in the newer
  file. If the file has none, today's price for the same product and finish,
  marked "(today's price)".
- Missing deck cards: today's cheapest printing on TCGplayer, named. These are
  the same prices `what_am_i_missing` gives.

## Limits

- Read-only; it writes no files.
- A card TCGPlayer renamed between two exports shows as one gone and one new.
- Each deck is checked on its own, so one new copy can count for several decks.
- Decks are checked by card count only, not legality (use `analyze_deck`).
- Quest-only Illumineer's Quest cards are left out when both files are enriched.
- Each list shows at most 40 entries, then says how many more there are. The
  card lists put the most valuable first.
- The reply starts with a warning when less than 80% of the older file's copies
  are in the newer one, or when nothing is new and copies are gone. The files may
  be different collections or in the wrong order. A wrong order isn't always
  caught, so check that the older file is first.
