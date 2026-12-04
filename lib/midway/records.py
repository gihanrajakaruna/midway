"""The run record: one file for each piece of work, in the Midway home and never in a repository.

It opens with the request and the frame the work is judged against (intent, value, verification), takes one
time-stamped entry per stage and event from every session on the work, and ends with the run's evaluation of itself.
The frame is written once and lines are only ever added, so the verdict is given against what was set at the start.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime

from .home import HOME

FOLDER = HOME / "records"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
STAGE = re.compile(r"[a-z][a-z0-9-]*")
PARTS = ("Request", "Intent", "Value", "Verification")
MARKS = ("question", "refused", "stalled", "lacked")  # what an evaluation must account for
NOTE = "note"
STAMP = "%Y-%m-%d %H:%M"
ENTRY = re.compile(r"- (\d{4}-\d\d-\d\d \d\d:\d\d) · ([a-z][a-z0-9-]*) · ([a-z]+) · (.*)")
OPENED = re.compile(r"Opened (\d{4}-\d\d-\d\d \d\d:\d\d)")


def now() -> str:
    return datetime.now().astimezone().strftime(STAMP)


def path(name: str, must_exist: bool = True):
    if not NAME.fullmatch(name):
        raise SystemExit("A record's name is letters, digits, dots and hyphens, such as a ticket's key or fix-export-timeout.")
    file = FOLDER / f"{name}.md"
    if must_exist and not file.exists():
        raise SystemExit(f"No record {name}. Open it with its frame on stdin: midway record open {name}")
    return file


def parts(text: str) -> dict[str, str]:
    """The text under each part's `## ` heading. Any other heading is part of the text it sits in, since a request
    passed on in full can carry headings of its own."""
    found: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        heading = re.fullmatch(r"##\s+(.+?)\s*", line)
        if heading and heading.group(1).capitalize() in PARTS:
            current = heading.group(1).capitalize()
            found[current] = []
        elif current:
            found[current].append(line)
    return {k: "\n".join(v).strip() for k, v in found.items()}


def open_record(name: str, frame: str, by: str | None = None) -> str:
    file, given = path(name, must_exist=False), parts(frame)
    missing = [p for p in PARTS if not given.get(p)]
    if missing:
        raise SystemExit(f"A record opens with {', '.join(PARTS)}, each under its own `## ` heading. Missing: {', '.join(missing)}.")
    text = (f"# {name}\n\nOpened {now()}{f' by {by}' if by else ''}. The frame below is what this work is judged against: it is "
            "never edited, and every line after it is only ever added.\n\n"
            + "".join(f"## {p}\n{given[p]}\n\n" for p in PARTS) + "## Entries\n")
    FOLDER.mkdir(parents=True, exist_ok=True)
    try:
        with file.open("x", encoding="utf-8") as fh:  # two sessions opening at once: one wins, the other is told
            fh.write(text)
    except FileExistsError:
        raise SystemExit(f"{name} is already open ({file}) and its frame stays as first written. Add to it: midway record add {name} <stage> \"...\"")
    return str(file)


def _append(file, text: str) -> None:
    with file.open("a", encoding="utf-8") as fh:
        fh.write(text)


def add(name: str, stage: str, text: str, mark: str | None = None, by: str | None = None, block: bool = False) -> str:
    """One stamped line. A block (an entry read from stdin) keeps the lines after its first beneath that line, indented,
    so this module reads none of them as an entry or a heading of its own."""
    file = path(name)
    rows = [row.rstrip() for row in text.expandtabs(2).splitlines() if row.strip()] if block else [text]
    if not STAGE.fullmatch(stage):
        raise SystemExit("A stage is one lower-case word, such as understand, plan, build, verify, review, ship, release or monitor.")
    first = " ".join(rows[0].split()) if rows else ""
    if not first:
        raise SystemExit("Say what was done and what it proved, after the stage or on stdin.")
    line = f"- {now()} · {stage} · {mark or NOTE} · {f'[{by}] ' if by else ''}{first}"
    headings = [h for h in file.read_text(encoding="utf-8").splitlines() if h.startswith("## ")]
    after_evaluation = bool(headings) and headings[-1].startswith("## Evaluation")  # keep later lines out of its section
    _append(file, ("\n## Entries\n" if after_evaluation else "") + "\n".join([line] + ["  " + row for row in rows[1:]]) + "\n")
    return line


def entries(name: str) -> list[dict]:
    found = (ENTRY.fullmatch(line) for line in path(name).read_text(encoding="utf-8").splitlines())
    return [dict(zip(("at", "stage", "mark", "text"), m.groups()), line=m.group(0)) for m in found if m]


def marked(name: str) -> list[str]:
    return [e["line"] for e in entries(name) if e["mark"] in MARKS]


def _minutes(start: str, end: str) -> int:
    return round((datetime.strptime(end, STAMP) - datetime.strptime(start, STAMP)).total_seconds() / 60)


def _span(minutes: int) -> str:
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def times(name: str) -> str:
    """How long the run has taken, and each stage from the entry before its first to its own last. Sessions that
    work at the same time overlap, so the stages need not add up to the whole."""
    opened = OPENED.search(path(name).read_text(encoding="utf-8"))
    items = entries(name)
    if not opened or not items:
        return "No entries yet."
    start = opened.group(1)
    lines = [f"Opened {start}, last entry {items[-1]['at']}: {_span(_minutes(start, items[-1]['at']))}."]
    stages: dict[str, list[int]] = {}
    for i, e in enumerate(items):
        stages.setdefault(e["stage"], [i, i])[1] = i
    for stage, (first, last) in stages.items():
        since = items[first - 1]["at"] if first else start
        count = sum(1 for e in items if e["stage"] == stage)
        lines.append(f"{stage}: {since[11:]} to {items[last]['at'][11:]}, {_span(_minutes(since, items[last]['at']))}, "
                     f"{count} {'entry' if count == 1 else 'entries'}")
    counts = {m: sum(1 for e in items if e["mark"] == m) for m in MARKS}
    return "\n".join(lines + ["Marked: " + ", ".join(f"{n} {m}" for m, n in counts.items()) + "."])


def evaluate(name: str, text: str, by: str | None = None) -> str:
    file, text = path(name), text.strip()
    if "verdict" not in text.lower():
        raise SystemExit("An evaluation gives a verdict against the frame: the intent, the value and each verification criterion.")
    _append(file, f"\n## Evaluation ({now()}{f', {by}' if by else ''})\n{text}\n")
    return f"Evaluation added to {file}."


def main(args) -> None:
    if args.record == "open":
        print(open_record(args.name, sys.stdin.read(), args.by))
    elif args.record == "add":
        stdin = args.text == "-"
        print(add(args.name, args.stage, sys.stdin.read() if stdin else args.text, args.mark, args.by, block=stdin))
    elif args.record == "evaluate":
        print(evaluate(args.name, sys.stdin.read(), args.by))
    elif args.marks:
        print("\n".join(marked(args.name)) or "Nothing marked.")
    elif args.times:
        print(times(args.name))
    else:
        print(path(args.name).read_text(encoding="utf-8"), end="")
