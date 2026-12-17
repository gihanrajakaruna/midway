"""The scheduled routines an install depends on: which it should have, which exist, and which are missing or stale.

An install keeps three kinds:
- The framework's desktop tasks: the hourly check-in watchdog, and the restart task that brings home back after it clears.
  Only a session in the Claude desktop app can make them (its scheduled-task tools), so the command line names them and
  the orchestrator's home session creates them. The app keeps each as a folder `scheduled-tasks/<id>/` in Claude Code's
  configuration folder, with the prompt in `SKILL.md` after its front matter: so this module can tell which exist and
  whether each prompt is the one Midway prints now, but not their schedule, whether they are switched on, or whether the
  app still has them: it can lose a task and leave its folder. So one whose folder is right is listed as that, FOLDER.
- The refresh jobs, which the command line schedules itself (launchd or systemd, `jobs.py`), unless a desktop task runs
  one instead: its prompt runs the launcher's `jobs run <job>`. One whose agent or timer someone disabled on this machine
  by hand is their choice, not missing.
- The install's own routines: `mw:Routine` facts in the ontology (a daily check, a weekly report), each a desktop task
  with its id, cron schedule and prompt. A personal one (in the principal or install graph) is this install's own; one in
  the business's graphs runs once, on the maintainer's install, as a shared refresh job does.

A routine can also carry a deadline (mw:deadlineMinutes): the most minutes that may pass between two of its runs'
outcomes, which each run reports with `midway routines ran <id> --outcome "..."`. One past it is late, named at session
start, by `midway routines --check` and in each check-in's log line, so a routine that stalls is chased by a fact rather
than by someone noticing.

Session start names whatever is missing, stale or late, so it is never left to memory, and `midway routines` lists them all."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from datetime import datetime

from . import jobs
from .home import HOME, save_settings, settings

# Every routine Midway itself puts in the app's schedule starts its title with this, and its description with INSTALLED,
# so the principal can tell them from their own tasks; a routine the principal or the organisation declares never has it.
# No routine finds itself by its title, so the principal may rename one freely.
LABEL = "\U0001F7E6 Midway \u00b7 "
INSTALLED = "Installed by Midway. "  # plain words: the app writes the description raw on one front-matter line
# Problems: what session start names. The other states are fine, or someone's choice.
MISSING, STALE = "missing", "stale"
PROBLEMS = (MISSING, STALE)
FOLDER = "folder found, not confirmed in the app"  # how a desktop task is listed, which is "present" by its folder alone
DECLARED = """SELECT ?r ?g ?id (SAMPLE(?l) AS ?label) (SAMPLE(?s) AS ?schedule) (SAMPLE(?p) AS ?prompt) (SAMPLE(?m) AS ?model)
  (SAMPLE(?d) AS ?deadline)
  WHERE { GRAPH ?g { ?r a mw:Routine } ?r mw:taskId ?id ; mw:prompt ?p .
  FILTER (?g NOT IN (g:schema, g:inferred)) FILTER NOT EXISTS { ?r mw:retired true }
  OPTIONAL { ?r rdfs:label ?l } OPTIONAL { ?r mw:schedule ?s } OPTIONAL { ?r mw:model ?m } OPTIONAL { ?r mw:deadlineMinutes ?d } }
  GROUP BY ?r ?g ?id ORDER BY ?id"""
RUNS = HOME / "cache" / "routine-runs.json"  # each routine's last outcome, and since when a deadline has been watched


def tasks_folder() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "scheduled-tasks"


def desktop() -> bool:
    """Whether this install uses the Claude desktop app: it has made a scheduled task, or this is one of its sessions."""
    return tasks_folder().is_dir() or os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "claude-desktop"


def saved(task_id: str) -> tuple[str, str] | None:
    """A desktop task's description and prompt as the app keeps them, or None when there is no such task."""
    try:
        text = (tasks_folder() / task_id / "SKILL.md").read_text(errors="replace")
    except OSError:
        return None
    description = ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        head, text = (text[3:end], text[end + 4:]) if end >= 0 else ("", text)
        lines = head.splitlines()
        for n, line in enumerate(lines):
            if line.startswith("description:"):
                value = line.split(":", 1)[1].strip()
                if re.fullmatch(r"[>|](?:[+-]?\d?|\d[+-])", value):  # a folded or literal block: its own indented lines
                    block = []
                    for x in lines[n + 1:]:
                        if x.strip() and not x.startswith((" ", "\t")):
                            break
                        block.append(x.strip())
                    value = " ".join(x for x in block if x)
                elif len(value) > 1 and value[0] == value[-1] == "'":
                    value = value[1:-1].replace("''", "'")
                elif len(value) > 1 and value[0] == value[-1] == '"':
                    value = value[1:-1].replace('\\"', '"')
                description = value
    return description, text.strip()


