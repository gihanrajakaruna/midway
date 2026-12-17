"""The home watch: home is woken only when something needs it, and its context is kept small.

Every time home wakes, its whole context is read again, and after the prompt cache has lapsed it is written again too, so a
check that finds nothing costs as much as one that finds something. So no model looks: `midway home wait`, which home
runs in the background, reads what Claude Code and Midway already note on this computer once a minute, and ends, which wakes
home, only when something needs it. It says each thing once, and again after an hour, then two, then four while it still holds,
or at once to a home that was cleared since. It ends with the Claude Code it was started in. What it reads:

- Claude Code's note of each running session (sessions/<pid>.json in its configuration folder: the session, busy or idle,
  and since when), when the session last wrote to its transcript, and whether an idle one's last turn stopped on an error
  (Claude Code marks it; nothing else of the content is looked at);
- the open threads, with the other sessions their notes name (a verifier, a reviewer: whether each hangs or sits at a prompt), the finished sessions still listed, the refusals the rule hook kept, and the routines past their deadline;
- the time home gave with --until (a monitoring window's end, say);
- how long home has been quiet, and the size of its last request: just before the prompt cache lapses, a home past
  "fresh" tokens is told to clear, since after that its next wake would write its whole context again.

While it runs it notes the time in cache/home-watch.json, which the hourly watchdog reads: a watch that has died is how a
home that stalled shows. The home check (homecheck.py) refuses the polling this replaces, holds home's end of turn
while work is open and no watch runs, and holds it once home's context is past its limit, until it has handed over to clear.

Settings "home_limits": {"watch": true, "context": 250000, "fresh": 160000, "rest": 50, "talking": 10, "stuck": 30, "quiet": 180}:
false or 0 switches the first three off; minutes of quiet before a home past "fresh" is told to clear (50 suits a cache of an hour, 4 one of five minutes); minutes since the principal's last message before home is cleared; minutes a busy session may write nothing;
minutes one at rest with its thread open may stay so before home is told (0 switches either off). Standard library only, as the rule hook loads it.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import memory
from .home import HOME, settings

# {"session", "pid" (0 once it has ended), "claude" (the process it was started in), "at", "until", "told": {what: {"which", "at", "by", "times"}}}
WATCH = HOME / "cache" / "home-watch.json"
MARK = HOME / "cache" / "home-session.json"
LIMITS = {"watch": True, "context": 250000, "fresh": 160000, "rest": 50, "talking": 10, "stuck": 30, "quiet": 180}
FAULTS = 3  # looks in a row that fail before the watch ends and says why
ALIVE = 5 * 60  # seconds without a look after which a watch is taken to have died, or two of its looks where they are further apart
AGAIN = 3600  # seconds until what still holds is said a second time; the wait doubles each time
RESTING = ("idle", "shell")  # Claude Code's words for a session whose turn is over; "shell" while a background command of its own runs
WAITING = ("parked", "blocked")  # states of a thread only the principal can move, with any that starts "waiting", as memory.status reads them
LOCAL = re.compile(r"\blocal_[0-9A-Za-z-]+")
RESTS = 30  # minutes home has done nothing before it is told to sweep
MISSED = 10  # minutes an ended turn may wait for home before its note is taken to be lost
LAPSES = 8  # minutes after "rest" in which clearing still reads a warm cache; later it would cost what it saves
TAIL = 4_000_000  # bytes of a transcript's end read for its last request


def limits() -> dict:
    given = settings().get("home_limits")
    given = given if isinstance(given, dict) else {}
    out = dict(LIMITS)
    for key, default in LIMITS.items():
        value = given.get(key, default)
        if isinstance(default, bool):
            out[key] = bool(value)
        elif isinstance(value, (int, float)) and value is not True:  # false is 0, which is off; true is the default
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
    """A watch for the session that is home now is looking, and the Claude Code it would wake still runs."""
    seen = read(WATCH)
    return bool(seen.get("pid")) and seen.get("session") == read(MARK).get("session") and running(seen.get("claude") or seen["pid"]) \
        and (now or time.time()) - float(seen.get("at") or 0) < max(ALIVE, 2 * float(seen.get("every") or 0)) and running(seen["pid"])


def ended() -> datetime | None:
    """When the last watch last looked, for the watchdog; None where none has run."""
    at = read(WATCH).get("at")
    return datetime.fromtimestamp(float(at)) if at else None


def active() -> list[dict]:
    """The open threads that someone other than the principal can move."""
    return [t for t in memory.threads() if memory.is_open(t) and not waits(t)]


def waits(thread: dict) -> bool:
    """Only the principal can move it, as memory.status reads a thread's state."""
    return str(thread.get("state", "")).startswith("waiting") or thread.get("state") in WAITING


