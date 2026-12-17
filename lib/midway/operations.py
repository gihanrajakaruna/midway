"""Named operations: the commands a tool's binding defines in the ontology for a job Midway does itself.

Midway names no product. A tool that provides a capability, such as shared secrets or change management, is reached
by a binding with one `mw:operation` value per action, written NAME=command:

    id:binding-team-vault a mw:Binding ; mw:mode "cli" ; mw:command "vault" ;
        mw:secretEnv "VAULT_TOKEN=VAULT_TOKEN" ;
        mw:operation "list=vault kv list -format=json secret/team | jq -r '.[]'" ,
                     "read=vault kv get -field=value secret/team/{name}" ,
                     "write=vault kv put secret/team/{name} value=-" .

A command runs in the shell. Each {placeholder} Midway fills is shell-quoted, so a value is never read as shell; a
secret value goes on stdin, never on the command line. Settings come from the binding's mw:env and its secrets from
mw:secretEnv, filled from the environment or the keychain.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field

QUERY = """SELECT ?name ?b (GROUP_CONCAT(DISTINCT ?op; separator="\\n") AS ?ops) (GROUP_CONCAT(DISTINCT ?env; separator="\\n") AS ?envs)
  (GROUP_CONCAT(DISTINCT ?secret; separator="\\n") AS ?secrets) (MIN(?p) AS ?prio) WHERE {
  ?tool a mw:Tool ; rdfs:label ?name ; mw:provides CAPABILITY ; mw:reachedBy ?b . ?b mw:operation ?op .
  FILTER NOT EXISTS { ?tool mw:retired true } FILTER NOT EXISTS { ?b mw:retired true }
  OPTIONAL { ?b mw:env ?env } OPTIONAL { ?b mw:secretEnv ?secret } OPTIONAL { ?b mw:priority ?p }
} GROUP BY ?name ?b ORDER BY ?prio ?name"""
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def pairs(text: str | None) -> dict[str, str]:
    """NAME=value lines, as the ontology keeps them."""
    return dict(line.split("=", 1) for line in filter(None, (text or "").split("\n")) if "=" in line)


@dataclass
class Operations:
    tool: str
    commands: dict[str, str]
    env: dict[str, str] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)

    def has(self, *names: str) -> bool:
        return all(n in self.commands for n in names)

    def command(self, name: str, values: dict[str, str] | None = None) -> str:
        """The operation's command with its placeholders filled, each value shell-quoted."""
        values = values or {}
        return PLACEHOLDER.sub(lambda m: shlex.quote(values[m[1]]) if m[1] in values else m[0], self.commands[name])

    def run(self, name: str, values: dict[str, str] | None = None, stdin: str | None = None,
            timeout: int = 120) -> subprocess.CompletedProcess:
        import keyring
        from .secrets import SERVICE
        env = {**os.environ, **self.env}
        for setting, secret in self.secrets.items():  # never the shared store here: it may be this very tool
            value = os.environ.get(secret) or keyring.get_password(SERVICE, secret)
            if not value:
                raise SystemExit(f"{secret} is not in the environment or the keychain: run `midway secret set {secret}`.")
            env[setting] = value
        return subprocess.run(["/bin/sh", "-c", self.command(name, values)], input=stdin, env=env,
                              capture_output=True, text=True, timeout=timeout)


def find(capability: str, *needs: str) -> Operations | None:
    """The organisation's tool for a capability (a schema term such as mw:SharedSecrets) whose binding defines every
    operation needed, best first; None when the ontology names none."""
    from .ontology import Ontology
    for r in Ontology().select(QUERY.replace("CAPABILITY", capability)):
        ops = Operations(r["name"], pairs(r.get("ops")), pairs(r.get("envs")), pairs(r.get("secrets")))
        if ops.has(*needs):
            return ops
    return None


def needed(capability: str, label: str, *needs: str) -> Operations:
    """As find, but stops with what to add when the ontology has no such tool."""
    ops = find(capability, *needs)
    if not ops:
        names = ", ".join(f'"{n}=<command>"' for n in needs)
        raise SystemExit(f"The ontology names no {label} tool Midway can run: give the tool that provides {capability} a "
                         f"binding with mw:operation {names} (the knowledge skill, or `midway setup`).")
    return ops
