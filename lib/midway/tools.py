"""What this machine can reach, and the way to reach a tool for a capability: MCP first, then CLI, then API."""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from .home import HOME, settings

BASICS = ["git", "uv", "python3", "node", "npx", "docker"]  # what any delivery machine may have; no vendor's tools
# A binding is used only while it is live: not retired, and reached by a live tool if any tool reaches it. Correcting a
# connector by adding a new binding and retiring the old must never merge the two.
LIVE = """FILTER NOT EXISTS { ?b mw:retired true }
  FILTER (NOT EXISTS { ?anyTool mw:reachedBy ?b } || EXISTS { ?liveTool mw:reachedBy ?b FILTER NOT EXISTS { ?liveTool mw:retired true } })"""
PROGRAMS = """SELECT DISTINCT ?command WHERE { ?b a mw:Binding ; mw:mode "cli" ; mw:command ?command . LIVE }""".replace("LIVE", LIVE)


def clis() -> list[str]:
    """The programs to look for: the basics, every program the ontology's bindings name, and any in settings
    (`discover`), so that setup sees the tools this organisation uses without Midway naming any."""
    from .ontology import Ontology
    named = [r["command"].split()[0] for r in Ontology().select(PROGRAMS) if r["command"].strip()]
    return list(dict.fromkeys(BASICS + named + list(settings().get("discover", []))))
SECRET_NAME = re.compile(r"(TOKEN|API_KEY|SECRET|PASSWORD|_PAT|_KEY)$")


def mcp_servers(max_age: int = 3600) -> dict[str, str]:
    """Connected MCP servers and their status, from `claude mcp list`, cached for an hour."""
    cache = HOME / "cache" / "mcp.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < max_age:
        return json.loads(cache.read_text())
    try:
        out = subprocess.run(["claude", "mcp", "list"], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):  # no claude on PATH (a scheduled job, CI) or it hung: no connectors known
        return {}
    servers = {}
    for line in out.splitlines():
        match = re.match(r"^(.+?): .* - (.+)$", line)
        if match:
            servers[match[1]] = "connected" if "Connected" in match[2] else match[2].strip("✔✘! ").lower()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(servers, indent=2))
    return servers


WORKSPACES = ["Projects", "projects", "code", "Code", "src", "dev", "Developer", "work", "workspace", "repos", "git"]


def repositories() -> list[dict]:
    """Git checkouts in the workspace (settings `workspace`, else the usual folders), up to three levels down."""
    named = settings().get("workspace")
    roots = [Path(named).expanduser()] if named else [Path.home() / w for w in WORKSPACES]
    roots = list({r.resolve(): r for r in roots if r.is_dir()}.values())
    found = []
    for git in sorted(g for root in roots for depth in ("*/.git", "*/*/.git", "*/*/*/.git") for g in root.glob(depth)):
        remote = subprocess.run(["git", "-C", str(git.parent), "remote", "get-url", "origin"],
                                capture_output=True, text=True).stdout.strip()
        host = urlparse(remote).hostname or (remote.split("@")[-1].split(":")[0] if "@" in remote else "")
        found.append({"path": str(git.parent), "remote": remote, "host": host})
    return found


def discover() -> dict:
    return {
        "mcp": mcp_servers(),
        "cli": {name: shutil.which(name) for name in clis() if shutil.which(name)},
        "repositories": repositories(),
        "tokens": sorted(name for name in os.environ if SECRET_NAME.search(name)),  # names only, never values
    }


def ready(binding: dict, servers: dict) -> bool:
    """Whether a binding can be used on this machine now."""
    mode = binding.get("mode")
    if mode == "mcp":
        name = binding.get("mcpServer", "")
        return bool(name) and any(s.endswith(name) and state == "connected" for s, state in servers.items())
    if mode == "cli":
        program = (binding.get("command") or "").split(" ")[0]
        return program == "midway" or bool(shutil.which(program))  # midway is this framework, wherever it is installed
    if mode == "api":
        token = binding.get("tokenName")
        if not token:
            return True
        import keyring
        return token in os.environ or keyring.get_password("midway", token) is not None
    return mode == "browser" and bool(binding.get("baseUrl"))


