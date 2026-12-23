"""Tests for game_history.py: writing a game up and adding histories up."""
from __future__ import annotations

import asyncio
import datetime as dt
import gzip
import json
from pathlib import Path

import pytest

import lorcana_mcp
from lorcana_mcp import game_history as gh
from lorcana_mcp.gamelog import analyze_game_log

FIX = Path(__file__).parent / "fixtures"
WIN_LINE = "Player 1 won with 20 [LORE]!"


@pytest.fixture(scope="module")
def all_cards():
    path = Path(lorcana_mcp.__file__).parent / "data" / "allcards_fallback.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return {c["fullName"]: c for c in json.load(f)["cards"]}


@pytest.fixture(scope="module")
def log():
    text = (FIX / "duels_log_open_hands_players.txt").read_text(encoding="utf-8")
    assert WIN_LINE in text
    return text


@pytest.fixture
def record(all_cards):
    def build(text, player="1", deck="", **kwargs):
        return gh.build_record(analyze_game_log(text, deck, card_index=all_cards, player=player), **kwargs)
    return build


FULL = dict(opponent="Amber/Steel songs (Bot, Strong)", played_by="Ana", date="2026-05-02", number=3)


# ── record_game ────────────────────────────────────────────────────────────────

def test_row_and_heading(log, record):
    r = record(log, **FULL)
    assert r["row"] == ("| 3 | 2026-05-02 | Amber/Steel songs (Bot, Strong) | "
                        "**WIN 20–6** (on the play) | Ana |")
    assert r["section"].startswith("## Game 3: vs Amber/Steel songs (win 20–6)\n")
    assert r["notes"] == []


def test_other_side_of_the_same_game(log, record):
    r = record(log, player="2", **FULL)
    assert "**Loss 6–20** (on the draw)" in r["row"]


def test_section_states_the_logs_facts(log, record):
    section = record(log, **FULL)["section"]
    assert "T3 1–0, T5 5–0, T7 11–0, T8 11–3, T9 14–3, T11 17–3, T12 17–6, T13 20–6." in section
    assert "**Your lore came from:** Lilo & Stitch - Fun-Loving Friends 18, Stitch - Protector of Frogs 2." in section
    assert "**Their lore came from:** Lilo & Stitch - Fun-Loving Friends 6." in section
    assert ("T7 (you): played Lilo & Stitch - Fun-Loving Friends (3 ink); lore 5 → 11; "
            "opponent lost Ursula - Vanessa; you lost Berlioz - Tiny Rascal.") in section
    assert "Angel - Experiment 624 ×3" in section
    assert "Quested into a challenge 2×" in section


def test_biggest_turns_are_in_game_order(log, record):
    section = record(log, **FULL)["section"]
    turns = [int(l.split()[1][1:]) for l in section.splitlines() if l.startswith("  - T")]
    assert len(turns) == 3 and turns == sorted(turns)


def test_deck_list_adds_unseen_cards(log, record):
    deck = "4x Strength of a Raging Fire\n4x Stitch - Protector of Frogs"
    assert "never saw this game: Strength of a Raging Fire" in record(log, deck=deck, **FULL)["section"]


def test_missing_winner_is_asked_for_even_at_twenty_lore(log, record):
    r = record(log.replace(WIN_LINE, ""), **FULL)
    assert set(r) == {"error"}
    assert "stops at 20–6" in r["error"] and 'result="win"' in r["error"]


def test_given_result_is_used_and_marked(log, record):
    cut = log[:log.index("--- Turn 9 ---")]
    r = record(cut, result="Loss", **FULL)
    assert "**Loss 11–3** (on the play, no winner line in the log)" in r["row"]
    assert any("what you said" in n for n in r["notes"])


def test_result_that_contradicts_the_log(log, record):
    assert "says this was a win (20–6)" in record(log, result="loss", **FULL)["error"]
    assert "**WIN 20–6**" in record(log, result="won", **FULL)["row"]


def test_unknown_result_word(log, record):
    assert "isn't a result" in record(log, result="maybe", **FULL)["error"]


