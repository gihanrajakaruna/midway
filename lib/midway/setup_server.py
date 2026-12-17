"""The setup page's server: serves setup/ and a small JSON API that turns a new user's answers into facts.

Local only (127.0.0.1). One Ontology is held in memory behind a lock and saved after each confirmed write. Each fact
goes where it belongs: what is personal to the install's own store, what is the business's to its repository.
"""
from __future__ import annotations

import errno
import json
import re
import subprocess
import threading
import urllib.error
import urllib.request
import uuid
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import keyring
import pyoxigraph as ox

from . import interview, org
from .home import HOME, ROOT, save_settings, settings
from .ontology import DATA, NS, TURTLE_PREFIXES, Ontology, expand as full, graph as graph_iri, literal, mint, short

PAGE = ROOT / "setup"
ELEVENLABS = "https://api.elevenlabs.io/v1"
lock = threading.Lock()
onto: Ontology | None = None  # loaded by serve()
running: ThreadingHTTPServer | None = None  # the server, for closing setup from its page


FACTS = "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } FILTER(?g NOT IN (g:schema, g:inferred, g:meta)) FILTER(!isBlank(?s)) }"


# ----- ontology -----

def principal() -> dict | None:
    rows = onto.run("principal")
    if not rows:
        return None
    title = onto.select(f"SELECT ?t WHERE {{ {rows[0]['principal']} mw:jobTitle ?t }} LIMIT 1")
    return {**rows[0], "jobTitle": title[0]["t"] if title else ""}


def known(cls: str, label: str) -> str:
    """The IRI of the known thing of this class with this label, or a new one."""
    rows = list(onto.query(f"SELECT ?x WHERE {{ ?x a mw:{cls} ; rdfs:label ?l . "
                           f"FILTER(LCASE(STR(?l)) = LCASE({literal(label)})) }} LIMIT 1"))
    return rows[0]["x"].value if rows else mint(cls, label)


def problems(report: str) -> list[str]:
    """Each SHACL violation as "thing: message"."""
    found, focus = set(), ""
    for line in map(str.strip, report.splitlines()):
        if line.startswith("Focus Node:"):
            focus = line.split(":", 1)[1].strip().replace(NS["id"], "id:")
        elif line.startswith("Message:"):
            message = line.split(":", 1)[1].strip()
            found.add(f"{focus}: {message}" if focus else message)
    return sorted(found) or [report.strip()[:500]]


def triples(turtle: str) -> list:
    """The triples in some Turtle; a blank node gets a name of its own, so two facts' never meet."""
    return [ox.Triple(q.subject, q.predicate, q.object)
            for q in ox.parse(TURTLE_PREFIXES + turtle, format=ox.RdfFormat.TURTLE, rename_blank_nodes=True)]


def business(name: str = ""):
    """The business's repository, started on this machine when this install reads none yet."""
    global onto
    if not org.joined():
        org.start(name or next((r["organisationName"] for r in onto.run("principal")), ""))
        onto = Ontology()


def protected() -> dict[str, str]:
    """What this install stands on, which is changed but never deleted."""
    who = (onto.run("principal") or [{}])[0]
    out = {who[k].replace("id:", NS["id"]): who[n] for k, n in
           (("principal", "principalName"), ("orchestrator", "orchestratorName"), ("organisation", "organisationName")) if who.get(k)}
    return {**out, **{i: "This install" for i in org.own_things(onto) if i not in out}}


