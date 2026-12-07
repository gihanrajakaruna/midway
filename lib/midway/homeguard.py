"""The home guard: in the orchestrator's home session, notice work that belongs in a session of its own, and count the
finished sessions that are still listed.

Home works with the principal: it answers them, starts a session for each piece of work, follows those sessions and
archives them when they finish (sessions skill, Home). Words alone did not hold that: a look-up grows into the work,
the principal's next message waits behind it, and finished sessions stay listed. So three hooks watch, and none of them
ever refuses a call:

- Before a tool call (PreToolUse): in the session marked as home, a call outside home's own tools is counted for the
  turn: an edit outside home's own folders (the Midway home but not the checkouts kept in it, the scratchpad and
  temporary folders), a shell command other than Midway's own for home, a read of a file or the web, a tool of a
  connector the ontology names for one of the organisation's systems, and a subagent it starts. Home's own tools are
  never counted: the app's session and scheduling tools, the commands in OWN_COMMANDS, skills, and the production
  monitor the skills have it dispatch. Past the allowance
  (settings `home_guard.calls`, five a turn by default), and at the first edit, the hook adds a notice to the model's
  context beside the tool's result: answer the principal, and hand over what is work. The guard cannot tell work from
  the checking and close-out the sessions skill leaves to home, so the notice names both, and home judges and says
  in its reply which session's it was, where the principal can read the claim. It comes back
  as the calls go on, at twice the count each time, and a turn that was told is written to the orchestrator's log when
  it ends and reported once, at the next check-in.
- On every prompt (UserPromptSubmit): in home, a short reminder rides with the prompt: the reply comes before any tool
  call, and work goes to its own sessions. A command the principal types (`/name ...`) carries none, and its turn is
  not counted: it runs where typed.
- After a session is archived (PostToolUse on the app's `archive_session`): the thread of that session is settled. A
  thread closed while its session is still listed is due, and each check-in's log line prints what is due.

Which session is home: the one whose shell call runs `midway home mark`, `midway restart running` (home's first step
after a clear, when it is a new session) or `midway memory log "Check-in: ..."` (only home checks in). No command can
read its own session id, so the hook notes the session whose call is about to run one of them (a candidate), and the
command, when it does run, confirms it. A call that is refused therefore marks nothing. The calls a subagent makes are
never counted, in home or anywhere.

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
from .home import HOME, ORG, ROOT

CACHE = HOME / "cache"
MARK = CACHE / "home-session.json"  # which session is home: {"session", "at", "effort"}
CANDIDATE = CACHE / "home-candidate.json"  # the session about to run a command only home runs, until the command confirms it
TURN = CACHE / "home-turn.json"  # this turn's count of calls outside home's own tools
TOLD = CACHE / "home-told.json"  # the turns that were told, until a check-in reports them
NOTED = CACHE / "home-guard.json"  # the connectors of the organisation's systems, noted at session start
DEFAULTS = {"calls": 5, "servers": [], "off": False}
CONFIRM_WITHIN = timedelta(minutes=15)  # how long after the hook saw the call its command may confirm it: the call may
#                                          wait on the principal's permission in between
LONGEST = 20000  # characters of a shell command the guard will read; a longer one is counted unread
KEPT = 20  # told turns kept for the next check-in: the latest, should check-ins stop for a long while
TYPED_COMMAND = re.compile(r"\s*/[\w:-]+(?:\s|$)")  # a prompt that is a command (/name or /plugin:name), not a path

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.S | re.M)  # group 3: the rest of its first line
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READS = {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch"}
AGENTS = {"Agent", "Task"}
MONITOR = "production-monitor"  # the one agent the skills have home dispatch itself, after a release's window ends
# Midway's own commands that are home's to run: knowledge, memory, records, what a session's brief needs (tool, repo),
# the close-out (change), its restart and watchdog, its routines, orders to a working session, taking an update on the
# principal's yes, and this guard. The sessions skill's Home section names the same.
OWN_COMMANDS = {"know", "memory", "record", "tool", "repo", "change", "restart", "watchdog", "routines", "order", "update", "home"}
NEUTRAL = {"date", "echo", "printf", "true", "sleep", "cd"}  # commands that read and change nothing
FILTERS = {"head", "tail", "cut", "wc", "grep", "sort", "uniq", "tr"}  # own only after a pipe, on another command's output
WRITES = {">", ">>", "&>", "&>>", ">|"}
NOT_ARCHIVED = re.compile(r"\bnot\s+(?:been\s+)?archived\b|\b(?:can(?:no|')t|could\s+not|unable\s+to|did\s+not|refused\s+to)\s+archive"
                          r"|\bchanged\s+(?:its|the|your)\s+input\b", re.I)  # the last: the app asks for the call again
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

def is_check_in(text) -> bool:
    """A log line that is a check-in, as the watchdog reads it (restart.CHECK_IN): it starts with "Check-in"."""
    return str(text).lstrip().startswith("Check-in")


def confirm() -> str:
    """A command only home runs has run: the session whose call the hook saw just before it is home. Gives that session,
    or "" when no hook saw the call (a terminal, or a session whose hooks are not loaded)."""
    seen = _read(CANDIDATE)
    try:
        fresh = datetime.now() - datetime.fromisoformat(str(seen.get("seen") or "")) < CONFIRM_WITHIN
    except ValueError:
        fresh = False
    if not (seen.get("session") and fresh):
        return ""
    CANDIDATE.unlink(missing_ok=True)
    marked = _read(MARK)
    if marked.get("session") != seen["session"]:  # home moved (a clear, or another session made home): its last turn ends
        end_turn(_read(TURN))
        _write(TURN, {})
        marked = {"session": seen["session"], "at": _now()}
    _write(MARK, {**marked, **({"effort": seen["effort"]} if seen.get("effort") else {})})
    return str(seen["session"])


def home_session() -> str:
    return str(_read(MARK).get("session") or "")


# ----- what counts -----

def own_path(path, event: dict, write: bool = False) -> bool:
    """A file in one of home's own folders: the Midway home (its hand-over, its records, its memory), a scratchpad or a
    temporary folder (a draft for the principal), and Claude Code's own notes for the project. To read, the plugin
    (its skills) and Claude Code's folder as well. Never the checkouts the Midway home keeps: its `work` folder and
    the organisation's repository."""
    if not path:
        return False

    def real(p) -> str:
        return os.path.realpath(os.path.expanduser(str(p)))

    full = real(os.path.join(str(event.get("cwd") or "/"), os.path.expanduser(str(path))))

    def under(root) -> bool:
        return full == real(root) or full.startswith(real(root) + os.sep)

    if under(HOME / "work") or under(ORG):
        return False
    roots = [HOME, tempfile.gettempdir(), event.get("scratchpad_dir"), Path.home() / ".claude" / "projects"]
    if not write:
        roots += [ROOT, Path.home() / ".claude"]
    return any(under(root) for root in roots if root)


