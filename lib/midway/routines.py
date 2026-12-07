"""The scheduled routines an install depends on: which it should have, which exist, and which are missing or stale.

An install keeps three kinds:
- The framework's desktop tasks: the hourly check-in watchdog, and the restart task that brings home back after it clears.
  Only a session in the Claude desktop app can make them (its scheduled-task tools), so the command line names them and
  the orchestrator's home session creates them. The app keeps each as a folder `scheduled-tasks/<id>/` in Claude Code's
  configuration folder, with the prompt in `SKILL.md` after its front matter: so this module can tell which exist and
  whether each prompt is the one Midway prints now, but not their schedule or whether they are switched on.
- The refresh jobs, which the command line schedules itself (launchd or systemd, `jobs.py`).
- The install's own routines: `mw:Routine` facts in the ontology (a daily check, a weekly report), each a desktop task
  with its id, cron schedule and prompt. A personal one (in the principal or install graph) is this install's own; one in
  the business's graphs runs once, on the maintainer's install, as a shared refresh job does.

Session start names whatever is missing or stale, so it is never left to memory, and `midway routines` lists them all."""
import os
import re
import subprocess
import sys
from pathlib import Path

from . import jobs
from .home import settings

# Problems: what session start names. The other states are fine, or someone's choice.
MISSING, STALE = "missing", "stale"
PROBLEMS = (MISSING, STALE)
DECLARED = """SELECT ?r ?g ?id (SAMPLE(?l) AS ?label) (SAMPLE(?s) AS ?schedule) (SAMPLE(?p) AS ?prompt) (SAMPLE(?m) AS ?model)
  WHERE { GRAPH ?g { ?r a mw:Routine } ?r mw:taskId ?id ; mw:prompt ?p .
  FILTER (?g NOT IN (g:schema, g:inferred)) FILTER NOT EXISTS { ?r mw:retired true }
  OPTIONAL { ?r rdfs:label ?l } OPTIONAL { ?r mw:schedule ?s } OPTIONAL { ?r mw:model ?m } }
  GROUP BY ?r ?g ?id ORDER BY ?id"""


def tasks_folder() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "scheduled-tasks"


def desktop() -> bool:
    """Whether this install uses the Claude desktop app: it has made a scheduled task, or this is one of its sessions."""
    return tasks_folder().is_dir() or os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "claude-desktop"


def saved_prompt(task_id: str) -> str | None:
    """A desktop task's prompt as the app keeps it, or None when there is no such task."""
    try:
        text = (tasks_folder() / task_id / "SKILL.md").read_text()
    except OSError:
        return None
    if text.startswith("---"):
        end = text.find("\n---", 3)
        text = text[end + 4:] if end >= 0 else text
    return text.strip()


def same(a: str, b: str) -> bool:
    return a.split() == b.split()


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "orchestrator"


def framework(o, use_desktop: bool) -> list[dict]:
    """The check-in watchdog and the restart task, named after the orchestrator."""
    from .restart import task
    who = (o.run("principal") or [{}])[0]
    name = who.get("orchestratorName") or "Orchestrator"
    watchdog = {"id": f"{slug(name)}-checkin-watchdog", "title": f"{name} check-in watchdog", "kind": "desktop",
                "schedule": "hourly", "prompt": task("watchdog", o=o),
                "how": ("Hourly (any minute past the hour), on the model the principal's rules choose for it, else the cheapest, "
                        "in a permission mode that lets it run midway, message home and archive its own earlier runs.")}
    restart = {"id": f"{slug(name)}-restart", "title": f"{name} restart after a clear", "kind": "desktop", "schedule": "armed",
               "how": "No schedule of its own: `midway restart arm` gives the one-time time to fire it at, before home clears."}
    home = re.search(r"\blocal_[\w-]+", saved_prompt(restart["id"]) or "")
    restart["prompt"] = (task("restart", home[0], o=o) if home else
                         "Home makes it: the prompt `midway restart task --home <home's local_ id>` prints.")
    restart["needs_home"] = not home
    found = [watchdog, restart]
    for r in found:
        r["state"] = desktop_state(r) if use_desktop else "no desktop app"
    return found


def desktop_state(r: dict) -> str:
    saved = saved_prompt(r["id"])
    if saved is None:
        return MISSING
    return "present" if r.get("needs_home") or same(saved, r["prompt"]) else STALE


def declared(o, use_desktop: bool) -> list[dict]:
    """The install's own routines, from the ontology."""
    from . import org
    found = []
    for row in o.select(DECLARED):
        graph = row["g"].removeprefix("g:")
        r = {"id": row["id"], "title": row.get("label") or row["id"], "kind": "desktop", "schedule": row.get("schedule") or "",
             "prompt": row["prompt"], "model": row.get("model") or "", "graph": graph,
             "how": f"Declared in the ontology ({row['r']}, graph {graph})."}
        if not org.personal(graph) and not org.maintainer():
            r["state"] = "maintainer's install"
        elif not use_desktop:
            r["state"] = MISSING
            r["how"] += " It needs the Claude desktop app, which this install has not used."
        else:
            r["state"] = desktop_state(r)
        found.append(r)
    return found


