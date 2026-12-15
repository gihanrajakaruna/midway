---
name: journeys
description: Run the organisation's journey suite as each persona with `midway journeys` and read the persona-by-journey result; use to verify a change end to end, after a deploy, or when asked whether the application works for each role.
---

# Journeys

A journey is what a user is trying to get done, across whatever screens it takes. A persona is a role every change is tested as. Both are in the ontology, with the suite that runs them.

## Know what you are running
- `midway know run personas`: each persona, its unit and access, and its account per environment, with whether that account is approved for production.
- `midway know run environments`: each environment, its tier and address.
- `midway know run journeys-for-repo repo=<name>`: the journeys a change to that repository touches, and the personas that run them. `midway know show <journey code>` gives a journey's tag and suite.
- A persona `mw:mayRun` the journeys it should complete and `mw:mustBeRefused` the ones it must be stopped from.
- A journey that also signs in as a second persona (one user makes a record, another must not open it) names it with `mw:needsPersona`, on the journey or on its suite. The runner gives that persona's account on the same environment to the journeys command, for that run only, as `<STEM>_USERNAME` and `<STEM>_PASSWORD` (its label in capitals, other characters as `_`).

## Run
```
midway journeys --environment test                  # every journey as every persona
midway journeys --environment test --persona "<name>"
midway journeys --environment test --grep <tag>     # only the journeys with this tag
```
- On a branch preview, before merging: run as the accounts of the environment whose sign-in the preview uses, and point the suite at the preview with `--set`, as the preview environment's facts say. For a change: the journeys and personas `journeys-for-repo` gives for each repository in it, after the last deploy to that environment. Before approval: the full matrix.
- After a production release: `--environment production`, which runs only as accounts the principal approved.
- Run long suites in the background and report when they finish.

## Accounts and secrets
- Each persona has its own account per environment. The username is in the ontology; the password is in the keychain under the account's `mw:secretRef`, and only the runner reads it. You never read, type or print a password, in a browser or anywhere else.
- `midway secret check <name>` says whether a secret is set. When one is missing, give the principal `midway secret set <name>` to run in their own terminal.
- While a run is going, its processes carry the sign-in secrets in their environment, and a process listing can print them. Never list processes with their full command lines or environment: to see whether a run is alive, match by name and print process ids only, or read the run's own output.
- One sign-in attempt per run, so an account never locks. A failed sign-in is reported, never retried in a loop.
- Production runs only as accounts with `mw:approvedForProduction true`. That approval is the principal's, given on the setup page; never record it yourself. Production journeys read by default; a journey that writes there uses only records its persona creates and removes, and only where a rule allows it.

## Read the result
The result is a grid: a row per persona, a column per journey. Read each cell as one of:
- **Passed**: the persona completed a journey it may run, or was stopped from one it must be refused.
- **Failed**: the step, what was expected and what was seen, with the screenshot and trace. Failing for one persona points at access; failing for every persona points at the journey, the build or the environment.
- **Not refused**: a persona completed a journey it must be refused. That is a security finding and a blocker.
- **Not run**: no account, no secret (the persona's own, or a second persona's the journey needs), not approved for production, or the environment down. Not run is never a pass: say what is missing and who can fix it.

Before blaming the change, compare with the last nightly run (refresh skill) or a run on the default branch's build: a failure there too is not this change. Report the grid, every failure with its evidence, and every cell not run.
