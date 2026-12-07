"""Whether a newer Midway waits in the marketplace this install came from, and taking it on the principal's yes.

Claude Code updates a plugin from a marketplace other than its own only when the user runs `claude plugin update` or
turns on auto-update for that marketplace, and says nothing meanwhile, so an install can stay on an old version for
good. Session start reads, from the files Claude Code keeps, which marketplace Midway was installed from and the version
that marketplace's copy offers, and says so when it is newer. At most once a day it has Claude Code refresh that one
marketplace in the background (`claude plugin marketplace update <name>`, the fetch auto-update would make), so a later
session start sees what it fetched; session start never waits for it, and nothing else goes over the network. Nothing
in the marketplace's copy is run: its plugin.json and CHANGELOG.md are read as text. `midway update` takes the update
through `claude plugin update`, from the same marketplace and scope only, and never accepts a command the marketplace
declares (that stays the user's to accept in a terminal). Loading the new version is Claude Code's: `/reload-plugins`,
which only the user can type, or a new session; until then a running session keeps the version it started with.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .home import HOME, ROOT, save_settings, settings

STAMP = HOME / "cache" / "update-check"
DAY = 24 * 3600
OFF = ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC")  # Claude Code's own switches


def plugins() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "plugins"


def version(text) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(text or "").strip())
    return tuple(int(n) for n in m.groups()) if m else None


def running() -> str:
    return json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]


def installed() -> list[dict]:
    """Claude Code's record of each Midway it installed: marketplace, scope, version and folder."""
    found = json.loads((plugins() / "installed_plugins.json").read_text())["plugins"]
    return [{**e, "marketplace": key.split("@", 1)[1]} for key, entries in found.items()
            if key.split("@")[0] == "midway" and "@" in key for e in entries if isinstance(e, dict)]


def this_install() -> dict | None:
    """The record of the copy running now, when Claude Code installed it from a marketplace; None for a checkout."""
    try:
        here = ROOT.resolve()
        return next((e for e in installed() if e.get("installPath") and Path(e["installPath"]).resolve() == here), None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def offered(marketplace: str) -> tuple[str, str] | None:
    """The version that marketplace's copy offers and its changelog's line for it, read as text, as it stands on disk."""
    try:
        clone = Path(json.loads((plugins() / "known_marketplaces.json").read_text())[marketplace]["installLocation"]).resolve()
        listing = json.loads((clone / ".claude-plugin" / "marketplace.json").read_text())
        entry = next(p for p in listing["plugins"] if p.get("name") == "midway")
        source = entry.get("source")
        if not isinstance(source, str):  # held elsewhere: only a fetch would tell, and Claude Code makes that, not Midway
            return None
        copy = (clone / source).resolve()
        if copy != clone and clone not in copy.parents:
            return None
        newest = json.loads((copy / ".claude-plugin" / "plugin.json").read_text()).get("version") or entry.get("version")
        if not version(newest):
            return None
        try:
            log = (copy / "CHANGELOG.md").read_text(errors="replace")
        except OSError:
            log = ""
        return newest, brings(log, newest)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, AttributeError):
        return None


def brings(changelog: str, ver: str) -> str:
    """One line of what a version brings: its section's opening sentence, at most 200 characters, on one line."""
    m = re.search(rf"^##\s+\[?{re.escape(ver)}\]?[^\n]*\n(.*?)(?=^##\s|\Z)", changelog, re.M | re.S)
    if not m:
        return ""
    first = next((line.strip() for line in m.group(1).splitlines() if line.strip()), "")
    first = re.sub(r"^[-*+]\s+", "", first)
    first = re.split(r"(?<=[.!?])\s", first, maxsplit=1)[0]
    first = re.sub(r"[\x00-\x1f\x7f`]", "", first)  # one quoted line: no control characters, no code spans
    return first if len(first) <= 200 else first[:199].rstrip() + "…"


def checking() -> bool:
    return (settings().get("updates") or {}).get("check", True) is not False


