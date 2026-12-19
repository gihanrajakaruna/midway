"""Approve, comment on, decline and merge merge requests the way the ontology says, so the token and the checks live in code.

The code host is the tool the ontology names for the capability "code host": GitLab (`glab`) or GitHub (`gh`).
A review account the ontology names on a code-host binding (mw:account, with the token's name in mw:tokenName) acts
only on a merge request it is a reviewer of, only on the head it reviewed, and never prints the token. Before it acts,
the code host is asked whose token it is, so a token that signs in as anyone else (the principal's own, say) is refused
before anything is posted. It can approve, post one comment (its review's findings), or decline: close a merge request
that is behind its target, with a comment saying why. A merge runs as the principal's own login, and only when the
merge request is clean at that moment. An approval is refused from a session that does a run record's work: one that
bound itself to it or ran its gates (`records.authored`), whichever account it would approve as; and from one that made
any of the change's commits, as git noted them (`commits.py`).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from urllib.parse import quote

from .ontology import Ontology, literal

OK_CHECKS = {"SUCCESS", "SKIPPED", "NEUTRAL"}


def provider() -> str:
    """The code host the ontology names and this machine can reach: "gitlab" or "github"."""
    from .tools import resolve
    rows = resolve("code host")
    chosen = [r for r in rows if r.get("use")] or rows
    for row in chosen:
        name = (row.get("provider") or "").lower()
        if name in ("gitlab", "github"):
            return name
    sys.exit("The ontology names no GitLab or GitHub tool for the capability code host.")


def token_for(account: str) -> str:
    from .tools import LIVE  # a retired binding's token is never used, so a corrected account signs in as itself
    rows = Ontology().select(f"SELECT ?token WHERE {{ ?b a mw:Binding ; mw:account {literal(account)} ; mw:tokenName ?token . {LIVE} }}")
    if not rows:
        sys.exit(f"The ontology names no binding for the account {account}.")
    from .secrets import get
    name = rows[0]["token"]
    token = get(name)
    if not token:
        sys.exit(f"{name} is not in the environment, the keychain or the shared store.")
    return token


def run(args: list[str], host: str, env: dict | None = None, secret: str = "") -> str:
    done = subprocess.run(args, capture_output=True, text=True, env=env)
    if done.returncode:
        err = done.stderr.replace(secret, "***") if secret else done.stderr
        sys.exit(f"{host} refused {' '.join(args[1:3])}: {err.strip()[:200]}")
    return done.stdout


def signed_in(account: str) -> str:
    """The account's token, once the code host says it signs in as that account."""
    token = token_for(account)
    github = provider() == "github"
    who = json.loads(run(["gh", "api", "user"] if github else ["glab", "api", "user"], "GitHub" if github else "GitLab",
                         {**os.environ, "GH_TOKEN" if github else "GITLAB_TOKEN": token}, token))
    name = who.get("login") if github else who.get("username")
    if name != account:
        sys.exit(f"Nothing done: the token named for {account} signs in as {name or 'no one'}.")
    return token


def body_of(path: str) -> str:
    text = (sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()).strip()
    if not text:
        sys.exit("Nothing posted: the comment is empty.")
    from .org import SECRET
    if SECRET.search(text):  # a comment is published: a file the command can read is never a way to post a secret
        sys.exit("Nothing posted: the comment looks like it holds a secret. Keep it in the keychain, not in a comment.")
    return text


def commits_of(project: str, iid: str) -> list[dict]:
    """Every commit of the merge request ({sha, at, subject}), read as the principal's own login."""
    github, rows = provider() == "github", []
    base = f"repos/{project}/pulls/{iid}" if github else f"projects/{quote(project, safe='')}/merge_requests/{iid}"
    for page in range(1, 100):
        path = f"{base}/commits?per_page=100&page={page}"
        found = json.loads(run(["gh", "api", path], "GitHub")) if github else api(path)
        rows += found
        if len(found) < 100:
            break
    if github and len(rows) >= 250:  # GitHub lists no more than 250 of a pull request's commits
        sys.exit("Not approved: this session has made commits, and GitHub lists too few of this pull request's to tell whether "
                 "one is here. A fresh session that has made none reviews the head and approves it.")
    return [{"sha": r["sha"] if github else r["id"],
             "at": int(datetime.fromisoformat(r["commit"]["author"]["date"] if github else r["authored_date"]).timestamp()),
             "subject": " ".join((r["commit"]["message"] if github else r["message"]).strip().partition("\n\n")[0].splitlines())}
            for r in rows]


