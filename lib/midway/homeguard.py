"""The home guard: in the orchestrator's home session, notice work that belongs in a session of its own, and count the
finished sessions that are still listed.

Home works with the principal: it answers them, starts a session for each piece of work, follows those sessions and
archives them when they finish (sessions skill, Home). Words alone did not hold that: a look-up grows into the work,
the principal's next message waits behind it, and finished sessions stay listed. So three hooks watch, and none of them
ever refuses a call:

- Before every tool call (PreToolUse): in the session marked as home, a call that is work is counted for the turn. Work
  is an edit outside home's own folders (the Midway home, the plugin, the scratchpad and temporary folders), a shell
  command other than Midway's own, a read of a file or the web, a tool of a connector the ontology names for one of
  the organisation's systems, and a subagent it starts (one call: the monitor a check-in dispatches fits the
  allowance). Home's own tools are never counted: the app's session and scheduling tools, `midway know`, `memory`,
  `record`, `restart`, `watchdog`, `change` and the like, and skills. Past the allowance (settings
  `home_guard.calls`, five a turn by default), and at the first edit, the hook adds a notice to the model's context
  beside the tool's result: answer the principal, hand the rest to a session. It comes back as the work goes on, at
  twice the count each time, and a turn that was told is written to the orchestrator's log when it ends.
- On every prompt (UserPromptSubmit): in home, a short reminder rides with the prompt: the reply comes before any tool
  call, and work goes to its own sessions.
- After a session is archived (PostToolUse on the app's `archive_session`): the thread of that session is settled. A
  thread closed while its session is still listed is due, and each check-in's log line prints what is due and what home
  did itself since the last one.

Which session is home: the one whose shell call runs `midway home mark`, `midway restart running` (home's first step
after a clear, when it is a new session) or `midway memory log "Check-in: ..."` (only home checks in). The hook sees
that command with the session's id, which no command can read for itself. The calls a subagent makes are never
counted, in home or anywhere.

Two hooks can run at once for calls made together, so a count can come out one short; the guard informs, it does not
meter. It fails open: an event it cannot read, or a file it cannot write, changes nothing for the session.
"""
import json
import os
import re
import shlex
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from . import memory
from .home import HOME, ROOT

CACHE = HOME / "cache"
MARK = CACHE / "home-session.json"  # which session is home: {"session", "at", "seen", "effort"}
TURN = CACHE / "home-turn.json"  # this turn's count of work in home
NOTED = CACHE / "home-guard.json"  # the connectors of the organisation's systems, noted at session start
DEFAULTS = {"calls": 5, "servers": [], "off": False}

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.S | re.M)
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READS = {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch"}
AGENTS = {"Agent", "Task"}
# Midway's own commands that are home's to run: knowledge, memory, records, its restart and routines, the close-out.
OWN_COMMANDS = {"know", "memory", "record", "restart", "watchdog", "routines", "jobs", "tool", "repo", "change", "home",
                "context", "root", "permissions", "launcher"}
NEUTRAL = {"head", "tail", "cut", "wc", "grep", "sort", "uniq", "tr", "date", "echo", "printf", "true", "sleep", "cd", "$"}
NOT_ARCHIVED = re.compile(r"not\s+(?:been\s+)?archived|n[o']t\s+archive|cannot|can't|unable|refus|denied|declin|error|fail", re.I)
LOGGED = "Home guard: home made"
REMINDER = ("Midway, home session. If this message is the principal's, your reply to it comes before any tool call: the "
            "answer from what you already hold (your memory, session reports, the ontology, your log), with what you do "
            "not know said plainly. Whatever needs code, a system, a ticket or a message read or changed goes to its own "
            "session, started in this turn, one for each independent piece and all at once; do none of it here. If it is "
            "a session's note, a wake-up or a check-in, follow the sessions skill: verify, report, and archive what is "
            "finished.")
NOTED_QUERY = """SELECT DISTINCT ?server WHERE { ?t a mw:Tool ; mw:reachedBy ?b . ?b mw:mcpServer ?server .
  FILTER NOT EXISTS { ?t mw:retired true } FILTER NOT EXISTS { ?b mw:retired true } }"""


def settings() -> dict:
    try:
        saved = json.loads((HOME / "settings.json").read_text()).get("home_guard") or {}
    except (OSError, ValueError, AttributeError):
        saved = {}
    out = {**DEFAULTS, **(saved if isinstance(saved, dict) else {})}
    try:
        out["calls"] = max(0, int(out["calls"]))
    except (TypeError, ValueError):
        out["calls"] = DEFAULTS["calls"]
    return out


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text())
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ----- which session is home -----

