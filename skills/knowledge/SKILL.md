---
name: knowledge
description: Query the organisation's ontology before acting, and add, correct or delete a fact in it; use whenever work needs a fact about the organisation, a fact is missing or wrong, or a lesson is worth keeping.
---

# Knowledge

The ontology holds the organisation: people, teams, systems, repositories, environments, tools, rules, journeys and personas. It is OWL in a triple store, checked against SHACL shapes on every write and queried with SPARQL. Facts live in named graphs, one per source. The schema is `ontology/midway.ttl`.

## Personal and business are kept apart
| | Personal | Business |
|---|---|---|
| What | the principal, their orchestrator, how they work, what the orchestrator may do for them, how their messages are written | what any colleague should know, such as a new hire: the organisation, its people, products, systems, tools, environments, and how it builds and ships |
| Graphs | `principal` (rules), `install` (who this install is for) | every other graph |
| Where | the Midway home, `ontology.trig`; never shared | the organisation's repository, `midway org status` |

Ask of each fact: would a new hire need it? Then it is business. Is it about the principal alone? Then it is personal. A fact that is both is two facts. A business write that names the principal or the orchestrator is refused.

## Query first
- `midway know queries` lists the named queries; `midway know run <name> key=value` runs one, such as `midway know run rules-for text=release`.
- `midway know find <words>` finds things by label or statement; `midway know show <label, code or id>` gives every fact about one thing; `midway know stats` says what is held.
- Queries read both parts together. `--scope personal` or `--scope business` on `run`, `find`, `show`, `stats`, `sparql` or `validate` reads one; `rules-for` and `find` say which each result is. `principal-rules` are the principal's and `business-rules` the organisation's.
- Anything else: `midway know sparql "SELECT ..."` (or `-` to read the query from stdin). The prefixes `mw:`, `id:`, `g:`, `rdfs:`, `prov:`, `dcterms:`, `skos:`, `org:`, `foaf:` and `doap:` are declared for you.
- The default graph is every graph together. `GRAPH g:wiki { ... }` reads one source; `GRAPH g:meta { ?g prov:generatedAtTime ?t }` says when each source last changed.
- Leave out anything with `mw:retired true`; the named queries already do.
- When the ontology cannot answer, ask the principal, then add the answer before carrying on, with their words as its evidence, so no session asks it twice. An answer that does not pass the bar below (it is about one piece of work) goes into that work's run record or ticket.

## Add a fact
Write Turtle without prefix lines and add it to the graph of its source, from a file or stdin:

```
midway know add --graph lessons fact.ttl
```

| Graph | Holds |
|---|---|
| `interview` (the default) | business facts the principal or a colleague told you |
| `lessons` | what the business learnt from work |
| `wiki`, `application`, `code`, `people` | the refresh jobs' facts only: each job replaces its whole graph, so a fact added there by hand is lost |
| `principal` | the principal's own way of working, each rule with `mw:appliesTo` the principal; never shared |
| `install` | this install's own record: the principal, the orchestrator, where its repositories are checked out; never shared |

- A new thing gets an id from its kind and label, such as `id:lesson-test-sign-in-expires`, and an `rdfs:label`. Link to existing ids; find them with `midway know find`.
- A repository's `mw:checkout` is its folder relative to the workspace (`midway repo` prints it), such as `team/service`, so a move is one setting, not a fact per repository. `midway repo <repository>` records the checkout it finds or clones in `install`, this machine's own.
- Use the schema's classes and properties. A rule (`mw:Rule` or one of its kinds, such as `mw:Lesson`, `mw:Procedure` or `mw:ApprovalPolicy`) needs a `mw:statement`.
- A rule the principal wants kept in every session is delivered when it applies, never only read once at session start, where it fades in a long session. Give it one of these, in this order of preference, beside `mw:appliesAt "always"`:
  - `mw:enforcedBy "<gate>"` when one of Midway's gates already refuses what breaks it (`folder-guard`, `window-guard`, `contract-gate`, `verifier-gate`), and only for what that gate refuses: a gate that is switched off delivers nothing;
  - `mw:trigger "tool <tool name pattern>[ when <pattern in its input>]"` (beside a matching call: `"tool Bash when \\bgit\\s+push\\b"`), `"prompt <pattern>"` (beside a matching prompt) or `"failure <tool name pattern>"` (beside a failed or refused call), as many as it needs; patterns are regular expressions, matched without case;
  - `mw:appliesAt "every-prompt"`, a standing rule beside every prompt, kept for the few that bear on every answer (how to address the principal, the language, answer first), since the standing rules share about 2,000 characters.
  Session start then names it in one line, and Midway's rule hook says it in full when it applies. An "always" rule with none of these is still printed in full at session start, and `midway know add` says so. Every other rule is read when work reaches its topic.
