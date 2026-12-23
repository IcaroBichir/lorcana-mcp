# draw_odds

The exact chance of drawing a card, or any of several cards, by a given turn.
Use it to decide how many copies to run, or whether you can count on a Shift
base early. It reads deck files and never writes anything.

## Example

```
draw_odds(cards=["Stitch - Rock Star"], copies=4, by_turn=3, mulligan=7)
```

```
Going first, putting back up to 7: **71.44%** to have at least 1 of Stitch - Rock Star by your turn 3 (48.75% with no mulligan). Copies counted: 4 in 60 cards.

Chance of at least 1, by number of copies in the deck:

| Your turn | Turn draws | 1 | 2 | 3 | 4 (yours) |
|---|---|---|---|---|---|
| Opening hand | 0 | 23.33% | 41.53% | 55.64% | 66.54% |
| 1 | 0 | 23.33% | 41.53% | 55.64% | 66.54% |
| 2 | 1 | 24.78% | 43.73% | 58.15% | 69.06% |
| 3 | 2 | 26.23% | 45.90% | 60.57% | 71.44% |
| 4 | 3 | 27.67% | 48.02% | 62.88% | 73.68% |
| 5 | 4 | 29.12% | 50.10% | 65.11% | 75.79% |
| 6 | 5 | 30.57% | 52.13% | 67.25% | 77.76% |
| 7 | 6 | 32.01% | 54.13% | 69.29% | 79.62% |
| 8 | 7 | 33.46% | 56.08% | 71.25% | 81.35% |

Model: 7-card opening hand. To alter it, keep every wanted card, put up to 7 others on the bottom, draw that many, then shuffle. The player going first doesn't draw on turn 1. Only each turn's normal draw is counted: no card-draw effects, searches or Shift.
```

With a deck, pass `deck_path` or `deck_list` and leave `copies` out. The reply
then lists which deck cards it counted.

```
draw_odds(cards=["Lilo", "Stitch"], deck_path="/path/to/deck.md", by_turn=3)
```

## Arguments

| Argument | Default | Meaning |
|---|---|---|
| `cards` | required | One or more names, counted as interchangeable. With a deck, a full name ("Stitch - Rock Star") or a character name ("Stitch") that stands for every version of it in the deck. A single string is split on ";", since card names can contain commas. |
| `deck_list`, `deck_path` | none | The deck. `deck_list` wins if both are given. |
| `min_copies` | 1 | How many of the wanted cards you need. |
| `by_turn` | 0 | Your own turn number, after its draw. 0 is the opening hand. |
| `on_play` | true | True if you go first. |
| `mulligan` | 0 | Most other cards you'd put back, 0 to 7. |
| `deck_size` | 60 | Only without a deck. |
| `copies` | none | Only without a deck, and required then. |

## The rules used

From the [Disney Lorcana Comprehensive Rules](https://files.disneylorcana.com/CRUpdate_EN_Oct-2026.pdf),
version 2.3.0, effective October 16, 2026:

- 2.2.1.4: "each player draws 7 cards."
- 2.2.2.1: "the starting player selects any number of cards from their hand and
  places them on the bottom of their deck without revealing them. Then, they
  draw until they have 7 cards in their hand." 2.2.2.2 gives the other player
  the same step.
- 2.2.2.3: "each player who altered their hand by 1 or more cards shuffles
  their deck."
- 3.2.3.1: "If this turn is the first turn of the game, the starting player
  skips this step" (the draw).

The order in 2.2.2 matters. The shuffle comes after the replacements are drawn,
so you can't draw back the cards you just put away.

## The math

Hypergeometric, computed exactly. With N cards in the deck, K of them wanted:

1. The opening hand holds `k` wanted cards: 7 drawn from N.
2. All `k` are kept. `m` others go to the bottom, where `m` is `mulligan` or
   `7 - k`, whichever is smaller. The `m` replacements are drawn from the
   N - 7 cards above them, which hold K - `k` wanted.
3. The shuffled deck again holds N - 7 cards. The cards put back aren't wanted,
   so it holds whatever wanted cards are still unseen. Each turn draw comes
   from it.

## Limits

- Only the normal draw of each turn is counted. Card-draw effects, searching
  and looking at the top of the deck raise your real odds.
- The mulligan is the one that only cares about the cards you asked for. A real
  one also keeps other good cards, which lowers these odds.
- It's the chance of having seen the cards, not of being able to play them: it
  ignores ink, and cards you inked or already played still count.
- A character name counts every version in the deck, including ones that are
  too expensive to be a Shift base. To check a Shift base, list the cheap
  versions by their full names.
- Lines in the deck that aren't recognized cards count toward its size but are
  never wanted. Sideboard cards are left out.
- Decks of 7 to 500 cards.