def mark(session: str, effort: str = "") -> None:
    was = _read(MARK)
    if was.get("session") != session:
        end_turn(_read(TURN))
        _write(TURN, {})
        was = {"session": session, "at": _now()}
    _write(MARK, {**was, "seen": _now(), **({"effort": effort} if effort else {})})


def home_session() -> str:
    return str(_read(MARK).get("session") or "")


# ----- what counts as work -----

def own_path(path, event: dict) -> bool:
    """A file in one of home's own folders: the Midway home, the plugin, Claude Code's own folder, a scratchpad or a
    temporary folder. Its hand-over, its records and a draft for the principal are home's to read and write."""
    if not path:
        return False
    full = os.path.realpath(os.path.join(str(event.get("cwd") or "/"), os.path.expanduser(str(path))))
    roots = [HOME, ROOT, Path.home() / ".claude", tempfile.gettempdir(), "/tmp", event.get("scratchpad_dir")]
    return any(full == root or full.startswith(root + os.sep) for root in (os.path.realpath(str(r)) for r in roots if r))


def commands(command: str) -> list[list[str]]:
    """The commands a shell call runs, each as its words: split at ; && || | and brackets, quotes kept whole, a
    here-document's lines and leading NAME=value settings left out, and each command named without its folder."""
    text = HEREDOC.sub(" ", command)
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:  # a quote left open: read it word by word
        tokens = text.split()
    found, words = [], []
    for token in [*tokens, ";"]:
        if token and set(token) <= set(";&|()"):
            while words and re.fullmatch(r"\w+=.*", words[0]):
                words = words[1:]
            if words:
                found.append([words[0].rsplit("/", 1)[-1], *words[1:]])
            words = []
        else:
            words.append(token)
    return found


def marks_home(command: str) -> bool:
    """A command only the home session runs: `midway home mark`, `midway restart running`, or a check-in's log line."""
    for words in commands(command):
        if words[0] == "midway" and (words[1:3] in (["home", "mark"], ["restart", "running"]) or (
                words[1:3] == ["memory", "log"] and len(words) > 3 and words[3].lstrip().lower().startswith("check-in"))):
            return True
    return False


def own_command(command: str) -> bool:
    """A shell command made only of Midway's own commands for home, with filters on their output."""
    for words in commands(command):
        if words[0] == "midway":
            if next((w for w in words[1:] if not w.startswith("-")), "") not in OWN_COMMANDS:
                return False
        elif words[0] not in NEUTRAL:
            return False
    return True


def system_server(server: str) -> bool:
    named = {str(s).lower() for s in [*(_read(NOTED).get("servers") or []), *(settings().get("servers") or [])]}
    return any(server == s or server.endswith("_" + s) for s in named)


def classify(event: dict) -> str | None:
    """edit, shell, read, system or agent for a call that is work; None for one of home's own."""
    tool = str(event.get("tool_name") or "")
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if tool in EDITS:
        return None if own_path(args.get("file_path") or args.get("notebook_path"), event) else "edit"
    if tool in READS:
        return None if own_path(args.get("file_path") or args.get("path"), event) else "read"
    if tool == "Bash":
        return None if own_command(str(args.get("command") or "")) else "shell"
    if tool in AGENTS:  # a subagent is not a session: the principal cannot open it, and home waits on it
        return "agent"
    if tool.startswith("mcp__") and tool.count("__") >= 2:
        return "system" if system_server(tool.split("__")[1].lower()) else None
    return None


# ----- the turn's count -----

def total(turn: dict) -> int:
    return sum(int(n) for n in (turn.get("counts") or {}).values())