- Provenance on every rule: `mw:evidence` (in words, where and when it was observed or said) or `prov:wasDerivedFrom` (a link to the page or record it came from, never text). `know add` dates a new rule with `dcterms:created`.
- A rule of the principal's that lets sessions do something Claude Code asks about or auto mode refuses (archive a finished session, say) names the permission it needs: `mw:permits "<the permission rule the refusal names>"`, one per entry, in the principal graph and only on the principal's word. `midway permissions` then shows what the settings lack, and the principal adds it with `midway permissions --apply` in a terminal of their own: give them the command and what it adds, and never run `--apply` or edit their settings yourself.
- The shapes check every write and a refusal names the fact that does not fit: fix it and add again. `midway know validate` checks the whole ontology, and names any fact written under another namespace or with a term the schema does not define, since no query reads those: write it again under a new id with `mw:` and `id:`, then `midway know delete` the old entry (the entry, never the term).

```turtle
id:lesson-test-sign-in-expires a mw:Lesson ;
    rdfs:label "Test sign-in expires after 30 minutes" ;
    mw:statement "Sign in again before a journey run on test that lasts longer than 30 minutes." ;
    mw:appliesTo id:environment-test ;
    mw:appliesAt "verify" ;
    mw:evidence "Three journey runs on test failed at minute 31, 20 November 2026." .
```

## The business's repository
The business's knowledge is a git repository of its own. The organisation's first install starts it (`midway org start`, which setup runs) and maintains it on that machine; `midway org publish <repository>` puts it where colleagues can join it, and is the principal's to approve. A colleague's install joins it (`midway org join <repository>`) and reads it only. `midway org status` says where it is and which graphs it holds.
- `midway know add --graph <shared graph>` holds the facts in `held-<graph>`, where you can use them at once, and shares them as a merge request against the repository, raised as the principal. The repository's approvers decide what every install gets. `--hold` keeps them to share later with `midway know share`.
- A lesson or correction for the organisation goes to its shared graph, usually `lessons`: one file per thing, so colleagues' proposals never conflict.
- Never share anything personal: the principal's own preferences and way of working, their orchestrator, their install. Those go in `principal`, which never leaves this machine. A share holding a personal fact or a secret is refused: add the personal fact to `principal`, `midway org drop <thing>`, and share again.
- `midway org sync` brings in what was merged; it also runs at session start, at most hourly. Held facts that are now shared drop away.
- Only a maintainer's install replaces a shared graph, and the refresh jobs for shared graphs run there alone. On a maintainer's install a share goes straight to the main branch, with no merge request.

## Correct or delete
The ontology holds only what is true now. A correction replaces the old entry, and the old one is deleted, never kept retired: git keeps the history, the ontology keeps none.
- Reword: `midway know reword id:<rule> "<new statement>"` (or the statement on stdin) changes the rule in place. It keeps the rule's id, date and links, and saves only if the shapes still pass. A rule in the organisation's shared knowledge changes there too: on the main branch on a maintainer's install, by a merge request on any other.
- Replace: when more than the wording is wrong, add the new rule, then `midway know delete id:<old>`.
- Delete: `midway know delete id:<thing> ...` takes each out of every graph that holds it, with everything said about it and every link to it; shared knowledge goes the same way as a reword. It refuses what this install stands on (the principal, the orchestrator, the organisation), a thing in a merge request still in review (`midway org status` lists them), a refresh job's fact, which is fixed at its source, and a delete that would put back in use what the thing kept retired or was the only tool to reach: it names those, to delete together.
- `midway know run gaps` lists what is missing: repositories with no system, tools with no way to reach them, capabilities with no tool, and kinds of thing not recorded at all. Fill a gap when work needs it, not all at once.
- A wrong fact in a job's graph is fixed at its source (the page, the code, the directory), then by the job's next run (refresh skill).

## The knowledge bar
Add a fact only when all four hold:
1. Durable: still true next month without checking again.
2. Not already written down: the code, the wiki or a tool does not already say it.
3. Changes what is done: it changes what you or an agent does.
4. Not tied to one piece of work: current state, such as a flag's value today or an open review, goes in the report or the ticket.

Tell the principal in one line when you add, reword or delete a fact.
