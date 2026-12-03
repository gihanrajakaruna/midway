---
name: ticket
description: Write one complete ticket in the tracker the ontology names, in the project that owns the work, after checking nothing already covers it; use when asked to raise, log or write up a ticket. No code.
---

# Ticket

## 1. Gather
- Take what is already known from the request and the conversation: the behaviour in the reporter's words, error text verbatim, the screen or endpoint, who is affected, links.
- The tracker and how to reach it: `midway tool tracker`.
- The project that owns the work, in this order: the one the principal names; the project of the parent epic or a linked ticket; the project the ontology ties to the affected system (`midway know show <system>`, its `mw:inProject` and external identifiers). Two fit or none: ask.
- Read that project's issue types, required fields, components and priorities from the tracker before drafting; never assume them. Any rules for tickets: `midway know run rules-for text=ticket`.

## 2. Check for duplicates
Search the tracker first: the exact error text, the domain nouns and the screen, open and recently closed. Then the open review requests and branches of the repository the work would change (`midway tool code host`): work can be under way with no ticket. Show what you found. A duplicate is the principal's call: confirmed, name the ticket that covers it and create nothing.

## 3. Evidence, not diagnosis
- Where the behaviour lives: one `midway:explorer` pass, cited `repo/path:line`, written as an observation, never as a root cause.
- What it looks like: a screenshot from `midway:browser-verifier` on a non-production environment, showing the surface as it normally looks. Never trigger a fault for it, and keep personal data out of it.

## 4. Clarify until it is complete
First settle what the request, the tracker, the code and the ontology already answer. Ask only the rest, a few questions a round, offering likely answers, until:
- the summary names the surface and the behaviour (`<surface>: <what is wrong or wanted>`);
- the intent is plain in a sentence or two: current behaviour is concrete, expected behaviour is an outcome, and it says what must stay as it is;
- the trigger, who is affected and how widely are known;
- the value is stated: who is better off when it is done, and what it costs them today;
- every acceptance criterion can be checked by someone else, and says where it will show: in a test, on a non-production environment or in production;
- type, component and priority come from the project's own lists.

Ask about the requirement, never the fix. "Unknown" settles a question and its section is left out. "Just create it" ends the questions with what is confirmed. An answer that holds beyond this ticket goes into the ontology (step 6), so it is not asked again; the rest goes into the ticket.

## 5. Show, create, read back
- Show the whole draft. Create nothing before the principal's yes, unless a live rule lets you raise tickets in that project or your brief asks for the ticket in the principal's words.
- Create it through the tracker capability, then read every field back: a partial create can still report success. Repair a missing field once; if it still will not stay, tell the principal which field.
- Attach the screenshot and confirm it is listed on the ticket.
- Report the key and the full link, and that the deliver skill can take it from there.

## 6. Learn
If the questions turned up a durable fact the ontology lacked, such as who owns an area or which project a kind of work goes to, add it (the knowledge skill) and name the merge request it raised.
