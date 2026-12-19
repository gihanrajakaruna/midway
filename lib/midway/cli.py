"""midway: the command line for an install. `midway -h` lists the commands."""
from __future__ import annotations

import argparse
import getpass
import json
import sys

from .home import HOME, ROOT


def table(rows: list[dict]):
    if not rows:
        print("(nothing)")
        return
    cols = list(rows[0])
    if any(len(str(v)) > 60 for r in rows for v in r.values()):  # long text reads in full, one record at a time
        print("\n\n".join("\n".join(f"{c}: {r.get(c, '')}" for c in cols if r.get(c)) for r in rows))
        return
    width = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    print("  ".join(c.ljust(width[c]) for c in cols))
    for r in rows:
        print("  ".join(str(r.get(c, "")).ljust(width[c]) for c in cols))


def iri(word: str) -> str:
    from .ontology import iri as full  # loaded only when a command reads a thing, as the ontology is
    return full(word)


def reword(o, thing: str, statement: str, fresh: bool = False):
    """Replace one rule's statement where it is held, keeping everything else said about it, and save only if the
    whole ontology still fits the shapes. A rule in the organisation's shared knowledge changes there in place: a commit
    on the main branch on a maintainer's install, a merge request on any other."""
    import pyoxigraph as ox
    from . import org
    from .jobs import JOBS
    from .ontology import NS, graph, short
    rule, statement = iri(thing), statement.strip()
    if not statement:
        sys.exit("Give the new statement, after the id or on stdin.")
    if org.SECRET.search(statement):
        sys.exit("Refused: the new statement looks like a secret. Keep it in the keychain, not in a rule.")
    node, said = ox.NamedNode(rule), ox.NamedNode(NS["mw"] + "statement")
    name = short(node)
    held = [q for q in o.store.quads_for_pattern(node, said, None) if isinstance(q.graph_name, ox.NamedNode)
            and q.graph_name.value.startswith(NS["g"]) and q.graph_name not in (o.SCHEMA_G, o.INFERRED_G)]
    names = sorted({q.graph_name.value[len(NS["g"]):] for q in held})
    if not names:
        sys.exit(f"The ontology holds no statement for {name}: check the id with `midway know find`.")
    if not fresh and org.remote() and any(graph(n) in o.shared for n in names):  # decide on the main branch as it is now
        return reword(org.current(), thing, statement, fresh=True)
    why = org.reviewing(o, rule)
    if why:
        sys.exit("Refused: " + why)
    if len(names) > 1:
        sys.exit(f"{name} is stated in {', '.join(names)}: more than one graph. Add the new wording as a new rule, then "
                 f"`midway know delete {name}`.")
    if len(held) > 1:
        sys.exit(f"Refused: {name} has {len(held)} statements in the {names[0]} graph, so which one to reword is not clear. Add "
                 f"the new wording as a new rule, then `midway know delete {name}`.")
    where, g = names[0], graph(names[0])
    if where in JOBS:
        sys.exit(f"Refused: {name} is in the {where} graph, which the {where} refresh job rewrites from its sources, so the "
                 f"wording would come back at its next run. {org.refreshed(where)}")
    shared = g in o.shared  # the organisation's: changed in its repository, then read from there
    old = held[0].object
    new = ox.Literal(statement, language=old.language) if old.language else ox.Literal(statement, datatype=old.datatype)
    o.store.remove(held[0])
    o.store.add(ox.Quad(node, said, new, g))
    if not shared:
        o.changed.add(g)
    o.reason()
    ok, report = o.validate()
    if not ok:
        sys.exit("Refused, the rule would not fit the shapes:\n" + report)
    if shared:
        found = []

        def edit(had):
            found.extend(t for t in had if t.subject == node and t.predicate == said)
            return [ox.Triple(node, said, new) if t.subject == node and t.predicate == said else t for t in had]
        link = org.rewrite(edit, f"Reword {name}", {"things": [rule], "change": "reword", "statement": statement, "was": old.value})
        if not found:
            sys.exit(f"{name} is no longer in the organisation's {where} graph on its main branch, so nothing was changed: "
                     "`midway org sync`, then look for it with `midway know find`.")
        print(f"The organisation's {where} graph already says that." if not link else f"Reworded {name} in the {where} graph, "
              + (f"on the main branch: {link}" if org.maintainer() else f"for review: {link}. It changes here once that is merged."))
    else:
        o.save(f"Reword {name} in {where}")
        print(f"Reworded {name} in the {where} graph.")
    if o.query(f'ASK {{ <{rule}> mw:appliesAt "always" }}'):
        session_start_room()


def delete(o, things: list[str], fresh: bool = False):
    """Delete things: everything said about each, the nameless parts only it had and every link to it, in each graph that
    holds it. The ontology keeps only what is current; git keeps the history. The organisation's shared knowledge changes
    by a commit on the main branch on a maintainer's install, and by a merge request on any other, decided on the main
    branch as it is now. A delete that would bring back what a thing kept retired or out of use is refused until that
    goes too."""
    import os
    import pyoxigraph as ox
    from . import org
    from .ontology import NS, graph, short
    if os.environ.get("MIDWAY_JOB"):
        sys.exit("Refused: a refresh job reads pages anyone can write, so it never deletes. It replaces its own graph "
                 "(`midway know add --replace`), which leaves out what its sources no longer say.")
    targets = {iri(t) for t in things}
    quads = org.about(o, targets)  # a rule of this install's own goes from this install alone
    own = targets & set(org.clashes(o))  # the organisation's of the same id, which the fence hid, comes back into use
    if not fresh and org.remote() and any(q.graph_name in o.shared for q in quads):  # decide on the main branch as it is now
        return delete(org.current(), things, fresh=True)
    refused = org.undeletable(o, targets)
    if refused:
        sys.exit("Refused: " + "\n".join(refused))
    unknown = [t for t in sorted(targets) if not any(t in (q.subject.value, q.object.value) for q in quads)]
    if unknown:
        sys.exit(f"The ontology knows nothing about {', '.join(short(ox.NamedNode(t)) for t in unknown)}: check the id with "
                 "`midway know find`.")
    stands = {r["x"].value for r in o.query("SELECT ?x WHERE { ?i a mw:Installation ; mw:organisation ?x }")} | org.own_things(o)
    if targets & stands:
        sys.exit(f"Refused: {', '.join(short(ox.NamedNode(t)) for t in sorted(targets & stands))} can be changed, but not "
                 "deleted: this install stands on it.")
    names = sorted({q.graph_name.value[len(NS["g"]):] for q in quads})
    shared = [n for n in names if graph(n) in o.shared]
    named = ", ".join(short(ox.NamedNode(t)) for t in sorted(targets))
    theirs = {t for t in targets for q in quads if q.graph_name in o.shared and t in (q.subject.value, q.object.value)}
    told = ", ".join(short(ox.NamedNode(t)) for t in sorted(theirs))  # the organisation hears only of its own
    before = org.kept(o)
    org.remove(o, targets)
    o.reason()
    back = sorted(before - org.kept(o) - targets)
    if back:
        both = " ".join(short(ox.NamedNode(t)) for t in sorted(targets | set(back)))
        sys.exit(f"Refused: deleting {named} alone would put {', '.join(short(ox.NamedNode(t)) for t in back)} back in use, "
                 "since it kept that retired, or was the only tool that reached it. Delete them together: "
                 f"`midway know delete {both}`.")
    ok, report = o.validate()
    if not ok:
        sys.exit("Refused, the ontology would not fit the shapes without it:\n" + report)
    link = org.forget(theirs, f"Delete {told}") if shared else ""  # first, so a failure leaves this install as it was
    local = [n for n in names if n not in shared]
    if local:
        o.save(f"Delete {named}")
        print(f"Deleted {named} from the {', '.join(local)} graph{'s' * (len(local) > 1)}.")
    if own:
        print(f"The organisation's {', '.join(short(ox.NamedNode(t)) for t in sorted(own))}, of the same id, is in use here again.")
    if shared:
        print(f"The organisation's {', '.join(shared)} graph no longer has {told}." if not link else
              f"Deleted {told} from the organisation's {', '.join(shared)} graph, " + (
                  f"on the main branch: {link}" if org.maintainer() else f"for review: {link}. It stays here until that is merged."))


