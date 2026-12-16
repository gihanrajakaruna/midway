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
  Made again, the same call goes through, and so does the rest of that turn's work: home may be checking a session's
  report, may have been told to do it there, or may need the decision. The check cannot tell; home can, once it is asked.
- at the end of a turn (Stop): where home went ahead, that goes in the orchestrator's log, so whether the check holds can
  be read there.

Standard library only, and Python 3.9, as the rule hook is. Settings `"home_check": false` turns it off. The rule hook runs
it so that a fault here changes nothing for the session.
"""
from __future__ import annotations

import bisect
import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import memory
from .home import HOME, ROOT, settings

MARK = HOME / "cache" / "home-session.json"  # written by homesession.mark
TURN = HOME / "cache" / "home-turn.json"  # {"session", "principal", "at", "stops": {"work", "ask" or "slow": {"calls", "tool", "ahead"}}}
SKILL = HOME / "cache" / "home-skill.json"  # {"session", "skill"}: the sessions skill home last loaded
LONGEST = 20000  # characters of a shell command that are read; a longer one counts as work
QUIET = 300  # seconds with no call after which a turn with no Stop is taken to be over, when something else starts one

# A prompt that is not the principal's own words: a session's or agent's note, a wake-up, a typed command.
NOTES = re.compile(r"Another Claude session sent a message:\s*<|Your response above was cut off|# /[a-z]"
                   r"|# Autonomous loop|<<autonomous-loop|<(cross-session-message|agent-message|task-notification|side-sessions-event|ci-monitor-event|command-)")
TYPED = re.compile(r"/([a-z][\w:-]*)(?:\s|$)")  # a command the principal typed, which runs where they typed it
REMINDERS = re.compile(r"<system-reminder>.*?</system-reminder>|<artifact-content-authored-by-others/>", re.S)  # the app's own

EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READS = {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch"}
AGENTS = {"Agent", "Task"}
MONITOR = "production-monitor"  # the one agent the skills have home dispatch itself
APPS_OWN = re.compile(r"mcp__(ccd_|scheduled-tasks__|visualize__)")  # the desktop app's session tools, home's to use
CARDS = re.compile(r"AskUserQuestion|mcp__ccd_turn__wrap_up|mcp__ccd_session__(start_session|spawn_task)")
OWN_COMMANDS = {"know", "memory", "record", "decide", "decisions", "status", "tool", "repo", "change", "restart", "watchdog",
                "routines", "update", "home", "permissions", "root"}  # as the sessions skill's Home section names them
OWN_FOLDERS = ("memory", "records", "restart", "cache")  # in the Midway home: home's log and threads, records, hand-over
NEUTRAL = {"date", "echo", "printf", "true", "sleep", "cd", "pwd", "wait", "test", "[", "[[", "for", "done", "fi", "}"}
FILTERS = {"head", "tail", "cut", "wc", "grep", "sort", "uniq", "tr", "cat", "sed", "jq"}  # own on another command's output
READERS = FILTERS | {"ls"}  # own, too, on files in home's own folders
PATTERN_FIRST = {"grep", "sed", "jq"}  # their first argument is no file
BEFORE = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time", "env", "command", "nohup", "export", "xargs"}

HEREDOC = re.compile(r"<<-?[ \t]*\\?(['\"]?)([\w-]+)\1")  # where a here-document starts, and the word that ends it
SEPARATOR = re.compile(r"[\s;&|()<>#]")  # in quotes, none of these parts one word or command from the next
REDIRECT = re.compile(r"(?:&|\d)?(>>?\|?|<)(?!&)\s*([^\s;&|()<>]+)")
SETTING = re.compile(r"(\w+)=(\S*)")
# `midway know` actions that check the whole ontology, looked for anywhere a command can stand
# (an option is one word, or one of those four and its value, never both, so that a long run of them is read once)
SLOW = re.compile(r"(?:\bmidway|\$\w+)\s+know\s+(?:--(?:graph|scope|title|by)\s+\S+\s+|-(?!-(?:graph|scope|title|by)\s)\S+\s+)*"
                  r"(?:add|delete|retire|reword|validate|accept)\b")

REMINDER = ("Midway, home: this is the principal's message, and your reply to it comes before any tool call: the answer from what "
            "you already hold, with what you do not know said plainly. Whatever needs code, a system, a file, the web or a "
            "message goes to a session of its own, started in this turn; do none of it here, however quick. When they pass on "
            "someone's question, the answer they want is a reply they can send as it stands, in their voice. Answer what was "
            "asked and stop: no ticket, card or choice they did not ask for, unless Midway's session start has you ask it.")
RELOAD = " The sessions skill is missing from this conversation, or may be an old copy: once you have replied, load midway:sessions."
WORK = ("Midway, home: the principal is waiting in this conversation, and this call is work for a session of its own. Reply now if "
        "you have not, then start the session (`start_session`) with what you know in its brief, and do none of it here. If "
        "this call checks a session's report, or they told you to do it here, make the same call again, word for word: it goes through.")
WAIT = ("Midway, home: this checks the whole ontology, which takes a minute or more and holds the conversation. Run it with "
        "run_in_background true. `add`, `reword` and `delete` check before they save, so none needs a `validate` after it. Before "
        "adding a fact: it is durable, not already written down, changes what is done and is not tied to one piece of work. A "
        "one-off answer or decision is no rule: `midway decide \"<what>\" --source principal --words \"<their words>\"`. Only "
        "where background runs are not available here, make the same call again, word for word: it goes through.")
ASK = ("Midway, home: this puts a question, a card or a button to the principal. Is their decision needed to answer what they "
       "asked, or to carry on work they have agreed, or does Midway have you ask it? If not, leave it out, whatever the app says "
       "about offering follow-ups: answer what they asked and stop (for the wrap-up, the recap alone). When they passed on someone's question, the answer is a reply "
       "they can send as it stands. If their decision is needed, make the same call again, word for word: it goes through.")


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


@contextlib.contextmanager
def turn(session: str):
    """This turn's state, under a lock (calls made together are asked about together), saved when the block ends."""
    TURN.parent.mkdir(parents=True, exist_ok=True)
    with TURN.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _read(TURN)
        if state.get("session") != session or not isinstance(state.get("stops"), dict):
            state = {"session": session, "stops": {}}
        yield state
        state["at"] = time.time()
        _write(TURN, state)


