"""Read a change record, write its close-out fields, or close it as Completed or Failed, in whatever
change-management system the ontology names.

Midway names no product. The tool that provides mw:ChangeManagement defines the operations in its binding (see
operations.py): `show` (prints the record {id}), `record` (writes the close-out fields in the JSON file {file} to
{id}) and `close` (closes {id} as {status}, Completed or Failed, with {reason} when it failed). Only these moves are
offered here, so a permission rule for this command grants nothing else: `record` passes on only the close-out
fields, those named in the binding's RECORD_FIELDS setting (mw:env, space-separated) or, by default, what was done
(implementation_record), how it was checked (validation), the evidence and a note. Raising a change record goes
through the tool itself (`midway tool change management`), as any other step does.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

from .operations import needed

RECORD_FIELDS = ("implementation_record", "validation", "evidence", "note")


def record(change: str, file: str | None):
    if not file:
        sys.exit("record needs --file: a JSON object with the close-out fields.")
    ops = needed("mw:ChangeManagement", "change management", "record")
    allowed = ops.env.get("RECORD_FIELDS", "").split() or list(RECORD_FIELDS)
    try:
        with open(file) as f:
            given = json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"{file} is not a readable JSON file: {e}")
    if not isinstance(given, dict):
        sys.exit(f"{file} must hold a JSON object of close-out fields.")
    fields = {k: v for k, v in given.items() if k in allowed and v not in (None, "", [], {})}
    if not fields:
        sys.exit(f"{file} has none of the close-out fields {', '.join(allowed)}.")
    left_out = sorted(k for k in given if k not in allowed)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as out:  # only the close-out fields go on
        json.dump(fields, out)
    try:
        done = ops.run("record", {"id": change, "file": out.name})
    finally:
        os.unlink(out.name)
    if done.returncode:  # one field the tool does not take refuses them all, and its error seldom says which
        said = (done.stderr or done.stdout).strip()[:300].rstrip(".")
        sys.exit(f"{ops.tool} could not record {change}{': ' + said if said else ''}. It was sent {', '.join(fields)}: "
                 "where the tool takes only some of these, name them in its binding's RECORD_FIELDS (mw:env) and put "
                 "the rest in a field it takes.")
    print(done.stdout.strip() or f"{change}: recorded {', '.join(fields)} in {ops.tool}.")
    if left_out:
        print(f"Left out, as they are not close-out fields: {', '.join(left_out)}.")


def main(action: str, change: str, status: str | None, reason: str | None, file: str | None = None):
    if action == "record":
        return record(change, file)
    if action == "show":
        ops = needed("mw:ChangeManagement", "change management", "show")
        done = ops.run("show", {"id": change})
    else:
        if status not in ("Completed", "Failed"):
            sys.exit("A change can only be closed here, as Completed or Failed.")
        if status == "Failed" and not reason:
            sys.exit("A failed change needs --reason.")
        ops = needed("mw:ChangeManagement", "change management", "close")
        done = ops.run("close", {"id": change, "status": status, "reason": reason or ""})
    if done.returncode:
        sys.exit(f"{ops.tool} could not {action} {change}: {(done.stderr or done.stdout).strip()[:300]}")
    print(done.stdout.strip() or f"{change} closed as {status} in {ops.tool}.")
    if action == "close":
        from . import stage
        stage.ended(f"Closing {change}")
