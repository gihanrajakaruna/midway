"""How a rule reaches a session: at the moment it applies, not as text read once at session start.

A rule read when a session starts fades in a long session and after a compaction. So each rule says how it is
delivered, and hooks/rule-hook (standard-library Python, never loading the ontology) delivers it from
cache/rules.json, which this module writes at session start and after every change to the ontology:

- mw:enforcedBy names a Midway gate that refuses what breaks the rule (folder-guard, window-guard, contract-gate,
  verifier-gate), counted only while that gate is switched on;
- mw:trigger "tool <tool name pattern>[ when <pattern in its input>]" puts the rule beside a matching call,
  "prompt <pattern>" beside a matching prompt, and "failure <tool name pattern>" beside a failed or refused call;
- mw:appliesAt "every-prompt" makes it a standing rule, beside every prompt in every session.

A rule with none of these but mw:appliesAt "always" is still printed in full at session start.

How a rule is delivered is read only from the install's own graphs (principal and install): a refresh job's graph comes
from pages anyone can write, and the organisation's graphs from every colleague, so neither may decide what speaks as
the principal beside every call. Its words come from there too, or, for an organisation's rule the principal has given a
delivery, from the organisation's graphs, never a refresh job's.
"""
from __future__ import annotations

import json
import re
import time

from .home import HOME, settings

CACHE = HOME / "cache" / "rules.json"
KEPT = 7 * 86400  # seconds the rule hook's note of what a session heard is kept
GATES = ("folder-guard", "window-guard", "contract-gate", "verifier-gate")  # as shapes.ttl lists them
STANDING_ROOM = 2000  # characters of standing rules beside every prompt before Midway warns
TRIGGER = re.compile(r"(tool|prompt|failure) (.+?)(?: when (.+))?")

JOB_GRAPHS = ("wiki", "application", "code", "people", "journeys")  # as jobs.JOBS names them; a smoke test keeps them in step
QUERY = """SELECT ?r (SAMPLE(?l) AS ?label) (COALESCE(SAMPLE(?ps), SAMPLE(?bs)) AS ?statement) (GROUP_CONCAT(DISTINCT ?t; SEPARATOR="\\u001f") AS ?triggers)
    (GROUP_CONCAT(DISTINCT ?g; SEPARATOR=" ") AS ?gates) (MAX(?every) AS ?standing) (MAX(?al) AS ?always) (MAX(?mine) AS ?principals)
    WHERE { { GRAPH ?sg { ?r mw:statement ?ps } FILTER (?sg IN (g:principal, g:install)) }
      UNION { GRAPH ?bg { ?r mw:statement ?bs } FILTER (?bg NOT IN (g:principal, g:install, g:meta, g:inferred, g:schema, JOBS)) }
      FILTER NOT EXISTS { ?r mw:retired true }
      OPTIONAL { ?r rdfs:label ?l }
      OPTIONAL { GRAPH ?tg { ?r mw:trigger ?t } FILTER (?tg IN (g:principal, g:install)) }
      OPTIONAL { GRAPH ?eg { ?r mw:enforcedBy ?g } FILTER (?eg IN (g:principal, g:install)) }
      BIND(EXISTS { GRAPH ?ag { ?r mw:appliesAt "every-prompt" } FILTER (?ag IN (g:principal, g:install)) } AS ?every)
      BIND(EXISTS { ?r mw:appliesAt "always" } AS ?al)
      BIND(EXISTS { ?i a mw:Installation ; mw:principal ?p . ?r mw:appliesTo ?p } AS ?mine)
      FILTER(BOUND(?t) || BOUND(?g) || ?every || (?al && BOUND(?ps)))
      FILTER(BOUND(?ps) || BOUND(?t) || BOUND(?g) || ?every) }
    GROUP BY ?r ORDER BY ?r""".replace("JOBS", ", ".join(f"g:{j}" for j in JOB_GRAPHS))


