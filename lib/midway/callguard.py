"""Limits on what a call may spend, checked before it is made (hooks/rule-hook asks, in every session).

- A general helper (the Agent tool with no type of its own, or one that only searches) runs on its session's model unless the
  call names one, and most of what such helpers do is mechanical. So the call says which model its work needs. The agents
  Midway ships name their own.
- A reviewer reads a whole change, so it is asked once, when the head is final: a message or a brief that asks a reviewer's
  session to review a head is refused until `midway ready` (merges.ready) has read that head's gates and they hold, or has
  taken a reason to go ahead. A reviewer's session is one whose title starts with "Review" (settings review_gate.reviewers);
  what is asked is read from three things together: a merge request (its number, "MR 7", "merge request 7" or its link), a commit, and
  the word review, in a sentence that does not stop one, say none is needed or give thanks for one. Words do not say which of the
  heads named is asked about, so any of them made ready lets the message through; where all that is ready is one merge
  request's, the code host says whether its head has moved since.
- Each round of review goes to a fresh reviewer, since a reviewer that carries earlier rounds reads them all again at every
  call. A message that asks a reviewer's session for a head that the earlier asks in its transcript (its brief, and those
  queued while it worked, included) did not name, or for a review naming no head once it has reviewed one, is refused, and so
  is a new review ask to one past settings "fresh_reviewer" tokens (LARGE). A message about the head it reviewed, naming only
  heads it reviewed, goes through at any size: passing on an approval, posting its review. A reviewer that cleared has a new
  transcript, so it counts as fresh. This holds whether or not the readiness gate is on.

Settings "helper_guard": false, "review_gate": false and "fresh_reviewer": false switch them off. Standard library only; a fault lets the call run.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime
from urllib.parse import quote

from . import homewatch
from .home import HOME, settings

GENERAL = {"", "general-purpose", "claude", "Explore"}
# {sha: {"at", "time", "why", "host", "project", "iid"}}: the heads whose gates held, or that were excepted
READY = HOME / "cache" / "review-ready.json"
ASKING = 3  # seconds the code host has to answer, inside the hook's five
FRESH = 12 * 3600  # seconds a head stays ready: its target moves on
KEPT = 200
LARGE = 350000  # tokens past which even a follow-up goes to a fresh reviewer: above nine in ten review asks of 9-18 Dec 2026
REVIEWERS = r"(re-?)?review(er|ing)?\b"
# a merge request, as "!7", a link or in words
NAMED = r"(?:(?<!\bissue )(?<!\bticket )(?<!\bbug )[!#]|/(?:merge_requests|pull)/|\b(?:MR|PR|merge request|pull request)\s*[!#]?)(\d+)\b"
REQUEST = re.compile(NAMED, re.I)
COMMIT = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,40}\b")
SESSION = re.compile(r"\b(?:local_)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")  # an id, whose parts are no commits
# words that put a review off, so the message asks for none; the first are those the refusal gives, so no wording is ever stuck
LATER = re.compile(r"\b(?:no review needed|hold off|stand(?:ing)? by|wait (?:before|until|with)|not yet|(?:do not|don't) (?:start|review)(?: (?:it|this|any review|the (?:change|review|merge request|pull request)|[!#]\d+))?(?: at \S+)? (?:yet|until|before)|"
                   r"not (?:final|ready|green))\b", re.I)
# a sentence with the word review asks for one unless the review itself is stopped, put off, or said to be needed no longer, or
# thanked for: words about the review, never a "not", "when" or "thanks" anywhere in the sentence, which a request's note of what
# changed, or of when it is wanted, often holds
OFF = (r"(?:(?:no longer|not|isn['’]t|wasn['’]t|aren['’]t) (?:needed|necessary|required)|"
       r"(?:(?:is|was|are|has been|no longer|not) )?(?:cancell?ed|withdrawn|stopped|paused|skipped|called off)|(?:is|was|are|has been) (?:done|over|finished))\b")
UNASKED = re.compile(r"\b(?:no|not|never|nothing|none|without|cannot|\w+n['’]t|skip\w*|stop\w*|paus\w+|hold(?: off)?|cancel\w*|withdr\w+|drop\w*|abandon\w*|"
                     r"(?:will|i'll|i will) ask for)(?: [\w'’-]+){0,3}? (?:re-?)?review|"
                     r"\breview\w*(?: (?:of|for|on) [^,;:]{0,60}?| [!#]\d+(?: at \S+)?| \([^)]*\))?(?: is| was)? " + OFF + r"|\bthe review of [^,;:]{0,60}? was\b|"
                     r"\breview\w*\b[^,;:.]{0,60}? (?:when|once) (?!you\b|more\b|again\b)[\w'’-]+(?: [\w'’-]+)? (?:sends|is|has|lands|arrives|comes|gets|passes|turns)\b|"
                     r"\bthank(?:s| you) for (?:[\w'’-]+ ){0,4}?(?:re-?)?review", re.I)
# a review bot's command a message reports as asked ("@bot review is re-asked") asks no reviewer's session for a review
BOT = re.compile(r"@[\w.-]+ (?:re-?)?review\w* (?:is|was|has been|got) (?:re-?)?(?:asked|requested|run|triggered|posted)\b|"
                 r"\b(?:re-?)?(?:posted|triggered|ran|run|asked|requested|sent|commented)(?: the)? @[\w.-]+ (?:re-?)?review\w*", re.I)
REVIEW = re.compile(r"\b(?:re-?)?review(?!ers?\b)", re.I)  # the reviewers' points are no request for a review
TOOLS = {"Agent", "Task", "SendMessage", "start_session", "send_message"}  # by the name's last part, as hooks/rule-hook reads it

HELPER = ("Midway: this helper would run on this session's own model. Make the same call with the `model` its work needs: the one "
          "a rule of this install's names, where one does (`midway know run rules-for text=model`), else \"haiku\" to run one command, count or wait; \"sonnet\" to run suites, collect results and evidence, search widely or "
          "probe an environment; \"opus\" for a review, a design, security work or finding a cause. For a wide code search or a "
          "pipeline, midway:explorer and midway:pipeline-watcher already run on a cheap one.")
STALE = ("Midway: {why}. Each round of review goes to a fresh reviewer, since one that carries earlier rounds reads them all again "
         "at every call. Send the head to a reviewer standing by, which `midway ready` names; where none does, it keeps one due for your "
         "orchestrator, who starts it with start_session (the same title and model), briefed with the merge request's link, the head to "
         "review, the last round's findings (the merge request's notes), what changed since the head last reviewed, and the gates. The app "
         "refuses a start in any turn the principal's own words did not begin, so a session the orchestrator briefed never starts one. "
         "Say in your report that this reviewer is no longer needed. A message about the head it reviewed, naming only that head, still goes to this reviewer at any size. "
         "If this asks for no review, begin it with \"No review needed\" and it goes through.")
NOT_READY = ("Midway: a review is asked for once, when the head is final, since each one reads the whole change. Nothing says that {sha} "
             "is: run `midway ready <project> {iid} --sha {sha}`, which reads its pipeline, the automatic reviews and scans, and "
             "whether it is behind its target. When it says ready, send this again. Where the review must go ahead before that, "
             "give it the reason: `--except \"<why>\"`. If this asks for no review (it stops one, say), begin it with \"No review needed\" and it goes through.")


def gate() -> dict | None:
    given = settings().get("review_gate", {})
    return None if given is False else given if isinstance(given, dict) else {}


def helper(args: dict) -> str:
    if settings().get("helper_guard", True) is False or args.get("model"):
        return ""
    return HELPER if str(args.get("subagent_type") or "") in GENERAL else ""


def live(session: str) -> list[dict]:
    """The sessions Claude Code runs here that this id, or this title, names: one for an id, every one of that title."""
    found, name = homewatch.sessions(), re.sub(r" \[\w+\]$", "", session)
    if session in found:
        return [found[session]]
    # in the order of their ids, so which is asked first never rests on the folder's order
    return sorted({s["id"]: s for s in found.values() if s.get("name") == name}.values(), key=lambda s: str(s["id"]))


def asks(text: str) -> bool:
    """Whether a message asks for a review: the word in a sentence that does not stop one, and nothing that puts it off."""
    text = BOT.sub("", text)
    return not LATER.search(text) and any(REVIEW.search(part) and not UNASKED.search(part) for part in re.split(r"(?<=[.?;])\s|\n", text))


def heads(text: str) -> list[str]:
    """The commits a message asks a review of, with the merge request it names; [] for a message that asks for none."""
    text = SESSION.sub("", text)
    if not COMMIT.search(text):
        return []
    text = BOT.sub("", text)
    commits, named = COMMIT.findall(text), REQUEST.search(text)
    return [c.lower() for c in commits] if commits and named and asks(text) else []


def reviewed(transcript: str) -> set[str]:
    """The heads earlier messages to this session named for review: its brief, those sent while it was idle and those queued while
    it worked. A brief that also says to stand by still named its head, so only the word review is read here, not what puts one off."""
    found: set[str] = set()
    try:
        with open(transcript, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                queued = '"queued_command"' in line
                if not queued and ('"user"' not in line or '"tool_use_id"' in line):  # a tool's result is no message to it
                    continue
                try:
                    entry = json.loads(line)
                    said = entry.get("attachment", {}).get("prompt") if queued else entry.get("message", {}).get("content")
                except (ValueError, AttributeError):
                    continue
                text = said if isinstance(said, str) else "\n".join(str(b.get("text") or "") for b in said if isinstance(b, dict) and b.get("type") == "text") \
                    if isinstance(said, list) else ""
                text = SESSION.sub("", text[:20000])
                if COMMIT.search(text) and REQUEST.search(text) and REVIEW.search(text):
                    found.update(c.lower() for c in COMMIT.findall(text))
    except OSError:
        pass
    return found


def worn(reviewer: dict, commits: list[str]) -> str:
    """Why this reviewer must not take this review ask (its heads, or [] where it names none): it reviewed another head, or
    it is past its size; "" when it may. An ask about only the heads it reviewed is its own at any size."""
    given = settings().get("fresh_reviewer", LARGE)
    if given is False:
        return ""
    limit = int(given) if isinstance(given, (int, float)) and given is not True and 0 < given < 10 ** 9 else LARGE
    transcript = str(reviewer.get("transcript") or "")
    if not transcript:
        return ""
    earlier = reviewed(transcript)
    new = [c for c in commits if not any(c.startswith(h) or h.startswith(c) for h in earlier)]
    if commits and not new:
        return ""
    if earlier:
        asked = f"this asks about {new[0][:10]}" if new else "this asks for a review naming no head"
        return STALE.format(why=f"this reviewer has reviewed {sorted(earlier)[0][:10]} already, and {asked}")
    size = homewatch.context(transcript)
    return STALE.format(why=f"this reviewer holds {size:,} tokens") if size > limit else ""


def review(tool: str, args: dict) -> str:
    given, fresh_on = gate(), settings().get("fresh_reviewer", LARGE) is not False
    if given is None and not fresh_on:
        return ""
    pattern = str((given or {}).get("reviewers") or REVIEWERS)
    if tool.endswith("start_session"):
        if given is None:
            return ""
        title, text = str(args.get("title") or ""), SESSION.sub("", str(args.get("prompt") or ""))
    else:
        text = SESSION.sub("", str(args.get("message") or ""))
        if not COMMIT.search(text) and not asks(text):
            return ""
        reviewers = live(str(args.get("to") or args.get("session_id") or ""))
        title = str(reviewers[0].get("name") or "") if reviewers else ""
        if not re.match(pattern, title, re.I):
            return ""
        if fresh_on and asks(text):
            # every commit a review ask names, with or without its merge request: a reviewer knows which request its head is in
            named_heads = [c.lower() for c in COMMIT.findall(BOT.sub("", text))]
            # where two sessions share the title (an old reviewer and the fresh one), the message may reach either: refuse only if both would
            stale = ""
            for r in reviewers:
                stale = worn(r, named_heads)
                if not stale:
                    break
            if stale:
                return stale
        if given is None:
            return ""
    commits, named = heads(text), {m.group(1) for m in REQUEST.finditer(text)}
    if not commits or not re.match(pattern, title, re.I):
        return ""
    # Words do not settle which of the commits and merge requests named is asked about, and a review held up costs more than one
    # asked too early. So any head named that is ready lets the message through, and no number is guessed.
    fresh = {h: e for h, e in noted().items() if time.time() - e["time"] < FRESH}
    ready = [e for h, e in fresh.items() if any(h.startswith(c) or c.startswith(h) for c in commits)]
    number = named.pop() if len(named) == 1 else "<number>"
    if not ready:
        return NOT_READY.format(sha=commits[0] if len(set(commits)) == 1 else "<head>", iid=number)
    if len({(e.get("project"), e.get("iid")) for e in ready}) > 1:
        return ""
    # a second request often names the head before, the target or a fix as well: where all that is ready is one request's, the host
    # says whether its head has moved since
    newest = max(ready, key=lambda e: e["time"])
    now = head_now(newest)
    return "" if not now or any(now.startswith(h) for h in fresh) else NOT_READY.format(sha=now[:12], iid=newest.get("iid") or number)


def head_now(entry: dict) -> str:
    """The head of this merge request or pull request now; "" when the code host does not say in time, which refuses nothing."""
    project, iid = str(entry.get("project") or ""), str(entry.get("iid") or "")
    command, keys = (["gh", "api", f"repos/{project}/pulls/{iid}"], ("head", "sha")) if entry.get("host") == "github" else \
        (["glab", "api", f"projects/{quote(project, safe='')}/merge_requests/{iid}"], ("sha",))
    if not project or not iid:
        return ""
    try:
        found = json.loads(subprocess.run(command, capture_output=True, text=True, timeout=ASKING, check=True).stdout)
        for key in keys:
            found = found[key]
        return found if isinstance(found, str) else ""
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return ""


def refuse(event: dict) -> str:
    """Why this call is refused; "" to let it run."""
    tool, args = str(event.get("tool_name") or ""), event.get("tool_input")
    if tool.rsplit("__", 1)[-1] not in TOOLS or not isinstance(args, dict):
        return ""
    return helper(args) if tool in ("Agent", "Task") else review(tool, args)


def noted() -> dict[str, dict]:
    return {h: e for h, e in homewatch.read(READY).items() if isinstance(e, dict) and isinstance(e.get("time"), (int, float))}


def passed(sha: str, why: str, host: str = "", project: str = "", iid: str = "") -> None:
    """Note that a review of this head may be asked for, keeping the newest."""
    keep({**noted(), sha: {"at": f"{datetime.now():%Y-%m-%d %H:%M}", "time": time.time(), "why": why, "host": host, "project": project, "iid": iid}})


def failed(sha: str) -> None:
    """This head is not ready, whatever an earlier reading said."""
    keep({h: e for h, e in noted().items() if not (h.startswith(sha) or sha.startswith(h))})


def keep(found: dict) -> None:
    newest = sorted(found.items(), key=lambda x: x[1]["time"])[-KEPT:]
    READY.parent.mkdir(parents=True, exist_ok=True)
    tmp = READY.with_name(f"{READY.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(dict(newest), indent=1) + "\n", encoding="utf-8")
    tmp.replace(READY)