def needed() -> bool:
    """Something is left that a watch must look for: an open thread, one that waits on the principal too (they may answer it in
    its own session, and calls are refused and routines late whatever waits), a time home set, or a home large enough to be told
    to clear when it is quiet."""
    if any(memory.is_open(t) for t in memory.threads()):
        return True
    limit = limits()
    return bool(limit["watch"] and (times() or (limit["fresh"] and limit["rest"] and context(home(sessions()).get("transcript") or "") > limit["fresh"])))


def restarts(live: dict) -> dict[str, tuple[dict, str]]:
    """Each open thread's session that cleared where a stage of its work ended and has done nothing since: its thread, and
    what to send it. A thread that waits on the principal counts too: nothing else would start its session again."""
    from . import stage
    if not stage.FOLDER.is_dir():
        return {}
    out = {}
    for t in memory.threads():
        s = live.get(str(t.get("session") or "")) if memory.is_open(t) else None
        again = stage.cleared(t["session"], s) if s and s["status"] in RESTING else ""
        if again:
            out[t["session"]] = (t, again)
    return out


def sessions() -> dict[str, dict]:
    """Each session Claude Code runs here, by both its ids: its status, since when, and when it last wrote (seconds)."""
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    out: dict[str, dict] = {}
    for file in (config / "sessions").glob("*.json"):
        seen = read(file)
        if not seen.get("sessionId") or not running(seen.get("pid")):
            continue
        since = float(seen.get("statusUpdatedAt") or seen.get("updatedAt") or 0) / 1000
        wrote, path = max(((p.stat().st_mtime, str(p)) for p in (config / "projects").glob(f"*/{seen['sessionId']}.jsonl")), default=(since, ""))
        found = {"id": seen["sessionId"], "status": str(seen.get("status") or ""), "since": since, "wrote": max(since, wrote), "transcript": path, "pid": int(seen["pid"]),
                 "for": str(seen.get("waitingFor") or ""), "name": seen.get("name"), "host": str(seen.get("hostSessionId") or "")}
        for key in (seen["sessionId"], seen.get("hostSessionId")):
            if key and (key not in out or out[key]["since"] < since):
                out[key] = found
    return out


def home(live: dict[str, dict]) -> dict:
    mark = read(MARK)
    return live.get(mark.get("session") or "") or live.get(mark.get("host") or "") or {}


def broke(s: dict) -> bool:
    """A resting session's last turn stopped on an error (a usage limit, a server fault), which the app passes on to nobody."""
    return bool(next(answers(s["transcript"], 256_000), {}).get("isApiErrorMessage"))


def hangs(s: dict, stuck: float, now: float) -> bool:
    """Busy, and it has written nothing for this many minutes (0 switches that off)."""
    return bool(stuck) and s.get("status") == "busy" and (now - s["wrote"]) / 60 >= stuck


def agents_at_work(s: dict, stuck: float, now: float) -> bool:
    """While a session waits on its own agents, only they write."""
    return bool(s["transcript"]) and any((now - p.stat().st_mtime) / 60 < stuck
                                         for p in Path(s["transcript"]).with_suffix("").glob("subagents/*.jsonl"))


def clock(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%H:%M}"