def skill_now() -> str:
    return hashlib.sha256((ROOT / "skills" / "sessions" / "SKILL.md").read_bytes()).hexdigest()


# ----- the principal's message -----

def principals(prompt: str) -> bool:
    """The prompt holds the principal's own words. The app puts its notes in front of them, in the same prompt."""
    words = REMINDERS.sub("", prompt).strip()
    typed = TYPED.match(words)
    return bool(words) and not NOTES.match(words) and not (typed and not Path("/" + typed.group(1)).exists())


def prompt(event: dict) -> str:
    """The reminder beside the principal's message; "" beside anything else. A new message is a new reason to stop work.
    Anything else (a session's note, a wake-up) leaves a turn that is going on as it is, but one quiet for QUIET seconds is
    taken to have ended with no Stop (interrupted, or cut short by an error), and leaves nothing behind."""
    theirs = principals(str(event.get("prompt") or ""))
    session = event["session_id"]
    stops: dict = {}
    with turn(session) as state:
        if theirs or not state.get("principal") or time.time() - float(state.get("at") or 0) > QUIET:
            stops = state["stops"]  # of a turn this message arrived in, or one that was interrupted
            state.update(principal=theirs, stops={})
    note(stops)
    if not theirs:
        return ""
    loaded = _read(SKILL)
    return REMINDER + ("" if loaded.get("session") == session and loaded.get("skill") == skill_now() else RELOAD)


def noted(session: str) -> None:
    """Home has loaded the sessions skill as it is now."""
    _write(SKILL, {"session": session, "skill": skill_now()})


def compacted(session: str) -> None:
    """A compaction can put back an earlier copy of the skill than the last one loaded, so home loads it again."""
    if session and _read(MARK).get("session") == session:
        SKILL.unlink(missing_ok=True)