def write(parts: dict[str, list], message: str, replaced: list = (), deleted: set[str] = frozenset(), fresh: bool = False) -> dict:
    """Add facts to each graph and save them if everything still fits the shapes; otherwise go back to the last saved
    state. Facts they replace go, and so does everything about a thing deleted. A business fact is committed to the business's repository by the install that maintains it; on a
    colleague's install it is held until they share it."""
    global onto
    parts = {source: ts for source, ts in parts.items() if ts}
    shared = [source for source in parts if org.business(source)]
    secret = [t for ts in parts.values() for t in ts if org.SECRET.search(t.object.value)]
    if secret:
        return {"ok": False, "problems": ["One of these looks like a secret. Keep it in the keychain, not in a fact."]}
    why = org.being_deleted([t for ts in parts.values() for t in ts])  # the same as `midway know add`
    if why:
        return {"ok": False, "problems": [why]}
    touched = list(org.about(onto, set(deleted))) + [q for t in replaced for q in onto.store.quads_for_pattern(t.subject, t.predicate, t.object, None)]
    if not fresh and org.remote() and any(q.graph_name in onto.shared for q in touched):
        try:  # decided on the main branch as it is now, which the change is made on, as `midway know delete` is
            onto = org.current()
        except SystemExit as e:
            return {"ok": False, "problems": [str(e)]}
    lookalike = onto.unread([t for ts in parts.values() for t in ts])["lookalike"]
    if lookalike:
        return {"ok": False, "problems": ["These use Midway's term names under another namespace, so nothing would read them: "
                                          + "; ".join(lookalike)]}
    kept = protected()
    stays = [kept[i] for i in deleted if i in kept]
    if stays:
        return {"ok": False, "problems": [f"{', '.join(stays)} can be changed, but not deleted: this install stands on it."]}
    refused = org.undeletable(onto, set(deleted))  # the same as `midway know delete`
    if refused:
        return {"ok": False, "problems": refused}
    before = org.kept(onto) if deleted else set()
    theirs = {i for i in deleted if any(q.graph_name in onto.shared for q in org.about(onto, {i}))}  # the organisation hears only of its own
    forgotten = bool(theirs)
    if forgotten and not org.maintainer():
        return {"ok": False, "problems": ["That is your organisation's, so only an install that maintains its knowledge can delete it."]}
    org.remove(onto, set(deleted))
    gone = []  # replaced facts that are in the business's repository
    for t in replaced:
        for q in list(onto.store.quads_for_pattern(t.subject, t.predicate, t.object, None)):
            if q.graph_name in onto.shared and org.maintainer():
                gone.append(t)
            elif q.graph_name in onto.shared or q.graph_name in (onto.SCHEMA_G, onto.INFERRED_G, graph_iri("meta")):
                continue
            onto.store.remove(q)
            if q.graph_name not in onto.shared:
                onto.changed.add(q.graph_name)
    for source, ts in parts.items():
        onto.add(org.turtle(ts).decode(), source)
    onto.reason()
    back = sorted(before - org.kept(onto) - set(deleted))
    if back:
        onto = Ontology()
        return {"ok": False, "problems": [f"Deleting it alone would put {', '.join(short(ox.NamedNode(i)) for i in back)} back in "
                                          "use, since it kept that retired, or was the only tool that reached it. Delete that "
                                          "first."]}
    ok, report = onto.validate()
    if not ok:
        onto = Ontology()
        return {"ok": False, "problems": problems(report), "report": report}
    if forgotten:  # first, as `midway know delete` does, so a failure on the way leaves this install as it was
        try:
            org.forget(theirs, message)
        except SystemExit as e:
            onto = Ontology()
            return {"ok": False, "problems": [str(e)]}
    onto.save(message)
    if (shared or gone or forgotten) and org.maintainer():
        try:
            if gone:
                org.retract(gone, message)
            if shared:
                org.share(shared, message)
        finally:
            onto = Ontology()  # the repository now holds them
    return {"ok": True, "stats": onto.stats(), "deleted": len(deleted), "personal": sum(len(t) for s, t in parts.items() if org.personal(s)),
            "business": sum(len(parts[s]) for s in shared), "held": bool(shared) and not org.maintainer()}


def quads_about(iri: str) -> list:
    """Every recorded quad about a thing or linking to it: what is written down, not what is worked out from it."""
    return org.about(onto, {iri})


# ----- endpoints -----

def org_state() -> dict:
    """Whether this install reads an organisation's shared knowledge, and what it holds."""
    places = {"personal": str(DATA), "business": str(org.ORG)}
    if not org.joined():
        return {"joined": False, "places": places}
    names = onto.select("SELECT DISTINCT ?l WHERE { ?o a mw:Organisation ; rdfs:label ?l } LIMIT 2")
    return {"joined": True, "places": places, "remote": org.remote(), "graphs": sorted(org.files()), "maintainer": org.maintainer(),
            "organisation": names[0]["l"] if len(names) == 1 else ""}


def state():
    with lock:
        return {
            "home": str(HOME),
            "org": org_state(),
            "settings": settings(),
            "madeBy": json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text()).get("author", {}).get("name", ""),
            "topics": listed(),
            "facts": {scope: next(iter(Ontology(scope).select(FACTS)))["n"] for scope in ("personal", "business")},
            "voiceKey": bool(keyring.get_password("midway", "elevenlabs")),
            "principal": principal(),
            "personas": onto.select("""SELECT ?id ?label (COUNT(?a) AS ?accounts) WHERE { ?id a mw:Persona ; rdfs:label ?label
                OPTIONAL { ?id mw:hasAccount ?a } } GROUP BY ?id ?label ORDER BY ?label"""),
            "environments": onto.run("environments"),
            "stats": onto.stats(),
        }


