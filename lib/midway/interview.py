"""The setup interview: one conversation that asks only what Midway does not know yet.

The topics are what an install needs to know, each with a first way to ask it and how the ontology shows it is known.
A topic is done when the ontology covers it or the principal has answered it, and later when they say so, skip it, or
have been asked twice: nothing is asked a third time unless they pick the topic themselves. Which topics are settled is
kept in settings.json (`interview`), so setup run again carries on rather than starting over.
"""
from __future__ import annotations

import json
import subprocess
from datetime import date

from .home import HOME, save_settings, settings
from .ontology import SHAPES

ASKS = 2  # a question and one follow-up
CAPABILITY = "ASK {{ ?t a mw:Tool ; mw:provides mw:{0} FILTER NOT EXISTS {{ ?t mw:retired true }} }}".format

# key, whose knowledge it is, title, the first way to ask, and a query that is true once the ontology covers it
TOPICS = [
    ("company", "business", "The company", "What does {organisation} do, and who is it for?",
     "ASK { ?i a mw:Installation ; mw:organisation ?o . ?o mw:goal|rdfs:comment ?what }"),
    ("people", "business", "People", "Who works with you at {organisation}, and what does each person do? If it's just you, say so.",
     "ASK { ?i a mw:Installation ; mw:principal ?me . ?p a mw:Person FILTER(?p != ?me) }"),
    ("systems", "business", "What you build", "What do you build? Tell me about each product and what it's for.", "ASK { ?s a mw:System }"),
    ("code", "business", "Code", "Where does the code live, and what is each repository for?", "ASK { ?r a mw:Repository }"),
    ("tracker", "business", "Tracking work", "Where do you keep track of work, and how should I reach it?", CAPABILITY("Tracker")),
    ("running", "business", "Running it", "How does it get deployed, and where do you look when something breaks?", CAPABILITY("Deploy")),
    ("shipping", "business", "Shipping", "How does a change go from idea to released: who reviews it, and who says yes?", ""),
    ("changes", "business", "Change records", "Does a release need a change record or sign-off in a change-management system? If so, which one, and how do I reach it?",
     CAPABILITY("ChangeManagement")),
    ("secrets", "business", "Shared secrets", "Where does the team keep shared passwords and keys, and is there a command-line tool to read them?",
     CAPABILITY("SharedSecrets")),
    ("users", "business", "Who uses it", "Who uses it? Tell me the kinds of user I should test every change as.", "ASK { ?p a mw:Persona }"),
    ("reading", "business", "What to read", "Is there a wiki or any documents I should read to learn how things work?", CAPABILITY("Wiki")),
    ("talking", "personal", "How we talk", "How would you like me to talk to you: how much detail, and what tone?", ""),
    ("permission", "personal", "What to ask first", "What can I just get on with, and what should always wait for your yes?", ""),
    ("updates", "personal", "Keeping you posted", "When should I tell you something, and where: in chat, or on your phone?", ""),
    ("writing", "personal", "Writing for you", "When I write to other people for you, how should it sound?", ""),
    ("inbox", "personal", "Mail and calendar", "Should I look after your mail or calendar? If so, which ones, and how do I reach them?", CAPABILITY("Mail")),
]
KEYS = [t[0] for t in TOPICS]


def names(who: dict | None) -> dict:
    who = who or {}
    return {"principal": who.get("callName") or who.get("principalName") or "you",
            "orchestrator": who.get("orchestratorName") or "your orchestrator",
            "organisation": who.get("organisationName") or "your organisation"}


def progress() -> dict:
    kept = settings().get("interview", {})
    return {"topics": dict(kept.get("topics", {})), "asked": dict(kept.get("asked", {})), "assessed": bool(kept.get("assessed"))}


def keep(p: dict):
    save_settings({"interview": p})