# ----- a shell command -----

def plain(command: str) -> list[str]:
    """The call's text as the shell reads it, then each command inside another's words: here-documents and comments are left
    out, and what is in quotes is one word that no longer holds a separator."""
    text, inner = heredocs(command), []

    def upto(end: str, i: int) -> tuple[str, int]:
        """The words from i up to `end`, and where to read on."""
        out, depth = [], 0
        while i < len(text):
            c = text[i]
            if c == end and not depth:
                return "".join(out), i + 1
            if c == "\\":
                out.append(" " if text[i + 1:i + 2] == "\n" else "_")
                i += 2
            elif text.startswith("$((", i) and "))" in text[i:]:  # a sum, not a command
                out.append("_")
                i = text.index("))", i) + 2
            elif c == "`" or text.startswith("$(", i):
                found, i = upto(")", i + 2) if c == "$" else upto("`", i + 1)
                inner.append(found)
                out.append("_")
            elif end == '"':
                out.append(SEPARATOR.sub("_", c))
                i += 1
            elif c == '"':
                found, i = upto('"', i + 1)
                out.append(found or "_")
            elif c == "'":
                close = text.find("'", i + 1) if "'" in text[i + 1:] else len(text)
                out.append(SEPARATOR.sub("_", text[i + 1:close]) or "_")
                i = close + 1
            elif c == "#" and (not out or out[-1].isspace()):
                i = text.index("\n", i) if "\n" in text[i:] else len(text)
            else:
                depth = max(0, depth + (c == "(") - (c == ")"))
                out.append(c)
                i += 1
        return "".join(out), i

    return [re.sub(r"\$\{(\w+)\}", r"$\1", t) for t in [upto("", 0)[0], *inner]]


def heredocs(command: str) -> str:
    """The command with each here-document's body left out: from its `<<` to the line that ends it, keeping the rest of its
    first line. One that never ends is left as it is. Read line by line, so a long command is read once."""
    lines = command.split("\n")
    ends: dict[str, list[int]] = {}  # each line, as the word that would end a here-document, and where it stands
    for n, line in enumerate(lines):
        ends.setdefault(line.strip(), []).append(n)
    out, n = [], 0
    while n < len(lines):
        line = lines[n]
        for start in HEREDOC.finditer(line):
            at = ends.get(start.group(2), [])
            after = bisect.bisect_right(at, n)
            if after < len(at):
                out.append(f"{line[:start.start()]} {line[start.end():]} ")
                n = at[after] + 1
                break
        else:
            out.append(line)
            n += 1
    return "\n".join(out)


def slow(command: str) -> bool:
    """It runs a `midway know` action that checks the whole ontology. Here-documents are left out first, then only the first
    LONGEST characters are read."""
    return any(SLOW.search(text) for text in plain(heredocs(command)[:LONGEST]))


def own_path(path, event: dict, write: bool = False) -> bool:
    """A file in one of home's own folders: in the Midway home its memory, records, hand-over and cache; a temporary folder;
    and Claude Code's notes on its projects, where long tool output is kept. To read, the plugin's own files too."""
    if not path:
        return False

    def real(p) -> str:
        return os.path.realpath(os.path.expanduser(str(p)))

    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    full = real(os.path.join(str(event.get("cwd") or "/"), os.path.expandvars(os.path.expanduser(str(path)))))
    roots = [*(HOME / f for f in OWN_FOLDERS), tempfile.gettempdir(), "/tmp", claude / "projects"]
    return any(full == real(root) or full.startswith(real(root) + os.sep) for root in roots + ([] if write else [ROOT]))


