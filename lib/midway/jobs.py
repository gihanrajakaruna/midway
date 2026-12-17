"""Refresh jobs keep the ontology current with no one involved.

Each job runs as a headless Claude session using the refresh skill, writes only its own graph and leaves
a digest in ~/.midway/jobs/. The journeys job runs the suite directly. Jobs run on this machine (launchd on
macOS, systemd user timers on Linux) or in the cloud, as the install's settings say.
"""
from __future__ import annotations

import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .home import HOME, settings
from .launcher import LAUNCHER, ensure

JOBS = {
    "wiki": {"every": "weekly", "at": {"Weekday": 0, "Hour": 2}, "what": "Reread wiki pages changed since the last run and update their facts."},
    "application": {"every": "weekly", "at": {"Weekday": 6, "Hour": 3}, "what": "Walk the application as each persona and refresh the journeys."},
    "code": {"every": "nightly", "at": {"Hour": 1}, "what": "Map repositories, services, dependencies and the code behind each screen."},
    "people": {"every": "weekly", "at": {"Weekday": 1, "Hour": 4}, "what": "Update teams and membership from the code host, tracker or directory."},
    "journeys": {"every": "nightly", "at": {"Hour": 5}, "what": "Run every journey as every persona on test."},
}
MIDWAY = str(LAUNCHER)  # the stable launcher, not this plugin copy, which an update removes
# A job reads pages, tickets and code that anyone may have written, so it gets only what reading needs: git's read-only
# commands, Midway, and the connectors and web hosts of the capabilities it reads. Nothing that sends, posts or pushes.
# Of Midway itself, only knowing, finding tools and walking: never approve, merge, change, secret or connect.
MIDWAY_READS = ("know", "tool", "walk", "journeys", "org sync", "org status")
ALLOWED = ["Read", "Grep", "Glob"] + [f"Bash({m} {c}:*)" for m in (MIDWAY, "midway") for c in MIDWAY_READS] + [
    f"Bash(git {c}:*)" for c in ("clone", "fetch", "pull", "log", "show", "diff", "ls-files", "ls-remote", "rev-parse", "branch", "status")]
READS = {"wiki": ("Wiki",), "code": ("CodeHost",), "people": ("CodeHost", "Tracker", "Directory"), "application": ()}
REACH = """SELECT DISTINCT ?server ?url WHERE { ?t a mw:Tool ; mw:provides ?cap ; mw:reachedBy ?b . VALUES ?cap { CAPS }
  FILTER NOT EXISTS { ?t mw:retired true } FILTER NOT EXISTS { ?b mw:retired true }
  OPTIONAL { ?b mw:mode "mcp" ; mw:mcpServer ?server } OPTIONAL { ?b mw:baseUrl|mw:url ?url } }"""
# A headless run once printed a credentials file into its transcript, so jobs never read where secrets live.
DENIED = ["Bash(git push:*)", "Bash(git remote:*)", "Bash(git config:*)"] + [
    f"Read({p})" for p in ("~/.config/**", "~/.ssh/**", "~/.aws/**", "~/.netrc", "~/.zshenv", "~/.zshrc", "~/.zprofile",
                           "~/.claude.json", "~/.claude/**", "**/.env*")]


def unattended_git() -> dict[str, str]:
    """Jobs run with no one at the machine. A git credential helper that asks, such as the system keychain's, waits
    on a prompt no one answers, so every git command in a job clears the helpers it would use, never prompts, and
    signs in through the command-line tool of the code host the ontology names (glab or gh) instead."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": ""}
    from .merges import provider
    try:
        cli = {"gitlab": "glab", "github": "gh"}[provider()]
    except SystemExit:  # no code host named: public repositories still clone, and private ones fail rather than hang
        return env
    return {**env, "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_1": "credential.helper",
            "GIT_CONFIG_VALUE_1": f"!{cli} auth git-credential"}


def agent(name: str) -> tuple[str, Path]:
    """A job's launchd label and the agent file that schedules it (macOS)."""
    return f"dev.midway.{name}", Path.home() / "Library" / "LaunchAgents" / f"dev.midway.{name}.plist"