def test_log_that_starts_late_doesnt_claim_turn_order(log, record):
    r = record(log[log.index("--- Turn 4 ---"):], **FULL)
    assert "on the play" not in r["row"] and "on the draw" not in r["row"]
    assert any("turns 1–3 are missing" in n for n in r["notes"])


def test_defaults_are_pointed_out(log, record):
    r = record(log)
    today = dt.date.today().isoformat()
    assert r["row"] == f"| ? | {today} | Amber/Steel | **WIN 20–6** (on the play) | — |"
    assert len(r["notes"]) == 4


@pytest.mark.parametrize("given, shown", [
    ("Hard bot", "Amber/Steel Hard bot"),
    ("(Bot, Hard)", "Amber/Steel (Bot, Hard)"),
    ("steel + amber songs", "steel + amber songs"),
])
def test_inks_added_when_the_description_has_none(log, record, given, shown):
    assert f"| {shown} |" in record(log, opponent=given)["row"]


def test_text_cannot_break_the_table(log, record):
    r = record(log, **{**FULL, "opponent": "Amber/Steel a|b\nc (Bot, Hard)", "played_by": "Ana | Bo"})
    assert "\n" not in r["row"]
    games = gh.read_history(f"{gh.TABLE_HEADER}\n{r['row']}", "x")["games"]
    assert [(g.archetype, g.played_by) for g in games] == [("a|b c", "Ana | Bo")]


def test_heading_only_for_the_first_game(log, record):
    assert gh.TABLE_HEADER in gh.format_record(record(log, **{**FULL, "number": 1}))
    assert gh.TABLE_HEADER not in gh.format_record(record(log, **FULL))


def test_written_row_reads_back(log, record):
    r = record(log, **FULL)
    found = gh.read_history(f"{gh.TABLE_HEADER}\n{r['row']}\n\n{r['section']}\n", "songs")
    assert found["unread"] == [] and found["skipped"] == []
    g, = found["games"]
    assert (g.result, g.inks, g.archetype, g.order, g.opponent_kind, g.played_by) == (
        "win", "Amber/Steel", "songs", "On the play", "Bot, Strong", "Ana")


def test_tool_asks_which_player_and_reports_bad_deck_files(log, all_cards, monkeypatch, tmp_path):
    monkeypatch.setattr("lorcana_mcp.api.fetch_lorcana_json", lambda: list(all_cards.values()))
    assert "Which one were you?" in gh.record_game(log)
    assert "**WIN 20–6**" in gh.record_game(log, player="1")
    assert "doesn't look like a duels.ink game log" in gh.record_game("hello")
    assert "Couldn't read deck_path" in gh.record_game(log, str(tmp_path / "none.md"), "1")
    (tmp_path / "empty.md").write_text("no list here")
    assert "No deck list" in gh.record_game(log, str(tmp_path / "empty.md"), "1")


@pytest.mark.parametrize("given, archetype", [
    ("songs/burn (Bot, Hard)", "songs/burn"), ("go-wide", "go-wide"), ("Mirror", "Mirror"), ("Hard bot", "")])
def test_description_without_inks_reads_back(log, record, given, archetype):
    r = record(log, opponent=given)
    g, = gh.read_history(f"{gh.TABLE_HEADER}\n{r['row']}", "x")["games"]
    assert (g.inks, g.archetype) == ("Amber/Steel", archetype)


def without_turns(log, first, last):
    return log[:log.index(f"--- Turn {first} ---")] + log[log.index(f"--- Turn {last + 1} ---"):]


@pytest.mark.parametrize("last_missing, lore, turn_line", [
    (5, "T7 11–0, T8 11–3", "lore 5 → 11"),
    (7, "T8 11–3, T9 14–3", "T9 (you): played Mike Wazowski - Heroic Climber (2 ink); lore 11 → 14"),
    (8, "T9 14–3, T11 17–3", "T9 (you): played Mike Wazowski - Heroic Climber (2 ink); lore 11 → 14"),
])
def test_late_start_uses_the_scores_in_the_log(log, record, last_missing, lore, turn_line):
    r = record(without_turns(log, 1, last_missing), **FULL)
    assert f"(you–opponent):** {lore}" in r["section"]
    assert turn_line in r["section"]
    assert "lore 0 → 1" not in r["section"]
    assert "lore came from (logged turns only):**" in r["section"] and "other effects" not in r["section"]
    assert any(f"turns 1–{last_missing} are missing" in n for n in r["notes"])


