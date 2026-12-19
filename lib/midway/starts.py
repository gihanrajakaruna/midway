"""Starts that are due: the sessions a piece of work needs that the desktop app would not start where they were asked for.

The app starts a session only in a turn the principal's own words began, or in home's turn a session's report begins right
after one of theirs. It refuses one in any other turn: a background task's end (a CI watch), another session's message, a
wake-up, and every turn of a session another session briefed ("Start sessions only on the user's own words to you here").
So a change's session can never start its reviewers, and on 18 December 2026 a head ready at 17:40 waited all evening on
the principal's next message. What Midway does about it, without asking any session to remember:

- A refused `start_session` (hooks/rule-hook, PostToolUseFailure) is kept here with its whole input, so home can make the same
  call; the session is told to push the principal once and not to message home (a message makes home's turn one the app
  refuses too), and its end of turn is held once until it has pushed. A refused start in home is kept the same way.
- A successful start (PostToolUse) settles what it starts, and a reviewer's start is noted (REVIEWERS), so `midway ready`
  can tell which reviewers stand by: started for the merge request, alive, and asked about no head yet.
- `midway ready` (merges.ready) on a head: where reviewers stand by, the change's session sends them the head (a message
  goes through in any turn), and the next round's are due; where none does, the reviewers are due. A head not ready yet is
  heading to review, so standing-by reviewers are due for it.
- Home is told what is due beside the principal's message and in the turn a session's report begins, and its end of a
  principal's turn is held (homecheck) until it has made each start or dropped it with a reason.
- A note, hand-over or message that puts a start off to the principal's next message is flagged and kept here, and a push or
  question that asks the principal to reply "go" is refused: what is due starts at their next message, whatever it says.

Standard library only, and Python 3.9, as the rule hook is; a fault leaves the session as it was.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .home import HOME

DUE = HOME / "cache" / "starts-due.json"  # {"due": [{"id", "kind", "at", "when", "by", ...}], "next": n}
REVIEWERS = HOME / "cache" / "reviewers.json"  # {local id: {"title", "iids", "text", "at"}}: reviewers started
SAID = HOME / "cache" / "starts-said.json"  # {session: [digest]}: a deferral refused once, which goes through made again
KEPT_DAYS = 7
PROMPT = 20000  # characters of a refused start's brief that are kept
JUST_STARTED = 300  # seconds a reviewer just started stands by before Claude Code's notes of its sessions list it
SEND_HOLDS = 2  # ends of turn a change's session is held for a head it has not sent

# the app's refusal of a start in a turn the principal's words did not begin
REFUSAL = re.compile(r"only on the user['’]s own words|this turn runs an automated event|another session['’]s message", re.I)
REVIEWER = re.compile(r"(re-?)?review(er|ing)?\b", re.I)  # a reviewer's title, as callguard.REVIEWERS
NUMBER = re.compile(r"(?:(?<!\bissue )(?<!\bticket )[!#]|/(?:merge_requests|pull)/|\b(?:MR|PR|merge request|pull request)\s*[!#]?)(\d+)\b", re.I)
COMMIT = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,40}\b")
SESSION_ID = re.compile(r"\b(?:local_)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")  # an id, whose parts are no commits
# a start put off to the principal's next message
WHO = r"(?:\w+['’]s|the principal['’]s|his|her|their|your)"
DEFERS = re.compile(r"\b(?:at|on|with|after|until|in|by)\s+(?:the\s+)?(?:" + WHO + r"\s+)?next\s+(?:message|turn|reply|prompt|word)s?\b|"
                    r"\b(?:when|once|after|as soon as)\s+(?:he|she|they|you|the principal|(?-i:[A-Z][a-z]+))\s+(?:next\s+)?(?:repl(?:y|ies)|writes?|messages?|sends?(?:\s+a\s+message)?|types?|says? go)\b|"
                    r"\breply\w*\s+[\"“'‘*]*go\b", re.I)
STARTING = re.compile(r"\bstart", re.I)
# a request that the principal reply "go"
GO = re.compile(r"\b(?:reply|replies|replying|respond|answer|say|send|type|text)\s+(?:with\s+|me\s+)?"
                r"(?:[\"“'‘*]+go[\"”'’*]+|go(?=\s*(?:[.,;:!?)]|$|\s+(?:to|and|so|if|when|here|now)\b)))|"
                r"\b(?:waiting|wait) (?:for|on) (?:your|a|the) [\"“'‘]?go\b(?![-\w])(?!\s+(?:through|live|ahead))", re.I)

PUSH = ("Midway: {title} could not start {what}: the app starts a session only in a turn your own words begin. It starts at your "
        "next message to your orchestrator, whatever that says; nothing to reply.")
REFUSED = ("Midway: the app refused this start because this turn was not begun by the principal's own words to this session (a "
           "background task's end, another session's message, or the task you were briefed with). Midway has kept the whole call as "
           "{id}, due for home: home makes it at the principal's next message, or in the turn your report begins if that comes right "
           "after one of theirs. So: 1. Do not message home about it (a message makes home's next turn one the app refuses too) and "
           "do not ask the principal to reply \"go\". 2. Push the principal ONE notification, covering every start refused in this "
           "turn, with exactly: \"{push}\" 3. End your turn with your report, saying {id} is due.")
AGAIN = "Midway: this start is kept as {id} as well; it goes in the same one push to the principal."
UNPUSHED = ("Midway: {ids} could not start and {is_are} due for home, and the principal has not been told. Push them ONE notification "
            "now (PushNotification) with exactly: \"{push}\" Then end your turn. Never ask them to reply \"go\".")
ASKS_GO = ("Midway: this asks the principal to reply \"go\". They have a rule against being asked for a go, and nothing waits on it: "
           "a start the app refused is kept as due (`midway starts`) and home makes it at their next message, whatever it says. Say "
           "what is blocked and what starts at their next message, and ask nothing.")
DEFERRED = ("Midway: this puts a start off to the principal's next message. The start the app refused is kept as due already "
            "(`midway starts` lists it) and home is held to it at their next message, and a message from you makes home's next "
            "turn one where the app refuses starts too. End your turn with your report instead. If this message is about something "
            "else, send it again word for word: it goes through.")


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


@contextmanager
def ledger():
    """The starts due, under a lock, saved when the block ends; entries past KEPT_DAYS are dropped."""
    DUE.parent.mkdir(parents=True, exist_ok=True)
    with DUE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = _read(DUE)
        entries = data.get("due") if isinstance(data.get("due"), list) else []
        data["due"] = [e for e in entries if isinstance(e, dict) and time.time() - float(e.get("at") or 0) < KEPT_DAYS * 86400]
        yield data
        _write(DUE, data)


def due() -> list[dict]:
    entries = _read(DUE).get("due")
    return [e for e in entries if isinstance(e, dict) and time.time() - float(e.get("at") or 0) < KEPT_DAYS * 86400] \
        if isinstance(entries, list) else []


def add(kind: str, by: str = "", **fields) -> dict:
    """Keep a start as due: once for each call's title, each merge request's reviewers, or each thread's note."""
    with ledger() as data:
        for e in data["due"]:
            if e.get("kind") != kind:
                continue
            if (kind == "start" and e.get("title") == fields.get("title")) or \
                    (kind in ("review", "standby", "send") and str(e.get("iid")) == str(fields.get("iid"))
                     and (not e.get("project") or not fields.get("project") or e.get("project") == fields.get("project"))) or \
                    (kind == "note" and e.get("thread") and e.get("thread") == fields.get("thread")):
                e.update({k: v for k, v in fields.items() if v not in (None, "")}, at=time.time(), when=f"{datetime.now():%Y-%m-%d %H:%M}")
                if by:
                    e["by"] = by
                return e
        number = int(data.get("next") or 1)
        entry = {"id": f"s-{number}", "kind": kind, "at": time.time(), "when": f"{datetime.now():%Y-%m-%d %H:%M}", "by": by,
                 **{k: v for k, v in fields.items() if v not in (None, "")}}
        data["next"] = number + 1
        data["due"].append(entry)
        return entry


