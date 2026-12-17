"""The prompt cache Midway sets in Claude Code's own settings, so a session that rests between turns is not billed for
writing its whole context again.

`promptCacheTtl` "1h": a session drawing on usage credits gets five minutes unless this is set, and one that waits longer (a
pipeline, a colleague's answer, home between wakes) then writes everything it holds again. It is a documented setting, for
the main conversation only; subagents keep five minutes. `midway limits` shows it, `--apply` writes it, with a dated backup:
that key and no other, and never over a value someone chose. Settings "limits": {"cache": "1h"}; "" leaves it alone."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .home import settings

KEY = "promptCacheTtl"
CACHE = "1h"


def wanted() -> str:
    given = settings().get("limits")
    return str(given.get("cache", CACHE) or "") if isinstance(given, dict) else CACHE


def load(path: Path) -> dict:
    """The file's settings; one that is there and cannot be read is never written over."""
    if not path.exists():
        return {}
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"{path} could not be read ({e}), so nothing was changed.")
    if not isinstance(found, dict):
        sys.exit(f"{path} holds no settings object, so nothing was changed.")
    return found


def offer() -> str:
    """Session start's line where the one-hour cache is not set: to home, or to every session of an install with no home, never a refresh job's."""
    try:
        from .homewatch import MARK, read
        home, ids = read(MARK), (os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("CLAUDE_CODE_HOST_SESSION_ID"))
        if not wanted() or os.environ.get("MIDWAY_JOB") or home and not {home.get("session"), home.get("host")} & {i for i in ids if i}:
            return ""
        file = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
        if KEY in (json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}):
            return ""
    except Exception:  # noqa: BLE001 - settings that cannot be read are nobody's to change; session start goes on
        return ""
    return (f"**The one-hour prompt cache is not set**, so a session that rests over five minutes may be billed for writing its whole context again. "
            f"Offer the principal `midway limits --apply`, which writes `{KEY}` in Claude Code's settings. If they say no, set "
            "`\"limits\": {\"cache\": \"\"}` in Midway's settings.json, and it is not offered again.\n\n")


def write(file: Path, key: str, value) -> None:
    file = file.resolve()  # a settings file linked from elsewhere is changed where it lives, and stays a link
    found = load(file)
    file.parent.mkdir(parents=True, exist_ok=True)
    if file.exists():
        backup = file.with_name(f"{file.name}.{datetime.now():%Y%m%d-%H%M%S}.bak")
        backup.write_bytes(file.read_bytes())
        backup.chmod(0o600)
    tmp = file.with_name(f"{file.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({**found, key: value}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if file.exists():
        tmp.chmod(file.stat().st_mode & 0o777)
    tmp.replace(file)


def main(args) -> None:
    file = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
    now, want = load(file).get(KEY), wanted()
    print(f"{KEY} in {file}: {now or 'not set'}" + (f", Midway's is {want}" if want and not now else ""))
    if now or not want:
        print("Nothing to change.")
    elif not args.apply:
        print("`midway limits --apply` writes it.")
    else:
        write(file, KEY, want)
        print(f"Written: {KEY}. A session that is running may take it only when it next starts.")