def refresh(marketplace: str):
    """Have Claude Code refresh the marketplace, at most once a day, in the background: session start never waits for
    it, and an offline machine, a missing `claude` or a failed fetch only means no news until a later day."""
    if any(os.environ.get(name) for name in OFF):
        return
    try:
        if STAMP.exists() and time.time() - STAMP.stat().st_mtime < DAY:
            return
        claude = os.environ.get("MIDWAY_CLAUDE") or shutil.which("claude")
        if not claude or not Path(claude).is_file():
            return
        STAMP.parent.mkdir(parents=True, exist_ok=True)
        STAMP.touch()
        subprocess.Popen([claude, "plugin", "marketplace", "update", marketplace], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def session_note() -> str:
    """What session start says: nothing when this copy is the newest its marketplace offers (or no marketplace
    installed it); otherwise which version waits, what it brings, and that the orchestrator offers it unasked."""
    try:
        if not checking():
            return ""
        now = running()
        mine = this_install()
        if not mine:
            newer = [e for e in installed() if version(e.get("version")) and version(now) and version(e["version"]) > version(now)]
            if not newer:
                return ""
            return (f"\n\n## Update\nMidway {newer[0]['version']} is installed, but this session runs {now}, the version it "
                    "started with. Tell the principal in a line that it loads when they type `/reload-plugins` or start a new "
                    "session (home: as the sessions skill's section on clearing for a new version says).\n")
        market = mine["marketplace"]
        refresh(market)
        found = offered(market)
        if not found or not version(now) or version(found[0]) <= version(now):
            return ""
        newest, line = found
        if (settings().get("updates") or {}).get("skipped") == newest:
            return ""
        said = f" Its changelog opens: \"{line}\"" if line else ""
        return (f"\n\n## Update\nMidway {newest} is waiting in the {market} marketplace this install came from; this session "
                f"runs {now}.{said} Do not wait to be asked: in your first reply tell the principal in a line what it brings and "
                "ask once whether to take it. On a yes, run `midway update` and say what it printed: it takes the update from "
                "that marketplace only, and the new version loads when they type `/reload-plugins` or start a new session "
                "(home: as the sessions skill's section on clearing for a new version says). On a no, run `midway update "
                "--skip`, so this version is not offered again. A briefed session adds one line about this to its report and "
                "does its brief.\n")
    except Exception:  # noqa: BLE001 - never fail or slow a session for it
        return ""


def main(skip: bool):
    mine = this_install()
    if not mine:
        sys.exit(f"This Midway ({ROOT}) is not installed from a marketplace, so it is not updated here: update its checkout "
                 "with git, or install Midway with `claude plugin install midway@<marketplace>`.")
    market, scope, now = mine["marketplace"], mine.get("scope") or "user", running()
    found = offered(market)
    if skip:
        if not found:
            sys.exit(f"The {market} marketplace offers no version Midway can read, so there is nothing to skip.")
        save_settings({"updates": {**(settings().get("updates") or {}), "skipped": found[0]}})
        print(f"Not offering Midway {found[0]} again; a newer version will be offered. `midway update` takes it any time.")
        return
    if found and version(now) and version(found[0]) <= version(now):
        print(f"Midway {now} is the newest the {market} marketplace offers.")
        return
    claude = os.environ.get("MIDWAY_CLAUDE") or shutil.which("claude")
    plugin = f"midway@{market}"
    by_hand = f"`claude plugin update {plugin} --scope {scope}` in a terminal, or /plugin, Installed"
    if not claude or not Path(claude).is_file():
        sys.exit(f"Claude Code's `claude` command is not on this PATH: run {by_hand}.")
    # Never -y or --accept-command: a command the marketplace declares is shown to the user and accepted by them only.
    done = subprocess.run([claude, "plugin", "update", plugin, "--scope", scope], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=600)
    said = (done.stdout + done.stderr).strip()
    if said:
        print(said[-1500:])
    try:
        now_installed = next((e.get("version") for e in installed() if e["marketplace"] == market and e.get("scope") == scope), None)
    except (OSError, ValueError, KeyError, TypeError):
        now_installed = None
    if done.returncode != 0 or not version(now_installed) or not version(now) or version(now_installed) <= version(now):
        sys.exit(f"Midway was not updated. Run {by_hand}; it shows anything Claude Code wants confirmed.")
    print(f"Midway {now_installed} is installed from the {market} marketplace. It loads when the principal types "
          "/reload-plugins or starts a new session; until then this session runs " + now + ". The `midway` command, "
          "connectors and refresh jobs run the new version from now on.")