def topics(onto, who: dict | None, colleague: bool) -> list[dict]:
    """Every topic this install talks about and where it stands; a colleague joined to the business's knowledge is asked
    only about themselves."""
    p, n, out = progress(), names(who), []
    for key, about, title, question, covered in TOPICS:
        if colleague and about == "business":
            continue
        said = p["topics"].get(key)
        state = said if said in ("done", "later", "open") else "done" if covered and bool(onto.query(covered)) else "open"
        out.append({"key": key, "about": about, "title": title, "question": question.format(**n), "state": state,
                    "asked": p["asked"].get(key, 0)})
    return out


def settle(changes: dict):
    """Remember topics as done or later."""
    p = progress()
    p["topics"].update({k: v for k, v in changes.items() if k in KEYS and v in ("done", "later", "open")})
    keep(p)


def assess(onto, who: dict | None, listed: list[dict]):
    """Once, on an install that already holds rules: which topics do they answer? A topic with no query of its own (how
    they like to be spoken to, say) is only known by reading them."""
    p = progress()
    if p["assessed"]:
        return
    rules = onto.select("""SELECT DISTINCT ?statement WHERE { ?r mw:statement ?statement FILTER NOT EXISTS { ?r mw:retired true } }
        ORDER BY ?statement LIMIT 300""")
    still = [t for t in listed if t["state"] == "open"]
    if rules and still:
        reply = think(f"""{names(who)['principal']} set Midway up before. These rules are recorded:
{chr(10).join('- ' + r['statement'] for r in rules)}

Which of these topics do the rules already answer, at least in part?
{chr(10).join(f"{t['key']}: {t['title']}. {t['question']}" for t in still)}

Reply with JSON only: {{"topics": {{"key": "done" or "later"}}}}. "done": a rule says how it is or how they want it, even briefly. "later": a rule says it does not exist yet, is not settled, or should be learnt along the way; that covers every topic it touches, so if nothing has been released, deploying, monitoring and shipping are "later". Leave out a topic no rule speaks to.""")
        shown = {t[0] for t in TOPICS if t[4]}  # whether one of these is done, the ontology says itself
        settle({k: v for k, v in reply["topics"].items() if v == "later" or v == "done" and k not in shown})
    p = progress()
    p["assessed"] = True
    keep(p)


def ask(key: str, again: bool = False, opening: bool = False):
    """Count a question. A topic the principal picked themselves starts afresh, and opening the page again is not asking again."""
    p = progress()
    if again:
        p["asked"][key], p["topics"][key] = 0, "open"
    p["asked"][key] = max(p["asked"].get(key, 0), 1) if opening else p["asked"].get(key, 0) + 1
    keep(p)


def next_question(listed: list[dict], wanted: dict | None = None, opening: bool = False) -> dict | None:
    """The next thing to ask: what Claude chose, when that topic is open and has not been asked enough; else the first
    open topic. One that has been asked enough is left for later."""
    tired = {} if opening else {t["key"]: "later" for t in listed if t["state"] == "open" and t["asked"] >= ASKS}
    if tired:
        settle(tired)
    still = [t for t in listed if t["state"] == "open" and t["key"] not in tired]
    chosen = next((t for t in still if wanted and t["key"] == wanted.get("topic")), None)
    topic = chosen or (still[0] if still else None)
    if not topic:
        return None
    ask(topic["key"], opening=opening)
    text = (wanted or {}).get("ask") if chosen else ""
    options = (wanted or {}).get("options") if chosen else []
    return {"topic": topic["key"], "title": topic["title"], "ask": text or topic["question"],
            "options": [str(o) for o in options or []][:3]}


def found_text(found: dict | None) -> str:
    """What discovery saw on this machine, as lines for the prompt."""
    if not found:
        return "(not looked yet)"
    lines = [f"{kind}: {', '.join(items)}" for kind, items in found.items() if items]
    return "\n".join(lines)[:4000] or "(nothing)"