CLAIMS = ("statement", "appliesTo", "appliesAt", "retired")
OVERREACH = ("Refused: a refresh job reads pages anyone can write, so it never retires, replaces or rewords what another graph "
             "holds, nor makes a rule apply to a person, an orchestrator or an install. Only its own graph's facts change with "
             "its sources.")
# the terms the reasoner works more facts out from (ontology.RULES): a job writes facts, never the terms they are read by
AXIOMS = ("rdfs:subPropertyOf", "rdfs:subClassOf", "owl:inverseOf")
AXIOM_KINDS = ("owl:SymmetricProperty", "owl:TransitiveProperty")


def claims(o) -> set:
    """What each rule states, whom it applies to and when, and what is retired: written down or worked out."""
    import pyoxigraph as ox
    from .ontology import NS
    return {(q.subject, q.predicate, q.object) for p in CLAIMS for q in o.store.quads_for_pattern(None, ox.NamedNode(NS["mw"] + p), None)}


def overreach(o, job: str, before: set, written) -> bool:
    """Whether a job's write reaches past its own graph: a statement, scope or retirement for a rule another graph states (or
    a thing another graph holds anything about, to retire), written in so many words or worked out by the reasoner since; or a rule made
    to apply to a person, an orchestrator or an install, whose sessions would take it as their own. A rule of the job's own
    graph is otherwise its own to change, even where another graph says more about it."""
    import pyoxigraph as ox
    from .ontology import NS, graph
    mine = {graph(job), o.SCHEMA_G, o.INFERRED_G, graph("meta")}
    mw, kind = NS["mw"], ox.NamedNode(NS["rdf"] + "type")
    statement, retired, supersedes, applies = (ox.NamedNode(mw + p) for p in ("statement", "retired", "supersedes", "appliesTo"))
    people = {ox.NamedNode(mw + k) for k in ("Person", "Orchestrator", "Installation")}

    def elsewhere(s, *ps) -> bool:  # another graph says this of it (with none named, anything at all)
        return isinstance(s, (ox.NamedNode, ox.BlankNode)) and any(
            q.graph_name not in mine for p in ps or (None,) for q in o.store.quads_for_pattern(s, p, None))

    def claimed(s, p, v) -> bool:
        if p == retired:  # a thing another graph holds, even one it only describes
            return elsewhere(s)
        if p == supersedes:
            return elsewhere(v)
        if p == applies and isinstance(v, (ox.NamedNode, ox.BlankNode)) and any(
                next(iter(o.store.quads_for_pattern(v, kind, k)), None) for k in people):
            return True
        return p.value.startswith(mw) and p.value[len(mw):] in CLAIMS and elsewhere(s, statement)
    # a retirement the job's graph already held is written again at each run: refused once, never every run since
    return any(claimed(s, p, v) for s, p, v in claims(o) - before) or any(
        claimed(t.subject, t.predicate, t.object) for t in written
        if t.predicate not in (retired, supersedes) or (t.subject, t.predicate, t.object) not in before)