def units() -> Path:
    """Where the jobs' systemd user units are written (Linux)."""
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


def timer(name: str) -> str:
    return f"midway-{name}.timer"


def entry(name: str) -> str:
    """What schedules a job on this machine, by the name its scheduler knows."""
    return f"launchd agent {agent(name)[0]}" if sys.platform == "darwin" else f"systemd timer {timer(name)}"


def enable_again(name: str) -> str:
    return (f"`launchctl enable gui/{os.getuid()}/{agent(name)[0]}`" if sys.platform == "darwin"
            else f"`systemctl --user unmask {timer(name)}`")


def disabled_here(names: list[str]) -> set[str]:
    """Which of these jobs someone switched off on this machine's scheduler by hand: a launchd agent disabled with
    `launchctl disable`, or a systemd timer masked. Midway does neither (it takes a job off with bootout or disable), so it
    is the principal's choice, and the scheduler refuses to start the job: `install` leaves it alone, and `midway routines`
    calls it disabled, not missing. Given five seconds, as `routines.scheduled` is: one that hangs raises."""
    if not names:
        return set()
    if sys.platform == "darwin":
        try:
            told = subprocess.run(["launchctl", "print-disabled", f"gui/{os.getuid()}"], capture_output=True, text=True,
                                  timeout=5).stdout
        except OSError:
            return set()
        off = set(re.findall(r'"([^"]+)"\s*=>\s*(?:disabled|true)\b', told))  # `true` on older macOS
        return {n for n in names if agent(n)[0] in off}
    if sys.platform.startswith("linux"):
        written = [n for n in names if (units() / timer(n)).exists()]  # systemctl prints nothing for a unit it lacks
        if not written:
            return set()
        try:
            told = subprocess.run(["systemctl", "--user", "is-enabled", *(timer(n) for n in written)],
                                  capture_output=True, text=True, timeout=5).stdout.split()
        except OSError:
            return set()
        return {n for n, state in zip(written, told) if state.startswith("masked")}
    return set()


def turned_off() -> set[str]:
    """The jobs this install runs some other way or not at all: settings.json `"jobs": {"off": ["wiki"]}`."""
    off = settings()["jobs"].get("off")
    return {str(name) for name in off} if isinstance(off, list) else set()


def shared(job: str) -> bool:
    """A job whose graph is the organisation's shared knowledge runs once, centrally, not on every install."""
    from . import org
    return job in org.files() and not org.maintainer()


def allowed(job: str) -> list[str]:
    """What a job may use: the read-only base, and the connectors and web hosts of the capabilities it reads."""
    from urllib.parse import urlparse
    from .ontology import Ontology
    caps = READS.get(job, ())
    rows = Ontology().select(REACH.replace("CAPS", " ".join(f"mw:{c}" for c in caps))) if caps else []
    servers = sorted({r["server"] for r in rows if r.get("server")})
    hosts = sorted({urlparse(r["url"]).hostname for r in rows if r.get("url") and urlparse(r["url"]).hostname})
    return ALLOWED + [f"mcp__{s}" for s in servers] + [f"WebFetch(domain:{h})" for h in hosts]