def test_gap_in_the_middle(log, record):
    r = record(without_turns(log, 5, 8), **FULL)
    assert "T3 1–0, T9 14–3, T11 17–3" in r["section"]
    assert "lore 11 → 14" in r["section"] and "lore 1 → 14" not in r["section"]
    assert "other effects" not in r["section"]
    assert any("turns 5–8 are missing" in n for n in r["notes"])
    assert "(on the play)" in r["row"]


def test_unknown_score_is_not_zero(log, record):
    """From turn 13 on, nothing shows the opponent's 6 lore."""
    r = record(without_turns(log, 1, 12), **FULL)
    assert "**WIN 20–?**" in r["row"]
    assert any("score marked ?" in n for n in r["notes"])
    g, = gh.read_history(f"{gh.TABLE_HEADER}\n{r['row']}", "x")["games"]
    assert g.result == "win"


def test_lore_from_other_effects(record):
    text = "\n".join([
        "--- Turn 1 ---", "Your turn begins", "You quested with Pluto (+1 [LORE], 0 -> 1)",
        "Some Place's EFFECT grants You 2 lore (1 -> 3)", "You won with 20 [LORE]!"])
    section = record(text, **FULL)["section"]
    assert "**Your lore came from:** Pluto 1, other effects 19." in section
    assert "T1 3–0" in section


def test_banishes_count_toward_biggest_turns():
    from lorcana_mcp.gamelog import YOU, TurnRec
    turns = [TurnRec(n, YOU, lore_moves=[(YOU, n - 1, n)]) for n in range(1, 5)]
    turns[3].banished_theirs = [("Pluto", "Genie"), ("Pluto", "Genie")]
    lines = gh._key_turns(turns, gh._track_lore(turns))
    assert lines[-1] == "T4 (you): lore 3 → 4; opponent lost Pluto ×2"
    assert len(lines) == 3


def test_mulligan_line(log, record):
    assert ("- **Mulligan:** 1 card(s): Mickey Mouse - Expedition Leader → Toulouse - Rough and Tumble."
            in record(log, **FULL)["section"])


def test_reader_warnings_become_notes(log, record):
    r = record(log.replace("Player 1's turn begins", "", 2), **FULL)
    assert any("doesn't say whose turn it was" in n and "Check the entry" in n for n in r["notes"])


def test_tips_are_facts_without_advice_or_repeats(log, record):
    section = record(log, **FULL)["section"]
    assert "**Missed ink drops 1×.** T9 (stuck on 4, could ink Lilo & Stitch - Fun-Loving Friends).\n" in section + "\n"
    assert "Questing exerts" not in section and "Ink a duplicate" not in section
    assert "was never removed" not in section
    assert "before you removed it (turn 8)" in record(log, player="2", **FULL)["section"]


# history_path

@pytest.fixture
def tool(log, all_cards, monkeypatch):
    monkeypatch.setattr("lorcana_mcp.api.fetch_lorcana_json", lambda: list(all_cards.values()))
    args = {k: v for k, v in FULL.items() if k != "number"}
    return lambda path, **kw: gh.record_game(log, player="1", history_path=str(path), **{**args, **kw})


def test_history_path_sets_number_and_columns(tool, tmp_path):
    path = tmp_path / "h.md"
    path.write_text(table("| W | 20–1 | Amber/Ruby | 7 | play | songs | Bot, Hard | x |",
                          "| ? | 20–1 | Amber/Ruby | 9 | play | songs | Bot, Hard | x |",
                          head="| Result | Score | Opponent | # | Play/Draw | Deck | Type | Notes |"))
    before = path.read_bytes()
    out = tool(path)
    row = ("| **WIN 20–6** (on the play) | 20–6 | Amber/Steel songs (Bot, Strong) | 10 | play | — | "
           "Bot, Strong | — |")
    assert f"```markdown\n{row}\n```" in out
    assert "## Game 10:" in out and "Left empty: Notes." in out
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
    path.write_text(path.read_text() + "\n" + row)
    assert gh.load_histories([str(path)])["games"][-1].deck == "h"
    assert "already has a game 7" in tool(path, number=7)


