# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Midway is a Claude Code plugin (`.claude-plugin/`) plus a Python CLI. An orchestrator works for a principal and knows the organisation through an OWL ontology queried in SPARQL. **Midway's code names no organisation**: every person, team, system, tool, rule, journey and persona is a fact in an install's ontology, never a constant in code. Midway names no product either: where it runs a tool itself (a shared secrets store, a change-management system), the commands are `mw:operation` values on the tool's binding in the ontology (`operations.py`), set up by the principal. The GitHub and GitLab paths in `merges.py` and `org.py` are the only built-in code-host adapters.

## Running

`bin/midway` is a `uv run --script` with inline dependencies (pyoxigraph, pyshacl, keyring); CI (`.github/workflows/tests.yml`) runs pyflakes and the smoke tests on Linux and macOS. `python3 tests/smoke.py` runs the smoke tests, each against a throwaway Midway home; run them after any change to the schema, shapes, queries or `ontology.py`. Run commands directly:

```bash
bin/midway -h
bin/midway know queries
bin/midway know run principal
bin/midway know sparql "SELECT ?name WHERE { ?p a mw:Person ; rdfs:label ?name }"
bin/midway know validate
bin/midway know run gaps     # what the ontology is missing
bin/midway know retire id:<old> --by id:<new>
bin/midway know reword id:<rule> "New wording."   # one rule's statement, where this install holds it
bin/midway repo <repository>   # its folder in the workspace, cloned the first time
bin/midway context          # what the SessionStart hook prints
```

Set `MIDWAY_HOME` (default `~/.midway`) to a scratch directory to experiment without touching the real install; `MIDWAY_ORG` (default `$MIDWAY_HOME/org`) is the shared-knowledge checkout. Try the plugin unpublished with `claude --plugin-dir .`.

Installed from a checkout as a directory marketplace, the plugin is read straight from the checkout (`claude plugin list` says "Read from"): new sessions run whatever is saved there, uncommitted edits and the checked-out branch included, with no plugin update. Claude Code also keeps a copy of the installed commit, which the launcher (below) runs unless the checkout is pinned; that copy changes only when `version` in `.claude-plugin/plugin.json` is raised, committed and followed by:

```bash
claude plugin marketplace update midway && claude plugin update midway@midway --scope user
```

**Never write the plugin's own folder (`ROOT`) into anything that outlives a session.** For an install from GitHub it is `~/.claude/plugins/cache/<marketplace>/midway/<version>/`, and old versions are removed, so `ROOT` is only good for reading the plugin's own files. MCP connectors, scheduled jobs and the principal's shell run `launcher.command()` (`$MIDWAY_HOME/bin/midway`), a stdlib-only script `launcher.py` writes on every session start; it execs the plugin found from `MIDWAY_ROOT`, a checkout pinned in settings (`midway launcher --pin`), `installed_plugins.json`, then the last folder that wrote it. Pin the checkout while developing, so what runs outside sessions matches what runs inside them.

## Architecture

**Ontology store (`lib/midway/ontology.py`).** An in-memory Oxigraph store built on every `Ontology()`: the schema (`ontology/midway.ttl`) into `g:schema`, the organisation's shared graphs (from `org.load`), then the install's `~/.midway/ontology.trig`. Facts live in named graphs, one per source (`g:interview`, `g:wiki`, `g:code`, …); `g:meta` holds `prov:generatedAtTime` per graph. `reason()` materialises a small OWL RL subset (sub-property/class, symmetric, inverse, transitive, `mw:supersedes` → `mw:retired`) into `g:inferred` after every write. Queries run with the default graph as the union. `save()` takes a file lock, merges only the graphs this process changed (`self.changed`) into the on-disk TriG so concurrent writers don't clobber each other, and git-commits the Midway home. Pass `graphs=` to `Ontology.update()` or the next save rewrites every graph.

**Writes are validated.** `midway know add` loads Turtle (prefixes are prepended automatically; see `NS`), dates each new rule with `dcterms:created`, then checks the whole store against `ontology/shapes.ttl` via pyshacl and refuses on failure. The shapes also refuse a link to a thing the ontology does not know (`mw:LinkShape`) and a boolean or integer written as text. Schema changes usually need a matching shape and possibly a named query.

**Named queries (`ontology/queries/*.rq`).** The first line is a `#` comment used as the query's description in `midway know queries` and the session context. `$param` placeholders are replaced with escaped literals by `Ontology.run(name, param=...)`.

**Personal and business knowledge.** Kept apart: the graphs `principal` and `install` (and `meta`) are personal and live in `ontology.trig`; every other graph is the business's and lives in the repo at `MIDWAY_ORG`. `org.divide()` sorts triples between them, setup routes each confirmed fact by its `about`, and `know add` refuses a business write that names the principal or orchestrator. `Ontology(scope="personal"|"business")` (CLI `know --scope`) loads one part, read-only. `org.start()` begins a repo with no remote and moves a one-store install's business facts into it; `org.publish_to()` adds the remote. With no remote, a maintainer's commits are fast-forwarded into the local checkout.

