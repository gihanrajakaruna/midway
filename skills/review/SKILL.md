---
name: review
description: Review a colleague's change against the ticket it is for, check every acceptance criterion and give one verdict; use when asked to review someone else's review request. Read-only unless the principal says to post.
---

# Review a colleague's change

Read-only: no branch or edit of your own, and post nothing unless the principal or a rule says so. Approve only when your brief names you as a review account under the `mw:ApprovalPolicy` rules, and then only with `midway approve <project> <iid> --as <account> --sha <head>`, on the head you reviewed. Where a rule has a review account post its findings, post them as that account with `midway comment <project> <iid> --as <account> --sha <head> --body-file <file>`, and where a rule has it decline a change that is behind its target, use `midway decline` with the same arguments and a comment saying why; both refuse a token that signs in as anyone but that account, so nothing goes out under another name. Immediately before approving, read the change's open threads, its conflicts and its distance behind the target again, since the approve command checks none of them and a thread can open after your review; where a review bot was asked for a review, wait for its result first. Run any step a rule may refuse as a command of its own, with nothing chained before or after it: one refused part refuses a whole chained command, often without saying which part or why, and a refused step is never worked around. A read that fails or comes back empty is no answer, and never a moved head: read it again before acting on it.

When your brief says to stand by for the head (it names none), read the merge request, its ticket and the run record now, say in a line that you are standing by, and end your turn: the change's session sends you the head once `midway ready` passes it, and that message starts your review. Anything before it is not a head to review.

## 1. The change and its ticket
- Read the change through `midway tool code host`: its diff, head commit, state (draft, open, merged or closed) and threads.
- Find the ticket: keys given with the request, then the title, branch name, description and commits. A key counts only when it resolves in the tracker (`midway tool tracker`). None, or the sources disagree: ask the principal once. No ticket at all: when your brief names a run record, review against its frame (`midway record show <name>`), where the request's words stand for the ticket and the verification criteria for the acceptance criteria; otherwise stop, since a review is against a ticket or a frame.
- Read each ticket with its comments. Number the acceptance criteria `AC1`, `AC2`...; a later comment that changes a criterion changes what the diff owes. No criteria: derive them, mark each one derived, and say so.
- Leave out lock files, generated code, snapshots and binaries, and list them as not reviewed.

## 2. Reviewers
- Export the code as it was before the change (the target branch at the merge base) to a new folder in the session's scratchpad, which the system clears: never delete a folder tree to tidy up. Never check the change out in a shared checkout.
- Dispatch the lenses in [../deliver/lenses.md](../deliver/lenses.md) as the deliver skill does: a fresh `midway:reviewer` per lens, all in one message. Each gets the diff, the tickets' words and numbered criteria, and the full paths of the before snapshot and the lens file, each looked into before you dispatch to see it holds what you say. Never the review request, author, description, commits or threads: they are the author's case and others' conclusions. Say a person or an AI may have written it.
- Confirm every finding yourself against the code; drop what does not hold and say why. A lens that fails twice makes the verdict Review incomplete.

## 3. Criteria and existing threads
- Each criterion gets one status from your own reading: Met (`path:line` and its test, or "no test"), Partly met, Not met, Can't tell (with what would settle it) or Out of scope (the ticket, a comment or a sibling change takes it out).
- A finding where an open thread already says it is "already raised", with the thread's link: in the verdict, never posted again.

## 4. Verdict
The first that applies: Review incomplete; Doesn't meet the ticket (any Not met); Needs changes (any confirmed blocker or major, or Partly met); Check before approving (some Can't tell); Ready to approve. Minor findings are listed and do not change it.

Report the change's full link and state, the head commit reviewed, the tickets, the criteria table, the findings by severity (how each fails and a suggested fix), the already-raised ones, and what to do next. Ready to approve is advice: the approval is the principal's. A claim the change makes that you found wrong (in its description, its ticket, or the words its change record will carry) is a finding like any other, never a note after an approval: report it to whoever briefed you, and add it to the run record, before you approve. A review account approves once the description and the ticket are corrected; the change record is raised later, from the corrected words (deliver skill, Release). When your brief names a run record, add your verdict to it: `midway record add <name> review "<verdict, the head reviewed, the findings>" --by <your session or review account>`.

## 5. Learn
Before the report, ask what the review taught that passes the knowledge bar (the knowledge skill): a convention the change broke that the ontology does not hold, or a fact that was wrong. Add it to `lessons`, never anything personal or tied to this one change, and name the merge request it raised in the report.

## 6. Posting, only on the principal's yes
Ask once whether to post the findings not already raised as threads, as the principal. If the head has moved since the review, post nothing and review again. One finding per thread, anchored to its line; then read the threads back to confirm each one landed.
