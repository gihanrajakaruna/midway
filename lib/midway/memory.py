"""The orchestrator's memory: a log of what it did and why, and the threads of work still open.

Knowledge (the ontology) is the organisation's world; memory is the orchestrator's own working state. They are
kept apart. The log is one Markdown file a day, so the principal can read what happened while they were away.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta

from .home import HOME

CLOSED = "closed"
FOLDER = HOME / "memory"
THREADS = FOLDER / "threads.json"
LOG = FOLDER / "log"
# A plugin command the principal types, such as /tracker:run TICKET-1: that session runs it, and a thread follows it.
TYPED = "Typed by the principal"  # how the note of a thread the prompt hook opened starts
PLUGIN_COMMAND = re.compile(r"\s*/([a-z0-9][a-z0-9-]*):([a-z0-9][a-z0-9-]*)(.*)", re.IGNORECASE | re.DOTALL)


def now() -> datetime:
    return datetime.now().astimezone()


def threads() -> list[dict]:
    try:
        return json.loads(THREADS.read_text(encoding="utf-8")).get("threads", [])
    except FileNotFoundError:
        return []


def is_open(thread: dict) -> bool:
    return thread.get("state") != CLOSED


def _save(items: list[dict]) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    tmp = THREADS.with_suffix(".tmp")
    tmp.write_text(json.dumps({"threads": items}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(THREADS)


def log(text: str, thread: str | None = None) -> str:
    at = now()
    path = LOG / f"{at:%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    new_day = not path.exists()
    line = f"- {at:%H:%M}{f' [{thread}]' if thread else ''} {' '.join(text.split())}\n"
    with path.open("a", encoding="utf-8") as fh:
        if new_day:
            fh.write(f"# {at:%A %d %B %Y}\n\n")
        fh.write(line)
    return line.strip()


def open_thread(title: str, session: str | None = None, note: str | None = None, principal: bool = False,
                record: str | None = None) -> dict:
    """A new thread. `principal`: it follows a conversation the principal started themselves, which is never archived for them.
    `record`: the run record of its work, whose gates its close waits on."""
    items = threads()
    number = max((int(t["id"].split("-")[1]) for t in items), default=0) + 1
    when = now().isoformat(timespec="minutes")
    thread = {"id": f"t-{number:03d}", "title": title, "state": "open",
              **{k: v for k, v in (("session", session), ("note", note), ("principal", principal), ("record", record)) if v},
              "opened": when, "updated": when}
    _save(items + [thread])
    log(f"Opened: {title}{f' ({session})' if session else ''}", thread["id"])
    return thread


def update(thread_id: str, dropped: str | None = None, **fields: str | None) -> dict:
    """Change a thread. Closing one whose run record's gates are not met (a red contract, a verifier needed and not passed)
    is refused, unless `dropped` says why the work was given up, which is logged."""
    items = threads()
    for thread in items:
        if thread["id"] == thread_id:
            changes = {k: v for k, v in fields.items() if v}
            record = changes.get("record") or thread.get("record")  # a record named in the same update counts
            if changes.get("state") == CLOSED and record and not dropped:
                from . import records
                problem = records.close_problem(record)
                if problem:
                    raise SystemExit(f"Not closed: {problem}. `midway record status {record}` says what is missing. "
                                     "Work given up closes with --dropped \"<why>\".")
            if dropped:
                changes["note"] = f"Dropped: {dropped}"
                if record:  # no session is held for work that was given up
                    from . import records
                    records.unbind(record)
            if started_by_principal(thread):
                thread["principal"] = True  # kept when a new note replaces the one the prompt hook wrote
            if changes.get("session") and thread.get("archive") == "done":
                del thread["archive"]  # another session, or the same one brought back: the mark was of the one that was archived
            thread.update(changes, updated=now().isoformat(timespec="minutes"))
            if changes.get("state") == CLOSED:
                if str(thread.get("session", "")).startswith("local_") and thread.get("archive") != "done" and not started_by_principal(thread):
                    thread["archive"] = "due"  # its session is finished and still listed, until the app archives it
            elif thread.get("state") != CLOSED and thread.get("archive") == "due":
                del thread["archive"]  # opened again: its session has work to do
            _save(items)
            if changes.get("state") == CLOSED:
                log(f"Closed: {changes.get('note') or thread['title']}", thread_id)
            else:
                log("Updated: " + "; ".join(f"{k} {v}" for k, v in changes.items()), thread_id)
            return thread
    raise SystemExit(f"No thread {thread_id}.")


def started_by_principal(thread: dict) -> bool:
    """A thread that follows a conversation the principal started themselves (the prompt hook opened it)."""
    return bool(thread.get("principal")) or str(thread.get("note") or "").startswith(TYPED)


def sweep(live: set[str]) -> list[str]:
    """The app's own list of the sessions still there (not archived): every closed thread's session that is not in it was
    archived, by home, by the principal or by the app, and is settled. Gives the sessions settled."""
    if not live:
        raise SystemExit("Give every session the app lists (--live <local_ id> ...): an empty list would settle them all.")
    gone = {t["session"] for t in threads() if not is_open(t) and str(t.get("session", "")).startswith("local_")
            and t.get("archive") != "done" and t["session"] not in live}
    return settle(gone) if gone else []


def decide(what: str, source: str, reason: str | None = None, words: str | None = None, record: str | None = None,
           thread: str | None = None) -> str:
    """One decision, with where it came from: a rule the ontology holds (rule:<id>), the orchestrator's own judgement within
    the goal (goal, with its reason), or the principal's (principal, with their words). Logged, and added to the run record."""
    if source.startswith("rule:"):
        rule = source[5:].strip()
        rule = rule if ":" in rule or not rule else f"id:{rule}"  # a bare id names the rule as id:<it> does
        from .ontology import Ontology, expand
        iri = expand(rule) if rule else ""
        if not re.fullmatch(r"[a-z][a-z0-9+.-]*:[^\s<>\"{}|^`\\]+", iri) or not Ontology(scope=None).query(
                f"ASK {{ <{iri}> mw:statement ?s }}"):
            raise SystemExit(f"No rule {rule or '(none given)'} in the ontology: a decision cites a rule that exists "
                             "(`midway know run rules-for text=<topic>`), or is the orchestrator's own (--source goal --reason).")
        said = f"under {rule}" + (f": {reason}" if reason else "")
    elif source == "goal":
        if not reason:
            raise SystemExit("The orchestrator's own decision says why, with --reason: within the goal, and reversible.")
        said = f"own decision, within the goal: {reason}"
    elif source == "principal":
        if not words:
            raise SystemExit("The principal's decision is given in their words, with --words.")
        said = f'the principal\'s, in their words: "{words}"'
    else:
        raise SystemExit("--source is rule:<id>, goal or principal.")
    line = log(f"Decided: {what} ({said})", thread)
    if record:
        from . import records
        records.add(record, "decide", f"{what} ({said})", mark="decision")
    return line


