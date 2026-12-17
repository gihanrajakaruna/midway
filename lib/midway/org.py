"""The business's knowledge: a git repository that every install in the organisation reads.

Nothing personal is ever in it. The principal, their orchestrator and how they work stay in the install's own store;
everything a new colleague should know (the organisation, its systems, tools and rules) is here. An organisation's
first install starts the repository on its own machine (`start`, which setup runs) and publishes it when others are to
read it; their installs join it.

The repository holds Turtle files, one graph per file or per folder:
    graphs/<graph>.ttl          a whole graph, such as one a refresh job writes
    graphs/<graph>/<thing>.ttl  a graph many people add to, one file per thing, so their proposals never conflict

An install keeps a checkout of it (MIDWAY_ORG, default ~/.midway/org) and reads its graphs alongside its own. Those
graphs are shared and read-only here: a fact added to one is held in the install's held-<graph> graph, where its
author can use it at once, then shared by merge request. The repository's approvers decide what becomes shared; every
install has it after its next sync, and the held copy goes.
"""
from __future__ import annotations

import getpass
import json
import re
import shutil
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .home import HOME, ORG, save_settings, settings

HELD, RAISED = "held-", "raised-"  # held: not yet shared; raised: in an open merge request
PERSONAL_GRAPHS = {"principal", "install", "meta"}
PERSONAL_CLASSES = ("Installation", "Orchestrator")
MANY_HANDS = {"interview", "lessons"}  # graphs many people add to: one file per thing
SECRET = re.compile(r"glpat-[A-Za-z0-9_-]{20}|NRAK-[A-Z0-9]{20}|gh[pousr]_[A-Za-z0-9]{20}|github_pat_|xox[abpr]-|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|"
                    r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}")
SYNC_EVERY = 3600  # seconds between the automatic syncs at session start
PROPOSALS = HOME / "proposals.json"


def maintainer() -> bool:
    """A maintainer's install, such as the one approver's, shares straight to the main branch and runs the refresh jobs."""
    return bool(settings().get("org", {}).get("maintainer"))


def joined() -> bool:
    return (ORG / "graphs").is_dir() or (ORG / ".git").exists()


def personal(name: str) -> bool:
    """A graph that is this install's own, never the business's."""
    return name in PERSONAL_GRAPHS


def business(name: str) -> bool:
    return not personal(name) and not name.startswith((HELD, RAISED))


def files() -> dict[str, list[Path]]:
    """Each shared graph's name and its files."""
    root, found = ORG / "graphs", {}
    if not root.is_dir():
        return found
    for path in sorted(root.glob("*.ttl")):
        found.setdefault(path.stem, []).append(path)
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        found.setdefault(folder.name, []).extend(sorted(folder.rglob("*.ttl")))
    return found


def load(store, prefixes: str, graph) -> set:
    """Load every shared graph into the store; the graphs loaded."""
    import pyoxigraph as ox
    shared = set()
    for name, paths in files().items():
        if name in PERSONAL_GRAPHS or name.startswith((HELD, RAISED)):
            raise SystemExit(f"The shared knowledge has a graph named {name}, which only an install may hold.")
        g = graph(name)
        for path in paths:
            try:
                store.load(input=prefixes + path.read_text(), format=ox.RdfFormat.TURTLE, to_graph=g)
            except SyntaxError as e:
                raise SystemExit(f"{path.relative_to(ORG)} does not parse: {e}")
        shared.add(g)
    return shared


def git(*args, cwd: Path = ORG, timeout: int = 60, check: bool = True) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"git {' '.join(args)[:120]} did not answer in {timeout} seconds.") from None
    if check and done.returncode:
        raise SystemExit(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()[:400]}")
    return done


def base(fetch: bool = True) -> str:
    """The commit a change starts from: the remote's main branch, or this checkout's when it has no remote."""
    if not remote():
        return "HEAD"
    if fetch:
        git("fetch", "--quiet", "origin", timeout=60)
    return git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False).stdout.strip() or "origin/main"


def pull(timeout: int = 60):
    if remote():
        if not settings().get("org", {}).get("unlinked"):  # where the check for what main deleted starts, whichever pull is first
            save_settings({"org": {"unlinked": git("rev-parse", "HEAD", check=False).stdout.strip()}})
        git("pull", "--ff-only", "--quiet", timeout=timeout)


@contextmanager
def worktree(purpose: str):
    """A throwaway checkout of the main branch to make a change in; the path and the commit it starts from."""
    work, start = HOME / "cache" / f"{purpose}-{datetime.now():%Y%m%d-%H%M%S-%f}", base()
    git("worktree", "add", "--quiet", "--detach", str(work), start)
    try:
        yield work, start
    finally:
        git("worktree", "remove", "--force", str(work), check=False)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ----- joining and syncing -----

def join(url: str, replace_local: bool = False, maintain: bool = False) -> str:
    """Clone the organisation's shared knowledge and read it from now on."""
    if joined():
        raise SystemExit(f"This install already reads {remote() or ORG}.")
    import pyoxigraph as ox
    from .ontology import DATA
    ORG.parent.mkdir(parents=True, exist_ok=True)
    keep_personal()  # before a shared graph can take the place of one that also holds something personal
    ignore = HOME / ".gitignore"  # the checkout keeps its own history, so the home's history leaves it out
    if ORG.parent == HOME and "org/" not in (ignore.read_text().split() if ignore.exists() else []):
        ignore.write_text((ignore.read_text() if ignore.exists() else ".lock\ncache/\nwork/\n") + "org/\n")
    git("clone", "--quiet", url, str(ORG), cwd=ORG.parent, timeout=300)
    from .ontology import Ontology
    own = set()
    if DATA.exists():
        local = ox.Store()
        local.load(path=str(DATA), format=ox.RdfFormat.TRIG)
        own = {g.value.rsplit(":", 1)[-1] for g in local.named_graphs()} - PERSONAL_GRAPHS
    overlap = sorted(own & set(files()))
    if overlap and not replace_local:
        shutil.rmtree(ORG)  # nothing joined yet
        raise SystemExit(f"This install has its own {', '.join(overlap)} graph(s), which the shared knowledge also has. "
                         "Join with --replace-local to read the shared ones instead; yours stay in the home's git history.")
    save_settings({"org": {"remote": url, "synced": now(), "maintainer": maintain}})
    note = ""
    if overlap:
        o = Ontology()
        o.update("".join(f"DROP SILENT GRAPH g:{g} ;\n" for g in overlap).rstrip(" ;\n"))
        o.save(f"Read {', '.join(overlap)} from the organisation's shared knowledge")
        note = f" This install's own copies of {', '.join(overlap)} are replaced by the shared ones."
    return f"Joined {url}: {len(files())} shared graphs.{note}"