def test_history_path_for_a_new_file(tool, tmp_path):
    out = tool(tmp_path / "new.md")
    assert gh.TABLE_HEADER in out and "| 1 | 2026-05-02 |" in out and "doesn't exist" in out
    (tmp_path / "text.md").write_text("# Songs")
    assert "no games table yet" in tool(tmp_path / "text.md")
    (tmp_path / "one.md").write_text(gh.TABLE_HEADER)
    assert gh.TABLE_HEADER not in tool(tmp_path / "one.md")
    assert "Couldn't read history_path" in tool(tmp_path)


# ── reading tables ─────────────────────────────────────────────────────────────

def table(*rows, head="| # | Date | Opponent | Result | Played by |"):
    return "\n".join([head, "|" + "---|" * (head.count("|") - 1), *rows])


def one(opponent="Amber/Steel", result="Win 20–1", by="Ana"):
    found = gh.read_history(table(f"| 1 | 2026-05-01 | {opponent} | {result} | {by} |"), "f")
    assert found["unread"] == []
    return found["games"][0]


@pytest.mark.parametrize("cell, expected", [
    ("**WIN 21–3** (on the play, old build)", "win"), ("Win 20–16", "win"), ("W 20-4", "win"),
    ("20–6 win", "win"), ("**Loss 0–20** (opponent won on T9)", "loss"), ("lost", "loss"), ("L", "loss"),
    ("Tie 1–1", "tie"), ("Draw", "tie"),
])
def test_results(cell, expected):
    assert one(result=cell).result == expected


@pytest.mark.parametrize("cell", ["", "20–6", "Win?", "Win/Loss", "W-L 2-1", "on the draw", "Losses 5–21 and 2–20",
                                  "almost won", "unfinished", "Win, Loss", "Lost connection, no result",
                                  "Lost connection", "Draw step bug", "Won't count", "Win 9–4 (unfinished)"])
def test_unclear_results_are_listed(cell):
    row = f"| 1 | 2026-05-01 | Amber/Steel | {cell} | Ana |"
    found = gh.read_history(table(row), "f")
    assert found["games"] == []
    assert [(u[0], u[1], u[2]) for u in found["unread"]] == [("f", 3, row)]


@pytest.mark.parametrize("cell, kind", [
    ("Amber/Ruby (Bot, Normal)", "Bot, Normal"), ("Amber/Ruby (**Bot, Hard**)", "Bot, Hard"),
    ("Amber/Ruby (Bot, **Hard**)", "Bot, Hard"), ("Amber/Ruby (Bot, Normal; slow build)", "Bot, Normal"),
    ('Bot "Rush" (Amber/Ruby: Pluto ×2) (Hard)', "Bot, Hard"), ("Strong bot", "Bot, Strong"),
    ("**Mirror: same 60 as mine** (Bot, Normal)", "Bot, Normal"),
    ("Amber/Ruby (Bot)", "Bot, level not stated"),
    ("Bot: Mr. Incredible - Super Strong", "Bot, level not stated"),
    ("Real player, Core BO1: Amber/Ruby (Pluto)", "Real player"), ("Amber/Ruby", "Not stated"),
])
def test_opponent_kinds(cell, kind):
    assert one(opponent=cell).opponent_kind == kind


