"""Repositories on this machine: the workspace that checkouts are kept relative to, and a clone the first time work
needs one.

A repository's `mw:checkout` is a folder relative to the workspace (settings `workspace`, else the home folder), so
moving the workspace is one setting, not a fact per repository. An absolute or `~/` checkout still works.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

from .home import settings

FIND = """SELECT ?repository (SAMPLE(?n) AS ?name) (SAMPLE(?p) AS ?path) (SAMPLE(?c) AS ?checkout) (SAMPLE(?u) AS ?url) WHERE {
  ?repository a mw:Repository ; rdfs:label ?n . OPTIONAL { ?repository mw:path ?p } OPTIONAL { ?repository mw:checkout ?c }
  OPTIONAL { ?repository mw:url ?u } FILTER NOT EXISTS { ?repository mw:retired true }
  FILTER(?repository = $thing || LCASE(STR(?n)) = LCASE($name) || LCASE(STR(?p)) = LCASE($name))
} GROUP BY ?repository"""


def workspace() -> Path:
    return Path(settings().get("workspace") or "~").expanduser()


def folder(checkout: str) -> Path:
    """A checkout's folder: relative to the workspace, unless it is absolute or starts with ~."""
    path = Path(checkout).expanduser()
    return path if path.is_absolute() else workspace() / path


def remote_path(remote: str) -> str:
    """The code-host path in a clone address, https or ssh, such as group/project."""
    path = urlparse(remote).path if "://" in remote else remote.split(":", 1)[-1]
    return path.strip("/").removesuffix(".git").lower()


def find(name: str) -> dict:
    """The one repository the ontology knows by this id, name or code-host path."""
    from .ontology import NS, Ontology, literal
    iri = name if name.startswith("urn:") else NS["id"] + name.removeprefix("id:")
    thing = f"<{iri}>" if re.fullmatch(r'[^\s<>"{}|\\^`]+', iri) else "mw:none"  # a name with spaces is no id
    rows = Ontology().select(FIND.replace("$thing", thing).replace("$name", literal(name)))
    if not rows:
        sys.exit(f"The ontology knows no repository called {name}: `midway know run repositories` lists them.")
    if len(rows) > 1:
        sys.exit(f"{name} names {len(rows)} repositories: give one's id ({', '.join(r['repository'] for r in rows)}).")
    return rows[0]


def where(name: str, to: str | None = None) -> Path:
    """A repository's folder: its recorded checkout, else a clone of it found in the workspace by its remote. When
    this machine has neither, it is cloned first: to `to`, to the recorded checkout, or to the workspace under the last
    part of its code-host path."""
    from .tools import repositories
    r = find(name)
    recorded = folder(r["checkout"]) if r.get("checkout") else None
    if recorded and (recorded / ".git").exists():
        return recorded
    path = (r.get("path") or "").lower()
    found = [Path(c["path"]) for c in repositories() if path and c["remote"] and remote_path(c["remote"]) == path]
    if found:
        return found[0]
    target = folder(to) if to else recorded or workspace() / (r.get("path") or r["name"]).rstrip("/").split("/")[-1]
    if (target / ".git").exists():
        return target
    if target.exists() and any(target.iterdir()):
        sys.exit(f"{target} is there but is not a git checkout: move it, or give another folder with --to.")
    clone(r, target)
    return target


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
