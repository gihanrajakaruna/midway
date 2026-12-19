"""What a compaction keeps, clearing the orchestrator's home session (when it is quiet or full, or to load a new version) with
a hand-over written by script, and making sure it comes back, and a watchdog for a home that has stalled.

Claude Code compacts a session's context by itself when it fills: the compaction hooks tell the summary what a hand-over
would keep, and name the open work after it. Home is cleared before that, when it is quiet or at its limit (homewatch.py), and to load a new
version of the plugin. A wake-up set inside a session dies with it, so a home that clears is brought back by a one-time scheduled
task of the desktop app, and one that stops checking in (Claude Code restarted, say) by an hourly one. Neither judges
by how home looks: both read the state file in the Midway home (`restart/state`), which says `ARMED <time>` once home
has armed its restart and `RUNNING <time>` once it has picked up, and the watchdog also reads the open threads, the home
watch's last look and the `Check-in:` lines of the orchestrator's log. The tasks start with no context, so their prompts are printed here, filled
in from the ontology and the launcher, for the orchestrator to give the scheduled-task tools."""
from __future__ import annotations

import json
import os
import re
import subprocess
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


WORDS = 12_000  # characters of the principal's own messages the hand-over holds, the newest kept
SHORT = 600  # characters of a message of theirs that is kept whatever the budget: an instruction is short, a pasted page is not
IGNORED = "restart/handover.md*"  # the hand-over quotes the principal word for word, so the Midway home's git keeps none of it
LAST = 2_500  # characters of each of home's last replies, which hold the questions it asked


