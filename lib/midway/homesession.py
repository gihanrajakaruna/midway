"""Which session is home, and what each check-in is told.

Home is the session that runs `midway home mark`, `midway restart running` (home's first step after a clear) or a
`Check-in:` log line. Each reads its own session's ids from the environment Claude Code gives its shell
(CLAUDE_CODE_SESSION_ID, and in the desktop app CLAUDE_CODE_HOST_SESSION_ID), so no hook has to watch for it. Session start
leaves the home session out of the folder guard's word about working at the workspace root (folderguard).

A check-in's log line is told, after itself, what it must act on in that check: finished sessions still listed, the
refusals the rule hook kept since the last check-in (each is pushed to the principal at once), and routines past their
deadline.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime

from . import memory
from .home import HOME

CACHE = HOME / "cache"
MARK = CACHE / "home-session.json"  # {"session": Claude Code's id, "host": the desktop app's local_ id, "at"}
BLOCKS = CACHE / "blocks.jsonl"  # written by hooks/rule-hook
BLOCKS_TOLD = CACHE / "blocks-told.json"  # how many of them a check-in has printed
BLOCKS_KEPT = 500  # lines past which a check-in keeps only the newest hundred


def _read(path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def mark() -> str:
    """This shell's session is home. Gives its id, or "" when the shell does not say which session it is."""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    host = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID", "")
    if not (session or host):
        return ""
    _write(MARK, {"session": session or host, **({"host": host} if host else {}),
                  "at": datetime.now().astimezone().isoformat(timespec="minutes")})
    return host or session


def home_session() -> str:
    return str(_read(MARK).get("session") or "")


def is_check_in(text) -> bool:
    """A log line the watchdog counts as a check-in (restart.CHECK_IN): one starting "Check-in"."""
    return str(text or "").lstrip().startswith("Check-in")


def listed() -> str:
    due = memory.due()
    if not due:
        return ""
    return (f"Finished and still listed ({len(due)}): "
            + ", ".join(f"{t['session']} ({t['id']} {t['title'][:60]})" for t in due)
            + ". Archive each now, after `midway memory sweep --live` with the app's own list has settled those already gone.")


def untold_blocks() -> tuple[int, str]:
    """How many refusals no check-in has printed, and which is the newest (a digest: a count alone can stand still while one is
    told and another comes)."""
    try:
        lines = [line for line in BLOCKS.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return 0, ""
    told = int(_read(BLOCKS_TOLD).get("count") or 0)
    count = len(lines) - told if told <= len(lines) else len(lines)
    return count, hashlib.sha256(f"{len(lines)} {lines[-1]}".encode()).hexdigest()[:12] if lines else ""


def new_blocks() -> list[dict]:
    try:
        lines = [json.loads(line) for line in BLOCKS.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return []
    told = int(_read(BLOCKS_TOLD).get("count") or 0)
    new = lines[told:] if told <= len(lines) else lines
    if len(lines) > BLOCKS_KEPT:  # keep the newest only, so the file never grows for good
        kept = lines[-BLOCKS_KEPT // 5:]
        tmp = BLOCKS.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(b, ensure_ascii=False) + "\n" for b in kept), encoding="utf-8")
        tmp.replace(BLOCKS)
        lines = kept
    _write(BLOCKS_TOLD, {"count": len(lines)})
    return new


def check_in() -> str:
    """What the check-in's log line prints after itself; nothing when there is nothing to act on."""
    out = []
    blocks = new_blocks()
    if blocks:
        out.append(f"Refused since the last check-in ({len(blocks)}): push each to the principal now, with its exact text, what it "
                   "stopped and the fix with whose hands it needs; a permission, trust or security change is a script for them "
                   "to run, never run by you.")
        out += [f"- {b.get('at', '?')} {b.get('host') or b.get('session', '?')} in {b.get('cwd', '?')}: {b.get('tool', '?')} "
                f"refused: {b.get('reason', '?')}" + (f" (record {b['record']})" if b.get("record") else "") for b in blocks[-20:]]
    if listed():
        out.append(listed())
    try:
        from . import routines
        out += routines.late(cached=True)
    except Exception:  # noqa: BLE001 - the line is logged whatever the routines can say
        pass
    return "\n".join(out)


def status() -> str:
    marked = _read(MARK)
    out = [f"Home is session {marked.get('host') or marked['session']}, marked {marked.get('at', '?')}." if marked.get("session")
           else "No session is marked as home. In the home session, run `midway home mark` (a check-in marks it too)."]
    out.append(listed() or "No finished session is still listed.")
    return "\n".join(out)


def main(args) -> None:
    if args.action == "mark":
        session = mark()
        if not session:
            raise SystemExit("Not marked: this shell does not say which session it is (no CLAUDE_CODE_SESSION_ID). Run it as a "
                             "shell call of the home session itself.")
        try:  # the sessions skill is what has a session made home, so it holds the skill as it is now
            from . import homecheck
            homecheck.noted(home_session())
        except Exception:  # noqa: BLE001 - home is told to load it again at the principal's next message instead
            pass
        print(f"This session is home ({session}).")
    elif args.action == "wait":
        from . import homewatch
        homewatch.wait(args.until, args.every, args.once)
    elif args.action == "unmark":
        MARK.unlink(missing_ok=True)
        print("No session is marked as home now.")
    elif args.action == "archived":
        if not args.sessions:
            raise SystemExit("Give the session's id: midway home archived local_<id>.")
        settled = memory.settle(set(args.sessions))
        print(f"Settled: {', '.join(settled)}." if settled else "No thread is waiting on one of those sessions.")
    else:
        print(status())