def unsplit() -> list[str]:
    """Business graphs that are still in this install's own store, because it has no business repository yet."""
    if joined():
        return []
    from .ontology import Ontology
    return [n for n in Ontology().graph_names() if business(n)]


def keep_personal() -> dict[str, list]:
    """Move whatever is personal out of this install's business graphs; what is left in each of them is returned."""
    import pyoxigraph as ox
    from .ontology import Ontology, graph
    o, left, moved = Ontology(), {}, 0
    own = own_things(o)
    for name in [n for n in o.graph_names() if business(n) and graph(n) not in o.shared]:
        g = graph(name)
        parts = divide([ox.Triple(q.subject, q.predicate, q.object) for q in o.store.quads_for_pattern(None, None, None, g)], own)
        left[name] = parts["business"]
        for target in ("principal", "install"):
            for t in parts[target]:
                o.store.remove(ox.Quad(t.subject, t.predicate, t.object, g))
                o.store.add(ox.Quad(t.subject, t.predicate, t.object, graph(target)))
                o.changed |= {g, graph(target)}
                moved += 1
    if moved:
        o.save(f"Keep {moved} personal facts apart from the business's")
    return left


def start(name: str = "") -> str:
    """Start the business's own knowledge, as a git repository on this machine that this install maintains, with the
    business facts this install already holds. What is personal stays in the install's own store."""
    if joined():
        raise SystemExit(f"This install already reads {remote() or ORG}.")
    from .ontology import Ontology, graph
    o = Ontology()
    facts = {n: ts for n, ts in keep_personal().items() if ts}
    refused = problems([t for ts in facts.values() for t in ts], own_things(o))
    if refused:
        raise SystemExit("Not started, because some business facts are personal or secret:\n- " + "\n- ".join(refused))
    o = Ontology()  # as it stands now, before the business's graphs are read from the repository
    ignore = HOME / ".gitignore"  # the repository keeps its own history, so the home's history leaves it out
    HOME.mkdir(parents=True, exist_ok=True)
    if ORG.parent == HOME and "org/" not in (ignore.read_text().split() if ignore.exists() else []):
        ignore.write_text((ignore.read_text() if ignore.exists() else ".lock\ncache/\nwork/\nbin/\n") + "org/\n")
    try:
        (ORG / "graphs").mkdir(parents=True)
        git("init", "--quiet", "--initial-branch=main")
        (ORG / "README.md").write_text(
            "# Business knowledge\n\nWhat everyone in the organisation should know, read by each colleague's Midway "
            "(`midway org join <this repository>`). One Turtle file per graph (`graphs/<graph>.ttl`) or per thing "
            "(`graphs/<graph>/<thing>.ttl`). Nothing personal and no secret goes here: `midway org check` refuses both.\n")
        (ORG / "graphs" / ".gitkeep").touch()
        for n, ts in facts.items():
            write_files(ORG, n, ts, folder=n in MANY_HANDS)
        git("add", "-A")
        git("commit", "--quiet", "-m", f"Start {name or 'the business'}'s knowledge" + (f" with {sum(map(len, facts.values()))} facts" if facts else ""))
    except BaseException:
        shutil.rmtree(ORG, ignore_errors=True)  # nothing has left the install's own store yet
        raise
    save_settings({"org": {"remote": "", "maintainer": True}})
    for n in facts:
        g = graph(n)
        o.store.remove_graph(g)
        for q in list(o.store.quads_for_pattern(g, None, None, graph("meta"))):
            o.store.remove(q)
        o.changed.add(g)
    if facts:
        o.save("The business's facts are in its own repository now")
    return f"Started the business's knowledge in {ORG}: {sum(map(len, facts.values()))} facts. Personal knowledge stays in {HOME}."


def publish_to(url: str) -> str:
    """Put a repository started on this machine where colleagues can join it."""
    if not (ORG / ".git").exists():
        raise SystemExit("There is no business knowledge to publish: `midway org start` starts it.")
    if remote():
        raise SystemExit(f"Already published at {remote()}.")
    if check():
        raise SystemExit("Not published: fix what the check found first.")
    git("remote", "add", "origin", url)
    try:
        git("push", "--quiet", "--set-upstream", "origin", "HEAD:main", timeout=120)
    except BaseException:
        git("remote", "remove", "origin", check=False)
        raise
    save_settings({"org": {"remote": url, "synced": now()}})
    return f"Published to {url}. A colleague joins with `midway org join {url}`."


def head() -> str:
    """The commit the shared checkout is at, or nothing."""
    return git("rev-parse", "HEAD", check=False).stdout.strip() if (ORG / ".git").exists() else ""


def remote() -> str:
    return git("remote", "get-url", "origin", check=False).stdout.strip() if (ORG / ".git").exists() else ""


def sync() -> str:
    """Bring the checkout up to date, and drop held facts the organisation now shares."""
    if not (ORG / ".git").exists():
        return "This install reads no shared knowledge."
    _, gone, merged, cut = brought_in(timeout=30)
    save_settings({"org": {"synced": now()}})
    head = git("log", "-1", "--format=%h %cs").stdout.strip()
    return f"Shared knowledge at {head}." + (f" {gone} held facts are now shared." if gone else "") + \
        (f" {merged} change{'s' * (merged != 1)} this install proposed {'are' if merged != 1 else 'is'} merged." if merged else "") + \
        (f" The organisation deleted {few(cut)}, so this install's links to {'them' if len(cut) > 1 else 'it'} went too." if cut else "")