def said(transcript: str) -> tuple[list[tuple[str, str]], list[str]]:
    """From a session's transcript: what the principal wrote in it, each with its time, and the session's last replies.
    Claude Code marks whose each message is; where it marks none, the home check's reading of how a message starts decides."""
    from . import homecheck
    marks, found, replies, asked = False, [], [], set()  # found: (time, text, whether Claude Code marked it, or it answers a card)
    theirs = False  # whether the turn under way is one the principal began, whose replies are to them
    try:
        with open(transcript, encoding="utf-8", errors="replace") as fh:
            lines = list(fh)
    except (OSError, TypeError):
        return [], []
    for line in lines:
        try:
            entry = json.loads(line)
            message, queued = entry.get("message") or {}, entry.get("attachment") or {}
            content = queued.get("prompt") if queued.get("type") == "queued_command" else message.get("content")
        except (ValueError, AttributeError):
            continue
        if entry.get("isSidechain") or not content:
            continue
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else [b for b in content if isinstance(b, dict)]
        text = "\n".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text").strip()
        if entry.get("type") == "assistant":
            asked |= {b.get("id") for b in blocks if b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion"}
            if text:
                replies.append((text, theirs))
            continue
        if entry.get("type") not in ("user", "attachment"):
            continue
        answers = [  # a card that was refused has an error, whose words are no one's
            b.get("content") for b in blocks if b.get("type") == "tool_result" and b.get("tool_use_id") in asked and not b.get("is_error")]
        if answers:  # the principal's answer to a question card
            text = "\n".join(a if isinstance(a, str) else " ".join(str(x.get("text") or "") for x in a or [] if isinstance(x, dict)) for a in answers)
        origin = entry.get("origin") or queued.get("origin")
        kind = origin.get("kind") if isinstance(origin, dict) else origin
        marks = marks or bool(kind)  # this Claude Code marks them, so one with no mark is its own
        text = homecheck.REMINDERS.sub("", text).strip()
        try:
            at = datetime.fromisoformat(str(entry.get("timestamp")).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
        except ValueError:
            at = "?"
        if entry.get("isCompactSummary") or text.startswith(("[Request interrupted", "<local-command-", "<command-name>")):
            continue  # Claude Code's own words: a compaction's summary, an interruption, a typed command's echo
        if text and (kind == "human" or answers):
            found.append((at, text, "card" if answers else "marked"))
            theirs = True
        elif text and not kind and not entry.get("isMeta") and homecheck.principals(text):
            found.append((at, text, "guessed"))
            theirs = True
        elif text and entry.get("type") == "user" and not entry.get("isMeta") and not any(b.get("type") == "tool_result" for b in blocks):  # a skill's text is meta
            theirs = False  # a turn a session's note or a wake-up began is not the principal's; one that arrives in their turn (an attachment) leaves it theirs
    kept = [(at, text) for at, text, how in found if how != "guessed" or not marks]
    return kept, ([r for r, to in replies if to] or [r for r, _ in replies])[-2:]


def handover(own: str) -> str:
    """Write the hand-over: what Midway can read by itself, and what only home knows (`own`)."""
    from . import homewatch
    if not own.strip():
        sys.exit("Give what only you know on stdin, in a few lines: the principal's earlier instructions and approvals that are still open, in their "
                 "exact words; each head, gate and check in play; who waits on you and for what; what is only claimed; the next step. "
                 "The principal's messages since the last clear, your last replies, the threads and the log are added for you.")
    live = homewatch.sessions()
    here = homewatch.home(live)
    theirs, replies = said(here.get("transcript") or "")
    kept, size = [], 0
    for at, text in reversed(theirs):  # the newest first; a short one is kept however long the others were
        if kept and size + len(text) > (WORDS if len(text) > SHORT else 3 * WORDS):
            continue
        kept.append(f"- {at}: \"{text}\"")
        size += len(text)
    left = len(theirs) - len(kept)
    threads = [f"- {t['id']} [{t.get('state', 'open')}] {t.get('title', '')} · {t.get('session') or 'no session'}"
               + (f" ({live[t['session']]['status']})" if t.get("session") in live else "") + (f"\n  {t['note']}" if t.get("note") else "")
               for t in memory.threads() if memory.is_open(t)]
    parts = [f"# Hand-over, written {datetime.now():%Y-%m-%d %H:%M}", "## What only you knew\n" + own.strip(),
             "## The principal's messages since the last clear, in their exact words\n" + ("\n".join(reversed(kept)) or (
                 "None." if here.get("transcript") else "Home's transcript could not be read: what they asked is only in the part above."))
             + (f"\n{left} earlier one{'' if left == 1 else 's'} left out: {here['transcript']}" if left else ""),
             "## Your last replies, with what they asked the principal\n" + ("\n---\n".join(r[-LAST:] for r in replies) or "None."),
             "## Open threads\n" + ("\n".join(threads) or "None."),
             "## Your log, the last day\n" + ("\n".join(f"- {line}" for line in memory.recent(24)[-40:]) or "Nothing.")]
    from .org import SECRET  # it finds where a secret starts: what follows it, to the next space or the key's end, goes too
    whole = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY[A-Z ]*-----.*?(?:-----END [A-Z ]*PRIVATE KEY[A-Z ]*-----|\Z)|(?:" + SECRET.pattern + r")[^\s\"'`<>]*", re.S)
    parts = [whole.sub("[a secret, left out]", p) for p in parts]
    from . import starts  # a start put off to the principal's next message is kept as due, so the next home is held to it
    flagged = starts.flag(own)
    if flagged:
        print(flagged)
    ignore = HOME / ".gitignore"
    try:
        if (HOME / ".git").exists():
            if IGNORED not in (ignore.read_text(encoding="utf-8") if ignore.exists() else "").split():
                with ignore.open("a", encoding="utf-8") as fh:
                    fh.write(f"{IGNORED}\n")
            # a home that kept an earlier hand-over keeps it no longer, from its next commit on
            subprocess.run(["git", "rm", "--cached", "-q", "--ignore-unmatch", "--", "restart/handover.md", "restart/handover.md.prev"],
                           cwd=HOME, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass  # a home with no .gitignore yet gets one with the line when the ontology first saves
    FOLDER.mkdir(parents=True, exist_ok=True)
    if HANDOVER.exists():
        HANDOVER.replace(HANDOVER.with_name("handover.md.prev"))
    HANDOVER.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return (f"Hand-over written: {HANDOVER} ({len(kept)} message{'' if len(kept) == 1 else 's'} of the principal's{f', {left} older left out' if left else ''}, "
            f"{len(threads)} open threads). Do not read it back. Next: `midway restart arm`.")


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


def forget_prompt_rules(session: str) -> None:
    """Takes the rules said with prompts out of what hooks/rule-hook notes as heard in this session; those beside a tool call or
    a failure keep their times, as they wait the same minutes whatever the context holds."""
    import fcntl
    shown = HOME / "cache" / "rules-shown"
    file = shown / (re.sub(r"[^A-Za-z0-9_-]", "_", session)[:120] + ".json")
    if not file.exists():
        return
    with (shown / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        heard = json.loads(file.read_text(encoding="utf-8"))
        kept = {k: v for k, v in heard.items() if not k.startswith("prompt ")}
        tmp = file.with_name(file.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
        tmp.replace(file)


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
    if session:  # the rules it heard with prompts may be gone from its context, so hooks/rule-hook says them again
        try:
            forget_prompt_rules(session)
        except Exception:  # noqa: BLE001
            pass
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
    if args.restart == "handover":
        print(handover("" if sys.stdin.isatty() else sys.stdin.read()))
    elif args.restart == "arm":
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
