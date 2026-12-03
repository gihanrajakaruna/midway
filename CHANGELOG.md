# Changelog

Midway follows [semantic versioning](https://semver.org/). Until 1.0, a minor version may change interfaces.

## Unreleased

- Clearing home: the restart task is armed about 20 seconds ahead instead of a few minutes, so home is back about a minute and a half after it clears. The restart is confirmed by a state file in the Midway home (`ARMED` when the task is armed, `RUNNING` written by home before anything else): the task reads it and messages home again until it has picked up, and tells the principal if it never does.
- Check-ins: the sweep runs at every check and archives every finished session, including one whose work someone else merged and every run of a scheduled task but its latest. An archive call that comes back once with a hook-changed input is issued again once with the input it quotes.

## 0.3.0

- The orchestrator is chief of staff in its home session: it answers only from its memory, session reports, the ontology and its log, sends all other work to its own session on the model it picks, and keeps its own context small. The guide is shorter overall, leaving more of session start for the principal's rules.
- Sessions start in the repository's folder, or the workspace for a change across repositories, with a worktree per change and a model per session.
- Check-ins keep the machine awake while threads are open, where the desktop app offers it.
- A workspace setting (`"workspace"` in `settings.json`, the home folder by default): a repository's `mw:checkout` is relative to it, so moving the workspace is one setting.
- `midway repo <repository>` gives a repository's folder: its recorded checkout, else a clone found in the workspace by its remote, else a fresh clone into the workspace's `clone_into` folder (settings, the workspace itself by default) or `--to <folder>`. It records the checkout it finds or makes in the install's own graph, and refuses to clone into a folder another repository would use. `midway repo` alone prints the workspace, and the `repositories` query shows the install's own checkout first.
- `midway know reword id:<rule> "<statement>"` replaces one rule's statement where this install holds it, and saves only if the shapes still pass.
- The `principal` named query returns one row when the same facts are held in more than one graph.
- A scheduled job no longer keeps a Midway copy's own `bin` folder on its PATH. Installed from a Claude Code session, it kept that session's plugin copy there, which an update removes and a move to another install leaves pointing at the old one. Run `midway jobs install` once to rewrite the schedule.

## 0.2.0

- Session start always fits what Claude Code keeps: once the optional parts are at their shortest, the longest "always" rules are named, never cut off, and `midway know add` warns when that starts.
- A window guard refuses observability and time-series reads wider than the install allows (logs a day, other data seven days, set in `settings.json`).
- `midway deploy <project> <job> --change <id>` plays one manual production deploy job only when every guard the deploy tool's binding sets passes, then follows it to its end.
- `midway change record <id> --file <json>` writes a change record's close-out fields through the change-management tool's `record` operation, and only those fields.
- Sessions: finished sessions are archived without asking, when a change's session reports done and at every check-in; reviewer sessions start with the change's session, since the desktop app starts sessions only in the principal's turns; home clears itself with a one-time scheduled restart; check-in lines name the next check; and briefs for observability work state their window.
- The guide says the orchestrator never stops, clears or restarts another session; home may clear only itself (sessions skill).
- Refresh jobs run unattended: a job's own session never starts the job again, and git signs in through the code host's command-line tool (`glab` or `gh`), never a keychain prompt.
- The people refresh job writes each person's tool account as its own thing (`foaf:OnlineAccount` with label, `mw:username` and source), so links from people pass the link check.
- A refresh job or other command no longer crashes when the `claude` command is not on PATH; it finds no connectors and uses the command-line tool.

## 0.1.0

The first public release.

- An orchestrator that works for a principal and knows the organisation through an OWL ontology, validated with SHACL and queried in SPARQL.
- Personal and business knowledge kept apart, with the business's shared through a git repository and changed by merge request.
- A setup page with one conversation, by voice or typing, and a Knowledge step to read, change and delete every entry.
- Skills to ask, write tickets, deliver changes, review a colleague's change, run journeys as each persona and keep knowledge current.
- Tools reached by capability: MCP connector first, then command line, then API.
- Shared secrets and change management through operations the ontology defines, so any store or system fits.
- Refresh jobs with read-only access, scheduled on macOS and Linux.
- Works in Claude Code in a terminal; the Claude desktop app adds a home session, check-ins and push notifications.
