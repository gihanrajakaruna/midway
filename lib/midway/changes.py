"""Read a change record, or close it as Completed or Failed, in whatever change-management system the ontology names.

Midway names no product. The tool that provides mw:ChangeManagement defines the operations in its binding (see
operations.py): `show` (prints the record {id}) and `close` (closes {id} as {status}, Completed or Failed, with
{reason} when it failed). Only those two moves are offered here, so a permission rule for this command grants nothing
else. Raising a change record goes through the tool itself (`midway tool change management`), as any other step does.
"""
import sys

from .operations import needed


def main(action: str, change: str, status: str | None, reason: str | None):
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
