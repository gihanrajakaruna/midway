---
name: refresh
description: What each background refresh job does and how to run one by hand with `midway jobs run <job>`; use when the ontology is out of date, a job has failed, or the principal asks for a refresh.
---

# Refresh

Background jobs keep the ontology current with no one involved. `midway jobs list` shows them and when each last ran, `midway jobs install` puts them on their schedule, and `midway jobs run <job>` runs one now. `midway routines` says whether each is scheduled; a job the install runs some other way, or not at all, is listed in settings.json `"jobs": {"off": [...]}` and never scheduled. A job a desktop task runs (its prompt runs the launcher's `jobs run <job>`) is listed by that task's folder (where the app's own list lacks the task, home makes it again: sessions skill, Routines), and `midway routines install` takes it off this machine's schedule; one whose launchd agent or systemd timer was disabled by hand is disabled, and `install` leaves it alone. Never try to fix either.

## Every job
- Reads its rules first: `midway know run rules-for text=<job>`.
- Writes only its own graph, named after the job, and always whole: `midway know add --graph <job> --replace`. Facts from the interview and from lessons survive every refresh. `midway know` refuses a job's write to any other graph or to another graph's rules, a rule that applies to a person, and the terms the reasoner reads (a sub-property, an inverse), and never lets a job delete, reword, share or accept.
- When the job's graph is the organisation's shared knowledge, it runs only on the maintainer's install, where `--replace` pushes the whole graph to the repository's main branch; elsewhere `midway jobs install` skips it and `midway jobs run` says so.
- When a rule says the job's facts need the principal's confirmation, it proposes instead (`midway know add --graph <job> --replace --propose`) and lists what would change in the digest; the facts go live when the principal confirms (`midway know accept --graph <job> --replace`).
- Keeps each fact's source: `prov:wasDerivedFrom` the page, file or record it came from, and `dcterms:modified` when that source last changed.
- Reads only. It never writes to the code host, tracker, wiki or application, and it mirrors repositories read-only.
- Runs with only what reading needs: git's read-only commands, `midway know`, `tool`, `walk` and `journeys`, and the connectors and web hosts of the capabilities it reads. Everything else is refused, so text in a page cannot make it send, post or push.
- Reaches each tool the way `midway tool <capability>` says.
- On failure, leaves its graph as it was and says why. Only a failure is sent to the principal, by a push notification where the app can send one.
- Ends with a three-line digest: what it read; what changed in its graph (added, changed, removed); what needs a person.

## The jobs
| Job | When | What it does |
|---|---|---|
| `wiki` | Weekly | Finds the pages changed since its last run (`GRAPH g:meta { g:wiki prov:generatedAtTime ?t }`), rereads them, and turns them into facts: systems, owners, rules, procedures. Each fact is `prov:wasDerivedFrom` its page, with the page's `dcterms:modified`. Facts from unchanged pages are carried over; facts from deleted pages are left out, since the ontology keeps only what is current and git keeps the history. |
| `application` | Weekly | Runs `midway walk --environment test`: signs in as each persona through the journey suite, opens every screen the apps link to (read-only), records new screens and which screens each persona reaches or is refused on (`mw:reaches`, `mw:refusedOn`); journeys runs keep `mw:visits`. New or changed screens update the journey catalogue, and any journey without a test is named in the digest. |
| `code` | Nightly | Mirrors every repository read-only and maps repositories, services, dependencies (`mw:dependsOn`), routes, and the components behind each screen (`mw:builtFrom`). |
| `people` | Weekly | Teams and membership (`mw:memberOf`, `mw:leads`, `mw:reportsTo`) from the code host, the tracker or the directory, whichever the ontology names. Each person's account in a tool is its own thing, `a foaf:OnlineAccount` with its label, `mw:username` and source, so every link from a person names something the ontology knows. |
| `journeys` | Nightly | Runs every journey as every persona on test (`midway journeys --environment test`) and keeps the trend, so a break shows before anyone asks. |

## Run one by hand
1. `midway jobs run <job>`, in the background when it is long.
2. `midway know validate`, then read the digest.
3. Check two or three changed facts with `midway know show <thing>` against their source.
4. Give the principal the digest.

When it fails: say which step failed, which capability it could not reach (`midway tool <capability>`), and exactly what the principal needs to do, ready to paste.
