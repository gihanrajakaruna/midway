"""Approve and merge merge requests the way the ontology says, so the token and the checks live in code.

The code host is the tool the ontology names for the capability "code host": GitLab (`glab`) or GitHub (`gh`).
An approval runs as a review account the ontology names on a code-host binding (mw:account, with the token's
name in mw:tokenName). It only approves, only on the head the reviewer checked, and never prints the token.
A merge runs as the principal's own login, and only when the merge request is clean at that moment.
"""
import json
import os
import subprocess
import sys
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


def approve(project: str, iid: str, account: str, sha: str):
    token = token_for(account)
    (approve_github if provider() == "github" else approve_gitlab)(project, iid, account, sha, token)


def merge(project: str, iid: str, sha: str):
    (merge_github if provider() == "github" else merge_gitlab)(project, iid, sha)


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

PR_FIELDS = "headRefOid,baseRefName,isDraft,state,author,mergeable,mergeStateStatus,reviewDecision,statusCheckRollup"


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


def merge_github(project: str, number: str, sha: str):
    pr = pull(project, number)
    behind = json.loads(run(["gh", "api", f"repos/{project}/compare/{quote(pr['baseRefName'], safe='')}...{pr['headRefOid']}"],
                            "GitHub")).get("behind_by", 0)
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