def brought_in(timeout: int = 60):
    """Bring this checkout to the main branch as it is now, and settle what that brings: held facts the organisation now
    shares, this install's changes in review that it merged, and this install's links to what it deleted. The store as it
    then is, how many held facts went, how many changes were merged, and the things whose links went."""
    from .ontology import Ontology
    pull(timeout=timeout)
    o = Ontology()
    gone, merged = o.forget_shared(HELD, RAISED), settle(o)
    if gone:
        o.save(f"Shared knowledge at {git('rev-parse', '--short', 'HEAD').stdout.strip()}: {gone} held facts are now shared")
    return o, gone, merged, caught_up(o)


def rule_kinds(store, graph) -> set:
    """mw:Rule and every kind of rule under it, in the schema or in any graph that adds a kind."""
    import pyoxigraph as ox
    from .ontology import NS
    sub, kinds, todo = ox.NamedNode(NS["rdfs"] + "subClassOf"), set(), [ox.NamedNode(NS["mw"] + "Rule")]
    while todo:
        kind = todo.pop()
        if kind not in kinds:
            kinds.add(kind)
            todo += [q.subject for q in store.quads_for_pattern(None, sub, kind, None)]
    return kinds


def is_rule(store, thing, kinds: set, types=()) -> bool:
    """Whether a thing given a statement is a rule: typed as a kind of rule in any graph (or in `types`, the triples about to
    be added), or typed as nothing at all. A person or the organisation, typed as such, is described, not ruled."""
    import pyoxigraph as ox
    from .ontology import NS
    said = {q.object for q in store.quads_for_pattern(thing, ox.NamedNode(NS["rdf"] + "type"), None, None)} | set(types)
    return not said or bool(said & kinds)


def personal_rules(store, graph) -> set:
    """The rules this install states as its own: what a personal graph gives a statement and is a rule (is_rule). The
    principal graph may also describe a person or the organisation in a sentence; that is no rule, and the organisation's
    graphs keep everything they say of it."""
    import pyoxigraph as ox
    from .ontology import NS
    statement, kinds = ox.NamedNode(NS["mw"] + "statement"), rule_kinds(store, graph)
    said = {q.subject for g in PERSONAL_GRAPHS for q in store.quads_for_pattern(None, statement, None, graph(g))}
    return {s for s in said if is_rule(store, s, kinds)}


def fence(store, shared: set, graph) -> list:
    """Take out of the organisation's graphs, in this store only, what they say about a rule this install states as its
    own, and their retiring of one: a personal rule is never the organisation's to reword, rescope or retire, and its id
    is easy to guess from its label, so a refresh job reading pages anyone can write could otherwise reach it. What was
    taken out, so a delete of the personal rule can put the organisation's back."""
    import pyoxigraph as ox
    from .ontology import NS
    supersedes = ox.NamedNode(NS["mw"] + "supersedes")
    own = personal_rules(store, graph)
    taken = []
    for rule in own:
        for q in list(store.quads_for_pattern(rule, None, None)) + list(store.quads_for_pattern(None, supersedes, rule)):
            if q.graph_name in shared:
                store.remove(q)
                taken.append(q)
    return taken


def unscope(store, graph):
    """Take out of each refresh job's graph, in this store only, a rule's applying to a person, an orchestrator or an
    install, whose sessions would take it as their own. The job's install checks that against whom it knows, and a
    colleague's install may keep its principal's person record personal, so every install that reads the rule checks it."""
    import pyoxigraph as ox
    from .jobs import JOBS
    from .ontology import NS
    mw, kind = NS["mw"], ox.NamedNode(NS["rdf"] + "type")
    applies = ox.NamedNode(mw + "appliesTo")
    anyone = {q.subject for k in ("Person", "Orchestrator", "Installation")
              for q in store.quads_for_pattern(None, kind, ox.NamedNode(mw + k))}
    anyone |= {q.object for p in ("principal", "orchestrator") for q in store.quads_for_pattern(None, ox.NamedNode(mw + p), None)}
    for job in JOBS:
        for q in list(store.quads_for_pattern(None, applies, None, graph(job))):
            if q.object in anyone:
                store.remove(q)


def clashes(o) -> dict:
    """This install's own rules whose id the organisation's graphs also describe, each with those graphs' names: the fence
    hides the organisation's there, so each should take another id. Not a refresh job's graph, read from pages anyone can
    write, where a page could otherwise have the principal give up a rule's id."""
    from .jobs import JOBS
    from .ontology import NS, graph
    own = personal_rules(o.store, graph)
    found = {}
    for q in getattr(o, "fenced", []):
        if q.subject in own and q.graph_name not in {graph(j) for j in JOBS}:  # not a link to one, which is how a page would retire it
            found.setdefault(q.subject.value, set()).add(q.graph_name.value[len(NS["g"]):])
    return found


def few(names: list[str]) -> str:
    """Up to three names and how many more, so a long list never fills session start."""
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def caught_up(o) -> list[str]:
    """Take out this install's links to what the main branch deleted since they were last checked, whichever command's
    pull brought that in, save it, and note how far they are checked. The things whose links went."""
    head = getattr(o, "org_head", "")  # the commit this store was loaded from: another process may have pulled since
    since = settings().get("org", {}).get("unlinked", "")
    if since and head and git("merge-base", "--is-ancestor", since, head, check=False).returncode != 0:
        return []  # another process checked past this store already: a reversed diff would read additions as deletions
    cut = unlink(o, since, head)
    if cut:
        o.save(f"Links to what the organisation deleted: {few(cut)}")
    if head:
        save_settings({"org": {"unlinked": head}})
    return cut


