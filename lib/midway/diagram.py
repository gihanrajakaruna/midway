"""Draw what is built: the ontology's class diagram from the OWL schema, the install's graph, and the code map.

The page holds the install's facts, so it is written to the Midway home, never into the plugin's own folder."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .home import HOME, ROOT
from .ontology import Ontology

SCHEMA = "GRAPH g:schema { %s }"


def class_diagram(o: Ontology) -> str:
    """A Mermaid class diagram generated from the schema: classes, sub-classes and object properties."""
    local = lambda t: t.split(":", 1)[1]  # noqa: E731
    lines = ["classDiagram", "  direction LR"]
    attrs = o.select(f"SELECT ?c ?p WHERE {{ {SCHEMA % '?p a owl:DatatypeProperty ; rdfs:domain ?c'} }} ORDER BY ?p")
    for c in o.select(f"SELECT ?c WHERE {{ {SCHEMA % '?c a owl:Class'} FILTER(STRSTARTS(STR(?c), 'urn:midway:')) }}"):
        members = [f"    +{local(a['p'])}" for a in attrs if a["c"] == c["c"]]
        lines += [f"  class {local(c['c'])} {{"] + members + ["  }"] if members else [f"  class {local(c['c'])}"]
    for s in o.select(f"SELECT ?c ?d WHERE {{ {SCHEMA % '?c rdfs:subClassOf ?d'} FILTER(STRSTARTS(STR(?d), 'urn:midway:')) }}"):
        lines.append(f"  {local(s['d'])} <|-- {local(s['c'])}")
    links = o.select(f"""SELECT ?a ?b ?p WHERE {{ {SCHEMA % '?p a owl:ObjectProperty ; rdfs:domain ?a ; rdfs:range ?b'}
        FILTER(STRSTARTS(STR(?a), 'urn:midway:') && STRSTARTS(STR(?b), 'urn:midway:')) }}""")
    lines += [f"  {local(r['a'])} --> {local(r['b'])} : {local(r['p'])}" for r in links]
    return "\n".join(lines)


def code_map() -> list[dict]:
    files = sorted(p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
                   and p.suffix in {".py", ".ttl", ".rq", ".md", ".html", ".js", ".css", ".json"} and "templates" not in p.parts)
    return [{"file": str(p.relative_to(ROOT)), "lines": len(p.read_text().splitlines())} for p in files]


def build(out: str | None = None):
    o = Ontology()
    who = (o.run("principal") or [{}])[0]
    data = {
        "classes": class_diagram(o),
        "graph": o.graph(),
        "stats": o.stats(),
        "triples": o.select("SELECT (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } FILTER(?g NOT IN (g:schema, g:inferred)) }")[0]["n"],
        "files": code_map(),
        "install": {"principal": who.get("principalName", ""), "orchestrator": who.get("orchestratorName", ""),
                    "organisation": who.get("organisationName", "")},
        "date": date.today().strftime("%-d %B %Y"),
    }
    page = (ROOT / "templates" / "diagram.html").read_text()
    page = page.replace("{{CLASS_DIAGRAM}}", data["classes"]).replace("/*DATA*/null", json.dumps(data))
    target = Path(out).expanduser() if out else HOME / "midway.html"
    if target.suffix != ".html":
        target = target / "midway.html"
    if target.resolve().is_relative_to(ROOT.resolve()):
        raise SystemExit("The page holds this install's facts, so it is never written into Midway's own folder.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page)
    print(f"Wrote {target} ({len(data['graph']['nodes'])} things, {data['triples']} facts).")