def run(job: str):
    if os.environ.get("MIDWAY_JOB"):  # a job's own session starting the job again would stack copies of it
        raise SystemExit(f"This session is already the '{os.environ['MIDWAY_JOB']}' job: do the work here with the refresh "
                         "skill. `midway jobs run` is never run from inside a job.")
    if shared(job):
        return print(f"The {job} graph is the organisation's shared knowledge, so the maintainer's install refreshes it, not this one.")
    if job == "journeys":
        from .journeys import run as run_journeys
        return run_journeys("test")
    work = HOME / "work"  # where a job may mirror repositories; kept out of the home's git history
    work.mkdir(parents=True, exist_ok=True)
    prompt = (f"Run the Midway refresh job '{job}' now with the refresh skill: {JOBS[job]['what']} "
              f"Use `{MIDWAY}` for every ontology read and write, and work in {work}. This session is the job itself: do the "
              f"work here and never run `midway jobs run`. End with the three-line digest.")
    # Midway is installed as a plugin, so the job's session has its skills already; --plugin-dir would load it twice.
    done = subprocess.run([os.environ.get("MIDWAY_CLAUDE", "claude"), "-p", "--allowedTools", *allowed(job),
                           "--disallowedTools", *DENIED, "--", prompt],
                          cwd=work, capture_output=True, text=True, env={**os.environ, **unattended_git(), "MIDWAY_JOB": job})
    log = HOME / "jobs" / f"{job}-{datetime.now():%Y%m%d-%H%M}.md"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(done.stdout or done.stderr)
    print(log.read_text()[-1500:])


def install() -> list[str]:
    """Schedule every job: launchd agents or systemd timers on this machine, or the routine prompts for the cloud. Jobs
    the install turned off (settings.json jobs.run "off", or jobs.off), or runs from a desktop task instead, are taken off
    this machine's schedule, even where disabled by hand; any other whose agent or timer someone disabled here by hand is
    left alone, and said so."""
    run = settings()["jobs"].get("run", "local")
    if run == "off":
        uninstall()
        return ["Refresh jobs are off on this install (settings.json jobs.run): none is scheduled on this machine."]
    if run == "cloud":
        return [f"Cloud routine {name} ({j['every']}): ask the orchestrator to create it with the schedule skill, titled "
                f"'\U0001F7E6 Midway \u00b7 Refresh job {name}': 'Run the Midway refresh job {name}.'" for name, j in JOBS.items()]
    from .routines import runners
    ensure()
    schedule = {"darwin": launchd, "linux": systemd}.get(sys.platform)
    by_task = runners()
    try:
        held = disabled_here(list(JOBS)) if schedule else set()
    except subprocess.TimeoutExpired:
        held = set()
    logs, done = HOME / "jobs", []
    logs.mkdir(parents=True, exist_ok=True)
    for name, j in JOBS.items():
        left = f"its {entry(name)} is disabled on this machine, so left alone"
        if name in turned_off():
            uninstall([name])
            done.append(f"{name}: off on this install (settings.json jobs.off)")
        elif shared(name):
            done.append(f"{name}: refreshed by the maintainer's install, as shared knowledge")
        elif by_task.get(name):  # the desktop app runs it: this machine's scheduler never runs it as well, and an agent
            # disabled by hand is taken off too, since `launchctl disable` leaves a loaded one loaded
            uninstall([name])
            done.append(f"{name}: run by the desktop task {', '.join(by_task[name])}, so not scheduled on this machine as well")
        elif not schedule:
            done.append(f"{name}: not scheduled, as Midway schedules jobs on macOS and Linux only. Run `midway jobs run {name}` yourself.")
        elif name in held:
            done.append(f"{name}: {left} ({enable_again(name)}, then this command, turns it back on)")
        else:
            problem = schedule(name, j["at"], logs / f"{name}.log")
            done.append(f"{name}: {j['every']}, on this machine" if not problem else f"{name}: not scheduled: {problem}")
    return done


def uninstall(names=None):
    """Take this machine's schedule away, for an install that runs its jobs elsewhere or not yet (or only these jobs)."""
    for name in names or JOBS:
        plist = agent(name)[1]
        if plist.exists():
            told("launchctl", "bootout", f"gui/{os.getuid()}/{plist.stem}")
            plist.unlink()
        unit, service = units() / timer(name), units() / f"midway-{name}.service"
        if unit.exists():
            told("systemctl", "--user", "disable", "--now", unit.name)
            unit.unlink()
            service.unlink(missing_ok=True)
            told("systemctl", "--user", "daemon-reload")


