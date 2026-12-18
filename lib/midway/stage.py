"""A work session clears where a stage of its work ends, and starts again from its run record.

Every call a session makes reads its whole context again, so what it read to build a change is paid for all through the
release of it. Where `midway merge`, `midway change close` or `midway ready` ends a stage, it is noted here for the session that ran it; at
that session's next end of turn, if its context is past the limit and a run record holds its work, the rule hook holds the
turn once and says how to clear. It never asks twice for one stage, nor while the record's contract is red, nor where nothing
would start the session again: an open thread must be its own and a home watch must be looking. Only the clear the session
then makes itself counts, so one made later, for another reason, starts nothing. Session start binds a session that cleared to its record again and names it, so it knows its work whatever reaches it
first; and since it wakes nobody, the home watch (homewatch.py) tells home to start it when nothing has. Settings "review_clear": 0
(tokens past which a head made ready for review asks the clear: 0 is every head, so each round of fixes starts fresh; false
switches it off) and "stage_clear": 220000 (the same for a merge or a closed change). Standard library only, as the hook loads it.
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
REVIEW = 0  # a head made ready for review: each round of fixes starts fresh, whatever the session's size
KEPT = 30 * 86400  # seconds a note is kept

CLEAR = ("Midway: {what} ends a stage, and this session holds {now:,} tokens, which every further call reads again. {why} If work is left here: 1. `midway record add {record} state -` with the heads, links, "
         "approvals and open instructions (the principal's in their exact words), what you wait for and the next step. 2. `clear_session` on \"self\", then "
         "end the turn with your report; you are then started again with the record named. A clear stops this session's background commands, so "
         "wait in this turn for one that still matters first: a turn that ends without the clear lets the ask go. If nothing is left to do here, a deploy is under way, an approval the principal gave in this session is still to be used, the principal is talking to you in this session, or the "
         "clear is refused, just end the turn: you are asked once.")


WHY = {False: "What comes next is cheaper, and no less safe, from the run record.",
       True: "The next round of fixes starts fresh, from the run record."}


def limit(review: bool = False) -> int | None:
    """Tokens past which the stage asks the clear (0: always), or None where the install switched it off."""
    key, default = ("review_clear", REVIEW) if review else ("stage_clear", LIMIT)
    given = settings().get(key, default)
    if given is False or (not review and given == 0):  # stage_clear 0 has always switched the merge's clear off
        return None
    return max(0, int(given)) if isinstance(given, (int, float)) and given is not True else default


def file(host: str):
    return FOLDER / f"{re.sub(r'[^A-Za-z0-9_-]', '_', host)[:120]}.json"


def ended(what: str, review: bool = False) -> None:
    """This shell's session ended a stage of its work (`review`: it made a head ready for review). Only a session of the desktop
    app can be cleared and started again."""
    session, host = os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")
    if not session or not host:
        return
    try:
        FOLDER.mkdir(parents=True, exist_ok=True)
        for old in FOLDER.glob("*.json"):
            if time.time() - old.stat().st_mtime > KEPT:
                old.unlink()
        seen = homewatch.read(file(host))
        if review and seen.get("review") and seen.get("record") and seen.get("what") == what:
            return  # this stage was asked about already, here or before a clear: `midway ready` run again for its head asks nothing more
        file(host).write_text(json.dumps({"session": session, "host": host, "what": what, "review": review}), encoding="utf-8")
    except OSError:  # the stage has ended whatever can be noted
        pass


def hold(event: dict, record: str) -> str:
    """Why this end of turn is held, once, or ""."""
    session = str(event.get("session_id") or "")
    for noted in FOLDER.glob("*.json"):
        seen = homewatch.read(noted)
        if seen.get("session") != session:
            continue
        if seen.get("record"):  # held before: a turn that ends without its clear has let the ask go
            if not seen.get("clearing") and not seen.get("spent"):
                noted.write_text(json.dumps({**seen, "spent": True}), encoding="utf-8")
            continue
        now = homewatch.context(str(event.get("transcript_path") or ""))
        cap, review = limit(bool(seen.get("review"))), bool(seen.get("review"))
        if cap is None or not record or not now or now <= cap or not restarted(str(seen.get("host") or "")):
            noted.unlink()
            return ""
        noted.write_text(json.dumps({**seen, "record": record}), encoding="utf-8")
        return CLEAR.format(what=seen.get("what") or "This", now=now, record=record, why=WHY[review])
    return ""


def restarted(host: str) -> bool:
    """Something would start this session again once it has cleared: the home watch, which follows the open threads."""
    return homewatch.alive() and any(memory.is_open(t) and t.get("session") == host for t in memory.threads())


def clearing(event: dict) -> None:
    """Notes the clear a session that was asked makes itself, and forgets it for good where the clear fails or a message comes
    first, as `hold` does where the turn ends without it: a clear made after that is for another reason."""
    asks = event.get("hook_event_name") == "PreToolUse"
    for noted in FOLDER.glob("*.json"):
        seen = homewatch.read(noted)
        if seen.get("session") != event.get("session_id") or not seen.get("record") or seen.get("spent"):
            continue
        noted.write_text(json.dumps({**seen, "clearing": True} if asks else {**seen, "clearing": False, "spent": True}), encoding="utf-8")


def again(event: dict) -> str:
    """At session start: what a session that cleared after its stage is told, once, bound to its record again; or ""."""
    host, session = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or "", str(event.get("session_id") or "")
    seen = homewatch.read(file(host)) if host and session and event.get("source") == "clear" else {}
    if not seen.get("clearing") or seen.get("started") or session == seen.get("session"):
        return ""
    from . import records
    with records.bindings() as current:
        current[session] = seen["record"]
    file(host).write_text(json.dumps({**seen, "started": session}), encoding="utf-8")
    return (f"This session cleared after {seen.get('what')}. Its work is in the run record {seen['record']}, which it is bound to again. Before you "
            f"act on any message, run `midway record show {seen['record']}`: its last state line says what is next and what you wait for.\n\n")


def cleared(host: str, s: dict) -> str:
    """What home sends a session that cleared after a stage and has done nothing since, or ""."""
    seen = homewatch.read(file(host))
    if not seen.get("clearing") or not s.get("id") or s["id"] == seen.get("session") or seen.get("started", s["id"]) != s["id"] or homewatch.context(s.get("transcript") or ""):
        return ""
    bind = "" if seen.get("started") else f"`midway record bind {seen['record']}` as a call of its own, then "  # session start did not bind it
    return (f"it cleared after {seen.get('what')} and nothing has started it since. Send it: \"Carry on: {bind}`midway record show {seen['record']}`, then "
            "take the next step its last state line names.\" If that step waits on the principal, leave it until they answer.")