def drop(ident: str, why: str = "") -> dict | None:
    with ledger() as data:
        found = next((e for e in data["due"] if e.get("id") == ident), None)
        data["due"] = [e for e in data["due"] if e.get("id") != ident]
    if found:
        from . import memory
        memory.log(f"Start due {ident} dropped ({describe(found)}): {why or 'no reason given'}")
    return found


def settle_merged(project: str, iid: str) -> None:
    """A merged change needs no more reviewers."""
    with ledger() as data:
        data["due"] = [e for e in data["due"] if not (e.get("kind") in ("review", "standby") and str(e.get("iid")) == str(iid)
                                                      and e.get("project") == project)]


def request(e: dict) -> str:
    return f"{e['project']} {e.get('iid')}" if e.get("project") else f"merge request !{e.get('iid')}"


def describe(e: dict) -> str:
    kind = e.get("kind")
    if kind == "start":
        return f"start_session \"{e.get('title') or '?'}\", refused in {e.get('from') or 'a session'}'s turn; `midway starts show {e['id']}` prints the call to make"
    if kind == "review":
        return (f"fresh reviewers for {request(e)} at {str(e.get('head') or '')[:10]}: `midway ready` passed and no reviewer "
                "stood by; start one for each review account, briefed with this head")
    if kind == "standby":
        return (f"{request(e)} is heading to review and no fresh reviewer stands by for its next head: start one for each "
                "review account, briefed with the merge request, the review account and the run record, to stand by for the head (name no head)")
    if kind == "send":
        return (f"the head {str(e.get('head') or '')[:10]} of {request(e)} is still to be sent to the reviewers standing by: "
                + ", ".join(e.get("to") or []) + " (SendMessage, which goes through in any turn)")
    return f"a start put off to the principal's next message, in {e.get('thread') or 'a note'}: \"{str(e.get('text') or '')[:200]}\""