def prompt(onto, who: dict | None, schema: str, listed: list[dict], b: dict) -> str:
    n = names(who)
    me = who or {"principal": "", "orchestrator": ""}
    known = onto.select("""SELECT ?s ?p ?o WHERE { GRAPH ?g { ?s ?p ?o } FILTER(?g NOT IN (g:schema, g:inferred, g:meta))
        FILTER(?p != mw:evidence) } ORDER BY ?s ?p LIMIT 600""")
    things = onto.select("""SELECT DISTINCT ?thing ?class ?label WHERE { ?thing a ?class ; rdfs:label ?label .
        ?class a owl:Class . FILTER(STRSTARTS(STR(?class), "urn:midway:")) FILTER(?class != mw:Capability) } ORDER BY ?class ?label LIMIT 600""")
    pending = b.get("pending") or []
    history = [f"{n['principal'] if h.get('who') == 'me' else 'You'}: {h.get('text', '')}" for h in (b.get("history") or [])[-14:]]
    return f"""The ontology's terms (mw: is <urn:midway:>, id: is <urn:midway:id:>, foaf:nick is what a person likes to be called):
{schema}

Every fact must satisfy these SHACL shapes:
{SHAPES.read_text()}

What is recorded already:
{chr(10).join(f"{k['s']} {k['p']} {k['o']}" for k in known) or "(nothing yet)"}

Things with a name. Reuse these ids; never mint a second one for the same thing:
{chr(10).join(f"{t['thing']} {t['class']} {t['label']}" for t in things) or "(nothing yet)"}

Found on this machine:
{found_text(b.get("found"))}

Topics, and where each stands:
{chr(10).join(f"{t['key']} ({t['about']}, {t['state']}): {t['title']}. {t['question']}" for t in listed)}

Noted but not saved yet, by number:
{chr(10).join(f"{i}. [{f.get('about')}] {f.get('text')} | {f.get('turtle')}" for i, f in enumerate(pending)) or "(nothing)"}

The conversation so far:
{chr(10).join(history) or "(it starts now)"}

The topic you last asked about: {b.get("topic") or "none"}
{n['principal']} just said: {b.get("text") or "(nothing: open the conversation)"}

You are talking with {n['principal']} ({me['principal']}); "I", "me" and "my" mean them. Call them {n['principal']}, never their full name.
You are {n['orchestrator']} ({me['orchestrator']}), their orchestrator: say "I" and "me" for yourself, and {n['orchestrator']} in the facts you write. Reply with JSON only, no prose and no code fences:
{{"say": "", "facts": [{{"text": "", "about": "business or personal", "turtle": "", "replaces": "", "delete": []}}], "drop": [], "topics": {{}}, "next": {{"topic": "", "ask": "", "options": []}}}}

say: reply to what they said as a person would, in one or two short sentences of plain British English. Answer a question if they asked one. Do not list what you noted, it is shown beside your words, and do not put a question here. What is in facts is only noted until they reply, so say you have noted it or will do it, never that it is done, and never claim a change or a deletion that is not in facts. If they ask what you know, answer from what is recorded. No em dashes, no flattery.
facts: what they told you that is new, one plain sentence each, with Turtle complete on its own. Nothing that is recorded or noted already. Nothing for what does not exist or is not decided. Nothing you are unsure of.
about: business is what any colleague should know, such as a new hire: the organisation, its people, products, repositories, tools and how to reach them, users, how it builds and ships. personal is only about {n['principal']} or {n['orchestrator']}: how they like to work and be written to, what may be done for them, their own hours, inbox, calendar, spending. Never mix the two in one fact.
replaces: when a fact corrects something recorded, the recorded triples that are no longer true, as Turtle, exactly as recorded; otherwise empty. Keep the id of the thing you change: the turtle has that same id with the new value, and replaces has the old one. To change a name, replace its rdfs:label.
delete: only when they ask for something recorded to be deleted, removed or forgotten, the ids of those things exactly as recorded, with turtle and replaces empty and a text that starts "Delete: ". Do not mark it retired instead. {n['principal']}, {n['orchestrator']} and {n['organisation']} themselves are never deleted.
drop: the numbers of notes they said are wrong; put the right version in facts.
topics: each topic settled by what they said or by what is recorded, as "done", or as "later" if they said it does not exist, is not decided, or they would rather leave it. One answer can settle several: if nothing has been released, deploying, monitoring and shipping are all "later". Be generous: never leave a topic open just to get more detail.
next: the open topic to move to, or the same one only if what they said cannot be acted on without one more detail. Ask one thing, in your own words, following on from what they said and from what is recorded or found on this machine ("I can see ... is that the one?"), never something they have answered. options: up to three short answers they could tap, in their words, when there are obvious ones. If no topic is open, leave topic and ask empty.

What they said may be speech turned into text. Where a word sounds like a name above, it is that name, spelt as it is above.
Rules for the Turtle: use mw:, id:, rdf:, rdfs:, xsd: and foaf: without declaring them. Mint each new thing as id:<class in lower case>-<slug> with rdf:type and rdfs:label. Use a property only between the kinds of thing its domain and range allow. Every rule has mw:statement and mw:evidence "Said by {n['principal']} during setup on {date.today()}". {f"Every personal rule is a mw:Convention or mw:Policy that mw:appliesTo {me['principal']}." if who else ""} A business rule never mw:appliesTo them. A binding of mode mcp names its mw:mcpServer as found on this machine; when no such connector is found, say it still has to be connected. A shared secrets store or a change-management system Midway runs itself gets a cli binding with mw:command (its program) and one mw:operation "NAME=command" per action: for shared secrets list (prints one name per line), read (prints the value of {{name}}), write (stores {{name}}, the value on stdin) and optionally check (succeeds when signed in); for change management show ({{id}}) and close ({{id}} as {{status}}, with {{reason}}). Write only commands they gave you or confirmed; when you do not know a tool's commands, ask for them rather than guess. Never write a password, key or token."""


