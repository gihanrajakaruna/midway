"""A work session clears where a stage of its work ends, and starts again from its run record.

Every call a session makes reads its whole context again, so what it read to build a change is paid for all through the
release of it. Where `midway merge` or `midway change close` ends a stage, it is noted here for the session that ran it; at
that session's next end of turn, if its context is past the limit and a run record holds its work, the rule hook holds the
turn once and says how to clear. It never asks twice for one stage, and never in the middle of one: a release under way has
no mark. A session that cleared wakes nobody, so the home watch (homewatch.py) sees it has done nothing since and tells home
to start it again. Settings "stage_clear": 220000 (tokens; false switches it off). Standard library only, as the hook loads it.
"""
from __future__ import annotations

import json
import os
import re
import time

from . import homewatch, memory
from .home import HOME, settings

FOLDER = HOME / "cache" / "stages"
LIMIT = 220000
KEPT = 30 * 86400  # seconds a note is kept

CLEAR = ("Midway: {what} ends a stage, and this session holds {now:,} tokens, which every further call reads again. What comes next "
         "is cheaper, and no less safe, from the run record. If work is left here: 1. `midway record add {record} state -` with the heads, links, "
         "approvals and open instructions (the principal's in their exact words), what you wait for and the next step. 2. `clear_session` on \"self\", then "
         "end the turn with your report; home is told to start you again from the record. A clear stops this session's background commands, so "
         "wait for one that still matters first. If nothing is left to do here, a deploy is under way, the principal is talking to you in this session, or the "
         "clear is refused, just end the turn: you are asked once.")


def limit() -> int:
    given = settings().get("stage_clear", LIMIT)
    return int(given) if isinstance(given, (int, float)) and given is not True else LIMIT


def file(host: str):
    return FOLDER / f"{re.sub(r'[^A-Za-z0-9_-]', '_', host)[:120]}.json"


def ended(what: str) -> None:
    """This shell's session ended a stage of its work. Only a session of the desktop app can be cleared and started again."""
    session, host = os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")
    if not session or not host:
        return
    try:
        FOLDER.mkdir(parents=True, exist_ok=True)
        for old in FOLDER.glob("*.json"):
            if time.time() - old.stat().st_mtime > KEPT:
                old.unlink()
        file(host).write_text(json.dumps({"session": session, "host": host, "what": what}), encoding="utf-8")
    except OSError:  # the stage has ended whatever can be noted
        pass


def hold(event: dict, record: str) -> str:
    """Why this end of turn is held, once, or ""."""
    session = str(event.get("session_id") or "")
    for noted in FOLDER.glob("*.json"):
        seen = homewatch.read(noted)
        if seen.get("session") != session or seen.get("record"):
            continue
        now = homewatch.context(str(event.get("transcript_path") or ""))
        followed = any(memory.is_open(t) and t.get("session") == (seen.get("host") or noted.stem) for t in memory.threads())
        if not limit() or not record or not followed or now <= limit():  # with no thread of its open, nobody would start it again
            noted.unlink()
            return ""
        noted.write_text(json.dumps({**seen, "record": record}), encoding="utf-8")
        return CLEAR.format(what=seen.get("what") or "This", now=now, record=record)
    return ""


def cleared(host: str, s: dict) -> str:
    """What home sends a session that cleared after a stage and has done nothing since, or ""."""
    seen = homewatch.read(file(host))
    if not seen.get("record") or not s.get("id") or s["id"] == seen.get("session") or homewatch.context(s.get("transcript") or ""):
        return ""
    return (f"it cleared after {seen.get('what')}. Send it: \"Carry on from your run record: `midway record bind {seen['record']}` as a call "
            f"of its own, then `midway record show {seen['record']}`, and take the next step its last state line names.\"")
