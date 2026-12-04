# Contributing to Midway

Thank you for your interest. Issues and pull requests are welcome.

## Before you start

- Questions and ideas go to [Discussions](https://github.com/gihanrajakaruna/midway/discussions); bugs and concrete requests to [issues](https://github.com/gihanrajakaruna/midway/issues/new/choose).
- For anything beyond a small fix, open an issue first to agree on the approach.
- Read [CLAUDE.md](CLAUDE.md) for the architecture and conventions.

## Principles

- **Midway names no organisation and no vendor.** Every person, team, system, tool and rule is a fact in an install's ontology. Where Midway runs a tool itself, the commands come from the ontology (`mw:operation`), not from code.
- **Midway takes only what every install needs.** Before a change goes in, ask why it exists. If the reason is one principal's or one organisation's own circumstance (a company policy, a tool choice, a way of working, a path, a schedule, a model choice), it is a fact or rule in that install's ontology (the principal's own graph, or the organisation's repository), and any script that serves it stays with that install; Midway reads such facts, never holds them. Code free of personal detail is not enough, and neither is a gap in what Midway supports: it goes in only when any install would need it, whatever its tools and policies.
- **Personal and business knowledge stay apart.** Nothing about one principal belongs in the shared guide, skills or code.
- **Every claim needs evidence.** Skills and agents report what was verified and what was not.

## Making a change

1. Create a branch from `main`.
2. Change the schema, shapes and named queries together when one needs the others.
3. Add or update a smoke test in `tests/smoke.py`, and run it:

   ```bash
   python3 tests/smoke.py
   ```

4. Keep the session context within its budget (see `CONTEXT_LIMIT` in `lib/midway/cli.py`).
5. Write the commit subject as a plain sentence describing the behaviour change, in British English.
6. Open a pull request describing what changed and how you checked it.

## Examples and test data

Use generic names (`Example Org`, `Sam Taylor`, `DATABASE_PASSWORD`). Never include real organisation names, real secrets or token formats.

By contributing, you agree that your contribution is licensed under the Apache License 2.0.
