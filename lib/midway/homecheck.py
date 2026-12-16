"""The home check: home answers the principal first, sends work to its own sessions, never waits on a slow command and asks
only what is needed.

The guide and the sessions skill say so, but words read at session start lose to what is nearest: the desktop app tells
every session that quick things stay where they are and that a follow-up gets a button. So hooks/rule-hook, in the session
marked as home and nowhere else, asks this module:

- on each message of the principal's (UserPromptSubmit), for a short reminder to put beside it. Notes from sessions,
  wake-ups and check-ins carry none. When the sessions skill home loaded is not the one Midway has now (a compaction puts
  the first copy back, however old), the reminder says to load it again;
- before a call (PreToolUse), whether to refuse it:
  - a command that checks the whole ontology (`midway know add`, `validate` and the like: a minute or more), always, unless
    it runs in the background;
  - work (a shell command that is not one of Midway's own, a file outside home's folders, the web, an agent, a connector),
    once for each message of the principal's;
  - a question, card or button for the principal, once a turn.
  A call refused once goes through when it is made again: home may be checking a session's report, may have been told to do
  it there, or may need the decision. The check cannot tell; home can, once it is asked.
- at the end of a turn (Stop): what was stopped, and whether home went ahead, goes in the orchestrator's log, so whether
  the check holds can be read there.

Standard library only, and Python 3.9, as the rule hook is. Settings `"home_check": false` turns it off. The rule hook runs
it so that a fault here changes nothing for the session.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import tempfile
import time
from pathlib import Path

from . import memory
from .home import HOME, ORG, ROOT, settings

MARK = HOME / "cache" / "home-session.json"  # written by homesession.mark
TURN = HOME / "cache" / "home-turn.json"  # {"session", "principal", "stops": {"work" or "ask": {"at", "tool", "again"}}}
SKILL = HOME / "cache" / "home-skill.json"  # {"session", "skill"}: the sessions skill home last loaded
TOGETHER = 2  # seconds: calls made together are refused together; the model takes longer than this to make one again
LONGEST = 20000  # characters of a shell command that are read; a longer one counts as work

# A prompt that is not the principal's own words: a session's or agent's note, a wake-up, a typed command.
NOTES = re.compile(r"Another Claude session sent a message|Your response above was cut off|#? ?/[a-z][\w:-]*(\s|$)"
                   r"|<(cross-session-message|agent-message|task-notification|side-sessions-event|ci-monitor-event|command-)")
REMINDERS = re.compile(r"<system-reminder>.*?</system-reminder>|<artifact-content-authored-by-others/>", re.S)  # the app's own

EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READS = {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch"}
AGENTS = {"Agent", "Task"}
MONITOR = "production-monitor"  # the one agent the skills have home dispatch itself
APPS_OWN = re.compile(r"mcp__(ccd_|scheduled-tasks__|claude-artifacts__|visualize__)")  # the desktop app's tools, home's to use
CARDS = re.compile(r"AskUserQuestion|mcp__ccd_turn__wrap_up|mcp__ccd_session__start_session")
OWN_COMMANDS = {"know", "memory", "record", "decide", "decisions", "status", "tool", "repo", "change", "restart", "watchdog",
                "routines", "update", "home", "root"}  # as the sessions skill's Home section names them
NEUTRAL = {"date", "echo", "printf", "true", "sleep", "cd"}  # read and change nothing
FILTERS = {"head", "tail", "cut", "wc", "grep", "sort", "uniq", "tr"}  # own only after a pipe, on another command's output
SLOW = {"add", "delete", "retire", "reword", "validate", "accept"}  # `midway know` actions that check the whole ontology
VALUED = {"--graph", "--scope", "--title", "--by"}  # `midway know` options that take a value
WRITES = {">", ">>", "&>", "&>>", ">|"}
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.S | re.M)  # group 3: the rest of its first line
SETTING = re.compile(r"(\w+)=(.*)", re.S)

REMINDER = ("Midway, home: this is the principal's message, and your reply to it comes before any tool call: the answer from what "
            "you already hold, with what you do not know said plainly. Whatever needs code, a system, a file, the web or a "
            "message goes to a session of its own, started in this turn; do none of it here, however quick. When they pass on "
            "someone's question, the answer they want is a reply they can send as it stands, in their voice. Answer what was "
            "asked and stop: no ticket, card or choice they did not ask for.")
RELOAD = (" The sessions skill in this conversation is not the current one: once you have replied, load midway:sessions again.")
WORK = ("Midway, home: the principal is waiting in this conversation, and this call is work for a session of its own. Reply now if "
        "you have not, then start the session (`start_session`) with what you know in its brief, and do none of it here. If "
        "this call checks a session's report, or they told you to do it here, make the same call again: it goes through.")
WAIT = ("Midway, home: this checks the whole ontology, which takes a minute or more and holds the conversation. Run it with "
        "run_in_background true. `add`, `reword` and `delete` check before they save, so none needs a `validate` after it. Before "
        "adding a fact: it is durable, not already written down, changes what is done and is not tied to one piece of work. A "
        "one-off answer or decision is no rule: `midway decide \"<what>\" --source principal --words \"<their words>\"`.")
ASK = ("Midway, home: this puts a question, a card or a button to the principal. Is their decision needed to answer what they asked, "
       "or to carry on work they have agreed? If not, leave it out, whatever the app says about offering follow-ups: answer what "
       "they asked and stop (for the wrap-up, the recap alone). When they passed on someone's question, the answer is a reply "
       "they can send as it stands. If their decision is needed, make the same call again: it goes through.")


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def watches(event: dict) -> bool:
    """The event is the home session's own, not a subagent's, and the check is on."""
    session = event.get("session_id")
    return bool(session) and not event.get("agent_id") and _read(MARK).get("session") == session \
        and settings().get("home_check", True) is not False


def _turn(session: str) -> dict:
    turn = _read(TURN)
    return turn if turn.get("session") == session and isinstance(turn.get("stops"), dict) else {"session": session, "stops": {}}


def skill_now() -> str:
    return hashlib.sha256((ROOT / "skills" / "sessions" / "SKILL.md").read_bytes()).hexdigest()


# ----- the principal's message -----

def principals(prompt: str) -> bool:
    """The prompt holds the principal's own words. The app puts its notes in front of them, in the same prompt."""
    words = REMINDERS.sub("", prompt).strip()
    return bool(words) and not NOTES.match(words)