def decisions(hours: float = 24) -> list[str]:
    return [line for line in recent(hours) if " Decided: " in line]


def status() -> str:
    """Every open thread, in two lists: what is being worked on now, and what waits on the principal or is parked; each with
    its run record's gates where it has one."""
    from . import records
    working, waiting = [], []
    for t in threads():
        if not is_open(t):
            continue
        line = f"{t['title']}: {t.get('note') or t['state']}"
        if t.get("record"):
            try:
                data = records.state(t["record"])
                gates = [f"contract {records.contract_state(data)}"]
                if records.verifier_needed(data):
                    gates.append("verifier passed" if records.verified(data) else "verifier not passed yet")
                line += f" [{', '.join(gates)}]"
            except SystemExit:
                pass
        if t.get("session"):
            line += f" ({t['session']})"
        (waiting if t.get("state") in ("waiting", "parked", "blocked") else working).append(line)
    out = ["Being worked on now"] + ([f"{i}. {line}" for i, line in enumerate(working, 1)] or ["None."])
    out += ["", "Waiting on you or parked"] + ([f"{i}. {line}" for i, line in enumerate(waiting, 1)] or ["None."])
    return "\n".join(out)


def due() -> list[dict]:
    """Closed threads whose session is finished and, as far as Midway has seen, still listed in the app."""
    return [t for t in threads() if t.get("archive") == "due" and t.get("state") == CLOSED and t.get("session") and not started_by_principal(t)]


def settle(sessions: set[str]) -> list[str]:
    """These sessions are archived: their threads, open or closed, no longer wait on it. Gives the sessions found."""
    items = threads()
    found = [t for t in items if t.get("session") in sessions and t.get("archive") != "done"]
    for thread in found:
        thread["archive"] = "done"
    if found:
        _save(items)
        log("Archived: " + ", ".join(f"{t['session']} ({t['id']})" for t in found))
    return [t["session"] for t in found]


def recent(hours: float = 24) -> list[str]:
    """Log lines from the last few hours, oldest first, each with its date."""
    since = now() - timedelta(hours=hours)
    lines = []
    for path in sorted(LOG.glob("*.md")):
        try:
            day = datetime.strptime(path.stem, "%Y-%m-%d")
        except ValueError:
            continue
        if day.date() < since.date():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                at = datetime.strptime(f"{path.stem} {raw[2:7]}", "%Y-%m-%d %H:%M").replace(tzinfo=since.tzinfo)
            except ValueError:
                continue
            if raw.startswith("- ") and at >= since:
                lines.append(f"{path.stem} {raw[2:]}")
    return lines


def one_line(thread: dict, note_limit: int | None = None) -> str:
    parts = [f"{thread['id']} {thread['title']}", f"state {thread['state']}"]
    if thread.get("session"):
        parts.append(f"session {thread['session']}")
    note = thread.get("note") or ""
    if note_limit and len(note) > note_limit:
        note = note[:note_limit].rstrip() + "…"
    if note:
        parts.append(f"note {note}")
    return " · ".join(parts)


def prompt_hook(event_json: str) -> None:
    """A plugin command the principal types opens a thread, so the orchestrator's check-ins follow that session.
    Runs on every prompt, so it prints nothing and never blocks the prompt."""
    try:
        event = json.loads(event_json)
        match = PLUGIN_COMMAND.match(event.get("prompt") or "")
        if not match or match.group(1).lower() == "midway":
            return
        title = f"/{match.group(1)}:{match.group(2)} {' '.join(match.group(3).split())}".strip()[:100]
        session = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or f"cli:{event.get('session_id', 'unknown')}"  # the app's own id for it
        open_thread(title, session=session, principal=True,
                    note=f"{TYPED} in {event.get('cwd', 'an unknown folder')}; that session runs it.")
    except Exception:  # noqa: BLE001 - a broken note must never stop the principal's prompt
        return