def saved_prompt(task_id: str) -> str | None:
    found = saved(task_id)
    return found[1] if found else None


def same(a: str, b: str) -> bool:
    return a.split() == b.split()


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "orchestrator"


def orchestrator(o) -> str:
    return (o.run("principal") or [{}])[0].get("orchestratorName") or "Orchestrator"


def watchdog_id(o) -> str:
    """The watchdog task's id: the one already running Midway's watchdog check, else the one named after the orchestrator."""
    return adopted(f"{slug(orchestrator(o))}-checkin-watchdog", "watchdog check")


def framework(o, use_desktop: bool) -> list[dict]:
    """The check-in watchdog and the restart task, named after the orchestrator."""
    from .restart import task
    name = orchestrator(o)
    wid = watchdog_id(o)
    watchdog = {"id": wid, "title": f"{LABEL}{name} check-in watchdog", "kind": "desktop", "schedule": "hourly",
                "description": f"{INSTALLED}Hourly, it wakes the home session of {name} when check-ins have stopped.",
                "prompt": task("watchdog", o=o, task_id=wid),
                "how": ("Hourly (any minute past the hour), on the model the principal's rules choose for it, else the cheapest, "
                        "in a permission mode that lets it run midway, message home and archive its own earlier runs.")}
    restart = {"id": f"{slug(name)}-restart", "title": f"{LABEL}{name} restart after a clear", "kind": "desktop", "schedule": "armed",
               "description": f"{INSTALLED}Armed before the home session of {name} clears, it brings home back.",
               "how": "No schedule of its own: `midway restart arm` gives the one-time time to fire it at, before home clears."}
    restart["id"] = adopted(restart["id"], "restart check")
    held = saved_prompt(restart["id"])
    home = re.search(r"\blocal_[\w-]+", held or "")
    restart["prompt"] = (task("restart", home[0], o=o) if home else
                         "Home makes it: the prompt `midway restart task --home <home's local_ id>` prints.")
    restart["needs_home"] = held is None  # with no task yet, home gives its id; a task whose prompt names none is stale
    found = [watchdog, restart]
    for r in found:
        r["state"] = desktop_state(r) if use_desktop else "no desktop app"
    return found


def adopted(task_id: str, command: str) -> str:
    """The id of the task already doing this job: the expected id when it exists, else the one task whose prompt runs
    Midway's own `<launcher> <command>` (made before Midway named it), so home updates that one instead of making a
    second. A task that only mentions the words is not Midway's; with more than one candidate, none is taken."""
    from .launcher import command as launcher
    if saved(task_id) is not None:
        return task_id
    runs = f"`{launcher()} {command}"
    try:
        held = [p.parent.name for p in tasks_folder().glob("*/SKILL.md") if runs in p.read_text(errors="replace")]
    except OSError:
        return task_id
    return held[0] if len(held) == 1 else task_id