**Shared knowledge (`lib/midway/org.py`).** An org's git repo of Turtle files (`graphs/<g>.ttl` or `graphs/<g>/<thing>.ttl`) loaded read-only. A write to a shared graph lands in `held-<g>`, moves to `raised-<g>` when a merge request is opened (`know share`), and is dropped by `forget_shared` once a sync brings it in. Maintainer installs push straight to main and run refresh jobs that replace whole shared graphs (`know add --replace`, optionally `--propose` then `know accept`). The graphs `principal`, `install`, `meta`, Installation/Orchestrator individuals and anything matching the `SECRET` regex are never shared; `midway org check` is the shared repo's CI.

**Session context (`cli.py: context`).** The SessionStart hook prints `context/guide.md` (a `str.format` template: `{orchestrator}`, `{principal}`, `{pronouns}`, `{organisation}`, so literal braces must be doubled), then the principal's "always" rules, then shared-knowledge, open threads, named queries and stats. Past about 10,000 chars of hook output Claude Code keeps none of it in context, only a 2,000-char preview, so `CONTEXT_LIMIT = 9500` and each later section has progressively shorter variants that are chosen until the whole fits. If it still does not fit, the longest "always" rules are named instead of printed, never cut off, and `midway know add` of an "always" rule says how full session start is and warns once that starts (`session_start_room`). Keep additions within that budget.

**Other modules.** `tools.py` resolves a capability to a tool and the way to reach it (MCP connector → CLI → API) and starts local MCP servers with keychain secrets. `operations.py` runs the named operations a binding defines (`mw:operation "NAME=command"`): `{placeholders}` are shell-quoted, a secret value goes on stdin, `mw:secretEnv` fills settings from the keychain. `secrets.py` gets secrets from env → keychain → the org's shared store (operations `list`, `read`, `write`, optional `check`), never printing values. `merges.py` and `changes.py` deliberately expose only narrow actions (approve a specific reviewed SHA, merge if clean; show a change, write only its close-out fields from a JSON file, or close it as Completed/Failed through the operations `show`, `record` and `close`) so a permission rule on those commands grants nothing more. `deploys.py` is the same for production: it plays one manual deploy job through the deploy tool's operations `job`, `play` and `trace`, only when every guard in that binding's `mw:env` passes (DEPLOY_SCOPE, DEPLOY_JOBS, RELEASE_TAG, DEPLOY_BARRED, and DEPLOY_CHANGE_STATUS read through the change-management `status` operation), listing every one that fails. `windowguard.py` is a PreToolUse hook on every MCP and shell call: it refuses an observability or time-series read wider than settings `window_guard` allows (logs 24 hours, other data 7 days), reading SINCE/UNTIL clauses, start/end arguments and spans; it never loads the ontology, so session start notes the observability tool's MCP servers and commands in `cache/window-guard.json`, and it fails open. `repos.py` keeps repositories under one workspace (settings `workspace`, else the home folder): `mw:checkout` is relative to it, and `midway repo` gives a repository's folder, found by its recorded checkout or by its remote in the workspace, and cloned through the code host's command-line tool (or the repository's `mw:url`) the first time it is needed. `memory.py` is the orchestrator's own log and threads, kept separate from the ontology. `jobs.py` runs refresh jobs as headless Claude sessions using the `refresh` skill, each writing only its own graph and allowed only read-only git, `midway know`/`tool`/`walk`/`journeys`, and the connectors and web hosts of the capabilities it reads (`READS`), since jobs read untrusted pages. A job's session runs with `MIDWAY_JOB` set, and `jobs run` refuses inside one, so a job never starts itself again; its git never prompts and signs in through the code host's command-line tool (`glab` or `gh` as a credential helper), never a keychain prompt no one is there to answer. `jobs install` schedules them with launchd on macOS and systemd user timers on Linux. `journeys.py` runs the journey suite as each persona. `setup_server.py` + `setup/` is a 127.0.0.1 setup page; `interview.py` holds its conversation: the topics, how the ontology shows each is known, and the prompt. The Knowledge step reads, edits and deletes entries directly (`knowledge`, `edit`, `delete`, `restore`); every path goes through `write()`, which validates, never deletes what the install stands on, and keeps `install`'s and the business's own places. What a turn notes is saved on the next turn (so a correction changes it first), and no topic is asked more than twice; where each stands is in settings.json (`interview`). The page's "Midway by" line is the author in `.claude-plugin/plugin.json`. `diagram.py` writes `$MIDWAY_HOME/midway.html` from `templates/diagram.html`; it holds an install's facts, so it refuses to write inside the plugin's folder.

**Plugin content.** `skills/*/SKILL.md`, `agents/*.md` and `hooks/hooks.json` are loaded into every session of an install. They are written to the orchestrator in second person and refer to the ontology for any organisation-specific fact. They work in Claude Code in a terminal; what needs the Claude desktop app's session tools (a home session, starting and following sessions, check-ins, push notifications) is used only where those tools are available. How a principal likes to work belongs in their own rules (`--graph principal`), never in `context/guide.md`. The guide is printed at every session start, so it only ever gets shorter: a smoke test holds it to its budget.

## Conventions

- Commit subjects are a plain sentence describing the behaviour change (no conventional-commit prefixes).
- British spelling throughout (organisation, licence).
- Never put organisation-specific names, real secrets or token formats in examples; use generic names such as `DATABASE_PASSWORD`.
- This checkout holds Midway's own source only. Drafts, reports, published artifacts, research and anything from an install go in the session's scratchpad or the Midway home, never here, ignored or not.
- A release raises `version` in `.claude-plugin/plugin.json` and adds its entry to `CHANGELOG.md`.
