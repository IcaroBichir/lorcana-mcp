# rank_meta_decks

"Which tournament deck can I build, and what would it cost?"

Compares the tournament lists bundled with the package with your collection. The deck that needs the fewest extra cards comes first.

**It ranks how buildable a deck is with your cards, not how good it is.** For what's strong, use `get_meta`.

## Example

> "Which Tampa deck am I closest to? Keep my current deck built. I can borrow from a friend."

```
rank_meta_decks(
    collection_csv="/path/collection.csv", event="tampa", limit=1,
    keep_deck_paths=["/path/my_deck.md"],
    lender_csv="/path/friend.csv", lender_deck_paths=["/path/friend_deck.md"])
```

Part of the reply, for a made-up collection (prices from 2026-12-23):

| # | Deck | Finish | Can use | Own, free | Borrow | Own, in use | Missing | Cost to finish | Core-legal | Similar lists |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Amber/Steel Lilo & Stitch Aggro — Michael Wockenfuss | Top 16, Disney Lorcana Challenge Tampa 2026 (2026-12-20) | **44/60** | 41 | 3 | 2 | 14 | $33.50 | yes | 0 |

**To buy (16 cards, $33.50)**
- 2x Dale - Ready for His Shot ($12.52: 2 × $6.26, Wilds Unknown #22, Normal)
- 2x Grandmother Willow - Ancient Advisor ($4.82: 2 × $2.41, Winterspell #13, Normal; 2 you own are in your other decks)
- …

**To borrow (3 cards)**
- 2x Angel - Siren Singer
- 1x Toulouse - Rough and Tumble

## Arguments

| Argument | Meaning |
|---|---|
| `collection_csv` | Your TCGPlayer export, raw or enriched. |
| `event` | Event key or part of its name. Empty: every event since the newest set came out. |
| `ink_colors` | One or two inks, e.g. `"Amber,Steel"`. Empty: all. |
| `keep_deck_paths` | Files of the decks you want to keep built. |
| `lender_csv` | Collection of someone who lends you cards. |
| `lender_deck_paths` | The lender's deck files. |
| `max_cost` | Hide lists that cost more than this to finish, in USD. `-1`: no limit. |
| `limit` | How many decks to show (default 10). |

## How cards are counted

Every copy in a list is in exactly one column:

- **Own, free**: yours, and no listed deck needs it.
- **Borrow**: the lender's, and no listed deck needs it.
- **Own, in use**: yours, but a listed deck needs it.
- **Missing**: everything else.

"Can use" is own, free + borrow. The cost covers "own, in use" and "missing", so the listed decks stay together. For the closest deck, the reply says how much you'd save by using the copies in your own decks, and by using the ones set aside for the lender's.

If a listed deck needs more copies than its owner has, the other person's spare copies are set aside for it, and they aren't offered again. The reply says how many.

A deck you share with the lender should be listed on one side only. If a deck on each side shares 40 or more cards, the reply starts with a warning, because counting it twice can change the ranking.

## Order and grouping

1. Fewest cards still needed.
2. Lowest cost. Lists with a card that has no price come after those with a full price.
3. Best finish, then the newest event.

Lists with the same inks and at least 40 cards in common are shown as one deck: the closest one, with the number of others under "Similar lists". With `max_cost`, the row shows the closest list within the limit, and the number still counts the whole group.

## Limits

- The lists are a snapshot bundled at release time, not a live feed. Lists with fewer than 60 cards are skipped, and the reply says how many.
- A name that fits several cards, or none, is never guessed. It counts as missing, has no price, and is named in the reply.
- Each price is the cheapest exact printing on TCGplayer that day, not a quote. Shipping isn't included.
- Core legality is checked as of today, so an older list can contain cards that have rotated out. "Not confirmed" means it couldn't be fully checked.