def desktop_state(r: dict) -> str:
    """Missing; stale when its prompt, or a Midway routine's description, is not what Midway gives now; else present."""
    found = saved(r["id"])
    if found is None:
        return MISSING
    description, prompt = found
    if r.get("description") and not same(description, r["description"]):
        return STALE
    return "present" if r.get("needs_home") or same(prompt, r["prompt"]) else STALE


def declared(o, use_desktop: bool) -> list[dict]:
    """The install's own routines, from the ontology."""
    from . import org
    found = []
    for row in o.select(DECLARED):
        graph = row["g"].removeprefix("g:")
        prompt = row["prompt"]
        if row.get("deadline"):  # the run reports its outcome, which its deadline is kept by
            from .launcher import LAUNCHER
            prompt += (f"\n\nWhen the run is done, report it: `{LAUNCHER} routines ran {row['id']} --outcome \"<one line: what "
                       "it found or did>\"`.")
        r = {"id": row["id"], "title": row.get("label") or row["id"], "kind": "desktop", "schedule": row.get("schedule") or "",
             "prompt": prompt, "model": row.get("model") or "", "graph": graph,
             **({"deadline": int(row["deadline"])} if row.get("deadline") else {}),
             "how": f"Declared in the ontology ({row['r']}, graph {graph})."}
        if graph in jobs.JOBS or graph.removeprefix("held-").removeprefix("raised-") in jobs.JOBS:
            r["state"] = "refused"  # a refresh job's graph comes from pages anyone can write: never a scheduled prompt
            r["how"] += " A refresh job's graph never declares a routine: declare it in the principal's graph or a business graph."
        elif (not org.personal(graph) and not org.maintainer()
              and (graph.startswith((org.HELD, org.RAISED)) or graph in org.files())):
            r["state"] = "maintainer's install"  # shared knowledge: kept once, centrally, as a shared refresh job is
        elif not use_desktop:
            r["state"] = MISSING
            r["how"] += " It needs the Claude desktop app, which this install has not used."
        else:
            r["state"] = desktop_state(r)
        found.append(r)
    return found


def runners() -> dict[str, list[str]]:
    """The refresh jobs a desktop task runs instead of this machine's scheduler: each job's name, with the ids of the tasks
    whose prompt runs `<launcher> jobs run <job>`, the launcher by its full path or from the home folder (`~/`, `$HOME/`).
    A task that only names the command, without the launcher's path, is not counted, as `adopted` takes none such."""
    from .launcher import LAUNCHER
    ways = [str(LAUNCHER)]
    try:
        inside = LAUNCHER.relative_to(Path.home())
        ways += [f"{start}/{inside}" for start in ("~", "$HOME", "${HOME}")]
    except ValueError:
        pass
    runs = re.compile(r"(?:%s)\s+jobs\s+run\s+([\w-]+)" % "|".join(map(re.escape, ways)))
    found: dict[str, list[str]] = {}
    try:
        skills = sorted(tasks_folder().glob("*/SKILL.md"))
    except OSError:
        return found
    for skill in skills:
        held = saved(skill.parent.name)
        for job in sorted(set(runs.findall(held[1] if held else ""))):
            if job in jobs.JOBS:
                found.setdefault(job, []).append(skill.parent.name)
    return found


def scheduled(names: list[str]) -> set[str]:
    """Which of these refresh jobs this machine has scheduled and loaded. The scheduler is asked only about jobs whose
    agent or timer file is written, and given five seconds: one that hangs raises, so session start says the check failed
    rather than wait out its hook or call a job missing."""
    if sys.platform == "darwin":
        written = [n for n in names if jobs.agent(n)[1].exists()]
        if not written:
            return set()
        try:
            listed = subprocess.run(["launchctl", "list"], capture_output=True, text=True, timeout=5).stdout.split()
        except OSError:
            return set()
        return {n for n in written if jobs.agent(n)[0] in listed}
    if sys.platform.startswith("linux"):
        written = [n for n in names if (jobs.units() / jobs.timer(n)).exists()]  # systemctl prints nothing for a unit it lacks
        if not written:
            return set()
        try:
            told = subprocess.run(["systemctl", "--user", "is-enabled", *(jobs.timer(n) for n in written)],
                                  capture_output=True, text=True, timeout=5).stdout.split()
        except OSError:
            return set()
        return {n for n, state in zip(written, told) if state == "enabled"}
    return set()