def approve(project: str, iid: str, account: str, sha: str):
    from .commits import own
    from .records import authored
    work = authored()  # the code host sees one login for everyone's work, so only the session tells author from reviewer
    if work:
        sys.exit(f"Not approved: this session does the work of run record {work}, so it is no independent reviewer, and "
                 "neither is a subagent it starts. A fresh session with no part in a change reviews the head and approves it.")
    made = own(lambda: commits_of(project, iid))
    if made:
        sys.exit(f"Not approved: this session made commit {made[0][:10]} of this change, so it is no independent reviewer, and "
                 "neither is a subagent it starts. A fresh session with no part in a change reviews the head and approves it.")
    token = signed_in(account)
    (approve_github if provider() == "github" else approve_gitlab)(project, iid, account, sha, token)


def comment(project: str, iid: str, account: str, sha: str, path: str):
    body = body_of(path)
    token = signed_in(account)
    if token in body:
        sys.exit("Nothing posted: the comment holds the review account's own token.")
    (comment_github if provider() == "github" else comment_gitlab)(project, iid, account, sha, token, body)


def decline(project: str, iid: str, account: str, sha: str, path: str):
    body = body_of(path)
    token = signed_in(account)
    if token in body:
        sys.exit("Nothing posted: the comment holds the review account's own token.")
    (decline_github if provider() == "github" else decline_gitlab)(project, iid, account, sha, token, body)


def ready(project: str, iid: str, sha: str, why: str | None):
    """Whether a review of this head may be asked for: it is the head, level with its target, its pipeline passed, and each
    result settings review_gate.results names is in: {"name", "note": a pattern in a note made since the head came, which may
    hold {sha} where the note names the head it read} or {"name", "status": a pattern in a commit status's name}, with
    "projects", a pattern, where only some projects have it. A gate that cannot be read is said and holds nothing up."""
    from . import callguard, memory, stage, starts
    if not re.fullmatch(r"[0-9a-f]{8,40}", sha):
        sys.exit("Give the head's commit, at least its first 8 characters.")
    given = (callguard.gate() or {}).get("results")
    wanted, unread, host = [], [], ""
    for w in given if isinstance(given, list) else []:
        try:
            if re.search(w.get("projects") or "", project) and re.compile(w.get("status") or w["note"]):
                wanted.append(w)
        except (re.error, AttributeError, KeyError, TypeError) as e:
            unread.append(f"a result in settings review_gate.results ({e!r})")
    try:
        host = provider()
        head, problems, more = (ready_gitlab if host == "gitlab" else ready_github)(project, iid, sha, wanted)
        unread += more
    except (SystemExit, Exception) as e:  # noqa: BLE001 - the code host did not answer
        if re.search(r"\b404\b|not found|could not resolve to a pullrequest", str(e), re.I):  # it answered: there is no such merge request
            sys.exit(f"{project} {iid} was not found on the code host: check the project and the number. Nothing was noted.")
        head, problems = sha, []
        unread.append(f"the merge request ({str(e)[:160]})")
    for u in unread:
        print(f"Not checked, since it could not be read: {u}.")
    if problems and not why:
        callguard.failed(sha)
        coming = starts.after_ready(project, iid, head, passed=False)
        sys.exit(f"Not ready for review: {'; '.join(problems)}. Ask once these are settled, or give a reason: --except \"<why>\"."
                 + (f"\n{coming}" if coming else ""))
    if problems:
        memory.log(f"Review of {project} {iid} at {head[:10]} asked for as an exception ({'; '.join(problems)}): {why}")
    callguard.passed(head, why or ("not read: " + "; ".join(unread) if unread else "gates held"), host, project, iid)
    stage.ended(f"Asking for review of {project} {iid} at {head[:10]}", review=True)  # what the session read to build this head is done with
    print(f"{project} {iid} at {head[:10]}: " + (f"an exception, logged ({'; '.join(problems)})." if problems else
                                                "ready for review" + (", as far as it could be read" if unread else "") + ". Ask for review of this head now, from every reviewer at once and only those that have reviewed no earlier head, and answer all their findings in one new head."))
    coming = starts.after_ready(project, iid, head, passed=True)
    if coming:
        print(coming)


