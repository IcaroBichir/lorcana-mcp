"""Keep a record of played games: write one up, and add up the ones you have.

record_game turns a duels.ink game log into a table row and a short section to
paste into a Markdown history file. summarize_history reads the tables in such
files and returns the win/loss record. Neither writes anything.

Nothing is guessed. A log without a winner line makes record_game ask who won,
and a table row that can't be read is listed instead of counted.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .deck import read_deck_file
from .gamelog import OPP, YOU, analyze_game_log
from .names import name_key, strip_promo_suffix

_INK = "(?:Amber|Amethyst|Emerald|Ruby|Sapphire|Steel)"
_INKS_RE = re.compile(rf"\b{_INK}(?:\s*(?:/|\+|&|-|\band\b)\s*{_INK})+\b", re.I)

_LEVEL = r"(beginner|easy|normal|medium|hard|strong|expert)"

TABLE_HEADER = "| # | Date | Opponent | Result | Played by |\n|---|---|---|---|---|"


def _inks_named(text: str) -> str:
    """The first ink combination in the text ("steel + Amber") in a fixed
    order ("Amber/Steel"), or ""."""
    m = _INKS_RE.search(text)
    return "/".join(sorted({ink.title() for ink in re.findall(_INK, m.group(), re.I)})) if m else ""


# ── Writing one game up ────────────────────────────────────────────────────────

_WIN_WORDS = frozenset({"win", "won", "w"})
_LOSS_WORDS = frozenset({"loss", "lost", "lose", "l"})
_KEY_TURNS = 3


def _outcome(result: str) -> str:
    """"win", "loss" or "" for what the user typed as `result`."""
    word = result.strip().lower()
    return "win" if word in _WIN_WORDS else "loss" if word in _LOSS_WORDS else ""


def _settle_result(state, result: str, score: str) -> tuple[str, str]:
    """(outcome, "") or ("", what to ask). Only the log's winner line or the
    user decides: a log can stop early, and some cards move the 20-lore goal."""
    said = _outcome(result)
    if result.strip() and not said:
        return "", f'"{result.strip()}" isn\'t a result. Use result="win" or result="loss".'
    if state.winner is None:
        if said:
            return said, ""
        return "", (f"This log has no winner line; it stops at {score} (you–opponent). It may have ended by "
                    'concession or been cut short. Did you win? Run this again with result="win" or result="loss".')
    logged = "win" if state.winner == YOU else "loss"
    if said and said != logged:
        return "", (f'The log says this was a {logged} ({score}), but result="{result.strip()}". '
                    "Check which player you were, or leave result out.")
    return logged, ""


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _cell(text: str) -> str:
    """Text that is safe inside a Markdown table cell."""
    return _one_line(text).replace("\\|", "|").replace("|", "\\|")


def _counted(counts: Iterable[tuple[str, int]]) -> str:
    return ", ".join(f"{name} ×{n}" if n > 1 else name for name, n in counts)


def _opponent_text(opponent: str, inks: list[str]) -> str:
    """The user's description, with the inks from the log if it names none."""
    seen = "/".join(sorted(inks[:2]))
    text = _one_line(opponent)
    if not text:
        return seen or "Unknown deck"
    return text if _inks_named(text) or not seen else f"{seen} {text}"


@dataclass
class TurnLore:
    """Both scores around one turn; None while the log hasn't shown a score."""
    before: dict[str, int | None]
    after: dict[str, int | None]


def _runs(turns: list) -> list[list]:
    """The turns split wherever a turn number is missing."""
    runs: list[list] = []
    for t in turns:
        if runs and t.number == runs[-1][-1].number + 1:
            runs[-1].append(t)
        else:
            runs.append([t])
    return runs


def _gaps(turns: list) -> list[str]:
    """What is missing between the logged turns, in words."""
    out = []
    expected = 1
    for run in _runs(turns):
        first = run[0].number
        if first > expected:
            missing = f"turn {expected} is" if first == expected + 1 else f"turns {expected}–{first - 1} are"
            out.append(f"{missing} missing")
        elif first < expected:
            out.append(f"turn {first} comes after turn {expected - 1}")
        expected = run[-1].number + 1
    return out


