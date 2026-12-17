"""Repositories on this machine: the workspace that checkouts are kept relative to, and a clone the first time work
needs one.

A repository's `mw:checkout` is a folder relative to the workspace (settings `workspace`, else the home folder), so
moving the workspace is one setting, not a fact per repository. An absolute or `~/` checkout still works. A clone goes
into the workspace's `clone_into` folder (settings, default the workspace itself), and the checkout `midway repo` finds
or makes is recorded in the install's own graph, which wins over a checkout the business's knowledge records.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

from .home import settings

ALL = """SELECT ?repository (STR(?repository) AS ?iri) (SAMPLE(?n) AS ?name) (SAMPLE(?p) AS ?path) (COALESCE(SAMPLE(?mine), SAMPLE(?c)) AS ?checkout)
       (SAMPLE(?u) AS ?url) WHERE {
  ?repository a mw:Repository ; rdfs:label ?n . OPTIONAL { ?repository mw:path ?p }
  OPTIONAL { GRAPH g:install { ?repository mw:checkout ?mine } } OPTIONAL { ?repository mw:checkout ?c }
  OPTIONAL { ?repository mw:url ?u } FILTER NOT EXISTS { ?repository mw:retired true }
} GROUP BY ?repository"""


def workspace() -> Path:
    return Path(settings().get("workspace") or "~").expanduser()


def folder(checkout: str) -> Path:
    """A checkout's folder: relative to the workspace, unless it is absolute or starts with ~."""
    path = Path(checkout).expanduser()
    return path if path.is_absolute() else workspace() / path


def default_folder(r: dict) -> Path:
    """Where a repository with no checkout is cloned: the workspace's clone_into folder, under the last part of its
    code-host path."""
    return workspace() / (settings().get("clone_into") or "") / (r.get("path") or r["name"]).rstrip("/").split("/")[-1]


def remote_path(remote: str) -> str:
    """The code-host path in a clone address, https or ssh, such as group/project."""
    path = urlparse(remote).path if "://" in remote else remote.split(":", 1)[-1]
    return path.strip("/").removesuffix(".git").lower()


def remote_of(checkout: Path) -> str:
    return subprocess.run(["git", "-C", str(checkout), "remote", "get-url", "origin"], capture_output=True, text=True).stdout.strip()


def find(o, name: str) -> tuple[dict, list[dict]]:
    """The one repository the ontology knows by this id, name or code-host path, and every other one."""
    rows, key = o.select(ALL), name.lower()
    ids = {key, "id:" + key.removeprefix("id:"), "id:" + key.removeprefix("urn:midway:id:")}
    matched = [r for r in rows if r["repository"].lower() in ids or r["name"].lower() == key or (r.get("path") or "").lower() == key]
    if not matched:
        sys.exit(f"The ontology knows no repository called {name}: `midway know run repositories` lists them.")
    if len(matched) > 1:
        sys.exit(f"{name} names {len(matched)} repositories: give one's id ({', '.join(r['repository'] for r in matched)}).")
    return matched[0], [r for r in rows if r is not matched[0]]


def folders() -> list[str]:
    """Every repository folder this machine has: each recorded checkout that exists, for the principal to trust in the app
    at once rather than one refusal at a time."""
    from .ontology import Ontology
    out = []
    for r in Ontology().select(ALL):
        if r.get("checkout") and (folder(r["checkout"]) / ".git").exists():
            out.append(f"{folder(r['checkout'])}  ({r['name']})")
    return sorted(set(out))


def where(name: str, to: str | None = None) -> Path:
    """A repository's folder: its recorded checkout, else a clone of it found anywhere in the workspace by its remote.
    When this machine has neither, it is cloned first: to `to`, to the recorded checkout, or to the default folder.
    A checkout it finds or makes is recorded, so the next lookup is direct."""
    from .ontology import Ontology
    from .tools import repositories
    o = Ontology()
    r, others = find(o, name)
    recorded = folder(r["checkout"]) if r.get("checkout") else None
    if recorded and (recorded / ".git").exists():
        return recorded
    path = (r.get("path") or "").lower()
    found = [Path(c["path"]) for c in repositories() if path and c["remote"] and remote_path(c["remote"]) == path]
    if found:
        return record(o, r, found[0])
    target = folder(to) if to else recorded or default_folder(r)
    clash = [x["name"] for x in others if (folder(x["checkout"]) if x.get("checkout") else default_folder(x)) == target]
    there = (target / ".git").exists() and path and remote_path(remote_of(target)) != path
    if clash or there or (target.exists() and not (target / ".git").exists() and any(target.iterdir())):
        whose = f"also {', '.join(clash)}'s folder" if clash else "another checkout" if there else "there but not a git checkout"
        sys.exit(f"{target} is {whose}: give {r['name']} its own folder with `midway repo {name} --to <folder in the workspace>`.")
    if not (target / ".git").exists():
        clone(r, target)
    return record(o, r, target)


def record(o, r: dict, checkout: Path) -> Path:
    """Record a repository's checkout in the install's own graph: relative to the workspace when one is set, so a move
    of the workspace keeps it, else from the home folder."""
    from .ontology import literal
    try:
        text = str(checkout.relative_to(workspace())) if settings().get("workspace") else "~/" + str(checkout.relative_to(Path.home()))
    except ValueError:
        text = str(checkout)
    if r.get("checkout") != text:
        o.update(f"DELETE WHERE {{ GRAPH g:install {{ <{r['iri']}> mw:checkout ?c }} }} ; "
                 f"INSERT DATA {{ GRAPH g:install {{ <{r['iri']}> mw:checkout {literal(text)} }} }}", graphs={"install"})
        ok, report = o.validate()
        if not ok:
            sys.exit(f"{checkout} is {r['name']}'s checkout, but recording it would not fit the shapes:\n{report}")
        o.save(f"Record the checkout of {r['name']}")
    return checkout


def clone(r: dict, target: Path):
    """Clone through the code host's command-line tool, which knows its host and signs in, or from the repository's
    URL. Git never prompts, since no one may be there to answer."""
    from .jobs import unattended_git
    from .merges import provider
    try:
        cli = {"gitlab": "glab", "github": "gh"}.get(provider())
    except SystemExit:  # no code host named
        cli = None
    if r.get("path") and cli and shutil.which(cli):
        command = [cli, "repo", "clone", r["path"], str(target)]
    elif r.get("url"):
        command = ["git", "clone", r["url"], str(target)]
    else:
        sys.exit(f"Midway cannot clone {r['name']}: name the code host's tool (provider gitlab or github, with its command-line "
                 "tool on this machine) and the repository's mw:path, or give the repository an mw:url to clone from.")
    target.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(command, capture_output=True, text=True, env={**os.environ, **unattended_git()})
    if done.returncode or not (target / ".git").exists():
        sys.exit(f"Could not clone {r['name']} into {target}: {(done.stderr or done.stdout).strip()[:300]}")