def breakdown(turn: dict) -> str:
    return ", ".join(f"{kind} {n}" for kind, n in sorted((turn.get("counts") or {}).items()))


def calls(n: int) -> str:
    return f"{n} call{'' if n == 1 else 's'}"


def end_turn(turn: dict) -> None:
    """A turn that was told it was doing work is written to the log, so the next check-in and the principal see it."""
    if turn.get("flagged") and total(turn):
        memory.log(f"{LOGGED} {calls(total(turn))} of work in one turn ({breakdown(turn)}); it was told {turn['flagged']} "
                   f"time{'' if turn['flagged'] == 1 else 's'} to hand it to a session.")


def turn_for(session: str, prompt: str) -> dict:
    turn = _read(TURN)
    if turn.get("session") != session or (prompt and turn.get("prompt") and turn["prompt"] != prompt):
        end_turn(turn)
        turn = {}
    turn.setdefault("session", session)
    turn.setdefault("counts", {})
    turn.setdefault("flagged", 0)
    if prompt:
        turn["prompt"] = prompt
    return turn


def notice(turn: dict) -> str:
    n = total(turn)
    return (f"Midway's home guard: this is the home session, and this turn has made {calls(n)} that "
            f"{'is' if n == 1 else 'are'} work, not following sessions ({breakdown(turn)}). In home you answer the "
            "principal and send work to its own session. If the principal has written during this turn, answer them now. "
            "Then start a session for the rest, with what you have found in its brief, and stop doing it here (sessions "
            "skill, Home). Carry on only where the principal told you to do this one here. This is a notice: nothing was "
            "refused.")


def before_tool(event: dict) -> str | None:
    """Count a call that is work in home, and give the notice when the turn passes its allowance."""
    session = str(event.get("session_id") or "")
    if not session or event.get("agent_id") or settings()["off"]:
        return None
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if event.get("tool_name") == "Bash" and marks_home(str(args.get("command") or "")):
        effort = event.get("effort") if isinstance(event.get("effort"), dict) else {}
        mark(session, str(effort.get("level") or ""))
    if home_session() != session:
        return None
    kind = classify(event)
    if not kind:
        return None
    allowance = settings()["calls"]
    turn = turn_for(session, str(event.get("prompt_id") or ""))
    turn["counts"][kind] = int(turn["counts"].get(kind, 0)) + 1
    n = total(turn)
    tell = n >= int(turn.get("next") or allowance + 1) or (kind == "edit" and not turn.get("edit"))
    if kind == "edit":
        turn["edit"] = True
    if tell:
        turn["next"] = n + max(allowance, n, 1)
        turn["flagged"] += 1
    _write(TURN, turn)
    return notice(turn) if tell else None


def after_tool(event: dict) -> None:
    """A session the app archived is settled on its thread. A call that says it archived nothing settles nothing."""
    if not str(event.get("tool_name") or "").endswith("archive_session") or "unarchive" in str(event.get("tool_name")):
        return
    if NOT_ARCHIVED.search(json.dumps(event.get("tool_response") or "")):
        return
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    sessions = {v for v in args.values() if isinstance(v, str) and v.startswith("local_")}
    if sessions:
        memory.settle(sessions)


def hook(stdin: str) -> None:
    """The PreToolUse and PostToolUse hooks. Never fails and never refuses: at most it adds a notice to the context."""
    try:
        event = json.loads(stdin)
        if event.get("hook_event_name") == "PostToolUse":
            after_tool(event)
            return
        said = before_tool(event)
    except Exception:  # noqa: BLE001 - a broken guard must not stop home
        return
    if said:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": said}}))


def prompt_hook(stdin: str) -> None:
    """The UserPromptSubmit hook: a plugin command the principal typed opens its thread (memory), and in home a prompt
    starts a new turn and carries the reminder to answer first. Never blocks the prompt."""
    memory.prompt_hook(stdin)
    try:
        event = json.loads(stdin)
        session = str(event.get("session_id") or "")
        if not session or event.get("agent_id") or settings()["off"] or home_session() != session:
            return
        end_turn(_read(TURN))
        _write(TURN, {"session": session, **({"prompt": str(event["prompt_id"])} if event.get("prompt_id") else {})})
        due = memory.due()
        still = (f" {len(due)} finished session{' is' if len(due) == 1 else 's are'} still listed: archive "
                 f"{'it' if len(due) == 1 else 'them'} (`midway home status` names {'it' if len(due) == 1 else 'them'}).") if due else ""
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": REMINDER + still}}))
    except Exception:  # noqa: BLE001
        return