def _track_lore(turns: list) -> list[TurnLore]:
    """The scores before and after every turn, from the scores the log prints.

    After missing turns a score is only known from the next line that shows
    it, which also tells what it was up to that point."""
    out = []
    for run in _runs(turns):
        known: dict[str, int | None] = {}
        for side in (YOU, OPP):
            shown = next((a for t in run for sd, a, _ in t.lore_moves if sd == side), None)
            known[side] = 0 if run[0] is turns[0] and run[0].number == 1 else shown
        for t in run:
            before = dict(known)
            for side, a, _ in reversed(t.lore_moves):
                before[side] = a
            for side, _, b in t.lore_moves:
                known[side] = b
            out.append(TurnLore(before, dict(known)))
    return out


def _score(lore: dict[str, int | None]) -> str:
    """"20–6", with ? for a score the log doesn't show."""
    return "–".join("?" if lore[side] is None else str(lore[side]) for side in (YOU, OPP))


def _lore_changes(turns: list, track: list[TurnLore]) -> str:
    """"T3 1–0, T5 5–0": your lore and the opponent's after each turn that moved it."""
    out, last = [], track[0].before
    for t, lore in zip(turns, track):
        if lore.after != last:
            out.append(f"T{t.number} {_score(lore.after)}")
        last = lore.after
    return ", ".join(out) or "no changes logged"


def _quest_lore(state, side: str, complete: bool) -> str:
    """Lore per questing card, plus the net from anything else."""
    quests = state.quest_lore_by_card[side]
    parts = [f"{card} {lore}" for card, lore in quests.most_common()]
    other = state.lore[side] - sum(quests.values())
    if complete and other > 0:
        parts.append(f"other effects {other}")
    return ", ".join(parts) or "none"


def _turn_line(t, before: int | None, after: int | None) -> str:
    you = t.side == YOU
    parts = []
    if t.played:
        parts.append("played " + ", ".join(f"{card} ({paid} ink)" for card, paid in t.played))
    if t.sang:
        parts.append("sang " + ", ".join(song for song, _ in t.sang))
    if after != before:
        parts.append(f"lore {before} → {after}")
    lost = {t.side: t.banished_mine, OPP if you else YOU: t.banished_theirs}
    for side, who in ((OPP, "opponent"), (YOU, "you")):
        if lost[side]:
            parts.append(f"{who} lost " + _counted(Counter(card for card, _ in lost[side]).items()))
    return f"T{t.number} ({'you' if you else 'opponent'}): " + "; ".join(parts)


def _key_turns(turns: list, track: list[TurnLore]) -> list[str]:
    """The turns with the most lore scored and characters banished, in order."""
    scored = []
    for i, (t, lore) in enumerate(zip(turns, track)):
        before, after = lore.before[t.side], lore.after[t.side]
        weight = max((after or 0) - (before or 0), 0) + len(t.banished_mine) + len(t.banished_theirs)
        if weight:
            scored.append((weight, i, _turn_line(t, before, after)))
    top = sorted(scored, key=lambda s: (-s[0], s[1]))[:_KEY_TURNS]
    return [line for _, _, line in sorted(top, key=lambda s: s[1])]


def _section(analysis: dict, title: str, track: list[TurnLore], complete: bool) -> str:
    s = analysis["state"]
    cards = sorted(s.seen_opp.items(), key=lambda kv: (-kv[1], kv[0]))
    partial = "" if complete else " (logged turns only)"
    out = [title, "", f"Opponent's cards (×N = times seen): {_counted(cards) or 'none seen'}.", "",
           f"- **Lore by turn (you–opponent):** {_lore_changes(s.turns, track)}.",
           f"- **Your lore came from{partial}:** {_quest_lore(s, YOU, complete)}.",
           f"- **Their lore came from{partial}:** {_quest_lore(s, OPP, complete)}."]
    mulligan = s.mulligan.get(YOU)
    if mulligan:
        swap = (f": {', '.join(mulligan['out'])} → {', '.join(mulligan['in'])}"
                if mulligan["out"] and mulligan["in"] else "")
        out.append(f"- **Mulligan:** {mulligan['count']} card(s){swap}.")
    key = _key_turns(s.turns, track)
    if key:
        out += ["- **Biggest turns (lore and banishes):**"] + [f"  - {line}." for line in key]
    out += [f"- **Deck list:** {note}" for note in analysis["deck_notes"]]
    # "Their lore came from" already has the lore of a quester that stayed.
    tips = [tip.fact for tip in analysis["tip_parts"] if tip.kind != "quester_never_removed"]
    if tips:
        out += ["- **To check (found by the log review):**"] + [f"  - {tip}" for tip in tips]
    return "\n".join(out)