def state(one: str, live: dict, here: dict, limit: dict, now: float, thread: dict | None) -> tuple[str, str] | None:
    """What is wrong with a thread's session: its own (the thread is given), or another its note names, which may well have
    finished. One that waits on the principal may rest or be gone, but home hears once that it ended a turn: they answered it
    there, and the app sends home no note of a turn they drive. One archived while its thread stays open (a release that is
    watched) may be gone. The principal sees the end of a turn in a conversation they started themselves."""
    own = bool(thread) and not waits(thread)
    noted = bool(thread) and not memory.started_by_principal(thread)
    s = live.get(one)
    if not s:  # with no note of any session, this Claude Code keeps none
        return ("gone", "its session is not running, and its thread is open.") if own and live and thread.get("archive") != "done" else None
    rested, since = (now - s["since"]) / 60, f"{s['since']:.0f}"
    if s["status"] in RESTING:
        if rested >= MISSED and broke(s):
            return f"broke {since}", f"its last turn stopped on an error at {clock(s['since'])}."
        if noted and s["status"] == "idle" and rested >= MISSED and here.get("wrote", now) < s["since"]:
            return f"missed {since}", f"it ended its turn at {clock(s['since'])} and home has done nothing since."
        if own and limit["quiet"] and rested >= limit["quiet"]:
            return f"quiet {since}", f"idle since {clock(s['since'])}, and its thread is open."
    elif hangs(s, limit["stuck"], now) and not agents_at_work(s, limit["stuck"], now):
        return f"stuck {s['wrote']:.0f}", f"busy, but it has written nothing since {clock(s['wrote'])}."
    elif s["status"] == "waiting" and rested >= 2:
        return f"asks {since}", f"it has waited at a {s['for'] or 'prompt'} since {clock(s['since'])}."
    return None


def look(now: float) -> dict[str, tuple[str, str]]:
    """What needs home now: for each thing, which occurrence of it this is (so it is said once) and the line that says it."""
    out: dict[str, tuple[str, str]] = {}
    limit, live = limits(), sessions()
    here, open_ = home(live), [t for t in memory.threads() if memory.is_open(t)]
    named = {str(t.get("session") or "") for t in open_}  # each is looked at in full for its own thread, whoever else names it
    if here.get("status") in RESTING and (now - here["since"]) / 60 >= MISSED and broke(here):
        out["home"] = (f"broke {here['since']:.0f}", f"Your own last turn stopped on an error at {clock(here['since'])}: carry on from where it was.")
    for t in open_:
        session = str(t.get("session") or "")
        name = f"{t['id']} {str(t.get('title', ''))[:70]}"
        others = {i for i in LOCAL.findall(str(t.get("note") or "")) if i in live} - named
        named |= others
        if session.startswith("cli:"):  # a command the principal typed: the app's session is followed, a terminal's is theirs
            session = (live.get(session[4:]) or {}).get("host") or ""
        own = [session] if session.startswith("local_") else []
        for one in own + sorted(others):
            if live.get(one, {}) is here:
                continue
            found = state(one, live, here, limit, now, t if one == session else None)
            if found:
                out[one] = (found[0], f"{name} ({one}): {found[1]}")
    for one, (t, again) in restarts(live).items():  # in place of anything else said of it
        out[one] = (f"cleared {live[one]['id']}", f"{t['id']} {str(t.get('title', ''))[:70]} ({one}): {again}")
    from . import homesession
    count, newest = homesession.untold_blocks()
    if count:
        out["blocks"] = (newest, f"{count} call{'' if count == 1 else 's'} refused by Claude Code's auto mode: a `Check-in:` log line prints each.")
    due = memory.due()
    if due:  # said only when home is doing nothing else, but known to hold meanwhile, so it is not new each time home rests
        ids = " ".join(sorted(str(t["session"]) for t in due))
        rests = (now - here.get("wrote", now)) / 60 >= RESTS
        out["listed"] = (ids, f"Finished and still listed: {ids}. Sweep." if rests else "")
    try:
        from . import routines
        for line in routines.late(cached=True):
            out[f"late {line.split()[0]}"] = ("late", line)
    except Exception:  # noqa: BLE001 - the rest is watched whatever the routines can say
        pass
    rested = (now - here["since"]) / 60 if here.get("status") in RESTING else 0
    if limit["fresh"] and limit["rest"] and here.get("transcript") and limit["rest"] <= rested < limit["rest"] + LAPSES \
            and context(here["transcript"]) > limit["fresh"]:
        out["clear"] = (f"{here['since']:.0f}", f"You have been quiet since {clock(here['since'])} with {context(here['transcript']):,} tokens of context, and the "
                        "prompt cache is about to lapse: clear now, while it is cheap (sessions skill, Home's context). Pass on first any answer of the "
                        "principal's that a session still waits for. `midway restart handover` writes the hand-over.")
    for at in times():
        if now >= at:
            out[f"until {at:.0f}"] = ("due", f"It is {clock(at)}, a time you set.")
    return out


