# Game history

Two tools for keeping a record of your games in plain Markdown files.

- `record_game` turns a duels.ink game log into an entry: one table row and a short section.
- `summarize_history` reads the tables in those files and adds up your wins and losses.

Neither one writes to a file. You paste the entry, or ask your assistant to.

## Record a game

> "Log this game. I was on decks/ink_race.md against the Hard bot." (paste the whole log)

`record_game(log="...", deck_path="/Users/me/decks/ink_race.md", opponent="Amber/Steel songs (Bot, Hard)", played_by="Ana", date="2026-05-02", number=1)`

Shortened output:

```markdown
| # | Date | Opponent | Result | Played by |
|---|---|---|---|---|
| 1 | 2026-05-02 | Amber/Steel songs (Bot, Hard) | **WIN 20–6** (on the play) | Ana |

## Game 1: vs Amber/Steel songs (win 20–6)

Opponent's cards (×N = times seen): Angel - Experiment 624 ×3, Ursula - Vanessa ×2, ...

- **Lore by turn (you–opponent):** T3 1–0, T5 5–0, T7 11–0, T8 11–3, ...
- **Your lore came from:** Lilo & Stitch - Fun-Loving Friends 18, Stitch - Protector of Frogs 2.
- **Biggest turns (lore and banishes):**
  - T7 (you): played Lilo & Stitch - Fun-Loving Friends (3 ink); lore 5 → 11; opponent lost Ursula - Vanessa; ...
```

The table heading is included only for the first game. The section also has your mulligan, deck cards you never saw (with `deck_path`) and what the log review found, such as missed ink. For the advice that goes with it, use `analyze_game_log`.

| Argument | Meaning |
|---|---|
| `log` | The full game log, as copied from duels.ink |
| `deck_path` | Your deck file (optional) |
| `player` | `"1"`, `"2"` or a name, when the log names both players instead of "You" |
| `opponent` | Their deck and what they were: `(Bot, Hard)` or `(Real player)`. If you leave out the inks, the ones seen in the log are put in front |
| `history_path` | The file the entry is for. It's only read, to pick the next game number and match the columns of its last games table. If it doesn't exist yet, this is game 1 |
| `played_by`, `date`, `number` | Fill the other columns. The date is today's if empty; a missing number comes from `history_path`, or shows as `?` |
| `result` | `"win"` or `"loss"`, only when the log has no winner line |

If the log has no winner line, because someone conceded or the copy was cut short, the tool asks who won. It doesn't work it out from the score. If `result` contradicts the log, it says so.

If turns are missing from the log, a note says which. A score the log doesn't show is written as `?`.

## See your record

> "What's my record across these two files?"

`summarize_history(history_paths=["/Users/me/history/ink_race.md", "/Users/me/history/songs.md"])`

Shortened output:

```markdown
# Record: 3–2 (60%)
5 game(s) from 2 file(s). Records are wins–losses, with the share won.

| Opponent's inks | Games | Record | Decks |
|---|---|---|---|
| Amber/Emerald | 3 | 1–2 (33%) | go-wide 1–1; Quick Rush 0–1 |
| Amber/Steel | 2 | 2–0 (100%) | songs 2–0 |

| Turn order | Games | Record |
|---|---|---|
| On the play | 4 | 3–1 (75%) |
| On the draw | 1 | 0–1 (0%) |
```

There is also a table per deck, per kind of opponent and per player.

How a table is read:

- It needs a **Result** (or **Score**) column and at least one of **Opponent**, **Date** or **#**. Column order, bold text and extra columns don't matter.
- **Result** starts with the outcome, or has it right after the score: `WIN 20–6`, `Loss 9–20 (on the draw)`, `20–6 win`. Ties count separately. A cell that names both outcomes, or says "unfinished" or "no result", isn't counted.
- **Turn order** comes from "on the play" or "on the draw" in the result, or from a Play/Draw column.
- **Opponent** gives the inks (`Amber/Steel`), the deck name after them (or before them, as in `Rush (Amber/Ruby)`), and `Bot` with a level or `Real player`.
- **Deck** is the file's name, unless the table has a Deck column.

## Limits

- Rows that can't be read are listed with the reason and left out of the totals.
- Tables inside code blocks or quotes aren't read. The reply notes each one, with its file and line.
- "Not stated" means the row doesn't say. Nothing is filled in from the rest of the file.
- Deck names are grouped by exact wording, so "go-wide" and "Pluto go-wide" are two decks.
- One row counts as one result, including a best-of-three match.
- `×N` in the opponent's cards counts sightings. A card that was put back and drawn again counts twice.
- "Biggest turns" are the three with the most lore scored plus characters banished. That's a count, not a judgement.