@pytest.mark.parametrize("cell, inks, archetype", [
    ("Amber/Amethyst Pluto/Genie (Bot, Normal)", "Amber/Amethyst", "Pluto/Genie"),
    ("Steel + Amber songs", "Amber/Steel", "songs"),
    ("Amethyst/Steel-ish midrange: Pluto, Genie (Bot)", "Amethyst/Steel", "midrange"),
    ('Bot "Quick Rush" (Amber/Emerald: Pluto) (Hard)', "Amber/Emerald", "Quick Rush"),
    ('Bot "Amber/Sapphire Value" (Pluto) (Hard)', "Amber/Sapphire", "Value"),
    ("Real player: Amethyst/Emerald (Pluto, Genie)", "Amethyst/Emerald", ""),
    ("Ruby/Amber/Steel pile", "Amber/Ruby/Steel", "pile"),
    ("Mirror, same 60 (Bot, Normal)", "Mirror match", ""),
    ("Genie / Pluto (Simba)", "Not stated", "Genie / Pluto"),
    ("Quick Rush (Amber/Emerald)", "Amber/Emerald", "Quick Rush"),
    ("Quick Rush (Amber/Emerald: Pluto, Genie) (Bot)", "Amber/Emerald", "Quick Rush"),
    ("Mirror (Amber/Emerald)", "Amber/Emerald", "Mirror"),
    ("Strong bot (Amber/Emerald)", "Amber/Emerald", ""),
    ("Real player (Amber/Emerald)", "Amber/Emerald", ""),
    ("Amber/Emerald Hard bot", "Amber/Emerald", ""),
])
def test_opponent_decks(cell, inks, archetype):
    g = one(opponent=cell)
    assert (g.inks, g.archetype) == (inks, archetype)


def test_turn_order():
    assert one(result="Win 20–1 (5 min, on the draw)").order == "On the draw"
    assert one(result="Win 20–1").order == "Not stated"
    assert one(result="Win (on the play, then on the draw)").order == "Not stated"


def test_other_columns_and_order():
    head = "| Result | Deck | vs | Play/Draw | Notes |"
    found = gh.read_history(table("| W | Songs | Amber/Ruby | 2nd | close \\| lucky |", "| L |", head=head), "f")
    a, b = found["games"]
    assert (a.deck, a.order, a.inks) == ("Songs", "On the draw", "Amber/Ruby")
    assert (b.result, b.deck, b.inks) == ("loss", "f", "Not stated")


def test_every_odd_row_is_listed_and_other_text_is_not():
    text = "\n".join([
        table("| 1 | d | Amber/Ruby | Win | Ana |", "| 2 | d | Amber | Ruby | Win | Ana |",
              "| 3–4 | d | Amber/Ruby | Loss | Ana |", "| | | | | |"),
        "", "| 5 | d | Amber/Ruby | Win | Ana |", "",
        "Some prose | with a pipe.", "",
        "```", table("| 9 | d | Amber/Ruby | Win | Ana |"), "```", "",
        "| Card | Copies |", "|:--|--:|", "| Pluto | 4 |",
    ])
    found = gh.read_history(text, "f")
    assert len(found["games"]) == 1
    assert [(line, why) for _, line, _, why in found["unread"]] == [
        (4, "6 cells in a 5-column table"), (5, "covers more than one game"), (8, "not under a table heading")]
    assert [(line, why) for _, line, why in found["skipped"]] == [
        (13, "it's in a code block"), (18, "no Result column (Card, Copies)")]


def test_type_column_and_line_breaks_in_cells():
    head = "| Opponent | Type | Result |"
    found = gh.read_history(table("| Amber/Ruby<br>rush | Bot, Hard | **Win**<br>20–3 |", head=head), "f")
    g, = found["games"]
    assert (g.opponent_kind, g.archetype, g.result) == ("Bot, Hard", "rush", "win")


@pytest.mark.parametrize("title", ["Results", "Score", "Final score", "Result (me–opp)"])
def test_result_headings(title):
    found = gh.read_history(table("| Amber/Ruby | Win 20–3 |", head=f"| Opponent | {title} |"), "f")
    assert [g.result for g in found["games"]] == ["win"]


def test_tables_with_no_blank_line_between():
    text = table("| 1 | d | Amber/Ruby | Win | Ana |") + "\n" + table("| Win | d |", head="| Result | Date |")
    found = gh.read_history(text + "\n" + table("| Pluto | 4 |", head="| Card | Copies |"), "f")
    assert len(found["games"]) == 2 and found["unread"] == []
    assert [why for *_, why in found["skipped"]] == ["no Result column (Card, Copies)"]


GOOD = table("| 1 | d | Amber/Ruby | Win | Ana |")
MORE = table("| 2 | d | Amber/Ruby | Win | Ana |")