# ----- calls to start_session -----

def _words(args: dict) -> str:
    return f"{args.get('title') or ''}\n{args.get('prompt') or ''}"


def _names(text: str, iid, project: str = "") -> bool:
    """The text names this merge request: its number, and the project's last part where the text names any project at all."""
    if str(iid) not in {m.group(1) for m in NUMBER.finditer(text)}:
        return False
    tail = project.rstrip("/").rsplit("/", 1)[-1].lower()
    return not tail or tail in text.lower() or "/" not in text


def started(event: dict) -> None:
    """A start went through. A reviewer's start is noted for `midway ready` first. Then it settles the kept call of the same title,
    the reviewers due for a head it is briefed with, and the standing-by reviewers due for a merge request it names with no head
    at all. A reviewer briefed with a head takes that head, so the next round's standing-by reviewers are due unless some stand by."""
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    said = json.dumps(event.get("tool_response") or "")
    found = re.search(r"\blocal_[\w-]+", said)
    title, text = str(args.get("title") or ""), _words(args)
    plain = SESSION_ID.sub("", text)
    headed = bool(COMMIT.search(plain))
    reviewer = bool(REVIEWER.match(title))
    if found and reviewer:  # noted by its local_ id, as Claude Code's notes of its sessions have it
        noted = _read(REVIEWERS)
        noted[found.group(0)] = {"title": title, "iids": sorted({m.group(1) for m in NUMBER.finditer(text)}), "text": text[:4000],
                                 "headed": headed, "at": time.time()}
        _write(REVIEWERS, dict(sorted(noted.items(), key=lambda x: x[1].get("at", 0))[-200:]))
    next_round = []  # (project, iid) whose reviewers this start gave a head
    with ledger() as data:
        kept = []
        for e in data["due"]:
            kind, project = e.get("kind"), str(e.get("project") or "")
            if kind == "start" and e.get("title") == title:
                continue
            if kind == "review" and _names(text, e.get("iid"), project) and str(e.get("head") or "")[:8] in plain.lower():
                next_round.append((project, str(e.get("iid"))))
                continue
            if kind == "standby" and not headed and _names(text, e.get("iid"), project):
                continue
            if kind == "note" and any(_names(text, n) for n in {m.group(1) for m in NUMBER.finditer(str(e.get("text") or ""))}):
                continue
            kept.append(e)
        data["due"] = kept
    if reviewer and headed:
        next_round += [("", n) for n in {m.group(1) for m in NUMBER.finditer(text)} if all(n != i for _, i in next_round)]
    for project, iid in next_round:
        if not standing(project, iid):
            add("standby", by="", project=project, iid=iid)