def refresh_jobs() -> list[dict]:
    run, off = settings()["jobs"].get("run", "local"), jobs.turned_off()
    loaded = scheduled(list(jobs.JOBS)) if run != "cloud" else set()
    by_task = runners()
    local = run == "local" and (sys.platform == "darwin" or sys.platform.startswith("linux"))
    unloaded = [n for n in jobs.JOBS if n not in loaded and n not in off and not by_task.get(n)]
    held = jobs.disabled_here(unloaded) if local else set()
    found = []
    for name, j in jobs.JOBS.items():
        r = {"id": f"job-{name}", "title": f"{LABEL}Refresh job {name}", "kind": "job", "schedule": j["every"], "prompt": "",
             "description": f"{INSTALLED}{j['what']}",
             "how": f"{j['what']} Scheduled by `midway routines install` (or `midway jobs install`) with launchd or systemd."}
        if run == "off" or name in off:
            r["state"] = STALE if name in loaded else "off"
            r["how"] += (" Turned off in settings.json (jobs.run, or jobs.off)" + (", but still scheduled on this machine: "
                         "`midway routines install` takes it off." if name in loaded else "."))
        elif jobs.shared(name):
            r["state"] = "maintainer's install"
        elif by_task.get(name):
            r["via"] = f"desktop task {', '.join(by_task[name])}"
            r["state"] = STALE if name in loaded else "present"
            r["how"] = (f"{j['what']} Run by the {r['via']}, whose prompt runs `{jobs.MIDWAY} jobs run {name}`, instead of this "
                        "machine's scheduler. The command line cannot see that task's schedule or whether it is on.")
            if name in loaded:
                r["how"] += (" It is still scheduled on this machine as well, so it runs twice: `midway routines install` takes "
                             "this machine's off.")
        elif run == "cloud":
            r["state"] = "cloud"
            r["how"] = (f"A cloud scheduled task (the schedule skill) titled '{r['title']}', with the prompt "
                        f"'Run the Midway refresh job {name}.'")
        elif sys.platform not in ("darwin",) and not sys.platform.startswith("linux"):
            r["state"] = "unsupported"
        elif name in held:
            r["state"] = "disabled"
            r["how"] += (f" Its {jobs.entry(name)} is disabled on this machine by hand, so it does not run, and `midway routines "
                         f"install` leaves it alone: {jobs.enable_again(name)}, then `midway routines install`, turns it back on.")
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