def build_record(analysis: dict, *, opponent: str = "", played_by: str = "", date: str = "",
                 number: int = 0, result: str = "", table: HistoryTable | None = None, deck: str = "") -> dict:
    """The history entry for one gamelog.analyze_game_log result.

    `table` is the history table the row is for: it sets the columns and, when
    `number` is empty, the game's number. `deck` fills a Deck column.

    Returns {"row", "section", "notes", "number"}, or {"error": message} when
    something has to be asked first. `notes` are for the user, not the file.
    """
    if "error" in analysis:
        return {"error": analysis["error"]}
    s = analysis["state"]
    track = _track_lore(s.turns)
    final = dict(track[-1].after)
    if s.winner:
        final[s.winner] = s.lore[s.winner]
    score = _score(final)
    outcome, question = _settle_result(s, result, score)
    if question:
        return {"error": question}

    notes = [f"{w} Check the entry against the log." for w in analysis["warnings"]]
    gaps = _gaps(s.turns)
    if gaps:
        notes.append(f"The log isn't complete: {', '.join(gaps)}. The entry only covers the logged turns.")
    if None in final.values():
        notes.append("The log doesn't show the score marked ?. Fill it in if you know it.")
    details = []
    order = ""
    if s.turns[0].number == 1 and s.first_player:
        order = "on the play" if s.first_player == YOU else "on the draw"
        details.append(order)
    else:
        notes.append("The log doesn't show who went first.")
    if s.winner is None:
        details.append("no winner line in the log")
        notes.append("The win or loss is what you said. The score is where the log stops.")

    who = _opponent_text(opponent, analysis["opp_colors"])
    if not opponent.strip():
        notes.append("The log doesn't say what kind of opponent this was. Add it, for example "
                     'opponent="Amber/Steel songs (Bot, Hard)" or "(Real player)".')
    if not date.strip():
        date = dt.date.today().isoformat()
        notes.append(f"The log has no date, so this uses today's ({date}).")
    if not played_by.strip():
        notes.append("Played by is empty; pass played_by to fill it in.")
    if table and number <= 0:
        number = table.next_number
    elif table and number in table.numbers:
        notes.append(f"The table already has a game {number}.")
    if number <= 0:
        notes.append("Replace the ? with the game's number in the row and the heading, or pass number or history_path.")

    shown = str(number) if number > 0 else "?"
    result_cell = f"**{'WIN' if outcome == 'win' else 'Loss'} {score}**"
    if details:
        result_cell += f" ({', '.join(details)})"
    kind = _opponent_kind(who)
    values = {"number": shown, "date": date, "opponent": who, "result": result_cell, "played_by": played_by,
              "score": score, "order": order.removeprefix("on the "), "deck": deck,
              "kind": "" if kind == NOT_STATED else kind}
    header = table.header if table else ["#", "Date", "Opponent", "Result", "Played by"]
    fields = {i: column for column, i in _columns(header).items()}
    cells = [_cell(values[fields[i]]) if i in fields else "" for i in range(len(header))]
    extra = [title for i, title in enumerate(header) if i not in fields and title]
    if extra:
        notes.append(f"Left empty: {', '.join(extra)}.")
    short = _one_line(re.sub(r"\([^()]*\)", " ", who)) or who
    title = f"## Game {shown}: vs {short} ({outcome} {score})"
    return {"row": f"| {' | '.join(c or '—' for c in cells)} |",
            "section": _section(analysis, title, track, complete=not gaps),
            "notes": notes, "number": number, "has_table": table is not None}


def format_record(record: dict) -> str:
    if "error" in record:
        return record["error"]
    row = record["row"]
    if record["number"] == 1 and not record["has_table"]:
        row = f"{TABLE_HEADER}\n{row}"
    out = ["Nothing was saved. Paste these into the deck's history file.", "",
           "**Table row**", "```markdown", row, "```", "",
           "**Section**", "```markdown", record["section"], "```"]
    if record["notes"]:
        out += ["", "**Before you paste**"] + [f"- {note}" for note in record["notes"]]
    return "\n".join(out)


# ── Reading history tables ─────────────────────────────────────────────────────