def know(args):
    from .ontology import Ontology, graph
    reading = args.action in ("sparql", "run", "find", "show", "stats", "validate")
    if args.scope and not reading:
        sys.exit("--scope narrows what is read. To choose where a fact goes, name its --graph.")
    o, words = Ontology(args.scope), " ".join(args.words)
    if args.action == "sparql":
        text = sys.stdin.read() if words in ("", "-") else words
        result = o.query(text)
        if isinstance(result, bool) or type(result).__name__ == "QueryBoolean":
            print(bool(result))
        elif hasattr(result, "variables"):
            table(o.select(text))
        else:
            import pyoxigraph as ox
            print(ox.serialize(result, format=ox.RdfFormat.TURTLE).decode())
    elif args.action == "run":
        name, *pairs = args.words
        table(o.run(name, **dict(p.split("=", 1) for p in pairs)))
    elif args.action == "find":
        table(o.run("find", text=words))
    elif args.action == "show":
        table(o.run("describe", thing=words))
    elif args.action == "queries":
        table([{"query": k, "what": v} for k, v in o.named_queries().items()])
    elif args.action == "stats":
        table(o.stats())
    elif args.action == "share":
        import os
        from . import org
        if os.environ.get("MIDWAY_JOB"):
            sys.exit("Refused: a refresh job reads pages anyone can write, so it never shares facts with the organisation.")
        print(org.share([args.graph] if args.graph_given else None, args.title))
    elif args.action == "reword":
        import os
        if os.environ.get("MIDWAY_JOB"):
            sys.exit("Refused: a refresh job reads pages anyone can write, so it never rewords a rule. Its own graph's rules "
                     "change with their sources, at its next run.")
        if not args.words:
            sys.exit('Name the rule and give its new statement, such as `midway know reword id:lesson-x "The new wording."`.')
        reword(o, args.words[0], " ".join(args.words[1:]) or sys.stdin.read())
    elif args.action in ("delete", "retire"):  # retire is the old name: nothing is kept retired
        if not args.words:
            sys.exit("Name what to delete, such as `midway know delete id:lesson-old`.")
        if args.by and not o.graph_of(iri(args.by)):
            sys.exit(f"The ontology knows nothing about {args.by}, the replacement: add it first.")
        delete(o, args.words)
    elif args.action in ("add", "accept"):
        from . import org
        proposal = HOME / "proposed" / f"{args.graph}.ttl"
        if args.action == "accept" and not proposal.exists():
            sys.exit(f"Nothing is proposed for the {args.graph} graph: {proposal} does not exist.")
        text = proposal.read_text() if args.action == "accept" else sys.stdin.read() if words in ("", "-") else open(words).read()
        import pyoxigraph as ox
        import os
        from .ontology import NS, TURTLE_PREFIXES, short
        try:
            triples = list(ox.parse(TURTLE_PREFIXES + text, format=ox.RdfFormat.TURTLE))
        except SyntaxError as e:
            sys.exit(f"Not valid Turtle, so nothing was added: {e} (the {TURTLE_PREFIXES.count(chr(10))} prefix lines "
                     "`know add` supplies come first, so subtract them from the line number).")
        if os.environ.get("MIDWAY_JOB") and any(t.predicate.value == NS["mw"] + "permits" for t in triples):
            sys.exit("Refused: a refresh job reads pages anyone can write, so it never writes what lets sessions act without asking "
                     "(mw:permits). Only the principal adds that, to their own rules.")
        # a routine is out of a job's reach whichever way a triple names it: as its subject, as its object (a supersedes link
        # retires it), through the terms a routine is read by (a sub-property, inverse or symmetric declaration of one gives
        # routines values through the reasoner), or by replacing a graph that holds one
        terms = {f"mw:{p}" for p in ("Routine", "supersedes", "retired", "taskId", "prompt", "schedule", "model")}
        guarded = ({r["r"] for r in o.select("SELECT ?r WHERE { ?r a mw:Routine }")} | terms) if os.environ.get("MIDWAY_JOB") else set()
        held_here = os.environ.get("MIDWAY_JOB") and args.replace and o.select(
            f"SELECT ?r WHERE {{ GRAPH <{graph(args.graph).value}> {{ ?r ?p ?v }} ?r a mw:Routine }} LIMIT 1")
        if os.environ.get("MIDWAY_JOB") and (held_here or any(short(t.predicate) in terms - {"mw:supersedes", "mw:retired"} or short(t.subject) in guarded
                                                              or short(t.object) in guarded for t in triples)):
            sys.exit("Refused: a refresh job reads pages anyone can write, so it never writes a routine (mw:Routine), whose prompt "
                     "would run unattended on a schedule. Only the principal or the organisation's approvers declare one.")
        job = os.environ.get("MIDWAY_JOB")
        if job and any(short(t.predicate) in AXIOMS or (t.predicate.value == NS["rdf"] + "type" and short(t.object) in AXIOM_KINDS)
                       for t in triples):
            sys.exit("Refused: a refresh job reads pages anyone can write, so it writes facts, never the terms they are read by "
                     "(a sub-property, sub-class, inverse or kind of property), which would change what every other fact says.")
        if job and (args.action == "accept" or args.graph != job):
            sys.exit(f"Refused: a refresh job reads pages anyone can write, so it writes only its own graph ({job}), and never "
                     "accepts what was proposed for the principal.")
        if job and not args.replace and (graph(args.graph) in o.shared or (org.joined() and org.business(args.graph))):
            sys.exit("Refused: a refresh job reads pages anyone can write, so it never shares facts with the organisation. It "
                     f"writes its own graph whole: `midway know add --graph {job} --replace`.")
        why = org.being_deleted(triples)
        if why:
            sys.exit("Refused: " + why)
        said = claims(o) if job else set()  # what rules say before a job writes: it may change that only for its own
        unread = o.unread(triples)
        if unread["lookalike"]:
            sys.exit("Refused: these use Midway's term names under another namespace, so no query would ever read them. Write "
                     "them with Midway's own prefixes (mw: and id:, which `midway know add` supplies):\n- " + "\n- ".join(unread["lookalike"]))
        if unread["unknown"]:
            print("Midway's schema does not define these terms, so its own queries will not read them:\n- " + "\n- ".join(unread["unknown"]))
        mine = org.joined() and org.maintainer() and org.business(args.graph)
        if args.replace and (graph(args.graph) in o.shared or mine):  # a refresh of a shared graph: only a maintainer's install does it
            if not text.strip():
                sys.exit(f"Refused: no facts were given, and an empty {args.graph} graph would replace the shared one.")
            # checked in a copy of the store, the new graph in place of the old: a proposal waits for the principal, and a
            # replacement goes live through the shared repository, so neither changes this process's live store
            live, o.store = o.store, ox.Store()
            try:  # the live store comes back however this ends
                o.store.extend(q for q in live if q.graph_name != graph(args.graph))
                o.store.load(input=TURTLE_PREFIXES + text, format=ox.RdfFormat.TURTLE, to_graph=graph(args.graph))
                o.reason()
                if job and overreach(o, job, said, triples):
                    sys.exit(OVERREACH)
                ok, report = o.validate()
            finally:
                o.store = live
            if not ok:
                sys.exit("Refused, the facts do not fit the shapes:\n" + report)
            if args.propose:  # checked as accept checks it, and held for the principal: nothing reaches the shared repository yet
                refused = org.problems(triples, set())
                if refused:
                    sys.exit("Not proposed, because some facts are personal or secret:\n- " + "\n- ".join(refused))
                proposal.parent.mkdir(parents=True, exist_ok=True)
                proposal.write_text(text)
                print(f"Proposed in {proposal}. `midway know accept --graph {args.graph} --replace` shares it.")
                return
            print(org.replace(args.graph, text))
            if args.action == "accept":
                proposal.unlink()
            return
        if org.joined() and org.business(args.graph):
            import pyoxigraph as ox
            from .ontology import TURTLE_PREFIXES
            own = org.own_things(o)
            refused = org.problems([ox.Triple(q.subject, q.predicate, q.object) for q in
                                    ox.parse(TURTLE_PREFIXES + text, format=ox.RdfFormat.TURTLE)], own)
            if refused:
                sys.exit(f"Refused: the {args.graph} graph is the business's, and these are personal or secret. Add a personal fact "
                         "to the principal graph (--graph principal), and keep a secret in the keychain:\n- " + "\n- ".join(refused))
        if args.graph in org.PERSONAL_GRAPHS:  # the fence would hide the organisation's rule here, and a delete reach it
            from .jobs import JOBS
            kinds = org.rule_kinds(o.store, graph)  # only a rule: a sentence about a person or the organisation hides nothing
            types = {}
            for t in triples:
                if t.predicate.value == NS["rdf"] + "type":
                    types.setdefault(t.subject, set()).add(t.object)
            rules = {t.subject for t in triples if t.predicate.value == NS["mw"] + "statement"
                     and org.is_rule(o.store, t.subject, kinds, types.get(t.subject, ()))}
            pages = {graph(j) for j in JOBS}  # a page anyone can write never takes an id from the principal
            for q in [*o.store, *o.fenced]:
                if q.subject in rules and q.graph_name in o.shared - pages:
                    sys.exit(f"Refused: the organisation's {q.graph_name.value[len(NS['g']):]} graph already has {short(q.subject)}, "
                             "and a rule of this install's own under the same id would hide it here. Give yours another id.")
        live = o.store
        if args.propose:  # checked in a copy of the store, so the live one is as it was until the principal accepts
            o.store = ox.Store()
            o.store.extend(live)
        try:
            written = o.add(text, args.graph, replace=args.replace)
            if job and overreach(o, job, said, triples):
                sys.exit(OVERREACH)
            ok, report = o.validate()
        finally:
            o.store = live  # the copy goes, however this ends
        if not ok:
            sys.exit("Refused, the facts do not fit the shapes:\n" + report)
        if args.propose:  # held outside the live ontology until the principal confirms it
            proposal.parent.mkdir(parents=True, exist_ok=True)
            proposal.write_text(text)
            print(f"Proposed in {proposal}. `midway know accept --graph {args.graph}{' --replace' * args.replace}` makes it live.")
            return
        o.save(f"{'Replace' if args.replace else 'Add to'} {args.graph}")
        if args.action == "accept":
            proposal.unlink()
        try:  # the rule hook reads triggers and standing rules from the cache: bring it up to date now
            from . import rules
            for warning in rules.compile(o):
                print(f"Warning: {warning}")
            if '"always"' in text and rules.undelivered_always(o):
                print("Note: an \"always\" rule with no delivery is printed in full at every session start, where it fades in a long "
                      "session. Give it a gate (mw:enforcedBy), a trigger (mw:trigger) or make it standing (mw:appliesAt "
                      "\"every-prompt\"), so it arrives when it applies (knowledge skill).")
        except Exception as e:  # noqa: BLE001 - the write is saved; say what could not be compiled
            print(f"Warning: the rules could not be compiled for the rule hook ({str(e)[:200]}); session start tries again.")
        if '"always"' in text:  # session start prints "always" rules in full, and its room is fixed
            session_start_room()
        if written == args.graph:
            print(f"Saved to the {args.graph} graph.")
            return
        if not org.maintainer() or args.hold:
            print(f"The {args.graph} graph is the organisation's, so these facts are held here in {written} until it shares them.")
        if args.hold:
            print("`midway know share` proposes them.")
            return
        try:
            print(org.share([args.graph], args.title))
        except SystemExit as e:
            sys.exit(f"{e}\nThey stay held; `midway know share` tries again.")
    elif args.action == "validate":
        if args.scope == "personal":
            sys.exit("Personal facts refer to the business's, so validate both together, or the business's alone.")
        ok, report = o.validate()
        print("Valid." if ok else report)
        import pyoxigraph as ox
        from . import org
        from .ontology import short
        for rule, graphs in sorted(org.clashes(o).items()):
            print(f"\n{short(ox.NamedNode(rule))} is both one of this install's own rules and the organisation's "
                  f"({', '.join(sorted(graphs))} graph), so the organisation's is hidden here. Add yours again under another id, "
                  "then `midway know delete` this one: the organisation's stays.")
        unread = o.unread()
        if unread["lookalike"]:
            print("\nWritten under a namespace Midway does not read, so no query or session start sees them; write them again "
                  "under a new id with mw: and id:, then `midway know delete` each old entry that uses them (the entries, not these "
                  "terms):\n- " + "\n- ".join(unread["lookalike"]))
        if unread["unknown"]:
            print("\nNot defined in Midway's schema, so its own queries do not read them:\n- " + "\n- ".join(unread["unknown"]))


# Characters. Past about 10,000, Claude Code keeps none of a session-start hook's output in context: it saves the whole
# to a file and shows the session only a 2,000-character preview. So the text must always fit, with a margin.
CONTEXT_LIMIT = 9500