def _runs() -> dict:
    try:
        return json.loads(RUNS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ran(task_id: str, outcome: str | None) -> str:
    from .ontology import Ontology
    known = {r["id"] for r in declared(Ontology(), use_desktop=True) if r.get("deadline")}
    if task_id not in known:
        raise SystemExit(f"No routine with a deadline has the id {task_id}" + (f": {', '.join(sorted(known))} do." if known else "."))
    runs = _runs()
    runs[task_id] = {**{k: v for k, v in (runs.get(task_id) or {}).items() if k in ("deadline", "title")},
                     "last": datetime.now().astimezone().isoformat(timespec="minutes"), **({"outcome": outcome} if outcome else {})}
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    RUNS.write_text(json.dumps(runs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return f"{task_id}: outcome recorded at {runs[task_id]['last']}."


def late(o=None, cached: bool = False) -> list[str]:
    """Each routine with a deadline that runs on this install, whose last outcome (or, with none yet, the moment Midway
    first watched it) is older than its deadline: one line each. `cached` reads the deadlines the last full check noted,
    so a check-in does not load the ontology."""
    runs, changed, out, now = _runs(), False, [], datetime.now().astimezone()
    if cached:
        watched = [{"id": k, "title": v.get("title", k), "deadline": v["deadline"]} for k, v in runs.items() if v.get("deadline")]
    else:
        from .ontology import Ontology
        watched = [r for r in declared(o or Ontology(), use_desktop=True)
                   if r.get("deadline") and r["state"] not in ("refused", "maintainer's install")]
        ids = {r["id"] for r in watched}
        for k, v in runs.items():  # note each deadline, and forget one no longer declared, for the cached check
            if v.get("deadline") and k not in ids:
                v.pop("deadline", None)
                changed = True
        for r in watched:
            entry = runs.setdefault(r["id"], {})
            if entry.get("deadline") != r["deadline"] or entry.get("title") != r["title"]:
                entry.update({"deadline": r["deadline"], "title": r["title"]})
                changed = True
    for r in watched:
        minutes = r["deadline"]
        seen = runs.get(r["id"]) or {}
        if not seen.get("last") and not seen.get("since"):
            runs.setdefault(r["id"], {})["since"] = now.isoformat(timespec="minutes")
            changed = True
            continue
        when = seen.get("last") or seen.get("since")
        try:
            gone = (now - datetime.fromisoformat(when)).total_seconds() / 60
        except (TypeError, ValueError):
            continue
        if gone > minutes:
            out.append(f"{r['id']} ({r['title']}) is late: "
                       + (f"its last outcome was {int(gone)} minutes ago ({seen.get('outcome', 'no outcome given')[:120]})"
                          if seen.get("last") else f"no outcome in the {int(gone)} minutes since Midway began watching it")
                       + f", past its deadline of {minutes}. Find its latest run and chase it.")
    if changed:
        RUNS.parent.mkdir(parents=True, exist_ok=True)
        RUNS.write_text(json.dumps(runs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def jobs_unchosen() -> bool:
    """Whether the refresh jobs are off with no recorded answer to where they run: an install set up before Midway recorded
    the answer (which may have been the principal's "Not yet") is asked once, and `midway routines install --jobs <where>`
    records it."""
    j = settings()["jobs"]
    return j.get("run", "local") == "off" and not j.get("chosen")


def session_note(o) -> str:
    """What session start says: nothing when every routine is there; otherwise what is missing or stale, and that the
    orchestrator sets all of it up at once without asking, as part of the install or update; only turning the refresh jobs on
    waits for the principal's yes."""
    try:
        wrong = problems(o)
        ask = jobs_unchosen()
        behind = late(o)
    except Exception as e:  # noqa: BLE001 - never fail a session for it, never stay quiet either
        return f"\n\n## Routines\nMidway could not check this install's scheduled routines ({str(e)[:150]}): run `midway routines`.\n"
    if behind and not wrong and not ask:
        return "\n\n## Routines\n" + "\n".join(f"- {line}" for line in behind) + "\n"
    if not wrong and not ask:
        return ""
    desk = [r for r in wrong if r["kind"] == "desktop"]
    named = ", ".join(f"{r['id']} ({r['state']})" for r in wrong[:15]) + (
        f" and {len(wrong) - 15} more, which `midway routines` lists" if len(wrong) > 15 else "")
    out = "\n\n## Routines\n"
    if wrong:
        out += (f"{len(wrong)} scheduled routine{'s' if len(wrong) != 1 else ''} this install depends on: {named}. Until they "
                "are in place this install does not wake or refresh by itself. ")
    if wrong:
        out += ("They are part of installing or updating Midway, so do not wait to be asked and do not ask: in your first "
                "turn (after `midway restart running`, when a restart message brought you back), say in a line what you are "
                "setting up, set up all of it and report what is in place (sessions skill, Routines).")
    if any(r["kind"] == "job" for r in wrong):
        out += " Refresh jobs: `midway routines install`."
    if ask:
        out += (" The refresh jobs are off, and this install has no recorded answer to where they run: do not wait to be "
                "asked: ask the principal once, in your first reply, and never turn them on without their yes, since they "
                "start unattended work; yes is `midway routines install --jobs local`, no is `--jobs off`, and either is not "
                "asked again.")
    if desk and os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "claude-desktop":
        out += (" Desktop tasks: only the orchestrator's home session makes them, from `midway routines show <id>`. In any other "
                "desktop session, send home one message naming them, so home sets them up now rather than at its next "
                "start, and tell the principal in a line; with no home session yet, ask the principal once whether to make "
                "this one home. The app asks its own approval for each task it changes: say so in your line.")
    elif desk:
        out += (" Desktop tasks: this is not a Claude desktop app session, so say that the orchestrator's home session in the "
                "app sets them up when it next starts.")
    out += " A briefed session adds one line about this to its report and does its brief.\n"
    return out + "".join(f"- {line}\n" for line in behind)


LOST = "The desktop app can lose a task and leave its folder: `list_scheduled_tasks`, in the app, shows those it has."


def told(r: dict) -> str:
    """The state as the principal and the orchestrator read it: of a desktop task, only what its folder shows."""
    by_folder = r["state"] == "present" and (r["kind"] == "desktop" or r.get("via"))
    return (FOLDER if by_folder else r["state"]) + (f" ({r['via']})" if r.get("via") else "")


def table(found: list[dict]):
    width = max([len(r["id"]) for r in found] + [2])
    print(f"{'id':{width}}  {'kind':7}  {'schedule':12}  state")
    for r in found:
        print(f"{r['id']:{width}}  {r['kind']:7}  {r['schedule'][:12]:12}  {told(r)}")
    if any(told(r).startswith(FOLDER) for r in found):
        print("\n" + LOST)


def show(found: list[dict], task_id: str):
    match = [r for r in found if r["id"] == task_id]
    if not match:
        raise SystemExit(f"No routine {task_id}. One of: {', '.join(r['id'] for r in found)}")
    r = match[0]
    print(f"id: {r['id']}\ntitle: {r['title']}\nkind: {r['kind']}\nschedule: {r['schedule']}\nstate: {told(r)}")
    if told(r).startswith(FOLDER):
        print(LOST)
    if r.get("description"):
        print(f"description: {r['description']}")
    if r.get("model"):
        print(f"model: {r['model']}")
    print(f"how: {r['how']}")
    if r["prompt"]:
        print(f"prompt:\n{r['prompt']}")


def main(args):
    if getattr(args, "jobs", None):
        if args.routines != "install":
            raise SystemExit("--jobs goes with install: `midway routines install --jobs local|cloud|off`.")
        save_settings({"jobs": {"run": args.jobs, "chosen": True}})
    if args.routines == "ran":
        if not args.id:
            raise SystemExit("Name the routine: midway routines ran <task id> --outcome \"...\".")
        return print(ran(args.id, args.outcome))
    if args.routines == "install":
        print("\n".join(jobs.install()))
    try:
        found = every()
    except subprocess.TimeoutExpired as e:
        raise SystemExit(f"This machine's scheduler did not answer in {e.timeout:g} seconds ({e.cmd[0]}): run `midway routines` again.")
    if args.routines == "show":
        return show(found, args.id)
    table(found)
    wrong = [r for r in found if r["state"] in PROBLEMS]
    if args.routines == "install" and any(r["kind"] == "desktop" for r in wrong):
        print("\nOnly the desktop app's home session can make these: "
              + ", ".join(r["id"] for r in wrong if r["kind"] == "desktop") + " (`midway routines show <id>`).")
    behind = late()
    if behind:
        print("\n" + "\n".join(behind))
    if getattr(args, "check", False) and (wrong or behind):
        raise SystemExit(f"{len(wrong)} routine(s) missing or stale, {len(behind)} late.")
