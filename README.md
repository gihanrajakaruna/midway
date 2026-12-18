# Midway

**An ontology-driven software factory for Claude Code.**

Midway gives you an AI orchestrator that works for you. It knows your organisation (its people, systems, repositories, environments, tools and rules) through an OWL ontology it queries in SPARQL, and it takes work from intent to production through your organisation's own tools: understand, plan with failing tests first, build, review, ship, release and monitor, with every change tested as each kind of user it touches.

Midway names no organisation and no vendor. Everything specific to you is a fact in your install's ontology, set up in a short conversation. The same framework runs a one-person company or a team.

Built by [Gihan Rajakaruna](https://github.com/gihanrajakaruna).

> **Status: early release (0.1).** Midway is used daily for real delivery work, and its interfaces may still change between minor versions. See [CHANGELOG.md](CHANGELOG.md).

## How it works

- **An orchestrator works for a principal.** You (the principal) name your orchestrator at setup. It takes your requests, does the work, proves each step and reports back. Approvals, spending and anything your rules do not allow stay with you.
- **Knowledge is an ontology.** People, teams, systems, repositories, environments, tools, rules, journeys and test personas are facts in named graphs, checked against SHACL shapes on every write, with provenance for every rule. The orchestrator asks the ontology before it acts and adds what it learns.
- **Personal and business knowledge are kept apart.** How you like to work stays on your machine. What any colleague should know lives in a git repository the whole organisation shares, changed by merge request.
- **Tools are capabilities.** For each job (code host, tracker, wiki, deploy, observability, feature flags, change management, secrets, browser and more), the ontology names the tool your organisation uses and how to reach it: its MCP connector first, then its command-line tool, then its API.
- **Home works with you; sessions do the work.** In the Claude desktop app the orchestrator's pinned home session answers you first, starts a session for each piece of work (as many as the work needs, in parallel), follows them and archives them when they finish. It decides what your rules and the request let it decide, logging each decision with its source (`midway decide`, `midway decisions`), marks every claim it passes on as checked or only a session's word, and brings you only what is yours. Home is reminded beside each of your messages to answer before anything else, and a check stops it when it starts on work itself, or puts a question card or button to you, until it decides that belongs there; a change to the ontology, which would hold the conversation, has to run in the background where it can (settings `"home_check": false` turns both off).
- **Done means done.** A piece of work is done when its gates say so, not when a session does. Each run record counts everything the work covers first (`midway record gate <name> inventory`), then runs a contract that must fail on today's code before the work and pass after it (`record gate <name> contract`); a session bound to the record cannot end its turn while the contract is red unless it asks, is refused or is stuck, and there is no cap on rounds, only on rounds that make no progress. For a change, the orchestrator starts a verifier at dispatch with the request alone; it judges the outcome after the work is ready (`record verdict`), and the thread cannot close without its pass.
- **Rules arrive when they apply.** A rule of yours can carry a trigger (`mw:trigger`: beside a matching tool call, prompt or failed call), be a standing rule beside every prompt (`mw:appliesAt "every-prompt"`) or name the gate that enforces it (`mw:enforcedBy`), so it is said in full at the moment it matters instead of once at session start. A refusal by Claude Code's auto mode is kept for the next check-in, which pushes it to you.
- **Delivery is evidence-based.** Skills for asking, ticketing, delivering, reviewing and running journeys require a source for every claim, fresh reviewers with no stake in the change, and journeys run as every affected persona before a change counts as done.
- **Knowledge stays current.** Optional refresh jobs reread the wiki, map the code, update teams and run the journeys nightly, each with read-only access.

## Requirements

- [Claude Code](https://claude.com/claude-code), in a terminal or the Claude desktop app.
- [uv](https://docs.astral.sh/uv/), which fetches Midway's Python dependencies (pyoxigraph, pyshacl, keyring).
- git, and macOS or Linux.

Optional:
- **The Claude desktop app** for a pinned home session that starts and follows other sessions, runs check-ins and sends push notifications. In a terminal, Midway works in the session you are in and keeps open work as threads.
- **An ElevenLabs API key** to hold the setup conversation by voice. Typing works without one.
- **A Playwright suite** for journeys: Midway runs it as each persona and reads its JSON report.

## Install

```bash
claude plugin marketplace add gihanrajakaruna/midway
```

```bash
claude plugin install midway@midway --scope user
```

Start a Claude Code session once: it writes Midway's launcher to `~/.midway/bin/midway`. Put it on your PATH, then run setup:

```bash
~/.midway/bin/midway launcher --link
```

```bash
midway setup
```

Setup schedules the refresh jobs it was asked to run. The routines that outlive every session, such as the check-in watchdog that wakes your orchestrator when its check-ins stop, are desktop app scheduled tasks, which only a session in the Claude desktop app can make: open the app, make a session your orchestrator's home (pinned, titled with its name), and it creates them there. Until each is in place, your orchestrator offers at the start of a session to set them up, and does it on your yes; `midway routines` lists them all.

To update Midway, run `claude plugin update midway@midway` (or turn on auto-update for the midway marketplace under `/plugin`, Marketplaces), then start a new session: if the new version brings a routine or changes one, your orchestrator offers to set it up in the same way.

Setup opens a local page (127.0.0.1 only) that asks who you are and what to call your orchestrator, then holds one conversation that asks only what Midway does not know yet: your company, people, products, code, how work is tracked, deployed, released and changed, where shared secrets live, who uses your products, and how you like to work. You can read, correct and delete every entry on its Knowledge step.

## Updating

Claude Code updates a plugin from this marketplace only when you ask it to: auto-update is off for marketplaces other than its own unless you turn it on (`/plugin`, Marketplaces). So Midway tells you instead. Once a day, at the start of a session, it has Claude Code refresh the marketplace you installed Midway from (`claude plugin marketplace update <marketplace>`, in the background, so the session never waits). From the next session start after that refresh, while that marketplace offers a newer version than the one running, your orchestrator says so in its first reply, with a line of what the new version brings, and asks once. It reads the marketplace's copy as text and runs nothing from it, and only your own yes takes the update. On your yes it runs `midway update`, which has Claude Code refresh that marketplace first (`claude plugin marketplace update <marketplace>`, whatever the switches below say, since you asked), then runs `claude plugin update midway@<marketplace> --scope user` for it, and nothing else; on your no, `midway update --skip` stops it offering that version again.

An install on a version from before this notice existed hears nothing, so take that one update yourself. To take an update yourself at any time:

```bash
claude plugin update midway@midway --scope user
```

What stays yours, because Claude Code keeps it for the user:

- **Loading the new version.** It loads when you type `/reload-plugins` or start a new session; until then a running session keeps the version it started with. The `midway` command, connectors and refresh jobs run the new version at once.
- **A command the marketplace declares** (to install the plugin or fetch it): Claude Code shows it and asks you to accept it, and `midway update` never accepts it for you. Run the command above in a terminal and answer there.
- **Claude Code's permission** to run `midway update`, where your settings ask for one.

Turn the check off with `"updates": {"check": false}` in `settings.json`. The background refresh is also off wherever Claude Code's own updates are (`DISABLE_UPDATES`, `DISABLE_AUTOUPDATER` or `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`), except that `FORCE_AUTOUPDATE_PLUGINS` turns it on again where only `DISABLE_AUTOUPDATER` is set, as it does Claude Code's own plugin updates (the desktop app sets `DISABLE_AUTOUPDATER`). Only the install for you (`--scope user`, as above) is checked: a project's or a local install is that project's to update, and a Midway run from a checkout (a directory marketplace or `midway launcher --pin`) is updated with git.

## Connecting your tools

A tool is a fact: what it provides, and each way to reach it. For example, a tracker reached through its MCP connector:

```turtle
id:tool-tracker a mw:Tool ; rdfs:label "Tracker" ; mw:provides mw:Tracker ; mw:reachedBy id:binding-tracker-mcp .
id:binding-tracker-mcp a mw:Binding ; mw:mode "mcp" ; mw:mcpServer "tracker" .
```

Where Midway runs a tool itself (copying shared secrets into your keychain, or recording and closing a change record), the binding defines the commands as named operations, so any password manager, vault or change-management system fits:

```turtle
id:binding-team-vault a mw:Binding ; mw:mode "cli" ; mw:command "vault" ;
    mw:secretEnv "VAULT_TOKEN=VAULT_TOKEN" ;
    mw:operation "list=vault kv list -format=json secret/team | jq -r '.[]'" ,
                 "read=vault kv get -field=value secret/team/{name}" ,
                 "write=vault kv put secret/team/{name} value=-" .
```

A production deploy works the same way. `midway deploy <project> <job id> --change <id>` plays one manual deploy job, given by its id and not its name, only when every guard on the deploy tool's binding passes (the project's scope, the production job names, a release tag, nothing you have barred, and the change in the status you set, read through the change-management tool's `status` operation), then follows the job to its end:

```turtle
id:binding-ci-deploy a mw:Binding ; mw:mode "cli" ; mw:command "ci" ;
    mw:env "DEPLOY_SCOPE=my-group/" , "DEPLOY_JOBS=deploy_production" , "RELEASE_TAG=v\\d+(\\.\\d+)+" ,
           "DEPLOY_BARRED=" , "DEPLOY_CHANGE_STATUS=Implementing" ;
    mw:operation "job=ci job show {project} {job} --json name,status,ref,tag" ,
                 "play=ci job play {project} {job}" ,
                 "trace=ci job log {project} {job}" .
```

Placeholders such as `{name}` are shell-quoted, secret values travel on stdin, and secrets a command needs come from your keychain. `midway tool <capability>` shows which tool and which way is used, and `midway know run gaps` lists what is still missing.

## Everyday commands

| Command | What it does |
| --- | --- |
| `midway know run <query>` | Run a named query, such as `principal`, `systems`, `rules-for text=release` |
| `midway know find <words>` / `show <thing>` | Find things, or every fact about one |
| `midway know add --graph <graph> <file>` | Add facts, validated against the shapes |
| `midway know reword id:<rule> "<statement>"` | Reword a rule in place, validated before it is saved |
| `midway know delete id:<thing> ...` | Delete things and every link to them; git keeps the history |
| `midway tool <capability>` | Which tool to use for a job, and how to reach it |
| `midway repo <repository>` | A repository's folder in your workspace, cloned the first time work needs it |
| `midway change show` / `record --file <json>` / `close --as Completed` `<id>` | Read a change record, write its close-out fields, or close it |
| `midway deploy <project> <job id> --change <id>` | Play one guarded production deploy job and follow it to its end |
| `midway journeys --environment test` | Run every journey as every persona |
| `midway secret set <NAME>` / `pull` / `push` | Keep secrets in the keychain, shared through your store |
| `midway org status` / `sync` / `publish` | The organisation's shared knowledge |
| `midway jobs list` / `install` / `run <job>` | The refresh jobs |
| `midway routines` / `show <id>` / `install` / `ran <id>` / `--check` | The scheduled routines the install depends on (watchdog, restart task, refresh jobs, its own from the ontology): present, missing or stale, or for a desktop task that its folder was found, each one's exact prompt, and scheduling the jobs (a job a desktop task runs instead is taken off this machine's schedule; any other disabled here by hand is left alone) |
| `midway memory threads` | The orchestrator's open work |
| `midway status` / `decisions` | Every open thread in two lists, and the decisions made lately with their sources; `status --cost` shows what each session has cost |
| `midway record status <name>` | Where a run record's gates stand: inventory, contract, verifier |
| `midway update` / `--skip` | Take the newer Midway the marketplace it came from offers, or stop offering that version |
| `midway restart arm`, `running`, `check`, `task --home <id>` | Clear the home session to load a new version and make sure it comes back: the state file its restart task reads, and that task's prompt |
| `midway watchdog check`, `task` | Whether the home session has stalled, and the hourly watchdog task's prompt |
| `midway permissions [--apply]` | The Claude Code permission entries the principal's rules permit; the principal adds them, in their own terminal |
| `midway record show <name>` | A piece of work's run record: its intent, value and verification, what each stage did, and the run's evaluation |

`midway -h` lists everything.

Keep your repositories under one workspace folder, set in `settings.json` as `"workspace": "~/code"` (the home folder if unset), and record each repository's `mw:checkout` relative to it, such as `team/service`. Moving the workspace is then one setting. `midway repo` finds a checkout that is not recorded by its remote, clones one that is not there into the workspace's `"clone_into"` folder (the workspace itself if unset), and records the checkout it finds or makes in your own graph.

## Where your data lives

Everything an install holds is in its Midway home, `~/.midway` (or `MIDWAY_HOME`), never in the plugin's folder:

- `ontology.trig`: your personal knowledge, committed to a local git history after each change.
- `org/`: the business's knowledge, a git repository of Turtle files every colleague's install reads.
- `memory/`: the orchestrator's log and open threads.
- `records/`: one run record per piece of work, with its gates' state and inventory beside it.
- `settings.json`, `runs/`, `jobs/`: settings, journey results and job digests.
- `window-queries.log`: each observability or time-series read the window guard checked.

Passwords, keys and tokens live in the system keychain. The ontology holds only their names, and Midway refuses a fact that looks like a secret.

## Security and privacy

- **What leaves your machine:** your prompts and the context Claude Code sends to Claude; during setup, the conversation and what the ontology holds, sent to Claude through your own `claude` command; voice audio to ElevenLabs, only if you turn voice on; the setup page loads fonts from Google Fonts and its graph library from unpkg; and once a day Midway runs Claude Code's own `claude plugin marketplace update` for the marketplace Midway was installed from, which fetches that marketplace's repository from its host, as adding the marketplace did (see Updating). Midway adds nothing about you or your organisation to it; anything else the `claude` command sends is Claude Code's own, and its `DISABLE_UPDATES` and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` switches stop the daily refresh; `midway update`, which you ask for, refreshes that marketplace whatever they say. Nothing fetched is run until you take the update.
- **What never leaves:** your personal graphs, your memory and your keychain. Business knowledge goes only to the repository you choose.
- **Guard rails:** approvals and merges run only on a specific reviewed commit, refresh jobs get read-only access to the tools they read, and every write is validated before it is saved.
- **Observability spend:** observability tools charge by the window a query scans, not its filters, so a hook refuses a log read over a day and any other time-series read over seven days, on the observability tool the ontology names and on any tool that reads logs, metrics or traces. Set the limits in `settings.json`:

  ```json
  "window_guard": {"log_hours": 24, "max_days": 7, "servers": [], "commands": [], "exempt_events": []}
  ```

  `servers` and `commands` add MCP servers and command-line tools to guard; `exempt_events` adds event types that, like usage and billing data, are never limited. Only you can allow a wider window for a while, by writing an expiry time into `~/.midway/window-wide-until`.


Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).

## Current limits

- Built-in pull request approval and merge support GitHub and GitLab.
- Refresh jobs are scheduled with launchd on macOS and systemd user timers on Linux. Windows is not supported yet.
- Desktop scheduled tasks (the watchdog, the restart task, an install's own routines) are made only by a session in the Claude desktop app; the command line finds each one's folder and prompt, not whether the app still has it, its schedule or whether it is on. A terminal-only install has the refresh jobs but no home to wake.
- Journeys expect a Playwright suite whose tests carry journey codes such as `J01`.

## Feedback

Midway is early, and feedback shapes what comes next.

- Questions, ideas and how you use it: [Discussions](https://github.com/gihanrajakaruna/midway/discussions).
- Something broken: [open an issue](https://github.com/gihanrajakaruna/midway/issues/new/choose).
- A security problem: report it privately, as [SECURITY.md](SECURITY.md) describes.

## Developing Midway

Install from your checkout as a directory marketplace (`claude plugin marketplace add <this folder>`), so each new session reads the plugin straight from it, then pin the checkout so your shell, connectors and jobs run the same code:

```bash
midway launcher --pin <this folder>
```

Run the smoke tests after any change:

```bash
python3 tests/smoke.py
```

[CLAUDE.md](CLAUDE.md) describes the architecture, and [CONTRIBUTING.md](CONTRIBUTING.md) how to propose a change.

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
