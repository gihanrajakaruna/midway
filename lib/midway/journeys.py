"""Run the journey suite as each persona, signing in from the keychain, and keep a persona-by-journey grid."""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .home import HOME
from .ontology import Ontology

ACCOUNTS = """
SELECT DISTINCT ?p ?persona ?username ?secretRef ?production ?e ?environment ?tier ?envCode ?s ?suite ?path ?command ?signIn ?userVar ?passVar ?envVar ?checks ?walk WHERE {
  ?p a mw:Persona ; rdfs:label ?persona ; mw:hasAccount ?a .
  ?a mw:username ?username ; mw:secretRef ?secretRef ; mw:forEnvironment ?e .
  ?e rdfs:label ?environment . OPTIONAL { ?e mw:tier ?tier } OPTIONAL { ?e mw:code ?envCode } OPTIONAL { ?a mw:approvedForProduction ?production }
  ?p mw:mayRun|mw:mustBeRefused ?j . ?j mw:testedBy ?s . ?s rdfs:label ?suite ; mw:path ?path ; mw:command ?command .
  OPTIONAL { ?s mw:signInCommand ?signIn } OPTIONAL { ?s mw:usernameVar ?userVar }
  OPTIONAL { ?s mw:passwordVar ?passVar } OPTIONAL { ?s mw:environmentVar ?envVar } OPTIONAL { ?s mw:checksRefusal ?checks }
  OPTIONAL { ?s mw:walkCommand ?walk }
}
"""
# The other personas a journey (or every journey of a suite) signs in as beside the persona running it, with their accounts.
COMPANIONS = """
SELECT DISTINCT ?s ?tag ?e ?companion ?username ?secretRef ?production WHERE {
  { ?j mw:needsPersona ?c ; mw:tag ?tag ; mw:testedBy ?s } UNION { ?s a mw:JourneySuite ; mw:needsPersona ?c }
  ?c rdfs:label ?companion ; mw:hasAccount ?a . ?a mw:username ?username ; mw:secretRef ?secretRef ; mw:forEnvironment ?e .
  OPTIONAL { ?a mw:approvedForProduction ?production }
}
"""
# Each persona's journeys by tag: the ones it may run, and the ones it must be refused.
JOURNEYS = """
SELECT ?persona ?tag ?refused WHERE { ?p a mw:Persona ; rdfs:label ?persona .
  { ?p mw:mayRun ?j BIND("no" AS ?refused) } UNION { ?p mw:mustBeRefused ?j BIND("yes" AS ?refused) } ?j mw:tag ?tag }
"""


def credential(ref: str) -> str | None:
    """A secret named by the ontology (env:NAME or NAME): from the environment, the keychain, or the organisation's
    shared store (secrets.get). Never printed."""
    from .secrets import get
    return get(ref[4:] if ref.startswith("env:") else ref)


def results(report: dict) -> dict[str, tuple[str, str]]:
    """Journey code (J01...) to (passed or failed, the failing test and why, with its screenshot), from Playwright's JSON report.
    Pages the suite reports in a "visited" attachment are collected in VISITED, by journey code."""
    out = {}
    VISITED.clear()

    def walk(suite):
        for spec in suite.get("specs", []):
            code = re.search(r"\bJ\d\d\b", spec.get("file", "") + " " + spec.get("title", ""))
            for r in (r for t in spec.get("tests", []) for r in t.get("results", [])) if code else []:
                for a in r.get("attachments", []):
                    if a.get("name") == "visited" and a.get("body"):
                        VISITED.setdefault(code[0], set()).update(json.loads(base64.b64decode(a["body"])))
                if r["status"] in ("passed", "skipped"):
                    out.setdefault(code[0], ("passed", ""))
                    continue
                message = re.sub(r"\x1b\[[0-9;]*m", "", (r.get("error") or {}).get("message", r["status"])).strip()
                shot = next((a["path"] for a in r.get("attachments", []) if a.get("contentType", "").startswith("image/") and a.get("path")), "")
                out[code[0]] = ("failed", f"{spec.get('title')}: {message.splitlines()[0][:200] if message else r['status']}"
                                + (f" (screenshot {shot})" if shot else ""))
        for child in suite.get("suites", []):
            walk(child)

    for suite in report.get("suites", []):
        walk(suite)
    return out


def variable_stem(persona: str) -> str:
    """The start of a companion persona's variable names: its label in capitals, each run of other characters an
    underscore, so "Group A Head Office" gives GROUP_A_HEAD_OFFICE_USERNAME and GROUP_A_HEAD_OFFICE_PASSWORD."""
    return re.sub(r"[^A-Z0-9]+", "_", persona.upper()).strip("_")