def commands(command: str) -> list[list[str]]:
    """The commands a shell call runs, each as its words: split at new lines, ; && || | and brackets, quotes kept whole,
    a here-document's lines and leading NAME=value settings left out, and each command named without its folder. One
    that reads the command before it through a pipe is named with a leading "|"."""
    text = HEREDOC.sub(r" \3 ", command).replace("\\\n", " ").replace("\n", " ; ")
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:  # a quote left open: read it word by word
        tokens = text.split()
    found, words, piped = [], [], ""
    for token in [*tokens, ";"]:
        if token and set(token) <= set(";&|()"):
            while words and re.fullmatch(r"\w+=.*", words[0]):
                words = words[1:]
            if words:
                found.append([piped + words[0].rsplit("/", 1)[-1], *words[1:]])
            words, piped = [], ("|" if token in ("|", "|&") else "")
        else:
            words.append(token)
    return found


def marks_home(command: str) -> bool:
    """A command only the home session runs: `midway home mark`, `midway restart running`, or a check-in's log line
    (one with no thread, as the command itself reads it)."""
    if "midway" not in command or len(command) > LONGEST:
        return False
    for words in commands(command):
        if words[0].lstrip("|") == "midway" and (words[1:3] in (["home", "mark"], ["restart", "running"]) or (
                words[1:3] == ["memory", "log"] and len(words) > 3 and is_check_in(words[3]) and "--thread" not in words)):
            return True
    return False