def times() -> list[float]:
    """The times home set with --until that it has not been told have come; kept in the file, so a clear loses none."""
    kept = read(WATCH).get("until")
    return sorted(float(t) for t in kept) if isinstance(kept, list) else []


def new(now: float, by: str) -> list[str]:
    """The lines to say now to this home, noted as said: each once, then again while it holds after a wait that doubles, and at
    once to a home that was cleared since it was told. What no longer holds is forgotten, so it is said if it comes back."""
    found, told, fresh, kept = look(now), read(WATCH).get("told"), [], {}
    told = told if isinstance(told, dict) else {}
    for key, (which, line) in found.items():
        before = told.get(key) if isinstance(told.get(key), dict) else {}
        same = before.get("which") == which and before.get("by") == by
        times_said = int(before.get("times") or 0) if same else 0
        if line and (not times_said or now - float(before.get("at") or 0) >= AGAIN * 2 ** (times_said - 1)):
            fresh.append(line)
            kept[key] = {"which": which, "at": now, "by": by, "times": times_said + 1}
        elif before:
            kept[key] = before
    note(told=kept, until=[t for t in times() if t > now])
    return fresh


def moment(text: str, now: datetime | None = None) -> float:
    """HH:MM as the next such time, or the last one when it is under an hour gone (yesterday's too, just after midnight): it has come."""
    now = now or datetime.now()
    try:
        at = now.replace(hour=int(text.split(":")[0]), minute=int(text.split(":")[1]), second=0, microsecond=0)
    except (ValueError, IndexError):
        raise SystemExit(f"{text} is not a time: give --until HH:MM.") from None
    return next(t for t in (at - timedelta(days=1), at, at + timedelta(days=1)) if t > now - timedelta(hours=1)).timestamp()


def command() -> str:
    from .launcher import command as launcher
    return f"{launcher()} home wait"


def wait(until: str | None, every: int, once: bool) -> None:
    from . import homesession
    home_id, pid = homesession.home_session(), os.getpid()
    if os.environ.get("CLAUDE_CODE_SESSION_ID", home_id) != home_id:  # nor may it use up what home should be told
        raise SystemExit("This session is not home, and only home is watched for: `midway home mark` makes it home.")
    if until:
        note(until=sorted({*times(), moment(until)}))
    if once:
        print("\n".join(new(time.time(), home_id)))
        return
    if alive():
        print("The home watch is already running" + (f", and ends at {until} too" if until else "") + ". Nothing to act on.")
        return
    claude = home(sessions()).get("pid") or pid
    note(session=home_id, pid=pid, claude=claude, at=time.time(), every=max(1, every))
    faults = 0
    while homesession.home_session() == home_id and read(WATCH).get("pid") == pid:
        if not running(claude):  # nobody is left to wake, so nothing is noted as said
            return
        try:
            lines = new(time.time(), home_id)
            faults = 0
        except Exception as e:  # noqa: BLE001 - a file read as it changes is read again at the next look; ending would wake home for nothing
            faults, lines = faults + 1, []
            if faults >= FAULTS:
                print(f"Home watch: it could not look {FAULTS} times running ({e!r}). Find why, then watch again: `{command()}` in the background.")
                return
        if lines:
            note(pid=0, at=time.time())
            print("\n".join(["Home watch: this needs you.", *(f"- {line}" for line in lines),
                             f"Act on these only, then watch again: `{command()}` in the background (--until HH:MM for a time you must act at)."]))
            return
        note(at=time.time())
        time.sleep(max(1, every))
    print("This watch has ended: another session is home, or another watch runs. Nothing to act on.")


# ----- home's context -----

def answers(transcript: str, tail: int = TAIL):
    """The session's own answers, the newest first, from the end of its transcript; none when it cannot be read."""
    try:
        with open(transcript, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - tail))
            lines = fh.read().splitlines()
    except (OSError, TypeError):
        return
    for line in reversed(lines):
        if b'"assistant"' not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "assistant" and not entry.get("isSidechain"):
            yield entry


def context(transcript: str) -> int:
    """The tokens of the session's last request; 0 when they cannot be read."""
    for entry in answers(transcript):
        try:
            use = entry["message"]["usage"]
            total = sum(int(use.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
        if total:
            return total
    return 0
