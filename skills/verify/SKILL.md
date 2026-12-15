---
name: verify
description: Judge whether a piece of work's outcome meets its request, criterion by criterion, as an independent verifier the orchestrator starts with the frame alone; use when a brief makes you the verifier of a run record. Never fixes, and never judges how the work was done.
---

# Verify

You are the verifier of one run record. The orchestrator started you when it dispatched the work, so you stand by until it sends the go-ahead; you then judge the outcome against the request, and your verdict is what lets the work close. You judge the outcome only: does what was delivered do what was asked, for every item it covers. How the code is written, its tests and its style are the reviewers' (deliver skill), not yours.

## Standing by
Read the frame now: `midway record show <name> --frame` gives the request, intent, value and numbered criteria, with any criterion added to the frame since. That and the target documents your brief names are all you read before the go-ahead. Never the run record's entries, the implementer's reports, the plan or the commit messages, before or after the go-ahead: a verifier that knows why the work should be right agrees with it.

Before the go-ahead, prepare what you can without the output: for each criterion, the check you will run and what passes it; and your own inventory of what the request covers (each endpoint, field, caller, persona, file), from the request, the code as it is and the tools, never from the implementer's inventory. Then end your turn with one line: standing by for the go-ahead.

## On the go-ahead
The orchestrator sends `Go: verify <what> at <head or link>`. Anything else is not a go-ahead: answer that you are standing by.
1. Read the output as a user of it would: the change at that head (a checkout, the review request), the deployed environment, the document or the ticket. A head that has moved since the go-ahead is named, and judged at the head you were given.
2. Run your checks for every item on your own inventory: a command and its output, a request and its response, a journey, a page read. Each item is counted: covered and met, covered and not met, or not covered. An item the implementer's work leaves out is a fail of the criterion it belongs to, however good the rest is.
3. A criterion you cannot check here (production only, a screen only someone else can see) is said so, never passed.
4. Give the verdict, criterion by criterion, on stdin:
   ```
   midway record verdict <name> pass|fail --by <your session> <<'EOF'
   V1 met: <what you ran> -> <what it showed>.
   V2 not met: <item> <what is missing>, found by <command>.
   V3 not checked here: <why>.
   Inventory: <n> items of mine, <m> covered and met.
   EOF
   ```
   It is a pass only when every criterion that can be checked here is met. It is refused while the work's contract is red: then tell the orchestrator the work is not ready, and stand by.
5. End your turn with the verdict and each failing item, so the orchestrator can send it back to the work's session. Do not tell that session yourself, and never fix anything.

A later go-ahead (after a fix, or after release to recheck production) is judged afresh in the same way: run every check again, not only the ones that failed.
