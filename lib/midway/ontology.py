"""The ontology: Midway's OWL schema plus an organisation's facts, in an RDF store queried with SPARQL.

Facts live in named graphs, one per source (interview, wiki, code, application, ...). The store is
loaded from ~/.midway/ontology.trig, which is written back after every change and kept in git, and from the
organisation's shared knowledge (org.py): those graphs are read-only here.

The two are kept apart: what is personal (the principal, their orchestrator, how they work) is only ever in the
install's own store, and what the business knows is only ever in the organisation's repository. Queries read both
together, or one of them with a scope.
"""
from __future__ import annotations

import fcntl
import re
import subprocess
from datetime import datetime, timezone

import pyoxigraph as ox

from . import org
from .home import HOME, ROOT

SCHEMA = ROOT / "ontology" / "midway.ttl"
SHAPES = ROOT / "ontology" / "shapes.ttl"
QUERIES = ROOT / "ontology" / "queries"
SCOPES = ("personal", "business")
DATA = HOME / "ontology.trig"

NS = {
    "mw": "urn:midway:", "id": "urn:midway:id:", "g": "urn:midway:graph:",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#", "xsd": "http://www.w3.org/2001/XMLSchema#",
    "skos": "http://www.w3.org/2004/02/skos/core#", "prov": "http://www.w3.org/ns/prov#",
    "org": "http://www.w3.org/ns/org#", "foaf": "http://xmlns.com/foaf/0.1/",
    "doap": "http://usefulinc.com/ns/doap#", "dcterms": "http://purl.org/dc/terms/",
}
SPARQL_PREFIXES = "".join(f"PREFIX {p}: <{u}>\n" for p, u in NS.items())
TURTLE_PREFIXES = "".join(f"@prefix {p}: <{u}> .\n" for p, u in NS.items())

# OWL RL rules Midway materialises: sub-properties, symmetric, inverse and transitive properties, sub-classes;
# and a rule that a newer one supersedes is retired.
RULES = [
    "CONSTRUCT { ?s ?q ?o } WHERE { ?p rdfs:subPropertyOf+ ?q . ?s ?p ?o }",
    "CONSTRUCT { ?o ?p ?s } WHERE { ?p a owl:SymmetricProperty . ?s ?p ?o }",
    "CONSTRUCT { ?o ?q ?s } WHERE { { ?p owl:inverseOf ?q } UNION { ?q owl:inverseOf ?p } ?s ?p ?o }",
    "CONSTRUCT { ?x a ?d } WHERE { ?x a ?c . ?c rdfs:subClassOf+ ?d }",
    "CONSTRUCT { ?old mw:retired true } WHERE { ?new mw:supersedes ?old }",
]


def graph(name: str) -> ox.NamedNode:
    return ox.NamedNode(NS["g"] + name)


def mint(kind: str, label: str) -> str:
    """A stable IRI for a new thing, such as urn:midway:id:person-sam-taylor."""
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    return f"{NS['id']}{kind.lower()}-{slug}"


def short(term) -> str:
    """A term as text, with known namespaces shortened."""
    if term is None:
        return ""
    text = term.value
    if isinstance(term, ox.NamedNode):
        for prefix, uri in sorted(NS.items(), key=lambda kv: -len(kv[1])):
            if text.startswith(uri):
                return f"{prefix}:{text[len(uri):]}"
    return text


def expand(name: str) -> str:
    """A prefixed name, such as mw:Tracker or id:lesson-x, as its full IRI; anything else as it is."""
    return next((uri + name[len(p) + 1:] for p, uri in NS.items() if name.startswith(p + ":")), name)


def iri(word: str) -> str:
    """A thing's IRI from `id:<name>`, `<name>`, a prefixed name such as `mw:Tracker`, a full urn or any other full IRI
    (one written under another namespace): how every command reads the thing it is given."""
    word = word.strip().removeprefix("<").removesuffix(">")
    if word.startswith("urn:") or "://" in word:
        return word
    full = expand(word)
    return full if full != word else NS["id"] + word


def literal(text: str) -> str:
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