CONNECTORS = """SELECT DISTINCT ?server ?url ?header ?command WHERE { ?b mw:mode "mcp" ; mw:mcpServer ?server . LIVE
  OPTIONAL { ?b mw:baseUrl ?url } OPTIONAL { ?b mw:header ?header } OPTIONAL { ?b mw:command ?command } }""".replace("LIVE", LIVE)
LOCAL = """SELECT ?command (GROUP_CONCAT(DISTINCT ?env; separator="\\n") AS ?envs) (GROUP_CONCAT(DISTINCT ?secret; separator="\\n") AS ?secrets)
  WHERE { ?b mw:mode "mcp" ; mw:mcpServer $server ; mw:command ?command . LIVE
  OPTIONAL { ?b mw:env ?env } OPTIONAL { ?b mw:secretEnv ?secret } } GROUP BY ?command""".replace("LIVE", LIVE)


def connect(scope: str = "user") -> list[str]:
    """Add each MCP connector the ontology names that Claude Code here lacks under its own name. A copy a plugin
    brings (plugin:<plugin>:<name>) does not count, so the connectors outlive the plugin. A secret header stays a
    ${NAME} reference, and a local connector starts through `midway mcp-run`, which fills its secrets from the
    keychain, so no secret is written into Claude Code's settings."""
    from .ontology import Ontology
    have, done = mcp_servers(max_age=0), []
    for r in Ontology().select(CONNECTORS):
        if r["server"] in have:
            continue
        if r.get("command"):
            cmd = ["claude", "mcp", "add", "--scope", scope, r["server"], "--", __import__("midway.launcher", fromlist=["command"]).command(), "mcp-run", r["server"]]
        elif r.get("url"):
            cmd = ["claude", "mcp", "add", "--transport", "http", "--scope", scope, r["server"], r["url"]]
            cmd += ["--header", r["header"]] if r.get("header") else []
        else:
            continue
        added = subprocess.run(cmd, capture_output=True, text=True)
        done.append(f"{r['server']}: " + ("added" if added.returncode == 0 else (added.stderr or added.stdout).strip()[:200]))
        have[r["server"]] = "added"
    mcp_servers(max_age=0)
    return done or ["Every connector the ontology names is already here."]


def mcp_run(server: str):
    """Start a local MCP connector as the ontology describes it, with its secrets from the environment, the keychain or
    the shared store. It speaks
    MCP on stdin and stdout, so this prints nothing there; a problem goes to stderr."""
    import os
    import shlex
    import sys
    from .ontology import Ontology
    from .home import HOME
    from .journeys import credential
    rows = Ontology().select(LOCAL.replace("$server", json.dumps(server)))
    if not rows:
        sys.exit(f"The ontology names no local connector called {server}.")
    # A connector installs itself under TMPDIR (bunx, npx) and reuses that folder whenever it exists, and macOS deletes
    # temp files left unused for days, so its own folder replaces the system's (always set under Claude Code), unless
    # its binding names one.
    r, env = rows[0], {**os.environ, "TMPDIR": str(HOME / "cache" / server)}
    for pair in filter(None, (r.get("envs") or "").split("\n")):
        name, value = pair.split("=", 1)
        if "${" in value:  # a plugin's .mcp.json variable: nothing fills it in here, and as a folder it lands in the session's
            sys.exit(f"{server}: {name} is {value}, which nothing fills in here. Give its value in the binding.")
        env[name] = value
    Path(env["TMPDIR"]).expanduser().mkdir(parents=True, exist_ok=True)
    for pair in filter(None, (r.get("secrets") or "").split("\n")):
        name, secret = pair.split("=", 1)
        value = credential(f"env:{secret}")
        if not value:
            sys.exit(f"{secret} is not in the environment, the keychain or the shared store: run `midway secret set {secret}`.")
        env[name] = value
    command = shlex.split(r["command"])
    os.execvpe(command[0], command, env)


def resolve(capability: str) -> list[dict]:
    """The organisation's tools for a capability, each way to reach them, and which one to use."""
    from .ontology import Ontology
    rows, servers, chosen = Ontology().run("tools", capability=capability.replace("-", " ")), mcp_servers(), set()
    for row in rows:
        row["ready"] = "yes" if row.get("mode") and ready(row, servers) else "no"
        row["use"] = "use this" if row["ready"] == "yes" and row["tool"] not in chosen else ""
        if row["use"]:
            chosen.add(row["tool"])
    return rows