def unlink(o, since: str, until: str = "HEAD") -> list[str]:
    """Take out this install's own links to things the main branch has deleted since this commit: nothing is kept retired,
    so a link to one would leave every later write failing the shapes. The things whose links went."""
    import pyoxigraph as ox
    from .ontology import NS, SHAPES, TURTLE_PREFIXES, short
    paths = git("diff", "--name-only", "--no-renames", "--diff-filter=DM", since, until or "HEAD", "--", "graphs",
                check=False).stdout.split() if since else []  # every file shares its prefixes, so git would pair a deleted one with any new one
    had = set()
    for path in (p for p in paths if p.endswith(".ttl")):
        try:
            had |= {q.subject.value for q in ox.parse(TURTLE_PREFIXES + git("show", f"{since}:{path}", check=False).stdout,
                                                     format=ox.RdfFormat.TURTLE) if isinstance(q.subject, ox.NamedNode)}
        except SyntaxError:
            continue
    gone = {i for i in had if not any(q.graph_name != o.INFERRED_G for q in o.store.quads_for_pattern(ox.NamedNode(i), None, None))}
    shapes = ox.Store()
    shapes.load(path=str(SHAPES), format=ox.RdfFormat.TURTLE)
    checked = {q.object for q in shapes.quads_for_pattern(ox.NamedNode(NS["mw"] + "LinkShape"),
                                                          ox.NamedNode("http://www.w3.org/ns/shacl#targetSubjectsOf"), None)}
    sub = ox.NamedNode(NS["rdfs"] + "subPropertyOf")
    while True:  # and their sub-properties (mw:leads of mw:memberOf): the reasoner works the checked link out from one
        more = {q.subject for q in o.store.quads_for_pattern(None, sub, None) if q.object in checked} - checked
        if not more:
            break
        checked |= more
    # a thing gone has nothing said about it, only links; only those the shapes refuse go, so a rule keeps where it came from
    links = [q for q in about(o, gone) if q.graph_name not in o.shared and q.predicate in checked]
    for q in links:
        o.store.remove(q)
        if o.changed is not None:
            o.changed.add(q.graph_name)
    if not links:
        return []
    o.reason()
    return sorted({short(q.object) for q in links})


def maybe_sync() -> str:
    """Sync at most once an hour; a failure is reported, never raised, so a session still starts."""
    last = settings().get("org", {}).get("synced")
    if not remote():
        return ""
    try:
        if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() < SYNC_EVERY:
            return ""
        return sync()
    except (SystemExit, OSError) as e:  # a git call that does not answer in time ends in SystemExit
        return f"Shared knowledge not synced: {e}"


# ----- sharing -----

def problems(triples, personal: set) -> list[str]:
    """Why these facts may not be shared: personal to this install, or a secret."""
    from .ontology import NS, short
    found = []
    for t in triples:
        about = {t.subject.value, t.object.value}
        if about & personal:
            found.append(f"{short(t.subject)} {short(t.predicate)} {short(t.object)}: about this install's principal or orchestrator")
        if t.predicate.value == NS["rdf"] + "type" and t.object.value in {NS["mw"] + c for c in PERSONAL_CLASSES}:
            found.append(f"{short(t.subject)}: an install's own record")
        if SECRET.search(t.object.value):
            found.append(f"{short(t.subject)} {short(t.predicate)}: looks like a secret")
    return sorted(set(found))


def own_things(o) -> set[str]:
    """This install's principal, orchestrator and installation: what makes a fact personal."""
    return {row[k].value for row in o.query("SELECT ?i ?p ?r WHERE { ?i a mw:Installation ; mw:principal ?p ; mw:orchestrator ?r }")
            for k in ("i", "p", "r")}


def divide(triples, own: set[str]) -> dict[str, list]:
    """The triples by where they belong: a rule for the principal in `principal`; anything else about this install's
    principal, orchestrator or installation in `install`; and the rest in `business`."""
    import pyoxigraph as ox
    from .ontology import NS
    triples, where = list(triples), {}
    classes = {NS["mw"] + c for c in PERSONAL_CLASSES}
    for t in triples:
        if t.subject.value in own or (t.predicate.value == NS["rdf"] + "type" and t.object.value in classes):
            where[t.subject] = "install"
        elif t.predicate.value == NS["mw"] + "appliesTo" and t.object.value in own:
            where[t.subject] = "principal"
    grew = True
    while grew:  # a blank node goes where the thing that names it goes
        more = {t.object: where[t.subject] for t in triples
                if isinstance(t.object, ox.BlankNode) and t.subject in where and t.object not in where}
        where.update(more)
        grew = bool(more)
    parts: dict[str, list] = {"principal": [], "install": [], "business": []}
    for t in triples:
        parts[where.get(t.subject) or ("install" if getattr(t.object, "value", None) in own else "business")].append(t)
    return parts


def parse(path: Path) -> list:
    """A file's triples, read as load reads it: with Midway's prefixes first, which a file may lean on."""
    import pyoxigraph as ox
    from .ontology import TURTLE_PREFIXES
    return [ox.Triple(q.subject, q.predicate, q.object) for q in ox.parse(TURTLE_PREFIXES + path.read_text(), format=ox.RdfFormat.TURTLE)]


def proposals() -> list[dict]:
    """What this install sent to the business's knowledge. A file that cannot be read counts as none, so a sync, and the
    session start that runs it, never stops on it."""
    try:
        return json.loads(PROPOSALS.read_text()) if PROPOSALS.exists() else []
    except (OSError, ValueError):
        return []


@contextmanager
def recording():
    """The record of proposals, to change in place: read and written whole under a lock, so two processes at once keep
    each other's entries and a reader never sees half a file."""
    import fcntl
    lock = HOME / "cache" / "proposals.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        record = proposals()
        was = json.dumps(record)
        yield record
        if json.dumps(record) != was:
            part = PROPOSALS.with_suffix(".part")
            part.write_text(json.dumps(record, indent=2) + "\n")
            part.replace(PROPOSALS)


def propose(entry: dict):
    """Note a change this install sent to the business's knowledge, for `org status` and for what is still in review."""
    with recording() as record:
        record.append({"at": now(), **entry})


def in_review(iri: str) -> dict | None:
    """The merge request this install opened to delete or reword a thing, while it is not yet merged and synced."""
    return next((p for p in reversed(proposals()) if p.get("pending") and iri in p.get("things", [])), None)