def parse(trigger: str) -> dict:
    """One trigger, as the rule hook reads it. Raises ValueError when it is not one."""
    m = TRIGGER.fullmatch(trigger.strip())
    if not m:
        raise ValueError(f'"{trigger}" is not "tool <pattern>[ when <pattern>]", "prompt <pattern>" or "failure <pattern>"')
    kind, pattern, when = m.groups()
    if when and kind != "tool":
        raise ValueError(f'"{trigger}": only a tool trigger takes " when <pattern>"')
    if when or kind == "prompt":  # searched, not matched whole: a leading .* adds nothing but time over a long input
        when = re.sub(r"^(?:\.\*\??)+", "", when) if when else when
        pattern = re.sub(r"^(?:\.\*\??)+", "", pattern) if kind == "prompt" else pattern
    for p in (pattern, when):
        if p:
            try:
                re.compile(p, re.IGNORECASE)
            except re.error as e:
                raise ValueError(f'"{trigger}": the pattern {p!r} is not a regular expression ({e})') from None
    return {"kind": kind, "pattern": pattern, **({"when": when} if when else {})}


def gate_on(gate: str) -> bool:
    if gate == "folder-guard":
        return settings().get("folder_guard", True) is not False
    return gate in GATES


def readable(trigger: str) -> bool:
    try:
        parse(trigger)
        return True
    except ValueError:
        return False


def rows(o) -> list[dict]:
    """The rules in the install's own graphs that say how they are delivered, with only the triggers Midway can read and
    the gates that are switched on: a rule counts as delivered only by what will deliver it."""
    out = []
    for r in o.select(QUERY):
        rid = r["r"]
        raw = [t for t in (r.get("triggers") or "").split("\u001f") if t]
        out.append({"id": rid, "label": r.get("label") or rid, "statement": r["statement"],
                    "raw_triggers": raw, "triggers": [t for t in raw if readable(t)],
                    "gates": [g for g in (r.get("gates") or "").split() if gate_on(g)],
                    "standing": r.get("standing") == "true", "always": r.get("always") == "true",
                    "principals": r.get("principals") == "true"})
    return out


def delivered(rule: dict) -> bool:
    return bool(rule["triggers"] or rule["gates"] or rule["standing"])


def how(rule: dict) -> str:
    """In a few words, how the rule reaches a session."""
    parts = [f"gate {g}" for g in rule["gates"]]
    kinds = sorted({t.split(" ", 1)[0] for t in rule["triggers"]})
    parts += [{"tool": "at the call", "prompt": "with a matching prompt", "failure": "at a failure"}[k] for k in kinds]
    if rule["standing"]:
        parts.append("every prompt")
    return ", ".join(parts)


def compile(o) -> list[str]:
    """Write cache/rules.json for the rule hook. Gives the warnings: a trigger that cannot be read (left out), and
    standing rules past their room."""
    warnings, triggers, standing = [], [], []
    try:  # what each session heard: a session not heard from in a week is over
        for old in (HOME / "cache" / "rules-shown").glob("*.json"):
            if time.time() - old.stat().st_mtime > KEPT:
                old.unlink()
    except OSError:
        pass
    for rule in rows(o):
        entry = {"id": rule["id"], "label": rule["label"], "statement": rule["statement"]}
        on = []
        for t in rule["raw_triggers"]:
            try:
                on.append(parse(t))
            except ValueError as e:
                warnings.append(f"{rule['id']}: {e}; left out.")
        if on:
            triggers.append({**entry, "on": on})
        if rule["standing"]:
            standing.append(entry)
    size = sum(len(r["label"]) + len(r["statement"]) + 4 for r in standing)
    if size > STANDING_ROOM:
        warnings.append(f"The standing rules come to {size:,} characters beside every prompt, past {STANDING_ROOM:,}: give the "
                        "longest a trigger instead (mw:trigger), so it arrives when it applies.")
    minutes = (settings().get("rules") or {}).get("repeat_minutes", 20)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"repeat_minutes": minutes, "standing": standing, "triggers": triggers}, indent=2,
                              ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(CACHE)
    return warnings


def undelivered_always(o) -> list[str]:
    """The principal's "always" rules that still have no delivery: printed in full at every session start."""
    return [r["label"] for r in rows(o) if r["always"] and r["principals"] and not delivered(r)]