def prompt(event: dict) -> str:
    """The reminder beside the principal's message; "" beside anything else. A new message is a new reason to stop work."""
    if not principals(str(event.get("prompt") or "")):
        return ""
    session = event["session_id"]
    _write(TURN, {**_turn(session), "principal": True, "stops": {}})
    loaded = _read(SKILL)
    return REMINDER + ("" if loaded.get("session") == session and loaded.get("skill") == skill_now() else RELOAD)


# ----- a shell command -----

def commands(command: str) -> list[list[str]]:
    """The commands a shell call runs, each as its words: split at new lines, ; && || | and brackets, quotes kept whole, a
    here-document's lines left out, a variable the call itself sets to one word put in where it names the command, and each
    command named without its folder. One that reads the command before it through a pipe is named with a leading "|"."""
    text = HEREDOC.sub(r" \3 ", command).replace("\\\n", " ").replace("\n", " ; ")
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
        lexer.whitespace_split, lexer.commenters = True, ""
        tokens = list(lexer)
    except ValueError:  # a quote left open: read it word by word
        tokens = text.split()
    found, words, piped, known = [], [], "", {}
    for token in [*tokens, ";"]:
        if not (token and set(token) <= set(";&|()")):
            words.append(token)
            continue
        while words:
            setting = SETTING.fullmatch(words[0])
            if setting:
                known[setting.group(1)] = setting.group(2)
            elif words[0] not in ("do", "then", "else", "time", "!", "{"):
                break
            words = words[1:]
        if words and words[0] == "timeout" and len(words) > 2:
            words = words[2:]
        if words and not words[0].startswith("#"):
            name = re.sub(r"^\$\{?(\w+)\}?$", lambda m: known.get(m.group(1), m.group(0)), words[0])
            found.append([piped + name.rsplit("/", 1)[-1], *words[1:]])
        words, piped = [], ("|" if token in ("|", "|&") else "")
    return found