def reviewing(o, iri: str, links: bool = False) -> str:
    """Why a thing waits on a merge request in review, or nothing: facts about it this install shared for review, or a
    delete or reword of it this install proposed; with links, also facts in review that link to it, which a delete
    would break. Each names the `midway org drop` that ends it."""
    import pyoxigraph as ox
    from .ontology import NS, short
    name, pending = short(ox.NamedNode(iri)), in_review(iri)
    if pending:
        return (f"{name} is in a merge request in review{': ' + pending['url'] if pending.get('url') else ''}. Change it once "
                f"that is merged, or close the merge request and `midway org drop --closed {name}`.")
    raised = [q for q in about(o, {iri}) if isinstance(q.graph_name, ox.NamedNode) and q.graph_name.value.startswith(NS["g"] + RAISED)]
    if any(q.subject.value == iri for q in raised):
        return f"{name} is in a merge request in review. Change it once that is merged, or close the merge request and `midway org drop {name}`."
    linking = sorted({short(q.subject) for q in raised if isinstance(q.subject, ox.NamedNode)}) if links else []
    if linking:
        return (f"{', '.join(linking)}, in a merge request in review, link{'s' * (len(linking) == 1)} to {name}. Delete it once "
                "that is merged, or close the merge request and " + " and ".join(f"`midway org drop {t}`" for t in linking) + ".")
    return ""


def being_deleted(triples) -> str:
    """Why these facts may not be added, or nothing: they name a thing this install is deleting in a merge request still in
    review, which they would bring back."""
    import pyoxigraph as ox
    from .ontology import short
    deleting = {t for p in proposals() if p.get("pending") and p.get("change") == "delete" for t in p.get("things", [])}
    named = {t.subject.value for t in triples} | {t.object.value for t in triples if isinstance(t.object, ox.NamedNode)}
    doomed = [short(ox.NamedNode(t)) for t in sorted(deleting & named)]
    return (f"{', '.join(doomed)} is being deleted in a merge request in review, so nothing new is said about it here. If that "
            f"merge request is closed unmerged, `midway org drop --closed {doomed[0]}`, then add it again.") if doomed else ""


def refreshed(job: str) -> str:
    """How a fact in a refresh job's graph is corrected: at its source, then at the job's next run, which is the
    maintainer's install's when the graph is shared."""
    from .jobs import shared
    return (f"Correct the source: the maintainer's install's next {job} refresh brings that in." if shared(job)
            else f"Correct the source, then `midway jobs run {job}`.")


def settle(o, thing: str | None = None) -> int:
    """Close this install's record of a delete or reword in review once the shared graphs show it, or show that the rule's
    old wording has gone (a reviewer may word it differently); or, with a thing, because its merge request was closed.
    How many closed."""
    import pyoxigraph as ox
    from .ontology import NS
    said, closed = ox.NamedNode(NS["mw"] + "statement"), 0
    with recording() as record:
        for p in record:
            if not p.get("pending") or (thing and thing not in p.get("things", [])):
                continue
            nodes = [ox.NamedNode(t) for t in p.get("things", [])]
            held = [q for q in about(o, set(p.get("things", []))) if q.graph_name in o.shared]
            statements = {q.object.value for n in nodes for q in o.store.quads_for_pattern(n, said, None) if q.graph_name in o.shared}
            reworded = p.get("change") == "reword" and (p.get("statement") in statements or ("was" in p and p["was"] not in statements))
            if thing or not held or reworded:
                p["pending"], closed = False, closed + 1
    return closed


def current():
    """The ontology as the main branch has it now, which a shared change is made on: this checkout brought up to date, and
    this install's changes in review settled against it."""
    return brought_in()[0]


def own_rules(o) -> set[str]:
    """The rules this install states as its own, in its personal graphs."""
    from .ontology import graph
    return {s.value for s in personal_rules(o.store, graph)}


def about(o, iris: set[str]) -> list:
    """Every recorded quad about these things or linking to them: what is written down, not what is worked out from it.
    For a rule this install states as its own, only its own graphs': what the organisation says under the same id, or
    links to it, is the organisation's, and never goes with the install's rule."""
    import pyoxigraph as ox
    from .ontology import graph
    skip = {o.SCHEMA_G, o.INFERRED_G, graph("meta")}
    own = own_rules(o) & set(iris)
    return [q for i in sorted(iris) for q in [*o.store.quads_for_pattern(ox.NamedNode(i), None, None, None),
                                              *o.store.quads_for_pattern(None, None, ox.NamedNode(i), None)]
            if q.graph_name not in skip and not (q.graph_name in o.shared and own & {q.subject.value, q.object.value})]


def remove(o, iris: set[str], graphs=None):
    """Take these things out of each graph that holds them (or of the graphs named): everything about each, the nameless
    parts only it had and every link to it. A graph of this install's is marked changed; a shared one changes in its
    repository (`forget`)."""
    import pyoxigraph as ox
    own = own_rules(o) & set(iris)
    for g in graphs if graphs is not None else {q.graph_name for q in about(o, iris)}:
        had = [ox.Triple(q.subject, q.predicate, q.object) for q in o.store.quads_for_pattern(None, None, None, g)]
        left = set(without(had, iris))
        for t in had:
            if t not in left:
                o.store.remove(ox.Quad(t.subject, t.predicate, t.object, g))
        if g not in o.shared and o.changed is not None:
            o.changed.add(g)
    # what the fence hid of the organisation's under the same id as a rule of this install's own is in use again
    o.store.extend(q for q in getattr(o, "fenced", []) if own & {q.subject.value, q.object.value})


def kept(o) -> set[str]:
    """What other things keep out of use: things retired (a rule its replacement supersedes, say), and connections a tool
    reaches, which are used only through that tool. A delete that frees one of these would put it back in use."""
    import pyoxigraph as ox
    found = [r["x"] for r in o.query("SELECT ?x WHERE { ?x mw:retired true }")] + \
        [r["b"] for r in o.query("SELECT ?b WHERE { ?t mw:reachedBy ?b }")]
    return {x.value for x in found if isinstance(x, ox.NamedNode)}  # a nameless connection goes with its tool