# ----- what a check-in is told, and the command -----

def listed() -> str:
    due = memory.due()
    if not due:
        return ""
    return (f"Finished and still listed ({len(due)}): "
            + ", ".join(f"{t['session']} ({t['id']} {t['title'][:60]})" for t in due)
            + ". Archive each now, alone in its response, with its reviewer sessions (sessions skill, step 4). One that "
              "`list_sessions` no longer shows is settled with `midway home archived <its local_ id>`.")


def check_in() -> str:
    """What the check-in's log line prints after itself: the work home did itself since the last check-in, and the
    finished sessions still listed. Nothing when there is neither."""
    lines = memory.recent(48)
    at = [i for i, line in enumerate(lines) if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d (?:\[[^\]]*\] )?Check-in", line)]
    since = lines[(at[-2] + 1 if len(at) > 1 else 0):(at[-1] if at else len(lines))]
    did = [line.split(LOGGED, 1)[1].strip() for line in since if LOGGED in line]
    out = []
    if did:
        out.append(f"Since the last check-in home did work itself in {len(did)} turn{'' if len(did) == 1 else 's'}: "
                   + "; ".join(did) + " That work belongs in its own session: say so to the principal, and hand over at once "
                   "next time (sessions skill, Home).")
    if listed():
        out.append(listed())
    return "\n".join(out)


def status() -> str:
    marked, turn = _read(MARK), _read(TURN)
    if not marked.get("session"):
        out = ["No session is marked as home, so the home guard is watching none. In the home session, run "
               "`midway home mark` (a check-in marks it too)."]
    else:
        out = [f"Home is session {marked['session']}, marked {marked.get('at', '?')}"
               + (f", at {marked['effort']} effort when it last marked itself" if marked.get("effort") else "") + ".",
               f"The guard speaks after {calls(settings()['calls'])} of work in a turn{' (it is off in settings)' if settings()['off'] else ''}; "
               f"this turn: {calls(total(turn))} of work" + (f" ({breakdown(turn)})" if total(turn) else "") + "."]
    out.append(listed() or "No finished session is still listed.")
    did = [line for line in memory.recent(24) if LOGGED in line]
    out.append("In the last 24 hours:\n" + "\n".join(f"- {line}" for line in did) if did
               else "Home did no work itself in the last 24 hours that the guard told it about.")
    return "\n".join(out)


def note(o) -> None:
    """Note the connectors the ontology names for the organisation's systems, for the hook to read without loading the
    ontology (it runs before every tool call)."""
    try:
        _write(NOTED, {"servers": sorted({r["server"] for r in o.select(NOTED_QUERY) if r.get("server")})})
    except OSError:
        pass


def main(args) -> None:
    if args.action == "mark":
        marked = _read(MARK)
        try:
            fresh = datetime.now() - datetime.fromisoformat(marked.get("seen", "")) < timedelta(minutes=1)
        except ValueError:
            fresh = False
        if not fresh:
            raise SystemExit("Not marked: Midway's hooks did not see this call, so the home guard is not watching this "
                             "session. Run it as a shell call of the home session itself; a plugin's hooks load when a "
                             "session starts.")
        print(f"This session is home ({marked['session']}): the home guard watches it. Work past "
              f"{calls(settings()['calls'])} a turn, and any edit outside your own folders, is noticed, never refused.")
    elif args.action == "unmark":
        end_turn(_read(TURN))
        for path in (MARK, TURN):
            path.unlink(missing_ok=True)
        print("No session is marked as home now.")
    elif args.action == "archived":
        if not args.sessions:
            raise SystemExit("Give the session's id: midway home archived local_<id>.")
        settled = memory.settle(set(args.sessions))
        print(f"Settled: {', '.join(settled)}." if settled else "No thread has one of those sessions.")
    else:
        print(status())