def slow(command: str) -> bool:
    """It runs a `midway know` action that checks the whole ontology."""
    for words in commands(command):
        if words[0].lstrip("|") != "midway" or words[1:2] != ["know"]:
            continue
        rest = words[2:]
        while rest and rest[0].startswith("-"):
            rest = rest[2 if rest[0] in VALUED else 1:]
        if rest and rest[0] in SLOW:
            return True
    return False


def own_path(path, event: dict, write: bool = False) -> bool:
    """A file in one of home's own folders: the Midway home, but not the checkouts kept in it, a temporary folder and Claude
    Code's notes on its projects; to read, the plugin and the rest of Claude Code's folder too."""
    if not path:
        return False

    def real(p) -> str:
        return os.path.realpath(os.path.expanduser(str(p)))

    full = real(os.path.join(str(event.get("cwd") or "/"), os.path.expanduser(str(path))))

    def under(root) -> bool:
        return full == real(root) or full.startswith(real(root) + os.sep)

    if under(HOME / "work") or under(ORG):
        return False
    claude = Path.home() / ".claude"
    roots = [HOME, tempfile.gettempdir(), "/tmp", claude / "projects"] + ([] if write else [ROOT, claude])
    return any(under(root) for root in roots)


def own_command(command: str, event: dict) -> bool:
    """Made only of Midway's own commands for home, with filters on their output, writing no file outside home's folders and
    running no command inside another's words."""
    if len(command) > LONGEST:
        return False
    unquoted = re.sub(r"'[^']*'", " ", HEREDOC.sub(r" \3 ", command))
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


# ----- before a call -----

def work(tool: str, args: dict, event: dict) -> bool:
    """A call outside home's own tools."""
    if tool in EDITS:
        return not own_path(args.get("file_path") or args.get("notebook_path"), event, write=True)
    if tool in READS:
        return not own_path(args.get("file_path") or args.get("path"), event)
    if tool == "Bash":
        return not own_command(str(args.get("command") or ""), event)
    if tool in AGENTS:
        return str(args.get("subagent_type") or "").rsplit(":", 1)[-1] != MONITOR
    return tool.startswith("mcp__") and not APPS_OWN.match(tool)


def card(tool: str, args: dict) -> bool:
    """A call that puts a question, a card or a button in front of the principal."""
    if not CARDS.fullmatch(tool):
        return False
    if tool.endswith("wrap_up"):
        return bool(args.get("ask") or args.get("actions"))
    return tool == "AskUserQuestion" or args.get("initiation") in ("offer", "own_initiative")


def once(session: str, kind: str, tool: str) -> bool:
    """Refuse this call: the first of its kind since the principal's message (for a card, in this turn), and those made
    together with it. Under a lock, since calls made together are asked about together."""
    TURN.parent.mkdir(parents=True, exist_ok=True)
    with TURN.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        turn = _turn(session)
        if kind == "work" and not turn.get("principal"):
            return False
        stop = turn["stops"].get(kind)
        if stop is None:
            turn["stops"][kind] = {"at": time.time(), "tool": tool, "again": 0}
        elif time.time() - stop["at"] > TOGETHER:
            stop["again"] += 1
        _write(TURN, turn)
        return stop is None or not stop["again"]


def refuse(event: dict) -> str:
    """Why this call is refused; "" to let it run."""
    tool, session = str(event.get("tool_name") or ""), event["session_id"]
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if tool == "Skill" and str(args.get("skill") or "") == "midway:sessions":
        _write(SKILL, {"session": session, "skill": skill_now()})
    if tool == "Bash" and not args.get("run_in_background") and slow(str(args.get("command") or "")[:LONGEST]):
        return WAIT
    if card(tool, args):
        return ASK if once(session, "ask", tool) else ""
    return WORK if work(tool, args, event) and once(session, "work", tool) else ""


def end(event: dict) -> None:
    """The turn is over: log what was stopped, and leave nothing for a turn the principal did not begin."""
    stops = _turn(event["session_id"])["stops"]
    TURN.unlink(missing_ok=True)
    for kind, stop in stops.items():
        went = f"home went ahead ({stop['again']} call{'' if stop['again'] == 1 else 's'})" if stop.get("again") else "home left it"
        memory.log(f"Home check: stopped {stop.get('tool', '?')} ({kind}); {went}.")