def companions(row: dict, rows: list[dict], tags: list[str], grep: str | None, own: set[str]) -> tuple[dict, dict]:
    """The sign-ins of the other personas the journeys run for this row need (mw:needsPersona), on the row's environment:
    their variables for the suite, and the journeys left out because one of them cannot be given, with why.
    Values are never printed."""
    if grep:
        try:
            tags = [t for t in tags if re.search(grep, t)]
        except re.error:
            pass
    needed: dict[str, tuple[dict, set]] = {}
    for c in rows:
        if c["s"] == row["s"] and c["e"] == row["e"] and (not c.get("tag") or c["tag"] in tags):
            needed.setdefault(c["companion"], (c, set()))[1].update([c["tag"]] if c.get("tag") else tags)
    variables, left_out = {}, {}
    for name, (c, needs) in needed.items():
        stem = variable_stem(name)
        names = (f"{stem}_USERNAME", f"{stem}_PASSWORD")
        why = ""
        if row.get("tier") == "production" and c.get("production") != "true":
            why = f"{name} is not approved for production"
        elif own & set(names):
            why = f"{name}'s variables would replace the persona's own"
        else:
            username = credential(c["username"]) if c["username"].startswith("env:") else c["username"]
            password = credential(c["secretRef"])
            if username and password:
                variables.update(zip(names, (username, password)))
                continue
            why = f"no password in the keychain for {name}"
        for t in needs:
            left_out[t] = why
    return variables, left_out


VISITED: dict[str, set] = {}
SCREENS = "SELECT ?screen ?path ?system WHERE { ?screen a mw:Screen ; mw:path ?path ; mw:inSystem ?s . ?s rdfs:label ?system }"


def screens_for(urls: set, screens: list[dict]) -> set:
    """Screens a journey visited: the route's first part matches the screen's, in the app the host names."""
    found = set()
    for url in urls:
        u = urlparse(url)
        app, route = (u.hostname or "").split(".")[0], u.fragment if u.fragment.startswith("/") else u.path
        first = route.strip("/").split("/")[0]
        found |= {s["screen"] for s in screens if first and app and s["system"].lower().startswith(app)
                  and s["path"].lstrip("#").strip("/").split("/")[0] == first}
    return found


def record_visits(o: Ontology, visits: dict[str, set]):
    """Keep, per journey, the screens its latest run visited, so a change runs only the journeys that touch it."""
    journeys = {r["code"]: r["j"] for r in o.select("SELECT ?j ?code WHERE { ?j a mw:Journey ; mw:code ?code }")}
    lines = []
    for code, screens in visits.items():
        if code in journeys and screens:
            o.update(f"DELETE WHERE {{ GRAPH g:journey-visits {{ {journeys[code]} mw:visits ?s }} }}", {"journey-visits"})
            lines += [f"{journeys[code]} mw:visits {s} ." for s in sorted(screens)]
    if lines:
        o.add("\n".join(lines), "journey-visits")
        o.save("Screens each journey visited, from a journeys run")
        from . import org
        note = org.refresh_shared(o, "journey-visits")
        if note:
            print(note)