NOT_STATED = "Not stated"
_SEPARATOR_RE = re.compile(r"^\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?$")
# A code block opens with 3 or more marks; "```note```" on one line isn't one.
_FENCE_RE = re.compile(r"^(`{3,}(?=[^`]*$)|~{3,})(.*)$")
_QUOTE_RE = re.compile(r"^(?:>\s*)+")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")

# Column headings, as name_key gives them ("#" is empty).
_COLUMNS = {
    "number": {"", "no", "nr", "number", "game"},
    "date": {"date", "day", "played on"},
    "opponent": {"opponent", "opponent deck", "vs", "against", "matchup"},
    "result": {"result", "results", "outcome", "w l", "win loss"},
    "score": {"score", "final score"},
    "played_by": {"played by", "player", "pilot"},
    "order": {"play draw", "play or draw", "turn order"},
    "deck": {"deck", "my deck", "your deck"},
    "kind": {"type", "opponent type"},
}

# The result has to open the cell, alone or after the score: "WIN 21–3",
# "20–6 win". "Win/Loss", "W-L" and "Win?" aren't results.
_RESULT_RE = re.compile(
    r"^\W*(?:\d+\s*[-–—:]\s*\d+\W+)?"
    r"(?:(win|won|w)|(loss|lost(?!\s+connection)|lose|l)|(draw(?!\s+step)|tie|tied))\b"
    r"(?!['’]|\s*(?:\?|[/–-]\s*(?:w|l|win|loss)\b))", re.I)
_NO_RESULT_RE = re.compile(r"\bno (?:result|contest)\b|\bunfinished\b", re.I)
_WIN_RE = re.compile(r"\b(?:win|won)\b", re.I)
_LOSS_RE = re.compile(r"\b(?:loss|lost)\b", re.I)
_ORDER_RE = re.compile(r"\bon the (play|draw)\b", re.I)
_ORDER_WORDS = {"play": "On the play", "first": "On the play", "1st": "On the play", "otp": "On the play",
                "draw": "On the draw", "second": "On the draw", "2nd": "On the draw", "otd": "On the draw"}

_REAL_RE = re.compile(r"\b(?:real|human)\s+(?:player|opponent|person)\b|\bhuman\b", re.I)
_BOT_RE = re.compile(r"\bbot\b", re.I)
# A level counts next to "bot" or opening a bracket, so "Super Strong" in a
# card name isn't one.
_LEVEL_RES = [re.compile(p, re.I) for p in (
    rf"\bbot\b[\s,:(–-]*{_LEVEL}\b", rf"\b{_LEVEL}\s+bot\b", rf"\({_LEVEL}\b")]


@dataclass
class Game:
    """One readable row of a history table."""
    source: str
    line: int
    result: str             # "win", "loss" or "tie"
    deck: str
    inks: str
    archetype: str
    order: str
    opponent_kind: str
    played_by: str          # as written


def _split_row(line: str) -> list[str]:
    """Cells of a table line as plain text, without Markdown marks."""
    body = line.strip().removeprefix("|")
    body = re.sub(r"(?<!\\)\|$", "", body)
    return [_plain(cell.replace("\\|", "|")) for cell in re.split(r"(?<!\\)\|", body)]


def _plain(cell: str) -> str:
    text = _LINK_RE.sub(r"\1", re.sub(r"<br\s*/?>", " ", cell, flags=re.I))
    return _one_line(re.sub(r"\*+|__|~~|`", "", text))


def _columns(header: list[str]) -> dict[str, int]:
    """Known column -> its position. The first of two equal columns wins, and
    a Score column stands in for a missing Result column."""
    found: dict[str, int] = {}
    for i, title in enumerate(header):
        for column, titles in _COLUMNS.items():
            if name_key(strip_promo_suffix(title)) in titles:
                found.setdefault(column, i)
    if "result" not in found and "score" in found:
        found["result"] = found.pop("score")
    return found


def _missing_columns(columns: dict[str, int]) -> str:
    """Why a table with these columns can't be a games table, or ""."""
    if "result" not in columns:
        return "no Result column"
    return "" if columns.keys() & {"opponent", "date", "number"} else "no Opponent, Date or # column"


def _outcome_in(cell: str) -> str:
    """"win", "loss" or "tie" when a Result cell clearly says so, else ""."""
    m = _RESULT_RE.match(cell)
    outside = re.sub(r"\([^()]*\)", " ", cell)
    both = _WIN_RE.search(outside) and _LOSS_RE.search(outside)
    if not m or both or _NO_RESULT_RE.search(cell):
        return ""
    return ("win", "loss", "tie")[m.lastindex - 1]


