"""What a compaction keeps, clearing the orchestrator's home session to load a new version and making sure it comes back,
and a watchdog for a home that has stalled.

Claude Code compacts a session's context by itself when it fills: the compaction hooks tell the summary what a hand-over
would keep, and name the open work after it. Home is cleared before that, at its own limit (homewatch.py), and to load a new
version of the plugin. A wake-up set inside a session dies with it, so a home that clears is brought back by a one-time scheduled
task of the desktop app, and one that stops checking in (Claude Code restarted, say) by an hourly one. Neither judges
by how home looks: both read the state file in the Midway home (`restart/state`), which says `ARMED <time>` once home
has armed its restart and `RUNNING <time>` once it has picked up, and the watchdog also reads the open threads, the home
watch's last look and the `Check-in:` lines of the orchestrator's log. The tasks start with no context, so their prompts are printed here, filled
in from the ontology and the launcher, for the orchestrator to give the scheduled-task tools."""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timedelta

from . import memory
from .home import HOME, ROOT

FOLDER = HOME / "restart"
STATE = FOLDER / "state"
ARMED_AT = FOLDER / "armed"
HANDOVER = FOLDER / "handover.md"
PICKED_UP = FOLDER / "picked-up"  # when home last wrote RUNNING, so a hand-over from before then is known to be old
# How long the watchdog waits before it wakes home, in minutes; an install changes them in settings.json ("watchdog").
WATCHDOG = {"pickup": 4,  # an armed restart not picked up in this long has failed
            "grace": 10,  # how late a check-in may be after the time the last one gave
            "unplanned": 35,  # how long after a check-in that gave no next time (the skill's default pace is 30)
            "furthest": 180}  # a next time further ahead than this is taken as none (a slip, such as 2:30 for 14:30)


def limits() -> dict[str, timedelta]:
    from .home import settings
    given = settings().get("watchdog")
    given = given if isinstance(given, dict) else {}
    out = {}
    for key, default in WATCHDOG.items():
        try:
            out[key] = timedelta(minutes=float(given.get(key, default)))
        except (TypeError, ValueError):  # a value that is not a number is the default, never a failed check
            out[key] = timedelta(minutes=default)
    return out
CHECK_IN = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d) (?:\[[^\]]*\] )?Check-in")  # with or without a thread


def stamp(at: datetime) -> str:
    return at.isoformat(timespec="seconds")


def parse(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text.split()[0])
    except (ValueError, IndexError):
        return None


def read(path) -> str:
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return ""


def state() -> tuple[str, datetime | None]:
    words = read(STATE).split()
    return (words[0] if words else "NONE"), (parse(words[1]) if len(words) > 1 else None)


def arm(ahead: int = 20) -> str:
    """Write ARMED and the arming time, and give the time to fire the restart task at, with its offset."""
    now = datetime.now()
    FOLDER.mkdir(parents=True, exist_ok=True)
    STATE.write_text(f"ARMED {stamp(now)}\n")
    ARMED_AT.write_text(stamp(now) + "\n")
    return stamp((now + timedelta(seconds=ahead)).astimezone())