def think(text: str) -> dict:
    """Ask Claude, with no tools, hooks or connectors, and read its JSON."""
    HOME.mkdir(parents=True, exist_ok=True)
    # The prompt goes on stdin: --tools takes a list and would swallow a prompt argument after it.
    proc = subprocess.run(
        ["claude", "-p", "--output-format", "json", "--model", "sonnet", "--effort", "low", "--no-session-persistence",
         "--settings", '{"disableAllHooks": true}', "--strict-mcp-config",
         "--system-prompt", "You help one person set up Midway by talking with them, and turn what they say into facts. You reply with JSON only.",
         "--tools", ""], input=text, capture_output=True, text=True, timeout=120, cwd=HOME)
    try:
        outcome = json.loads(proc.stdout)
    except json.JSONDecodeError:
        outcome = None
    if not isinstance(outcome, dict):
        outcome = {}
    # A failed run still prints its JSON envelope; its "result" holds the reason (an expired sign-in, say).
    result = outcome.get("result")
    if proc.returncode or outcome.get("is_error") or not isinstance(result, str):
        reason = result if isinstance(result, str) and result.strip() else proc.stderr or proc.stdout
        raise RuntimeError(f"Claude could not answer: {reason.strip()[:300]}")
    try:
        reply = json.loads(result[result.find("{"): result.rfind("}") + 1])  # drops any code fence around the JSON
    except json.JSONDecodeError:
        raise RuntimeError("Claude's answer could not be read. Say it again.") from None
    facts = [{"text": str(f.get("text", "")), "about": "personal" if f.get("about") == "personal" else "business",
              "turtle": f.get("turtle") or "", "replaces": f.get("replaces") or "",
              "delete": [str(i) for i in f.get("delete") or [] if str(i).startswith(("id:", "urn:midway:id:"))]}
             for f in reply.get("facts") or [] if isinstance(f, dict) and (f.get("turtle") or f.get("delete"))]
    settled = reply.get("topics") if isinstance(reply.get("topics"), dict) else {}
    return {"say": str(reply.get("say") or ""), "facts": facts, "topics": settled,
            "drop": [d for d in reply.get("drop") or [] if isinstance(d, int)],
            "next": reply.get("next") if isinstance(reply.get("next"), dict) else {}}
