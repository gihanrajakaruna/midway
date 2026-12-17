"""The launcher: a small, stable `midway` in the Midway home that runs the plugin Claude Code has installed now.

Claude Code keeps each installed version of the plugin in its own folder and removes old ones, so nothing outside a
session may name the plugin's folder: MCP connectors, scheduled jobs and the principal's shell run this launcher
instead. It finds the plugin, in order, from MIDWAY_ROOT, a checkout pinned in settings.json (`midway launcher
--pin`), Claude Code's record of installed plugins, then the folder that last wrote it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .home import HOME, ROOT, save_settings

LAUNCHER = HOME / "bin" / "midway"

SCRIPT = '''#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# ///
"""Midway's launcher, written by Midway. It runs the Midway plugin Claude Code has installed now, so connectors,
jobs and your shell keep working when the plugin updates. Midway rewrites this file; edits to it do not last."""
import json
import os
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
LAST_KNOWN = {last_known!r}


def roots():
    yield os.environ.get("MIDWAY_ROOT")  # a checkout, for one command
    try:
        yield json.loads((HOME / "settings.json").read_text()).get("root")  # a pinned checkout
    except (OSError, ValueError):
        pass
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        plugins = json.loads((config / "plugins" / "installed_plugins.json").read_text())["plugins"]
        entries = [e for key, found in plugins.items() if key.split("@")[0] == "midway" for e in found]
        for e in sorted(entries, key=lambda e: (e.get("scope") == "user", e.get("lastUpdated", "")), reverse=True):
            yield e.get("installPath")
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    yield LAST_KNOWN


for root in roots():
    if root and (Path(root) / "bin" / "midway").is_file():
        target = str(Path(root) / "bin" / "midway")
        os.execv(target, [target, *sys.argv[1:]])
sys.exit("Midway's plugin is not installed in Claude Code: claude plugin install midway@midway --scope user")
'''


def ensure() -> Path:
    """Write the launcher if it is missing or out of date; its path."""
    text = SCRIPT.format(last_known=str(ROOT))
    if not LAUNCHER.exists() or LAUNCHER.read_text() != text:
        LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        new = LAUNCHER.with_name(f".midway-{os.getpid()}")  # swapped in whole: a connector may be starting it now
        new.write_text(text)
        new.chmod(0o755)
        os.replace(new, LAUNCHER)
    return LAUNCHER


def command() -> str:
    """How anything outside a session runs Midway."""
    return str(ensure())


def on_path() -> bool:
    found = shutil.which("midway")
    return bool(found) and Path(found).resolve() == LAUNCHER.resolve()


def link() -> str:
    """Put `midway` on the PATH through ~/.local/bin, when that folder is on it."""
    folder = Path.home() / ".local" / "bin"
    if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
        return f"{folder} is not on your PATH. Add {LAUNCHER.parent} to it in your shell's profile instead."
    target = folder / "midway"
    if target.exists() or target.is_symlink():
        if target.resolve() == LAUNCHER.resolve():
            return f"{target} already runs the launcher."
        return f"{target} is something else, so it is left alone. Add {LAUNCHER.parent} to your PATH before it instead."
    target.symlink_to(LAUNCHER)
    return f"Linked {target} to the launcher."


def main(pin: str | None, unpin: bool, make_link: bool):
    ensure()
    if pin:
        checkout = Path(pin).expanduser().resolve()
        if not (checkout / "bin" / "midway").is_file():
            raise SystemExit(f"{checkout} is not a Midway checkout: it has no bin/midway.")
        save_settings({"root": str(checkout)})
        print(f"Pinned {checkout}: connectors, jobs and your shell run it, so a saved change takes effect at once.")
    if unpin:
        save_settings({"root": None})
        print("Unpinned: the launcher runs the plugin Claude Code has installed.")
    if make_link:
        print(link())
    runs = subprocess.run([str(LAUNCHER), "root"], capture_output=True, text=True)
    print(f"Launcher: {LAUNCHER}")
    print(f"Runs: {runs.stdout.strip() or runs.stderr.strip()}")
    if not on_path():
        print("Not on your PATH: `midway launcher --link`, or add its folder to PATH.")