def own_command(command: str, event: dict) -> bool:
    """A shell command made only of Midway's own commands for home, with filters on their output, that writes no file
    outside home's own folders and runs no command inside another's words (`...` or $(...), outside single quotes
    and here-documents: read roughly, since the guard informs and does not meter)."""
    if len(command) > LONGEST:
        return False
    unquoted = re.sub(r"'[^']*'", " ", HEREDOC.sub(r" \3 ", command))  # what the shell would still read for a command to run
    if "`" in unquoted or "$(" in unquoted:
        return False
    for words in commands(command):
        name = words[0].lstrip("|")
        if name == "midway":
            if next((w for w in words[1:] if not w.startswith("-")), "") not in OWN_COMMANDS:
                return False
        elif name not in NEUTRAL and not (name in FILTERS and words[0].startswith("|")):
            return False
        for at, word in enumerate(words[:-1]):
            if word in WRITES and words[at + 1] != "/dev/null" and not own_path(words[at + 1], event, write=True):
                return False
    return True


def system_server(server: str) -> bool:
    named = {str(s).lower() for s in [*(_read(NOTED).get("servers") or []), *(settings().get("servers") or [])]}
    return any(server == s or server.endswith("_" + s) for s in named)


def classify(event: dict) -> str | None:
    """edit, shell, read, system or agent for a call outside home's own tools; None for one of home's own."""
    tool = str(event.get("tool_name") or "")
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if tool in EDITS:
        return None if own_path(args.get("file_path") or args.get("notebook_path"), event, write=True) else "edit"
    if tool in READS:
        return None if own_path(args.get("file_path") or args.get("path"), event) else "read"
    if tool == "Bash":
        return None if own_command(str(args.get("command") or ""), event) else "shell"
    if tool in AGENTS:  # a subagent is not a session: the principal cannot open it, and home waits on it
        return None if str(args.get("subagent_type") or "").rsplit(":", 1)[-1] == MONITOR else "agent"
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
    """A turn that was told is written to the log, where the principal can read it, and kept for the next check-in."""
    if not (turn.get("flagged") and total(turn)):
        return
    what = f"{calls(total(turn))} outside its own tools in one turn ({breakdown(turn)})"
    memory.log(f"{LOGGED} {what}; it was told {turn['flagged']} time{'' if turn['flagged'] == 1 else 's'}.")
    _write(TOLD, {"turns": [*(_read(TOLD).get("turns") or []), what][-KEPT:]})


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
    return (f"Midway's home guard: this is the home session, and this turn has made {calls(total(turn))} outside home's "
            f"own tools ({breakdown(turn)}). If the principal has written during this turn, answer them now. If this is "
            "checking a session's report, or the close-out a finished session left you, carry on, and name that session in "
            "your reply. Anything else is work: "
            "start a session for it now, with what you have found in its brief, and stop doing it here (sessions skill, "
            "Home), unless the principal told you to do this one here. If you work from a brief, this is not the home "
            "session: ignore this, and home marks itself again at its next check-in. This is a notice: nothing was refused.")