def join(b):
    """Read the organisation's shared knowledge from its repository, before setup asks anything else."""
    global onto
    url = (b.get("repository") or "").strip()
    if not re.fullmatch(r"(https://|git@|ssh://)[\w.@:/~+-]+", url):
        raise ValueError("Give the repository's clone address, such as https://gitlab.com/group/midway-knowledge.git.")
    with lock:
        note = org.join(url)
        onto = Ontology()
        return {"ok": True, "note": note, "org": org_state()}


def organisation(name: str, before: str) -> tuple[str, bool]:
    """The IRI of the organisation with this name, and whether that is a new name for the one this install is for. The
    install that keeps the business's knowledge renames its organisation, whose id says nothing of its name, so the name
    is in one place; on a colleague's install a name no one has recorded is another organisation."""
    iri = known("Organisation", name)
    if onto.select(f"SELECT ?o WHERE {{ VALUES ?o {{ <{iri}> }} ?o a mw:Organisation }}") or not org.maintainer():
        return iri, False
    return (before, True) if before else (mint("organisation", "this"), False)


def install(b):
    global onto
    name, call, bot, title, pronouns, org_name = (
        b.get(k, "").strip() for k in ("principal", "call_name", "orchestrator", "job_title", "pronouns", "organisation"))
    if not (name and bot):
        raise ValueError("Your name and your orchestrator's name are both needed.")
    with lock:
        if org_name:
            business(org_name)
        person, orch = known("Person", name), known("Orchestrator", bot)
        before = onto.run("principal")
        before = before[0]["organisation"].replace("id:", NS["id"]) if before else ""
        firm, renamed = organisation(org_name, before) if org_name else (None, False)
        found = list(onto.query("SELECT ?i WHERE { ?i a mw:Installation } LIMIT 1"))
        inst = found[0]["i"].value if found else mint("installation", "this")
        # Replace the installation and any value being restated, rather than piling up a second copy.
        drop = [f"?s = <{inst}>"] + ([f"?s = <{orch}> && ?p = mw:pronouns"] if pronouns else []) \
            + ([f"?s = <{person}> && ?p = mw:jobTitle"] if title else []) \
            + ([f"?s = <{person}> && ?p = foaf:nick"] if call else []) \
            + ([f"?s = <{person}> && ?p = mw:worksFor && ?o = <{before}>"] if before and firm else [])
        # Who this install is for is personal, so it is only ever in the install's own graph.
        onto.update("DELETE { GRAPH g:install { ?s ?p ?o } } WHERE { GRAPH g:install { ?s ?p ?o } "
                    f"FILTER({' || '.join(f'({d})' for d in drop)}) }}", {"install"})
        turtle = "\n".join([
            f"<{person}> a mw:Person ; rdfs:label {literal(name)}"
            + (f" ; foaf:nick {literal(call)}" if call else "")
            + (f" ; mw:jobTitle {literal(title)}" if title else "") + (f" ; mw:worksFor <{firm}>" if firm else "") + " .",
            f"<{orch}> a mw:Orchestrator ; rdfs:label {literal(bot)} ; mw:represents <{person}>"
            + (f" ; mw:pronouns {literal(pronouns)}" if pronouns else "") + " .",
            f"<{inst}> a mw:Installation ; mw:principal <{person}> ; mw:orchestrator <{orch}>"
            + (f" ; mw:organisation <{firm}>" if firm else "") + " .",
        ])
        new = firm and not onto.select(f"SELECT ?o WHERE {{ VALUES ?o {{ <{firm}> }} ?o a mw:Organisation }}")
        result = write({"install": triples(turtle), "interview": triples(
            f"<{firm}> a mw:Organisation ; rdfs:label {literal(org_name)} .") if new else []}, f"Setup: {name} with {bot}")
        if result["ok"] and renamed:
            org.rename(firm, org_name)
            onto = Ontology()
            result["stats"] = onto.stats()
        return result


