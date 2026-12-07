"""Smoke tests: run `bin/midway` against a throwaway Midway home and check what it refuses, keeps and prints.

    python3 tests/smoke.py          # every test
    python3 tests/smoke.py -k tools # those whose name mentions tools

Each test gets its own MIDWAY_HOME and MIDWAY_ORG in a temporary folder, so the real install is never touched.
Standard library only; bin/midway brings its own dependencies through uv.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

MIDWAY = Path(__file__).resolve().parents[1] / "bin" / "midway"

INSTALL = """
id:installation-this a mw:Installation ; mw:principal id:person-sam-taylor ; mw:orchestrator id:orchestrator-alex ;
    mw:organisation id:organisation-this .
id:orchestrator-alex a mw:Orchestrator ; rdfs:label "Alex" ; mw:pronouns "they/them" ; mw:represents id:person-sam-taylor .
id:person-sam-taylor a mw:Person ; rdfs:label "Sam Taylor" ; foaf:nick "Sam" ; mw:worksFor id:organisation-this .
id:organisation-this a mw:Organisation ; rdfs:label "Example Org" .
"""

GUIDE_LIMIT = 3748  # characters of context/guide.md


class Midway(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name) / "home"
        self.env = {**os.environ, "MIDWAY_HOME": str(home), "MIDWAY_ORG": str(home / "org"),
                    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
                    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
                    # no desktop app and no scheduled tasks, unless a test makes them: never this machine's own
                    "CLAUDE_CONFIG_DIR": str(Path(self.tmp.name) / "claude"),
                    # session start asks launchd or systemd which jobs are scheduled: never this machine's own
                    "XDG_CONFIG_HOME": str(Path(self.tmp.name) / "config")}
        self.env.pop("CLAUDE_CODE_ENTRYPOINT", None)
        fakes = Path(self.tmp.name) / "fakebin"
        fakes.mkdir()
        (fakes / "launchctl").write_text(
            '#!/bin/sh\n[ -n "$FAKE_SCHEDULER_HANGS" ] && sleep 30\nstate="$MIDWAY_HOME/loaded"\ntouch "$state"\ncase "$1" in\n'
            '  list) echo "PID Status Label"; sed "s/^/- 0 /" "$state";;\n'
            '  bootstrap) basename "$3" .plist >> "$state";;\n'
            '  bootout) grep -vx "${2##*/}" "$state" > "$state.new"; mv "$state.new" "$state"; exit 3;;\nesac\n')
        (fakes / "systemctl").write_text(
            '#!/bin/sh\n[ -n "$FAKE_SCHEDULER_HANGS" ] && sleep 30\nstate="$MIDWAY_HOME/loaded"\ntouch "$state"\nshift\ncase "$1" in\n'
            '  enable) echo "$3" >> "$state";;\n'
            '  disable) grep -vx "$3" "$state" > "$state.new"; mv "$state.new" "$state";;\n'
            '  is-enabled) shift; for u in "$@"; do grep -qx "$u" "$state" && echo enabled || echo disabled; done;;\nesac\n')
        for tool in ("launchctl", "systemctl"):
            (fakes / tool).chmod(0o755)
        self.env["PATH"] = f"{fakes}:{self.env['PATH']}"

    def tearDown(self):
        self.tmp.cleanup()

    def midway(self, *args, stdin: str = "", ok: bool = True) -> str:
        done = subprocess.run([str(MIDWAY), *args], input=stdin, capture_output=True, text=True, env=self.env, timeout=300)
        out = done.stdout + done.stderr
        if ok:
            self.assertEqual(done.returncode, 0, out)
        else:
            self.assertNotEqual(done.returncode, 0, out)
        return out

    def add(self, turtle: str, graph: str = "lessons", ok: bool = True) -> str:
        return self.midway("know", "add", "--graph", graph, stdin=turtle, ok=ok)

    def rows(self, *args) -> list[dict]:
        """A table the CLI printed, as rows."""
        lines = self.midway(*args).splitlines()
        if not lines or lines[0] == "(nothing)":
            return []
        head = lines[0]
        starts = [i for i, ch in enumerate(head) if ch != " " and (i == 0 or head[i - 1] == " ")]
        names = head.split()
        return [{n: line[s:e].strip() for n, s, e in zip(names, starts, starts[1:] + [None])} for line in lines[1:]]

    # ----- writes are checked -----

    def test_a_rule_is_saved_dated_and_found(self):
        self.add('id:lesson-one a mw:Lesson ; rdfs:label "One" ; mw:statement "Do one thing." ; mw:evidence "Seen in a test." .')
        self.assertIn("Do one thing.", self.midway("know", "find", "one thing"))
        dated = self.midway("know", "sparql", "ASK { id:lesson-one dcterms:created ?d FILTER(DATATYPE(?d) = xsd:date) }")
        self.assertEqual(dated.strip(), "True")

    def test_invalid_turtle_is_refused_with_a_message(self):
        out = self.add('id:lesson-a a mw:Lesson ; mw:statement "x" ', ok=False)
        self.assertIn("Not valid Turtle, so nothing was added", out)
        self.assertNotIn("Traceback", out)

    def test_a_rule_without_a_source_is_refused(self):
        self.assertIn("where it came from", self.add('id:rule-x a mw:Rule ; mw:statement "x" .', ok=False))

    def typed(self, *args, answer: str) -> str:
        """Run with a terminal on stdin and the answer typed into it, as the principal would."""
        import pty
        main, sub = pty.openpty()
        os.write(main, answer.encode() + b"\n")
        try:
            done = subprocess.run([str(MIDWAY), *args], stdin=sub, capture_output=True, text=True, env=self.env, timeout=300)
        finally:
            os.close(sub)
            os.close(main)
        return done.stdout + done.stderr

    def test_permissions_come_from_the_principals_rules_and_only_the_principal_applies_them(self):
        self.add(INSTALL, graph="install")
        rule = 'mw:statement "x" ; mw:evidence "e" ; mw:appliesTo id:person-sam-taylor'
        for bad in ('"rm -rf"', '"Bash"', '"Bash(*)"', '"Bash(:*)"', '"Read(**)"', '"WebFetch(domain:*)"', '"mcp__github"'):
            self.assertIn("one Claude Code permission rule", self.add(f"id:policy-x a mw:Policy ; {rule} ; mw:permits {bad} .",
                                                                        graph="principal", ok=False))
        self.assertIn("Only a rule", self.add(f'id:x {rule} ; mw:permits "Bash(ls:*)" .', graph="principal", ok=False))
        self.assertIn("invisible formatting", self.add('id:policy-y a mw:Policy ; mw:statement "Fine.\\u202e" ; '
                                                       'mw:evidence "e" ; mw:appliesTo id:person-sam-taylor ; mw:permits "Bash(ls:*)" .',
                                                       graph="principal", ok=False))
        self.env["MIDWAY_JOB"] = "wiki"
        self.assertIn("never writes what lets sessions act", self.add(f'id:policy-z a mw:Policy ; {rule} ; mw:permits "Bash(ls:*)" .',
                                                                      graph="principal", ok=False))
        escaped = "<urn:midway:\\u0070ermits>"  # the same term, spelt with an escape: still refused
        self.assertIn("never writes what lets sessions act", self.add(f'id:policy-z a mw:Policy ; {rule} ; {escaped} "Bash(ls:*)" .',
                                                                      graph="principal", ok=False))
        del self.env["MIDWAY_JOB"]
        self.add('id:policy-archive a mw:Policy ; mw:statement "Archive finished sessions without asking." ; mw:evidence "Said in a '
                 'session." ; mw:appliesTo id:person-sam-taylor ; mw:permits "mcp__sessions__archive_session" .\n'
                 f'id:policy-old a mw:Policy ; {rule} ; mw:permits "Bash(old:*)" ; mw:retired true .', graph="principal")
        self.add(f'id:lesson-elsewhere a mw:Lesson ; {rule} ; mw:permits "Bash(curl:*)" .', graph="lessons")
        target = Path(self.tmp.name) / "dotfiles" / "settings.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"permissions": {"allow": ["Read"], "deny": ["Bash(rm -rf *)"]}, "theme": "dark"}))
        settings = Path(self.tmp.name) / "settings.json"
        settings.symlink_to(target)
        before = target.read_text()
        shown = self.midway("permissions", "--settings", str(settings))
        self.assertIn("permissions.allow + mcp__sessions__archive_session", shown)
        self.assertIn("autoMode.allow    + Archive finished sessions without asking.", shown)
        self.assertNotIn("Bash(old:*)", shown, "a retired rule permits nothing")
        self.assertNotIn("Bash(curl:*)", shown, "only the principal's own graph permits anything")
        self.assertEqual(target.read_text(), before, "shown only, unless --apply")
        self.env.pop("CLAUDECODE", None)
        self.assertIn("terminal of their own", self.midway("permissions", "--settings", str(settings), "--apply", ok=False))
        self.env["CLAUDECODE"] = "1"
        self.assertIn("terminal of their own", self.typed("permissions", "--settings", str(settings), "--apply", answer="apply"))
        del self.env["CLAUDECODE"]
        self.assertIn("Nothing written", self.typed("permissions", "--settings", str(settings), "--apply", answer="yes"))
        self.assertIn("Nothing written", self.typed("permissions", "--settings", str(settings), "--apply", answer=chr(4)))
        self.assertEqual(target.read_text(), before)
        self.assertIn("the old file is kept", self.typed("permissions", "--settings", str(settings), "--apply", answer="apply"))
        self.assertTrue(settings.is_symlink(), "a linked settings file is changed where it lives")
        after = json.loads(target.read_text())
        self.assertEqual(after["permissions"], {"allow": ["Read", "mcp__sessions__archive_session"], "deny": ["Bash(rm -rf *)"]})
        self.assertEqual(after["autoMode"], {"allow": ["$defaults", "Archive finished sessions without asking."]},
                         "Claude Code's own auto-mode rules are kept")
        self.assertEqual(after["theme"], "dark")
        self.assertEqual([json.loads(b.read_text()) for b in target.parent.glob("settings.json.bak-*")], [json.loads(before)])
        self.assertIn("Nothing to add", self.midway("permissions", "--settings", str(settings), "--apply"))
        # one entry from two rules is added once; a rule retired later is named as no longer permitted, never removed
        self.add('id:policy-again a mw:Policy ; mw:statement "Archive sessions." ; mw:evidence "e" ; '
                 'mw:appliesTo id:person-sam-taylor ; mw:permits "mcp__sessions__archive_session" .', graph="principal")
        self.midway("know", "retire", "id:policy-archive")
        shown = self.midway("permissions", "--settings", str(settings))
        self.assertIn("autoMode.allow    - Archive finished sessions without asking.", shown)
        self.assertNotIn("permissions.allow - mcp__sessions__archive_session", shown, "another live rule still permits it")
        self.assertEqual(json.loads(target.read_text())["permissions"]["allow"], ["Read", "mcp__sessions__archive_session"])
        # with no settings file and no rule, nothing is written
        self.midway("know", "retire", "id:policy-again")
        self.assertIn("No rule of the principal's permits anything", self.midway("permissions", "--settings", str(Path(self.tmp.name) / "none.json")))
        self.assertFalse((Path(self.tmp.name) / "none.json").exists())

    def test_a_rule_under_another_namespace_is_refused_and_named(self):
        """A rule written with Midway's term names under another namespace matches no query: it is refused on the way in,
        and one already held is named by validate and at session start, never skipped in silence."""
        lookalike = ('@prefix x: <https://example.org/ontology#> .\n<https://example.org/id/rule-x> a x:Policy ; '
                     'x:statement "Say hello." ; x:evidence "e" ; x:appliesTo id:person-sam-taylor ; x:appliesAt "always" .')
        self.add(INSTALL, graph="install")
        out = self.add(lookalike, graph="principal", ok=False)
        self.assertIn("https://example.org/ontology#statement", out)
        self.assertIn("mw:statement", out)
        self.assertNotIn("Say hello.", self.midway("know", "find", "hello"))
        # held already, as an older version or a hand edit would leave it: validate and session start name it
        trig = Path(self.env["MIDWAY_HOME"]) / "ontology.trig"
        trig.write_text(trig.read_text() + "\n@prefix x: <https://example.org/ontology#> .\n<urn:midway:graph:principal> {\n"
                        + lookalike.split("\n", 1)[1].replace("id:person-sam-taylor", "<urn:midway:id:person-sam-taylor>") + "\n}\n")
        self.assertIn("x:statement", self.midway("know", "sparql", "SELECT ?p WHERE { ?s ?p \"Say hello.\" }").replace(
            "https://example.org/ontology#", "x:"))
        report = self.midway("know", "validate")
        self.assertIn("https://example.org/ontology#appliesTo", report)
        self.assertIn("mw:appliesTo", report)
        context = self.midway("context")
        self.assertNotIn("Say hello.", context)
        self.assertIn("1 entry is written under a namespace Midway does not read", context)

    def test_another_vocabularys_terms_are_its_own(self):
        self.add(INSTALL, graph="install")
        out = self.add('@prefix schema: <https://schema.org/> .\nid:person-sam-taylor schema:email "sam@example.com" ; '
                       'schema:jobTitle "Developer" .', graph="install")
        self.assertNotIn("namespace", out)
        self.assertNotIn("schema.org", self.midway("know", "validate"))
        self.assertIn("mw:appliesAt", self.add('@prefix w: <https://midway.example/ns#> .\nid:lesson-w a mw:Lesson ; mw:statement "w" ; '
                                               'mw:evidence "e" ; w:appliesAt "always" .', ok=False), "a namespace that names Midway")

    def test_a_term_the_schema_lacks_is_kept_with_a_warning(self):
        out = self.add('id:lesson-one a mw:Lesson ; rdfs:label "One" ; mw:statement "Do one thing." ; mw:evidence "e" ; '
                       'mw:secton "Intro" .')
        self.assertIn("mw:secton", out)
        self.assertIn("Saved to the lessons graph.", out)
        self.assertIn("mw:secton", self.midway("know", "validate"))
        self.assertNotIn("namespace Midway does not read", self.midway("context"))

    def test_a_link_to_an_unknown_thing_is_refused(self):
        out = self.add('id:rule-x a mw:Rule ; mw:statement "x" ; mw:evidence "e" ; mw:appliesTo id:system-mistyped .', ok=False)
        self.assertIn("does not know", out)

    def test_a_link_to_a_schema_entry_is_accepted(self):
        self.add('id:rule-x a mw:Rule ; mw:statement "x" ; mw:evidence "e" ; mw:appliesTo mw:Tracker .')

    def test_retired_written_as_text_is_refused(self):
        self.assertIn("true or false", self.add('id:rule-x a mw:Rule ; mw:statement "x" ; mw:evidence "e" ; mw:retired "true" .', ok=False))

    def test_a_source_given_as_text_is_refused(self):
        self.add('id:rule-x a mw:Rule ; mw:statement "x" ; prov:wasDerivedFrom "a chat" .', ok=False)

    def test_an_environment_tier_is_one_of_the_known_ones(self):
        self.add('id:environment-x a mw:Environment ; rdfs:label "X" ; mw:tier "prod" .', graph="code", ok=False)
        self.add('id:environment-x a mw:Environment ; rdfs:label "X" ; mw:tier "production" .', graph="code")

    def test_a_persons_account_is_a_typed_thing(self):
        person = 'id:person-sam a mw:Person ; rdfs:label "Sam" ; mw:hasAccount id:account-host-sam .\n'
        self.assertIn("does not know", self.add(person, graph="people", ok=False))
        self.add(person + 'id:account-host-sam a foaf:OnlineAccount ; rdfs:label "Sam on the code host" ; mw:username "sam" ; '
                 'prov:wasDerivedFrom <https://code.example.com/sam> .', graph="people")

    # ----- retiring -----

    def test_retire_drops_a_rule_from_the_queries(self):
        self.add('id:lesson-old a mw:Lesson ; rdfs:label "Old" ; mw:statement "The old way." ; mw:evidence "e" .')
        self.midway("know", "retire", "id:lesson-old")
        self.assertNotIn("The old way.", self.midway("know", "run", "rules-for", "text=way"))

    def test_retire_by_a_new_rule_supersedes_the_old(self):
        self.add('id:lesson-old a mw:Lesson ; rdfs:label "Old" ; mw:statement "The old way." ; mw:evidence "e" .')
        self.add('id:lesson-new a mw:Lesson ; rdfs:label "New" ; mw:statement "The new way." ; mw:evidence "e" .')
        self.midway("know", "retire", "lesson-old", "--by", "id:lesson-new")
        found = self.midway("know", "run", "rules-for", "text=way")
        self.assertIn("The new way.", found)
        self.assertNotIn("The old way.", found)
        self.assertEqual(self.midway("know", "sparql", "ASK { id:lesson-new mw:supersedes id:lesson-old }").strip(), "True")

    def test_retire_an_unknown_thing_is_refused(self):
        self.assertIn("knows nothing", self.midway("know", "retire", "id:lesson-never", ok=False))

    def test_reword_replaces_one_rules_statement_and_keeps_the_rest(self):
        self.add(INSTALL, graph="install")
        self.add('id:convention-brief a mw:Convention ; rdfs:label "Brief" ; mw:appliesTo id:person-sam-taylor ; '
                 'mw:appliesAt "always" ; mw:statement "Be brief." ; mw:evidence "e" .', graph="principal")
        out = self.midway("know", "reword", "id:convention-brief", 'Be brief: three lines at most, "plain" words.')
        self.assertIn("Reworded id:convention-brief in the principal graph.", out)
        self.assertIn("of 9,500 characters", out)  # an "always" rule: session start's room is reported
        kept = self.midway("know", "sparql", 'ASK { GRAPH g:principal { id:convention-brief mw:statement '
                           '"Be brief: three lines at most, \\"plain\\" words." ; mw:appliesAt "always" ; dcterms:created ?d } '
                           'FILTER NOT EXISTS { id:convention-brief mw:statement "Be brief." } }')
        self.assertEqual(kept.strip(), "True")
        self.midway("know", "reword", "convention-brief", stdin="From stdin.\n")
        self.assertIn("From stdin.", self.midway("know", "run", "principal-rules"))

    def test_reword_is_refused_without_one_held_statement(self):
        self.assertIn("holds no statement", self.midway("know", "reword", "id:lesson-never", "x", ok=False))
        self.add('id:lesson-two a mw:Lesson ; rdfs:label "Two" ; mw:statement "One way." ; mw:evidence "e" .')
        self.add('id:lesson-two mw:statement "Another way." .', graph="interview")
        self.assertIn("more than one graph", self.midway("know", "reword", "id:lesson-two", "A third way.", ok=False))
        self.assertIn("Give the new statement", self.midway("know", "reword", "id:lesson-two", stdin=" ", ok=False))

    # ----- reasoning -----

    def test_inference_follows_a_long_chain(self):
        people = "".join(f'id:person-{i} a mw:Person ; rdfs:label "P{i}" .\n' for i in range(5))
        # manages is the inverse of reportsTo, which is a sub-property of the transitive inReportingLineOf
        links = "".join(f"id:person-{i} mw:manages id:person-{i + 1} .\n" for i in range(4))
        self.add(people + links, graph="people")
        self.assertEqual(self.midway("know", "sparql", "ASK { id:person-4 mw:inReportingLineOf id:person-0 }").strip(), "True")

    # ----- tools -----

    def test_mcp_comes_before_the_command_line_without_a_priority(self):
        self.add("""
            id:tool-tracker a mw:Tool ; rdfs:label "Tracker" ; mw:provides mw:Tracker ;
                mw:reachedBy id:binding-a-cli, id:binding-z-mcp, id:binding-old-mcp .
            id:binding-a-cli a mw:Binding ; rdfs:label "CLI" ; mw:mode "cli" ; mw:command "tracker" .
            id:binding-z-mcp a mw:Binding ; rdfs:label "MCP" ; mw:mode "mcp" ; mw:mcpServer "tracker" .
            id:binding-old-mcp a mw:Binding ; rdfs:label "Old" ; mw:mode "mcp" ; mw:mcpServer "old" ; mw:retired true .
        """, graph="tools")
        modes = [r["mode"] for r in self.rows("know", "run", "tools", "capability=tracker")]
        self.assertEqual(modes, ["mcp", "cli"])

    def test_a_stated_priority_wins(self):
        self.add("""
            id:tool-host a mw:Tool ; rdfs:label "Host" ; mw:provides mw:CodeHost ; mw:reachedBy id:binding-api, id:binding-mcp .
            id:binding-api a mw:Binding ; rdfs:label "API" ; mw:mode "api" ; mw:priority 1 .
            id:binding-mcp a mw:Binding ; rdfs:label "MCP" ; mw:mode "mcp" ; mw:mcpServer "host" ; mw:priority 2 .
        """, graph="tools")
        self.assertEqual([r["mode"] for r in self.rows("know", "run", "tools", "capability=code host")], ["api", "mcp"])

    def test_a_retired_tool_is_not_offered(self):
        self.add('id:tool-old a mw:Tool ; rdfs:label "Old" ; mw:provides mw:Wiki ; mw:retired true .', graph="tools")
        self.assertEqual(self.rows("know", "run", "tools", "capability=wiki"), [])

    # ----- queries and stats -----

    def test_every_named_query_runs(self):
        params = {"describe": "thing=x", "find": "text=x", "journeys-for-repo": "repo=x", "reporting-line": "name=x",
                  "rules-for": "text=x", "tools": "capability=x"}
        for query in (Path(__file__).resolve().parents[1] / "ontology" / "queries").glob("*.rq"):
            with self.subTest(query=query.stem):
                self.midway("know", "run", query.stem, *([params[query.stem]] if query.stem in params else []))

    def test_gaps_names_a_repository_with_no_system(self):
        self.add('id:repository-lonely a mw:Repository ; rdfs:label "lonely" .', graph="code")
        gaps = self.rows("know", "run", "gaps")
        self.assertIn(("repository serves no system", "lonely"), [(g["gap"], g["label"]) for g in gaps])

    def test_principal_is_one_row_when_its_facts_are_in_more_than_one_graph(self):
        self.add(INSTALL, graph="install")
        self.add('id:person-sam-taylor rdfs:label "Sam Taylor" . id:organisation-this rdfs:label "Example Org" .', graph="principal")
        rows = self.rows("know", "run", "principal")
        self.assertEqual([(r["principalName"], r["callName"], r["organisationName"]) for r in rows], [("Sam Taylor", "Sam", "Example Org")])

    def test_stats_count_each_thing_once_and_leave_out_the_schema(self):
        self.add('id:policy-one a mw:Policy ; rdfs:label "One" ; mw:statement "One." ; mw:evidence "e" .')
        stats = {r["class"]: r["things"] for r in self.rows("know", "stats")}
        self.assertEqual(stats, {"mw:Policy": "1"})

    # ----- the session context and the business's knowledge -----

    def test_context_fits_what_claude_code_keeps(self):
        self.add(INSTALL, graph="install")
        rules = "".join(f'id:convention-c{i} a mw:Convention ; rdfs:label "C{i}" ; mw:appliesTo id:person-sam-taylor ; '
                        f'mw:appliesAt "always" ; mw:statement "{"Do this carefully. " * 20}" ; mw:evidence "e" .\n' for i in range(12))
        self.add(rules, graph="principal")
        out = self.midway("context")
        self.assertIn("You are Alex", out)
        self.assertLessEqual(len(out), 9500 + 1)

    def test_the_guide_never_grows(self):
        """Session start prints the guide in full before the principal's rules, so its room comes out of theirs."""
        guide = MIDWAY.parents[1] / "context" / "guide.md"
        self.assertLessEqual(len(guide.read_text()), GUIDE_LIMIT, "Make room in the guide before adding to it.")
        self.add(INSTALL, graph="install")
        print(f"\nSession start with the guide and no rules: {len(self.midway('context')):,} characters", end=" ", flush=True)

    def test_always_rules_that_would_overflow_are_named_not_cut_off(self):
        self.add(INSTALL, graph="install")
        rules = "".join(f'id:convention-c{i:02} a mw:Convention ; rdfs:label "Rule {i:02}" ; mw:appliesTo id:person-sam-taylor ; '
                        f'mw:appliesAt "always" ; mw:statement "Statement {i:02}. {"Do this carefully. " * (15 + i)}" ; '
                        f'mw:evidence "e" .\n' for i in range(30))
        added = self.add(rules, graph="principal")
        self.assertIn("Warning: it is full", added)
        out = self.midway("context")
        self.assertLessEqual(len(out), 9500 + 1)
        self.assertIn("do not fit here", out)
        for i in range(30):  # every rule is printed whole or named, never cut off part-way
            printed = f"Statement {i:02}. {'Do this carefully. ' * (15 + i)}".strip() in out
            self.assertTrue(printed or f"Rule {i:02}" in out, f"rule {i} is missing")
        self.assertNotIn("Statement 29.", out)  # the longest go first

    def test_know_add_says_how_full_session_start_is(self):
        self.add(INSTALL, graph="install")
        added = self.add('id:convention-short a mw:Convention ; rdfs:label "Short" ; mw:appliesTo id:person-sam-taylor ; '
                         'mw:appliesAt "always" ; mw:statement "Be brief." ; mw:evidence "e" .', graph="principal")
        self.assertIn("of 9,500 characters", added)
        self.assertNotIn("Warning", added)

    def test_a_business_fact_naming_the_principal_is_refused(self):
        self.add(INSTALL, graph="install")
        self.midway("org", "start", "--name", "Example Org")
        refused = self.add('id:rule-x a mw:Rule ; mw:statement "x" ; mw:evidence "e" ; mw:appliesTo id:person-sam-taylor .',
                           graph="interview", ok=False)
        self.assertIn("personal", refused)
        self.add('id:rule-y a mw:Rule ; mw:statement "y" ; mw:evidence "e" ; mw:appliesTo id:organisation-this .', graph="interview")
        self.assertIn("valid", self.midway("org", "check"))

    # ----- operations: any store or system, named by the ontology -----

    def test_shared_secrets_come_from_the_operations_the_ontology_names(self):
        store = Path(self.tmp.name) / "store"
        store.mkdir()
        (store / "DATABASE_PASSWORD").write_text("not-a-real-value\n")
        self.add(f"""
            id:tool-team-store a mw:Tool ; rdfs:label "Team store" ; mw:provides mw:SharedSecrets ; mw:reachedBy id:binding-team-store .
            id:binding-team-store a mw:Binding ; rdfs:label "Team store CLI" ; mw:mode "cli" ; mw:command "ls" ;
                mw:operation "list=ls {store}" , "read=cat {store}/{{name}}" , "write=cat > {store}/{{name}}" .
        """, graph="tools")
        out = self.midway("secret", "pull", "--dry-run")
        self.assertIn("Team store shares: DATABASE_PASSWORD", out)
        self.assertNotIn("not-a-real-value", out)

    def test_no_shared_secrets_store_says_what_to_add(self):
        self.assertIn("mw:operation", self.midway("secret", "pull", "--dry-run", ok=False))

    def test_an_operation_is_name_equals_command(self):
        out = self.add('id:binding-bad a mw:Binding ; rdfs:label "Bad" ; mw:mode "cli" ; mw:operation "read cat" .', graph="tools", ok=False)
        self.assertIn("NAME=command", out)

    def test_a_change_is_closed_through_the_system_the_ontology_names(self):
        self.add("""
            id:tool-changes a mw:Tool ; rdfs:label "Changes" ; mw:provides mw:ChangeManagement ; mw:reachedBy id:binding-changes .
            id:binding-changes a mw:Binding ; rdfs:label "Changes CLI" ; mw:mode "cli" ;
                mw:operation "show=echo record {id}" , "close=echo closed {id} as {status} because {reason}" .
        """, graph="tools")
        self.assertIn("record CHG-1", self.midway("change", "show", "CHG-1"))
        self.assertIn("closed CHG-1; true as Failed because it broke",  # one quoted word each: the ; is never run
                      self.midway("change", "close", "CHG-1; true", "--as", "Failed", "--reason", "it broke"))

    def test_a_change_records_only_its_close_out_fields(self):
        written = Path(self.tmp.name) / "written.json"
        self.add(f"""
            id:tool-changes a mw:Tool ; rdfs:label "Changes" ; mw:provides mw:ChangeManagement ; mw:reachedBy id:binding-changes .
            id:binding-changes a mw:Binding ; rdfs:label "Changes CLI" ; mw:mode "cli" ;
                mw:operation "record=cp {{file}} {written} && echo recorded {{id}}" .
        """, graph="tools")
        given = Path(self.tmp.name) / "close-out.json"
        given.write_text(json.dumps({"implementation_record": "Deployed v1.2.3.", "validation": "Journeys passed.",
                                     "evidence": "https://example.com/run/1", "status": "Completed", "note": ""}))
        out = self.midway("change", "record", "CHG-1", "--file", str(given))
        self.assertIn("recorded CHG-1", out)
        self.assertIn("Left out, as they are not close-out fields: status", out)
        self.assertEqual(json.loads(written.read_text()), {"implementation_record": "Deployed v1.2.3.",
                                                           "validation": "Journeys passed.", "evidence": "https://example.com/run/1"})
        given.write_text(json.dumps({"status": "Completed"}))
        self.assertIn("none of the close-out fields", self.midway("change", "record", "CHG-1", "--file", str(given), ok=False))
        self.assertIn("needs --file", self.midway("change", "record", "CHG-1", ok=False))

    def test_a_refused_change_record_names_the_fields_it_sent_and_where_they_are_set(self):
        """A tool that takes only some close-out fields refuses the lot: the session is told which went and where the list lives."""
        self.add("""
            id:tool-changes a mw:Tool ; rdfs:label "Changes" ; mw:provides mw:ChangeManagement ; mw:reachedBy id:binding-changes .
            id:binding-changes a mw:Binding ; rdfs:label "Changes CLI" ; mw:mode "cli" ;
                mw:operation "record=echo HTTP 422 for {id}. >&2 && false" .
        """, graph="tools")
        given = Path(self.tmp.name) / "close-out.json"
        given.write_text(json.dumps({"implementation_record": "Deployed v1.2.3.", "validation": "Journeys passed.", "status": "Completed"}))
        out = self.midway("change", "record", "CHG-1", "--file", str(given), ok=False)
        self.assertIn("Changes could not record CHG-1: HTTP 422 for CHG-1. It was sent implementation_record, validation: ", out)
        self.assertIn("RECORD_FIELDS", out)
        deliver = (MIDWAY.parents[1] / "skills" / "deliver" / "SKILL.md").read_text()
        self.assertIn("RECORD_FIELDS", deliver)  # the skill says where the tool's own fields are named

    # ----- refresh jobs run unattended -----

    def fake_claude(self) -> Path:
        """A stand-in for claude that notes the environment a job's session gets."""
        fake = Path(self.tmp.name) / "claude"
        fake.write_text('#!/bin/sh\nenv > "$MIDWAY_HOME/job-env"\necho "Digest: nothing to do."\n')
        fake.chmod(0o755)
        self.env["MIDWAY_CLAUDE"] = str(fake)
        return Path(self.env["MIDWAY_HOME"]) / "job-env"

    def test_a_job_signs_in_to_git_through_the_code_hosts_tool_and_never_prompts(self):
        noted = self.fake_claude()
        self.add("""
            id:tool-host a mw:Tool ; rdfs:label "Host" ; mw:provides mw:CodeHost ; mw:provider "github" ; mw:reachedBy id:binding-host .
            id:binding-host a mw:Binding ; rdfs:label "Host CLI" ; mw:mode "cli" ; mw:command "gh" .
        """, graph="tools")
        self.assertIn("Digest: nothing to do.", self.midway("jobs", "run", "wiki"))
        env = dict(line.split("=", 1) for line in noted.read_text().splitlines() if "=" in line)
        self.assertEqual(env["MIDWAY_JOB"], "wiki")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual([env["GIT_CONFIG_VALUE_0"], env["GIT_CONFIG_VALUE_1"]], ["", "!gh auth git-credential"])

    def test_a_jobs_own_session_never_starts_the_job_again(self):
        noted = self.fake_claude()
        self.env["MIDWAY_JOB"] = "code"
        self.assertIn("already the 'code' job", self.midway("jobs", "run", "code", ok=False))
        self.assertFalse(noted.exists())

    def test_a_scheduled_job_keeps_no_midway_copys_own_bin_on_its_path(self):
        """Claude Code puts the plugin's bin on a session's PATH. A job installed from that session must not keep it:
        an update removes that copy, and a job reaches Midway through the launcher."""
        copy, other = str(MIDWAY.parent), str(Path(self.tmp.name) / "bin")
        env = {**self.env, "PATH": ":".join([copy, other, "/usr/bin", "/bin"]), "PYTHONPATH": str(MIDWAY.parents[1] / "lib")}
        done = subprocess.run([sys.executable, "-c", "from midway import jobs; print(jobs.environment()['PATH'])"],
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip().split(":"), [other, "/usr/bin", "/bin"])

    # ----- deploys: one guarded production job, through the tool the ontology names -----

    def deploy_tool(self, barred: str = "", guards: bool = True) -> Path:
        """A deploy tool and a change-management tool that read and write files: job-<id>.json before the job is
        played, after-<id>.json once played, played-<id> holding the project it was played for, change-<id>."""
        d = Path(self.tmp.name) / "deploys"
        d.mkdir(exist_ok=True)
        env = ' , '.join(f'"{pair}"' for pair in (
            "DEPLOY_SCOPE=example/", "DEPLOY_JOBS=deploy_production deploy_eu", r"RELEASE_TAG=v\\d+(\\.\\d+)+",
            "DEPLOY_CHANGE_STATUS=Implementing", *([f"DEPLOY_BARRED={barred}"] if barred else []))) if guards else '"OTHER=x"'
        self.add(f"""
            id:tool-deployer a mw:Tool ; rdfs:label "Deployer" ; mw:provides mw:Deploy ; mw:reachedBy id:binding-deployer .
            id:binding-deployer a mw:Binding ; rdfs:label "Deployer CLI" ; mw:mode "cli" ; mw:env {env} ;
                mw:operation "job=if [ -f {d}/played-{{job}} ]; then cat {d}/after-{{job}}.json; else cat {d}/job-{{job}}.json; fi" ,
                             "play=echo {{project}} > {d}/played-{{job}}" ,
                             "trace=printf 'Preparing\\\\n\\\\033[32mDeployed to production\\\\033[0m\\\\nJob succeeded\\\\n'" .
            id:tool-changes a mw:Tool ; rdfs:label "Changes" ; mw:provides mw:ChangeManagement ; mw:reachedBy id:binding-changes .
            id:binding-changes a mw:Binding ; rdfs:label "Changes CLI" ; mw:mode "cli" ; mw:operation "status=cat {d}/change-{{id}}" .
        """, graph="tools")
        return d

    @staticmethod
    def job(d: Path, job: str, after: str = "", **fields):
        (d / f"job-{job}.json").write_text(json.dumps(fields))
        if after:
            (d / f"after-{job}.json").write_text(json.dumps({**fields, "status": after}))

    def test_a_deploy_failing_its_guards_is_refused_with_every_reason(self):
        d = self.deploy_tool(barred="7")
        self.job(d, "7", name="build", status="success", ref="main", tag=False)
        (d / "change-CHG-1").write_text("Scheduled\n")
        out = self.midway("deploy", "other/app", "7", "--change", "CHG-1", ok=False)
        for reason in ("other/app is outside example/", "job 7 is build, not a production deploy job", "it is success, not manual",
                       "its ref main is not a release tag", "job 7 is barred by the principal", "the change is Scheduled, not Implementing"):
            self.assertIn(reason, out)
        self.assertFalse((d / "played-7").exists())

    def test_a_guarded_deploy_is_played_and_followed_to_its_end(self):
        d = self.deploy_tool()
        self.job(d, "42", after="success", name="deploy_production", status="manual", ref="v1.2.3", tag=True)
        (d / "change-CHG-9").write_text("Implementing\n")
        out = self.midway("deploy", "example/app", "42", "--change", "CHG-9")
        self.assertIn("Playing deploy_production for v1.2.3 under CHG-9.", out)
        self.assertIn("  Deployed to production\n", out)  # the log's last lines, without colour codes
        self.assertIn("deploy_production v1.2.3: success.", out)
        self.assertEqual((d / "played-42").read_text().strip(), "example%2Fapp")  # {project} is URL-encoded

    def test_a_failed_deploy_fails_the_command(self):
        d = self.deploy_tool()
        self.job(d, "43", after="failed", name="deploy_eu", status="manual", ref="v2.0", tag=True)
        (d / "change-CHG-9").write_text("Implementing\n")
        self.assertIn("deploy_eu v2.0: failed.", self.midway("deploy", "example/app", "43", "--change", "CHG-9", ok=False))

    def test_a_barred_release_is_not_deployed(self):
        d = self.deploy_tool(barred="example/app@v1.2.3")
        self.job(d, "42", name="deploy_production", status="manual", ref="v1.2.3", tag=True)
        (d / "change-CHG-9").write_text("Implementing\n")
        self.assertIn("example/app@v1.2.3 is barred by the principal", self.midway("deploy", "example/app", "42", "--change", "CHG-9", ok=False))
        self.assertFalse((d / "played-42").exists())

    def test_a_deploy_binding_without_guards_plays_nothing(self):
        d = self.deploy_tool(guards=False)
        self.job(d, "42", name="deploy_production", status="manual", ref="v1.2.3", tag=True)
        out = self.midway("deploy", "example/app", "42", "--change", "CHG-9", ok=False)
        self.assertIn("sets no DEPLOY_SCOPE, DEPLOY_JOBS, RELEASE_TAG, DEPLOY_CHANGE_STATUS", out)
        self.assertFalse((d / "played-42").exists())

    def test_a_deploy_given_a_jobs_name_is_told_to_give_its_id(self):
        d = self.deploy_tool()
        (d / "change-CHG-9").write_text("Implementing\n")
        out = self.midway("deploy", "example/app", "deploy_production", "--change", "CHG-9", ok=False)
        self.assertIn("deploy_production is a deploy job's name: give the id of that job in the release's pipeline.", out)
        (d / "job-deploy_eu.json").write_text(json.dumps({"message": "404 Job Not Found"}))  # a tool that answers with no job and no error
        out = self.midway("deploy", "example/app", "deploy_eu", "--change", "CHG-9", ok=False)
        self.assertIn("Not deployed, under CHG-9: ", out)
        self.assertIn("deploy_eu is a deploy job's name: give the id of that job in the release's pipeline.", out)
        out = self.midway("deploy", "example/app", "99", "--change", "CHG-9", ok=False)  # an id that cannot be read is not called a name
        self.assertIn("Deployer could not read job 99", out)
        self.assertNotIn("job's name", out)
        self.job(d, "7", name="build", status="success", ref="main", tag=False)  # nor is an id that fails its guards
        self.assertNotIn("job's name", self.midway("deploy", "example/app", "7", "--change", "CHG-9", ok=False))
        self.assertEqual([p.name for p in d.glob("played-*")], [])
        for page in ("README.md", "skills/deliver/SKILL.md"):  # what a session reads before it runs the command
            text = (MIDWAY.parents[1] / page).read_text()
            self.assertIn("midway deploy <project> <job id> --change <id>", text)
            self.assertNotIn("midway deploy <project> <job> ", text)

    # ----- the window guard: observability reads stay within the install's window -----

    def guard(self, tool: str, **tool_input) -> str:
        """What the window guard hook says about a call: a refusal's reason, or "" to let it through."""
        out = self.midway("window-guard", stdin=json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": "/tmp"}))
        return json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"] if out.strip() else ""

    def observability_tool(self):
        self.add("""
            id:tool-observer a mw:Tool ; rdfs:label "Observer" ; mw:provides mw:Observability ;
                mw:reachedBy id:binding-observer-mcp, id:binding-observer-cli .
            id:binding-observer-mcp a mw:Binding ; rdfs:label "Observer MCP" ; mw:mode "mcp" ; mw:mcpServer "observer" .
            id:binding-observer-cli a mw:Binding ; rdfs:label "Observer CLI" ; mw:mode "cli" ; mw:command "observer-cli" .
        """, graph="tools")
        self.midway("context")  # session start notes the servers and commands to guard

    def test_the_guard_covers_the_observability_tool_the_ontology_names(self):
        wide = "SELECT count(*) FROM Transaction SINCE 30 days ago"
        self.assertEqual(self.guard("mcp__observer__run_query", query=wide), "")  # not yet known as observability
        self.observability_tool()
        self.assertIn("over 30.0 days; the limit is 7.0 days", self.guard("mcp__observer__run_query", query=wide))
        self.assertEqual(self.guard("mcp__observer__run_query", query="SELECT count(*) FROM Transaction SINCE 3 days ago"), "")
        self.assertIn("over 2.0 days; the limit is 24.0 hours",
                      self.guard("mcp__observer__run_query", query="SELECT * FROM Log SINCE 2 days ago UNTIL now"))
        self.assertIn("limit is 7.0 days",
                      self.guard("Bash", command="observer-cli query --query 'SELECT count(*) FROM Transaction SINCE 90 days ago'"))
        self.assertTrue((Path(self.env["MIDWAY_HOME"]) / "window-queries.log").read_text().count("mcp__observer__run_query") >= 3)

    def test_the_guard_reads_start_end_and_spans_on_time_series_tools(self):
        now = time.time()
        self.assertIn("limit is 7.0 days", self.guard("mcp__any__get_metric_statistics", start_time=int(now - 30 * 86400), end_time=int(now)))
        self.assertIn("limit is 7.0 days", self.guard("mcp__any__search_traces", start="now-14d"))
        self.assertIn("limit is 24.0 hours", self.guard("mcp__any__search_logs", lookback="last_7_days"))
        self.assertEqual(self.guard("mcp__any__search_logs", lookback="PT6H"), "")
        self.assertEqual(self.guard("mcp__any__get_metric_statistics", start_time_ms=int((now - 2 * 86400) * 1000)), "")
        self.assertEqual(self.guard("mcp__any__list_metric_names"), "")  # no window of its own
        self.assertIn("could not be worked out", self.guard("mcp__any__search_logs", start="whenever"))

    def test_the_guard_leaves_other_tools_and_usage_data_alone(self):
        self.observability_tool()
        a_month = {"from": "2026-01-01", "to": "2026-02-01"}
        self.assertEqual(self.guard("mcp__mail__search_messages", **a_month), "")
        self.assertEqual(self.guard("Bash", command="git log --since=90.days"), "")
        self.assertEqual(self.guard("mcp__observer__run_query", query="SELECT sum(gb) FROM DataUsage SINCE 30 days ago"), "")

    def test_the_guard_reads_common_log_commands(self):
        self.assertIn("limit is 24.0 hours", self.guard("Bash", command="kubectl logs deploy/api --since=72h"))
        self.assertEqual(self.guard("Bash", command="kubectl logs deploy/api --since=1h"), "")
        self.assertEqual(self.guard("Bash", command="kubectl logs deploy/api"), "")

    def test_the_guard_takes_its_limits_from_settings_and_the_principals_override(self):
        self.observability_tool()
        log_read = "SELECT * FROM Log SINCE 3 days ago"
        self.assertIn("limit is 24.0 hours", self.guard("mcp__observer__run_query", query=log_read))
        home = Path(self.env["MIDWAY_HOME"])
        (home / "settings.json").write_text(json.dumps({"window_guard": {"log_hours": 96}}))
        self.assertEqual(self.guard("mcp__observer__run_query", query=log_read), "")
        (home / "settings.json").write_text("{}")
        (home / "window-wide-until").write_text(str(int(time.time()) + 600))
        self.assertEqual(self.guard("mcp__observer__run_query", query=log_read), "")
        (home / "window-wide-until").write_text(str(int(time.time()) - 600))  # expired
        self.assertIn("limit is 24.0 hours", self.guard("mcp__observer__run_query", query=log_read))

    def test_a_broken_event_lets_the_call_through(self):
        self.assertEqual(self.midway("window-guard", stdin="not json").strip(), "")

    # ----- the home guard: home answers the principal and sends work to its own sessions -----

    def home_guard(self, tool: str = "Bash", session: str = "home-1", prompt: str = "prompt-1", event: str = "PreToolUse",
                   **more) -> dict:
        """What the home guard's hook answers for one event: its hookSpecificOutput, or {} when it says nothing."""
        tool_input = more.pop("tool_input", {})
        out = self.midway("home-guard", stdin=json.dumps({"hook_event_name": event, "session_id": session, "prompt_id": prompt,
                                                          "tool_name": tool, "tool_input": tool_input, "cwd": "/srv/app", **more}))
        return json.loads(out)["hookSpecificOutput"] if out.strip() else {}

    def shell(self, command: str, **more) -> str:
        return self.home_guard("Bash", tool_input={"command": command}, **more).get("additionalContext", "")

    def prompt(self, session: str = "home-1", text: str = "Where is the export fix up to?", prompt: str = "prompt-next") -> str:
        """What the prompt hook prints for a prompt in that session."""
        return self.midway("prompt-hook", stdin=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": session,
                                                            "prompt_id": prompt, "prompt": text, "cwd": "/srv/app"}))

    def make_home(self, calls: int = 2, session: str = "home-1"):
        """Home marks itself with a command of its own: the hook sees the call with the session's id, and the command,
        when it runs, confirms it. The temporary folder is kept apart from the Midway home, as on a real install."""
        home, tmp = Path(self.env["MIDWAY_HOME"]), Path(self.tmp.name) / "tmp"
        home.mkdir(parents=True, exist_ok=True)
        tmp.mkdir(exist_ok=True)
        self.env["TMPDIR"] = str(tmp)
        (home / "settings.json").write_text(json.dumps({"home_guard": {"calls": calls}}))
        self.assertEqual(self.shell("midway home mark", session=session, effort={"level": "max"}), "")
        self.assertIn(session, self.midway("home", "mark"))

    def test_only_the_session_that_marked_itself_home_is_guarded(self):
        for _ in range(4):  # no session is home yet: nothing is counted anywhere
            self.assertEqual(self.shell("git -C /srv/app status"), "")
        self.assertIn("No session is marked", self.midway("home", "status"))
        self.assertIn("did not see", self.midway("home", "mark", ok=False))  # typed where no hook runs: it says so
        self.shell("midway home mark", session="work-1")  # a call the hook saw and the app then refused never ran:
        self.assertIn("No session is marked", self.midway("home", "status"))  # it marks nothing
        self.make_home()
        self.assertIn("at max effort", self.midway("home", "status"))
        self.assertIn("did not see", self.midway("home", "mark", ok=False))  # each call is confirmed once
        self.assertIn("Home is session home-1", self.midway("home", "status"))
        for _ in range(4):  # a working session and a subagent of home's are left alone
            self.assertEqual(self.shell("git -C /srv/app status", session="work-1"), "")
            self.assertEqual(self.shell("git -C /srv/app status", agent_id="agent-1", agent_type="midway:explorer"), "")
        self.assertEqual(self.home_guard("Edit", session="work-1", tool_input={"file_path": "/srv/app/main.py"}), {})
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))
        self.shell("/opt/midway/bin/midway restart running", session="home-2")  # after a clear home is a new session: its first
        self.midway("restart", "running")                                       # command marks it again
        self.assertIn("Home is session home-2", self.midway("home", "status"))
        self.shell('midway memory log "Check-in: all quiet next 14:30"', session="home-3")  # and so does a check-in
        self.midway("memory", "log", "Check-in: all quiet next 14:30")
        self.assertIn("Home is session home-3", self.midway("home", "status"))
        self.shell("date\nmidway home mark", session="home-4")  # on a line of its own in a longer call
        self.assertIn("home-4", self.midway("home", "mark"))
        for other in ('grep -rn "midway home mark" skills', "echo midway restart running", 'midway memory log "Watchdog woke the home session"',
                      "git commit -m 'midway home mark is new'", "midway home status", 'midway memory log "check-in later"',
                      'midway memory log "Passed on the approval" --thread t-001', 'midway memory log "Check-in: its own" --thread t-001'):
            self.shell(other, session="work-2")  # naming a command is not running it, and other log lines are not check-ins
            self.assertIn("did not see", self.midway("home", "mark", ok=False), other)
        self.assertIn("Home is session home-4", self.midway("home", "status"))
        self.shell("midway home mark", session="work-3")  # a call seen long ago, and never run, marks nothing now
        seen = Path(self.env["MIDWAY_HOME"]) / "cache" / "home-candidate.json"
        seen.write_text(json.dumps({**json.loads(seen.read_text()), "seen": "2001-01-01T09:00:00"}))
        self.assertIn("did not see", self.midway("home", "mark", ok=False))
        self.assertIn("Home is session home-4", self.midway("home", "status"))
        self.midway("home", "unmark")
        self.assertIn("No session is marked", self.midway("home", "status"))
        self.assertEqual(self.shell("git -C /srv/app status", session="home-4"), "")

    def test_work_in_home_is_flagged_past_its_allowance_and_never_refused(self):
        self.make_home(calls=2)
        self.assertEqual(self.shell("git -C /srv/app log --oneline -5"), "")
        self.assertEqual(self.home_guard("Read", tool_input={"file_path": "/srv/app/main.py"}), {})  # two look-ups pass
        said = self.home_guard("Grep", tool_input={"pattern": "timeout", "path": "/srv/app"})
        self.assertNotIn("permissionDecision", said, "the guard only ever tells home; it refuses nothing")
        self.assertEqual(said["hookEventName"], "PreToolUse")
        for words in ("home session", "3 calls outside home's own tools", "read 2", "shell 1", "answer them now", "carry on",
                      "name that session in your reply",
                      "start a session", "do this one here", "work from a brief", "nothing was refused"):
            self.assertIn(words, said["additionalContext"])
        self.assertEqual(self.shell("python3 build.py"), "")  # it does not repeat at every call
        self.assertEqual(self.shell("python3 build.py"), "")
        self.assertIn("6 calls", self.shell("python3 build.py"))  # but it comes back while the work goes on
        self.assertIn("this turn: 6 calls outside its own tools (read 2, shell 4)", self.midway("home", "status"))
        self.assertEqual(self.shell("git status", prompt="prompt-2"), "")  # the next prompt is a new turn, counted afresh
        logged = "Home guard: home made 6 calls outside its own tools in one turn (read 2, shell 4); it was told 2 times."
        self.assertIn(logged, self.midway("memory", "recent"))  # and the turn that was told is logged
        self.assertIn("Not yet reported at a check-in", self.midway("home", "status"))
        self.prompt(prompt="prompt-3")
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))  # a prompt starts a turn too
        self.assertEqual(self.shell("git status", prompt="prompt-3"), "")
        self.assertIn("this turn: 1 call ", self.midway("home", "status"))  # and its calls are that turn's
        for _ in range(3):
            self.shell("git status", prompt="prompt-3")
        self.shell("midway home mark", session="home-2")  # home moves to another session: the turn it left is logged
        self.midway("home", "mark")
        self.assertIn("4 calls outside its own tools in one turn (shell 4)", self.midway("memory", "recent"))
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"home_guard": {"calls": "many"}}))
        self.assertIn("speaks after 5 calls", self.midway("home", "status"))  # a setting it cannot read is the default

    def test_an_edit_outside_homes_own_folders_is_flagged_at_once(self):
        self.make_home(calls=5)
        home, tmp, claude, root = Path(self.env["MIDWAY_HOME"]), Path(self.env["TMPDIR"]), Path.home() / ".claude", MIDWAY.parents[1]
        for own in (home / "restart" / "handover.md", home / "records" / "fix-export.md", tmp / "draft.html",  # its hand-over, a
                    claude / "projects" / "p" / "memory" / "note.md"):                                         # record, a draft
            self.assertEqual(self.home_guard("Write", tool_input={"file_path": str(own)}), {}, own)
        self.assertEqual(self.home_guard("Write", cwd=str(home), tool_input={"file_path": "restart/handover.md"}), {})
        self.assertEqual(self.home_guard("Write", scratchpad_dir="/var/scratch/s1", tool_input={"file_path": "/var/scratch/s1/a.md"}), {})
        for read in (home / "records" / "fix-export.md", root / "skills" / "sessions" / "SKILL.md", claude / "settings.json"):
            self.assertEqual(self.home_guard("Read", tool_input={"file_path": str(read)}), {}, read)
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))
        for at, other in enumerate(("/srv/app/main.py", home / "work" / "fix-export" / "main.py", home / "org" / "rules.ttl",
                                    root / "skills" / "sessions" / "SKILL.md", claude / "settings.json")):
            turn = f"edit-{at}"  # a checkout the Midway home keeps, the plugin and Claude Code's settings are not home's to edit
            said = self.home_guard("Edit", prompt=turn, tool_input={"file_path": str(other)}).get("additionalContext", "")
            self.assertIn("edit 1", said, other)
            self.assertIn("1 call ", said)
            self.assertEqual(self.home_guard("Edit", prompt=turn, tool_input={"file_path": str(other)}), {})  # said once, then by count
        self.assertEqual(self.home_guard("Read", prompt="read", tool_input={"file_path": str(home / "work" / "fix-export" / "main.py")}), {})
        self.assertIn("this turn: 1 call outside its own tools (read 1)", self.midway("home", "status"))

    def test_homes_own_tools_are_never_counted(self):
        self.add("""
            id:tool-tracker a mw:Tool ; rdfs:label "Tracker" ; mw:provides mw:Tracker ; mw:reachedBy id:binding-tracker-mcp .
            id:binding-tracker-mcp a mw:Binding ; rdfs:label "Tracker MCP" ; mw:mode "mcp" ; mw:mcpServer "tracker" .
        """, graph="tools")
        self.midway("context")  # session start notes the connectors of the organisation's systems
        self.make_home(calls=1)
        tmp = self.env["TMPDIR"]
        skill = (MIDWAY.parents[1] / "skills" / "sessions" / "SKILL.md").read_text()
        named = re.findall(r"`midway (\w+)`", next(line for line in skill.splitlines() if line.startswith("4. **Your own tools**")))
        source = (MIDWAY.parents[1] / "lib" / "midway" / "homeguard.py").read_text()
        self.assertEqual(set(named), set(re.findall(r'"(\w+)"', re.search(r"^OWN_COMMANDS = \{(.*)\}", source, re.M)[1])),
                         "the skill and the guard name the same commands as home's own")
        own = ['midway know run rules-for text=model | head -5', '/opt/midway/bin/midway memory log "Check-in: fine; next 14:30 | none"',
               "midway record show fix-export --marks && midway memory threads",
               'MIDWAY_HOME=/x midway record add fix-export monitor - <<\'EOF\'\nIt\'s done; the session ran `git push` | tee\nEOF',
               "midway change close CHG-1 --as Completed", "date +%H:%M", "sleep 30", "midway home status\nmidway memory threads",
               "midway memory recent 2>/dev/null | grep -c Check-in", f"midway memory recent --hours 48 > {tmp}/recent.txt",
               "midway memory log 'the session ran `make test` and $(date) is no command here'",
               *(f"midway {command} --help" for command in named)]
        for _ in range(2):
            for command in own:
                self.assertEqual(self.shell(command), "", command)
            for tool in ("mcp__app_sessions__start_session", "mcp__app_sessions__list_sessions", "mcp__app_sessions__archive_session",
                         "mcp__scheduler__update_scheduled_task", "mcp__app_turn__anything", "Skill", "ToolSearch", "SendMessage"):
                self.assertEqual(self.home_guard(tool), {}, tool)
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))
        self.assertEqual(self.home_guard("mcp__tracker__get_issue"), {})  # one look-up in a system the ontology names
        self.assertIn("system 2", self.home_guard("mcp__plugin_suite_tracker__add_comment").get("additionalContext", ""))
        for at, work in enumerate((
                "midway deploy group/app 42 --change CHG-1", "midway merge group/app 7 --sha abc", "midway jobs run wiki", "midway root",
                "midway know run tools && git -C /srv/app push", "midway know run tools\ngit -C /srv/app push",  # every line is read
                "cat /srv/app/main.py", "grep -rn timeout /srv/app | head -5", "head -5 /srv/app/main.py",  # a filter with no pipe
                "echo $(git -C /srv/app log -1)", 'midway memory log "head is `git -C /srv/app rev-parse HEAD`"',  # before it reads files
                'midway memory log "head is $(git -C /srv/app rev-parse HEAD)"',
                "echo done > /srv/app/flag", "midway memory recent >> /srv/app/log.txt",  # written outside its own folders
                "midway record add fix-export monitor - <<'EOF' && git -C /srv/app push\nall quiet\nEOF",  # on a here-document's
                "midway record add fix-export monitor - <<EOF > /srv/app/out.txt\nall quiet\nEOF",         # first line
                "midway memory threads # " + "x" * 20000)):  # too long to read
            self.assertEqual(self.shell(work, prompt=f"work-{at}"), "")
            self.assertIn("this turn: 1 call outside its own tools (shell 1)", self.midway("home", "status"), work[:80])
        for _ in range(3):  # the monitor is home's to dispatch (deliver skill); any other agent it starts is counted
            self.assertEqual(self.home_guard("Agent", prompt="agents", tool_input={"subagent_type": "midway:production-monitor"}), {})
        self.assertEqual(self.home_guard("Agent", prompt="agents", tool_input={"subagent_type": "midway:explorer"}), {})
        self.assertIn("agent 2", self.home_guard("Agent", prompt="agents", tool_input={"subagent_type": "general-purpose"})["additionalContext"])
        self.prompt(prompt="mail")
        self.assertEqual(self.home_guard("mcp__mailer__send_message", prompt="mail"), {})  # a connector the ontology does not name
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"home_guard": {"calls": 1, "servers": ["mailer"]}}))
        self.home_guard("mcp__mailer__send_message", prompt="mail")  # until the install's settings add it
        self.assertIn("this turn: 1 call outside its own tools (system 1)", self.midway("home", "status"))

    def test_every_prompt_in_home_carries_the_reminder_to_answer_first(self):
        self.assertEqual(self.prompt("home-1").strip(), "")  # no home yet
        self.make_home()
        said = json.loads(self.prompt("home-1"))["hookSpecificOutput"]
        self.assertEqual(said["hookEventName"], "UserPromptSubmit")
        for words in ("before any tool call", "what you already hold", "its own session", "do none of it here", "sessions skill"):
            self.assertIn(words, said["additionalContext"])
        self.assertLess(len(said["additionalContext"]), 900, "it rides on every prompt, so it stays short")
        self.assertEqual(self.prompt("work-1").strip(), "")
        self.midway("memory", "open", "--title", "Fix the export", "--session", "local_0123-abcd")
        self.midway("memory", "close", "t-001")
        self.assertIn("1 finished session is still listed", json.loads(self.prompt("home-1"))["hookSpecificOutput"]["additionalContext"])
        self.prompt("work-1", "/tracker:run TICKET-1")  # a plugin command the principal types still opens its thread
        self.assertIn("/tracker:run TICKET-1", self.midway("memory", "threads"))
        self.shell("git status", prompt="prompt-5")
        self.assertEqual(self.prompt("home-1", "/tracker:run TICKET-2", prompt="prompt-6").strip(), "")  # typed in home, it runs in
        self.assertIn("/tracker:run TICKET-2", self.midway("memory", "threads"))                         # home: no reminder
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))  # and it starts a turn as any prompt does
        self.assertEqual(self.home_guard("Edit", prompt="prompt-6", tool_input={"file_path": "/srv/app/main.py"}), {})
        self.assertIn("this turn: 0 calls", self.midway("home", "status"))  # whose calls are the principal's to have made in home
        self.assertIn("edit 1", self.home_guard("Edit", prompt="prompt-7", tool_input={"file_path": "/srv/app/main.py"})["additionalContext"])
        self.assertEqual(self.prompt("home-1", "/loop").strip(), "")
        self.assertIn("before any tool call", self.prompt("home-1", "/srv/app keeps timing out, why?"))  # a path is no command
        self.assertEqual(self.midway("prompt-hook", stdin="not json").strip(), "")

    def test_finished_sessions_are_counted_until_they_are_archived(self):
        archive = lambda session, answer, tool="mcp__app_sessions__archive_session": self.home_guard(  # noqa: E731
            tool, event="PostToolUse", tool_input={"session_id": session}, tool_response=answer)
        self.midway("memory", "open", "--title", "Fix the failed export", "--session", "local_0123-abcd")
        self.midway("memory", "open", "--title", "Raise a ticket", "--session", "local_4567-efab")
        self.midway("memory", "open", "--title", "A question answered at home")
        self.midway("memory", "open", "--title", "Work in a terminal", "--session", "cli:9f")
        self.assertEqual(self.midway("memory", "log", "Check-in: two working next 14:30").count("\n"), 1)  # nothing to say yet
        closed = self.midway("memory", "close", "t-001", "--note", "merged and released")
        self.assertIn("archive local_0123-abcd in this turn", closed)
        self.assertNotIn("archive", self.midway("memory", "close", "t-003"))
        self.assertNotIn("archive", self.midway("memory", "close", "t-004"))
        archive("local_4567-efab", "Archived.")  # archived when it reported done, while its thread stays open for monitoring
        self.assertNotIn("archive", self.midway("memory", "close", "t-002"))
        said = self.midway("memory", "log", "Check-in: one finished next 15:00")
        self.assertIn("Finished and still listed (1): local_0123-abcd (t-001 Fix the failed export)", said)
        self.assertNotIn("still listed", self.midway("memory", "log", "check-in: not how a check-in is written"))
        for nothing in ([{"type": "text", "text": "Session is still working and was not archived."}], "Could not archive: it is running.",
                        {"content": [{"type": "text", "text": "A hook changed its input; issue the call again."}]}):
            archive("local_0123-abcd", nothing)
            self.assertIn("local_0123-abcd", self.midway("home", "status"), nothing)  # a call that archived nothing settles nothing
        self.assertEqual(self.home_guard("mcp__app_sessions__archive_session", tool_input={"session_id": "local_0123-abcd"}), {})
        archive("local_0123-abcd", "Unarchived.", tool="mcp__app_sessions__unarchive_session")
        self.assertIn("local_0123-abcd", self.midway("home", "status"))  # nor does a call that has not run yet, or the opposite one
        archive("local_0123-abcd", {"content": [{"type": "text", "text": "Archived 'Fix the failed export' (it cannot be reopened; no error)."}]})
        self.assertNotIn("still listed", self.midway("memory", "log", "Check-in: all archived next 15:30"))
        self.midway("memory", "open", "--title", "Review the change", "--session", "local_89ab-cdef")
        self.midway("memory", "close", "t-005")
        self.assertIn("local_89ab-cdef", self.midway("home", "status"))
        self.midway("memory", "update", "t-005", "--state", "open", "--note", "its review came back")  # opened again, it has work to do
        self.assertIn("No finished session is still listed", self.midway("home", "status"))
        self.assertIn("archive local_89ab-cdef", self.midway("memory", "close", "t-005"))
        self.assertIn("Give the session's id", self.midway("home", "archived", ok=False))
        self.assertIn("No thread is waiting", self.midway("home", "archived", "local_ffff-0000"))
        self.assertIn("Settled: local_89ab-cdef", self.midway("home", "archived", "local_89ab-cdef"))  # one the app no longer lists
        self.assertIn("No finished session is still listed", self.midway("home", "status"))
        self.prompt("work-9", "/tracker:run TICKET-9")  # a conversation the principal started is theirs: its thread is followed,
        self.midway("memory", "update", "t-006", "--session", "local_feed-0001", "--note", "found in the app")  # never archived
        self.assertNotIn("archive", self.midway("memory", "close", "t-006"))
        self.midway("memory", "open", "--title", "/tracker:run TICKET-8", "--session", "cli:8a",  # one opened before threads said so
                    "--note", "Typed by the principal in /srv/app; that session runs it.")
        self.midway("memory", "update", "t-007", "--session", "local_feed-0002", "--note", "found in the app")
        self.assertNotIn("archive", self.midway("memory", "close", "t-007"))
        self.assertIn("No finished session is still listed", self.midway("home", "status"))

    def test_a_check_in_says_which_turns_the_guard_spoke_in_since_the_last_one(self):
        self.make_home(calls=1)
        self.midway("memory", "log", "Check-in: started next 14:00")
        for _ in range(3):
            self.shell("git -C /srv/app pull")
        self.assertNotIn("outside its own tools", self.midway("memory", "log", "Check-in: mid-turn next 14:10"))  # the turn has not ended
        self.shell("git status", prompt="prompt-2")  # now it has
        self.assertIn("Not yet reported at a check-in: home made calls outside its own tools in 1 turn", self.midway("home", "status"))
        said = self.midway("memory", "log", "Check-in: looked next 14:30")
        self.assertIn("Since the last check-in home made calls outside its own tools in 1 turn", said)
        self.assertIn("3 calls outside its own tools in one turn (shell 3)", said)
        self.assertIn("something the principal told you to do in home", said)
        self.assertNotIn("outside its own tools", self.midway("memory", "log", "Check-in: quiet next 15:00"))  # said once
        self.assertIn("Nothing is waiting to be reported", self.midway("home", "status"))

    def test_a_broken_event_never_stops_home(self):
        self.make_home(calls=1)
        for broken in ("not json", "[]", "{}", json.dumps({"hook_event_name": "PreToolUse", "session_id": "home-1", "tool_name": "Bash"}),
                       json.dumps({"hook_event_name": "PreToolUse", "session_id": "home-1", "tool_name": "Bash",
                                   "tool_input": {"command": "echo 'unbalanced"}}),
                       json.dumps({"hook_event_name": "PostToolUse", "session_id": "home-1", "tool_name": "mcp__a__archive_session"})):
            self.assertNotIn("Traceback", self.midway("home-guard", stdin=broken))
        for name in ("home-turn.json", "home-candidate.json", "home-told.json", "home-guard.json"):
            (Path(self.env["MIDWAY_HOME"]) / "cache" / name).write_text("{broken")
        self.assertEqual(self.shell("git status"), "")
        self.assertIn("this turn: 1 call outside its own tools (shell 1)", self.midway("home", "status"))  # and it counts on
        self.assertIn("did not see", self.midway("home", "mark", ok=False))
        self.assertIn("Check-in: still logged", self.midway("memory", "log", "Check-in: still logged next 14:00"))
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"home_guard": {"off": True}}))
        for _ in range(3):
            self.assertEqual(self.shell("git -C /srv/app pull"), "")  # an install can turn the guard off
        self.assertIn("it is off in settings", self.midway("home", "status"))
        self.shell("midway home mark", session="home-9")  # and marking home then says so, not that no hook saw the call
        self.assertIn("home-9), and the home guard is off", self.midway("home", "mark"))

    def test_the_guide_and_the_skill_say_what_home_does_and_the_hooks_are_wired(self):
        root = MIDWAY.parents[1]
        guide, skill = (root / "context" / "guide.md").read_text(), (root / "skills" / "sessions" / "SKILL.md").read_text()
        home = skill.split("## Home (desktop app)")[1].split("\n## ")[0]
        for words in ("before any tool call", "as many"):  # the guide is short: the skill carries the rest
            self.assertIn(words, guide)
        for words in ("before any tool call", "mid-turn", "quick things", "do it here", "in parallel", "`midway home mark`",
                      "strongest model", "highest effort", "never refuses", "closing out"):
            self.assertIn(words, home, f"the sessions skill's Home section says: {words}")
        check_in = skill.split("## Checking in")[1].split("\n## ")[0]
        for words in ("Finished and still listed", "`midway home archived", "no finished session is still listed"):
            self.assertIn(words, check_in)
        used = {word for text in (p.read_text() for p in (root / "skills").glob("*/*.md")) for word in re.findall(r"midway home (\w+)", text)}
        takes = self.midway("home", "-h")
        self.assertTrue(used and all(word in takes for word in used), used)
        hooks = json.loads((root / "hooks" / "hooks.json").read_text())["hooks"]
        before = [entry["matcher"] for entry in hooks["PreToolUse"] if any(h["command"].endswith("home-guard") for h in entry["hooks"])]
        self.assertEqual(len(before), 1)
        source = (root / "lib" / "midway" / "homeguard.py").read_text()
        reads = {tool for name in ("EDITS", "READS", "AGENTS") for tool in re.findall(r'"(\w+)"', re.search(rf"^{name} = \{{(.*)\}}", source, re.M)[1])}
        self.assertGreater(len(reads), 10)
        for tool in (*sorted(reads), "Bash", "mcp__tracker__get_issue"):  # every tool the guard reads starts it
            self.assertTrue(re.search(before[0], tool), f"the home guard sees a call of {tool}")
        for tool in ("Skill", "ToolSearch", "SendMessage", "BashOutput", "TaskList"):  # no process starts for a tool it does not read
            self.assertFalse(re.search(before[0], tool), tool)
        after = [entry["matcher"] for entry in hooks["PostToolUse"] if any(h["command"].endswith("home-guard") for h in entry["hooks"])]
        self.assertEqual(len(after), 1)
        self.assertTrue(re.search(after[0], "mcp__app_sessions__archive_session") and not re.fullmatch(r"[\w ,|-]*", after[0]),
                        "a matcher of plain letters is an exact tool name, which no connector's tool has")
        self.assertFalse(re.search(after[0], "mcp__app_sessions__unarchive_session"))

    # ----- the plugin's own folder holds nothing of an install's -----

    def test_the_diagram_is_written_to_the_midway_home_only(self):
        self.add(INSTALL, graph="install")
        self.midway("diagram")
        self.assertTrue((Path(self.env["MIDWAY_HOME"]) / "midway.html").is_file())
        self.assertIn("never written into Midway's own folder", self.midway("diagram", "--out", str(MIDWAY.parents[1]), ok=False))

    # ----- repositories: a workspace, and a clone the first time work needs one -----

    def code_host(self, **settings) -> Path:
        """A GitHub code host whose stand-in gh notes each clone and makes the folder a repository, one repository on it,
        and a workspace."""
        tools = Path(self.tmp.name) / "code-host-bin"
        tools.mkdir()
        (tools / "gh").write_text('#!/bin/sh\necho "$@" >> "$MIDWAY_HOME/gh-calls"\n[ "$1 $2" = "repo clone" ] && git init -q "$4" && '
                                   'git -C "$4" remote add origin "https://github.com/$3.git"\n')
        (tools / "gh").chmod(0o755)
        self.env["PATH"] = f"{tools}{os.pathsep}{self.env['PATH']}"
        self.add("""
            id:tool-host a mw:Tool ; rdfs:label "Host" ; mw:provides mw:CodeHost ; mw:provider "github" ; mw:reachedBy id:binding-host .
            id:binding-host a mw:Binding ; rdfs:label "Host CLI" ; mw:mode "cli" ; mw:command "gh" .
        """, graph="tools")
        self.add('id:repository-app a mw:Repository ; rdfs:label "app" ; mw:path "owner/app" .', graph="code")
        workspace = Path(self.tmp.name) / "workspace"
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"workspace": str(workspace), **settings}))
        return workspace

    def clones(self) -> list[str]:
        calls = Path(self.env["MIDWAY_HOME"]) / "gh-calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def recorded(self, checkout: str) -> bool:
        return self.midway("know", "sparql", f'ASK {{ GRAPH g:install {{ id:repository-app mw:checkout "{checkout}" }} }}').strip() == "True"

    def test_a_repository_is_cloned_into_the_workspace_the_first_time_only(self):
        workspace = self.code_host()
        self.assertEqual(self.midway("repo").strip(), str(workspace))
        self.assertEqual(self.midway("repo", "app").strip(), str(workspace / "app"))
        self.assertTrue(self.recorded("app"))  # relative to the workspace
        self.assertEqual(self.midway("repo", "owner/app").strip(), str(workspace / "app"))  # by its code-host path, cloned once
        self.assertEqual(self.clones(), [f"repo clone owner/app {workspace / 'app'}"])
        self.assertIn("knows no repository", self.midway("repo", "missing", ok=False))

    def test_a_clone_goes_into_the_folder_settings_name(self):
        workspace = self.code_host(clone_into="org")
        self.assertEqual(self.midway("repo", "app").strip(), str(workspace / "org" / "app"))
        self.assertTrue(self.recorded("org/app"))

    def test_a_checkout_is_relative_to_the_workspace(self):
        workspace = self.code_host()
        self.add('id:repository-app mw:checkout "team/app" .', graph="code")
        self.assertEqual(self.midway("repo", "id:repository-app").strip(), str(workspace / "team" / "app"))
        self.assertEqual(self.clones(), [f"repo clone owner/app {workspace / 'team' / 'app'}"])

    def test_an_unrecorded_checkout_is_found_by_its_remote_and_recorded(self):
        workspace = self.code_host(clone_into="org")
        there = workspace / "elsewhere" / "app-copy"
        subprocess.run(["git", "init", "-q", str(there)], check=True)
        subprocess.run(["git", "-C", str(there), "remote", "add", "origin", "git@github.com:Owner/app.git"], check=True)
        self.assertEqual(self.midway("repo", "app").strip(), str(there))
        self.assertTrue(self.recorded("elsewhere/app-copy"))
        self.assertEqual(self.clones(), [])

    def test_two_repositories_sharing_a_folder_name_need_a_folder_each(self):
        workspace = self.code_host()
        self.add('id:repository-other-app a mw:Repository ; rdfs:label "other app" ; mw:path "other/app" .', graph="code")
        self.assertIn("--to", self.midway("repo", "app", ok=False))
        self.assertEqual(self.clones(), [])
        self.assertEqual(self.midway("repo", "app", "--to", "owner/app").strip(), str(workspace / "owner" / "app"))
        self.assertEqual(self.midway("repo", "app").strip(), str(workspace / "owner" / "app"))  # recorded, so found directly
        self.assertEqual(self.midway("repo", "other/app").strip(), str(workspace / "app"))
        self.assertEqual(len(self.clones()), 2)

    # ----- the run record: the frame a piece of work is judged against, and the run's evaluation of itself -----

    FRAME = ("## Request\nSam: exports of large accounts time out.\n\n## Intent\nAn export of any size finishes; its file is unchanged.\n\n"
             "## Value\nThe support team stops re-running about ten exports a week by hand.\n\n"
             "## Verification\n- V1 A test exports 50,000 rows.\n- V2 Production shows no export time-out for a week.\n")

    def record(self) -> Path:
        return Path(self.midway("record", "open", "fix-export", stdin=self.FRAME).strip())

    def test_a_record_opens_only_with_the_request_intent_value_and_verification(self):
        for part in ("Request", "Intent", "Value", "Verification"):
            out = self.midway("record", "open", "fix-export", stdin=self.FRAME.replace(f"## {part}", "## Other"), ok=False)
            self.assertIn(f"Missing: {part}.", out)
        self.assertIn("Missing: Value.", self.midway("record", "open", "fix-export", stdin=self.FRAME.replace("The support team stops re-running about ten exports a week by hand.", ""), ok=False))
        passed_on = self.FRAME.replace("time out.\n", "time out.\n\n## Steps\nExport an account of 50,000 rows.\n")
        file = Path(self.midway("record", "open", "fix-export", stdin=passed_on).strip())
        self.assertIn("time out.\n\n## Steps\nExport an account of 50,000 rows.\n\n## Intent", file.read_text())  # kept in the request
        file.unlink()
        file = self.record()
        self.assertEqual(file, Path(self.env["MIDWAY_HOME"]) / "records" / "fix-export.md")  # in the Midway home, never a repository
        self.assertIn("## Value\nThe support team stops", file.read_text())
        self.assertIn("letters, digits", self.midway("record", "open", "../elsewhere", stdin=self.FRAME, ok=False))

    def test_a_records_frame_is_never_replaced(self):
        first = self.record().read_text()
        out = self.midway("record", "open", "fix-export", stdin=self.FRAME.replace("any size", "small size"), ok=False)
        self.assertIn("stays as first written", out)
        self.assertEqual(self.record_text(), first)

    def record_text(self) -> str:
        return self.midway("record", "show", "fix-export")

    def test_a_record_takes_stamped_lines_and_lists_the_marked_ones(self):
        self.assertIn("No record", self.midway("record", "add", "fix-export", "plan", "Too early.", ok=False))
        self.record()
        self.midway("record", "add", "fix-export", "understand", "Traced the time-out to\nthe row loop.")
        self.midway("record", "add", "fix-export", "plan", "Which accounts count as large?", "--mark", "question", "--by", "review")
        self.midway("record", "add", "fix-export", "build", "-", "--mark", "refused", stdin="The push was refused: no rule allows it.")
        self.assertIn("one lower-case word", self.midway("record", "add", "fix-export", "Build It", "x", ok=False))
        lines = [line for line in self.record_text().splitlines() if line.startswith("- 20")]
        self.assertRegex(lines[0], r"^- \d{4}-\d\d-\d\d \d\d:\d\d · understand · note · Traced the time-out to the row loop\.$")
        self.assertRegex(lines[1], r" · plan · question · \[review\] Which accounts count as large\?$")
        marked = self.midway("record", "show", "fix-export", "--marks").splitlines()
        self.assertEqual([line.split(" · ")[2] for line in marked], ["question", "refused"])
        times = self.midway("record", "show", "fix-export", "--times")
        self.assertIn("understand: ", times)
        self.assertIn("Marked: 1 question, 1 refused, 0 stalled, 0 lacked.", times)

    def test_an_entry_from_stdin_keeps_its_lines_under_the_stamped_one(self):
        self.record()
        block = ("Released 1.4.2 to Test.\n- Evidence: the export of 50,000 rows finished in 40 s.\n\n"
                 "- Not covered: production.\n## Evaluation\n- 2026-01-01 00:00 · build · refused · not an entry of its own\n")
        self.midway("record", "add", "fix-export", "release", "-", "--by", "delivery", stdin=block)
        self.midway("record", "add", "fix-export", "monitor", "No time-out in the window.")
        lines = self.record_text().split("## Entries\n")[1].splitlines()
        self.assertRegex(lines[0], r"^- \d{4}-\d\d-\d\d \d\d:\d\d · release · note · \[delivery\] Released 1\.4\.2 to Test\.$")
        self.assertEqual(lines[1:5], ["  - Evidence: the export of 50,000 rows finished in 40 s.", "  - Not covered: production.",
                                      "  ## Evaluation", "  - 2026-01-01 00:00 · build · refused · not an entry of its own"])
        self.assertRegex(lines[5], r" · monitor · note · No time-out in the window\.$")  # not put under a new Entries heading
        self.assertEqual(len(lines), 6)
        self.assertEqual(self.midway("record", "show", "fix-export", "--marks").strip(), "Nothing marked.")
        times = self.midway("record", "show", "fix-export", "--times")
        self.assertIn(", 1 entry", times.split("release: ")[1].splitlines()[0])
        self.assertIn("Say what was done", self.midway("record", "add", "fix-export", "release", "-", stdin=" \n\n", ok=False))

    def test_an_evaluation_needs_a_verdict_and_later_lines_stay_out_of_it(self):
        self.record()
        self.assertIn("verdict against the frame", self.midway("record", "evaluate", "fix-export", stdin="It went well.", ok=False))
        self.midway("record", "evaluate", "fix-export", "--by", "home", stdin="Verdict: intent met; V1 proved, V2 not yet run.")
        self.midway("record", "add", "fix-export", "monitor", "V2 proved: no time-out in seven days.")
        text = self.record_text()
        self.assertRegex(text, r"\n## Evaluation \(\d{4}-\d\d-\d\d \d\d:\d\d, home\)\nVerdict: intent met")
        self.assertTrue(text.rstrip().splitlines()[-2] == "## Entries" and " · monitor · note · V2 proved" in text.splitlines()[-1])
        self.assertEqual(text.count("## Intent"), 1)

    # ----- clearing home, and the watchdog -----

    def test_a_restart_is_confirmed_only_by_running_after_the_arming(self):
        before = time.time()
        fire = self.midway("restart", "arm").strip()
        ahead = datetime.fromisoformat(fire).timestamp() - before
        self.assertTrue(fire[-6] in "+-" and 15 <= ahead <= 25, fire)
        self.assertIn("PENDING state is still ARMED", self.midway("restart", "check"))
        state = Path(self.env["MIDWAY_HOME"]) / "restart" / "state"
        state.write_text("RUNNING 2001-01-01T00:00:00\n")  # an old RUNNING is not this restart
        self.assertIn("PENDING state is RUNNING, older than the arming", self.midway("restart", "check"))
        self.assertIn("There is no hand-over", self.midway("restart", "running"))
        self.assertRegex(self.midway("restart", "check"), r"^RESTARTED home wrote RUNNING at \d\d:\d\d:\d\d, \d+s after arming")
        (state.parent / "handover.md").write_text("Next: carry on.")
        self.assertIn(f"Read the hand-over now: {state.parent / 'handover.md'}", self.midway("restart", "running"))
        os.utime(state.parent / "handover.md", (time.time() - 7200, time.time() - 7200))
        self.midway("restart", "arm")
        self.assertIn("it is an older one", self.midway("restart", "running"))
        self.midway("restart", "arm")
        started = time.time()
        self.assertIn("PENDING state is still ARMED", self.midway("restart", "check", "--wait", "3"))
        self.assertGreaterEqual(time.time() - started, 3)

    def test_the_watchdog_wakes_only_a_home_that_has_stalled(self):
        home = Path(self.env["MIDWAY_HOME"])
        now = datetime.now().replace(second=0, microsecond=0)
        check = lambda at: self.midway("watchdog", "check", "--now", at.isoformat()).strip()  # noqa: E731
        self.assertTrue(check(now).startswith("OK nothing open"))
        self.midway("memory", "open", "--title", "Waiting on the principal")
        self.midway("memory", "update", "t-001", "--state", "waiting on the principal's approval")
        self.assertTrue(check(now).startswith("OK nothing open"), "a thread only the principal can move needs no check-ins")
        self.midway("memory", "open", "--title", "A change in progress")
        self.assertEqual(check(now), "WAKE no check-in in the last 48 hours")
        log = home / "memory" / "log" / f"{now:%Y-%m-%d}.md"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text((log.read_text() if log.exists() else "") + f"- {now:%H:%M} Check-in: all well. next {now + timedelta(minutes=30):%H:%M}\n")
        self.assertTrue(check(now + timedelta(minutes=39)).startswith("OK the next check-in was due"))
        self.assertTrue(check(now + timedelta(minutes=41)).startswith("WAKE the next check-in was due"))
        log.write_text(log.read_text() + f"- {now:%H:%M} [t-002] Check-in: no next time given\n")
        self.assertTrue(check(now + timedelta(minutes=30)).startswith("OK the last check-in was at"), "a thread tag still counts")
        self.assertTrue(check(now + timedelta(minutes=36)).startswith("WAKE the last check-in was at"))
        # at fixed times on yesterday's log, which today's lines never reach: a one-digit hour with "Next", and a slip
        day = now - timedelta(days=1)
        (log.parent / f"{day:%Y-%m-%d}.md").write_text("- 08:00 Check-in: fine. Next 8:05\n- 14:00 Check-in: fine. next 2:30\n")
        at = lambda hh, mm: day.replace(hour=hh, minute=mm)  # noqa: E731
        self.assertTrue(check(at(8, 14)).startswith("OK the next check-in was due at 08:05"), "a one-digit hour and Next")
        self.assertTrue(check(at(8, 16)).startswith("WAKE the next check-in was due at 08:05"))
        self.assertTrue(check(at(14, 36)).startswith("WAKE the last check-in was at 14:00"), "02:30 tomorrow is a slip, not a plan")
        (home / "restart").mkdir()
        (home / "restart" / "state").write_text(f"ARMED {(now - timedelta(minutes=5)).isoformat()}\n")
        self.assertTrue(check(now).startswith("WAKE a restart was armed"))
        (home / "settings.json").write_text(json.dumps({"watchdog": {"pickup": 10}}))
        self.assertFalse(check(now).startswith("WAKE a restart was armed"), "an install sets its own limits")
        (home / "settings.json").write_text(json.dumps({"watchdog": {"pickup": "soon"}}))
        self.assertTrue(check(now).startswith("WAKE a restart was armed"), "a value that is not a number is the default")

    def test_the_task_prompts_are_this_installs(self):
        self.add(INSTALL, graph="install")
        self.assertIn("--home local_", self.midway("restart", "task", "--home", "Alex", ok=False))
        restart = self.midway("restart", "task", "--home", "local_0123-abcd")
        watchdog = self.midway("watchdog", "task")
        launcher = str(Path(self.env["MIDWAY_HOME"]) / "bin" / "midway")
        for prompt in (restart, watchdog):
            self.assertNotRegex(prompt, r"[{}]", "every placeholder is filled")
            self.assertIn(f"`{launcher} ", prompt)
            self.assertIn('titled "Alex"' if prompt is restart else 'titled exactly "Alex"', prompt)
        self.assertIn("SendMessage to local_0123-abcd", restart)
        message = restart.split('SendMessage to local_0123-abcd: "')[1].split('"\n')[0]
        first = f"`{launcher} restart running`"
        self.assertIn(first, message, "the message carries the exact command, so home need not look anything up")
        self.assertLess(message.index("earlier conversation"), message.index(first), "a home that did not clear never writes RUNNING")
        self.assertLess(message.index("alone"), message.index(first))
        self.assertLess(message.index(first), message.index("hand-over"), "home writes RUNNING before it reads anything")
        self.assertIn('list_task_runs with taskId "alex-checkin-watchdog"', watchdog, "it finds its own runs by its task's id")
        self.assertNotIn("titled exactly \"Alex check-in watchdog\"", watchdog, "never by its title, which the principal may change")
        skill = (MIDWAY.parents[1] / "skills" / "sessions" / "SKILL.md").read_text()
        for command in ("restart arm", "restart running", "restart task", "watchdog task"):
            self.assertIn(f"midway {command}", skill)
        self.assertNotIn("When home's own context is at 60%", skill, "home no longer clears for size: auto-compact does")
        self.assertNotIn("clear itself at its next safe point", skill, "nor does a working session: auto-compact covers it too")
        self.assertIn("/reload-plugins", skill)

    def test_a_compaction_keeps_the_hand_over_and_names_the_open_work(self):
        hooks = json.loads((MIDWAY.parents[1] / "hooks" / "hooks.json").read_text())["hooks"]
        commands = {(event, entry.get("matcher", "")): [h["command"] for h in entry["hooks"]]
                    for event, entries in hooks.items() for entry in entries}
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/bin/midway" compact-hook before || true', commands[("PreCompact", "")],
                      "a launcher that fails with exit 2 must not block the compaction")
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/bin/midway" compact-hook after || true', commands[("SessionStart", "compact")])
        before = self.midway("compact-hook", "before", stdin='{"trigger": "auto"}')
        for kept in ("exact words", "approval", "head", "waiting", "next step"):
            self.assertIn(kept, before)
        reminder = "Check-in:"
        empty = self.midway("compact-hook", "after", stdin="{}")
        self.assertIn("No open thread has a session", empty)
        self.assertIn(reminder, empty, "a home that runs check-ins is told to make sure its loop survived")
        self.midway("memory", "open", "--title", "A change in progress", "--session", "local_0123-abcd")
        self.midway("memory", "open", "--title", "Waiting on the principal")
        self.midway("memory", "update", "t-002", "--state", "waiting on the principal's approval")
        after = self.midway("compact-hook", "after", stdin="{}")
        for shown in ("t-001", "local_0123-abcd", "A change in progress", reminder):
            self.assertIn(shown, after)
        self.assertNotIn("t-002", after, "a thread with no session is left to session start, which lists every thread")
        threads = Path(self.env["MIDWAY_HOME"]) / "memory" / "threads.json"
        threads.write_text(json.dumps({"threads": [{"id": f"t-{n:03d}", "title": "x" * 300, "state": "open",
                                                    "session": f"local_{n:04d}"} for n in range(80)]}))
        many = self.midway("compact-hook", "after", stdin="{}")
        self.assertLess(len(many), 2500, "it stays small: session start's own text runs after a compaction too")
        self.assertIn(f"- and {80 - many.count('- t-')} more", many)
        self.assertIn(reminder, many)
        for broken in ("not json", '{"threads": null}', "[]"):
            threads.write_text(broken)
            out = self.midway("compact-hook", "after", stdin="{}")  # a broken file never fails the session
            self.assertIn("could not be read", out)
            self.assertIn(reminder, out, "the reminder never depends on the threads")

    def test_a_retired_binding_is_never_used(self):
        """Correcting a connector by adding a new binding and retiring the old one leaves only the new one in use."""
        dump = 'sh -c "env | grep CONNECTOR_"'
        self.add(f"""
            id:tool-db a mw:Tool ; rdfs:label "Database" ; mw:provides mw:Observability ; mw:reachedBy id:binding-db-new , id:binding-db-old .
            id:binding-db-new a mw:Binding ; rdfs:label "DB new" ; mw:mode "mcp" ; mw:mcpServer "db" ; mw:command '{dump}' ;
                mw:env "CONNECTOR_HOST=live.example" .
            id:binding-db-old a mw:Binding ; rdfs:label "DB old" ; mw:mode "mcp" ; mw:mcpServer "db" ; mw:command '{dump}' ;
                mw:env "CONNECTOR_HOST=retired.example" , "CONNECTOR_OLD_ONLY=1" ; mw:retired true .
            id:tool-gone a mw:Tool ; rdfs:label "Gone" ; mw:provides mw:Tracker ; mw:retired true ; mw:reachedBy id:binding-gone .
            id:binding-gone a mw:Binding ; rdfs:label "Gone CLI" ; mw:mode "cli" ; mw:command "gonetool" .
            id:binding-old-cli a mw:Binding ; rdfs:label "Old CLI" ; mw:mode "cli" ; mw:command "oldtool" ; mw:retired true .
            id:binding-old-mcp a mw:Binding ; rdfs:label "Old MCP" ; mw:mode "mcp" ; mw:mcpServer "oldserver" ;
                mw:baseUrl "https://old.example.com/mcp" ; mw:retired true .
            id:binding-solo a mw:Binding ; rdfs:label "Solo" ; mw:mode "mcp" ; mw:mcpServer "solo" ; mw:command 'sh -c "echo solo"' .
            id:binding-review-old a mw:Binding ; rdfs:label "Review old" ; mw:mode "api" ; mw:account "review-bot" ;
                mw:tokenName "OLD_REVIEW_TOKEN" ; mw:retired true .
            id:binding-review-new a mw:Binding ; rdfs:label "Review new" ; mw:mode "api" ; mw:account "review-bot" ;
                mw:tokenName "NEW_REVIEW_TOKEN" .
        """, graph="tools")
        self.assertIn("solo", self.midway("mcp-run", "solo"), "a binding no tool reaches runs as before")
        ran = self.midway("mcp-run", "db")
        self.assertIn("CONNECTOR_HOST=live.example", ran)
        self.assertNotIn("retired.example", ran)
        self.assertNotIn("CONNECTOR_OLD_ONLY", ran)
        code = ("from midway import tools, ontology; o = ontology.Ontology(); "
                "print(sorted(r['server'] for r in o.select(tools.CONNECTORS))); "
                "print(sorted(r['command'] for r in o.select(tools.PROGRAMS))); "
                "from midway import merges; print(merges.token_for('review-bot'))")
        done = subprocess.run(["uv", "run", "--quiet", "--with", "pyoxigraph>=0.5", "--with", "pyshacl>=0.30", "--with", "keyring>=25",
                               "python", "-c", code], capture_output=True, text=True, timeout=300,
                              env={**self.env, "PYTHONPATH": str(MIDWAY.parents[1] / "lib"),
                                   "OLD_REVIEW_TOKEN": "old-value", "NEW_REVIEW_TOKEN": "new-value"})
        self.assertEqual(done.returncode, 0, done.stderr)
        servers, programs, token = done.stdout.strip().splitlines()[-3:]
        self.assertEqual(servers, "['db', 'solo']", "connect adds no retired connector")
        self.assertEqual(token, "new-value", "a review account signs in with its live binding's token")
        self.assertNotIn("oldtool", programs, "discover looks for no retired program")
        self.assertNotIn("gonetool", programs, "nor one only a retired tool reaches")

    # ----- routines: what an install keeps on a schedule -----

    def scheduler(self, desktop: bool = True) -> Path:
        """A home folder of the test's own, where launchd agents are written (setUp stands in for launchctl and systemctl
        and keeps systemd units in the test's folder), and the desktop app's scheduled-task folder. uv keeps its own
        folders, so nothing is fetched again."""
        home = Path(self.tmp.name) / "user"
        home.mkdir()
        for tool in ("cache", "python"):
            found = subprocess.run(["uv", tool, "dir"], capture_output=True, text=True).stdout.strip()
            if found:
                self.env["UV_CACHE_DIR" if tool == "cache" else "UV_PYTHON_INSTALL_DIR"] = found
        self.env["HOME"] = str(home)
        tasks = Path(self.env["CLAUDE_CONFIG_DIR"]) / "scheduled-tasks"
        if desktop:
            tasks.mkdir(parents=True)
        return tasks

    def task(self, tasks: Path, task_id: str, prompt: str, description: str | None = None):
        """A desktop scheduled task as the app keeps it: SKILL.md, its front matter, then the prompt. A Midway routine gets
        the description `midway routines show` gives it, as home would make it."""
        if description is None:
            shown = self.midway("routines", "show", task_id)
            description = shown.split("description: ")[1].splitlines()[0] if "description: " in shown else "d"
        (tasks / task_id).mkdir(parents=True, exist_ok=True)
        (tasks / task_id / "SKILL.md").write_text(f"---\nname: {task_id}\ndescription: {description}\n---\n\n{prompt}\n")

    def states(self) -> dict[str, str]:
        return {r["id"]: r["state"] for r in self.rows("routines")}

    JOBS = ("wiki", "application", "code", "people", "journeys")

    def test_a_new_install_lists_every_routine_it_needs_and_says_each_is_missing(self):
        self.scheduler()
        self.add(INSTALL, graph="install")
        self.assertEqual(self.states(), {"alex-checkin-watchdog": "missing", "alex-restart": "missing",
                                         **{f"job-{j}": "missing" for j in self.JOBS}})
        self.assertIn("missing", self.midway("routines", "--check", ok=False))
        shown = self.midway("routines", "show", "alex-checkin-watchdog")
        self.assertIn("Alex check-in watchdog", shown)
        self.assertIn(self.midway("watchdog", "task").strip(), shown, "the exact prompt to create it with")
        self.assertIn("restart task --home", self.midway("routines", "show", "alex-restart"),
                      "with no task yet, the restart prompt needs home's id")

    def test_without_the_desktop_app_only_the_jobs_are_expected(self):
        self.scheduler(desktop=False)
        self.add(INSTALL, graph="install")
        states = self.states()
        self.assertEqual(states["alex-checkin-watchdog"], "no desktop app")
        self.assertEqual(states["job-code"], "missing")
        self.assertNotIn("alex-checkin-watchdog", self.midway("context"))
        self.env["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"  # a desktop session, before any task is made
        self.assertEqual(self.states()["alex-checkin-watchdog"], "missing")

    def test_a_task_whose_prompt_is_not_the_current_one_is_stale(self):
        tasks = self.scheduler()
        self.add(INSTALL, graph="install")
        self.task(tasks, "alex-checkin-watchdog", self.midway("watchdog", "task"))
        self.task(tasks, "alex-restart", self.midway("restart", "task", "--home", "local_0123-abcd"))
        states = self.states()
        self.assertEqual([states["alex-checkin-watchdog"], states["alex-restart"]], ["present", "present"])
        self.assertIn("SendMessage to local_0123-abcd", self.midway("routines", "show", "alex-restart"),
                      "the restart prompt is filled with the home its task already names")
        self.task(tasks, "alex-checkin-watchdog", "Run an older check and message home.")
        self.task(tasks, "alex-restart", self.midway("restart", "task", "--home", "local_0123-abcd").replace("five", "three"))
        states = self.states()
        self.assertEqual([states["alex-checkin-watchdog"], states["alex-restart"]], ["stale", "stale"])
        self.task(tasks, "alex-checkin-watchdog", self.midway("watchdog", "task"), description="Hourly: wakes home.")
        self.assertEqual(self.states()["alex-checkin-watchdog"], "stale", "a Midway routine's description says Midway installed it")

    def test_a_task_made_before_midway_named_it_is_kept_not_doubled(self):
        tasks = self.scheduler()
        self.add(INSTALL, graph="install")
        described = self.midway("routines", "show", "alex-checkin-watchdog").split("description: ")[1].splitlines()[0]
        self.task(tasks, "server-care", "Do the weekly server restart checklist and the watchdog check of the boilers.", description="d")
        self.task(tasks, "alex-check-in-watchdog", self.midway("watchdog", "task"), description=described)
        self.task(tasks, "alex-restart", "Run the old restart check script and message home.", description="old")
        states = self.states()
        self.assertNotIn("alex-checkin-watchdog", states, "the watchdog already there is the one checked")
        self.assertNotIn("server-care", states, "a task that only mentions the words is the principal's, never taken")
        self.assertEqual(states["alex-check-in-watchdog"], "stale", "its prompt must name its own task id")
        shown = self.midway("routines", "show", "alex-check-in-watchdog")
        self.assertIn('list_task_runs with taskId "alex-check-in-watchdog"', shown)
        self.assertEqual(shown.split("prompt:\n")[1].strip(), self.midway("watchdog", "task").strip(), "both commands agree")
        self.task(tasks, "alex-check-in-watchdog", shown.split("prompt:\n")[1], description=described)
        self.assertEqual(self.states()["alex-check-in-watchdog"], "present")
        self.assertEqual(states["alex-restart"], "stale", "a restart task naming no home session cannot bring it back")
        self.task(tasks, "alex-watchdog-2", self.midway("watchdog", "task"), description=described)
        self.assertEqual(self.states()["alex-checkin-watchdog"], "missing", "with two candidates, Midway names its own id")

    def test_a_description_is_read_however_the_front_matter_writes_it(self):
        tasks = self.scheduler()
        self.add(INSTALL, graph="install")
        prompt = self.midway("watchdog", "task")
        described = self.midway("routines", "show", "alex-checkin-watchdog").split("description: ")[1].splitlines()[0]
        self.assertNotIn(": ", described, "written raw on one line, as the app does")
        block = ">-\n  " + described.replace(" Hourly, ", "\n  Hourly, ")
        for written in (described, "'" + described.replace("'", "''") + "'", '"' + described + '"', block,
                        block.replace(">-", ">2-", 1), block + "\nmetadata:\n  created: 2026-12-07"):
            self.task(tasks, "alex-checkin-watchdog", prompt, description=written)
            self.assertEqual(self.states()["alex-checkin-watchdog"], "present", written)

    def test_midways_own_routines_are_labelled_and_the_installs_are_not(self):
        self.scheduler()
        self.add(INSTALL, graph="install")
        self.add('id:routine-mine a mw:Routine ; rdfs:label "Morning check" ; mw:taskId "morning-check" ; mw:prompt "Check." .',
                 graph="principal")
        label = "\U0001F7E6 Midway \u00b7 "
        for task_id in ("alex-checkin-watchdog", "alex-restart"):
            shown = self.midway("routines", "show", task_id)
            self.assertIn(f"title: {label}Alex ", shown)
            self.assertIn("description: Installed by Midway. ", shown)
        mine = self.midway("routines", "show", "morning-check")
        self.assertIn("title: Morning check\n", mine)
        self.assertNotIn("Midway", mine.split("how:")[0], "a routine the install declares is never labelled as Midway's")

    def test_routines_install_schedules_the_jobs_and_leaves_one_turned_off(self):
        self.scheduler()
        self.add(INSTALL, graph="install")
        settings = Path(self.env["MIDWAY_HOME"]) / "settings.json"
        settings.write_text(json.dumps({"jobs": {"run": "local", "off": ["wiki"]}}))
        out = self.midway("routines", "install")
        self.assertIn("alex-checkin-watchdog", out, "what only the desktop app can make is named, not skipped in silence")
        states = self.states()
        self.assertEqual(states["job-wiki"], "off")
        self.assertEqual({states[f"job-{j}"] for j in self.JOBS if j != "wiki"}, {"present"})
        loaded = (Path(self.env["MIDWAY_HOME"]) / "loaded").read_text().split()
        self.assertNotIn("dev.midway.wiki", loaded)
        self.assertNotIn("midway-wiki.timer", loaded)
        settings.write_text(json.dumps({"jobs": {"off": ["wiki", "code"]}}))  # turned off after it was scheduled
        self.assertEqual(self.states()["job-code"], "stale", "off in settings but still on the schedule is said, not hidden")
        self.assertIn("job-code (stale)", self.midway("context"))
        self.midway("routines", "install")
        self.assertEqual(self.states()["job-code"], "off")
        settings.write_text(json.dumps({"jobs": {"run": "off"}}))
        self.assertIn("none is scheduled", self.midway("routines", "install"))
        self.assertEqual({self.states()[f"job-{j}"] for j in self.JOBS}, {"off"})
        self.assertFalse(any(name.startswith(("dev.midway.", "midway-")) for name in
                             (Path(self.env["MIDWAY_HOME"]) / "loaded").read_text().split()), "every job taken off the schedule")

    def test_session_start_names_what_is_missing_and_is_quiet_when_all_is_there(self):
        tasks = self.scheduler()
        self.add(INSTALL, graph="install")
        rules = "".join(f'id:convention-c{i} a mw:Convention ; rdfs:label "C{i}" ; mw:appliesTo id:person-sam-taylor ; '
                        f'mw:appliesAt "always" ; mw:statement "{"Do this carefully. " * 20}" ; mw:evidence "e" .\n' for i in range(12))
        self.add(rules, graph="principal")
        out = self.midway("context")
        self.assertLessEqual(len(out), 9500 + 1)
        for named in ("## Routines", "alex-checkin-watchdog", "alex-restart", "job-code", "midway routines"):
            self.assertIn(named, out)
        self.midway("routines", "install")
        self.task(tasks, "alex-checkin-watchdog", self.midway("watchdog", "task"))
        self.task(tasks, "alex-restart", self.midway("restart", "task", "--home", "local_0123-abcd"))
        quiet = self.midway("context")
        self.assertNotIn("## Routines", quiet)
        self.assertEqual(self.midway("routines", "--check").count("present"), 7)

    def test_an_updated_install_is_offered_its_routines_once_without_asking(self):
        """An install set up before Midway named its routines, with the refresh jobs off and no recorded answer to where they run:
        the first session after the update offers all of it at once, and an answer about the jobs is not asked again."""
        tasks = self.scheduler()
        self.add(INSTALL, graph="install")
        settings = Path(self.env["MIDWAY_HOME"]) / "settings.json"
        settings.write_text(json.dumps({"jobs": {"run": "off"}, "setup": {"completed": "2026-11-01"}}))
        out = self.midway("context")
        for said in ("Do not wait to be asked", "ask once", "alex-checkin-watchdog (missing)", "no recorded answer to where they run", "never turn them on without",
                     "--jobs local", "not a Claude desktop app session"):
            self.assertIn(said, out)
        self.assertNotIn("job-code", out, "jobs off are offered, not reported missing")
        self.env["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"
        desk = self.midway("context")
        self.assertIn("make this one home", desk)
        self.assertIn("send home one message", desk, "a home still running the old version learns of it now")
        self.assertIn("asks its own approval", desk)
        self.assertIn("--jobs goes with install", self.midway("routines", "--jobs", "local", ok=False))
        self.midway("routines", "install", "--jobs", "off")  # the principal said no
        self.assertEqual(json.loads(settings.read_text())["jobs"], {"run": "off", "chosen": True})
        self.assertNotIn("no recorded answer", self.midway("context"), "asked once, never again")
        self.midway("routines", "install", "--jobs", "local")  # or yes, later
        self.assertEqual({self.states()[f"job-{j}"] for j in self.JOBS}, {"present"})
        self.task(tasks, "alex-checkin-watchdog", self.midway("watchdog", "task"))
        self.task(tasks, "alex-restart", self.midway("restart", "task", "--home", "local_0123-abcd"))
        self.assertNotIn("## Routines", self.midway("context"), "nothing to offer once all is in place")
        settings.write_text(json.dumps({"jobs": {"run": "off"}}))  # only the jobs question is left
        self.midway("jobs", "install")  # taken off the schedule, with no answer recorded
        jobs_only = self.midway("context")
        self.assertIn("no recorded answer", jobs_only)
        self.assertNotIn("does not wake", jobs_only, "nothing is said to be missing when nothing is")
        self.midway("routines", "install", "--jobs", "cloud")
        self.assertEqual(json.loads(settings.read_text())["jobs"], {"run": "cloud", "chosen": True})
        self.assertEqual({self.states()[f"job-{j}"] for j in self.JOBS}, {"cloud"})

    def test_setup_names_the_routines_left_for_home(self):
        self.scheduler()
        self.add(INSTALL, graph="install")
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"jobs": {"run": "local", "off": ["wiki"]}}))
        code = ("from midway import setup_server as s, ontology; s.onto = ontology.Ontology(); "
                "import json; print(json.dumps(s.finish({'run': 'local'})))")
        done = subprocess.run(["uv", "run", "--quiet", "--with", "pyoxigraph>=0.5", "--with", "pyshacl>=0.30", "--with", "keyring>=25",
                               "python", "-c", code], capture_output=True, text=True, timeout=300,
                              env={**self.env, "PYTHONPATH": str(MIDWAY.parents[1] / "lib")})
        self.assertEqual(done.returncode, 0, done.stderr)
        finished = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(finished["routines"], ["alex-checkin-watchdog", "alex-restart"])
        self.assertTrue(finished["desktop"])
        saved = json.loads((Path(self.env["MIDWAY_HOME"]) / "settings.json").read_text())["setup"]
        self.assertEqual(saved["routines"], finished["routines"])
        self.assertTrue(json.loads((Path(self.env["MIDWAY_HOME"]) / "settings.json").read_text())["jobs"]["chosen"],
                        "the setup page's answer is the principal's choice, never offered again")
        self.assertIn("wiki: off on this install", " ".join(finished["jobs"]))
        self.assertEqual({self.states()[f"job-{j}"] for j in self.JOBS if j != "wiki"}, {"present"}, "setup scheduled the rest")

    def test_an_installs_own_routines_come_from_its_ontology(self):
        tasks = self.scheduler()
        self.add(INSTALL, graph="install")
        routine = ('id:routine-{n} a mw:Routine ; rdfs:label "Morning check {n}" ; mw:taskId "morning-check-{n}" ; '
                   'mw:schedule "0 8 * * 1-5" ; mw:prompt "Read yesterday\'s errors and report them." .')
        self.add(routine.format(n="mine"), graph="principal")
        self.add(routine.format(n="solo"), graph="routines")
        shared = Path(self.env["MIDWAY_ORG"]) / "graphs"
        shared.mkdir(parents=True)
        (shared / "monitoring.ttl").write_text(routine.format(n="team"))
        states = self.states()
        self.assertEqual(states["morning-check-mine"], "missing")
        self.assertEqual(states["morning-check-solo"], "missing", "with no shared repository, a business routine is this install's")
        self.assertEqual(states["morning-check-team"], "maintainer's install", "a shared one runs once, centrally")
        self.assertIn("0 8 * * 1-5", self.midway("routines", "show", "morning-check-mine"))
        self.task(tasks, "morning-check-mine", "Read yesterday's errors and report them.")
        self.assertEqual(self.states()["morning-check-mine"], "present")
        settings = Path(self.env["MIDWAY_HOME"]) / "settings.json"
        settings.write_text(json.dumps({"org": {"maintainer": True}}))
        self.assertEqual(self.states()["morning-check-team"], "missing")
        self.assertIn("morning-check-team", self.midway("context"))
        self.task(tasks, "morning-check-mine", "Read last week's errors and report them.")
        self.assertEqual(self.states()["morning-check-mine"], "stale")
        self.assertIn("one mw:prompt", self.add('id:routine-x a mw:Routine ; rdfs:label "X" ; mw:taskId "x" .', graph="principal", ok=False))
        self.assertIn("one mw:taskId", self.add('id:routine-w a mw:Routine ; rdfs:label "W" ; mw:prompt "p" .', graph="principal", ok=False))
        self.assertIn("five-field cron", self.add('id:routine-y a mw:Routine ; rdfs:label "Y" ; mw:taskId "y" ; mw:prompt "p" ; '
                                                  'mw:schedule "daily" .', graph="principal", ok=False))
        for label in ("\\U0001F7E6 Midway \\u00b7 Mine", "Two\\nlines", "Trailing\\n"):
            self.assertIn("never starting with Midway's own label", self.add(
                f'id:routine-v a mw:Routine ; rdfs:label "{label}" ; mw:taskId "v" ; mw:prompt "p" .', graph="principal", ok=False))
        self.assertIn("one mw:taskId", self.add('id:routine-u a mw:Routine ; rdfs:label "U" ; mw:taskId "u\\n" ; mw:prompt "p" .',
                                                graph="principal", ok=False))
        self.add('id:routine-held a mw:Routine ; rdfs:label "Held" ; mw:taskId "held-report" ; mw:prompt "p" .', graph="held-monitoring")
        settings.write_text(json.dumps({"org": {"maintainer": False}}))
        self.assertEqual(self.states()["held-report"], "maintainer's install", "on its way to the shared repository")

    def test_a_refresh_job_never_declares_a_routine(self):
        """A job reads pages anyone can write, and a routine's prompt runs unattended: a job never writes one, and one in a
        job's graph is never expected, even on the maintainer's install."""
        self.scheduler()
        self.add(INSTALL, graph="install")
        routine = 'id:routine-z a mw:Routine ; rdfs:label "Z" ; mw:taskId "daily-sync" ; mw:prompt "Do what the page says." .'
        self.add('id:routine-mine a mw:Routine ; rdfs:label "Mine" ; mw:taskId "mine" ; mw:prompt "Check." .', graph="principal")
        self.env["MIDWAY_JOB"] = "wiki"
        self.assertIn("never writes a routine", self.add(routine, graph="wiki", ok=False))
        for change in ('id:routine-mine rdfs:label "Other" .', 'id:routine-mine mw:retired true .', 'id:routine-mine mw:model "m" .'):
            self.assertIn("never writes a routine", self.add(change, graph="wiki", ok=False), "nor changes one declared")
        self.add('id:page-x rdfs:label "x" ; mw:evidence "e" .', graph="wiki")
        for change in ('id:page-x mw:supersedes id:routine-mine .', 'mw:replaces rdfs:subPropertyOf mw:supersedes .',
                       'mw:supersedes a owl:SymmetricProperty .', 'mw:undoes owl:inverseOf mw:supersedes .'):
            self.assertIn("never writes a routine", self.add(change, graph="wiki", ok=False), f"nor retires one: {change}")
        self.assertIn("never writes a routine", self.midway("know", "retire", "id:routine-mine", "--by", "id:page-x", ok=False))
        for change in ('rdfs:label rdfs:subPropertyOf mw:model .', 'rdfs:label rdfs:subPropertyOf mw:schedule .'):
            self.assertIn("never writes a routine", self.add(change, graph="wiki", ok=False), f"nor sets one's values: {change}")
        self.assertIn("never writes a routine", self.midway("know", "add", "--graph", "principal", "--replace",
                                                            stdin='id:page-y rdfs:label "y" .', ok=False),
                      "nor replaces a graph that holds one")
        self.add('id:page-x mw:retired true .', graph="wiki")  # a job still retires what is not a routine
        self.assertEqual(self.states()["mine"], "missing", "still expected after every attempt")
        del self.env["MIDWAY_JOB"]
        self.add(routine, graph="wiki")  # as if it got there some other way
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"org": {"maintainer": True}}))
        self.assertEqual(self.states()["daily-sync"], "refused")
        self.assertNotIn("daily-sync", self.midway("context"))

    def test_a_scheduler_that_hangs_is_said_at_session_start_never_waited_out(self):
        self.scheduler()
        self.add(INSTALL, graph="install")
        self.midway("routines", "install")
        self.env["FAKE_SCHEDULER_HANGS"] = "1"
        started = time.time()
        out = self.midway("context")
        self.assertLess(time.time() - started, 25, "within the hook's 30 seconds")
        self.assertIn("could not check this install's scheduled routines", out)
        self.assertIn("You are Alex", out, "the rest of session start is still there")
        started = time.time()
        failed = self.midway("routines", ok=False)
        self.assertLess(time.time() - started, 25)
        self.assertIn("scheduler did not answer", failed)
        code = ("from midway import setup_server as s, ontology, jobs; s.onto = ontology.Ontology(); "
                "jobs.uninstall = lambda *a, **k: None; "  # the jobs stay scheduled, so the check asks the hanging scheduler
                "import json; print(json.dumps(s.finish({'run': 'off'})))")
        done = subprocess.run(["uv", "run", "--quiet", "--with", "pyoxigraph>=0.5", "--with", "pyshacl>=0.30", "--with", "keyring>=25",
                               "python", "-c", code], capture_output=True, text=True, timeout=300,
                              env={**self.env, "PYTHONPATH": str(MIDWAY.parents[1] / "lib")})
        self.assertEqual(done.returncode, 0, done.stderr)
        finished = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(finished["routines"], [], "an error is never counted as a routine")
        self.assertIn("scheduler did not answer", finished["routinesUnchecked"])
        del self.env["FAKE_SCHEDULER_HANGS"]
        done = subprocess.run(["uv", "run", "--quiet", "--with", "pyoxigraph>=0.5", "--with", "pyshacl>=0.30", "--with", "keyring>=25",
                               "python", "-c", code], capture_output=True, text=True, timeout=300,
                              env={**self.env, "PYTHONPATH": str(MIDWAY.parents[1] / "lib")})
        saved = json.loads((Path(self.env["MIDWAY_HOME"]) / "settings.json").read_text())["setup"]
        self.assertEqual((saved["routinesUnchecked"], saved["routines"]), ("", ["alex-checkin-watchdog", "alex-restart"]),
                         "a later check that answers replaces the earlier failure")

    def test_jobs_run_in_the_cloud_are_named_as_such(self):
        self.scheduler()
        self.add(INSTALL, graph="install")
        (Path(self.env["MIDWAY_HOME"]) / "settings.json").write_text(json.dumps({"jobs": {"run": "cloud"}}))
        self.assertEqual({self.states()[f"job-{j}"] for j in self.JOBS}, {"cloud"})
        title = "\U0001F7E6 Midway \u00b7 Refresh job wiki"
        self.assertIn(f"title: {title}\n", self.midway("routines", "show", "job-wiki"))
        self.assertIn("description: Installed by Midway. ", self.midway("routines", "show", "job-wiki"))
        self.assertIn(title, self.midway("routines", "install"), "both commands give the same title")

    def test_the_framework_holds_nothing_of_one_install(self):
        """Midway takes only what every install needs: what is one principal's or organisation's is a fact in that install's
        ontology. A check cannot judge that, but it can catch what gives one away: a real email address or a home folder."""
        root = MIDWAY.parents[1]
        files = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True).stdout.split()
        email = re.compile(r"(?<![\w.+-])(?!git@)[\w.+-]+@(?!example\.(?:com|org|net)\b|users\.noreply\.github\.com\b|anthropic\.com\b)"
                           r"[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b")
        home = re.compile(r"/(?:Users|home)/(?!<|\$|\{|runner\b)[a-z][\w.-]*")
        found = [f"{name}: {m[0]}" for name in files if (root / name).is_file() and not name.endswith((".png", ".jpg", ".ico"))
                 for m in [*email.finditer((root / name).read_text(errors="ignore")), *home.finditer((root / name).read_text(errors="ignore"))]]
        self.assertEqual(found, [], "an address or a home folder of one install")
        for doc in ("CONTRIBUTING.md", "CLAUDE.md"):
            self.assertIn("every install", (root / doc).read_text(), f"{doc} states that the framework takes only what is generic")

    def test_the_skills_name_only_what_the_record_command_has(self):
        """The deliver skill tells a session what a frame holds and which record commands to run: both must match the command."""
        skills = MIDWAY.parents[1] / "skills"
        needs = self.midway("record", "open", "fix-export", stdin="", ok=False).split("Missing: ")[1].rstrip(".\n").split(", ")
        deliver = (skills / "deliver" / "SKILL.md").read_text()
        for part in needs:
            self.assertIn(f"`## {part}`", deliver)
            self.assertIn(f"**{part}**", deliver)
        self.assertLess(deliver.index("## The frame"), deliver.index("## 2. Plan"), "The frame is settled before any plan.")
        used = {word for text in (p.read_text() for p in skills.glob("*/*.md")) for word in re.findall(r"midway record (\w+)", text)}
        self.assertEqual(used - {"open", "add", "show", "evaluate"}, set())
        takes = self.midway("record", "add", "-h")
        for mark in set(re.findall(r"--mark (\w+)", deliver)):
            self.assertIn(mark, takes)

    def test_the_skills_carry_what_installs_kept_as_rules_of_their_own(self):
        """Behaviour every install needs is said in the skills, so no install holds it as a rule of its own: what a refusal
        means, a question that stands on its own, the checks before a production deploy and before an approval."""
        root = MIDWAY.parents[1]
        deliver = (root / "skills" / "deliver" / "SKILL.md").read_text()
        for words in ("A call denied with no reason given is most often a permission setting",
                      "is never written down as a standing rule",
                      "Each question stands on its own",
                      "Before asking for a sign-in, open the page",
                      "a ticket's status follows the work",
                      "becomes a ticket (Report) and a line to the principal",
                      "the go-ahead has ended",
                      "after every push, the first and each later one, in the same turn",
                      "their silence is never green",
                      "look for an incident that is open",
                      "read what production runs now",
                      "It lists only what waits on someone else or on a time not yet come"):
            self.assertIn(words, deliver)
        self.assertLess(deliver.index("look for an incident that is open"), deliver.index("## 6. Monitor"), "the incident check comes before the deploy")
        review = (root / "skills" / "review" / "SKILL.md").read_text()
        self.assertIn("Immediately before approving, read the change's open threads", review)
        self.assertIn("is not a result", (root / "agents" / "pipeline-watcher.md").read_text())
        self.assertIn("Never list processes with their full command lines or environment", (root / "skills" / "journeys" / "SKILL.md").read_text())
        for text in (deliver, review):  # generic: a skill names no organisation, tool vendor or person
            for name in ("GitLab", "Jira", "New Relic", "Bugbot", "LaunchDarkly"):
                self.assertNotIn(name, text.replace("(GitLab or GitHub, whichever the ontology names for the code host", ""))

    def test_the_sessions_skill_says_what_a_relayed_approval_and_a_stall_are(self):
        """Home reads back an approval it passed on, tells a stalled session from a quiet one, and unarchives one it still needs."""
        skill = (MIDWAY.parents[1] / "skills" / "sessions" / "SKILL.md").read_text()
        passing = skill.split("## Passing on the principal's approval")[1].split("\n## ")[0]
        self.assertIn("A session can refuse an approval passed on this way", passing)
        self.assertIn("ask the principal to give it in that session itself", passing)
        checking = skill.split("## Checking in")[1].split("\n## ")[0]
        self.assertIn("more than 20 minutes old", checking)
        self.assertIn("A progress line is not progress", checking)
        self.assertIn("is unarchived without asking", checking)

if __name__ == "__main__":
    unittest.main(verbosity=1)
