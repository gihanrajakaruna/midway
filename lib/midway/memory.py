"""The orchestrator's memory: a log of what it did and why, and the threads of work still open.

Knowledge (the ontology) is the organisation's world; memory is the orchestrator's own working state. They are
kept apart. The log is one Markdown file a day, so the principal can read what happened while they were away.
"""
from __future__ import annotations

import json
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


def open_thread(title: str, session: str | None = None, note: str | None = None, principal: bool = False) -> dict:
    """A new thread. `principal`: it follows a conversation the principal started themselves, which is never archived for them."""
    items = threads()
    number = max((int(t["id"].split("-")[1]) for t in items), default=0) + 1
    when = now().isoformat(timespec="minutes")
    thread = {"id": f"t-{number:03d}", "title": title, "state": "open",
              **{k: v for k, v in (("session", session), ("note", note), ("principal", principal)) if v}, "opened": when, "updated": when}
    _save(items + [thread])
    log(f"Opened: {title}{f' ({session})' if session else ''}", thread["id"])
    return thread


def update(thread_id: str, **fields: str | None) -> dict:
    items = threads()
    for thread in items:
        if thread["id"] == thread_id:
            changes = {k: v for k, v in fields.items() if v}
            if started_by_principal(thread):
                thread["principal"] = True  # kept when a new note replaces the one the prompt hook wrote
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
        open_thread(title, session=f"cli:{event.get('session_id', 'unknown')}", principal=True,
                    note=f"{TYPED} in {event.get('cwd', 'an unknown folder')}; that session runs it.")
    except Exception:  # noqa: BLE001 - a broken note must never stop the principal's prompt
        return