def secret(b):
    name = b.get("name", "")
    if not re.fullmatch(r"[\w.-]+(/[\w.-]+)*", name) or not b.get("value"):
        raise ValueError("A secret needs a simple name and a value.")
    keyring.set_password("midway", name, b["value"])
    return {"ok": True}


def discover():
    from .tools import discover as look
    return look()


def schema_summary() -> str:
    terms = onto.select("""SELECT ?term ?kind ?label ?comment ?domain ?range WHERE { GRAPH g:schema {
        ?term a ?kind ; rdfs:label ?label . FILTER(?kind IN (owl:Class, owl:ObjectProperty, owl:DatatypeProperty, mw:Capability))
        OPTIONAL { ?term rdfs:comment ?comment } OPTIONAL { ?term rdfs:domain ?domain } OPTIONAL { ?term rdfs:range ?range } } }
        ORDER BY ?kind ?term""")
    kinds = {"owl:Class": "class", "owl:ObjectProperty": "link", "owl:DatatypeProperty": "value", "mw:Capability": "capability"}
    return "\n".join(
        f"{t['term']} ({kinds[t['kind']]}) {t['label']}"
        + (f", {t['domain'] or 'anything'} -> {t['range'] or 'anything'}" if t["kind"].endswith("Property") else "")
        + (f": {t['comment']}" if t["comment"] else "") for t in terms)


def listed() -> list[dict]:
    """The interview's topics and where each stands."""
    return interview.topics(onto, (onto.run("principal") or [None])[0], org.joined() and not org.maintainer())


def converse(b):
    """One turn of the setup conversation. What was noted last turn is saved when they carry on, unless what they said
    corrects it; what this turn notes waits for the next."""
    action = b.get("action", "say")
    with lock:
        who, schema, now = (onto.run("principal") or [None])[0], schema_summary(), listed()
        if not who:
            raise ValueError("Tell Midway who you are first.")
        name = interview.names(who)
    pending, problem, saved = list(b.get("pending") or []), [], None
    say, noted, wanted = "", [], None
    if action in ("skip", "topic"):
        if action == "skip":
            interview.settle({b.get("topic"): "later"})
        elif b.get("topic") in interview.KEYS:  # they picked it, so it is open again however often it was asked
            chosen = next(t for t in now if t["key"] == b["topic"])
            interview.ask(b["topic"], again=True)
            return {"say": "", "facts": pending, "topics": now_listed(), "problems": [],
                    "next": {"topic": chosen["key"], "title": chosen["title"], "ask": chosen["question"], "options": []}}
    elif action == "open":
        interview.assess(onto, who, now)
        now = now_listed()
        done = [t["title"].lower() for t in now if t["state"] == "done"]
        say = f"Hello {name['principal']}, I'm {name['orchestrator']}." + (f" I already know about {', '.join(done)}." if done else
                                                                           " Tell me about your work in any order, and I'll note it.")
    elif action == "say":
        reply = interview.think(interview.prompt(onto, who, schema, now, {**b, "pending": pending}))
        say, noted, wanted = reply["say"], reply["facts"], reply["next"]
        pending = [f for i, f in enumerate(pending) if i not in reply["drop"]]
        interview.settle({k: v for k, v in reply["topics"].items() if v in ("done", "later")})
        with lock:
            own = org.own_things(onto)
        for f in noted:  # what will be kept as personal is shown as personal
            try:
                parts = org.divide(triples(f["turtle"]), own)
                if f["turtle"] and not parts["business"]:
                    f["about"] = "personal"
            except SyntaxError:
                pass  # saving it says so
            if f["delete"]:
                with lock:
                    homes = {q.graph_name.value[len(NS["g"]):] for i in f["delete"] for q in quads_about(full(i)) if q.subject.value == full(i)}
                f["about"] = "personal" if homes and all(org.personal(h) for h in homes) else "business"
        if not noted and len(pending) == len(b.get("pending") or []) and CHANGE.search(b.get("text") or ""):
            say += " Nothing is noted from that, so nothing will change. Tell me which entry, or use the Knowledge page."
    if pending and action != "open":
        saved = facts({"facts": pending, "step": "the conversation"})
        if saved["ok"]:
            pending = []
        else:
            problem = saved["problems"]
    following = None if action == "finish" else interview.next_question(now_listed(), wanted, opening=action == "open")
    return {"say": say, "facts": pending + noted, "topics": now_listed(), "problems": problem, "next": following,
            "saved": {k: saved[k] for k in ("personal", "business", "held", "deleted")} if saved and saved["ok"] else None}