def running() -> str:
    """Home is running: its first step after a clear, and how an arming whose task could not be set is undone."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    now, before = datetime.now(), parse(read(PICKED_UP))
    STATE.write_text(f"RUNNING {stamp(now)}\n")
    PICKED_UP.write_text(stamp(now) + "\n")
    if not HANDOVER.exists():
        return (f"RUNNING written at {now:%H:%M:%S}. There is no hand-over at {HANDOVER}: if one was written elsewhere before "
                "this clear (before this version, the skill said home's own folder), read it there.")
    from . import homewatch
    watch = f" Then start `{homewatch.command()}` in the background." if homewatch.limits()["watch"] else ""
    written = datetime.fromtimestamp(HANDOVER.stat().st_mtime)
    if before and written < before:
        return (f"RUNNING written at {now:%H:%M:%S}. The hand-over at {HANDOVER} was last written {written:%Y-%m-%d %H:%M}, before "
                f"home last picked up at {before:%Y-%m-%d %H:%M}: it is an older one, so take nothing in it as current.")
    return f"RUNNING written at {now:%H:%M:%S}. Read the hand-over now: {HANDOVER} (written {written:%Y-%m-%d %H:%M}).{watch}"


def check(wait: int = 0) -> str:
    """RESTARTED once home has written RUNNING at or after the arming time, else PENDING; waits up to `wait` seconds."""
    armed = parse(read(ARMED_AT))
    start = time.time()
    while True:
        kind, at = state()
        waited = int(time.time() - start)
        if kind == "RUNNING" and (armed is None or at is None or at >= armed):
            took = f", {int((at - armed).total_seconds())}s after arming" if armed and at else ""
            return f"RESTARTED home wrote RUNNING at {at:%H:%M:%S}{took}" if at else "RESTARTED home wrote RUNNING"
        if waited >= wait:
            why = "state is still ARMED" if kind == "ARMED" else f"state is {kind}, older than the arming"
            return f"PENDING {why} (armed {armed:%H:%M:%S}, waited {waited}s)" if armed else f"PENDING {why}"
        time.sleep(2)


def stalled(now: datetime | None = None) -> str:
    """OK, or WAKE with the reason: an armed restart not picked up, or check-ins that stopped while work is open."""
    now, limit = now or datetime.now(), limits()
    kind, at = state()
    if kind == "ARMED" and at and now - at > limit["pickup"]:
        return f"WAKE a restart was armed at {at:%H:%M} and not picked up"
    from . import homewatch
    if not (homewatch.needed() if homewatch.ended() else homewatch.active()):  # with no watch yet, the log of check-ins is judged as before
        return "OK nothing open that needs check-ins"
    if homewatch.alive(now.timestamp()):
        here = homewatch.home(homewatch.sessions())  # a live watch shows the watch is well, and cannot wake a home that hangs
        if homewatch.hangs(here, homewatch.limits()["stuck"], now.timestamp()):
            return f"WAKE home is busy, but it has written nothing since {homewatch.clock(here['wrote'])}"
        return f"OK the home watch last looked at {homewatch.ended():%H:%M}"
    last = None
    for line in memory.recent(48):
        found = CHECK_IN.match(line)
        if found:
            when = datetime.strptime(found[1], "%Y-%m-%d %H:%M")
            if when <= now:
                last = (when, line)
    looked = homewatch.ended()
    if looked and (not last or looked > last[0]):  # it has ended: home acts on what it said, then starts it again
        return ("WAKE " if now > looked + limit["grace"] else "OK ") + f"the home watch last looked at {looked:%H:%M}"
    if not last:
        return "WAKE no check-in in the last 48 hours"
    when, line = last
    due = re.search(r"\bnext (\d{1,2}):(\d\d)\b", line, re.IGNORECASE)
    if due:
        next_at = when.replace(hour=int(due[1]), minute=int(due[2]))
        if next_at < when:
            next_at += timedelta(days=1)
        until, why = next_at + limit["grace"], f"the next check-in was due at {next_at:%H:%M}"
    if not due or next_at - when > limit["furthest"]:
        until, why = when + limit["unplanned"], f"the last check-in was at {when:%H:%M} and gave no next time it could use"
    return ("WAKE " if now > until else "OK ") + why


# Printed before a compaction, where Claude Code gives it to the summary as instructions: what a hand-over keeps.
KEEP = """When you summarise this conversation, keep what a hand-over would, word for word where it says so:
- every order or request of the principal's that is not finished, in their exact words, with when they gave it;
- every approval the principal gave or still has to give, in their exact words, and what it covers;
- every branch, commit head, merge request or pull request, change record, gate and check in play, with its state;
- every session working for this one or waiting on it (its local_ id and what it waits for), and every open thread's id;
- the next step, the time of the next check if one is due, and every rule or limit the work runs under;
- what is verified, what is only claimed, and what is not done.
Tool output and file contents need not be kept: they can be read again."""
AFTER_LIMIT = 2000  # characters: session start (which also runs after a compaction) already lists the open threads
REMINDER = ("If this is the home session: make sure `midway home wait` still runs in the background while work is open (start it "
            "again if not), so home is woken when something needs it and the watchdog sees it is live.")


def compact_hook(when: str) -> None:
    """The PreCompact hook prints KEEP; the SessionStart hook for a compaction prints the sessions this one follows and the
    check-in reminder. Neither ever fails: a PreCompact hook that exits 2 blocks the compaction (hooks.json adds `|| true`
    for a launcher that fails before Python runs)."""
    try:
        session = str(json.loads(sys.stdin.read() or "{}").get("session_id") or "")
    except Exception:  # noqa: BLE001
        session = ""
    if when == "before":
        print(KEEP)
        return
    try:
        from . import homecheck
        homecheck.compacted(session)
    except Exception:  # noqa: BLE001 - home is told to load its skill again at its next load instead
        pass
    try:
        followed = followed_sessions()
    except Exception:  # noqa: BLE001 - unreadable threads still leave the reminder
        followed = "Midway's open threads could not be read: run `midway memory threads`."
    try:
        from . import homewatch
        watching = homewatch.limits()["watch"]
    except Exception:  # noqa: BLE001
        watching = True
    print(f"This session's context was just compacted. {followed}" + (f"\n{REMINDER}" if watching else ""))


def followed_sessions() -> str:
    """The open threads a session is working on, which a summary may have dropped; session start lists every thread."""
    items = memory.threads()
    with_session = [t for t in items if isinstance(t, dict) and memory.is_open(t) and t.get("session")]
    if not with_session:
        return "No open thread has a session working on it."
    lines = ["Sessions working on open threads (`midway memory threads` has their notes):"]
    for n, t in enumerate(with_session):
        line = f"- {t.get('id', '?')} {str(t.get('session'))[:60]} [{str(t.get('state', 'open'))[:50]}] {str(t.get('title', ''))[:90]}"
        if sum(len(x) + 1 for x in lines) + len(line) > AFTER_LIMIT - len(REMINDER) - 100:
            lines.append(f"- and {len(with_session) - n} more")
            break
        lines.append(line)
    return "\n".join(lines)


def task(kind: str, home: str = "", o=None, task_id: str = "") -> str:
    """The prompt of the restart or watchdog task, filled in for this install."""
    from . import routines
    from .launcher import command
    from .ontology import Ontology
    who = ((o or Ontology()).run("principal") or [{}])[0]
    text = (ROOT / "templates" / f"{kind}-task.md").read_text()
    return text.format(orchestrator=who.get("orchestratorName") or "the orchestrator",
                       principal=who.get("callName") or who.get("principalName") or "the principal",
                       midway=command(), home=home, task_id=task_id or routines.watchdog_id(o or Ontology())).strip()


def main(args):
    if args.restart == "arm":
        print(arm(args.ahead))
    elif args.restart == "running":
        print(running())
        try:  # home's first step after a clear, when it is a new session: that one is home now
            from . import homesession
            homesession.mark()
        except Exception:  # noqa: BLE001 - the restart is picked up whatever the mark can write
            pass
    elif args.restart == "check":
        print(check(args.wait))
    elif args.restart == "task":
        if not re.fullmatch(r"local_[\w-]+", args.home or ""):
            sys.exit("Give home's session id, as `get_session` on \"self\" gives it: --home local_<id>.")
        print(task("restart", args.home))


def watchdog(args):
    if args.watchdog == "check":
        print(stalled(datetime.fromisoformat(args.now) if args.now else None))
    else:
        print(task("watchdog"))
