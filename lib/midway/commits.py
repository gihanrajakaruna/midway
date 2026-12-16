"""Which commits a session made, as git itself says, so the session that made a change does not approve it.

Every merge request is raised under one login, so the code host cannot tell its author from a reviewer. Session start
gives the session's shell commands a git setting, in their environment only (Claude Code's CLAUDE_ENV_FILE): a hook of
Midway's beside the repository's own, which git runs after each commit it makes. The hook writes the commit under the
session ids of the shell that made it, in cache/commits/<session id>: its id, author time, how git's log of HEAD says it
was made, and subject. Nothing is written to anyone's git configuration or to a repository, and no command's words are read.

Git reads hooks from its configuration since 2.54; an older one ignores the setting, and notes nothing. Not noted: a
merge git makes by itself (it holds no one's work of its own), a commit made without git's command line or by a command
that rewrites history without git's commit hooks, and any commit while the Midway home cannot be written to or where another
plugin's session start sets GIT_CONFIG_COUNT after Midway's.
"""
import os
import re
import shlex
from pathlib import Path

from .home import HOME

MADE = HOME / "cache" / "commits"
EVENTS = ("post-commit", "post-applypatch")  # a commit, amend, cherry-pick, revert or rebase; a patch applied by git am
# Someone's commit put elsewhere as it was: only its new id is this session's. One it reworded, amended or folded work into is its work too.
MOVED = re.compile(r"(rebase(?! \((?:reword|fixup|squash)\))|pull|cherry-pick|commit \(cherry-pick\)|am\b)")
COMMAND = (r"""{ f="%H%x1f%at%x1f"; s="%x1f%s"; g="git -c log.showSignature=false log -1 --encoding=UTF-8"; """
           r"""l=$($g -g --format="$f%gs$s"); [ -n "$l" ] || l=$($g --format="$f$s"); """  # no log of HEAD: how is unknown
           r"""for i in "$CLAUDE_CODE_SESSION_ID" "$CLAUDE_CODE_HOST_SESSION_ID"; do case "$i" in ""|*[!A-Za-z0-9_-]*) ;; """
           r"""*) mkdir -p FOLDER && printf "%s\n" "$l" >> FOLDER/"$i";; esac; done; } 2>/dev/null; :""")


def watch() -> None:
    """Give this session's shell commands the hook. Claude Code runs the file before every command, after those of other
    plugins' hooks that start before Midway's, so the settings go after whatever is there by then."""
    file = os.environ.get("CLAUDE_ENV_FILE")
    if not file:
        return
    try:
        text = Path(file).read_text(encoding="utf-8")
    except OSError:
        text = ""
    if "hook.midway.command" in text:  # session start runs again after a compaction
        return
    pairs = [("hook.midway.event", e) for e in EVENTS] + [("hook.midway.command", COMMAND.replace("FOLDER", shlex.quote(str(MADE))))]
    lines = ["export GIT_CONFIG_COUNT=$((${GIT_CONFIG_COUNT:-0} + %d))" % len(pairs)]
    for back, (key, value) in zip(range(len(pairs), 0, -1), pairs):
        lines.append(f'export "GIT_CONFIG_KEY_$((GIT_CONFIG_COUNT - {back}))={key}" "GIT_CONFIG_VALUE_$((GIT_CONFIG_COUNT - {back}))="{shlex.quote(value)}')
    with open(file, "a", encoding="utf-8") as fh:
        fh.write(("\n" if text and not text.endswith("\n") else "") + "\n".join(lines) + "\n")


def own(commits) -> list[str]:
    """Which of these commits (a function that reads them: {sha, at, subject}), called only when the session made any) this
    shell's session made: by id, or by author time and subject when someone has moved one since, as both stay through a rebase. A subagent's shell carries the same session ids."""
    from .records import session_ids
    rows = []
    for i in session_ids():
        try:
            text = (MADE / i).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rows += [parts for parts in (line.split("\x1f", 3) for line in text.split("\n")) if len(parts) == 4]
    if not rows:
        return []
    shas, kept = {r[0] for r in rows}, {(r[1], r[3]) for r in rows if not MOVED.match(r[2])}
    return [c["sha"] for c in commits() if c["sha"] in shas or (str(c["at"]), c["subject"]) in kept]