# words that ask for something recorded to be different, so that a reply that notes nothing says so
CHANGE = re.compile(r"\b(delete|remove|forget|get rid of|take out|change|correct|rename|replace|update)\b", re.I)


def now_listed() -> list[dict]:
    with lock:
        return listed()


def facts(b):
    """Save confirmed facts. A step that is all personal names its graph; elsewhere each fact says what it is about, and
    whatever names this install's principal or orchestrator is personal whatever it says."""
    source = b.get("source")
    if source and not org.personal(source):
        raise ValueError("Only a personal graph can be named here.")
    parts: dict[str, list] = {"principal": [], "install": [], "interview": []}
    replaced: list = []
    deleted: set[str] = set()
    with lock:
        business()
        own, who = org.own_things(onto), onto.run("principal")
        me = ox.NamedNode(who[0]["principal"].replace("id:", NS["id"])) if who else None
        for f in b["facts"]:
            try:
                ts = triples(f.get("turtle") or "")
                old = triples(f.get("replaces") or "")
            except SyntaxError as e:
                return {"ok": False, "problems": [f"The Turtle did not parse: {e}"]}
            replaced += old
            deleted |= {i.replace("id:", NS["id"]) if i.startswith("id:") else i for i in f.get("delete") or []}
            # a rule said another way under a new id takes the old one's place: without its statement nothing is left of it
            said = ox.NamedNode(NS["mw"] + "statement")
            deleted |= {t.subject.value for t in old if t.predicate == said} - {t.subject.value for t in ts if t.predicate == said}
            if not source and f.get("about") != "personal":
                split = org.divide(ts, own)
                for name in ("principal", "install"):
                    parts[name] += split[name]
                parts["interview"] += split["business"]
                continue
            rules = {t.subject for t in ts if t.subject.value not in own and t.predicate.value == NS["mw"] + "statement"}
            for t in ts:  # a rule with the principal's rules, anything else with the install's own record
                parts["principal" if source == "principal" or t.subject in rules else "install"].append(t)
            # a personal rule is found through whom it applies to
            applies = ox.NamedNode(NS["mw"] + "appliesTo")
            parts["principal"] += [ox.Triple(s, applies, me) for s in rules if me and ox.Triple(s, applies, me) not in ts]
        count = len(b["facts"])
        return write(parts, f"Setup: {count} fact{'s' * (count != 1)} from {b.get('step', 'setup')}", replaced, deleted)


def knowledge():
    """Every entry, to read: what is recorded about each thing, whose it is and whether it can be changed here."""
    with lock:
        labels = {r["x"]: r["l"] for r in onto.select("SELECT ?x ?l WHERE { ?x rdfs:label ?l }")}
        rows = onto.query("""SELECT ?s ?p ?o ?g WHERE { GRAPH ?g { ?s ?p ?o } FILTER(?g NOT IN (g:schema, g:inferred, g:meta))
            FILTER(!isBlank(?s)) } ORDER BY ?s ?p ?o""")
        keep, found = protected(), {}
        kind_of = ox.NamedNode(NS["rdf"] + "type")
        for r in rows:
            g = r["g"].value[len(NS["g"]):]
            if org.personal(g):
                scope = "personal"
            else:
                scope = "business"
            e = found.setdefault(short(r["s"]), {"id": short(r["s"]), "kind": "", "scope": scope, "facts": [], "graphs": set(),
                                                 "canEdit": True, "canDelete": r["s"].value not in keep})
            if r["g"] in onto.shared and not org.maintainer():
                e["canEdit"] = e["canDelete"] = False
            e["graphs"].add(g)
            if r["p"] == kind_of:
                e["kind"], e["scope"] = labels.get(short(r["o"]), short(r["o"])), scope
                continue
            value, text = short(r["o"]), isinstance(r["o"], ox.Literal)
            name = short(r["p"])
            e["facts"].append({"p": name, "label": NAMED.get(name) or labels.get(name, name.split(":")[-1]), "value": value,
                               "text": text, "shown": value if text else labels.get(value, "details" if isinstance(r["o"], ox.BlankNode) else value)})
        out = []
        for e in found.values():
            first = {x["p"]: x["value"] for x in reversed(e["facts"])}
            e["title"] = first.get("rdfs:label") or first.get("mw:statement") or e["id"].split(":")[-1]
            e["statement"] = first.get("mw:statement", "")
            e["graphs"] = sorted(e["graphs"])
            out.append(e)
        return {"entries": sorted(out, key=lambda e: (e["kind"], e["title"].lower()))}