def context(_):
    from . import org
    from .ontology import Ontology
    try:  # the stable `midway` outside sessions, refreshed to name this plugin copy; never fail the session for it
        from . import launcher
        launcher.ensure()
    except OSError:
        pass
    synced = org.maybe_sync() if org.joined() else ""
    o = Ontology()
    try:  # the window guard reads which connectors and tools to guard without loading the ontology
        from . import windowguard
        windowguard.note(o)
    except Exception:
        pass
    try:  # the rule hook reads the principal's rules without loading the ontology
        from . import rules
        rules.compile(o)
    except Exception:
        pass
    try:  # git notes the commits this session makes, so it does not approve a change it made
        from . import commits
        commits.watch()
    except Exception:
        pass
    from . import limits, updates  # a newer Midway waiting in its marketplace; never fails or slows the session
    event = hook_event()
    print(session_context(o, synced, updates.session_note(), folder=started_again(event) + folder_note(o, event) + limits.offer())[0])


def status(args) -> None:
    from . import costs, memory
    if args.cost:
        return print(costs.report(args.days))
    print("\n\n".join(t for t in (memory.status(), costs.today()) if t))


def hook_event() -> dict:
    """The hook's event on stdin; {} run by hand."""
    try:
        event = json.loads(sys.stdin.read() or "{}") if not sys.stdin.isatty() else {}
        return event if isinstance(event, dict) else {}
    except Exception:  # never fail the session for it
        return {}


def folder_note(o, event: dict) -> str:
    """Session start's word on the session's folder (folderguard)."""
    try:
        who = o.run("principal")
        from . import folderguard
        return folderguard.session_note(event,
                                        (who[0].get("orchestratorName") if who else None) or "the orchestrator")
    except Exception:  # never fail the session for it
        return ""


def started_again(event: dict) -> str:
    """Session start's word to a session that cleared where a stage of its work ended (stage.py); "" for any other."""
    try:
        from . import stage
        return stage.again(event)
    except Exception:  # never fail the session for it
        return ""


def session_start_room():
    """Say how full session start is, and warn when "always" rules no longer fit in full."""
    from .ontology import Ontology
    from . import updates  # as session start would print it now, without starting a refresh
    text, named_only = session_context(Ontology(), update=updates.session_note(fetch=False))
    print(f"Session start is {len(text):,} of {CONTEXT_LIMIT:,} characters.")
    if named_only:
        print(f"Warning: it is full, so {len(named_only)} \"always\" rule(s) are named there, not printed: {'; '.join(named_only)}. "
              "Shorten one, or set it to the stage it matters at (mw:appliesAt) instead of always.")


def session_context(o, synced: str = "", update: list[str] | None = None, folder: str = "") -> tuple[str, list[str]]:
    """The orchestrator's session-start text, and the labels of any "always" rules it names without printing, to fit."""
    from . import org
    who = o.run("principal")
    guide = (ROOT / "context" / "guide.md").read_text()
    if not who:
        from .launcher import LAUNCHER
        return (f"Midway is installed but not set up. The principal sets it up by running `{LAUNCHER} setup` in a terminal "
                "(or `midway setup`, once `midway launcher --link` has put it on their PATH)."), []
    w = who[0]
    name = w.get("callName") or w["principalName"]
    guide = guide.format(orchestrator=w["orchestratorName"], principal=name,
                         pronouns=w.get("pronouns") or "they/them", organisation=w.get("organisationName") or "the organisation")

    rules = o.select("""SELECT ?r (SAMPLE(?s) AS ?statement) (SAMPLE(?l) AS ?label) (SAMPLE(?a) AS ?area) (MAX(?on) AS ?always)
        WHERE { ?i a mw:Installation ; mw:principal ?p . ?r mw:appliesTo ?p ; mw:statement ?s .
        FILTER NOT EXISTS { ?r mw:retired true } OPTIONAL { ?r mw:area ?a } OPTIONAL { ?r rdfs:label ?l }
        BIND(EXISTS { ?r mw:appliesAt "always" } AS ?on) } GROUP BY ?r ORDER BY ?area ?r""")
    from . import rules as delivery
    try:  # how each of the principal's rules reaches a session: a gate, a trigger or every prompt
        ways = {r["id"]: delivery.how(r) for r in delivery.rows(o) if r["principals"] and delivery.delivered(r)}
    except Exception:  # noqa: BLE001 - session start never fails for it: the rules are then printed as before
        ways = {}
    delivered = [r for r in rules if r["r"] in ways]
    always = [r for r in rules if r["always"] == "true" and r["r"] not in ways]
    full, named_only = list(always), []  # printed in full; named only, when the full text would not fit
    brief = []  # set when the delivered rules are counted rather than named, to fit

    def how() -> str:  # the rules that arrive when they apply, named; the rest of "always", in full; the rest by topic
        if not rules:
            return ""
        out = f"\n## How {name} works\n"
        if delivered and brief:
            out += (f"{len(delivered)} of {name}'s rules reach you when they apply, in full, from Midway's hooks "
                    "(`midway know run principal-rules` lists them).\n")
        elif delivered:
            out += ("These reach you when they apply, in full, from Midway's hooks:\n"
                    + "".join(f"- {r.get('label') or r['r']} ({ways[r['r']]})\n" for r in delivered))
        if full:
            out += "These apply in every session:\n" + "\n".join(f"- {r['statement']}" for r in full) + "\n"
        if named_only:
            out += ("These apply in every session too but do not fit here, so read them now with `midway know run principal-rules`: "
                    + "; ".join(r.get("label") or r["r"] for r in named_only) + ".\n")
        if delivered or full or named_only:
            out += "\n"
        rest = len(rules) - len(always) - len(delivered)
        if not rest:
            return out.rstrip("\n") + "\n"
        return out + (f"{rest} more rules apply to {name} by topic. Read them with `midway know run principal-rules` "
                      "before you act on an approval, a sign-in, a release, a message or anything outward-facing, and find one by topic "
                      "with `midway know run rules-for text=<topic>` or `midway know find <words>`.")

    try:  # rules written under another namespace are never loaded: say so rather than skip them in silence
        unread = o.unread_entries()
    except Exception:
        unread = 0
    lost = (f"\n{unread} entr{'y is' if unread == 1 else 'ies are'} written under a namespace Midway does not read, so no rule "
            "among them is loaded: `midway know validate` names them.\n") if unread else ""

    shared = [""]
    if not org.joined() and org.unsplit():
        shared = ["\n\n## Personal and business knowledge\nThey are still in one store on this install. `midway org start --name "
                  "<organisation>` moves the business's into its own repository; offer it to the principal."]
    elif org.joined():
        note = f"\n{synced}" if synced else ""
        kept = (f"\n\n## Personal and business knowledge\nKept apart. Personal ({name}, you, how {name} works) is this install's own, in the graphs "
                "principal and install. Business (the organisation, its systems, tools and rules) is the organisation's, for every "
                "colleague. Queries read both; `--scope personal` or `--scope business` reads one.")
        local = [kept + f"\nThe business's repository is {org.ORG}, on this machine only. A fact added to any other graph is committed there."]
        shared = local if not org.remote() else [kept + f"\nThe business's repository is {org.remote()}: the "
                  f"graphs {', '.join(org.files())}. A fact added to one of them is held here, where you can use it at once, and "
                  "shared by merge request; the repository's approvers decide what every install gets. `midway org status` shows "
                  "what is held and in review." + note,
                  kept + "\nA fact added to a shared graph goes to its approvers by merge request; `midway org status` shows what is held "
                  "and in review." + note,
                  "\n\n## Shared knowledge\nShared graphs go to their approvers by merge request (`midway org status`)." + note]

    from . import memory
    open_threads = [t for t in memory.threads() if memory.is_open(t)]

    def listed(lines: list[str], shown: int) -> str:
        extra = f"\n- and {len(open_threads) - shown} more: midway memory threads" if len(open_threads) > shown else ""
        return ("\n".join(lines) or "None.") + extra

    threads = ["\n\n## Your open threads at session start\n"
               + listed([f"- {memory.one_line(t, note_limit=120)}" for t in open_threads[:12]], 12)
               + "\nWhat you did lately: midway memory recent.",
               "\n\n## Your open threads at session start\n"
               + listed([f"- {t['id']} {t['title']} · {t.get('state', '')}" for t in open_threads[:8]], 8)
               + "\nWhat you did lately: midway memory recent.",
               f"\n\n## Your open threads at session start\n{len(open_threads)} open: `midway memory threads` lists them, "
               "`midway memory recent` says what you did lately."]
    named = o.named_queries()
    queries = ["\n\n## Named queries (`midway know run <name> key=value`)\n" + "\n".join(f"- {k}: {v}" for k, v in named.items()),
               "\n\n## Named queries\n`midway know run <name> key=value`: " + ", ".join(named)
               + ". `midway know queries` says what each does."]
    holds = ["\n\n## What the ontology holds\n" + ", ".join(f"{r['things']} {r['class'].split(':')[1]}" for r in o.stats()), ""]

    # The whole must fit CONTEXT_LIMIT, so the least needed parts shorten or drop first. If it still does not fit, the
    # longest "always" rules are named instead of printed, never cut off, and `midway know add` warns when that starts.
    from . import routines  # a routine that is missing is named in full: the parts below shorten first
    missing = routines.session_note(o)
    parts = {"shared": shared, "update": update or [""], "threads": threads, "queries": queries, "holds": holds}
    pick = {k: 0 for k in parts}

    def text() -> str:
        return folder + guide.rstrip("\n") + "\n" + how() + lost + missing + "".join(parts[k][pick[k]] for k in ("update", "shared", "threads", "queries", "holds"))

    # a waiting update shortens early, and gives way to the principal's "always" rules last
    parts["update"] = [*parts["update"], ""] if parts["update"][-1] else parts["update"]
    for k, last in (("holds", None), ("queries", None), ("update", len(parts["update"]) - 2), ("threads", None), ("shared", None),
                    ("update", None)):
        while len(text()) > CONTEXT_LIMIT and pick[k] < (len(parts[k]) - 1 if last is None else last):
            pick[k] += 1
    if len(text()) > CONTEXT_LIMIT and delivered:
        brief.append(True)  # the delivered rules arrive by themselves: counted before any "always" rule is cut to its name
    while len(text()) > CONTEXT_LIMIT and full:
        longest = max(full, key=lambda r: len(r["statement"]))
        full.remove(longest)
        named_only.append(longest)
    return text(), [r.get("label") or r["r"] for r in named_only]


