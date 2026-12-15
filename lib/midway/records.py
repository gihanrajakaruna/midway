"""The run record: one file for each piece of work, in the Midway home and never in a repository.

It opens with the request and the frame the work is judged against (intent, value, verification), takes one
time-stamped entry per stage and event from every session on the work, and ends with the run's evaluation of itself.
The frame is written once and lines are only ever added, so the verdict is given against what was set at the start.

Its gates are what let work move on, and a session cannot pass one by writing that it did (state beside the record,
in `<name>.d/state.json`, read by the rule hook without loading Midway):
- the inventory: a command that lists every item the request covers, run here and counted; empty or failing, it does
  not pass;
- the contract: a command that checks them, which must fail on its first run (one that passes on today's code cannot
  show the change), then is run again as the work goes on, its exit code and its lines starting FAIL recorded;
- the verdict: an independent verifier's pass or fail against the frame's criteria, taken only once the contract is
  green, and needed before the work's thread closes when the orchestrator said a verifier is needed.
A session bound to the record (`midway record bind`) cannot end its turn while the contract is red (the rule hook).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime

from .home import HOME

FOLDER = HOME / "records"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
STAGE = re.compile(r"[a-z][a-z0-9-]*")
PARTS = ("Request", "Intent", "Value", "Verification")
MARKS = ("question", "refused", "stalled", "lacked", "decision")  # what an evaluation must account for
FAIL_LINE = re.compile(r"^\s*FAIL(ED)?\b")  # FAIL, or FAILED as pytest and others print it
TAIL = 30  # lines of a gate's output kept in the record
GATE_TIMEOUT = 3600  # seconds a gate's command may run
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


def frame(name: str) -> str:
    """The frame only, with the criteria added as frame lines: what a verifier judges against, without the implementer's
    account of the work."""
    lines = path(name).read_text(encoding="utf-8").splitlines()
    head = []
    for line in lines:
        if ENTRY.fullmatch(line):
            break
        head.append(line)
    added = [m.group(4) for m in (ENTRY.fullmatch(line) for line in lines) if m and m.group(2) == "frame"]
    while head and (not head[-1].strip() or head[-1].strip() == "## Entries"):
        head.pop()
    return "\n".join(head) + ("\n\nAdded to the frame:\n" + "\n".join(f"- {a}" for a in added) if added else "")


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


# ----- gates -----

def folder(name: str):
    return path(name).with_suffix(".d")


def state(name: str) -> dict:
    try:
        return json.loads((folder(name) / "state.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_state(name: str, data: dict) -> None:
    where = folder(name)
    where.mkdir(parents=True, exist_ok=True)
    tmp = where / f"state.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(where / "state.json")


@contextmanager
def changing(name: str):
    """The record's state, read fresh under its lock and saved when the block ends: every writer (the gates, the verifier's
    decision and verdict, the rule hook) takes the lock, so none loses what another wrote while its check ran."""
    where = folder(name)
    where.mkdir(parents=True, exist_ok=True)
    with (where / "state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = state(name)
        yield data
        save_state(name, data)


def caller_bound_to(name: str) -> bool:
    """Whether this shell's session is the one bound to the record: the session doing the work."""
    try:
        bound = json.loads(bindings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return any(bound.get(i) == name for i in session_ids())


def _run(command: str) -> tuple[int, str, str]:
    """Exit code, standard output and standard error."""
    try:
        done = subprocess.run(["/bin/sh", "-c", command], capture_output=True, text=True, timeout=GATE_TIMEOUT)
        return done.returncode, done.stdout or "", done.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"The command ran past {GATE_TIMEOUT // 60} minutes and was stopped."


def _tail(output: str) -> list[str]:
    return [line.rstrip() for line in output.splitlines() if line.strip()][-TAIL:]


def red(run: dict) -> bool:
    """A run fails when its command exits non-zero or prints a FAIL line, whichever it does."""
    return run.get("exit") != 0 or bool(run.get("failing"))


def contract_state(data: dict) -> str:
    """none (no contract yet), red, or green: from the last run."""
    runs = (data.get("contract") or {}).get("runs") or []
    if not runs:
        return "none"
    return "red" if red(runs[-1]) else "green"


def failing(output: str) -> int:
    return sum(1 for line in output.splitlines() if FAIL_LINE.match(line))


def gate_inventory(name: str, command: str | None, by: str | None) -> str:
    data = state(name)
    command = command or (data.get("inventory") or {}).get("command")
    if not command:
        raise SystemExit("Give the command that lists every item the request covers, one per line: midway record gate "
                         f"{name} inventory \"<command>\". It is run here, so anyone can run it again.")
    note_author(name)
    code, output, errors = _run(command)
    items = [line for line in output.splitlines() if line.strip()]  # standard output only: a warning is no item
    (folder(name)).mkdir(parents=True, exist_ok=True)
    (folder(name) / "inventory.txt").write_text(output, encoding="utf-8")
    passed = code == 0 and bool(items)
    with changing(name) as data:
        before = (data.get("inventory") or {}).get("count")
        data["inventory"] = {"command": command, "count": len(items), "at": now(), "passed": passed}
    change = f" (was {before})" if before is not None and before != len(items) else ""
    if not passed:
        add(name, "inventory", f"Inventory gate not passed: exit {code}, {len(items)} lines.\n" + "\n".join(_tail(output + errors)),
            mark="refused", by=by, block=True)
        raise SystemExit(f"Not passed: the command exited {code} and listed {len(items)} items. An inventory lists at least one "
                         "item and exits 0.")
    add(name, "inventory", f"Inventory gate passed: {len(items)} items{change}, from `{command}`; kept in {folder(name) / 'inventory.txt'}.",
        by=by)
    return f"Inventory: {len(items)} items{change}. Next, the contract: a command that checks every one and prints a line starting FAIL for each that fails."


def gate_contract(name: str, command: str | None, reason: str | None, by: str | None) -> str:
    data = state(name)
    if not (data.get("inventory") or {}).get("passed"):
        raise SystemExit("The contract comes after the inventory: pass `midway record gate "
                         f"{name} inventory \"<command>\"` first, so the contract checks a counted list.")
    contract, replaced = data.get("contract") or {}, ""
    if command and contract.get("command") and command != contract["command"]:
        if not reason:
            raise SystemExit("This record has a contract already. To replace its command, give --reason; the reason is recorded.")
        replaced = f"Contract command replaced: `{contract['command']}` by `{command}`, because {reason}"
        contract = {**contract, "command": command, "since": len(contract.get("runs") or [])}
    command = command or contract.get("command")
    if not command:
        raise SystemExit("Give the command that checks every inventory item, printing a line starting FAIL for each that "
                         f"fails and exiting non-zero while any does: midway record gate {name} contract \"<command>\".")
    note_author(name)
    code, output, errors = _run(command)
    output += ("\n" if output and not output.endswith("\n") else "") + errors  # a FAIL line on stderr starts a line
    count = failing(output)
    if code != 0 and count == 0:
        count = 1  # a failing command that names no item still fails as one
    with changing(name) as data:
        runs = (data.get("contract") or {}).get("runs") or []
        if len(runs) == contract.get("since", 0) and code == 0 and not count:
            raise SystemExit("Refused: the contract passes on its first run, so it cannot show the change. Make it check what "
                             "must change, run it on today's code, and see it fail first. A replaced command fails first too.")
        runs.append({"at": now(), "exit": code, "failing": count, **({"by": by} if by else {})})
        data["contract"] = {**(data.get("contract") or {}), **contract, "command": command, "runs": runs}
        data.pop("blocks", None)  # a new run answers any end of turn the rule hook held
    if replaced:
        add(name, "contract", replaced, by=by)
    first = len(runs) == 1
    green = code == 0 and not count
    label = ("Contract fails first, as it must" if first else "Contract green" if green else "Contract red")
    add(name, "contract", f"{label}: {count} failing, exit {code} (run {len(runs)}).\n" + "\n".join(_tail(output)), by=by, block=True)
    if green:
        return f"Contract green on run {len(runs)}. " + ("Tell the orchestrator it is ready for verification." if verifier_needed(data) else "")
    note = progress(runs)
    return f"Contract red: {count} failing (run {len(runs)}).{note}"


def progress(runs: list[dict]) -> str:
    """A no-progress warning: three runs since the failing count last fell."""
    counts = [r["failing"] for r in runs if red(r)]
    if len(counts) >= 4 and min(counts[-3:]) >= counts[-4]:
        return (" The failing count has not fallen in three runs: mark it stalled (`--mark stalled`) and tell the orchestrator "
                "what blocks it, with the record.")
    return ""


def verifier_needed(data: dict) -> bool:
    return bool((data.get("verifier") or {}).get("needed"))


def set_verifier(name: str, needed: str, reason: str | None, by: str | None) -> str:
    if needed not in ("needed", "none"):
        raise SystemExit("Say needed or none.")
    if needed == "none" and not reason:
        raise SystemExit("Say why this work needs no verifier, with --reason (a question answered, a read of code).")
    if caller_bound_to(name) or authored():
        raise SystemExit("This session is bound to a run record or ran its gates, so it is one doing the work: whether the "
                         "work needs a verifier is the orchestrator's decision, made from its own session.")
    with changing(name) as data:
        data["verifier"] = {"needed": needed == "needed", "at": now(), **({"reason": reason} if reason else {})}
    add(name, "verifier", f"Verifier {'needed' if needed == 'needed' else 'not needed'}" + (f": {reason}" if reason else "."), by=by)
    return f"{name}: verifier {needed}."


CRITERION = re.compile(r"\bV\d+\b")


def verdict(name: str, outcome: str, text: str, by: str | None) -> str:
    if outcome not in ("pass", "fail"):
        raise SystemExit("A verdict is pass or fail.")
    if not by:
        raise SystemExit("Say which verifier gives it, with --by.")
    if caller_bound_to(name) or authored():
        raise SystemExit("This session is bound to a run record or ran its gates, so it did the work: a verdict comes from a "
                         "verifier that did not.")
    if not CRITERION.search(text or ""):
        raise SystemExit("A verdict goes criterion by criterion (V1, V2, ...), each with its evidence, on stdin.")
    with changing(name) as data:
        if contract_state(data) != "green":
            raise SystemExit(f"The contract is {contract_state(data)}: a verdict comes once the work's own contract is green.")
        runs = (data.get("contract") or {}).get("runs") or []
        data.setdefault("verdicts", []).append({"at": now(), "verdict": outcome, "by": by, "after_run": len(runs)})
    add(name, "verdict", f"Verifier's verdict: {outcome.upper()}.\n" + text, by=by, block=True)
    return f"{name}: verdict {outcome} recorded."


def verified(data: dict) -> bool:
    """The last verdict given since the contract's last run (or with no contract) is a pass."""
    runs = len((data.get("contract") or {}).get("runs") or [])
    since = [v for v in data.get("verdicts") or [] if v["after_run"] >= runs]
    return bool(since) and since[-1]["verdict"] == "pass"


def close_problem(name: str) -> str:
    """Why a thread for this work may not close yet, or "" when it may."""
    try:
        data = state(name)
    except SystemExit:
        return f"its record {name} does not exist (`midway memory update <id> --record <name>` names the right one)"
    if "verifier" not in data:
        return (f"its record {name} has no verifier decision: `midway record verifier {name} needed` for work that changes "
                "something, or `none --reason` for a question or a read")
    if contract_state(data) == "red":
        return f"its record {name} has a red contract"
    if verifier_needed(data) and contract_state(data) == "none":
        return f"its record {name} needs a verifier and has no contract yet: the inventory and the contract come first"
    if verifier_needed(data) and not verified(data):
        return f"its record {name} needs a verifier's pass since the contract's last run, and has none"
    return ""


def bindings_file():
    return HOME / "cache" / "record-bindings.json"


@contextmanager
def bindings():
    """The bindings, read and written under a lock, and replaced whole, so the rule hook never reads half a file."""
    file = bindings_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.with_name("record-bindings.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            current = json.loads(file.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            current = {}
        yield current
        tmp = file.with_name(f"record-bindings.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        tmp.replace(file)


def session_ids() -> list[str]:
    return [i for i in (os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")) if i]


def author_file(session: str):
    """Where a session that does a record's work is noted, one file each so no writer waits on another."""
    return HOME / "cache" / "authors" / re.sub(r"[^A-Za-z0-9_-]", "_", session)[:120]


def note_author(name: str) -> None:
    """This shell's session does the record's work: it bound itself to it or ran its gates. Kept when the record is unbound
    or closed, since the session still did the work."""
    for i in session_ids():
        author_file(i).parent.mkdir(parents=True, exist_ok=True)
        author_file(i).write_text(f"{name}\n", encoding="utf-8")


def authored() -> str:
    """The run record whose work this shell's session does, or "" for none. A subagent's shell carries the ids of the
    session that started it, so an author's subagent is an author too. Only Midway's own commands say so: a shell command's
    text cannot be read reliably enough to tell a push from a sentence about one."""
    try:
        bound = json.loads(bindings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        bound = {}
    for i in session_ids():
        try:
            return author_file(i).read_text(encoding="utf-8").strip() or "unnamed"
        except OSError:
            if bound.get(i):
                return str(bound[i])
    return ""


def unbind(name: str) -> None:
    """No session is held for this record any more: its work was dropped."""
    with bindings() as current:
        for key in [k for k, v in current.items() if v == name]:
            del current[key]


def bind(name: str) -> str:
    path(name)
    ids = session_ids()
    if not ids:
        raise SystemExit("This shell does not say which session it is (no CLAUDE_CODE_SESSION_ID), so nothing is bound. "
                         "Run it as a shell call of the session doing the work.")
    with bindings() as current:
        current.update({i: name for i in ids})
    note_author(name)
    return (f"This session is bound to {name}: while its contract is red, the session cannot end its turn unless it marks a "
            "question, a refusal or a stall.")


def status(name: str) -> str:
    data = state(name)
    inv = data.get("inventory") or {}
    runs = (data.get("contract") or {}).get("runs") or []
    lines = [f"{name}:",
             f"- inventory: {('passed, ' if inv.get('passed') else 'not passed, ') + str(inv.get('count')) + ' items' if inv else 'none yet'}",
             f"- contract: {contract_state(data)}" + (f", {runs[-1]['failing']} failing on run {len(runs)}" if runs else ""),
             "- verifier: " + ("not needed" if not verifier_needed(data) else
                               "passed" if verified(data) else
                               ("failed" if (data.get("verdicts") or [{}])[-1].get("verdict") == "fail" else "needed, no pass yet"))]
    problem = close_problem(name)
    lines.append(f"- thread may close: {'no, ' + problem if problem else 'yes'}")
    return "\n".join(lines)


def main(args) -> None:
    if args.record == "open":
        print(open_record(args.name, sys.stdin.read(), args.by))
    elif args.record == "add":
        stdin = args.text == "-"
        print(add(args.name, args.stage, sys.stdin.read() if stdin else args.text, args.mark, args.by, block=stdin))
    elif args.record == "evaluate":
        print(evaluate(args.name, sys.stdin.read(), args.by))
    elif args.record == "gate":
        if args.stage == "inventory":
            print(gate_inventory(args.name, args.command, args.by))
        else:
            print(gate_contract(args.name, args.command, args.reason, args.by))
    elif args.record == "verifier":
        print(set_verifier(args.name, args.needed, args.reason, args.by))
    elif args.record == "verdict":
        print(verdict(args.name, args.outcome, sys.stdin.read(), args.by))
    elif args.record == "bind":
        print(bind(args.name))
    elif args.record == "status":
        print(status(args.name))
    elif args.frame:
        print(frame(args.name))
    elif args.marks:
        print("\n".join(marked(args.name)) or "Nothing marked.")
    elif args.times:
        print(times(args.name))
    else:
        print(path(args.name).read_text(encoding="utf-8"), end="")