def midway_copy(folder: str) -> bool:
    """Whether a PATH entry is a Midway copy's own bin folder: the installed plugin's, or a checkout's."""
    path = Path(folder)
    return path.name == "bin" and (path.parent / "lib" / "midway" / "cli.py").is_file()


def environment() -> dict[str, str]:
    """What a scheduled job needs from the shell that installed it. A login shell reads no interactive profile, where
    tools such as uv and claude are often put on PATH, so each job takes the installer's PATH. A Midway copy's own
    bin folder is left out: Claude Code puts the plugin's on a session's PATH, and an update, or a move to another
    install, removes that copy or leaves an old one behind. A job reaches Midway through the launcher."""
    return {"PATH": ":".join(d for d in os.environ.get("PATH", "/usr/bin:/bin").split(":")
                             if "/.cache/uv/" not in d  # not uv's own throwaway environment
                             and not midway_copy(d)),
            "MIDWAY_HOME": str(HOME),
            # the claude the installer runs: a login shell can put an older system copy first
            "MIDWAY_CLAUDE": shutil.which("claude") or "claude"}


def told(*command: str) -> str:
    """Run a scheduler's command; what went wrong, or nothing."""
    try:
        ran = subprocess.run(command, capture_output=True, text=True)
    except FileNotFoundError:
        return f"{command[0]} is not on this machine"
    return "" if ran.returncode == 0 else (ran.stderr or ran.stdout).strip()[:200] or f"{command[0]} failed"


def launchd(name: str, at: dict, log: Path) -> str:
    label, plist = agent(name)
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps({
        "Label": label,
        "ProgramArguments": ["/bin/zsh", "-lc", f"{shlex.quote(MIDWAY)} jobs run {name}"],  # a login shell, for tokens
        "EnvironmentVariables": environment(),
        "StartCalendarInterval": at,
        "StandardOutPath": str(log), "StandardErrorPath": str(log),
    }))
    told("launchctl", "bootout", f"gui/{os.getuid()}/{label}")  # fails when it was not loaded, which is fine
    return told("launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist))


DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")  # launchd counts weekdays from Sunday


def systemd(name: str, at: dict, log: Path) -> str:
    """A user service and the timer that starts it; a run missed while the machine was off happens when it is next on."""
    def quoted(text: str) -> str:  # one systemd word: % and $ are systemd's own otherwise
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'

    folder = units()
    folder.mkdir(parents=True, exist_ok=True)
    shell = os.environ.get("SHELL") or "/bin/sh"  # a login shell, for tokens
    run_it = quoted(f"{shlex.quote(MIDWAY)} jobs run {name}").replace("$", "$$")
    env = "".join(f"Environment={quoted(f'{k}={v}')}\n" for k, v in environment().items())
    day = f"{DAYS[at['Weekday'] % 7]} " if "Weekday" in at else ""
    (folder / f"midway-{name}.service").write_text(
        f"[Unit]\nDescription=Midway refresh job: {name}\n\n[Service]\nType=oneshot\n{env}"
        f"ExecStart={shell} -lc {run_it}\n"
        f"StandardOutput=append:{str(log).replace('%', '%%')}\nStandardError=append:{str(log).replace('%', '%%')}\n")
    (folder / timer(name)).write_text(
        f"[Unit]\nDescription=Midway refresh job: {name}\n\n[Timer]\n"
        f"OnCalendar={day}*-*-* {at.get('Hour', 0):02}:{at.get('Minute', 0):02}:00\nPersistent=true\n\n"
        f"[Install]\nWantedBy=timers.target\n")
    return told("systemctl", "--user", "daemon-reload") or told("systemctl", "--user", "enable", "--now", timer(name))


def main(action: str, job: str | None):
    if action == "list":
        for name, j in JOBS.items():
            print(f"{name:12} {j['every']:8} {j['what']}")
    elif action == "install":
        print("\n".join(install()))
    elif job in JOBS:
        run(job)
    else:
        raise SystemExit(f"Which job? One of: {', '.join(JOBS)}")