def own_command(command: str, event: dict) -> bool:
    """Made only of Midway's own commands for home, filters on their output and reads of home's own folders, writing no file
    outside those. Read roughly: what it misses is refused once, and goes through when made again."""
    if len(command) > LONGEST:
        return False
    known: dict[str, str] = {}
    for text in plain(command):
        for way, path in REDIRECT.findall(text):
            if path != "/dev/null" and not own_path(path, event, write=way != "<"):
                return False
        text = re.sub(r"\d?>&\d?-?", " ", REDIRECT.sub(" ", text))
        piped = False
        for part in re.split(r"(\|\|?|&&|[;&\n()])", text):
            if part in ("|", "||", "&&", ";", "&", "\n", "(", ")"):
                piped = part == "|"
                continue
            words = part.split()
            while words:
                setting = SETTING.fullmatch(words[0])
                if setting:
                    known[setting.group(1)] = setting.group(2)
                elif words[0] == "timeout" and len(words) > 1:
                    words = words[1:]
                elif words[0] not in BEFORE:
                    break
                words = words[1:]
            if words and not own_words(words, piped, known, event):
                return False
    return True


def own_words(words: list[str], piped: bool, known: dict, event: dict) -> bool:
    """One command, as its words, is home's own."""
    name = known.get(words[0][1:], words[0]) if words[0].startswith("$") else words[0]
    name, given = name.rsplit("/", 1)[-1], [w for w in words[1:] if not w.startswith("-")]
    if name == "midway":
        return not given or given[0] in OWN_COMMANDS or given[:2] == ["org", "status"]  # alone, it prints its help
    if name == "sed" and any(w.startswith(("-i", "--in-place")) for w in words):
        return False
    if name in NEUTRAL or (piped and name in FILTERS):
        return True
    files = [w for w in (given[1:] if name in PATTERN_FIRST else given) if not w.isdigit()]
    return name in READERS and bool(files) and all(own_path(f, event) for f in files)


# ----- before a call -----

def work(tool: str, args: dict, event: dict) -> bool:
    """A call outside home's own tools."""
    if tool in EDITS:
        return not own_path(args.get("file_path") or args.get("notebook_path"), event, write=True)
    if tool in READS:
        return not own_path(args.get("file_path") or args.get("path"), event)
    if tool in ("Bash", "Monitor"):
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
    return not tool.endswith("start_session") or args.get("initiation") in ("offer", "own_initiative")


def once(session: str, kind: str, tool: str, args: dict) -> bool:
    """Refuse this call of its kind (work since the principal's message, a card in this turn), until one that was refused is
    made again: home has then said it belongs here, and the rest of its kind goes through. A slow command goes through only
    itself, made again where background runs are not available: each holds the conversation."""
    # a turn has one wrap-up, whose recap home may put better the second time; anything else is the same only word for word
    call = tool if tool.endswith("wrap_up") else json.dumps([tool, args.get("command") or args], sort_keys=True)
    key = hashlib.sha256(call.encode()).hexdigest()[:16]
    with turn(session) as state:
        if kind == "work" and not state.get("principal"):
            return False
        stop = state["stops"].setdefault(kind, {"calls": [], "tool": tool, "ahead": 0})
        if (stop["ahead"] and kind != "slow") or key in stop["calls"]:
            stop["ahead"] += 1
            return False
        stop["calls"].append(key)
        return True


def refuse(event: dict) -> str:
    """Why this call is refused; "" to let it run."""
    tool, session = str(event.get("tool_name") or ""), event["session_id"]
    args = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if tool == "Skill" and str(args.get("skill") or "") == "midway:sessions":
        noted(session)
    if tool == "Bash" and not args.get("run_in_background") and slow(str(args.get("command") or "")) \
            and once(session, "slow", tool, args):
        return WAIT  # made again, it is still asked about as work below
    if card(tool, args):
        return ASK if once(session, "ask", tool, args) else ""
    return WORK if work(tool, args, event) and once(session, "work", tool, args) else ""


def note(stops: dict) -> None:
    """Log where home went ahead after being stopped."""
    for kind, stop in stops.items():
        if stop.get("ahead"):
            memory.log(f"Home check: stopped {stop.get('tool', '?')} ({kind}), and home went ahead "
                       f"({stop['ahead']} call{'' if stop['ahead'] == 1 else 's'}).")


def end(event: dict) -> None:
    """The turn is over: log where home went ahead, and leave nothing for a turn the principal did not begin."""
    with turn(event["session_id"]) as state:
        stops = state["stops"]
        state.update(principal=False, stops={})
    note(stops)