def undeletable(o, iris: set[str]) -> list[str]:
    """Why these things may not be deleted, the same for the command line and the setup page: a term of Midway's schema, a
    kind of thing other entries are, a thing in a merge request in review, or a fact in a refresh job's graph, which the
    job's next run would bring back. What the install stands on is refused by each caller, with its own names."""
    import pyoxigraph as ox
    from .jobs import JOBS
    from .ontology import NS, short
    found, kind = [], ox.NamedNode(NS["rdf"] + "type")
    for iri in sorted(iris):
        node = ox.NamedNode(iri)
        name = short(node)
        if (iri.startswith(NS["mw"]) and not iri.startswith(NS["id"])) or next(iter(o.store.quads_for_pattern(node, None, None, o.SCHEMA_G)), None):
            found.append(f"{name} is part of Midway's schema, which every fact is written in. Delete the facts, not the term.")
            continue
        quads = about(o, {iri})
        if any(q.predicate == kind and q.object == node for q in quads):
            found.append(f"{name} is a kind of thing other entries are. Delete those entries, not the kind.")
        why = reviewing(o, iri, links=True)
        if why:
            found.append(why)
        for job in sorted({q.graph_name.value[len(NS["g"]):] for q in quads} & set(JOBS)):  # a held copy is this install's own
            found.append(f"{name} is in the {job} graph, which the {job} refresh job rewrites from its sources, so it would come "
                         f"back at its next run. {refreshed(job)}")
    return found


def by_thing(triples) -> dict[str, list]:
    """The triples by the file that holds them: one per thing, with its blank nodes."""
    import pyoxigraph as ox
    from .ontology import short
    triples = list(triples)
    named_by = {t.object: t.subject for t in triples if isinstance(t.object, ox.BlankNode)}
    out: dict[str, list] = {}
    for t in sorted(triples, key=str):
        thing, seen = t.subject, set()
        while isinstance(thing, ox.BlankNode) and thing in named_by and thing not in seen:
            seen.add(thing)
            thing = named_by[thing]
        out.setdefault(slug(short(thing).split(":", 1)[-1], 80), []).append(t)
    return out


def branch_for(title: str) -> str:
    """A proposal's branch: knowledge/<user>/<when>-<what>."""
    return f"knowledge/{slug(getpass.getuser(), 20)}/{datetime.now():%Y%m%d-%H%M%S}-{slug(title, 40)}"


def proposed_by() -> str:
    return f"Proposed with Midway by {getpass.getuser()}."


