# lorcana-mcp

[![Tests](https://github.com/IcaroBichir/lorcana-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/IcaroBichir/lorcana-mcp/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/lorcana-mcp)](https://pypi.org/project/lorcana-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/lorcana-mcp)](https://pypi.org/project/lorcana-mcp/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-listed-blue)](https://registry.modelcontextprotocol.io/?q=lorcana)
[![mcp.so](https://img.shields.io/badge/mcp.so-lorcana--mcp-orange)](https://mcp.so/server/lorcana-mcp)
[![lorcana-mcp MCP server](https://glama.ai/mcp/servers/IcaroBichir/lorcana-mcp/badges/score.svg)](https://glama.ai/mcp/servers/IcaroBichir/lorcana-mcp)

MCP server that connects Claude to Disney Lorcana card data. Export your collection from TCGPlayer, hand it to Claude, and get it fully enriched with ink cost, stats, keywords, abilities, and format legality — plus a ready-to-import file for [dreamborn.ink](https://dreamborn.ink).

---

## The simple version

**What it does:** plug this into Claude and it becomes a Disney Lorcana expert that knows your actual collection — no more tab-switching between TCGPlayer, dreamborn.ink, and a wiki.

Once it's connected, you can just talk to Claude like:

- 🗂️ **"Enrich my collection at ~/Downloads/export.csv"** — turns a bare TCGPlayer export into a full card database (cost, stats, keywords, abilities) plus a file ready to import into dreamborn.ink
- 🔎 **"What's that card, big pete?"** — finds cards even if you don't remember the exact name or spelling
- 🎴 **"Show me cheap Evasive characters in Amber"** — searches the entire card pool by color, cost, keyword, rarity, whatever
- 🎵 **"Who can sing Be Our Guest for free?"** — finds the best Singer combos for a song
- 📋 **"Is this deck legal? 4x Goofy - Musketeer, 4x..."** — checks curve, colors, and tournament legality of any deck list
- 💰 **"What am I missing to finish this deck, and what would it cost?"** — compares a deck list to your collection and prices the gap with live market data
- 🏗️ **"Build me a Core Constructed Amber/Sapphire deck"** — automatically assembles a legal, curve-balanced decklist from your collection, an ideal build priced to complete, or a full market build
- ✅ **"Is my collection data still accurate?"** — audits your CSV against live card data and flags anything stale

Everything reads from public card APIs plus your own exported CSV — no account, no login, nothing to configure.

### Get it running in under a minute

**Claude Desktop — one click:** download [`lorcana-mcp.mcpb`](https://github.com/IcaroBichir/lorcana-mcp/releases/latest) and double-click it (or **Settings → Extensions → Install extension…**). No terminal, no Python install, nothing to configure.

**Everything else — one command:**

**1. Connect it** (`uvx` fetches it on demand — [install uv](https://docs.astral.sh/uv/) first, or `pip install lorcana-mcp` and drop the `uvx`):
```bash
claude mcp add lorcana -- uvx lorcana-mcp serve
```
Using Claude Desktop config, Cursor, VS Code, Windsurf, Cline, or Zed instead? Every client is covered in **[docs/INSTALL.md](docs/INSTALL.md)**.

**2. Talk to it:**
Export your collection from TCGPlayer (**My Account → My Collection → Export**), then just say:
> "Enrich my collection at /path/to/your/export.csv"

That's it — Claude does the rest. Everything below is reference detail for when you want more control.

---

## Tools

These tools are available in Claude once the server is running:

| Tool                  | What it does |
|-----------------------|---|
| `enrich_csv`          | Enriches a raw TCGPlayer export with Ink, Cost, Type, Subtypes, STR/WIL/Lore, Inkable, Keywords, and Abilities. Writes an enriched CSV and a dreamborn.ink-ready import file next to the input. `refresh_prices=True` also sets TCG Market Price to today's TCGplayer price of each exact printing. |
| `lookup_card`         | Looks up any card by name: exact name first, then a bare character name (newest version), then a labelled close match. Unknown names get suggestions. Returns full stats, ability text, format legality (including the official ban list), and card image URL. `format="coconut"` looks up a Format Coconut card instead. |
| `resolve_card`        | Fuzzy-resolves an informal, misspelled, or subtitle-less card name (e.g. "goofy musketeer", "elsa"). Returns a single confident match, a ranked top-3 to disambiguate, or nothing found. |
| `list_printings`      | Lists every printing of a card — or every card sharing a character name — side by side: each printing's set, number and rarity, plus cost, stats, per-format legality, and the cheapest printing on TCGplayer. For a single card it also lists the price of every printing and finish. Optional `fmt` adds a ✓/✗ legality column. For "which printing of X is Core-legal / cheapest?". |
| `search_cards`        | Searches the full card pool by color, type, rarity, set, cost range, keyword, ability text, or subtype — with pagination. |
| `find_song_synergies` | Finds every character that can sing a given song (or a raw cost threshold), split into Singer-keyword discount picks and plain cost-qualifiers. Optionally flags which ones you own. |
| `filter_collection`   | Filters your collection to cards legal in a given format: `core`, `infinity`, `core_zh`, `core_ja`, or `poorcana`. |
| `audit_csv`           | Compares an enriched collection against live API data and reports any stale or wrong fields. |
| `analyze_deck`        | Analyzes a raw deck list (`4x Card Name` per line) for ink curve, inkable split, color split, card types, estimated lore/turn, and Core Constructed legality (60-card min, copy limits, ≤2 ink colors, no banned cards, every card Core-legal today). Names it doesn't recognize are listed with suggestions, never swapped for a similar card. |
| `analyze_game_log`    | Reviews a game from its pasted **duels.ink game log**: turn-by-turn ink, plays and lore race, the opponent's inks and closest known list, key moments, and tips (missed or unspent ink, questing into a challenge, threats left alive too long, damage-sweeper exposure, ink choice). Pass your deck list or deck file for deck-specific tips. |
| `record_game`         | Writes up a duels.ink game from its log for a history file: a Markdown table row and a short section, ready to paste. It never writes files, and asks who won if the log doesn't say. Pass `history_path` to get the next game number and that file's columns. See [docs/features/game_history.md](docs/features/game_history.md). |
| `summarize_history`   | Adds up those history files: your record per deck, opponent's inks, turn order, bot level or real player, and who played. Lists any row or table it couldn't read. |
| `what_am_i_missing`   | Compares a deck list against your collection: what you already own, what's missing or short, and the cost to complete it at the cheapest printing on TCGplayer (via tcgcsv.com). |
| `compare_collections` | Compares two exports of your collection: new cards, more or fewer copies, swapped printings (Normal for a foil), the most valuable new copies, and which missing deck cards and watchlist cards you now have. Read-only. See [docs/features/compare_collections.md](docs/features/compare_collections.md). |
| `build_deck`          | Automatically assembles a legal, curve-balanced ~60-card decklist for an ink pair/format, in one of 3 modes: `collection` (only cards you own), `ideal` (best deck regardless of ownership, priced to complete if you pass a collection CSV), or `market` (best deck, fully priced, ignoring ownership). Also builds for `format="coconut"` — Ravensburger's multiplayer singleton beta (up to 3 ink colors including the Coconut's own — both, for a dual-ink Coconut — and 1 copy of everything except your chosen Coconut's associated character, and any other card its text names, at up to 4). Pass `theme` (a classification like `"princess"`/`"detective"`, or a character name) to build a tribal deck — inks are auto-picked if you omit them — and `include_preview=True` to use cards from an announced set before it's legal. A heuristic curve/keyword-value builder, not a synergy/combo detector. |
| `build_sealed_deck`   | Builds the best 40-card **Sealed / prerelease** deck from an opened card pool (6 packs, ~72 cards). Takes one card per line — names (informal/misspelled is fine) or the collector numbers printed on the cards (`123`, `123/204`), so a photo of the pool can be transcribed by your MCP client and passed straight in. Sealed rules: 40-card minimum, no ink limit, no copy limit. Ranks every ink pair by pool depth, builds around the deepest one, splashes extra inks only when needed to reach 40, and lists the best sideboard cards plus any ambiguous/unrecognized lines (never guessed). |
| `get_meta`            | Returns a hand-maintained Core Constructed metagame snapshot: every two-ink pair's tier, rough meta share, and playstyle, plus recent tournament results — optionally filtered to one pair (`ink_colors="Emerald,Steel"`). With `event=` ("nac", "asia", "kobe", …) returns that tournament's full standings and decklists instead. Not a live fetch — there's no free structured feed for this the way there is for card data — so it's a versioned snapshot bundled at release time, and says so explicitly in its own output. |
| `rank_meta_decks`     | Ranks the bundled tournament decks by how close your collection is to building each one, with the cost to finish. Counts cards you can borrow, leaves the decks you want to keep whole, and lists what to buy for the closest deck. It ranks how buildable a deck is, not how good. [Details](docs/features/meta_ranking.md) |
| `draw_odds`           | Exact odds of drawing a card (or any of several, e.g. every possible Shift base) by your turn N: opening hand, official mulligan rule, going first or second, with a table for 1 to 4 copies. `max_cost` answers "do I have a turn-2 play?" or counts only cheap Shift bases. See [docs/features/draw_odds.md](docs/features/draw_odds.md). |

---

## Listed on

| Directory | Link |
|---|---|
| MCP Registry (official) | [registry.modelcontextprotocol.io](https://registry.modelcontextprotocol.io/?q=lorcana) |
| mcp.so | [mcp.so/server/lorcana-mcp](https://mcp.so/server/lorcana-mcp) |
| PyPI | [pypi.org/project/lorcana-mcp](https://pypi.org/project/lorcana-mcp/) |

---

## Install

You don't have to install anything if you use `uvx` (below) or the Claude Desktop bundle. To install the package explicitly:

```bash
pip install lorcana-mcp
# or:  uv tool install lorcana-mcp
```

From source:

```bash
git clone https://github.com/IcaroBichir/lorcana-mcp
cd lorcana-mcp
pip install .
```

**Claude Desktop bundle:** [`lorcana-mcp.mcpb`](https://github.com/IcaroBichir/lorcana-mcp/releases/latest) on the releases page — a one-click install that bundles its own runtime. Built from [`packaging/mcpb/`](packaging/mcpb/).

---

## Add to your client

`lorcana-mcp` is a **local stdio server** — it runs on your machine, no hosting or API key. **[docs/INSTALL.md](docs/INSTALL.md) is the full guide**, with copy-paste config for every client. The short version:

| Client | Supported | How |
|---|---|---|
| Claude Desktop | ✅ | One-click [`.mcpb` bundle](https://github.com/IcaroBichir/lorcana-mcp/releases/latest), or config below |
| Claude Code | ✅ | `claude mcp add lorcana -- uvx lorcana-mcp serve` |
| Cursor · VS Code · Windsurf · Cline · Zed | ✅ | stdio config — see [docs/INSTALL.md](docs/INSTALL.md) |
| Any other stdio MCP client | ✅ | Command: `uvx lorcana-mcp serve` (or `lorcana-mcp serve` if pip-installed) |
| Claude.ai (web) · ChatGPT | ❌ | Those need a hosted remote server; this one is local-only — see [docs/INSTALL.md](docs/INSTALL.md#what-this-server-cant-do) |

### Claude Code (CLI)

```bash
claude mcp add lorcana -- uvx lorcana-mcp serve
```

### Claude Desktop (manual config)

Easiest is the [one-click bundle](https://github.com/IcaroBichir/lorcana-mcp/releases/latest). To wire it up by hand instead, edit `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`, or **Settings → Developer → Edit Config**):

```json
{
  "mcpServers": {
    "lorcana": {
      "command": "uvx",
      "args": ["lorcana-mcp", "serve"]
    }
  }
}
```

Use `"command": "lorcana-mcp", "args": ["serve"]` if you installed with `pip` rather than `uv`. Fully quit and reopen Claude Desktop after saving.

---

## Usage

Once the server is connected, just talk to Claude naturally. No slash commands needed.

### Enrich a collection

Export your collection from TCGPlayer → **My Collection → Export CSV**, then:

> "Enrich my collection at /Users/me/Downloads/Lorcana_063026.csv"

Claude will fetch card data from the APIs and write two files next to your input:
- `enriched_Lorcana_063026.csv` — your collection with 10 new columns
- `dreamborn_Lorcana_063026.csv` — ready to import at dreamborn.ink

On re-runs, pass the previous enriched file as a cache to skip already-seen cards:

> "Enrich /Users/me/Downloads/Lorcana_new.csv using /Users/me/lorcana/enriched_Lorcana_old.csv as cache"

Rows already filled in the old file are copied as they are, so leave the cache out when you want corrected card data after an update.

To refresh prices on demand without re-exporting from TCGPlayer:

> "Re-enrich my collection at /Users/me/lorcana/enriched_Lorcana_063026.csv and refresh prices"

`refresh_prices=True` sets each row's TCG Market Price to today's TCGplayer market price of that exact printing: its own Product ID, card number and finish (Normal, Holofoil, Cold Foil). A row whose finish has no price keeps its old one, and the summary says how many did.

### Look up a card

> "Look up Mirage - Super Recruiter"

> "What are the stats on Alma Madrigal - Heart of the Family?"

> "Is Will o' the Wisp legal in Core?"

Returns: ink color, cost, type, subtypes, STR/WIL/Lore, inkable status, keywords, full ability text, format legality, and a card image URL.

### Resolve an informal or misspelled card name

> "Find the card 'goofy musketeer'"

> "What's that card 'big pete'?"

> "Look up 'elsa' — not sure which version"

Tokenizes the query and scores it against every card's name and subtitle, tolerating missing dashes, missing subtitles, word order, and minor typos. Returns full detail for a single confident match, a ranked top-3 with confidence scores when several cards are plausible (e.g. a bare name matching every printing of that character), or nothing if the query doesn't resemble any card.

### Search the full card pool

> "Show me all Evasive characters in Amethyst that cost 3 or less"

> "Find Toy characters"

> "Search for Rare Steel cards from Wilds Unknown"

Filters: ink color(s), card type (`Character` / `Action` / `Item` / `Location` / `Song`), rarity, set name, cost range, keyword, ability text substring, and subtype — all combinable, plus pagination (`offset` + `limit`). Results are grouped by ink color and sorted by cost.

### Find who can sing a song

> "Which characters can sing Be Our Guest?"

> "Show me Amber characters that can sing a cost-7 song"

> "Who can sing Friends on the Other Side, and which ones do I own?" (pass your enriched collection CSV)

A character can sing a song if its printed cost meets the song's cost outright, or it has a matching `Singer X` keyword — Singer lets a cheap character punch above its actual cost for singing purposes only. Results split into Singer-keyword "discount" picks (highest Singer value, then cheapest actual cost) and plain cost-qualifiers (cheapest first). Pass `collection_csv` to flag ownership.

### Filter your collection by format

> "Which of my cards are legal in Core Constructed?"

> "Show me my Infinity-legal cards grouped by ink color"

> "What Poorcana-legal cards do I have in Amber?"

Valid formats: `core`, `infinity`, `core_zh`, `core_ja`, `poorcana`

Poorcana filtering uses the Rarity column in your enriched CSV (Common + Uncommon only) — no API call needed.

Core/Infinity/regional legality comes from [duels.ink](https://duels.ink), which tracks the current rotation for each region.

### Audit an existing enriched file

> "Audit my collection at /Users/me/lorcana/enriched_collection.csv"

Useful after a new set releases or if a card's data looks wrong. Compares every non-promo card against live API data and reports field-by-field discrepancies.

### Analyze a deck list

> "Analyze this deck: 4x Goofy - Musketeer, 4x Elsa - Spirit of Winter, ..." (paste a full list, one card per line)

Accepts `4x Card Name`, `4 Card Name`, `4× Card Name`, `Card Name x4` or `Card Name (4)`; quantity defaults to 1 if omitted. Set tags (`[WHI] 133`, `(WHI) 133`), `#` or `//` comments and section headers such as `Characters (24)` are ignored. Cards under a `Sideboard` or `Maybeboard` header are left out, and the reply says how many.

Returns: ink curve (1-2/3-4/5-6/7+ cost brackets), inkable vs. uninkable count, color split, card type split, an estimated lore-per-turn (sum of Character lore values), a Core Constructed legality check (60-card minimum, copy limits, at most 2 ink colors, ban list, and whether every card is Core-legal today, naming the ones that aren't), and any card names that weren't recognized, with suggestions. Unrecognized cards aren't counted, and until they're fixed a check shows `?` instead of `✓`.

### Review a duels.ink game

> "Here's my duels.ink game log, what did I do wrong?" (paste the whole log)

> "Review this game. I was on my Toy Tribal deck: decks/toy_tribal.md"

In duels.ink, open the in-game log panel after the match and copy everything. Paste it as is. It works with one event per line and with the run-together single line some copies produce. "You" in the log is you. If the log names both players instead, say which one you were (`player="1"`, `"2"` or the name).

The review replays the game: lore, ink and both boards, your hand (from your own draws), and every banish with its cause. "Free undo" steps are rolled back first. You get a per-turn table (ink inked, cards played with ink paid vs. available, songs, quests, lore), the opponent's inks and the cards they showed, the closest known tournament list in their inks, the key moments, and a numbered list of tips. Pass `deck_list` or `deck_path` to also check the game against your deck (low-count payoffs you inked, 3–4-ofs that never showed up, cards that aren't in the list). The opponent's hand is hidden and duels.ink doesn't itemise activated-ability or ink-drop payments, so treat the tips as things to check, not verdicts.

### Check what a deck list is missing

> "What am I missing to build this deck?" (paste the deck list and point me at your collection CSV)

> "How much would it cost to finish this Amber/Steel list?"

Same deck list format as `analyze_deck`. Card names are matched ignoring accents, punctuation and case, so TCGPlayer spellings count as owned. Cross-references against your enriched collection CSV, then splits results into cards you already have enough of and cards you're missing or short on. Cards you're short on are priced at their cheapest printing on TCGplayer today, and each line names that printing (set, number, finish), since gameplay is identical across printings. Prices come from [tcgcsv.com](https://tcgcsv.com), a daily mirror, and are cached for 24h, so the first call of the day takes a few seconds longer. If a set can't be downloaded, its last prices are used and dated. A card without any TCGplayer price uses the price saved in your CSV, marked as such, but never that of an Enchanted, Epic, Iconic or promo copy.

---

## Enriched columns

The enricher adds these 10 columns to the raw TCGPlayer export:

| Column | Description |
|---|---|
| Ink | Ink color(s) — dual-ink cards show both, e.g. `Amber, Steel` |
| Ink Cost | Numeric cost to play (1–12) |
| Card Type | Character / Action / Action - Song / Item / Location |
| Subtypes | e.g. `Storyborn, Hero, Toy` |
| Strength | ⚔ stat — blank for Actions, Items |
| Willpower | 🛡 stat — blank for Actions, Items |
| Lore Points | ◆ gained per quest — blank for Actions, Items |
| Inkable | Yes / No |
| Keywords | Comma-separated: `Evasive`, `Shift 3`, `Singer 5`, `Resist +1`, etc. |
| Abilities | Full card text, pipe-separated lines |

---

## Data sources

| Source | Sets | Used for |
|---|---|---|
| [LorcanaJSON](https://lorcanajson.org) | All sets (1–14+) | Card data for every set |
| [lorcana-api.com](https://lorcana-api.com) | Sets 1–11 | Fallback for a card LorcanaJSON lacks |
| [duels.ink](https://duels.ink) | All sets | Format legality, card images |
| [tcgcsv.com](https://tcgcsv.com) | All sets | TCGplayer products and market prices (daily mirror) |

Card data is fetched live and cached locally for 24 hours at `~/.cache/lorcana-mcp/`. If LorcanaJSON is unreachable, the server falls back to a **bundled card snapshot** (`lorcana_mcp/data/allcards_fallback.json.gz`, refreshed each release). Your last download is used instead if it is newer than that snapshot, and the live data is tried again every few minutes. Manage the cache with the CLI:

```bash
lorcana-mcp cache stats   # show entry count, expiry status, and file size
lorcana-mcp cache clear   # delete all cached responses (fresh fetch on next use)
```

---

## Supported sets

| Set | Name |
|---|---|
| 1 | The First Chapter |
| 2 | Rise of the Floodborn |
| 3 | Into the Inklands |
| 4 | Ursula's Return |
| 5 | Shimmering Skies |
| 6 | Azurite Sea |
| 7 | Archazia's Island |
| 8 | Reign of Jafar |
| 9 | Fabled |
| 10 | Whispers in the Well |
| 11 | Winterspell |
| 12 | Wilds Unknown |
| 13 | Attack of the Vine! |
| 14 | Hyperia City |

New sets are picked up automatically via LorcanaJSON as long as the set name is added to the internal mapping. Open an issue if a new set isn't resolving.

---

## TCGPlayer export format

Go to [TCGPlayer](https://www.tcgplayer.com) → **My Account → My Collection → Export**. The raw file has columns like Product Name, Set Name, Number, Rarity, Condition, Printing, and `Add to Quantity` (this is the real owned-quantity column — `Total Quantity` is always blank in exports).

> **Promo cards:** resolved automatically where possible. dreamborn.ink's bulk import represents a promo as `(Set Number, Card Number)` where `Set Number` is the LJ set the promo drop is tied to and `Card Number` is the full `"N/Series"` string (e.g. `"57/P3"`) — verified against a real dreamborn export, not just its card-browser display (an earlier attempt based on the display alone silently corrupted imports; see CHANGELOG.md's 0.2.2/0.2.3 entries). Any promo not yet in that map still needs manual entry via dreamborn.ink's card search after importing the rest.

---

## CLI reference

```
lorcana-mcp --version
lorcana-mcp serve          Start the MCP server (stdio)
lorcana-mcp cache stats    Show cache info
lorcana-mcp cache clear    Clear cached API responses
```

---

## Staying up to date

The card **data** is always live (fetched from public APIs, cached 24h) — but the
bundled metagame snapshot (`get_meta`) and any tool/behaviour changes only move
when you update the package:

```bash
pip install -U lorcana-mcp        # or: uv tool upgrade lorcana-mcp
```

Claude Desktop `.mcpb` users: re-download [`lorcana-mcp.mcpb`](https://github.com/IcaroBichir/lorcana-mcp/releases/latest) and reinstall — the bundle pins an exact version and does not auto-update. **Restart your MCP client after updating** so it reconnects to the new server.

**Get told when there's a new release:**

- The server checks PyPI about once a day (fail-silent, cached, one request) and, if it's behind, prints a one-line notice to stderr on startup — visible in Claude Code's MCP logs / Claude Desktop's log files — and appends a note to `get_meta`'s output. Opt out with `LORCANA_MCP_NO_UPDATE_CHECK=1` in the server's `env`.
- Or watch the repo: **Watch → Custom → Releases**, or subscribe to the Atom feed `https://github.com/IcaroBichir/lorcana-mcp/releases.atom`.

---

## Development

```bash
git clone https://github.com/IcaroBichir/lorcana-mcp
cd lorcana-mcp
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The tests need no network calls. CI runs the full suite on Python 3.11, 3.12, and 3.13 on every pull request and on push to `main` (see [`.github/workflows/tests.yml`](.github/workflows/tests.yml)).

---

## License

MIT — see [LICENSE](LICENSE).

---

## 🤖 CLAUDE READ THIS

If you're an AI agent (Claude or otherwise) with this MCP server connected, read this section before making tool calls. It's the fast path to using this correctly.

### Which tool to call

| The user wants... | Call... | Not... |
|---|---|---|
| Their raw TCGPlayer export turned into a real database | `enrich_csv` | — |
| To bring stale prices up to date without re-exporting | `enrich_csv` with `refresh_prices=True` | manually curling TCGPlayer |
| Stats on a card whose exact name they gave you | `lookup_card` | — |
| A card by an informal, partial, or misspelled name (e.g. "goofy musketeer", "big pete", "elsa") | `resolve_card` | `lookup_card` — for a bare character name it shows only the newest version, and for a vague name it returns suggestions instead of a card |
| Which printing of a card is legal in a format / cheapest to buy / whether it got an Enchanted | `list_printings` (pass `fmt` for a legality column) | `lookup_card` — it shows only the newest printing |
| To browse/filter the whole card pool (by color, type, rarity, set, cost, keyword, ability text, subtype) | `search_cards` | — |
| Singer combos / "who can sing this song for free" | `find_song_synergies` | — |
| Format legality of their collection (Core, Infinity, Poorcana, etc.) | `filter_collection` | — |
| To sanity-check an enriched CSV against live data | `audit_csv` | — |
| A decklist rated for curve, color balance, and legality | `analyze_deck` | — |
| "What do I need to buy to finish this deck, and how much?" | `what_am_i_missing` | — |
| "Which tournament deck can I build, and what would it cost?" | `rank_meta_decks` — ask which decks to keep whole, then pass their files in `keep_deck_paths` | calling `what_am_i_missing` on one list after another |
| "Build me a [princess / detective / Stitch] deck" | `build_deck(theme=...)` — omit `ink_colors` to auto-pick the best pair, or pass the user's inks | filtering `search_cards` by subtype and assembling by hand |
| "Build me a deck for [ink pair]" | `build_deck` — ask which of the 3 modes (`collection`/`ideal`/`market`) first if the user hasn't said | manually assembling a decklist from `search_cards` results |
| "Review my game" / a pasted duels.ink game log | `analyze_game_log` — if you don't know which deck they were on, ask, then pass `deck_list` or `deck_path` | reading the log by hand |
| "Log this game" / "add it to my history" | `record_game` — if it asks which player they were or who won, ask the user; then paste the entry into their file if they want it saved | writing the entry from memory |
| "What's my record with this deck?" / "How do I do on the draw?" | `summarize_history` with their history files | counting table rows by hand |
| A Format Coconut card's real ability ("what does the Robin Hood Coconut do?") | `lookup_card(name, format="coconut")` | plain `lookup_card` — some Coconut names collide with unrelated printed cards |
| "Here's my prerelease / sealed pool" (a list or a photo of opened cards) | `build_sealed_deck` — for a photo, read each card's collector number (or name) into one line per card, then confirm any ambiguous/unrecognized lines with the user | `build_deck` (Constructed rules: 60 cards, 4-copy limit, 2 inks) |

### Hard rules

1. **Always pass absolute paths** for `csv_path` / `input_path` / `collection_csv`. Relative paths resolve against the server process's cwd, not the user's — this fails silently or points at the wrong file. If you don't have an absolute path, ask the user or find the file first.
2. **Default to `resolve_card` over `lookup_card`** unless the user gave you a name you're confident is exact and correctly spelled. When in doubt, `resolve_card` lists the possible cards and costs nothing extra.
3. **Never hand-roll price lookups.** `list_printings`, `what_am_i_missing`, and `build_deck` already look up TCGplayer prices (via tcgcsv.com, cached 24h) and find the cheapest printing. Don't `curl` TCGPlayer or scrape prices yourself.
4. **Gameplay is identical across printings** (base, Enchanted, Epic, promo — same name, cost, stats, abilities). Prices are not: each belongs to one set, number and finish. Every price-aware tool already picks the cheapest printing and names it; don't second-guess a suspiciously low result, and don't treat rarity as a gameplay signal. Use `list_printings` when the user needs the per-printing breakdown (which one is legal in a format, which is cheapest, whether it got an Enchanted).
5. **If a user says data looks wrong or stale**, suggest `lorcana-mcp cache clear` before assuming a tool is broken — card and price data is cached 24h.
6. **Ambiguous tool output is a feature, not an error.** `resolve_card` and `find_song_synergies` can return a ranked "did you mean" list instead of a single answer — present it to the user rather than guessing which one they meant.
7. **`build_deck` is a curve/keyword-value heuristic, not a synergy engine.** It doesn't detect multi-card combos (Merlin/Mim bounce, Steelsong, etc.) — don't present its output as a finished, tournament-tuned decklist. Treat it as a strong starting point to review and adjust, not a final answer.

### Known gotchas (found the hard way — see CHANGELOG.md)

- **`Product ID` (CSV column 1) ≠ `TCGplayer Id` (column 2).** Only `Product ID` matches external pricing APIs (LorcanaJSON's `externalLinks.tcgPlayerId`, tcgcsv.com's `productId`). Column 2 is an unrelated secondary ID — if you're ever writing custom code against this data, matching on it silently returns zero results.
- **Promo cards resolve via `PROMO_DREAMBORN_ROW`/`PROMO_DREAMBORN_ROW_BY_NUMBER`** (`api.py`) — verified against a real dreamborn.ink export, not its card-browser display (an earlier browser-based guess silently corrupted a real import; CHANGELOG.md 0.2.2). A promo's dreamborn `Card Number` is the full `"N/Series"` string, not split into a separate series field — don't re-split it if extending this map. Anything not yet in the map still needs manual entry via dreamborn.ink's search after importing.
- **Duplicate-looking rows in search results are printings, not bugs** — `search_cards` and `find_song_synergies` already deduplicate alt-art/Enchanted reprints by name internally, so don't be surprised the count is lower than you'd expect from a raw card list.

### If you're modifying this codebase

- Run `pytest` before and after any change — the tests are all network-free (external calls are mocked; `tests/conftest.py` also disables the PyPI update check).
- Code layout: pure/testable logic lives in `api.py` (card data + fuzzy matching), `pricing.py` (TCGplayer price of every exact printing), `cache.py` (disk + in-memory download cache), `deck.py` (deck list parsing/analysis), `deckbuilder.py` (Constructed deck synthesis), `sealed.py` (Sealed pool resolution + 40-card builds), `enricher.py` (CSV pipeline), `collection.py` (reading collection files, owned counts), `names.py` (card-name matching keys), `gamelog.py` (duels.ink log parser + review), `meta.py` + `tournaments.py` (bundled metagame/tournament snapshot), and `update_check.py` (PyPI version check). `server.py` only wraps those as MCP tools and formats output — keep it that way rather than putting logic directly in tool functions. The newer tools (`meta_ranking.py`, `collection_diff.py`, `draw_odds.py`, `game_history.py`) each register themselves from their own module; see `docs/features/README.md`. `lorcana_mcp/data/allcards_fallback.json.gz` is the offline card-data fallback (refresh with `scripts/update_fallback_snapshot.py`).
- A release bumps the version in **four files** (`pyproject.toml`, `server.json`, `packaging/mcpb/pyproject.toml` — both its `version` and the `lorcana-mcp==` pin — and `packaging/mcpb/manifest.json`), adds a `CHANGELOG.md` entry, and updates this README + `docs/INSTALL.md` if tool behavior changed. Check `git log` for the `chore: release X.Y.Z` pattern.
- Publishing is a separate, explicit step (`python -m build`, `twine upload`, `mcp-publisher publish`) — never assume a version bump in `pyproject.toml` means it's live on PyPI or the registry. Check before telling a user a feature is "available."

<!-- mcp-name: io.github.IcaroBichir/lorcana -->