def refused(event: dict, record: str = "") -> str:
    """A start the app refused: kept as due, with what the session is to do now. "" for a start that failed for another reason."""
    reason = str(event.get("error") or event.get("tool_response") or "")
    if not REFUSAL.search(reason):
        return ""
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    session = str(event.get("session_id") or "")
    call = {k: (str(v)[:PROMPT] if k == "prompt" else v) for k, v in args.items()}
    earlier = [e for e in due() if e.get("kind") == "start" and e.get("by") == session and not e.get("pushed")
               and time.time() - float(e.get("at") or 0) < 600 and e.get("title") != args.get("title")]
    try:
        from . import homewatch
        from_title = str(homewatch.sessions().get(session, {}).get("name") or "") or "A session"
    except Exception:  # noqa: BLE001 - a name is only for the push
        from_title = "A session"
    title = str(args.get("title") or "an untitled session")
    entry = add("start", by=session, title=title, call=call, why=" ".join(reason.split())[:300],
                push=PUSH.format(title=from_title, what=f"\"{title}\""), **{"from": from_title})
    with ledger() as data:  # a refusal in a turn home was told to start it counts as tried
        for e in data["due"]:
            if e.get("kind") in ("review", "standby") and _names(_words(args), e.get("iid"), str(e.get("project") or "")):
                e["tried"] = time.time()
            if e.get("id") == entry["id"]:
                e["tried"] = time.time()
    if record:
        with (HOME / "records" / f"{record}.md").open("a", encoding="utf-8") as fh:
            fh.write(f"- {datetime.now():%Y-%m-%d %H:%M} · blocked · refused · [rule hook] The app refused start_session "
                     f"\"{entry['title']}\" in this turn; kept as {entry['id']}, due for home.\n")
    if earlier:
        return AGAIN.format(id=entry["id"])
    return REFUSED.format(id=entry["id"], push=entry["push"])


def unpushed(session: str) -> str:
    """Why this session's end of turn is held once: a start of its own was refused and the principal has not been pushed."""
    with ledger() as data:
        mine = [e for e in data["due"] if e.get("push") and session and e.get("by") == session and not e.get("pushed") and not e.get("held")]
        for e in mine:
            e["held"] = time.time()
    if not mine:
        return ""
    starts = [e for e in mine if e.get("kind") == "start"]
    push = PUSH.format(title=starts[0].get("from") or "A session", what=", ".join(f"\"{e.get('title')}\"" for e in starts)) \
        if len(starts) > 1 else mine[0]["push"]
    return UNPUSHED.format(ids=", ".join(e["id"] for e in mine), is_are="is" if len(mine) == 1 else "are", push=push)


def pushed(session: str) -> None:
    with ledger() as data:
        for e in data["due"]:
            if e.get("by") == session:
                e["pushed"] = time.time()


def sent(event: dict) -> None:
    """A message went through: one naming a head that is to be sent, to a reviewer it is for, counts as sent to that reviewer."""
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    to, message = str(args.get("to") or args.get("session_id") or ""), str(args.get("message") or "").lower()
    if not to or not message:
        return
    with ledger() as data:
        kept = []
        for e in data["due"]:
            if e.get("kind") == "send" and str(e.get("head") or "")[:8] in message:
                ids, titles = list(e.get("to") or []), list(e.get("titles") or [])
                left = [(i, t) for i, t in zip(ids, titles + [""] * len(ids)) if to not in (i, t) and not (t and to.startswith(t))]
                if not left:
                    continue
                e["to"], e["titles"] = [i for i, _ in left], [t for _, t in left]
            kept.append(e)
        data["due"] = kept


