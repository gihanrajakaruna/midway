"""Play one manual production deploy job, only when every guard the ontology sets passes, and wait for it.

Midway names no product. The tool that provides mw:Deploy defines the operations in its binding (see operations.py),
each with {project} filled with the URL-encoded project path and {job} with the job's id:

- `job` prints the job as JSON: its name, status, ref, and tag (true when the ref is a tag);
- `play` starts a manual job;
- `trace` prints the job's log.

The binding's mw:env holds the guards, so they are the organisation's facts, not Midway's:

- DEPLOY_SCOPE: the project path prefix production deploys are allowed under;
- DEPLOY_JOBS: the production deploy jobs' names, space-separated;
- RELEASE_TAG: a regular expression the job's ref must match, and the ref must be a tag;
- DEPLOY_BARRED: job ids or project@ref pairs the principal has barred, space-separated (optional);
- DEPLOY_CHANGE_STATUS: the status the change must be in, read through the change-management tool's `status`
  operation (prints the status of {id}).

The job must be manual and every guard must pass; otherwise nothing is played and every failed guard is listed.
Once played, the job is read every 15 seconds for up to 15 minutes, and the last lines of its log and how it ended
are printed. Only this move is offered here, so a permission rule for this command grants nothing else.
"""
from __future__ import annotations

import json
import re
import sys
import time
from urllib.parse import quote

from .operations import needed

GUARDS = ("DEPLOY_SCOPE", "DEPLOY_JOBS", "RELEASE_TAG", "DEPLOY_CHANGE_STATUS")
DONE = {"success", "failed", "canceled", "cancelled", "skipped"}
POLL, POLLS = 15, 60  # seconds between reads, and how many: 15 minutes
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def read_job(ops, values: dict, hint: str = "") -> dict:
    done = ops.run("job", values)
    if done.returncode:
        said = (done.stderr or done.stdout).strip()[:300].rstrip(".")
        sys.exit(f"{ops.tool} could not read job {values['job']}{': ' + said if said else ''}.{hint}")
    try:
        job = json.loads(done.stdout)
    except ValueError:
        sys.exit(f"{ops.tool}'s job operation printed no JSON for job {values['job']}.{hint}")
    return job if isinstance(job, dict) else {}


def change_status(change: str) -> str:
    ops = needed("mw:ChangeManagement", "change management", "status")
    done = ops.run("status", {"id": change})
    if done.returncode:
        sys.exit(f"{ops.tool} could not read the status of {change}: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout.strip()


def problems(project: str, job_id: str, job: dict, env: dict, status: str | None) -> list[str]:
    """Every guard this deploy fails."""
    missing = [g for g in GUARDS if not env.get(g, "").strip()]
    if missing:
        return [f"the deploy binding sets no {', '.join(missing)} (mw:env)"]
    name, ref = job.get("name"), job.get("ref") or ""
    barred = set(env.get("DEPLOY_BARRED", "").split())
    try:
        release = re.fullmatch(env["RELEASE_TAG"], ref)
    except re.error:
        release = None
    wanted = env["DEPLOY_CHANGE_STATUS"].strip()
    return [p for p, bad in [
        (f"{project} is outside {env['DEPLOY_SCOPE']}", not project.startswith(env["DEPLOY_SCOPE"].strip())),
        (f"job {job_id} is {name}, not a production deploy job", name not in env["DEPLOY_JOBS"].split()),
        (f"it is {job.get('status')}, not manual", job.get("status") != "manual"),
        (f"its ref {ref} is not a release tag", not (job.get("tag") is True and release)),
        (f"job {job_id} is barred by the principal", job_id in barred),
        (f"{project}@{ref} is barred by the principal", f"{project}@{ref}" in barred),
        (f"the change is {status or 'unknown'}, not {wanted}", (status or "").lower() != wanted.lower()),
    ] if bad]


def deploy(project: str, job_id: str, change: str):
    ops = needed("mw:Deploy", "deploy", "job", "play", "trace")
    values = {"project": quote(project, safe=""), "job": job_id}
    # A session that knows a deploy job's name tends to give it. Tools differ in how they answer one: an error, no
    # JSON, or JSON for no job at all, so each of those says to give the id. A tool that finds the job by its name is left be.
    named = job_id in ops.env.get("DEPLOY_JOBS", "").split()
    by_id = f" {job_id} is a deploy job's name: give the id of that job in the release's pipeline." if named else ""
    job = read_job(ops, values, hint=by_id)
    status = change_status(change) if ops.env.get("DEPLOY_CHANGE_STATUS", "").strip() else None
    refused = problems(project, job_id, job, ops.env, status)
    if refused:
        sys.exit(f"Not deployed, under {change}: " + "; ".join(refused) + "." + ("" if job.get("name") else by_id))
    played = ops.run("play", values)
    if played.returncode:
        sys.exit(f"{ops.tool} refused to play {job['name']}: {(played.stderr or played.stdout).strip()[:300]}")
    print(f"Playing {job['name']} for {job['ref']} under {change}.", flush=True)
    state = job.get("status")
    for poll in range(POLLS + 1):
        state = read_job(ops, values).get("status")
        if state in DONE or poll == POLLS:
            break
        time.sleep(POLL)
    trace = ops.run("trace", values).stdout
    lines = [ANSI.sub("", line.split("\r")[-1]).strip() for line in trace.splitlines()]
    for line in [line for line in lines if line][-5:]:
        print("  " + line[:220])
    print(f"{job['name']} {job['ref']}: {state if state in DONE else f'still {state} after 15 minutes'}.")
    if state != "success":
        sys.exit(1)