def run(environment: str = "test", persona: str | None = None, grep: str | None = None, settings: dict | None = None):
    o = Ontology()
    grid, rows, tags = {}, o.select(ACCOUNTS), {}
    for t in o.select(JOURNEYS):
        tags.setdefault(t["persona"], {})[t["tag"]] = t["refused"] == "yes"
    known = {r["code"]: r["why"] for r in o.select("SELECT ?code ?why WHERE { ?j mw:code ?code ; mw:knownFailing ?why }")}
    screens, visits, companion_rows = o.select(SCREENS), {}, o.select(COMPANIONS)
    rows = [r for r in rows if environment.lower() in (r.get("tier", "").lower(), r["environment"].lower())]
    rows = [r for r in rows if not persona or persona.lower() in r["persona"].lower()]
    if not rows:
        print(f"No persona has an account on {environment}.")
    for r in rows:
        if r.get("tier") == "production" and r.get("production") != "true":
            grid[r["persona"]] = "skipped: not approved for production"
            continue
        username = credential(r["username"]) if r["username"].startswith("env:") else r["username"]
        password = credential(r["secretRef"])
        if not (username and password):
            grid[r["persona"]] = "skipped: no password in the keychain"
            continue
        # A refusal counts only when the suite proves it; otherwise it shows as not checked, never as passed.
        mine = tags.get(r["persona"], {})
        refused, proves = [t for t, no in mine.items() if no], r.get("checks") == "true"
        wanted = [t for t, no in mine.items() if not no] + (refused if proves else [])
        outcome = {} if proves else {t.lstrip("@"): "not checked: the suite can't prove a refusal yet" for t in refused}
        own = {r.get("userVar", "MIDWAY_USERNAME"): username, r.get("passVar", "MIDWAY_PASSWORD"): password,
               r.get("envVar", "MIDWAY_ENVIRONMENT"): r.get("envCode") or r.get("tier") or environment,
               "MIDWAY_PERSONA": r["persona"], "MIDWAY_REFUSED": " ".join(refused), **(settings or {})}
        # Another persona a journey signs in as beside this one goes to the journeys command only, for this run only.
        others, left_out = companions(r, companion_rows, wanted, grep, set(own))
        for t, why in left_out.items():
            outcome[t.lstrip("@")] = f"skipped: {why}"
        wanted = [t for t in wanted if t not in left_out]
        if not wanted:
            grid[r["persona"]] = outcome
            continue
        env = {**os.environ, **own}
        cwd = Path(r["path"]).expanduser()
        print(f"{r['persona']}: signing in and running {r['suite']} on {r['environment']} ...")
        if r.get("signIn") and subprocess.run(shlex.split(r["signIn"]), cwd=cwd, env=env).returncode:
            grid[r["persona"]] = "failed: sign-in"  # one attempt only, so the account never locks
            continue
        cmd = shlex.split(r["command"]) + ["--grep", grep or "|".join(wanted)] + (["--grep-invert", "|".join(left_out)] if left_out else [])
        done = subprocess.run(cmd, cwd=cwd, env={**env, **others}, capture_output=True, text=True)
        try:
            for code, (status, why) in results(json.loads(done.stdout)).items():
                visits.setdefault(code, set()).update(screens_for(VISITED.get(code, set()), screens))
                if "@" + code in refused:
                    outcome[code] = "refused" if status == "passed" else f"FAIL: not refused. {why}"
                elif status == "passed":
                    outcome[code] = "ok"
                else:  # a journey already known to fail is reported, not counted against the change
                    outcome[code] = (f"FAIL (known: {known[code]}). " if code in known else "FAIL. ") + why
            grid[r["persona"]] = outcome
        except json.JSONDecodeError:
            grid[r["persona"]] = "failed: no report (" + (done.stderr.strip().splitlines() or ["no output"])[-1][:120] + ")"

    record_visits(o, visits)
    runs = HOME / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"journeys-{environment}-{datetime.now():%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(grid, indent=2))
    for name, outcome in grid.items():
        line = outcome if isinstance(outcome, str) else ", ".join(f"{j} {s}" for j, s in sorted(outcome.items()))
        print(f"{name}: {line}")
    print(f"Grid saved to {path}")
    return grid