def result_in(wanted: dict, found: list[dict], sha: str, since: str) -> str:
    """"" once this result is in for the head; else what is missing."""
    name = wanted.get("name") or "a result"
    if wanted.get("status"):
        newest: dict[str, str] = {}
        for s in found:  # the newest first
            if re.search(wanted["status"], s.get("name") or ""):
                newest.setdefault(s["name"], s.get("status") or "unknown")
        bad = [f"{name} is {state}" for state in newest.values() if state != "success"]
        return bad[0] if bad else "" if newest else f"{name} has not reported on this head"
    pattern = wanted["note"].replace("{sha}", sha)
    return "" if any(re.search(pattern, n.get("body") or "") and (pattern != wanted["note"] or (n.get("created_at") or "") >= since) for n in found) \
        else f"{name} has not reported on this head"


def ready_gitlab(project: str, iid: str, sha: str, wanted: list[dict]) -> tuple[str, list[str], list[str]]:
    base = f"projects/{quote(project, safe='')}/merge_requests/{iid}"
    mr = api(base + "?include_diverged_commits_count=true")
    head = mr["sha"]
    if not head.startswith(sha):
        return sha, [f"its head is now {head[:10]}, not {sha[:10]}"], []
    pipeline, behind, unread = mr.get("head_pipeline") or {}, mr.get("diverged_commits_count"), []
    status = pipeline.get("status")
    try:
        since = next(v["created_at"] for v in api(base + "/versions") if v["head_commit_sha"] == head)
    except (SystemExit, Exception) as e:  # noqa: BLE001
        since = ""
        unread.append(f"when this head came ({str(e)[:120]})")
    # a pipeline of the merged result runs on a commit of its own, so only its time ties it to the head
    merged = str(pipeline.get("ref")).endswith(("/merge", "/train")) and (pipeline.get("created_at") or "") >= since
    old = pipeline.get("sha") not in (None, head) and not merged
    problems = [why for why, bad in (("no pipeline has run on this head", old),
                                     (f"its pipeline is {status or 'not there'}", not old and status != "success"),
                                     (f"it is {behind} commits behind its target", behind),
                                     ("it has conflicts", mr.get("has_conflicts"))) if bad]
    reads = {"note": base + "/notes?per_page=100&sort=desc",
             "status": f"projects/{quote(project, safe='')}/repository/commits/{head}/statuses?per_page=100&order_by=id&sort=desc"}
    pages: dict[str, list] = {}  # each page once, however many results read it
    for w in wanted:
        kind = "status" if w.get("status") else "note"
        try:
            if kind not in pages:
                pages[kind] = api(reads[kind])
            missing = result_in(w, pages[kind], head, since)
        except (SystemExit, Exception) as e:  # noqa: BLE001 - one gate that cannot be read leaves the rest
            unread.append(f"{w.get('name') or 'a result'} ({str(e)[:120]})")
            continue
        if missing:
            problems.append(missing)
    return head, problems, unread