@pytest.mark.parametrize("block, line, where", [
    (f"```markdown\n{MORE}\n```", 6, "code block"),
    ("```markdown\n| 2 | d | Amber/Ruby | Win | Ana |\n```", 6, "code block"),
    (f"````\n```\n{MORE}\n````", 7, "code block"),
    ("> " + MORE.replace("\n", "\n> "), 5, "quote"),
])
def test_tables_in_blocks_are_noted(tmp_path, block, line, where):
    path = tmp_path / "f.md"
    path.write_text(f"{GOOD}\n\n{block}\n\n{MORE}")
    out = gh.summarize_history([str(path)])
    assert "# Record: 2–0" in out
    assert out.count("Skipped a table") == 1
    assert f"- Skipped a table: f, line {line}, it's in a {where}." in out


def test_one_line_backticks_dont_hide_the_rest():
    found = gh.read_history(f"{GOOD}\n\n```note```\n\n{MORE}", "f")
    assert len(found["games"]) == 2 and found["skipped"] == []


# ── adding up ──────────────────────────────────────────────────────────────────

def test_who_played():
    cells = ["Ana", "Bo", "Ana, Bo took over late", "Bo T1–3, Ana T4–end", "bo, new list",
             "Ana Maria", "Ana, Bo's deck", "—", "Ana and Cy"]
    assert gh._players(cells) == [
        "Ana", "Bo", "Ana + Bo (shared)", "Ana + Bo (shared)", "Bo", "Ana Maria", "Ana", "Not stated",
        "Ana + Cy (shared)"]


def test_summary_across_files(tmp_path):
    (tmp_path / "race.md").write_text("# Race\n\n" + table(
        "| 1 | d | Amber/Emerald go-wide (Bot, **Hard**) | **WIN 20–3** (on the play) | Ana |",
        "| 2 | d | Emerald/Amber Go-wide (Bot, Hard) | Loss 3–20 (on the draw) | Bo |",
        "| 3 | d | Amber/Emerald | ??? | Bo |") + "\n\n## Game 1\nText.\n", encoding="utf-8-sig")
    (tmp_path / "songs.md").write_text(table("| 1 | d | Real player | Tie 1–1 | Ana |"), encoding="utf-8")
    race = str(tmp_path / "race.md")
    out = gh.summarize_history([race, str(tmp_path / "songs.md"), race, str(tmp_path / "gone.md")])
    assert "# Record: 1–1–1 (33%)" in out
    assert "3 game(s) from 2 file(s)" in out
    assert "| Amber/Emerald | 2 | 1–1 (50%) | go-wide 1–1 |" in out
    assert "| Bot, Hard | 2 | 1–1 (50%) |" in out
    assert "| songs | 1 | 0–0–1 (0%) |" in out
    assert "## Rows not counted (1)" in out and "race, line 7" in out
    assert "gone.md: No such file" in out


def test_same_file_name_in_two_folders(tmp_path):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "log.md").write_text(table("| 1 | d | Amber/Ruby | Win | Ana |"))
    out = gh.summarize_history([str(tmp_path / f / "log.md") for f in ("a", "b")])
    assert "| a/log | 1 |" in out and "| b/log | 1 |" in out


def test_nothing_to_read(tmp_path):
    assert "at least one history file" in gh.summarize_history([" "])
    (tmp_path / "notes.md").write_text("hello")
    (tmp_path / "bad.md").write_bytes(b"\xff\xfe\x00")
    out = gh.summarize_history([str(tmp_path / "notes.md"), str(tmp_path / "bad.md")])
    assert out.startswith("No games could be read.")
    assert "No games table in" in out and "not a UTF-8 text file" in out


def test_tools_write_nothing_and_have_short_docs(tmp_path):
    from lorcana_mcp.server import mcp
    path = tmp_path / "race.md"
    path.write_text(table("| 1 | d | Amber/Ruby | Win | Ana |"))
    before = path.read_bytes()
    asyncio.run(mcp.call_tool("summarize_history", {"history_paths": [str(path)]}))
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
    docs = {t.name: t.description for t in asyncio.run(mcp.list_tools())}
    assert all(len(docs[n]) < 1500 for n in ("record_game", "summarize_history"))