def remember(args):
    from . import memory
    from . import starts
    if args.memory == "open":
        thread = memory.open_thread(args.title, session=args.session, note=args.note, record=args.record)
        print(f"{thread['id']} opened.")
        flagged = starts.flag(args.note or "", thread["id"])
        if flagged:
            print(flagged)
    elif args.memory == "update":
        print(memory.one_line(memory.update(args.id, state=args.state, session=args.session, note=args.note, record=args.record)))
        flagged = starts.flag(args.note or "", args.id)
        if flagged:
            print(flagged)
    elif args.memory == "sweep":
        settled = memory.sweep(set(args.live))
        print(f"Settled as archived: {', '.join(settled)}." if settled else "Every thread's session is still listed, or settled already.")
    elif args.memory == "close":
        closed = memory.update(args.id, state=memory.CLOSED, note=args.note, dropped=args.dropped)
        print(f"{args.id} closed." + (f" Its session is finished: archive {closed['session']} in this turn, alone in its response, then "
                                      "its reviewer sessions, each in a response of its own (sessions skill)." if closed.get("archive") == "due" else ""))
    elif args.memory == "log":
        print(memory.log(args.text, args.thread))
        try:  # a check-in marks its session as home, and is told the refusals since the last one, finished sessions still
            from . import homesession  # listed and routines past their deadline
            said = ""
            if not args.thread and homesession.is_check_in(args.text):
                homesession.mark()
                said = homesession.check_in()
        except Exception:  # noqa: BLE001 - the line is logged whatever else can be read
            said = ""
        if said:
            print(said)
    elif args.memory == "threads":
        listed = [t for t in memory.threads() if args.all or memory.is_open(t)]
        print("\n".join(memory.one_line(t) for t in listed) or "No open threads.")
    elif args.memory == "recent":
        print("\n".join(memory.recent(args.hours)) or f"Nothing logged in the last {args.hours:g} hours.")


def secret(args):
    import keyring
    from . import secrets
    if args.action == "pull":
        return print(secrets.pull(args.names, args.dry_run))
    if args.action == "push":
        if not args.names:
            sys.exit("Name the keychain entries to share, such as DATABASE_PASSWORD.")
        return print(secrets.push(args.names))
    if len(args.names) != 1:
        sys.exit(f"`midway secret {args.action}` takes one name.")
    name = args.names[0]
    if args.action == "set":
        keyring.set_password("midway", name, getpass.getpass(f"Value for {name}: "))
        print(f"Stored {name} in the keychain.")
    else:
        print("set" if keyring.get_password("midway", name) else "not set")


def starts_command(args) -> None:
    from . import starts
    if args.action == "list":
        from . import memory, merges  # a merge or a close made anywhere settles what was due for its merge request
        for project, iid in sorted({(str(e["project"]), str(e["iid"])) for e in starts.due()
                                    if e.get("kind") in ("review", "standby") and e.get("project") and e.get("iid")}):
            if merges.still_open(project, iid) is False:
                gone = starts.settle_merged(project, iid)
                if gone:
                    memory.log(f"Starts due {', '.join(e['id'] for e in gone)} settled: {project} {iid} is merged or closed")
                    print(f"Settled {', '.join(e['id'] for e in gone)}: {project} {iid} is merged or closed.")
        found = starts.due()
        print("\n".join(f"- {e['id']} ({e.get('when', '')}): {starts.describe(e)}" for e in found) or "No start is due.")
        return
    if not args.id:
        sys.exit(f"Give the entry's id: midway starts {args.action} s-<n>.")
    if args.action == "show":
        entry = next((e for e in starts.due() if e.get("id") == args.id), None)
        if not entry:
            sys.exit(f"No start {args.id} is due: `midway starts` lists them.")
        print(json.dumps(entry.get("call") or {k: v for k, v in entry.items() if k not in ("at", "held", "pushed", "tried")}, indent=2, ensure_ascii=False))
        return
    if not args.why:
        sys.exit("Say why it is no longer needed: --why \"<why>\".")
    print(f"Dropped {args.id}." if starts.drop(args.id, args.why) else f"No start {args.id} is due.")