NAMED = {"rdfs:label": "name", "foaf:nick": "called", "rdfs:comment": "about"}


def edit(b):
    """Change one value of one entry, where it is recorded."""
    value = (b.get("to") or "").strip()
    if not value:
        raise ValueError("Give it a value, or delete the entry.")
    with lock:
        business()
        s, p = ox.NamedNode(full(b["id"])), ox.NamedNode(full(b["property"]))
        quads = [q for q in quads_about(s.value) if q.subject == s and q.predicate == p and isinstance(q.object, ox.Literal)
                 and q.object.value == b.get("from")]
        if not quads:
            raise ValueError("That has changed since the page was read. Look again and try once more.")
        if quads[0].graph_name in onto.shared and not org.maintainer():
            raise ValueError("That is your organisation's, so only an install that maintains its knowledge can change it.")
        old = quads[0].object
        new = ox.Literal(value, language=old.language) if old.language else ox.Literal(value, datatype=old.datatype)
        g = quads[0].graph_name.value[len(NS["g"]):]
        g = g[len(org.HELD):] if g.startswith(org.HELD) else g
        return write({g: [ox.Triple(s, p, new)]}, f"Change {b['id']}", [ox.Triple(s, p, old)])


def delete(b):
    """Delete one entry and every link to it; what went is returned, so it can be put back. One the organisation holds is
    decided on its main branch as it is now, which the change is made on."""
    global onto
    with lock:
        business()
        iri, went = full(b["id"]), {}
        if org.remote() and any(q.graph_name in onto.shared for q in quads_about(iri)):
            try:
                onto = org.current()
            except SystemExit as e:
                return {"ok": False, "problems": [str(e)]}
        for q in quads_about(iri):
            g = q.graph_name.value[len(NS["g"]):]
            went.setdefault(g[len(org.HELD):] if g.startswith(org.HELD) else g, set()).add(ox.Triple(q.subject, q.predicate, q.object))
        if not went:
            raise ValueError("That entry is already gone.")
        for g in {q.graph_name for q in quads_about(iri)}:  # its nameless parts go with it
            had = [ox.Triple(q.subject, q.predicate, q.object) for q in onto.store.quads_for_pattern(None, None, None, g)]
            left = set(org.without(had, {iri}))
            name = g.value[len(NS["g"]):]
            went[name[len(org.HELD):] if name.startswith(org.HELD) else name] |= {t for t in had if t not in left}
        result = write({}, f"Delete {b['id']}", (), {iri}, fresh=True)
        return {**result, "undo": {g: org.turtle(ts).decode() for g, ts in went.items()}} if result["ok"] else result


def restore(b):
    """Put back what a delete on this page took away."""
    with lock:
        return write({g: triples(t) for g, t in (b.get("undo") or {}).items()}, "Put back a deleted entry")


def elevenlabs(path: str, data: bytes, content_type: str) -> bytes:
    key = keyring.get_password("midway", "elevenlabs")
    if not key:
        raise LookupError("No ElevenLabs key yet. Add it on the Voice step.")
    request = urllib.request.Request(f"{ELEVENLABS}/{path}", data=data, headers={"xi-api-key": key, "Content-Type": content_type})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ElevenLabs answered {e.code}: {e.read()[:200].decode(errors='replace')}") from None


def stt(audio: bytes, content_type: str):
    boundary, model = uuid.uuid4().hex, settings()["voice"]["stt_model"]
    ext = content_type.split("/")[-1].split(";")[0] or "webm"
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="model_id"\r\n\r\n{model}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="answer.{ext}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n").encode() + audio + f"\r\n--{boundary}--\r\n".encode()
    return {"text": json.loads(elevenlabs("speech-to-text", body, f"multipart/form-data; boundary={boundary}"))["text"]}


def tts(b) -> bytes:
    voice = settings()["voice"]
    body = json.dumps({"text": b["text"], "model_id": voice["tts_model"]}).encode()
    return elevenlabs(f"text-to-speech/{quote(voice['voice_id'], safe='')}?output_format=mp3_44100_128", body, "application/json")


