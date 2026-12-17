"""Limits on what a call may spend, checked before it is made (hooks/rule-hook asks, in every session).

- A general helper (the Agent tool with no type of its own, or one that only searches) runs on its session's model unless the
  call names one, and most of what such helpers do is mechanical. So the call says which model its work needs. The agents
  Midway ships name their own.
- A reviewer reads a whole change, so it is asked once, when the head is final: a message or a brief that asks a reviewer's
  session to review a head is refused until `midway ready` (merges.ready) has read that head's gates and they hold, or has
  taken a reason to go ahead. A reviewer's session is one whose title starts with "Review" (settings review_gate.reviewers);
  what is asked is read from three things together: a merge request's number, a commit, and the word review.

Settings "helper_guard": false, and "review_gate": false, switch them off. Standard library only; a fault lets the call run.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from . import homewatch
from .home import HOME, settings

GENERAL = {"", "general-purpose", "claude", "Explore"}
# {sha: {"at", "time", "why"}}: the heads whose gates held, or that were excepted
READY = HOME / "cache" / "review-ready.json"
FRESH = 12 * 3600  # seconds a head stays ready: its target moves on
KEPT = 200
REVIEWERS = r"(re-?)?review(er|ing)?\b"
LATER = re.compile(r"\W*(?:please )?(?:hold off|stand by|wait|not yet|(?:do not|don't) (?:start|review))\b", re.I)  # opens no request
REQUEST = re.compile(r"[!#](\d+)\b")
COMMIT = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,40}\b")
SESSION = re.compile(r"\b(?:local_)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")  # an id, whose parts are no commits
# The head a second request is for, where it also names the one before ("moved from a to b", "new head b", "re-review at b")
BEFORE = re.compile(r"\bfrom\W{0,3}[0-9a-f]{8,40}\b")
MOVED = re.compile(r"(?:\bnew head\b[^.;\n]{0,30}?|\bhead is now\b|\bnow (?:at|on)\b|->|→|\.{2,3}|\bre-?review\b[^.;\n]{0,40}?\bat\b"
                   r"|\b(?:moved|moves|changed|went|updated)\b[^.;\n]{0,40}?\bto\b)\W{0,4}(" + COMMIT.pattern + ")", re.I)
TOOLS = {"Agent", "Task", "SendMessage", "mcp__ccd_session__start_session", "mcp__ccd_session_mgmt__send_message"}

HELPER = ("Midway: this helper would run on this session's own model. Make the same call with the `model` its work needs: "
          "\"haiku\" to run one command, count or wait; \"sonnet\" to run suites, collect results and evidence, search widely or "
          "probe an environment; \"opus\" for a review, a design, security work or finding a cause. For a wide code search or a "
          "pipeline, midway:explorer and midway:pipeline-watcher already run on a cheap one.")
NOT_READY = ("Midway: a review is asked for once, when the head is final, since each one reads the whole change. Nothing says that {sha} "
             "is: run `midway ready <project> {iid} --sha {sha}`, which reads its pipeline, the automatic reviews and scans, and "
             "whether it is behind its target. When it says ready, send this again. Where the review must go ahead before that, "
             "give it the reason: `--except \"<why>\"`.")


def gate() -> dict | None:
    given = settings().get("review_gate", {})
    return None if given is False else given if isinstance(given, dict) else {}


def helper(args: dict) -> str:
    if settings().get("helper_guard", True) is False or args.get("model"):
        return ""
    return HELPER if str(args.get("subagent_type") or "") in GENERAL else ""


def title_of(session: str) -> str:
    """The title of a session Claude Code runs here; "" when it is not known."""
    return str((homewatch.sessions().get(session) or {}).get("name") or "")


def review(tool: str, args: dict) -> str:
    given = gate()
    if given is None:
        return ""
    if tool.endswith("start_session"):
        title, text = str(args.get("title") or ""), SESSION.sub("", str(args.get("prompt") or ""))
    else:
        text = SESSION.sub("", str(args.get("message") or ""))
        if not COMMIT.search(text):
            return ""
        title = title_of(str(args.get("to") or args.get("session_id") or ""))
    number, commits = REQUEST.search(text), COMMIT.findall(text)
    if not number or not commits or not re.search(r"\b(?:re-?)?review", text, re.I) or LATER.match(text) \
            or not re.match(str(given.get("reviewers") or REVIEWERS), title, re.I):
        return ""
    heads = [h for h, e in noted().items() if time.time() - e["time"] < FRESH]
    known = lambda c: any(h.startswith(c) or c.startswith(h) for h in heads)  # noqa: E731
    moved = MOVED.search(BEFORE.sub("from", text))
    if moved and not known(moved.group(1)):
        return NOT_READY.format(sha=moved.group(1), iid=number.group(1))
    # any other commit beside a ready one is the target, an earlier head or a fix, as far as can be told
    return "" if any(map(known, commits)) else NOT_READY.format(sha=commits[0], iid=number.group(1))


def refuse(event: dict) -> str:
    """Why this call is refused; "" to let it run."""
    tool, args = str(event.get("tool_name") or ""), event.get("tool_input")
    if tool not in TOOLS or not isinstance(args, dict):
        return ""
    return helper(args) if tool in ("Agent", "Task") else review(tool, args)


def noted() -> dict[str, dict]:
    return {h: e for h, e in homewatch.read(READY).items() if isinstance(e, dict) and isinstance(e.get("time"), (int, float))}


def passed(sha: str, why: str) -> None:
    """Note that a review of this head may be asked for, keeping the newest."""
    keep({**noted(), sha: {"at": f"{datetime.now():%Y-%m-%d %H:%M}", "time": time.time(), "why": why}})


def failed(sha: str) -> None:
    """This head is not ready, whatever an earlier reading said."""
    keep({h: e for h, e in noted().items() if not (h.startswith(sha) or sha.startswith(h))})


def keep(found: dict) -> None:
    newest = sorted(found.items(), key=lambda x: x[1]["time"])[-KEPT:]
    READY.parent.mkdir(parents=True, exist_ok=True)
    tmp = READY.with_name(f"{READY.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(dict(newest), indent=1) + "\n", encoding="utf-8")
    tmp.replace(READY)