def ready_github(project: str, number: str, sha: str, wanted: list[dict]) -> tuple[str, list[str], list[str]]:
    pr = pull(project, number)  # on GitHub each automatic review and scan is a check on the head
    head = pr["headRefOid"]
    if not head.startswith(sha):
        return sha, [f"its head is now {head[:10]}, not {sha[:10]}"], []
    names = [str(c.get("name") or c.get("context") or "") for c in pr.get("statusCheckRollup") or []]
    problems = failing_checks(pr) + [f"{w.get('name')} has not reported on this head" for w in wanted
                                     if w.get("status") and not any(re.search(w["status"], n) for n in names)]
    unread = [f"{w.get('name')} (on GitHub a result is named by its check, with \"status\")" for w in wanted if not w.get("status")]
    try:
        behind = behind_github(project, pr)
    except (SystemExit, Exception) as e:  # noqa: BLE001 - what was read still counts
        behind = 0
        unread.append(f"whether it is behind its target ({str(e)[:120]})")
    return head, problems + ([f"it is {behind} commits behind its target"] if behind else []), unread


def still_open(project: str, iid: str) -> bool | None:
    """Whether the merge request is still open; None where the code host cannot say."""
    try:
        if provider() == "github":
            return str(pull(project, iid).get("state") or "").upper() == "OPEN"
        return str(api(f"projects/{quote(project, safe='')}/merge_requests/{iid}").get("state") or "") == "opened"
    except (SystemExit, Exception):  # noqa: BLE001 - unread is no answer
        return None


def merge(project: str, iid: str, sha: str):
    (merge_github if provider() == "github" else merge_gitlab)(project, iid, sha)
    from . import stage, starts
    starts.settle_merged(project, iid)
    stage.ended(f"Merging {project} {iid}")


# ----- GitLab -----

def api(path: str) -> dict:
    """Read GitLab as the principal's own glab login."""
    return json.loads(run(["glab", "api", path], "GitLab"))


def state(project: str, iid: str) -> tuple[dict, dict]:
    base = f"projects/{quote(project, safe='')}/merge_requests/{iid}"
    return api(base + "?include_diverged_commits_count=true"), api(base + "/approvals")


def approve_gitlab(project: str, iid: str, account: str, sha: str, token: str):
    mr, _ = state(project, iid)
    if mr["sha"] != sha or mr["draft"] or mr["state"] != "opened" or mr["author"]["username"] == account:
        sys.exit(f"Not approved: the head is {mr['sha'][:10]}, draft {mr['draft']}, state {mr['state']}, author {mr['author']['username']}.")
    run(["glab", "mr", "approve", iid, "-R", project, "--sha", sha], "GitLab", {**os.environ, "GITLAB_TOKEN": token}, token)
    _, approvals = state(project, iid)
    print(f"Approved as {account} on {sha[:10]}. Approved by: {', '.join(a['user']['username'] for a in approvals['approved_by'])}; "
          f"{approvals['approvals_left']} left.")


def reviewable_gitlab(project: str, iid: str, account: str, sha: str) -> dict:
    """The merge request, when the account may act on it: open, at the head reviewed, and the account one of its reviewers."""
    mr, _ = state(project, iid)
    reviewers = [r["username"] for r in mr.get("reviewers") or []]
    problems = [p for p, bad in [
        (f"the head is {mr['sha'][:10]}, not {sha[:10]}", mr["sha"] != sha),
        (f"it is {mr['state']}", mr["state"] != "opened"),
        (f"{account} is not one of its reviewers", account not in reviewers),
        (f"{account} is its author", mr["author"]["username"] == account),
    ] if bad]
    if problems:
        sys.exit("Nothing done: " + "; ".join(problems) + ".")
    return mr


def note_gitlab(project: str, iid: str, account: str, token: str, body: str) -> str:
    path = f"projects/{quote(project, safe='')}/merge_requests/{iid}/notes"
    note = json.loads(run(["glab", "api", "-X", "POST", path, "-f", f"body={body}"], "GitLab",
                          {**os.environ, "GITLAB_TOKEN": token}, token))
    author = (note.get("author") or {}).get("username")
    if author != account:
        sys.exit(f"GitLab posted note {note.get('id')} as {author}, not {account}: delete it.")
    return str(note.get("id"))