def scheduled() -> set[str]:
    """The refresh jobs this machine has scheduled and loaded."""
    names = list(jobs.JOBS)
    if sys.platform == "darwin":
        agents = Path.home() / "Library" / "LaunchAgents"
        try:
            listed = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout.split()
        except OSError:
            return set()
        return {n for n in names if f"dev.midway.{n}" in listed and (agents / f"dev.midway.{n}.plist").exists()}
    if sys.platform.startswith("linux"):
        units = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
        written = [n for n in names if (units / f"midway-{n}.timer").exists()]  # systemctl prints nothing for a unit it lacks
        if not written:
            return set()
        try:
            told = subprocess.run(["systemctl", "--user", "is-enabled", *(f"midway-{n}.timer" for n in written)],
                                  capture_output=True, text=True).stdout.split()
        except OSError:
            return set()
        return {n for n, state in zip(written, told) if state == "enabled"}
    return set()


def refresh_jobs() -> list[dict]:
    run, off = settings()["jobs"].get("run", "local"), jobs.turned_off()
    loaded = scheduled() if run == "local" else set()
    found = []
    for name, j in jobs.JOBS.items():
        r = {"id": f"job-{name}", "title": f"Refresh job {name}", "kind": "job", "schedule": j["every"], "prompt": "",
             "how": f"{j['what']} Scheduled by `midway routines install` (or `midway jobs install`) with launchd or systemd."}
        if run == "off" or name in off:
            r["state"] = "off"
            r["how"] += " Turned off in settings.json (jobs.run, or jobs.off)."
        elif jobs.shared(name):
            r["state"] = "maintainer's install"
        elif run == "cloud":
            r["state"] = "cloud"
            r["how"] = f"A cloud scheduled task (the schedule skill) with the prompt 'Run the Midway refresh job {name}.'"
        elif sys.platform not in ("darwin",) and not sys.platform.startswith("linux"):
            r["state"] = "unsupported"
        else:
            r["state"] = "present" if name in loaded else MISSING
        found.append(r)
    return found


def every(o=None) -> list[dict]:
    """Every routine this install should have, with its state."""
    from .ontology import Ontology
    o = o or Ontology()
    use_desktop = desktop()
    return framework(o, use_desktop) + refresh_jobs() + declared(o, use_desktop)


def problems(o=None) -> list[dict]:
    return [r for r in every(o) if r["state"] in PROBLEMS]


def session_note(o) -> str:
    """What session start says: nothing when every routine is there, else each missing or stale one and what to do."""
    try:
        wrong = problems(o)
    except Exception as e:  # noqa: BLE001 - never fail a session for it, never stay quiet either
        return f"\n\n## Routines\nMidway could not check this install's scheduled routines ({str(e)[:150]}): run `midway routines`.\n"
    if not wrong:
        return ""
    named = ", ".join(f"{r['id']} ({r['state']})" for r in wrong[:8]) + (f" and {len(wrong) - 8} more" if len(wrong) > 8 else "")
    desk = [r for r in wrong if r["kind"] == "desktop"]
    jobs_ = [r for r in wrong if r["kind"] == "job"]
    out = f"\n\n## Routines\n{len(wrong)} scheduled routine{'s' if len(wrong) != 1 else ''} this install depends on: {named}."
    if jobs_:
        out += " `midway routines install` schedules the refresh jobs on this machine."
    if desk:
        out += (" Desktop tasks are made only by the home session, with the scheduled-task tools: create or update each there "
                "now with the id, title, schedule and exact prompt `midway routines show <id>` prints (sessions skill, Routines).")
    return out + " Until then this install does not wake or refresh by itself.\n"


def table(found: list[dict]):
    width = max([len(r["id"]) for r in found] + [2])
    print(f"{'id':{width}}  {'kind':7}  {'schedule':12}  state")
    for r in found:
        print(f"{r['id']:{width}}  {r['kind']:7}  {r['schedule'][:12]:12}  {r['state']}")


def show(found: list[dict], task_id: str):
    match = [r for r in found if r["id"] == task_id]
    if not match:
        raise SystemExit(f"No routine {task_id}. One of: {', '.join(r['id'] for r in found)}")
    r = match[0]
    print(f"id: {r['id']}\ntitle: {r['title']}\nkind: {r['kind']}\nschedule: {r['schedule']}\nstate: {r['state']}")
    if r.get("model"):
        print(f"model: {r['model']}")
    print(f"how: {r['how']}")
    if r["prompt"]:
        print(f"prompt:\n{r['prompt']}")


def main(args):
    if args.routines == "install":
        lines = jobs.install()
        print("\n".join(lines))
    found = every()
    if args.routines == "show":
        return show(found, args.id)
    table(found)
    wrong = [r for r in found if r["state"] in PROBLEMS]
    if args.routines == "install" and any(r["kind"] == "desktop" for r in wrong):
        print("\nOnly the desktop app's home session can make these: "
              + ", ".join(r["id"] for r in wrong if r["kind"] == "desktop") + " (`midway routines show <id>`).")
    if getattr(args, "check", False) and wrong:
        raise SystemExit(f"{len(wrong)} routine(s) missing or stale.")
