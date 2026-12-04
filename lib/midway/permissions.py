"""The Claude Code permission entries the principal's rules allow, added to Claude Code's settings by the principal.

A rule that lets sessions do something without asking (archive a finished session, run a scheduled task now) still
meets a permission prompt or an auto-mode refusal until Claude Code's settings say so, and the refusal names the
remedy: a permission rule. Loosening what sessions may do is the principal's call, so this shows what it would add,
and writes only when the principal runs it with --apply in a terminal of their own: --apply is refused inside a Claude
Code session. Each live rule of the principal's with mw:permits adds those entries to permissions.allow and its
statement to autoMode.allow, the instruction auto mode reads where it still reviews a call. It keeps a dated backup
beside the settings file, never removes or changes an entry that is there, and adds nothing on a second run. It
names each entry it once added that no live rule permits any more, for the principal to remove by hand."""
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from .home import HOME

SETTINGS = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
APPLIED = HOME / "permissions.json"  # what --apply added, so an entry no rule permits any more can be named
# Only the principal's own graph, which no shared repository supplies and `know add` keeps refresh jobs from giving
# permissions in, and only typed rules.
RULES = """SELECT ?rule ?permits ?statement WHERE { ?i a mw:Installation ; mw:principal ?p . ?rule a mw:Rule .
    GRAPH g:principal { ?rule mw:appliesTo ?p ; mw:permits ?permits ; mw:statement ?statement }
    FILTER NOT EXISTS { ?rule mw:retired true } } ORDER BY ?rule ?permits"""
ENTRY = re.compile(r"mcp__[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*__[A-Za-z0-9_-]+|[A-Z][A-Za-z]*\((?=[^*]*[A-Za-z0-9]{2})(?!domain:\*)[A-Za-z0-9~.][^*\x00-\x1f]*(?:\*\*|:\*|\*)?\)")  # as in shapes.ttl: one tool of a server, or a command or path with a prefix
PLAIN = re.compile(r"[^\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]{1,1000}")  # one line, no invisible format characters


def wanted() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(permission entry, rule) and (auto-mode sentence, rule), in rule order, each once. An entry or statement the
    shapes would refuse is left out here too, whatever wrote it."""
    from .ontology import Ontology
    rows = [r for r in Ontology().select(RULES) if ENTRY.fullmatch(r["permits"]) and PLAIN.fullmatch(r["statement"])]
    allow = {r["permits"]: r["rule"] for r in reversed(rows)}  # each entry once, named by its first rule
    auto = {r["statement"]: r["rule"] for r in reversed(rows)}
    return sorted(allow.items(), key=lambda e: (e[1], e[0])), sorted(auto.items(), key=lambda e: (e[1], e[0]))


def stale(settings: dict, allow: list, auto: list) -> list[str]:
    """Entries --apply once added that are still in the settings but that no live rule permits now."""
    try:
        applied = json.loads(APPLIED.read_text())
    except (FileNotFoundError, ValueError):
        return []
    have = {"allow": settings["permissions"]["allow"], "auto": settings["autoMode"]["allow"]}
    want = {"allow": {e for e, _ in allow}, "auto": {e for e, _ in auto}}
    names = {"allow": "permissions.allow", "auto": "autoMode.allow   "}
    return [f"{names[k]} - {e}" for k in ("allow", "auto") for e in applied.get(k, []) if e in have[k] and e not in want[k]]


def main(args):
    path = Path(args.settings).expanduser() if args.settings else SETTINGS
    allow, auto = wanted()
    settings = json.loads(path.read_text()) if path.exists() else {}
    have_allow = settings.setdefault("permissions", {}).setdefault("allow", [])
    # a list set here replaces Claude Code's own auto-mode allow rules, so a new one starts by keeping them
    have_auto = settings.setdefault("autoMode", {}).setdefault("allow", ["$defaults"])
    gone = stale(settings, allow, auto)
    if gone:
        print("No live rule permits these any more, but they are still in the settings; the principal removes them by hand if "
              "they should go:\n" + "\n".join(gone))
    if not allow:
        return print("No rule of the principal's permits anything: a rule says what it lets sessions use with mw:permits.")
    add_allow = [(e, r) for e, r in allow if e not in have_allow]
    add_auto = [(e, r) for e, r in auto if e not in have_auto]
    for entry, rule in add_allow:
        print(f"permissions.allow + {entry}   ({rule})")
    for entry, rule in add_auto:
        print(f"autoMode.allow    + {entry}   ({rule})")
    if not add_allow and not add_auto:
        return print(f"Nothing to add: {path} has every entry the principal's rules permit.")
    if not args.apply:
        return print(f"Shown only, nothing written to {path}. These loosen what sessions may do without asking, so the principal "
                     "runs `midway permissions --apply` in a terminal of their own to add them.")
    # The principal's own hand, not a session's: refused where Claude Code runs the command, and it needs a terminal and a
    # typed word. A session can get round any check a command makes of itself, so these only add to Claude Code's own
    # review of the command, which is what stops a session from running it.
    if "CLAUDECODE" in os.environ or not sys.stdin.isatty():
        sys.exit("Refused: --apply changes what sessions may do, so the principal runs it in a terminal of their own, never a "
                 "session or a script. Give them the command and what it adds, shown above.")
    count = len(add_allow) + len(add_auto)
    try:
        typed = input(f"Type apply to add these {count} entr{'y' if count == 1 else 'ies'} to {path}: ")
    except (EOFError, KeyboardInterrupt):
        typed = ""
    if typed.strip() != "apply":
        sys.exit("\nNothing written.")
    path = path.resolve()  # a settings file linked from elsewhere is changed where it lives, and stays a link
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = ""
    if path.exists():
        backup = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, backup)
    have_allow.extend(e for e, _ in add_allow)
    have_auto.extend(e for e, _ in add_auto)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    os.chmod(tmp, (path.stat().st_mode & 0o777) if path.exists() else 0o600)
    os.replace(tmp, path)
    try:
        applied = json.loads(APPLIED.read_text())
    except (FileNotFoundError, ValueError):
        applied = {}
    applied["allow"] = list(dict.fromkeys(applied.get("allow", []) + [e for e, _ in add_allow]))
    applied["auto"] = list(dict.fromkeys(applied.get("auto", []) + [e for e, _ in add_auto]))
    APPLIED.parent.mkdir(parents=True, exist_ok=True)
    APPLIED.write_text(json.dumps(applied, indent=2, ensure_ascii=False) + "\n")
    print(f"Written to {path}" + (f"; the old file is kept as {backup}." if backup else ".")
          + " Running sessions pick the change up by themselves.")