def _opponent_kind(text: str) -> str:
    if _REAL_RE.search(text):
        return "Real player"
    if not _BOT_RE.search(text):
        return NOT_STATED
    level = next((m.group(1) for r in _LEVEL_RES if (m := r.search(text))), "")
    return f"Bot, {level.capitalize()}" if level else "Bot, level not stated"


def _turn_order(order_cell: str, *texts: str) -> str:
    direct = _ORDER_WORDS.get(order_cell.strip().lower())
    if direct:
        return direct
    said = {m.lower() for text in (order_cell, *texts) for m in _ORDER_RE.findall(text)}
    return _ORDER_WORDS[said.pop()] if len(said) == 1 else NOT_STATED


def _without_kind(text: str) -> str:
    """The text without "Bot", its level or "Real player"."""
    text = re.sub(rf"\b{_LEVEL}\s+bot\b|\bbot\b(?:[\s,–-]+{_LEVEL}\b)?", " ", text, flags=re.I)
    return _one_line(_REAL_RE.sub(" ", text)).strip(" -–—,:")


def _name_before(text: str) -> str:
    """The deck name in front of the inks: a quoted one, or, when the inks are
    in brackets, whatever comes before the bracket."""
    quoted = re.search(r"[\"“]([^\"”]+)[\"”]", text)
    if quoted:
        return quoted.group(1).strip()
    if not text.rstrip().endswith(("(", "[")):
        return ""
    return _without_kind(re.split(r"[(\[]", re.sub(r"\([^()]*\)", " ", text))[0])


def _describe_opponent(text: str) -> tuple[str, str]:
    """(inks, archetype) from an opponent cell. Either can be empty.

    The archetype is what follows the inks up to a bracket, colon or comma, or
    a deck name before them (see _name_before)."""
    inks = _INKS_RE.search(text)
    if not inks and re.match(r"\W*mirror\b", text, re.I):
        return "Mirror match", ""
    if not inks:
        return "", _without_kind(re.split(r"[(:]", text)[0])
    after = re.sub(r"^-ish\b", "", text[inks.end():])
    archetype = _without_kind(re.split(r"[()\[\]:,;\"”]", after)[0])
    return _inks_named(text), archetype or _name_before(text[:inks.start()])


def _read_row(cells: list[str], columns: dict[str, int], width: int) -> dict | str:
    """The row's facts, or why it can't be read."""
    if len(cells) > width:
        return f"{len(cells)} cells in a {width}-column table"

    def get(column: str) -> str:
        i = columns.get(column)
        return cells[i] if i is not None and i < len(cells) else ""

    if re.search(r"\d\s*(?:[-–—,&+]|to|and)\s*\d", get("number")):
        return "covers more than one game"
    result = _outcome_in(get("result"))
    if not result:
        return f'result "{get("result")}" isn\'t clearly a win or a loss'
    opponent = get("opponent")
    inks, archetype = _describe_opponent(opponent)
    return {
        "result": result,
        "deck": get("deck") if re.search(r"\w", get("deck")) else "", "inks": inks or NOT_STATED, "archetype": archetype,
        "order": _turn_order(get("order"), get("result")),
        "opponent_kind": _opponent_kind(f"{opponent} ({get('kind')})"),
        "played_by": get("played_by"),
    }


@dataclass
class HistoryTable:
    """One games table's headings, and the numbers its rows use."""
    header: list[str]
    numbers: set[int] = field(default_factory=set)
    rows: int = 0

    @property
    def next_number(self) -> int:
        """One more than the highest number, or than the row count if there are none."""
        return max(self.numbers, default=self.rows) + 1

    def add(self, cells: list[str]) -> None:
        self.rows += 1
        i = _columns(self.header).get("number")
        if i is not None and i < len(cells):
            self.numbers.update(int(n) for n in re.findall(r"\d+", cells[i])[:2])