def comment_gitlab(project: str, iid: str, account: str, sha: str, token: str, body: str):
    reviewable_gitlab(project, iid, account, sha)
    print(f"Posted note {note_gitlab(project, iid, account, token, body)} on !{iid} as {account}, on {sha[:10]}.")


def decline_gitlab(project: str, iid: str, account: str, sha: str, token: str, body: str):
    mr = reviewable_gitlab(project, iid, account, sha)
    behind = mr.get("diverged_commits_count")
    if not behind:
        sys.exit(f"Not declined: !{iid} is not behind its target.")
    note = note_gitlab(project, iid, account, token, body)
    closed = json.loads(run(["glab", "api", "-X", "PUT", f"projects/{quote(project, safe='')}/merge_requests/{iid}",
                             "-f", "state_event=close"], "GitLab", {**os.environ, "GITLAB_TOKEN": token}, token))
    if closed.get("state") != "closed":
        sys.exit(f"Note {note} is posted, but GitLab left !{iid} {closed.get('state')}.")
    print(f"Declined !{iid} as {account}: {behind} commits behind its target; note {note} says why.")


def merge_gitlab(project: str, iid: str, sha: str):
    mr, approvals = state(project, iid)
    pipeline = (mr.get("head_pipeline") or {}).get("status")
    problems = [p for p, bad in [
        (f"the head is {mr['sha'][:10]}, not {sha[:10]}", mr["sha"] != sha),
        ("it is a draft", mr["draft"]),
        ("it has conflicts", mr["has_conflicts"]),
        (f"it is {mr.get('diverged_commits_count')} commits behind its target", mr.get("diverged_commits_count")),
        (f"{approvals['approvals_left']} approvals are still needed", approvals["approvals_left"]),
        (f"the head pipeline is {pipeline}", pipeline != "success"),
        (f"GitLab says {mr['detailed_merge_status']}", mr["detailed_merge_status"] != "mergeable"),
    ] if bad]
    if problems:
        sys.exit("Not merged: " + "; ".join(problems) + ".")
    run(["glab", "mr", "merge", iid, "-R", project, "--sha", sha, "--yes"], "GitLab")
    print(f"Merged !{iid} at {sha[:10]} as the principal's login.")


# ----- GitHub -----

PR_FIELDS = ("headRefOid,baseRefName,isDraft,state,author,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup,"
             "reviewRequests,latestReviews")


def pull(project: str, number: str) -> dict:
    """Read a pull request as the principal's own gh login."""
    return json.loads(run(["gh", "pr", "view", number, "-R", project, "--json", PR_FIELDS], "GitHub"))