def walk(environment: str = "test", persona: str | None = None, settings: dict | None = None):
    """The application walk: each persona opens every screen the apps link to (read-only, through the suite's walk),
    so the ontology learns the screens that exist and which of them each persona reaches or is refused on."""
    o = Ontology()
    rows = [r for r in o.select(ACCOUNTS) if environment.lower() in (r.get("tier", "").lower(), r["environment"].lower())]
    rows = [r for r in rows if not persona or persona.lower() in r["persona"].lower()]
    if any(r.get("tier") == "production" for r in rows):
        raise SystemExit("The application walk runs on test environments only.")
    systems = o.select("SELECT ?system ?label WHERE { ?system a mw:System ; rdfs:label ?label }")
    screens = o.select("SELECT ?screen ?path ?system WHERE { ?screen a mw:Screen ; mw:path ?path ; mw:inSystem ?system }")
    seeds: dict[str, list] = {}
    for sc in screens:
        label = next((x["label"] for x in systems if x["system"] == sc["system"]), "")
        seeds.setdefault(label, []).append(sc["path"])

    def system_of(app: str) -> str | None:
        return next((x["system"] for x in systems if x["label"].lower().split()[0] == app), None)

    def first(path: str) -> str:
        return path.lstrip("#").strip("/").split("/")[0]

    report, lines, created, apps, everything, today = {}, [], {}, set(), {}, datetime.now().strftime("%Y-%m-%d")
    for r in rows:
        if r["persona"] in report:
            continue
        if not r.get("walk"):
            report[r["persona"]] = "skipped: the suite has no walk"
            continue
        username = credential(r["username"]) if r["username"].startswith("env:") else r["username"]
        password = credential(r["secretRef"])
        if not (username and password):
            report[r["persona"]] = "skipped: no password in the keychain"
            continue
        env = {**os.environ, r.get("userVar", "MIDWAY_USERNAME"): username, r.get("passVar", "MIDWAY_PASSWORD"): password,
               r.get("envVar", "MIDWAY_ENVIRONMENT"): r.get("envCode") or r.get("tier") or environment,
               "MIDWAY_PERSONA": r["persona"], "MIDWAY_WALK_SEEDS": json.dumps(seeds), **(settings or {})}
        cwd = Path(r["path"]).expanduser()
        print(f"{r['persona']}: signing in and walking the applications on {r['environment']} ...")
        if r.get("signIn") and subprocess.run(shlex.split(r["signIn"]), cwd=cwd, env=env).returncode:
            report[r["persona"]] = "failed: sign-in"  # one attempt only, so the account never locks
            continue
        done = subprocess.run(shlex.split(r["walk"]), cwd=cwd, env=env, capture_output=True, text=True)
        try:
            visits = walked(json.loads(done.stdout))
        except json.JSONDecodeError:
            report[r["persona"]] = "failed: no report (" + (done.stderr.strip().splitlines() or ["no output"])[-1][:120] + ")"
            continue
        if visits is None:
            report[r["persona"]] = "failed: the walk stopped. " + next(iter(results(json.loads(done.stdout)).values()), ("", "no reason"))[1]
            continue
        reached, refused = set(), set()
        everything[r["persona"]] = visits
        for v in visits:
            apps.add(v["app"])
            system = system_of(v["app"])
            if not system:
                continue
            screen = next((sc["screen"] for sc in screens if sc["system"] == system and first(sc["path"]) == first(v["route"])), None)
            if not screen and not first(v["route"]):
                continue  # the app's front page, which the ontology does not name
            if not screen:  # a screen the ontology did not know: kept with what the walk saw
                screen = created.get((system, first(v["route"])))
                if not screen:
                    screen = f"id:screen-walk-{v['app']}-{re.sub(r'[^a-z0-9]+', '-', first(v['route']).lower()).strip('-')}"
                    created[(system, first(v["route"]))] = screen
                    name = v.get("heading") or v.get("title") or first(v["route"])
                    lines.append(f"{screen} a mw:Screen ; rdfs:label {json.dumps(name, ensure_ascii=False)} ; mw:path {json.dumps(v['route'])} ;"
                                 f" mw:inSystem {system} ; mw:evidence {json.dumps(f'Application walk on {environment} as ' + r['persona'] + f', {today}')} ;"
                                 f' dcterms:modified "{today}"^^xsd:date .')
            (refused if v["refused"] else reached).add(screen)
        reached -= refused
        o.update(f"DELETE WHERE {{ GRAPH g:application {{ {r['p']} mw:reaches ?s }} }}", {"application"})
        o.update(f"DELETE WHERE {{ GRAPH g:application {{ {r['p']} mw:refusedOn ?s }} }}", {"application"})
        lines += [f"{r['p']} mw:reaches {sc} ." for sc in sorted(reached)] + [f"{r['p']} mw:refusedOn {sc} ." for sc in sorted(refused)]
        report[r["persona"]] = {"routes opened": len(visits), "screens reached": len(reached), "refused on": len(refused)}

    if lines:
        o.add("\n".join(lines), "application")
        o.save("Screens and access from an application walk")
        from . import org
        note = org.refresh_shared(o, "application")
        if note:
            print(note)
    walkedsys = {system_of(app) for app in apps}
    unreached = o.select("""SELECT ?screen ?s WHERE { ?screen a mw:Screen ; mw:inSystem ?s .
        FILTER NOT EXISTS { ?p mw:reaches|mw:refusedOn ?screen } }""") if lines else []
    untested = o.select("SELECT ?code ?label WHERE { ?j a mw:Journey ; mw:code ?code ; rdfs:label ?label . FILTER NOT EXISTS { ?j mw:testedBy ?s } }")
    digest = {"personas": report, "visits": everything, "new screens": sorted(created.values()),
              "screens no persona reached": sorted({u["screen"] for u in unreached if u["s"] in walkedsys}),
              "journeys without a test": [f"{u['code']} {u['label']}" for u in untested]}
    runs = HOME / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    path = runs / f"walk-{environment}-{datetime.now():%Y%m%d-%H%M}.json"
    path.write_text(json.dumps(digest, indent=2))
    for name, outcome in report.items():
        print(f"{name}: {outcome if isinstance(outcome, str) else ', '.join(f'{k} {n}' for k, n in outcome.items())}")
    print(f"New screens {len(created)}, screens no persona reached {len(digest['screens no persona reached'])}, "
          f"journeys without a test {len(untested)}. Digest saved to {path}")
    return digest


def walked(report: dict) -> list | None:
    """The walk attachment from Playwright's JSON report, or None when the walk did not finish."""
    for suite in report.get("suites", []):
        stack = [suite]
        while stack:
            node = stack.pop()
            stack += node.get("suites", [])
            for spec in node.get("specs", []):
                for r in (r for t in spec.get("tests", []) for r in t.get("results", [])):
                    for a in r.get("attachments", []):
                        if a.get("name") == "walk" and a.get("body"):
                            return json.loads(base64.b64decode(a["body"]))
    return None
