# Changelog

Midway follows [semantic versioning](https://semver.org/). Until 1.0, a minor version may change interfaces.

## Unreleased

- A retired binding is never used: `midway mcp-run`, `midway connect`, the programs `discover` looks for and the review account's token (`midway approve`) leave out a binding marked `mw:retired`, or one only retired tools reach. Before, correcting a local connector by adding a new binding and retiring the old one ran it with both bindings' environment merged.

Behaviour that installs had been keeping as their own rules, and that every install needs:

- Deliver, refusals: a call denied with no reason is most often a permission setting, confirmed with the smallest harmless call of the same kind; a guard doing its job means the work changes, not the guard; and one unexplained refusal is never written down as a standing rule, because the duty stays and is tried again when next due.
- Deliver, Asking: each question to the principal stands on its own, naming its item and quoting in full any text to approve. Before asking for a sign-in, the page is opened and read; another session's word that one is needed is checked the same way.
- Deliver, Understand: a ticket is set to the status its workflow gives work under way when the work starts, where a rule allows.
- Deliver, Rounds: a fault found in something else becomes a ticket and a line to the principal, never work inside this change; a go-ahead ends when the change it was given for fails its test.
- Deliver, Ship: CI is watched after every push, in the same turn, and read through the code host. Where the desktop app's pull request tools cannot read the organisation's code host, their silence is never green; the pipeline-watcher agent says the same.
- Deliver, Release: before the first production deploy, look for an open or very recent incident; right before each one, read what production runs and stop where it is newer than the release.
- Deliver, Report: Outstanding lists only what waits on someone else or on a time not yet come.
- Journeys: while a run is going, processes are never listed with their full command lines or environment, since the suite's processes carry the sign-in secrets there.
- Review: a review account reads the change's threads, conflicts and distance behind its target again immediately before approving, and waits for a review bot it asked.

## 0.6.0

- Neither home nor a working session clears its context for size (check-ins no longer tell a session at 60 per cent to write a hand-over and clear itself): Claude Code compacts it when it fills, at the size the principal sets. A PreCompact hook (`midway compact-hook before`) tells the summary to keep what a hand-over would (the principal's unfinished orders and approvals in their exact words, every head, gate and check in play, the sessions waiting and the next step), and a SessionStart hook for a compaction (`midway compact-hook after`) names the sessions working on open threads and reminds home to keep its check-in loop. Home clears only to load a new version of the plugin or of Midway, which a compaction does not load.
- Clearing home runs as commands instead of steps in words: `midway restart arm` writes `ARMED` to the state file and prints the time to fire the restart task at; `midway restart running` is home's first step after the clear, a lone first tool call whose exact command the restart task's message carries so home writes it before reading anything, and names the hand-over (now kept at `restart/handover.md` in the Midway home, so a cleared home can find it); `midway restart check [--wait N]` says RESTARTED or PENDING, so the task never judges by how home looks; and `midway restart task --home <id>` prints the task's prompt, filled in with the orchestrator's name, home's session id and the launcher's path.
- A check-in watchdog: an hourly scheduled task, with the prompt `midway watchdog task` prints, runs `midway watchdog check`, which says WAKE when a restart was armed and not picked up, or when work is open and the check-ins stopped (ten minutes past the next time the last one gave, or 35 minutes after one that gave none), and messages home to carry on. An install changes those limits in settings.json (`watchdog`), and the principal's rules choose the task's model. The sessions skill says how to set it up, and every check-in now logs one `Check-in:` line with its next time, whatever it found, so the watchdog can see it. `midway restart running` also undoes an arming whose task could not be set, and says when the hand-over it names is older than the arming.
- A rule of the principal's can say which Claude Code permission it lets sessions use without asking (`mw:permits`, such as `mcp__server__tool` or `Bash(command:*)`, never a whole tool or server such as `Bash`, `Read(**)` or `mcp__server`; a refresh job may never write one), since such a rule still meets a permission prompt or an auto-mode refusal until Claude Code's settings say so. `midway permissions` shows the entries the live rules in the principal's own graph permit that the settings lack; the principal adds them with `--apply` in a terminal of their own, typing `apply` to confirm (it is refused inside a session and without a terminal). It adds each to `permissions.allow` and the rule's statement to `autoMode.allow` (keeping Claude Code's own auto-mode rules with `$defaults` when it starts that list), reads `CLAUDE_CONFIG_DIR` where it is set, names each entry it added that no live rule permits any more for the principal to remove, keeps a dated backup, follows a linked settings file, changes nothing else and adds nothing on a second run.
- A fact written with Midway's term names under another namespace (such as `https://example.org/ontology#statement` for `mw:statement`) matches no query, so a rule written that way was never loaded, at session start or anywhere, and nothing said so. `midway know add` and the setup page now refuse it and name each such term with the one Midway reads (a namespace counts when it names Midway or gives a rule its statement, so another vocabulary's terms, such as schema.org's `email`, are kept as before); `midway know validate` lists any already held; and session start says how many entries are written that way. A term under Midway's own namespace that the schema does not define is kept, with a warning on `know add` and in `know validate`.
- A fundamental rule, stated in the contributor notes, CLAUDE.md and the deliver skill's Learn step: Midway takes only what every install needs, whatever its tools and policies. What exists because of one principal's or organisation's circumstance is a fact or rule in that install's ontology, and a script that serves it stays with that install. A smoke test fails on an email address or a home folder in any tracked file and checks that the rule is stated.

## 0.5.0

From the later stages of a trial run of one change (approval, release, production, monitoring and close-out):

- Deliver: when the release stands, the monitoring stage closes each ticket the change delivers, with the outcome against the frame and the change record's link, where a rule allows it. A release that failed or was rolled back leaves its ticket open. The report names each ticket and whether it is closed, and a delivery whose release stands is not reported as done while one is open. The orchestrator does the same when it runs the close-out from home.
- `midway change record` refused by the tool says which fields it sent and that the fields a tool takes are named in its binding's `RECORD_FIELDS`; the deliver skill says the same, and no longer gives the default fields as if every tool took them.
- `midway record add <name> <stage> -` keeps an entry's lines: the first line on stdin is stamped, and the lines after it sit beneath it, indented, where the command reads none of them as an entry or a heading of its own. A line given on the command line is one line, as before.
- `midway deploy` given a deploy job's name says to give the job's id, and the deliver skill and the README write the command as `midway deploy <project> <job id> --change <id>`.
- Production monitoring: the monitor agent reads what has already passed and never waits on a timer. A session waits for the window's end inside its turn and then dispatches it, and an orchestrator monitoring from its home dispatches it at the first check-in after the window ends. The monitor compares rates and never counts, reports each place a service runs on its own (a quiet standby proves nothing), and names another release of the same service inside the window.
- The frame: a production criterion says where it can show, such as the region, tenant or route that carries the traffic it needs, and the plan names that place with the signal.
- Deliver, review and sessions: a step a rule may refuse runs as a command of its own, since one refused part refuses a whole chained command; a read that fails or comes back empty is read again before it is acted on, and is never taken for a moved head; reviewers are given full paths that have been looked into first; and the run's evaluation says whether each refusal's cause is gone or will stop the next run too.

From the trial's evaluation of itself:

- The frame: each thing the value promises has a criterion that would show it. A criterion that compares with today (nothing new is sent, nothing changes for a user) is measured against what is held or seen today, read from where it lands. Where a request names some of a kind, such as two services of three, every one of that kind is listed and the rest are settled as in or out of scope.
- A criterion that an environment or a monitoring window gave nothing to show ends as not shown, never as proved. The evaluation judges the value promise by promise and each criterion as proved, partly proved, not proved, not shown or not run, and the orchestrator says which proofs it read again and which are a session's claim only.
- Deliver and sessions: a delivery's report, and the orchestrator's report on it, ends with Outstanding: each criterion short of proved with its owner and what happens next, each follow-up with its ticket or draft, and anything else not done, or "Outstanding: nothing". A criterion still due in a later stage is handed on as open, not raised as a follow-up.
- The run record: a number is written once, with the query or command it came from and its window, and reports and hand-overs cite that entry. A second measurement or verdict that differs is its own entry, naming the one it differs from; both are reported as differing until that is settled, and an elevated reading is never held back.
- Production proof is given as something another session can read again, or said to rest on a screenshot. The orchestrator reads it again or looks at that screen itself, or reports it as the session's claim.
- Before it reports, a session raises a ticket for each follow-up the work leaves, where a rule allows, or drafts it; the orchestrator takes up what was only drafted, under the same rule. Learn starts from the record's `lacked` lines for what the ontology lacked, and what Midway lacked goes to the evaluation.
- Review and release: a wrong claim in a change's description, ticket or change-record wording is a finding reported before any approval, and the change record is raised from the corrected words. A correction that lands later is made in the record while it is not yet approved; once it is approved it goes into the close-out, and the record's own fields are edited only on the principal's word.
- Asking: a step only the principal can take by hand is asked for as soon as it is known to be coming. A brief leaves the rules to the session's own reads, and gives the query and its result where it says no rule applies.

## 0.4.0

- Deliver: before any plan the work has a frame of four parts: the request (a ticket, or with no ticket the principal's words and any text they passed on), its intent, its value (what it is worth and to whom) and its verification (numbered criteria for the tests, a non-production environment and production, against a baseline). The plan maps each criterion to a named check, reviewers get the request's words with the stated intent, the production criteria are checked in the monitoring window, and the report gives the outcome against the frame.
- A run record for each piece of work, in the Midway home (`records/`): `midway record open <name>` takes the frame on stdin, refuses one missing any of the four parts and never replaces one; `midway record add <name> <stage> "<line>"` adds a time-stamped line, marked when it is a question, a refusal, a stall or something the ontology or Midway lacked; `midway record show <name>` prints it, with `--marks` and `--times`; `midway record evaluate <name>` adds the run's evaluation of itself. Every session on the work writes to the same record.
- Deliver ends by evaluating the run from its record: each stage and how long it took, every question asked of the principal, every refusal and stall, what the ontology and Midway lacked, how each model served, and a verdict against the frame as first written. The orchestrator checks it against the record and adds the verdict on what finishes from home.
- Asking: the deliver, ticket, sessions and knowledge skills say to answer from the ontology first, ask only what changes the frame or cannot be undone, and write each answer into the ontology or the run record so it is not asked twice.
- Sessions: the orchestrator chooses a model and effort for each session (a rule first, then by what a mistake would cost; a reviewer never weaker than the author) and records the choice with its reason. A brief carries the request in full, the run record's name and the model. When the app refuses a repository's folder, the session starts in a folder the app already knows and makes its own worktree.
- Review: a change with no ticket is reviewed against its run record's frame.
- From a trial run of one change: deliver and ticket look for work already under way in the repository's open review requests and branches, not only in the tracker; a brief that asks for a ticket in the principal's words is the yes to create it; a session waits for its own agents and suites inside its turn, and the orchestrator does nothing on a note that changes nothing; a session adds a `state` line to the run record before its context is compacted or cleared; home is not cleared while a session's question waits on it; a refused step is never worked around by another route; and no skill deletes a folder tree to tidy up (a worktree goes with `git worktree remove`, a scratch folder is left to the system).

## 0.3.1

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