def slug(text: str, limit: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-") or "fact"


def share(graphs: list[str] | None = None, title: str | None = None) -> str:
    """Raise one merge request with every held fact (or those for the graphs named), one file per thing."""
    import pyoxigraph as ox
    from .ontology import NS, Ontology, graph, short
    if not (ORG / ".git").exists():
        raise SystemExit("This install reads no shared knowledge: `midway org join <repository>` first.")
    o = Ontology()
    held = {n[len(HELD):]: n for n in o.graph_names() if n.startswith(HELD) and (not graphs or n[len(HELD):] in graphs)}
    triples = {target: [ox.Triple(q.subject, q.predicate, q.object) for q in o.store.quads_for_pattern(None, None, None, graph(h))]
               for target, h in held.items()}
    triples = {t: ts for t, ts in triples.items() if ts}
    if not triples:
        return "Nothing is held to share."
    refused = problems([t for ts in triples.values() for t in ts], own_things(o))
    if refused:
        raise SystemExit("Not shared, because some facts are personal or secret. Add personal ones to the principal graph "
                         "(`midway know add --graph principal`), drop them here (`midway org drop <thing>`), take any secret "
                         "out, then share again:\n- " + "\n- ".join(refused))
    labels = {}
    for ts in triples.values():
        for t in ts:
            if t.predicate.value == NS["rdfs"] + "label":
                labels.setdefault(t.subject.value, t.object.value)
    things = sorted({t.subject.value for ts in triples.values() for t in ts if isinstance(t.subject, ox.NamedNode)})
    named = [labels.get(s, short(ox.NamedNode(s))) for s in things]
    title = title or (named[0] if len(named) == 1 else f"{len(named)} facts: {'; '.join(named)}")[:120]
    branch = branch_for(named[0])
    with worktree("share") as (work, start):
        for target, ts in triples.items():
            for thing, mine in by_thing(ts).items():
                path = work / "graphs" / target / f"{thing}.ttl"
                if path.exists():  # an earlier proposal about the same thing: keep both
                    mine += parse(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(turtle(mine))
        git("add", "-A", cwd=work)
        body = proposed_by() + " " + "; ".join(f"{g}: {len(ts)} facts" for g, ts in triples.items())
        if git("status", "--porcelain", cwd=work).stdout.strip() or not maintainer():
            git("commit", "--quiet", "-m", f"{title}\n\n{body}", cwd=work)
        target = start.split("/", 1)[-1]
        # facts the shared graphs already have leave nothing to commit
        url = publish(work, target) if maintainer() else push(work, branch, target, title, body)
    propose({"title": title, "branch": "" if maintainer() else branch, "url": url, "graphs": sorted(triples), "things": things})
    if maintainer():  # shared already: read it from the checkout, and hold nothing
        o.update(" ;\n".join(f"DROP SILENT GRAPH g:{HELD}{g}" for g in triples), graphs={f"{HELD}{g}" for g in triples})
        o.save(f"Shared: {title}")
        pull()
        return f"Shared on the main branch: {url}" if remote() else f"Saved to the business's knowledge: {ORG} at {url}"
    o.update(" ;\n".join(f"ADD SILENT GRAPH g:{HELD}{g} TO GRAPH g:{RAISED}{g} ; DROP SILENT GRAPH g:{HELD}{g}" for g in triples),
             graphs={f"{p}{g}" for g in triples for p in (HELD, RAISED)})
    o.save(f"Shared for review: {title}")
    return (f"Shared for review: {url}" if url else f"Pushed {branch}; open a merge request for it.") + \
        " The facts stay held here until it is merged."


def publish(work: Path, target: str) -> str:
    """Put the commit straight on the main branch, as a maintainer may; the commit's link. With no remote, the main
    branch is this machine's checkout."""
    if not remote():
        sha = git("rev-parse", "HEAD", cwd=work).stdout.strip()
        git("merge", "--ff-only", "--quiet", sha)
        return sha[:10]
    for attempt in (1, 2):
        done = git("push", "--quiet", "origin", f"HEAD:refs/heads/{target}", cwd=work, timeout=120, check=attempt == 2)
        if done.returncode == 0:
            break
        git("pull", "--rebase", "--quiet", "origin", target, cwd=work, timeout=120)  # someone else's merge landed first
    sha = git("rev-parse", "HEAD", cwd=work).stdout.strip()
    origin = git("remote", "get-url", "origin", cwd=work).stdout.strip()
    web = re.sub(r"\.git$", "", origin) if origin.startswith("https://") else ""
    return f"{web}/-/commit/{sha}" if web else sha[:10]


def replace(name: str, text: str) -> str:
    """A maintainer replaces a whole shared graph, as a refresh job does: graphs/<graph>.ttl, pushed to the main branch."""
    import pyoxigraph as ox
    from .ontology import TURTLE_PREFIXES
    if not maintainer():
        raise SystemExit(f"The {name} graph is the organisation's shared knowledge: only a maintainer's install replaces it.")
    store = ox.Store()
    store.load(input=TURTLE_PREFIXES + text, format=ox.RdfFormat.TURTLE)
    triples = [ox.Triple(q.subject, q.predicate, q.object) for q in store]
    refused = problems(triples, set())
    if refused:
        raise SystemExit("Not shared, because some facts are personal or secret:\n- " + "\n- ".join(refused))
    with worktree("replace") as (work, start):
        path = work / "graphs" / f"{name}.ttl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(turtle(triples))
        git("add", "-A", cwd=work)
        if not git("status", "--porcelain", cwd=work).stdout.strip():
            return f"The {name} graph is unchanged."
        git("commit", "--quiet", "-m", f"Refresh {name}: {len(triples)} facts", cwd=work)
        url = publish(work, start.split("/", 1)[-1])
    pull()
    return f"Replaced the shared {name} graph on the main branch: {url}"


def rewrite(edit, message: str, change: dict | None = None) -> str:
    """Change the facts in the business's files, each file's triples at a time. A maintainer's install commits the change
    to the main branch. Given `change` (the things it is about and what it does to them), any other install proposes it as
    a merge request, as a share does, and notes it as in review until a sync shows it merged. The commit's or the merge
    request's link (or the branch pushed, when the code host gives none); empty when the main branch already has the
    change, and then this checkout is brought up to date."""
    if not maintainer() and change is None:
        raise SystemExit("Only a maintainer's install changes a fact in the organisation's knowledge.")
    if not maintainer() and not remote():
        raise SystemExit("Refused: the organisation's knowledge here has no remote and this install does not maintain it, so "
                         "the change could not be proposed. `midway org status` says where it comes from.")
    url = ""
    with worktree("rewrite") as (work, start):
        graphs = set()
        for path in sorted((work / "graphs").rglob("*.ttl")):
            had = parse(path)
            new = edit(had)
            if new != had:
                path.write_bytes(turtle(set(new))) if new else path.unlink()
                graphs.add(path.relative_to(work / "graphs").parts[0].removesuffix(".ttl"))
        if git("status", "--porcelain", cwd=work).stdout.strip():
            git("add", "-A", cwd=work)
            git("commit", "--quiet", "-m", message, cwd=work)
            target = start.split("/", 1)[-1]
            if maintainer():
                url = publish(work, target)
            else:
                branch = branch_for(message)
                url = push(work, branch, target, message, proposed_by())
                propose({"title": message, "branch": branch, "url": url, "graphs": sorted(graphs), "pending": True, **change})
                return url or f"pushed {branch}; open a merge request for it"
    pull()
    return url


def rename(iri: str, name: str) -> str:
    """Give a thing in the business's knowledge a new name. Its id stays, so everything said about it does."""
    import pyoxigraph as ox
    from .ontology import NS
    label = ox.NamedNode(NS["rdfs"] + "label")
    return rewrite(lambda had: [ox.Triple(t.subject, label, ox.Literal(name)) if t.subject.value == iri and t.predicate == label else t
                                for t in had], f"Rename to {name}")


def retract(triples, message: str) -> str:
    """Take facts that are no longer true out of the business's knowledge; git keeps the history."""
    gone = set(triples)
    return rewrite(lambda had: [t for t in had if t not in gone], message)


def without(triples, iris: set[str]) -> list:
    """The triples with nothing about these things, nor the nameless parts only they had, nor a link to them."""
    import pyoxigraph as ox
    triples, gone = list(triples), {ox.NamedNode(i) for i in iris}
    grew = True
    while grew:
        more = {t.object for t in triples if t.subject in gone and isinstance(t.object, ox.BlankNode)} - gone
        gone |= more
        grew = bool(more)
    return [t for t in triples if t.subject not in gone and t.object not in gone]


def forget(iris: set[str], message: str) -> str:
    """Take things out of the business's knowledge altogether; git keeps the history. A colleague's install proposes it."""
    return rewrite(lambda had: without(had, iris), message, {"things": sorted(iris), "change": "delete"})


def push(work: Path, branch: str, target: str, title: str, body: str) -> str:
    """Push the branch and open its merge request: by push options on GitLab, with gh on GitHub; the request's link."""
    origin = git("remote", "get-url", "origin", cwd=work).stdout.strip()
    if "github.com" in origin:
        git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", cwd=work, timeout=120)
        done = subprocess.run(["gh", "pr", "create", "--head", branch, "--base", target, "--title", title, "--body", body],
                              cwd=work, capture_output=True, text=True, timeout=120)
        return done.stdout.strip() if done.returncode == 0 else ""
    if origin.startswith(("/", "file:", ".")) or "://" not in origin and "@" not in origin:  # a local repository
        git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", cwd=work, timeout=120)
        return ""
    options = ["merge_request.create", f"merge_request.target={target}", f"merge_request.title={title}",
               f"merge_request.description={body}", "merge_request.remove_source_branch"]
    done = git("push", *[a for o in options for a in ("-o", o)], "origin", f"HEAD:refs/heads/{branch}", cwd=work, timeout=120)
    found = re.search(r"https?://\S+/-/merge_requests/\d+", done.stderr + done.stdout)
    return found[0] if found else ""


def turtle(triples) -> bytes:
    import pyoxigraph as ox
    from .ontology import NS
    return ox.serialize(sorted(triples, key=str), format=ox.RdfFormat.TURTLE,
                        prefixes={k: v for k, v in NS.items() if k != "g"})


def drop(thing: str, closed: bool = False) -> str:
    """Drop everything held about a thing, so it is not shared; with closed, also forget a delete or reword of it that this
    install proposed and whose merge request was closed unmerged."""
    import pyoxigraph as ox
    from .ontology import Ontology, graph, iri, short
    node = ox.NamedNode(iri(thing))
    name, o = short(node), Ontology()
    held = [n for n in o.graph_names() if n.startswith((HELD, RAISED))
            and next(iter(o.store.quads_for_pattern(node, None, None, graph(n))), None)]
    if held:
        o.update(" ;\n".join(f"DELETE WHERE {{ GRAPH g:{n} {{ <{node.value}> ?p ?o }} }}" for n in held), graphs=set(held))
        o.save(f"Dropped held facts about {name}")
    forgot = settle(o, node.value) if closed else 0
    said = [f"Dropped what was held about {name}." if held else f"Nothing is held about {name}."]
    if forgot:
        said.append(f"The merge request this install opened to change {name} is forgotten, as closed.")
    elif in_review(node.value):
        said.append(f"A merge request this install opened to change {name} is in review: once it is closed unmerged, "
                    f"`midway org drop --closed {name}`.")
    return " ".join(said)


def refresh_shared(o, name: str) -> str:
    """After a run changed a shared graph in this process (a journeys run's visits, say), a maintainer's install pushes
    the whole graph as it now stands; elsewhere the new facts stay held here, as any fact for a shared graph does."""
    import pyoxigraph as ox
    from .ontology import graph
    g = graph(name)
    if g not in o.shared and not (joined() and maintainer()):
        return ""
    if not maintainer():
        return f"The {name} graph is the organisation's: this install keeps the run's new facts held."
    triples = {ox.Triple(q.subject, q.predicate, q.object) for gr in (g, graph(HELD + name))
               for q in o.store.quads_for_pattern(None, None, None, gr)}
    if not triples:
        return f"The {name} graph would be empty, so it is left as it is."
    note = replace(name, turtle(triples).decode())
    o.update(f"DROP SILENT GRAPH g:{HELD}{name}", graphs={HELD + name})
    o.save(f"Shared the {name} graph from this run")
    return note


# ----- for the repository's maintainers and its CI -----

def write_files(to: Path, name: str, triples: list, folder: bool):
    """A graph as the repository's files: graphs/<graph>.ttl, or one file per thing."""
    path = to / "graphs"
    for part, ts in (by_thing(triples) if folder else {"": triples}).items():
        file = path / name / f"{part}.ttl" if folder else path / f"{name}.ttl"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(turtle(ts))


def export(names: list[str], to: Path, folder: bool = False) -> list[str]:
    """Write graphs from this install as the repository's files: graphs/<graph>.ttl, or one file per thing."""
    import pyoxigraph as ox
    from .ontology import Ontology, graph
    o, written = Ontology(), []
    for name in names:
        ts = [ox.Triple(q.subject, q.predicate, q.object) for q in o.store.quads_for_pattern(None, None, None, graph(name))]
        if not ts:
            raise SystemExit(f"This install has no {name} graph.")
        refused = [f"the {name} graph is this install's own"] if personal(name) else problems(ts, set())
        if refused:
            raise SystemExit("Not exported, because some facts are personal or secret:\n- " + "\n- ".join(refused))
        write_files(to, name, ts, folder)
        written.append(f"{name}: {len(ts)} facts")
    return written


def check() -> int:
    """The repository's own check, for its CI: every file parses, fits the shapes, and holds nothing personal or secret."""
    import pyoxigraph as ox
    from .ontology import Ontology, graph
    o = Ontology()  # loading parses every file
    ok, report = o.validate()
    found = [] if ok else [report[:4000]]
    shared = [ox.Triple(q.subject, q.predicate, q.object) for g in files() for q in o.store.quads_for_pattern(None, None, None, graph(g))]
    found += problems(shared, set())
    print("\n".join(found) if found else f"Shared knowledge is valid: {len(files())} graphs, {len(shared)} facts.")
    return 1 if found else 0


def status() -> str:
    from .ontology import DATA, Ontology, graph
    if not joined():
        return "This install reads no shared knowledge. `midway org join <repository>` joins one; `midway org start` starts one."
    o = Ontology()
    head = git("log", "-1", "--format=%h %cs", check=False).stdout.strip()
    place = (f"{remote()}, synced {settings().get('org', {}).get('synced', 'never')}" if remote()
             else "on this machine only: `midway org publish <repository>` puts it where colleagues can join it")
    lines = [f"Personal knowledge: {DATA} (this install only).",
             f"Business knowledge: {ORG} at {head or 'its start'}, {place}.",
             "Graphs: " + ", ".join(f"{g} ({len(p)} file{'s' * (len(p) != 1)})" for g, p in files().items())]
    for prefix, what in ((HELD, "Held, not yet shared"), (RAISED, "In review")):
        counts = {n[len(prefix):]: len(list(o.store.quads_for_pattern(None, None, None, graph(n))))
                  for n in o.graph_names() if n.startswith(prefix)}
        if any(counts.values()):
            lines.append(f"{what}: " + ", ".join(f"{g} {c} facts" for g, c in counts.items() if c))
    record = proposals()
    pending = [p for p in record if p.get("pending")]
    if pending:
        lines.append("Changes in review: " + "; ".join(f"{p['title']} ({p['url'] or p['branch']})" for p in pending))
    recent = record[-5:]
    if recent:
        lines.append("Shared lately:")
        lines += [f"- {p['at'][:10]} {p['title']}: {p['url'] or p['branch']}" for p in recent]
    return "\n".join(lines)
