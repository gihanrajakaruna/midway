"""Where a session works: in the repository it works on, a change in its own worktree, never at the workspace root.

A session the app starts at the workspace root (the folder that holds the repositories, or one above it) has no
repository of its own, so its work and its branches land where every other session looks. A session in a
repository's shared checkout (the folder `midway repo` gives, which reviews and reads share) that switches its branch
moves it under every other session reading there. The sessions skill says where a session starts; two checks hold to
it where a written rule alone did not:

- Session start (`session_note`, printed first by `midway context`): a session whose folder holds repositories and is
  none of them, or is the workspace or above it, is told so, and one in a shared checkout is told to make its change
  in a worktree. Home, which sits at the root and does no work there, is not told.
- Before a shell call (`hook`, reached through `hooks/folder-hook`, which starts Midway only when the command says
  checkout or switch): switching a shared checkout under the workspace to any branch but its default one, or making
  a branch there with checkout or switch, is refused. Restoring files (`git checkout -- <path>`), a linked worktree's
  own branch, and folders outside the workspace or in the Midway home pass.

Settings `"folder_guard": false` turns both off. Both fail open: a check that cannot tell lets the session be.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

from .home import HOME

HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.S | re.M)
OPERATORS = {";", "&&", "||", "|", "&", "(", ")", "|&", ";;"}
CREATES = {"-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan"}
DETACHES = {"--detach", "-d"}


def _settings() -> dict:
    try:
        return json.loads((HOME / "settings.json").read_text())
    except (OSError, ValueError):
        return {}


def on() -> bool:
    return _settings().get("folder_guard", True) is not False


def roots() -> list[Path]:
    """The workspace (settings `workspace`, else the home folder) and the folder clones go into under it."""
    s = _settings()
    workspace = Path(s.get("workspace") or "~").expanduser().resolve()
    return [workspace, (workspace / (s.get("clone_into") or "")).resolve()]


def _git(folder: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def checkout(folder: Path) -> tuple[Path, bool] | None:
    """The work tree a folder is in and whether it is the repository's main one (not a linked worktree), or None."""
    out = _git(folder, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir")
    if not out or len(out.splitlines()) != 3:
        return None
    top, git_dir, common = out.splitlines()
    return Path(top), Path(git_dir).resolve() == Path(common).resolve()


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def shared(top: Path) -> bool:
    """A main checkout under the workspace, outside the Midway home: the folder sessions share."""
    return any(_inside(top, root) for root in roots()) and not _inside(top, HOME.resolve())


def place(folder: Path) -> tuple[str, Path] | None:
    """("root", folder) for a folder that holds repositories and is none of them, or is the workspace or above it;
    ("shared", its top) for a shared checkout; None for a worktree or anywhere else."""
    folder = folder.expanduser().resolve()
    found = checkout(folder)
    if found:
        top, main = found
        return ("shared", top) if main and shared(top) else None
    if any(_inside(root, folder) for root in roots()):
        return "root", folder
    try:
        if any((child / ".git").exists() for child in folder.iterdir() if child.is_dir()):
            return "root", folder
    except OSError:
        pass
    return None


def _is_home(session: str) -> bool:
    try:
        return bool(session) and json.loads((HOME / "cache" / "home-session.json").read_text()).get("session") == session
    except (OSError, ValueError, AttributeError):
        return False


def session_note(event: dict, orchestrator: str = "the orchestrator") -> str:
    """What session start says about the session's folder: a warning, or "" where it is in the right place."""
    try:
        cwd = event.get("cwd")
        if not cwd or not on() or _is_home(event.get("session_id") or ""):
            return ""
        where = place(Path(cwd))
    except Exception:  # never fail session start for it
        return ""
    if not where:
        return ""
    kind, folder = where
    if kind == "root":
        return (f"**Wrong folder: {folder} holds repositories and is none of them.** No session works or makes a branch "
                f"here; only {orchestrator}'s home session sits here, doing no work. A session works in the folder of the one "
                "repository it works on (`midway repo <repository>`), a change in its own worktree, and work across "
                "repositories is one session per repository. If this is not home, change nothing here: work only in a "
                "worktree of the repository (deliver skill, Build), by full path, and say in your report that this "
                "session started at the root, so none is started here again.\n\n")
    return (f"**Shared checkout: {folder}.** Read here; make no branch and no change here (switching its branch is "
            "refused). A change is made in its own worktree (deliver skill, Build).\n\n")


def _resolve(base: Path, path: str) -> Path:
    path = os.path.expandvars(path)
    return (base / Path(path).expanduser()).resolve() if path else Path.home()


def _segments(command: str) -> list[list[str]]:
    """The simple commands of a shell line, heredoc bodies left out, split at ; && || | & and new lines."""
    command = HEREDOC.sub("", command).replace("\n", " ; ")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    out, current = [], []
    for token in lexer:
        if token in OPERATORS:
            out.append(current)
            current = []
        else:
            current.append(token)
    return [s for s in out + [current] if s]


def _default_branch(top: Path) -> str:
    head = _git(top, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if head and "/" in head:
        return head.split("/", 1)[1]
    for name in ("main", "master"):
        if _git(top, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}") is not None:
            return name
    return "main"


def _positionals(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-") or a == "-"]


def _switches(sub: str, args: list[str], top: Path, default: str) -> str | None:
    """What a git checkout or switch would do to the branch, said as the refusal's words, or None when it leaves it."""
    if CREATES & set(args) or any(a.startswith(("--orphan=", "--create=", "--force-create=")) for a in args):
        return "makes a branch"
    if sub == "switch":
        if DETACHES & set(args):
            return "detaches it"
        names = _positionals(args)
        return f"switches it to {names[0]}" if names and names[0] != default else None
    if "--" in args:
        return None  # restores files: git checkout [<tree-ish>] -- <paths>
    if "--detach" in args:
        return "detaches it"
    names = _positionals(args)
    if len(names) != 1 or names[0] in (default, "HEAD"):
        return None  # nothing named, or a tree-ish and paths: files are restored, the branch stays
    name = names[0]
    if name == "-" or _git(top, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}") is not None:
        return f"switches it to {name}"
    if _git(top, "for-each-ref", "--count=1", "--format=%(refname)", f"refs/remotes/*/{name}"):
        return f"switches it to a new branch {name}"
    return None  # a path


def decide(event: dict) -> str | None:
    """The refusal's reason for a shell call that would move a shared checkout off its default branch, or None."""
    if event.get("tool_name") != "Bash" or not on():
        return None
    command = (event.get("tool_input") or {}).get("command") or ""
    if not re.search(r"checkout|switch", command):
        return None
    try:
        segments = _segments(command)
    except ValueError:  # an unclosed quote: the shell would refuse it too
        return None
    folder = Path(event.get("cwd") or os.getcwd())
    for words in segments:
        while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
            words = words[1:]
        if not words:
            continue
        if words[0] == "cd":
            folder = _resolve(folder, words[1] if len(words) > 1 else "")
            continue
        target, sub, args = folder, None, []
        if Path(words[0]).name == "git":
            i = 1
            while i < len(words) and words[i].startswith("-"):
                if words[i] == "-C" and i + 1 < len(words):
                    target = _resolve(target, words[i + 1])
                    i += 2
                elif words[i] in ("--git-dir", "--work-tree") or words[i].startswith(("--git-dir=", "--work-tree=")):
                    break  # a git dir of its own: not a folder this guard can judge
                elif words[i] in ("-c", "--namespace", "--exec-path"):
                    i += 2
                else:
                    i += 1
            else:
                if i < len(words) and words[i] in ("checkout", "switch"):
                    sub, args = words[i], words[i + 1:]
        elif Path(words[0]).name in ("gh", "glab") and words[1:3] in (["pr", "checkout"], ["mr", "checkout"]):
            sub, args = "review", []
        if not sub:
            continue
        found = checkout(target)
        if not found or not found[1] or not shared(found[0]):
            continue
        top = found[0]
        default = _default_branch(top)
        what = "checks out a review request's branch" if sub == "review" else _switches(sub, args, top, default)
        if what:
            return (f"Refused: this {what} in {top}, the repository's shared checkout, whose branch stays {default}: other "
                    f"sessions read there. Make the change in its own worktree (`git -C {top} worktree add -b <branch> "
                    f"{HOME / 'work' / '<folder>'} origin/{default}`, then work there by full path: deliver skill, Build), "
                    "or read a branch with `git show <branch>:<path>` or an export to the scratchpad (review skill).")
    return None


def hook(stdin: str):
    try:
        reason = decide(json.loads(stdin))
    except Exception:  # fail open: a broken guard must not stop work
        return
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}}))