def finish(b):
    """The end of setup: check every fact, put the refresh jobs where they were asked to run, name the routines only the
    desktop app's home session can make, and record that it is done."""
    from . import jobs, routines
    run = b.get("run") if b.get("run") in ("local", "cloud", "off") else "off"
    with lock:
        ok, report = onto.validate()
    if not ok:
        return {"ok": False, "problems": problems(report), "report": report}
    save_settings({"jobs": {"run": run, "chosen": b.get("run") in ("local", "cloud", "off")}})
    lines = []
    if run == "local":
        lines = jobs.install()
    else:
        jobs.uninstall()
    unchecked = ""
    try:
        with lock:
            desk = [r["id"] for r in routines.problems(onto) if r["kind"] == "desktop"]
    except Exception as e:  # noqa: BLE001 - setup is recorded whatever the scheduler says; session start checks again
        desk, unchecked = [], (f"the scheduler did not answer in {e.timeout:g} seconds ({e.cmd[0]})"
                               if isinstance(e, subprocess.TimeoutExpired) else str(e)[:120])
    done = {"completed": org.now(), "jobs": lines, "routines": desk, "desktop": routines.desktop(), "routinesUnchecked": unchecked}
    save_settings({"setup": done})
    return {"ok": True, **done}


def close(_):
    """Stop the setup server once its answer has gone out."""
    threading.Timer(0.3, running.shutdown).start()
    return {"ok": True}


def graph():
    with lock:
        return onto.graph()


GET = {"/api/state": state, "/api/discover": discover, "/api/graph": graph, "/api/knowledge": knowledge}
POST = {"/api/join": join, "/api/install": install, "/api/secret": secret, "/api/converse": converse, "/api/facts": facts, "/api/edit": edit, "/api/delete": delete, "/api/restore": restore,
        "/api/finish": finish, "/api/close": close,
        "/api/settings": lambda b: save_settings({k: b[k] for k in ("voice", "jobs") if isinstance(b.get(k), dict)}),
        "/api/tts": tts}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PAGE), **kwargs)

    def log_message(self, *_):  # quiet: the terminal is not a request log
        pass

    def end_headers(self):  # a browser must not run an older page against a newer server
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send(self, body: bytes, content_type: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self) -> bool:
        """Only this page may call the API: refuse other origins and rebound host names."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin.split("//", 1)[-1] in hosts)

    def answer(self, work):
        if not self.local():
            return self.send(b'{"error": "Only the setup page may call this."}', "application/json", 403)
        try:
            result = work()
            if isinstance(result, bytes):
                return self.send(result, "audio/mpeg")
            self.send(json.dumps(result).encode(), "application/json")
        except (Exception, SystemExit) as e:  # reported to the page; no message here carries a secret's value
            self.send(json.dumps({"error": str(e) or type(e).__name__}).encode(), "application/json", 500)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in GET:
            return self.answer(GET[path])
        super().do_GET()

    def do_POST(self):
        path, body = self.path.split("?")[0], self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if path == "/api/stt":
            return self.answer(lambda: stt(body, self.headers.get("Content-Type", "audio/webm")))
        if path not in POST:
            return self.send(b'{"error": "No such endpoint."}', "application/json", 404)
        self.answer(lambda: POST[path](json.loads(body or b"{}")))


PORTS = 20  # how many ports to try from the one in settings


def address(port: int) -> str:
    """Where setup is, naming the page's version so that a browser never shows a copy it kept of an older one."""
    version = max(int(p.stat().st_mtime) for p in PAGE.iterdir())
    return f"http://127.0.0.1:{port}/?v={version}"


def open_here(port: int) -> bool:
    """Whether this install's setup is already open on a port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=10) as response:
            return json.loads(response.read()).get("home") == str(HOME)
    except (OSError, ValueError, AttributeError):  # nothing answering, or something that is not setup
        return False


def serve(open_browser: bool = True):
    """Open setup, or the one already open; a port something else has is passed over for the next."""
    global onto, running
    first, server = settings()["setup_port"], None
    for port in range(first, first + PORTS):
        try:
            server = running = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
            if open_here(port):
                url = address(port)
                print(f"Midway setup is already open at {url}")
                if open_browser:
                    webbrowser.open(url)
                return
    if not server:
        raise SystemExit(f"Ports {first} to {first + PORTS - 1} are all in use. Set another as setup_port in {HOME / 'settings.json'}.")
    onto = Ontology()
    url = address(port)
    print(f"Midway setup is open at {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
        print("Setup closed.")
    except KeyboardInterrupt:
        print("\nSetup stopped.")
    finally:
        server.server_close()