def _hidden_lines(lines: list[str]) -> dict[int, str]:
    """Line index -> "code block" or "quote" for lines that aren't read."""
    hidden: dict[int, str] = {}
    fence = ""
    for i, raw in enumerate(lines):
        line = raw.strip()
        m = _FENCE_RE.match(line)
        if fence:
            hidden[i] = "code block"
            if m and line[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence = ""
        elif m:
            hidden[i] = "code block"
            fence = m.group(1)
        elif line.startswith(">"):
            hidden[i] = "quote"
    return hidden


def _is_separator(line: str) -> bool:
    return "|" in line and bool(_SEPARATOR_RE.match(line))


def _hidden_tables(lines: list[str], hidden: dict[int, str]) -> list[tuple[int, str]]:
    """(line index, where) of the first table line in each skipped block."""
    out = []
    reported = False
    for i, where in hidden.items():
        if hidden.get(i - 1) != where or (where == "code block" and _FENCE_RE.match(lines[i].strip())):
            reported = False
        line = _QUOTE_RE.sub("", lines[i].strip())
        if not reported and (line.startswith("|") or _is_separator(line)):
            out.append((i, where))
            reported = True
    return out


def read_history(text: str, source: str) -> dict:
    """Read every games table in one Markdown file.

    Returns {"games", "unread", "skipped", "tables"}. `unread` holds (source,
    line number, row text, reason) for each table row that wasn't counted.
    `skipped` holds (source, line number, reason) for whole tables that weren't
    read: no Result column, or inside a code block or quote. `tables` has a
    HistoryTable for each games table. Empty rows are ignored.
    """
    games: list[Game] = []
    unread: list[tuple[str, int, str, str]] = []
    tables: list[HistoryTable] = []
    lines = text.splitlines()
    hidden = _hidden_lines(lines)
    skipped = [(source, i + 1, f"it's in a {where}") for i, where in _hidden_tables(lines, hidden)]
    columns: dict[str, int] | None = None   # None: not in a table; {}: not a games table
    width = 0
    for i, raw in enumerate(lines):
        line = raw.strip()
        if i in hidden or "|" not in line:
            columns = None
            continue
        if columns is not None and _is_separator(line):
            continue
        cells = _split_row(line)
        row = _read_row(cells, columns, width) if columns else ""
        heads_table = i + 1 < len(lines) and i + 1 not in hidden and _is_separator(lines[i + 1].strip())
        # A heading can follow another table directly. A readable game never is one.
        if heads_table and isinstance(row, str):
            columns, width = _columns(cells), len(cells)
            problem = _missing_columns(columns)
            if problem:
                columns = {}
                skipped.append((source, i + 1, f"{problem} ({', '.join(h for h in cells if h)})"))
            else:
                tables.append(HistoryTable(cells))
        elif columns is None:
            if line.startswith("|"):
                unread.append((source, i + 1, line, "not under a table heading"))
        elif columns and any(cells):
            tables[-1].add(cells)
            if isinstance(row, str):
                unread.append((source, i + 1, line, row))
            else:
                row["deck"] = row["deck"] or source
                games.append(Game(source=source, line=i + 1, **row))
    return {"games": games, "unread": unread, "skipped": sorted(skipped), "tables": tables}


# ── Adding games up ────────────────────────────────────────────────────────────

_TURN_SPAN_RE = re.compile(r"\s+T\d.*$")


def _names_in(cell: str) -> list[str]:
    """Names a "Played by" cell clearly gives: the first one, any joined to it
    ("Ana and Bo"), and any with a turn range ("Ana T1–5, Bo T6–end")."""
    first, *rest = re.split(r"[,;(]", cell)
    names = [_TURN_SPAN_RE.sub("", part) for part in re.split(r"\s+(?:and|&|\+)\s+|/", first)]
    names += [_TURN_SPAN_RE.sub("", part) for part in rest if _TURN_SPAN_RE.search(part)]
    return [n.strip() for n in names if re.search(r"\w", n)]


def _players(cells: list[str]) -> list[str]:
    """Who played each game. A cell that mentions two known names is shared."""
    known: dict[str, str] = {}
    for cell in cells:
        for name in _names_in(cell):
            known.setdefault(name.lower(), name)
    # Longest first, so "Ana Maria" isn't also read as "Ana". "Ana's deck"
    # says whose deck it was, not who played.
    names = "|".join(re.escape(key) for key in sorted(known, key=len, reverse=True))
    mention = re.compile(rf"(?<!\w)(?:{names})(?!\w|['’]s)") if known else None
    out = []
    for cell in cells:
        there = sorted({known[key] for key in mention.findall(cell.lower())}) if mention else []
        out.append(" + ".join(there) + (" (shared)" if len(there) > 1 else "") if there else NOT_STATED)
    return out


def _tally(pairs: Iterable[tuple[str, str]]) -> dict[str, Counter]:
    """group -> Counter of results. Groups that differ only in case are one."""
    shown: dict[str, str] = {}
    out: dict[str, Counter] = {}
    for group, result in pairs:
        group = shown.setdefault(group.lower(), group)
        out.setdefault(group, Counter())[result] += 1
    return out


def summarize_games(games: list[Game]) -> dict:
    """Results (Counter of "win", "loss", "tie") overall and per group."""
    players = _players([g.played_by for g in games])
    inks = _tally((g.inks, g.result) for g in games)
    return {
        "overall": Counter(g.result for g in games),
        "by_deck": _tally((g.deck, g.result) for g in games),
        "by_opponent": inks,
        "archetypes": {ink: _tally((g.archetype, g.result) for g in games if g.inks == ink and g.archetype)
                       for ink in inks},
        "by_order": _tally((g.order, g.result) for g in games),
        "by_opponent_kind": _tally((g.opponent_kind, g.result) for g in games),
        "by_player": _tally(zip(players, (g.result for g in games))),
    }


def load_histories(paths: list[str]) -> dict:
    """Read the files and add their games up. A file that can't be read is
    reported in "problems" and doesn't stop the rest."""
    files: dict[Path, None] = {}
    problems: list[str] = []
    for raw in paths:
        if raw.strip():
            files.setdefault(Path(raw.strip()).expanduser().resolve())
    stems = Counter(p.stem for p in files)
    found: dict = {"games": [], "unread": [], "skipped": [], "tables": []}
    read = 0
    for path in files:
        source = path.stem if stems[path.stem] == 1 else f"{path.parent.name}/{path.stem}"
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as e:
            problems.append(f"Couldn't read {path}: {getattr(e, 'strerror', None) or 'not a UTF-8 text file'}.")
            continue
        read += 1
        part = read_history(text, source)
        if not part["tables"]:
            problems.append(f"No games table in {path}. It needs a heading row with Result and Opponent.")
        for key, rows in part.items():
            found[key] += rows
    return {**found, "files": read, "problems": problems, "summary": summarize_games(found["games"])}


def _record_text(c: Counter) -> str:
    """"3–13 (19%)": wins–losses, ties if any, and the share won."""
    ties = f"–{c['tie']}" if c["tie"] else ""
    return f"{c['win']}–{c['loss']}{ties} ({100 * c['win'] / c.total():.0f}%)"


def _group_table(title: str, groups: dict[str, Counter]) -> list[str]:
    rows = sorted(groups.items(), key=lambda kv: (kv[0] == NOT_STATED, -kv[1].total(), kv[0]))
    return ["", f"| {title} | Games | Record |", "|---|---|---|"] + [
        f"| {_cell(name)} | {c.total()} | {_record_text(c)} |" for name, c in rows]


def _opponent_table(summary: dict) -> list[str]:
    out = ["", "| Opponent's inks | Games | Record | Decks |", "|---|---|---|---|"]
    groups = summary["by_opponent"].items()
    for ink, c in sorted(groups, key=lambda kv: (kv[0] == NOT_STATED, -kv[1].total(), kv[0])):
        decks = "; ".join(f"{name} {_record_text(r).split(' ')[0]}"
                          for name, r in summary["archetypes"][ink].items())
        out.append(f"| {ink} | {c.total()} | {_record_text(c)} | {_cell(decks) or '—'} |")
    return out


def format_summary(history: dict) -> str:
    out: list[str] = []
    games, summary = history["games"], history["summary"]
    if games:
        ties = "–ties" if summary["overall"]["tie"] else ""
        out += [f"# Record: {_record_text(summary['overall'])}",
                f"{len(games)} game(s) from {history['files']} file(s). Records are wins–losses{ties}, "
                "with the share won."]
        out += _group_table("Deck", summary["by_deck"]) + _opponent_table(summary)
        out += _group_table("Turn order", summary["by_order"])
        out += _group_table("Opponent", summary["by_opponent_kind"])
        out += _group_table("Played by", summary["by_player"])
    else:
        out.append("No games could be read.")
    if history["unread"]:
        out += ["", f"## Rows not counted ({len(history['unread'])})"]
        out += [f"- {source}, line {line}: {why}. `{text.replace('`', '')}`"
                for source, line, text, why in history["unread"]]
    notes = history["problems"] + [f"Skipped a table: {source}, line {line}, {why}."
                                   for source, line, why in history["skipped"]]
    if notes:
        out += ["", "## Notes"] + [f"- {note}" for note in notes]
    return "\n".join(out)


# ── Tools ──────────────────────────────────────────────────────────────────────

def _table_to_match(history_path: str) -> tuple[HistoryTable | None, str]:
    """(the file's last games table, a note for the user). Raises OSError or
    UnicodeDecodeError if the file is there but can't be read."""
    path = Path(history_path.strip()).expanduser()
    if not path.exists():
        return None, f"{path} doesn't exist, so this is written as game 1 of a new file. Check the path if it should."
    tables = read_history(path.read_text(encoding="utf-8-sig"), path.stem)["tables"]
    if not tables:
        return None, f"{path} has no games table yet, so this is written as game 1."
    return tables[-1], ""


def record_game(log: str, deck_path: str = "", player: str = "", opponent: str = "",
                played_by: str = "", date: str = "", number: int = 0, result: str = "",
                history_path: str = "") -> str:
    """
    Write up a finished duels.ink game for a history file: a Markdown table
    row and a short section, ready to paste. Use it when the user wants to log
    or keep a game; use analyze_game_log when they only want a review.

    It never writes a file. Show the entry, and add it to the user's file only
    if they ask. The section holds facts from the log; don't add strategy the
    log doesn't show.

    It asks instead of guessing: which player the user was, if the log names
    both, and who won, if the log has no winner line (a concession or a cut
    log). Put that question to the user.

    Args:
        log: The full duels.ink game log, as copied.
        deck_path: Optional deck file; adds key cards never seen.
        player: "1", "2" or a name, only for logs that don't say "You".
        opponent: Deck and kind, e.g. "Amber/Steel songs (Bot, Hard)" or
                  "Amber/Ruby (Real player)". Without it, only the inks seen.
        played_by: Who played.
        date: YYYY-MM-DD. Today if empty.
        number: The game's number. Not needed with history_path.
        result: "win" or "loss", only when the log has no winner line.
        history_path: The history file it's for. Only read, to pick the next
                      number and match the table's columns.
    """
    deck_text = ""
    if deck_path.strip():
        try:
            deck_text = read_deck_file(str(Path(deck_path.strip()).expanduser()))
        except (OSError, UnicodeDecodeError) as e:
            return f"Couldn't read deck_path: {e}"
        if not deck_text.strip():
            return f'No deck list ("4x Card Name" lines) found in {deck_path.strip()}.'
    table, note = None, ""
    if history_path.strip():
        try:
            table, note = _table_to_match(history_path)
        except (OSError, UnicodeDecodeError) as e:
            return f"Couldn't read history_path: {e}"
        if table is None and number <= 0:
            number = 1
    try:
        analysis = analyze_game_log(log, deck_text, player=player)
    except Exception as e:
        return f"Failed to read the log: {e}"
    record = build_record(analysis, opponent=opponent, played_by=played_by, date=date, number=number,
                          result=result, table=table, deck=Path(deck_path.strip()).stem)
    if note and "error" not in record:
        record["notes"].append(note)
    return format_record(record)


def summarize_history(history_paths: list[str]) -> str:
    """
    Add up the user's game history files: "what's my record?", "how do I do
    against Amber/Emerald?", "am I worse on the draw?".

    Reads the games table in each Markdown file (the format record_game
    writes) and returns wins–losses overall and per deck, opponent's inks and
    archetype, turn order, kind of opponent (bot by level, or real player) and
    who played. Files are only read, never changed.

    A table needs a Result column, and an Opponent, Date or # column. Order,
    bold text and extra columns don't matter. Rows and tables it can't read are
    listed with the reason and aren't in the totals: pass that on. "Not stated" means
    the row doesn't say. Most histories are small, so don't read much into a
    group with a few games.

    Args:
        history_paths: Absolute paths of the history files, one or more.
    """
    if not any(p.strip() for p in history_paths):
        return "Pass at least one history file in history_paths."
    return format_summary(load_histories(history_paths))


def register(mcp) -> None:
    mcp.tool()(record_game)
    mcp.tool()(summarize_history)
