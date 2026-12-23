# Features

Newer tools live in their own module under `lorcana_mcp/`, with one page here and one test file. That keeps each one easy to read, test, change or remove without touching the others.

## Adding a feature

1. Write `lorcana_mcp/<feature>.py`:
   - plain functions that return data, with no printing and no file writes;
   - a `format_...` function that turns the data into the reply;
   - `register(mcp)`, which adds the tool. Its docstring is what the AI assistant reads to decide when to use the tool.
2. Add the module to `FEATURES` in `lorcana_mcp/server.py`.
3. Add `tests/test_<feature>.py`. Tests never use the network.
4. Add `docs/features/<feature>.md`, a row in the README tool table, and an entry in `packaging/mcpb/manifest.json`.

A feature never imports `server.py` or another feature. Shared code is in:

| Module | What it has |
|---|---|
| `names.py` | Comparing card names regardless of accents and punctuation |
| `api.py` | Card data, card matching, format legality |
| `deck.py` | Reading deck lists and deck files |
| `collection.py` | Owned counts from a collection file, and the cost of missing cards |
| `pricing.py` | TCGplayer prices per exact printing |
| `gamelog.py` | Reading a duels.ink game log |