def unsent(session: str) -> str:
    """Why this session's end of turn is held: `midway ready` named reviewers standing by for its head, and not every one has it.
    Held SEND_HOLDS times at most; what is left then is home's, which may send it in any turn."""
    with ledger() as data:
        mine = [e for e in data["due"] if e.get("kind") == "send" and session and e.get("by") == session and int(e.get("holds") or 0) < SEND_HOLDS]
        for e in mine:
            e["holds"] = int(e.get("holds") or 0) + 1
    if not mine:
        return ""
    return ("Midway: `midway ready` passed and reviewers stand by, and they do not have the head yet: "
            + "; ".join(f"send {str(e.get('head'))[:10]} of {e.get('project')} {e.get('iid')} to " + ", ".join(e.get("to") or []) for e in mine)
            + ". Send each one the head now with SendMessage, to its local_ id, all in one response, then end your turn.")


def sends() -> str:
    """The heads still to be sent, for home in any turn, since a message needs no turn of the principal's."""
    left = [e for e in due() if e.get("kind") == "send" and int(e.get("holds") or 0) >= SEND_HOLDS]
    return ("Midway, home: a change's session did not send its head to the reviewers standing by; send it yourself now (a message "
            "goes through in any turn):\n" + "\n".join(f"- {e['id']}: {describe(e)}" for e in left)) if left else ""


# ----- what home is told and held to -----

def for_home(note_turn: bool = False) -> str:
    """What is due, for home's turn: the principal's (where a start goes through) or one a session's report begins (where it may)."""
    found = [e for e in due() if not mine_yet(e)]
    if not found:
        return ""
    where = ("A session's report began this turn: right after the principal's own turn the app may start a session here, so make each "
             "start below now; one it refuses stays due for their next message, and you ask them nothing."
             if note_turn else "This is the principal's turn, where the app starts sessions: make each start below in this turn, in "
             "the same response as your reply, before other work.")
    lines = "\n".join(f"- {e['id']}: {describe(e)}" for e in found)
    return (f"Midway, home: {len(found)} start{'' if len(found) == 1 else 's'} due. {where}\n{lines}\nEach start settles its "
            "entry; one no longer needed is dropped with `midway starts drop <id> --why \"<why>\"`.")


def unstarted(since: float) -> list[dict]:
    """What is due and was not tried in home since the principal's message."""
    return [e for e in due() if float(e.get("tried") or 0) < since and not mine_yet(e)]


def mine_yet(e: dict) -> bool:
    """A head the change's session is still being held to send: not home's yet."""
    return e.get("kind") == "send" and int(e.get("holds") or 0) < SEND_HOLDS


def held_text(entries: list[dict]) -> str:
    return ("Midway, home: the principal's turn is the one where the app starts sessions, and these are still due: "
            + "; ".join(f"{e['id']} ({describe(e)})" for e in entries)
            + ". Make each start now, or drop one no longer needed with `midway starts drop <id> --why \"<why>\"`, then end your turn.")


def asks_go(text: str) -> bool:
    return bool(GO.search(text or ""))


def defers(text: str) -> bool:
    text = text or ""
    return bool(STARTING.search(text) and DEFERS.search(text))


def flag(text: str, thread: str = "") -> str:
    """A note or hand-over that puts a start off to the principal's next message: kept as due, and said."""
    if not defers(text):
        return ""
    entry = add("note", text=" ".join(text.split())[:600], thread=thread)
    return (f"Flagged as {entry['id']}: this puts a start off to the principal's next message. Midway keeps it as due and holds home to it "
            "at their next message; they are never asked for a go. Where the start is a review, `midway ready` keeps it for you.")


def said_once(session: str, text: str) -> bool:
    """True the first time this session says this text, so a refusal goes through when the same call is made again."""
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    with ledger():  # its lock
        said = _read(SAID)
        mine = said.get(session) if isinstance(said.get(session), list) else []
        if digest in mine:
            return False
        said[session] = (mine + [digest])[-50:]
        _write(SAID, dict(list(said.items())[-100:]))
    return True


