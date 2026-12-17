"""Shared secrets: copy the organisation's shared secrets into this machine's keychain, and add new ones to them.

The ontology names the shared store: a tool that provides the "shared secrets" capability, whose binding defines the
operations `list` (one name per line), `read` (the value of {name}) and `write` (stores {name}, its value on stdin),
and optionally `check` (succeeds when the store is signed in). Any password manager or vault with a command-line tool
fits; Midway names none (see operations.py). Each shared secret is named as Midway's keychain names it, such as
DATABASE_PASSWORD. Values pass between the two stores inside this process and are never printed or put on a command line.
"""
from __future__ import annotations

import os
import subprocess

from .operations import Operations, needed

SERVICE = os.environ.get("MIDWAY_KEYCHAIN_SERVICE", "midway")  # the keychain service Midway's runners read
_shared: tuple | None = None  # the shared store and its items, looked up once per process


class Store:
    """The organisation's shared store, through the operations its binding defines."""

    def __init__(self, ops: Operations):
        self.ops, self.label = ops, ops.tool

    def ready(self) -> str:
        """Why the store cannot be read now, or nothing."""
        if not self.ops.has("check"):
            return ""
        done = self.ops.run("check", timeout=60)
        return "" if done.returncode == 0 else f"{self.label} is not ready: {(done.stderr or done.stdout).strip()[:200] or 'its check failed'}."

    def items(self) -> set[str]:
        done = self.ops.run("list")
        if done.returncode:
            raise SystemExit(f"{self.label} could not list its secrets: {done.stderr.strip()[:200]}")
        return {line.strip() for line in done.stdout.splitlines() if line.strip()}

    def get(self, name: str) -> str | None:
        done = self.ops.run("read", {"name": name})
        if done.returncode:
            raise SystemExit(f"{self.label} could not read {name}: {done.stderr.strip()[:200]}")
        return done.stdout.rstrip("\r\n") or None

    def add(self, name: str, value: str):
        done = self.ops.run("write", {"name": name}, stdin=value)
        if done.returncode:
            raise SystemExit(f"{self.label} did not add {name}: {done.stderr.strip()[:200]}")


def store(*needs: str) -> tuple[str, Store]:
    """The organisation's shared store, as the ontology names it."""
    s = Store(needed("mw:SharedSecrets", "shared secrets", "list", "read", *needs))
    return s.label, s


def get(name: str) -> str | None:
    """A secret's value: from the environment, then this machine's keychain, then the organisation's shared store,
    whose value is then kept in the keychain for next time. Never printed; None when no one has it."""
    import keyring
    global _shared
    value = os.environ.get(name) or keyring.get_password(SERVICE, name)
    if value:
        return value
    if _shared is None:
        try:
            label, s = store()
            _shared = (s, s.items() if not s.ready() else set())
        except (SystemExit, subprocess.TimeoutExpired, OSError):
            _shared = (None, set())
    s, items = _shared
    if s is None or name not in items:
        return None
    value = s.get(name)
    if value:
        keyring.set_password(SERVICE, name, value)
    return value or None


def pull(names: list[str] | None = None, dry_run: bool = False) -> str:
    """Copy the shared secrets (or the ones named) into this machine's keychain."""
    import keyring
    label, s = store()
    problem = s.ready()
    if problem:
        raise SystemExit(problem)
    items = s.items()
    wanted = sorted(n for n in items if not names or n in names)
    missing = sorted(set(names or []) - set(items))
    if dry_run:
        return f"{label} shares: {', '.join(sorted(wanted)) or 'nothing yet'}." + (f" Not there: {', '.join(missing)}." if missing else "")
    added, changed, same = [], [], []
    for name in wanted:
        value = s.get(name)
        if not value:
            continue
        current = keyring.get_password(SERVICE, name)
        if current == value:
            same.append(name)
            continue
        keyring.set_password(SERVICE, name, value)
        (changed if current else added).append(name)
    parts = [f"{what}: {', '.join(n)}" for what, n in (("Added", added), ("Updated", changed), ("Already current", same)) if n]
    if missing:
        parts.append(f"not in {label}: {', '.join(missing)}")
    return f"From {label} to this keychain. " + ("; ".join(parts) if parts else "Nothing is shared yet.") + "."


def push(names: list[str]) -> str:
    """Add secrets from this machine's keychain to the shared store as new items; one already there is left alone."""
    import keyring
    label, s = store("write")
    problem = s.ready()
    if problem:
        raise SystemExit(problem)
    items = s.items()
    added, kept, absent = [], [], []
    for name in names:
        value = keyring.get_password(SERVICE, name)
        if value is None:
            absent.append(name)
        elif name in items:
            kept.append(name)
        else:
            s.add(name, value)
            added.append(name)
    parts = [f"{what}: {', '.join(n)}" for what, n in ((f"Added to {label}", added), ("Already there, left as they are", kept),
                                                     ("Not in this keychain", absent)) if n]
    return "; ".join(parts) + "." if parts else "Nothing to add."