class Ontology:
    SCHEMA_G, INFERRED_G = graph("schema"), graph("inferred")

    def __init__(self, scope: str | None = None):
        """Everything the install knows, or only what is personal or what is the business's (to read, not to save)."""
        if scope not in (None, *SCOPES):
            raise ValueError(f"A scope is one of: {', '.join(SCOPES)}.")
        self.scope = scope
        self.store = ox.Store()
        self.store.load(path=str(SCHEMA), format=ox.RdfFormat.TURTLE, to_graph=self.SCHEMA_G)
        # the organisation's graphs, never saved here
        # the commit the shared graphs are read at, read first: a pull while they load leaves them newer, never older
        self.org_head = "" if scope == "personal" else org.head()
        self.shared = set() if scope == "personal" else org.load(self.store, TURTLE_PREFIXES, graph)
        if DATA.exists():
            self.store.load(path=str(DATA), format=ox.RdfFormat.TRIG)
        self.fenced = org.fence(self.store, self.shared, graph)
        org.unscope(self.store, graph)
        if scope:
            for name in self.graph_names():
                if org.personal(name) != (scope == "personal"):
                    self.store.remove_graph(graph(name))
        self.changed: set | None = set()  # the graphs this process changed; None means any of them
        self.reason()

    # ----- reading -----

    def query(self, sparql: str):
        return self.store.query(SPARQL_PREFIXES + sparql, use_default_graph_as_union=True)

    def select(self, sparql: str) -> list[dict]:
        rows = self.query(sparql)
        names = [v.value for v in rows.variables]
        return [{n: short(row[n]) for n in names} for row in rows]

    def run(self, query: str, **params) -> list[dict]:
        """Run a named query from ontology/queries, filling $param placeholders with literals."""
        text = (QUERIES / f"{query}.rq").read_text()
        for key, value in params.items():
            text = text.replace(f"${key}", literal(value))
        return self.select(text)

    def graph_names(self) -> list[str]:
        return sorted(g.value[len(NS["g"]):] for g in self.store.named_graphs()
                      if g.value.startswith(NS["g"]) and g not in (self.SCHEMA_G, self.INFERRED_G))

    def named_queries(self) -> dict[str, str]:
        return {p.stem: p.read_text().splitlines()[0].lstrip("# ") for p in sorted(QUERIES.glob("*.rq"))}

    # ----- writing -----

    def add(self, turtle: str, source: str, replace: bool = False) -> str:
        """Add Turtle to a source's graph; replace swaps the whole graph, as a refresh does. A shared graph is the
        organisation's, so its facts are held in held-<graph> until they are shared; the graph written is returned.
        So is a fact for any other business graph once there is a business repository: only a whole graph that a job
        replaces on an install that does not maintain the repository stays here, as that install's own working copy."""
        if graph(source) in self.shared or (not replace and org.joined() and org.business(source)):
            source = org.HELD + source
        g = graph(source)
        if replace:
            self.store.clear_graph(g)
        triples = list(ox.parse(TURTLE_PREFIXES + turtle, format=ox.RdfFormat.TURTLE))
        self.store.extend([ox.Quad(t.subject, t.predicate, t.object, g) for t in triples])
        if not replace:  # a new rule is dated, so its age can be asked; a refresh dates its facts from their sources
            created, statement = ox.NamedNode(NS["dcterms"] + "created"), ox.NamedNode(NS["mw"] + "statement")
            today = ox.Literal(datetime.now(timezone.utc).date().isoformat(), datatype=ox.NamedNode(NS["xsd"] + "date"))
            for rule in {t.subject for t in triples if t.predicate == statement}:
                if next(iter(self.store.quads_for_pattern(rule, created, None)), None) is None:
                    self.store.add(ox.Quad(rule, created, today, g))
        # Provenance: when each source's graph last changed, in the meta graph.
        meta, when = graph("meta"), ox.NamedNode(NS["prov"] + "generatedAtTime")
        for quad in list(self.store.quads_for_pattern(g, when, None, meta)):
            self.store.remove(quad)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.store.add(ox.Quad(g, when, ox.Literal(stamp, datatype=ox.NamedNode(NS["xsd"] + "dateTime")), meta))
        if self.changed is not None:
            self.changed.add(g)
        self.reason()
        return source

    def forget_shared(self, *prefixes: str) -> int:
        """Drop held facts that the organisation's shared graphs now have; how many went."""
        gone = 0
        for name in self.graph_names():
            if name.startswith(prefixes):
                g = graph(name)
                for q in list(self.store.quads_for_pattern(None, None, None, g)):
                    if any(next(iter(self.store.quads_for_pattern(q.subject, q.predicate, q.object, s)), None) for s in self.shared):
                        self.store.remove(q)
                        gone += 1
                        if self.changed is not None:
                            self.changed.add(g)
        if gone:
            self.reason()
        return gone

    def remove(self, iri: str):
        """Remove everything said about a thing, in every graph."""
        node = ox.NamedNode(iri)
        for quad in list(self.store.quads_for_pattern(node, None, None)) + list(self.store.quads_for_pattern(None, None, node)):
            self.store.remove(quad)
            if self.changed is not None:
                self.changed.add(quad.graph_name)
        self.reason()

    def update(self, sparql: str, graphs: set | None = None):
        """Run a SPARQL update. Name the graphs it touches, so the next save writes only those; without them it
        may touch any graph, so the next save writes them all."""
        self.store.update(SPARQL_PREFIXES + sparql)
        if graphs is None:
            self.changed = None
        elif self.changed is not None:
            self.changed |= {graph(g) for g in graphs}
        self.reason()

    def reason(self):
        self.store.clear_graph(self.INFERRED_G)
        transitive = [r["p"] for r in self.select("SELECT ?p WHERE { ?p a owl:TransitiveProperty }")]
        rules = RULES + [f"CONSTRUCT {{ ?s {p} ?o }} WHERE {{ ?s {p}+ ?o }}" for p in transitive]
        for _ in range(10):  # until nothing new follows, so one rule's results feed the next however long the chain
            before = len(self.store)
            for rule in rules:
                self.store.extend([ox.Quad(t.subject, t.predicate, t.object, self.INFERRED_G) for t in self.query(rule)])
            if len(self.store) == before:
                break

    def save(self, message: str):
        """Merge the graphs this process changed into ontology.trig, so writers at the same time keep each
        other's work, and commit it to the home's git history."""
        if self.scope:
            raise ValueError(f"Only the {self.scope} facts are loaded, so this cannot be saved.")
        HOME.mkdir(parents=True, exist_ok=True)
        with open(HOME / ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            facts = self.store
            if self.changed is not None and DATA.exists():
                facts = ox.Store()
                facts.load(path=str(DATA), format=ox.RdfFormat.TRIG)
                meta, when = graph("meta"), ox.NamedNode(NS["prov"] + "generatedAtTime")
                for g in self.changed:
                    for q in list(facts.quads_for_pattern(None, None, None, g)) + list(facts.quads_for_pattern(g, when, None, meta)):
                        facts.remove(q)
                    facts.extend(list(self.store.quads_for_pattern(None, None, None, g)) + list(self.store.quads_for_pattern(g, when, None, meta)))
            skip, meta = {self.SCHEMA_G, self.INFERRED_G} | self.shared, graph("meta")
            quads = sorted((q for q in facts if q.graph_name not in skip and not (q.graph_name == meta and q.subject in self.shared)),
                           key=lambda q: str(q))
            ox.serialize(quads, output=str(DATA), format=ox.RdfFormat.TRIG, prefixes={k: v for k, v in NS.items() if k != "g"})
            if not (HOME / ".git").exists():
                subprocess.run(["git", "init", "-q"], cwd=HOME)
                (HOME / ".gitignore").write_text(".lock\ncache/\nwork/\norg/\nbin/\nrestart/handover.md*\n")
            subprocess.run(["git", "add", "-A"], cwd=HOME)
            subprocess.run(["git", "commit", "-qm", message], cwd=HOME, capture_output=True)
        personal = self.changed is None or bool(self.changed & {graph("principal"), graph("install")})
        self.changed = set()
        if personal:  # the rule hook reads the principal's rules from a cache: bring it up to date with every write
            try:
                from . import rules
                rules.compile(self)
            except Exception:  # noqa: BLE001 - the write is saved; session start compiles again
                pass

    # ----- checking -----

    def validate(self) -> tuple[bool, str]:
        """Check every fact against the SHACL shapes."""
        import pyshacl
        import rdflib

        triples = self.query("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }")
        data = rdflib.Graph().parse(data=ox.serialize(triples, format=ox.RdfFormat.N_TRIPLES).decode(), format="nt")
        conforms, _, text = pyshacl.validate(data, shacl_graph=str(SHAPES), inference="none")
        return conforms, text

    def graph(self, limit: int = 1500) -> dict:
        """Named things and the links between them, as asserted (not inferred), for drawing."""
        asserted = "GRAPH ?g { %s } FILTER(?g NOT IN (g:schema, g:inferred))"
        nodes = self.select(f"""SELECT ?id (SAMPLE(?l) AS ?label) (SAMPLE(?c) AS ?class) WHERE {{ {asserted % '?id a ?c'}
            ?id rdfs:label ?l . FILTER(STRSTARTS(STR(?c), "urn:midway:")) }} GROUP BY ?id LIMIT {limit}""")
        keep = {n["id"] for n in nodes}
        edges = self.select(f"""SELECT ?from ?to ?label WHERE {{ {asserted % '?from ?p ?to'}
            ?p a owl:ObjectProperty ; rdfs:label ?label . ?to rdfs:label ?l }}""")
        return {"nodes": nodes, "edges": [e for e in edges if e["from"] in keep and e["to"] in keep]}

    def unread(self, triples: list | None = None) -> dict[str, list[str]]:
        """Predicates and kinds that no query of Midway's reads, in the given triples or, with none given, in every graph
        but the schema and the derived one. "lookalike": a term outside every namespace Midway knows whose name is one of
        Midway's own, such as https://example.org/ontology#statement for mw:statement. Written with the wrong prefix, it
        matches nothing, so a rule written that way is never loaded, at session start or by any query. "unknown": a term
        under Midway's namespace that the schema does not define, which Midway's own queries do not read either. A namespace
        counts as a lookalike when it names Midway or gives something a statement: another vocabulary's terms (schema.org's
        email, say) are its own."""
        if triples is None:
            rows = self.query("""SELECT ?g ?term (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o }
                FILTER(?g NOT IN (g:schema, g:inferred)) BIND(IF(?p = rdf:type, ?o, ?p) AS ?term) FILTER(isIRI(?term))
                } GROUP BY ?g ?term""")
            counts = [(short(r["g"]).removeprefix("g:"), r["term"].value, int(r["n"].value)) for r in rows]
        else:
            seen: dict = {}
            for t in triples:
                term = t.object if t.predicate.value == NS["rdf"] + "type" else t.predicate
                if isinstance(term, ox.NamedNode):
                    seen[term.value] = seen.get(term.value, 0) + 1
            counts = [("", term, n) for term, n in seen.items()]
        defined = {s.value for s, in self.query("SELECT DISTINCT ?s WHERE { GRAPH g:schema { ?s ?p ?o } FILTER(isIRI(?s)) }")}
        mine = {term[len(NS["mw"]):]: term for term in defined if term.startswith(NS["mw"]) and ":" not in term[len(NS["mw"]):]}
        def split(term: str) -> tuple[str, str]:
            name = re.split(r"[#/:]", term.rstrip("/#"))[-1]
            return term[: len(term.rstrip("/#")) - len(name)], name

        foreign = [t for _, t, _ in counts if not t.startswith(tuple(NS.values()))]
        # A namespace stands in for Midway's when it names Midway or gives a rule its statement, as only Midway's rules have;
        # another vocabulary that shares a word with Midway's (schema.org's email) is its own.
        posing = {split(t)[0] for t in foreign if "midway" in split(t)[0].lower() or split(t)[1] == "statement"}
        found: dict[str, list[str]] = {"lookalike": [], "unknown": []}
        for g, term, n in sorted(counts):
            where = f" in {g}" if g else ""
            facts = f"{n} fact{'s' * (n != 1)}"
            if term.startswith(NS["mw"]):
                if term not in defined:
                    found["unknown"].append(f"{short(ox.NamedNode(term))}{where} ({facts}): the schema does not define it")
            elif term in foreign and split(term)[0] in posing and split(term)[1] in mine:
                found["lookalike"].append(f"{term}{where} ({facts}): Midway reads mw:{split(term)[1]}, so nothing reads this")
        return found

    def unread_entries(self) -> int:
        """How many entries use a lookalike term, so that session start can say none of them is loaded."""
        terms = [line.split(" ", 1)[0] for line in self.unread()["lookalike"]]
        if not terms:
            return 0
        values = " ".join(f"<{t}>" for t in dict.fromkeys(terms))
        rows = self.select(f"""SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE {{ GRAPH ?g {{ {{ ?s ?t ?o }} UNION {{ ?s a ?t }} }}
            VALUES ?t {{ {values} }} FILTER(?g NOT IN (g:schema, g:inferred)) }}""")
        return int(rows[0]["n"]) if rows else 0

    def stats(self) -> list[dict]:
        """How many things of each kind the install knows, each counted once by its narrowest kind; the schema's own
        entries (such as the capabilities) and retired things are left out."""
        return self.select("""SELECT ?class (COUNT(DISTINCT ?x) AS ?things) WHERE {
            ?x a ?class . ?class a owl:Class . FILTER(STRSTARTS(STR(?class), "urn:midway:"))
            FILTER NOT EXISTS { ?x a ?narrower . ?narrower rdfs:subClassOf+ ?class . FILTER(?narrower != ?class) }
            FILTER NOT EXISTS { GRAPH g:schema { ?x a ?any } } FILTER NOT EXISTS { ?x mw:retired true }
        } GROUP BY ?class ORDER BY DESC(?things) ?class""")

    def graph_of(self, iri: str) -> list[str]:
        """The graphs that say anything about a thing, as its subject."""
        node = ox.NamedNode(iri)
        return sorted({q.graph_name.value[len(NS["g"]):] for q in self.store.quads_for_pattern(node, None, None)
                       if isinstance(q.graph_name, ox.NamedNode) and q.graph_name.value.startswith(NS["g"])
                       and q.graph_name not in (self.SCHEMA_G, self.INFERRED_G) and q.graph_name != graph("meta")})