def guard(event: dict, home_session: str) -> str:
    """Why a push, message or question is refused: it asks the principal for a go, or (a session's message) puts a start off to
    their next message. A push from a session clears its unpushed starts."""
    tool = str(event.get("tool_name") or "").rsplit("__", 1)[-1]
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    session = str(event.get("session_id") or "")
    text = "\n".join(_strings(args))
    if asks_go(text):
        return ASKS_GO
    if tool in ("SendMessage", "send_message") and session != home_session and not event.get("agent_id") \
            and defers(str(args.get("message") or "")) and said_once(session, str(args.get("message"))):
        return DEFERRED
    if tool == "PushNotification":
        pushed(session)
    return ""


def _strings(value) -> list[str]:
    """Every string in a call's input, as written."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _strings(v)]
    if isinstance(value, list):
        return [t for v in value for t in _strings(v)]
    return []


def last_said(transcript: str) -> str:
    """The session's last words in its turn, from the end of its transcript."""
    from . import homewatch
    for entry in homewatch.answers(transcript, 256_000):
        content = (entry.get("message") or {}).get("content")
        texts = [b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text"] if isinstance(content, list) else []
        if texts:
            return "\n".join(texts)
    return ""


# ----- reviewers standing by -----

def standing(project: str, iid: str) -> list[tuple[str, str]]:
    """The reviewers started for this merge request that are still running and have been asked about no head: (id, title)."""
    from . import callguard, homewatch
    live = homewatch.sessions()
    out = []
    for ident, r in _read(REVIEWERS).items():
        if not isinstance(r, dict) or r.get("headed") or str(iid) not in (r.get("iids") or []) or not _names(str(r.get("text") or ""), iid, project):
            continue  # one briefed with a head takes that head, though its transcript may not hold the brief yet
        s = live.get(ident)
        if s and s.get("transcript"):
            if not callguard.reviewed(s["transcript"]):
                out.append((ident, str(r.get("title") or ident)))
        elif not r.get("headed") and time.time() - float(r.get("at") or 0) < JUST_STARTED:  # Claude Code has not noted it yet
            out.append((ident, str(r.get("title") or ident)))
    return out


def after_ready(project: str, iid: str, head: str, passed: bool) -> str:
    """What the change's session does once `midway ready` has read its head, and what that leaves due."""
    by = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    waiting = standing(project, iid)
    if not passed:
        if waiting:
            return ""
        entry = add("standby", by=by, project=project, iid=str(iid))
        return (f"No fresh reviewer stands by for {project} {iid}, which is heading to review: Midway keeps that as {entry['id']}, and home "
                "starts them, to stand by, at the principal's next message. Do not message home about it.")
    if waiting:
        add("standby", by=by, project=project, iid=str(iid))  # these take this head: the next round's are due
        add("send", by=by, project=project, iid=str(iid), head=head, to=[i for i, _ in waiting], titles=[t for _, t in waiting])
        return ("Reviewers stand by for it: " + ", ".join(f"{t} ({i})" for i, t in waiting)
                + f". Send each of them this head ({head[:10]}) now with SendMessage, to its local_ id, all in one response; a message goes "
                "through in any turn. Midway holds your end of turn until each has it.")
    push = (f"Midway: {project} {iid} at {head[:10]} is ready for review, and its reviewers can start only in a turn your own words "
            "begin. They start at your next message to your orchestrator, whatever it says; nothing to reply.")
    entry = add("review", by=by, project=project, iid=str(iid), head=head, push=push if by else "")
    return (f"No fresh reviewer stands by for {project} {iid}. Where the principal's own message to this session began this turn, start "
            f"them now (start_session). Anywhere else the app refuses a start, so Midway keeps them as {entry['id']}, due for home, which "
            "makes them at the principal's next message and is held until it does. Do not message home to ask for it (a message makes "
            f"home's next turn one the app refuses too). Push the principal ONE notification with exactly: \"{push}\"")