def failing_checks(pr: dict) -> list[str]:
    """Checks on the head that have not passed. With no checks at all, the head has not passed either."""
    checks = pr.get("statusCheckRollup") or []
    if not checks:
        return ["no checks ran on the head"]
    bad = []
    for c in checks:
        result = (c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
        if result not in OK_CHECKS:
            bad.append(f"{c.get('name') or c.get('context')} is {result.lower() or 'pending'}")
    return bad


def approve_github(project: str, number: str, account: str, sha: str, token: str):
    pr = pull(project, number)
    if pr["headRefOid"] != sha or pr["isDraft"] or pr["state"] != "OPEN" or pr["author"]["login"] == account:
        sys.exit(f"Not approved: the head is {pr['headRefOid'][:10]}, draft {pr['isDraft']}, state {pr['state']}, author {pr['author']['login']}.")
    run(["gh", "api", "-X", "POST", f"repos/{project}/pulls/{number}/reviews", "-f", f"commit_id={sha}", "-f", "event=APPROVE"],
        "GitHub", {**os.environ, "GH_TOKEN": token}, token)
    print(f"Approved as {account} on {sha[:10]}. Review decision: {pull(project, number)['reviewDecision'] or 'none required'}.")


def behind_github(project: str, pr: dict) -> int:
    return json.loads(run(["gh", "api", f"repos/{project}/compare/{quote(pr['baseRefName'], safe='')}...{pr['headRefOid']}"],
                          "GitHub")).get("behind_by", 0)


def reviewable_github(project: str, number: str, account: str, sha: str) -> dict:
    """The pull request, when the account may act on it: open, at the head reviewed, and the account asked to review it
    (GitHub drops the request once its review is in, so a review of its own counts too)."""
    pr = pull(project, number)
    reviewers = {r.get("login") for r in pr.get("reviewRequests") or []} | \
                {(r.get("author") or {}).get("login") for r in pr.get("latestReviews") or []}
    problems = [p for p, bad in [
        (f"the head is {pr['headRefOid'][:10]}, not {sha[:10]}", pr["headRefOid"] != sha),
        (f"it is {pr['state'].lower()}", pr["state"] != "OPEN"),
        (f"{account} is not one of its reviewers", account not in reviewers),
        (f"{account} is its author", pr["author"]["login"] == account),
    ] if bad]
    if problems:
        sys.exit("Nothing done: " + "; ".join(problems) + ".")
    return pr


def note_github(project: str, number: str, account: str, token: str, body: str) -> str:
    note = json.loads(run(["gh", "api", "-X", "POST", f"repos/{project}/issues/{number}/comments", "-f", f"body={body}"],
                          "GitHub", {**os.environ, "GH_TOKEN": token}, token))
    author = (note.get("user") or {}).get("login")
    if author != account:
        sys.exit(f"GitHub posted comment {note.get('id')} as {author}, not {account}: delete it.")
    return str(note.get("id"))


def comment_github(project: str, number: str, account: str, sha: str, token: str, body: str):
    reviewable_github(project, number, account, sha)
    print(f"Posted comment {note_github(project, number, account, token, body)} on #{number} as {account}, on {sha[:10]}.")


def decline_github(project: str, number: str, account: str, sha: str, token: str, body: str):
    pr = reviewable_github(project, number, account, sha)
    behind = behind_github(project, pr)
    if not behind:
        sys.exit(f"Not declined: #{number} is not behind its target.")
    note = note_github(project, number, account, token, body)
    closed = json.loads(run(["gh", "api", "-X", "PATCH", f"repos/{project}/pulls/{number}", "-f", "state=closed"],
                            "GitHub", {**os.environ, "GH_TOKEN": token}, token))
    if closed.get("state") != "closed":
        sys.exit(f"Comment {note} is posted, but GitHub left #{number} {closed.get('state')}.")
    print(f"Declined #{number} as {account}: {behind} commits behind its target; comment {note} says why.")


def merge_github(project: str, number: str, sha: str):
    pr = pull(project, number)
    behind = behind_github(project, pr)
    problems = [p for p, bad in [
        (f"the head is {pr['headRefOid'][:10]}, not {sha[:10]}", pr["headRefOid"] != sha),
        (f"it is {pr['state'].lower()}", pr["state"] != "OPEN"),
        ("it is a draft", pr["isDraft"]),
        ("it has conflicts", pr["mergeable"] == "CONFLICTING"),
        (f"it is {behind} commits behind its target", behind),
        (f"its review decision is {(pr['reviewDecision'] or '').lower()}", pr["reviewDecision"] in ("REVIEW_REQUIRED", "CHANGES_REQUESTED")),
        *[(c, True) for c in failing_checks(pr)],
        (f"GitHub says {(pr['mergeStateStatus'] or '').lower()}", pr["mergeStateStatus"] not in ("CLEAN", "HAS_HOOKS")),
    ] if bad]
    if problems:
        sys.exit("Not merged: " + "; ".join(problems) + ".")
    repo = json.loads(run(["gh", "api", f"repos/{project}"], "GitHub"))
    method = next((m for m, key in [("--merge", "allow_merge_commit"), ("--squash", "allow_squash_merge"),
                                    ("--rebase", "allow_rebase_merge")] if repo.get(key)), "--merge")
    run(["gh", "pr", "merge", number, "-R", project, method, "--match-head-commit", sha], "GitHub")
    print(f"Merged #{number} at {sha[:10]} as the principal's login.")