def main():
    p = argparse.ArgumentParser(prog="midway", description="Midway: an ontology-driven delivery framework.")
    sub = p.add_subparsers(dest="command", required=True)

    k = sub.add_parser("know", help="query and change the ontology")
    k.add_argument("action", choices=["sparql", "run", "find", "show", "queries", "stats", "add", "accept", "delete", "retire",
                                      "reword", "share", "validate"])
    k.add_argument("words", nargs="*")
    k.add_argument("--graph", help="the source graph to add to (default interview, the business's; principal is personal); "
                                   "for share, only its held facts")
    k.add_argument("--scope", choices=["personal", "business"], help="read only what is personal, or only what is the business's")
    k.add_argument("--replace", action="store_true", help="replace the whole graph")
    k.add_argument("--propose", action="store_true", help="check the facts and hold them for the principal to accept")
    k.add_argument("--hold", action="store_true", help="for a shared graph: hold the facts here and share them later")
    k.add_argument("--title", help="the merge request's title when sharing")
    k.add_argument("--by", help="for delete: the id of the thing that replaces it, which must be there already")
    k.set_defaults(fn=lambda a: know(argparse.Namespace(**{**vars(a), "graph_given": a.graph is not None,
                                                          "graph": a.graph or "interview"})))

    og = sub.add_parser("org", help="the organisation's shared knowledge").add_subparsers(dest="org", required=True)
    oj = og.add_parser("join", help="read an organisation's shared knowledge from its git repository")
    oj.add_argument("repository", help="the repository's clone URL")
    oj.add_argument("--replace-local", action="store_true", help="read the shared copy of graphs this install also has")
    oj.add_argument("--maintainer", action="store_true", help="this install shares straight to the main branch and runs the refresh jobs")
    oj.set_defaults(fn=lambda a: print(__import__("midway.org", fromlist=["join"]).join(a.repository, a.replace_local, a.maintainer)))
    os_ = og.add_parser("start", help="start the business's knowledge as its own repository, with the business facts this install holds")
    os_.add_argument("--name", default="", help="the organisation's name")
    os_.set_defaults(fn=lambda a: print(__import__("midway.org", fromlist=["start"]).start(a.name)))
    op = og.add_parser("publish", help="put a business repository started here where colleagues can join it")
    op.add_argument("repository", help="an empty repository's URL")
    op.set_defaults(fn=lambda a: print(__import__("midway.org", fromlist=["publish_to"]).publish_to(a.repository)))
    og.add_parser("sync", help="bring the shared knowledge up to date").set_defaults(
        fn=lambda a: print(__import__("midway.org", fromlist=["sync"]).sync()))
    og.add_parser("status", help="where the shared knowledge comes from, and what is held and in review").set_defaults(
        fn=lambda a: print(__import__("midway.org", fromlist=["status"]).status()))
    od = og.add_parser("drop", help="drop what is held about a thing, so it is not shared")
    od.add_argument("thing", help="its id, such as id:lesson-...")
    od.add_argument("--closed", action="store_true",
                    help="also forget a delete or reword of it this install proposed, whose merge request was closed unmerged")
    od.set_defaults(fn=lambda a: print(__import__("midway.org", fromlist=["drop"]).drop(a.thing, a.closed)))
    oe = og.add_parser("export", help="write this install's graphs as the shared repository's files (for its maintainers)")
    oe.add_argument("graphs", nargs="+")
    oe.add_argument("--to", required=True, help="the repository's checkout")
    oe.add_argument("--folder", action="store_true", help="one file per thing, for a graph many people add to")
    oe.set_defaults(fn=lambda a: print("\n".join(__import__("midway.org", fromlist=["export"]).export(
        a.graphs, __import__("pathlib").Path(a.to).expanduser(), a.folder))))
    og.add_parser("check", help="check the shared repository: parses, fits the shapes, nothing personal or secret (its CI)").set_defaults(
        fn=lambda a: sys.exit(__import__("midway.org", fromlist=["check"]).check()))

    sub.add_parser("context", help="the orchestrator's session-start context").set_defaults(fn=context)
    sub.add_parser("home-guard", help=argparse.SUPPRESS).set_defaults(  # removed in 0.10.0: a session started before
        fn=lambda a: sys.stdin.read() and None)  # the update still runs it before its calls, so it passes them all; next release removes it
    sub.add_parser("prompt-hook", help="note a plugin command the principal typed, so a thread follows it (the hook; reads the "
                                       "event on stdin)").set_defaults(
        fn=lambda a: __import__("midway.memory", fromlist=["prompt_hook"]).prompt_hook(sys.stdin.read()))
    sub.add_parser("window-guard", help="refuse an observability or time-series read wider than the install allows (the hook; "
                                    "reads the event on stdin)").set_defaults(
        fn=lambda a: __import__("midway.windowguard", fromlist=["hook"]).hook(sys.stdin.read()))

    sub.add_parser("folder-guard", help="refuse switching a repository's shared checkout off its default branch (the hook, "
                                        "through hooks/folder-hook; reads the event on stdin)").set_defaults(
        fn=lambda a: __import__("midway.folderguard", fromlist=["hook"]).hook(sys.stdin.read()))
    hm = sub.add_parser("home", help="the home session: mark this session as home, and the finished sessions still listed")
    hm.add_argument("action", choices=["mark", "unmark", "status", "archived", "wait"],
                    help="mark: this session is home (run it as a shell call of the home session); unmark; status; "
                         "archived <local_ id>...: settle a finished session that the app no longer lists; wait: watch the "
                         "sessions and threads with no model, and end only when something needs home (run it in the background)")
    hm.add_argument("sessions", nargs="*")
    hm.add_argument("--until", metavar="HH:MM", help="wait: end at this time too")
    hm.add_argument("--every", type=int, default=60, help="wait: seconds between looks (default 60)")
    hm.add_argument("--once", action="store_true", help="wait: look once, print what is new, and end")
    hm.set_defaults(fn=lambda a: __import__("midway.homesession", fromlist=["main"]).main(a))

    lm = sub.add_parser("limits", help="the prompt cache lifetime Midway puts in Claude Code's settings, so a session that rests does "
                                       "not write its whole context again")
    lm.add_argument("--apply", action="store_true", help="write it, with a dated backup")
    lm.set_defaults(fn=lambda a: __import__("midway.limits", fromlist=["main"]).main(a))

    mem = sub.add_parser("memory", help="the orchestrator's log and open threads").add_subparsers(dest="memory", required=True)
    o = mem.add_parser("open", help="open a thread of work")
    o.add_argument("--title", required=True)
    o.add_argument("--session", help="the session doing the work (its local_ id)")
    o.add_argument("--note")
    o.add_argument("--record", help="the run record of its work: closing the thread waits on its gates")
    u = mem.add_parser("update", help="change a thread's state (waiting, parked or blocked when it waits on the principal), "
                                      "session, note or run record")
    u.add_argument("id")
    u.add_argument("--state")
    u.add_argument("--session")
    u.add_argument("--note")
    u.add_argument("--record")
    c = mem.add_parser("close", help="close a thread once its work is verified (its record's contract green, and a verifier's "
                                     "pass where one is needed) or given up (--dropped)")
    c.add_argument("id")
    c.add_argument("--note")
    c.add_argument("--dropped", help="the work was given up, and why: closes it whatever its record says, logged")
    sw = mem.add_parser("sweep", help="settle every thread whose session the app no longer lists: give the app's own list")
    sw.add_argument("--live", nargs="+", required=True, help="the local_ ids of every session the app still lists (list_sessions)")
    lg = mem.add_parser("log", help="add a line to today's log")
    lg.add_argument("text")
    lg.add_argument("--thread")
    th = mem.add_parser("threads", help="open threads")
    th.add_argument("--all", action="store_true", help="closed ones too")
    rc = mem.add_parser("recent", help="the log for the last few hours")
    rc.add_argument("--hours", type=float, default=24)
    for parser in (o, u, c, lg, th, rc, sw):
        parser.set_defaults(fn=remember)

    dc = sub.add_parser("decide", help="log a decision with its source: a rule (rule:<id>, which must exist), your own within the "
                                       "goal (goal, with --reason) or the principal's (principal, with --words)")
    dc.add_argument("what")
    dc.add_argument("--source", required=True, help="rule:<id>, goal or principal")
    dc.add_argument("--reason")
    dc.add_argument("--words", help="the principal's own words, for --source principal")
    dc.add_argument("--record", help="the run record it belongs to")
    dc.add_argument("--thread")
    dc.set_defaults(fn=lambda a: print(__import__("midway.memory", fromlist=["decide"]).decide(
        a.what, a.source, a.reason, a.words, a.record, a.thread)))
    dl = sub.add_parser("decisions", help="the decisions logged lately, for the principal to read and correct")
    dl.add_argument("--hours", type=float, default=24)
    dl.set_defaults(fn=lambda a: print("\n".join(__import__("midway.memory", fromlist=["decisions"]).decisions(a.hours))
                                       or f"No decision logged in the last {a.hours:g} hours."))
    st = sub.add_parser("status", help="every open thread in two lists: being worked on now, and waiting on the principal or parked; "
                                       "with each run record's gates; or, with --cost, what each session has cost")
    st.add_argument("--cost", action="store_true", help="what each session has cost today, at list price, from Claude Code's transcripts")
    st.add_argument("--days", type=int, default=1, help="with --cost: so many days, today included")
    st.set_defaults(fn=status)

    rec = sub.add_parser("record", help="the run record of a piece of work: its frame, a time-stamped line per stage and event, "
                                        "and the run's evaluation of itself").add_subparsers(dest="record", required=True)
    ro = rec.add_parser("open", help="open a record with its frame on stdin: ## Request, ## Intent, ## Value and ## Verification")
    ra = rec.add_parser("add", help="add one time-stamped entry: what a stage did and proved, or a marked event")
    rv = rec.add_parser("evaluate", help="add the run's evaluation of itself, read from stdin, with its verdict against the frame")
    rs = rec.add_parser("show", help="print a record")
    rg = rec.add_parser("gate", help="run a stage's check here and record it: the inventory (every item the request covers, "
                                     "counted) or the contract (the check of every item, which must fail on its first run)")
    rw = rec.add_parser("verifier", help="the orchestrator's decision whether this work needs an independent verifier")
    rd = rec.add_parser("verdict", help="the verifier's pass or fail, criterion by criterion on stdin; only once the contract is green")
    rb = rec.add_parser("bind", help="bind this session to the record: while its contract is red, the session cannot end its "
                                     "turn unless it marks a question, a refusal or a stall")
    rt = rec.add_parser("status", help="the record's gates: inventory, contract, verifier, and whether its thread may close")
    for parser in (ro, ra, rv, rs, rg, rw, rd, rb, rt):
        parser.add_argument("name", help="the record's name, such as a ticket's key or fix-export-timeout")
        parser.set_defaults(fn=lambda a: __import__("midway.records", fromlist=["main"]).main(a))
    for parser in (ro, ra, rv, rg, rw, rd):
        parser.add_argument("--by", help="the session writing, where more than one writes to the record")
    rg.add_argument("stage", choices=["inventory", "contract"])
    rg.add_argument("command", nargs="?", help="the command, run with /bin/sh; left out, the one stored is run again")
    rg.add_argument("--reason", help="for contract: why its stored command is replaced")
    rw.add_argument("needed", choices=["needed", "none"])
    rw.add_argument("--reason", help="why; required for none")
    rd.add_argument("outcome", choices=["pass", "fail"])
    ra.add_argument("stage", help="one word, such as understand, plan, build, verify, review, ship, release or monitor")
    ra.add_argument("text", help="the line, or - to read the entry from stdin: its first line is stamped and the lines "
                                 "after it are kept beneath it")
    ra.add_argument("--mark", choices=["question", "refused", "stalled", "lacked", "decision"],
                    help="a question asked, a step refused, a stall, something the ontology or Midway lacked, or a decision "
                         "(midway decide writes those)")
    rs.add_argument("--marks", action="store_true", help="only the marked lines: questions, refusals, stalls and gaps")
    rs.add_argument("--frame", action="store_true", help="only the frame and the criteria added to it: what a verifier reads")
    rs.add_argument("--times", action="store_true", help="how long the run and each stage took, from the lines' times")

    s = sub.add_parser("secret", help="keep secrets in the keychain, and copy shared ones from the organisation's store")
    s.add_argument("action", choices=["set", "check", "pull", "push"],
                   help="set or check one; pull the shared ones (or those named) into the keychain; push named ones to the shared store")
    s.add_argument("names", nargs="*")
    s.add_argument("--dry-run", action="store_true", help="for pull: list what is shared, reading no values")
    s.set_defaults(fn=secret)

    st = sub.add_parser("setup", help="open the setup page")
    st.add_argument("--no-open", action="store_true")
    st.set_defaults(fn=lambda a: __import__("midway.setup_server", fromlist=["serve"]).serve(open_browser=not a.no_open))

    sub.add_parser("discover", help="what this machine has: connectors, tools, repositories").set_defaults(
        fn=lambda a: print(json.dumps(__import__("midway.tools", fromlist=["discover"]).discover(), indent=2)))

    rp = sub.add_parser("repo", help="a repository's folder in the workspace, cloned the first time work needs it; "
                                     "with no repository, the workspace")
    rp.add_argument("repository", nargs="?", help="its id, name or code-host path")
    rp.add_argument("--to", help="for a repository this machine has no checkout of: the folder to clone into, relative to the workspace")
    rp.add_argument("--folders", action="store_true", help="every repository folder this machine has, to trust in the app at once")
    rp.set_defaults(fn=lambda a: print("\n".join(__import__("midway.repos", fromlist=["folders"]).folders()) or "No repository folder recorded.")
                    if a.folders else print(__import__("midway.repos", fromlist=["where"]).where(a.repository, a.to) if a.repository
                                            else __import__("midway.repos", fromlist=["workspace"]).workspace()))

    t = sub.add_parser("tool", help="which tool, and which way to reach it, for a capability")
    t.add_argument("capability", nargs="+")
    t.set_defaults(fn=lambda a: table(__import__("midway.tools", fromlist=["resolve"]).resolve(" ".join(a.capability))))

    a = sub.add_parser("approve", help="approve a merge request (GitLab) or pull request (GitHub) as a review account the ontology names")
    a.add_argument("project", help="group/project on GitLab, owner/repo on GitHub")
    a.add_argument("iid", help="the merge request's iid, or the pull request's number")
    a.add_argument("--as", dest="account", required=True, help="the review account, such as claude-review-bot")
    a.add_argument("--sha", required=True, help="the head you reviewed")
    a.set_defaults(fn=lambda a: __import__("midway.merges", fromlist=["approve"]).approve(a.project, a.iid, a.account, a.sha))

    for name, what in (("comment", "post a review's findings on a merge request or pull request as a review account "
                                    "the ontology names, on the head it reviewed"),
                       ("decline", "close a merge request or pull request that is behind its target, with a comment "
                                    "saying why, as a review account the ontology names")):
        r = sub.add_parser(name, help=what)
        r.add_argument("project", help="group/project on GitLab, owner/repo on GitHub")
        r.add_argument("iid", help="the merge request's iid, or the pull request's number")
        r.add_argument("--as", dest="account", required=True, help="the review account, one of its reviewers")
        r.add_argument("--sha", required=True, help="the head you reviewed")
        r.add_argument("--body-file", required=True, help="the comment, in Markdown; - reads it from standard input")
        r.set_defaults(fn=lambda a, name=name: getattr(__import__("midway.merges", fromlist=[name]), name)(
            a.project, a.iid, a.account, a.sha, a.body_file))

    rd = sub.add_parser("ready", help="whether a review of this head may be asked for: its pipeline, the automatic reviews and scans, "
                                      "and level with its target; a message asking a reviewer's session for one needs it first")
    rd.add_argument("project", help="group/project or owner/repo")
    rd.add_argument("iid", help="the merge request's or pull request's number")
    rd.add_argument("--sha", required=True, help="the commit to be reviewed")
    rd.add_argument("--except", dest="why", metavar="WHY", help="ask for the review anyway, for this reason, which is logged")
    rd.set_defaults(fn=lambda a: __import__("midway.merges", fromlist=["ready"]).ready(a.project, a.iid, a.sha, a.why))
    st = sub.add_parser("starts", help="the sessions due to start that the desktop app refused where they were asked for, which home "
                                       "makes in the principal's next turn")
    st.add_argument("action", nargs="?", choices=["list", "show", "drop"], default="list")
    st.add_argument("id", nargs="?", help="for show and drop: the entry's id, such as s-3")
    st.add_argument("--why", help="for drop: why the start is no longer needed, which is logged")
    st.set_defaults(fn=starts_command)
    m = sub.add_parser("merge", help="merge a clean merge request (GitLab) or pull request (GitHub) as the principal")
    m.add_argument("project", help="group/project on GitLab, owner/repo on GitHub")
    m.add_argument("iid", help="the merge request's iid, or the pull request's number")
    m.add_argument("--sha", required=True, help="the head that was reviewed and approved")
    m.set_defaults(fn=lambda a: __import__("midway.merges", fromlist=["merge"]).merge(a.project, a.iid, a.sha))

    dp = sub.add_parser("deploy", help="play one manual production deploy job of a release tag, when every guard the ontology sets passes")
    dp.add_argument("project", help="the project's path, such as group/project or owner/repo")
    dp.add_argument("job", help="the deploy job's id in the release's pipeline, not its name")
    dp.add_argument("--change", required=True, help="the change it runs under, such as CHG-1510")
    dp.set_defaults(fn=lambda a: __import__("midway.deploys", fromlist=["deploy"]).deploy(a.project, a.job, a.change))

    ch = sub.add_parser("change", help="read a change request, write its close-out fields, or close it as Completed or Failed")
    ch.add_argument("action", choices=["show", "record", "close"])
    ch.add_argument("change", help="the change's id, such as CHG-1510")
    ch.add_argument("--as", dest="status", choices=["Completed", "Failed"], help="how it closed")
    ch.add_argument("--reason", help="why it failed")
    ch.add_argument("--file", help="for record: a JSON file with the close-out fields the tool takes: its binding's RECORD_FIELDS, or by "
                                   "default implementation_record, validation, evidence and note")
    ch.set_defaults(fn=lambda a: __import__("midway.changes", fromlist=["main"]).main(a.action, a.change, a.status, a.reason, a.file))

    mr = sub.add_parser("mcp-run", help="start a local MCP connector with its secrets from the keychain (Claude Code runs this)")
    mr.add_argument("server")
    mr.set_defaults(fn=lambda a: __import__("midway.tools", fromlist=["mcp_run"]).mcp_run(a.server))

    c = sub.add_parser("connect", help="add the MCP connectors the ontology names that this machine lacks")
    c.add_argument("--scope", choices=["user", "project", "local"], default="user", help="project: only in this folder")
    c.set_defaults(fn=lambda a: print("\n".join(__import__("midway.tools", fromlist=["connect"]).connect(a.scope))))

    j = sub.add_parser("jobs", help="the refresh jobs that keep the ontology current")
    j.add_argument("action", choices=["list", "install", "run"])
    j.add_argument("job", nargs="?")
    j.set_defaults(fn=lambda a: __import__("midway.jobs", fromlist=["main"]).main(a.action, a.job))

    rt = sub.add_parser("routines", help="the scheduled routines this install depends on (the check-in watchdog, the restart "
                        "task, the refresh jobs, and its own from the ontology): which exist, and which are missing or stale")
    rt.add_argument("routines", nargs="?", choices=["list", "show", "install", "ran"], default="list",
                    help="list (the default); show <id>: its title, schedule and exact prompt; install: schedule the refresh "
                         "jobs, the routines the command line can make; ran <id>: a run's outcome, which a deadline is kept by")
    rt.add_argument("id", nargs="?")
    rt.add_argument("--outcome", help="with ran: what the run found or did, in a line")
    rt.add_argument("--check", action="store_true", help="fail when any routine is missing, stale or late")
    rt.add_argument("--jobs", choices=["local", "cloud", "off"],
                    help="with install: where the refresh jobs run, as the principal chose (recorded, so it is not asked again)")
    rt.set_defaults(fn=lambda a: __import__("midway.routines", fromlist=["main"]).main(a))

    r = sub.add_parser("journeys", help="run journeys as each persona")
    r.add_argument("--environment", default="test")
    r.add_argument("--persona")
    r.add_argument("--grep", help="only journeys with this tag")
    r.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="a setting passed to the suite for this run, such as a preview's address")
    r.set_defaults(fn=lambda a: __import__("midway.journeys", fromlist=["run"]).run(a.environment, a.persona, a.grep, dict(s.split("=", 1) for s in a.set)))

    w = sub.add_parser("walk", help="walk the applications as each persona: the screens that exist, and who reaches each")
    w.add_argument("--environment", default="test")
    w.add_argument("--persona")
    w.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="a setting passed to the suite, such as MIDWAY_WALK_APPS=crm")
    w.set_defaults(fn=lambda a: __import__("midway.journeys", fromlist=["walk"]).walk(a.environment, a.persona, dict(s.split("=", 1) for s in a.set)))

    up = sub.add_parser("update", help="take the newer Midway the marketplace it was installed from offers, through "
                        "`claude plugin update`; it loads on /reload-plugins or in a new session")
    up.add_argument("--skip", action="store_true", help="do not offer the version waiting now again")
    up.set_defaults(fn=lambda a: __import__("midway.updates", fromlist=["main"]).main(a.skip))

    ln = sub.add_parser("launcher", help="the stable `midway` connectors, jobs and your shell run; where it is and what it runs")
    ln.add_argument("--pin", metavar="CHECKOUT", help="run this Midway checkout instead of the installed plugin (for developing Midway)")
    ln.add_argument("--unpin", action="store_true", help="run the installed plugin again")
    ln.add_argument("--link", action="store_true", help="put `midway` on your PATH through ~/.local/bin")
    ln.set_defaults(fn=lambda a: __import__("midway.launcher", fromlist=["main"]).main(a.pin, a.unpin, a.link))
    sub.add_parser("root", help="the plugin folder this command runs from").set_defaults(fn=lambda a: print(ROOT))

    cp = sub.add_parser("compact-hook", help="the compaction hooks: before, what the summary must keep; after, the open work "
                                             "(the hooks; read the event on stdin)")
    cp.add_argument("when", choices=("before", "after"))
    cp.set_defaults(fn=lambda a: __import__("midway.restart", fromlist=["compact_hook"]).compact_hook(a.when))
    rst = sub.add_parser("restart", help="clear the home session and make sure it comes back: the hand-over, the state "
                                         "file the restart task reads, and that task's prompt").add_subparsers(dest="restart", required=True)
    ho = rst.add_parser("handover", help="write the hand-over: what only home knows on stdin, the rest from its transcript, threads and log")
    ar = rst.add_parser("arm", help="write ARMED to the state file and print the time to fire the restart task at")
    ar.add_argument("--ahead", type=int, default=20, help="seconds ahead (default 20)")
    rr = rst.add_parser("running", help="write RUNNING to the state file: home's first step after a clear; names the hand-over")
    ck = rst.add_parser("check", help="RESTARTED once home has written RUNNING since the arming, else PENDING")
    ck.add_argument("--wait", type=int, default=0, help="seconds to wait for RESTARTED (default 0)")
    tk = rst.add_parser("task", help="the restart task's prompt, filled in for this install")
    tk.add_argument("--home", required=True, help="home's session id (local_...)")
    for parser in (ho, ar, rr, ck, tk):
        parser.set_defaults(fn=lambda a: __import__("midway.restart", fromlist=["main"]).main(a))
    wd = sub.add_parser("watchdog", help="whether the home session has stalled, and the hourly watchdog task's prompt"
                        ).add_subparsers(dest="watchdog", required=True)
    wc = wd.add_parser("check", help="OK, or WAKE with the reason: a restart not picked up, or check-ins stopped while work is open")
    wc.add_argument("--now", help=argparse.SUPPRESS)
    wt = wd.add_parser("task", help="the watchdog task's prompt, filled in for this install")
    for parser in (wc, wt):
        parser.set_defaults(fn=lambda a: __import__("midway.restart", fromlist=["watchdog"]).watchdog(a))

    pm = sub.add_parser("permissions", help="the Claude Code permission entries the principal's rules permit (mw:permits): shown, "
                                            "or added to Claude Code's settings by the principal with --apply")
    pm.add_argument("--apply", action="store_true", help="add them, with a dated backup (the principal, in their own terminal)")
    pm.add_argument("--settings", help="another settings file (default ~/.claude/settings.json)")
    pm.set_defaults(fn=lambda a: __import__("midway.permissions", fromlist=["main"]).main(a))

    d = sub.add_parser("diagram", help="draw the architecture and the ontology")
    d.add_argument("--out", help="where to write the page (default: midway.html in the Midway home)")
    d.set_defaults(fn=lambda a: __import__("midway.diagram", fromlist=["build"]).build(a.out))

    args = p.parse_args()
    args.fn(args)
