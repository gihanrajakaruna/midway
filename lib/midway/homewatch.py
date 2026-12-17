"""The home watch: home is woken only when something needs it, and its context is kept small.

Every time home wakes, its whole context is read again, and after the prompt cache has lapsed it is written again too, so a
check that finds nothing costs as much as one that finds something. So no model looks: `midway home wait`, which home
runs in the background, reads what Claude Code and Midway already note on this computer once a minute, and ends, which wakes
home, only when something needs it. It says each thing once. What it reads:

- Claude Code's note of each running session (sessions/<pid>.json in its configuration folder: the session, busy or idle,
  and since when) and when the session last wrote to its transcript (its time only, never its content);
- the open threads, the finished sessions still listed, the refusals the rule hook kept, and the routines past their deadline;
- the time home gave with --until (a monitoring window's end, say).

While it runs it notes the time in cache/home-watch.json, which the hourly watchdog reads: a watch that has died is how a
home that stalled shows. The home check (homecheck.py) refuses the polling this replaces, holds home's end of turn
while work is open and no watch runs, and holds it once home's context is past its limit, until it has handed over to clear.

Settings "home_limits": {"watch": true, "context": 250000, "talking": 10, "stuck": 30, "quiet": 180}: false or 0 switches
the first two off; minutes since the principal's last message before home is cleared; minutes a busy session may write nothing;
minutes an idle one with its thread open may rest before home is told. Standard library only, as the rule hook loads it.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import memory
from .home import HOME, settings

WATCH = HOME / "cache" / "home-watch.json"  # {"session", "pid" (0 once it has ended), "at", "told": {what: which}}
MARK = HOME / "cache" / "home-session.json"
LIMITS = {"watch": True, "context": 250000, "talking": 10, "stuck": 30, "quiet": 180}
EVERY = 60  # seconds between looks
ALIVE = 5 * 60  # seconds without a look after which a watch is taken to have died
MISSED = 10  # minutes an ended turn may wait for home before its note is taken to be lost
TAIL = 4_000_000  # bytes of a transcript's end read for its last request


def limits() -> dict:
    given = settings().get("home_limits")
    given = given if isinstance(given, dict) else {}
    out = dict(LIMITS)
    for key, default in LIMITS.items():
        value = given.get(key, default)
        if isinstance(default, bool):
            out[key] = value is not False
        elif isinstance(value, (int, float)):  # false is 0, which is off
            out[key] = value
    return out


def read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def note(**fields) -> None:
    WATCH.parent.mkdir(parents=True, exist_ok=True)
    tmp = WATCH.with_name(f"{WATCH.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({**read(WATCH), **fields}), encoding="utf-8")
    tmp.replace(WATCH)


def running(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return int(pid) > 0
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError):
        return False


def alive(now: float | None = None) -> bool:
    """A watch for the session that is home now is looking."""
    seen = read(WATCH)
    return bool(seen.get("pid")) and seen.get("session") == read(MARK).get("session") \
        and (now or time.time()) - float(seen.get("at") or 0) < ALIVE and running(seen["pid"])


def ended() -> datetime | None:
    """When the last watch last looked, for the watchdog; None where none has run."""
    at = read(WATCH).get("at")
    return datetime.fromtimestamp(float(at)) if at else None


def active() -> list[dict]:
    """The open threads that someone other than the principal can move."""
    return [t for t in memory.threads() if memory.is_open(t) and not str(t.get("state", "")).startswith("waiting")]


def sessions() -> dict[str, dict]:
    """Each session Claude Code runs here, by both its ids: its status, since when, and when it last wrote (seconds)."""
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    out: dict[str, dict] = {}
    for file in (config / "sessions").glob("*.json"):
        seen = read(file)
        if not seen.get("sessionId") or not running(seen.get("pid")):
            continue
        since = float(seen.get("statusUpdatedAt") or seen.get("updatedAt") or 0) / 1000
        wrote = max((p.stat().st_mtime for p in (config / "projects").glob(f"*/{seen['sessionId']}.jsonl")), default=since)
        found = {"status": str(seen.get("status") or ""), "since": since, "wrote": max(since, wrote), "cwd": seen.get("cwd")}
        for key in (seen["sessionId"], seen.get("hostSessionId")):
            if key and (key not in out or out[key]["since"] < since):
                out[key] = found
    return out


def clock(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%H:%M}"


def look(now: float) -> dict[str, tuple[str, str]]:
    """What needs home now: for each thing, which occurrence of it this is (so it is said once) and the line that says it."""
    out: dict[str, tuple[str, str]] = {}
    limit, live, mark = limits(), sessions(), read(MARK)
    home = live.get(mark.get("host") or "") or live.get(mark.get("session") or "") or {}
    for t in active():
        session = str(t.get("session") or "")
        if not session.startswith("local_"):  # a terminal's session is the principal's
            continue
        name, s = f"{t['id']} {str(t.get('title', ''))[:70]} ({session})", live.get(session)
        if not s:
            if live:  # with no note of any session, this Claude Code keeps none
                out[session] = ("gone", f"{name}: its session is not running, and its thread is open.")
            continue
        rested = (now - s["since"]) / 60
        if s["status"] == "idle":
            if rested >= MISSED and home.get("wrote", now) < s["since"]:
                out[session] = (f"missed {s['since']:.0f}", f"{name}: it ended its turn at {clock(s['since'])} and home has done nothing since.")
            elif rested >= limit["quiet"]:
                out[session] = (f"quiet {s['since']:.0f}", f"{name}: idle since {clock(s['since'])}, and its thread is open.")
        elif s["status"] == "busy":
            if (now - s["wrote"]) / 60 >= limit["stuck"]:
                out[session] = (f"stuck {s['wrote']:.0f}", f"{name}: busy, but it has written nothing since {clock(s['wrote'])}.")
        elif s["status"] and rested >= 2:
            out[session] = (f"asks {s['since']:.0f}", f"{name}: {s['status']} since {clock(s['since'])}; it may be at a prompt.")
    from . import homesession
    count = homesession.untold_blocks()
    if count:
        out["blocks"] = (str(count), f"{count} call{'' if count == 1 else 's'} refused by Claude Code's auto mode: a `Check-in:` log line prints each.")
    due = memory.due()
    if due and (now - home.get("wrote", now)) / 60 >= limit["stuck"]:
        ids = " ".join(sorted(str(t["session"]) for t in due))
        out["listed"] = (ids, f"Finished and still listed: {ids}. Sweep.")
    try:
        from . import routines
        for line in routines.late(cached=True):
            out[f"late {line.split()[0]}"] = (f"{datetime.fromtimestamp(now):%Y-%m-%d}", line)
    except Exception:  # noqa: BLE001 - the rest is watched whatever the routines can say
        pass
    for at in times():
        if now >= at:
            out[f"until {at:.0f}"] = ("due", f"It is {clock(at)}, a time you set.")
    return out


def times() -> list[float]:
    """The times home set with --until that it has not been told have come; kept in the file, so a clear loses none."""
    kept = read(WATCH).get("until")
    return sorted(float(t) for t in kept) if isinstance(kept, list) else []


def new(now: float) -> list[str]:
    """The lines not said before; noted as said. What no longer holds is forgotten, so it is said if it comes back."""
    found, told = look(now), read(WATCH).get("told")
    told = told if isinstance(told, dict) else {}
    fresh = [line for key, (which, line) in found.items() if told.get(key) != which]
    note(told={key: which for key, (which, _) in found.items()}, until=[t for t in times() if t > now])
    return fresh


def moment(text: str) -> float:
    """HH:MM as the next such time, or the last one when it is under an hour gone: it has come."""
    try:
        at = datetime.now().replace(hour=int(text.split(":")[0]), minute=int(text.split(":")[1]), second=0, microsecond=0)
    except (ValueError, IndexError):
        raise SystemExit(f"{text} is not a time: give --until HH:MM.") from None
    return (at if at > datetime.now() - timedelta(hours=1) else at + timedelta(days=1)).timestamp()


def command() -> str:
    from .launcher import command as launcher
    return f"{launcher()} home wait"


def wait(until: str | None, every: int, once: bool) -> None:
    if until:
        note(until=sorted({*times(), moment(until)}))
    if once:
        print("\n".join(new(time.time())))
        return
    from . import homesession
    home, pid = homesession.home_session(), os.getpid()
    if os.environ.get("CLAUDE_CODE_SESSION_ID", home) != home:
        raise SystemExit("This session is not home, and only home is watched for: `midway home mark` makes it home.")
    if alive():
        print("The home watch is already running" + (f", and ends at {until} too" if until else "") + ". Nothing to act on.")
        return
    note(session=home, pid=pid, at=time.time())
    while homesession.home_session() == home and read(WATCH).get("pid") == pid:
        lines = new(time.time())
        if lines:
            note(pid=0, at=time.time())
            print("\n".join(["Home watch: this needs you.", *(f"- {line}" for line in lines),
                             f"Act on these only, then watch again: `{command()}` in the background (--until HH:MM for a time you must act at)."]))
            return
        note(at=time.time())
        time.sleep(max(1, every))
    print("This watch has ended: another session is home, or another watch runs. Nothing to act on.")


# ----- home's context -----

def context(transcript: str) -> int:
    """The tokens of the session's last request, from the end of its transcript; 0 when it cannot be read."""
    try:
        with open(transcript, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - TAIL))
            lines = fh.read().splitlines()
    except (OSError, TypeError):
        return 0
    for line in reversed(lines):
        if b'"assistant"' not in line or b'"usage"' not in line:
            continue
        try:
            entry = json.loads(line)
            if entry.get("type") != "assistant" or entry.get("isSidechain"):
                continue
            use = entry["message"]["usage"]
            total = sum(int(use.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if total:
            return total
    return 0