def before_tool(event: dict) -> str | None:
    """Note a call that is about to run a command only home runs; in home, count a call outside its own tools and give
    the notice when the turn passes its allowance."""
    session = str(event.get("session_id") or "")
    if not session or event.get("agent_id"):
        return None
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if event.get("tool_name") == "Bash" and marks_home(str(args.get("command") or "")):
        effort = event.get("effort") if isinstance(event.get("effort"), dict) else {}
        _write(CANDIDATE, {"session": session, "seen": _now(), "effort": str(effort.get("level") or "")})
    if settings()["off"] or home_session() != session:
        return None
    kind = classify(event)
    if not kind:
        return None
    allowance = settings()["calls"]
    turn = turn_for(session, str(event.get("prompt_id") or ""))
    if turn.get("typed"):  # the turn began with a command the principal typed, which runs where they typed it
        return None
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


def _texts(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, list):
        return [t for v in value for t in _texts(v)]
    return []


def after_tool(event: dict) -> None:
    """A session the app archived is settled on its thread. An answer that says it archived nothing settles nothing."""
    tool = str(event.get("tool_name") or "")
    if not tool.endswith("archive_session") or tool.endswith("unarchive_session"):
        return
    if any(NOT_ARCHIVED.search(text) for text in _texts(event.get("tool_response"))):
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
        typed = bool(TYPED_COMMAND.match(str(event.get("prompt") or "")))  # a command the principal typed runs where typed
        end_turn(_read(TURN))
        _write(TURN, {"session": session, **({"prompt": str(event["prompt_id"])} if event.get("prompt_id") else {}),
                      **({"typed": True} if typed else {})})
        if typed:
            return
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


def told(turns: list[str]) -> str:
    return (f"home made calls outside its own tools in {len(turns)} turn{'' if len(turns) == 1 else 's'}: " + "; ".join(turns)
            + ". Where that was not checking a session's report, a close-out, or something the principal told you to do "
              "in home, it was work that belongs in its own session: tell the principal, and hand over at once next time "
              "(sessions skill, Home).")


def check_in() -> str:
    """What the check-in's log line prints after itself: the turns home was told about since the last check-in (the
    latest KEPT of them), said once, and the finished sessions still listed. Nothing when there is neither."""
    turns = _read(TOLD).get("turns") or []
    out = []
    if turns:
        out.append("Since the last check-in " + told(turns))
        _write(TOLD, {})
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
               f"The guard speaks after {calls(settings()['calls'])} outside home's own tools in a turn{' (it is off in settings)' if settings()['off'] else ''}; "
               f"this turn: {calls(total(turn))} outside its own tools" + (f" ({breakdown(turn)})" if total(turn) else "") + "."]
    out.append(listed() or "No finished session is still listed.")
    turns = _read(TOLD).get("turns") or []
    out.append("Not yet reported at a check-in: " + told(turns) if turns
               else "Nothing is waiting to be reported at a check-in; `midway memory recent` has the turns the guard logged.")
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
        session = confirm()
        if not session:
            raise SystemExit("Not marked: Midway's hooks did not see this call in the last "
                             f"{CONFIRM_WITHIN.seconds // 60} minutes, so the home guard is not watching this session. Run it "
                             "as a shell call of the home session itself; a plugin's hooks load when a session starts.")
        if settings()["off"]:
            return print(f"This session is home ({session}), and the home guard is off in settings (home_guard.off): it says nothing.")
        print(f"This session is home ({session}): the home guard watches it. More than {calls(settings()['calls'])} outside "
              "your own tools in a turn, and any edit outside your own folders, is noticed, never refused.")
    elif args.action == "unmark":
        end_turn(_read(TURN))
        for path in (MARK, CANDIDATE, TURN):
            path.unlink(missing_ok=True)
        print("No session is marked as home now.")
    elif args.action == "archived":
        if not args.sessions:
            raise SystemExit("Give the session's id: midway home archived local_<id>.")
        settled = memory.settle(set(args.sessions))
        print(f"Settled: {', '.join(settled)}." if settled else "No thread is waiting on one of those sessions.")
    else:
        print(status())
