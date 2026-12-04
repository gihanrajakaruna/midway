"""The Claude Code permission entries the principal's rules allow, added to Claude Code's settings by the principal.

A rule that lets sessions do something without asking (archive a finished session, run a scheduled task now) still
meets a permission prompt or an auto-mode refusal until Claude Code's settings say so, and the refusal names the
remedy: a permission rule. Loosening what sessions may do is the principal's call, so this shows what it would add,
and writes only when the principal runs it with --apply in a terminal of their own: --apply is refused inside a Claude
Code session. Each live rule of the principal's with mw:permits adds those entries to permissions.allow and its
statement to autoMode.allow, the instruction auto mode reads where it still reviews a call. It keeps a dated backup
beside the settings file, never removes or changes an entry that is there, and adds nothing on a second run."""
import json
import os
import shutil
import sys
import time
from pathlib import Path

SETTINGS = Path.home() / ".claude" / "settings.json"
RULES = """SELECT ?rule ?permits ?statement WHERE { ?i a mw:Installation ; mw:principal ?p .
    ?rule mw:appliesTo ?p ; mw:permits ?permits ; mw:statement ?statement . FILTER NOT EXISTS { ?rule mw:retired true } }
    ORDER BY ?rule ?permits"""


def wanted() -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(permission entry, rule) and (auto-mode sentence, rule), in rule order, each once."""
    from .ontology import Ontology
    rows = Ontology().select(RULES)
    allow = list(dict.fromkeys((r["permits"], r["rule"]) for r in rows))
    auto = list(dict.fromkeys((r["statement"], r["rule"]) for r in rows))
    return allow, auto


def main(args):
    path = Path(args.settings).expanduser() if args.settings else SETTINGS
    allow, auto = wanted()
    if not allow:
        return print("No rule of the principal's permits anything: a rule says what it lets sessions use with mw:permits.")
    settings = json.loads(path.read_text()) if path.exists() else {}
    have_allow = settings.setdefault("permissions", {}).setdefault("allow", [])
    have_auto = settings.setdefault("autoMode", {}).setdefault("allow", [])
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
    if os.environ.get("CLAUDECODE"):
        sys.exit("Refused: --apply changes what sessions may do, so the principal runs it in a terminal of their own, never a "
                 "session. Give them the command and what it adds, shown above.")
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = ""
    if path.exists():
        backup = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, backup)
    have_allow.extend(e for e, _ in add_allow)
    have_auto.extend(e for e, _ in add_auto)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    print(f"Written to {path}" + (f"; the old file is kept as {backup}." if backup else ".")
          + " Running sessions pick the change up by themselves.")
