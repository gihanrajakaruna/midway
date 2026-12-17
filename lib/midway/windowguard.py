"""A PreToolUse guard for observability and other time-series reads: refuse a window wider than the install allows.

Observability services charge, or slow down, by the window a query scans, not by its filters: a 90-day log search
costs about the same however narrow its WHERE, and re-running it while refining a pattern pays that each time. A
written rule alone does not stop sessions opening 30- and 90-day windows, so the limits live here, in code, from the
install's settings (`window_guard`):

- Log reads: at most `log_hours` (default 24).
- Any other time-series read: at most `max_days` (default 7).
- A service's own usage and billing data is exempt: event types whose name says usage, consumption or billing, and
  any listed in `exempt_events`.

It applies to:
- every MCP tool of a server the ontology names for the observability capability (noted in cache/window-guard.json
  at session start), or listed in `servers`;
- any other MCP tool whose name says it reads logs, metrics, traces, spans, aggregates or error groups;
- shell commands that run the observability tool's command-line tool, one listed in `commands`, or a common cloud or
  cluster log reader.
It reads windows written as SINCE/UNTIL query clauses, start and end arguments (epoch, ISO or relative such as
`now-7d`), and spans such as 7d, P7D or last_30_days. A read with no window of its own uses the tool's short default
and passes; one given only a start runs to now.

Only the principal can allow a wider window for a while, by writing an expiry time into <home>/window-wide-until (ISO
time or epoch seconds). Each guarded read is appended to <home>/window-queries.log, so spend can be traced to the
session that made it. The guard fails open: if it cannot read the event, it lets the call through.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

from .home import HOME

OVERRIDE = HOME / "window-wide-until"
LOG = HOME / "window-queries.log"
CACHE = HOME / "cache" / "window-guard.json"
DEFAULTS = {"log_hours": 24, "max_days": 7, "servers": [], "commands": [], "exempt_events": []}

MINUTE, HOUR, DAY = 60, 3600, 86400
SLACK = HOUR  # "the last 24 hours" or a start a little before yesterday's same time still passes
UNITS = {"s": 1, "sec": 1, "second": 1, "m": MINUTE, "min": MINUTE, "minute": MINUTE, "h": HOUR, "hr": HOUR,
         "hour": HOUR, "d": DAY, "day": DAY, "w": 7 * DAY, "wk": 7 * DAY, "week": 7 * DAY, "mo": 31 * DAY,
         "month": 31 * DAY, "y": 366 * DAY, "year": 366 * DAY}
KEYWORDS = {"today": DAY, "yesterday": 2 * DAY, "this week": 7 * DAY, "last week": 14 * DAY, "this month": 31 * DAY,
            "last month": 62 * DAY, "this quarter": 92 * DAY, "last quarter": 184 * DAY, "this year": 366 * DAY,
            "last year": 732 * DAY}
USAGE = re.compile(r"usage|consumption|billing", re.I)
SERIES_NAME = re.compile(r"logs?(?![a-z])|metric|traces?(?![a-z])|spans?(?![a-z])|aggregat|time.?series|golden|"
                         r"error.?groups?|telemetry|apm(?![a-z])", re.I)
LOG_NAME = re.compile(r"(?<![a-z])logs?(?![a-z])|log.?(statistics|patterns)", re.I)
START_KEYS = ("start_time_ms", "start_time", "starttime", "startdate", "start_date", "start", "since", "from",
              "from_time", "after", "begin", "starttimestamp", "start_ts")
END_KEYS = ("end_time_ms", "end_time", "endtime", "enddate", "end_date", "end", "until", "to", "to_time", "before",
            "endtimestamp", "end_ts")
SPAN_KEYS = ("lookback", "window", "duration", "period", "time_range", "timerange", "range", "last")
QUERY = re.compile(r"\bSELECT\b.+?\bFROM\b", re.I | re.S)
CLAUSE_END = r"(?=\s+(?:UNTIL|COMPARE|TIMESERIES|FACET|LIMIT|WITH|EXTRAPOLATE|ORDER|SLIDE|SINCE)\b|\s*\)|\s*['\"]?\s*$)"
LOG_COMMANDS = r"kubectl\s+logs|aws\s+(?:logs|cloudwatch)|gcloud\s+logging|az\s+monitor|logcli"  # common log readers


def settings() -> dict:
    try:
        saved = json.loads((HOME / "settings.json").read_text()).get("window_guard") or {}
    except (OSError, ValueError, AttributeError):
        saved = {}
    return {**DEFAULTS, **saved}


def cached() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def span(text: str) -> float | None:
    """A length of time such as 7d, 24h, 30 minutes, P7D, last_30_days or 1w, in seconds."""
    t = str(text).strip().lower().replace("_", " ")
    m = re.fullmatch(r"p(?:t)?(\d+(?:\.\d+)?)([dwhm])", t)  # ISO 8601 durations, the common short forms
    if m:
        return float(m.group(1)) * {"d": DAY, "w": 7 * DAY, "h": HOUR, "m": MINUTE}[m.group(2)]
    m = re.fullmatch(r"(?:last\s+)?(\d+(?:\.\d+)?)\s*([a-z]+?)s?", t)
    if m and m.group(2) in UNITS:
        return float(m.group(1)) * UNITS[m.group(2)]
    return None


def instant(value, now: float, millis: bool = False) -> float | None:
    """A point in time, in epoch seconds, from a number, an ISO date, `now`, `now-7d`, `-7d` or `7 days ago`."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        v = float(value)
        return v / 1000 if (millis or v > 1e11) else v if v > 1e8 else None
    t = str(value).strip().strip("'\"").strip()
    low = t.lower()
    if low == "now":
        return now
    if low in KEYWORDS:
        return now - KEYWORDS[low]
    m = re.fullmatch(r"(?:now\s*)?-\s*(.+)", low) or re.fullmatch(r"(.+?)\s+ago", low)
    if m and span(m.group(1)) is not None:
        return now - span(m.group(1))
    if re.fullmatch(r"\d{12,14}", t):
        return int(t) / 1000
    if re.fullmatch(r"\d{9,11}", t):
        return float(t)
    iso = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", t.replace(" ", "T", 1)).replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(iso)
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def exempt(events: set[str]) -> bool:
    """Every event type the query reads is the service's own usage or billing data."""
    listed = {e.lower() for e in settings()["exempt_events"]}
    return bool(events) and all(USAGE.search(e) or e in listed for e in events)


def query_window(query: str, now: float) -> tuple[float | None, set[str]]:
    """The widest window a query with SINCE/UNTIL clauses scans, in seconds (None if unreadable), and the event types
    it reads."""
    q = " ".join(query.split())
    events = {e.strip().lower() for group in re.findall(r"\bFROM\s+([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)", q, re.I)
              for e in group.split(",")}
    sinces = [m.group(1) for m in re.finditer(r"\bSINCE\s+(.+?)" + CLAUSE_END, q, re.I)]
    untils = [m.group(1) for m in re.finditer(r"\bUNTIL\s+(.+?)" + CLAUSE_END, q, re.I)]
    if not sinces:
        return HOUR, events  # the usual default window of such query languages
    end = instant(untils[-1], now) if untils else now
    widths = []
    for s in sinces:
        start = instant(s, now)
        if start is None or end is None:
            return None, events
        widths.append(end - start)
    return max(widths), events


def mcp_window(name: str, args: dict, now: float) -> tuple[float | None, bool, bool]:
    """(window in seconds or None if unreadable, reads logs, has a window at all) for an MCP tool call."""
    logs = bool(LOG_NAME.search(name)) or str(args.get("productType", "")).lower() == "logs"
    widths, found = [], False
    for value in args.values():  # a query, wherever a tool takes it
        if isinstance(value, str) and QUERY.search(value):
            found = True
            width, events = query_window(value, now)
            if exempt(events):
                continue
            logs = logs or any(e == "log" or e.startswith("log_") for e in events)
            widths.append(width)
    a = {str(k).lower(): v for k, v in args.items()}
    start_key = next((k for k in START_KEYS if a.get(k) not in (None, "")), None)
    end_key = next((k for k in END_KEYS if a.get(k) not in (None, "")), None)
    if start_key:
        found = True
        start = instant(a[start_key], now, start_key.endswith("_ms"))
        end = instant(a[end_key], now, end_key.endswith("_ms")) if end_key else now
        widths.append(None if start is None or end is None else end - start)
    span_key = next((k for k in SPAN_KEYS if a.get(k) not in (None, "")), None)
    if span_key and not start_key:
        found = True
        widths.append(span(a[span_key]))
    if not found:
        return HOUR, logs, False
    if any(w is None for w in widths):
        return None, logs, True
    return (max(widths) if widths else 0), logs, True


def shell_window(command: str, now: float) -> tuple[float | None, bool, bool]:
    """(window, reads logs, has a window) for a shell command that reads telemetry."""
    widths, logs = [], bool(re.search(LOG_COMMANDS + r"|log-analytics", command, re.I))
    for m in re.finditer(r"SELECT\b.+?\bFROM\b.+?(?=[\"']\s|[\"']$|$)", command, re.I | re.S):
        width, events = query_window(m.group(0), now)
        if exempt(events):
            continue
        logs = logs or any(e == "log" or e.startswith("log_") for e in events)
        widths.append(width)
    for flag in ("since", "freshness", "offset", "timespan", "start-time"):
        m = re.search(rf"--{flag}[= ]\s*['\"]?([^\s'\"]+)", command)
        if not m:
            continue
        value = m.group(1)
        if flag == "start-time":
            start = instant(int(value) if value.isdigit() else value, now)
            widths.append(None if start is None else now - start)
        elif flag == "timespan" and "/" in value:
            a, b = value.split("/", 1)
            s, e = instant(a, now), (instant(b, now) if not b.upper().startswith("P") else None)
            widths.append(span(b) if s is not None and e is None and span(b) else (e - s if s and e else None))
        else:
            widths.append(span(value))
    m = re.search(r"--since-time[= ]\s*['\"]?([^\s'\"]+)", command)
    if m:
        start = instant(m.group(1), now)
        widths.append(None if start is None else now - start)
    if not widths:
        return HOUR, logs, False
    if any(w is None for w in widths):
        return None, logs, True
    return max(widths), logs, True


def guarded_servers() -> set[str]:
    return {s.lower() for s in [*settings()["servers"], *cached().get("servers", [])]}


def shell_reads(command: str) -> bool:
    """The command runs an observability command-line tool or a common log reader."""
    names = {c.split()[0] for c in [*settings()["commands"], *cached().get("commands", [])] if c.strip()}
    known = "|".join([LOG_COMMANDS, *(rf"(?<![\w.-]){re.escape(n)}(?![\w-])" for n in names)])
    return bool(re.search(known, command, re.I))


def _override(now: float) -> bool:
    try:
        until = instant(OVERRIDE.read_text().strip(), now)
    except OSError:
        return False
    return until is not None and until > now


def _size(seconds: float) -> str:
    return f"{seconds / DAY:.1f} days" if seconds >= 2 * DAY else f"{seconds / HOUR:.1f} hours"


def decide(event: dict, now: float | None = None) -> str | None:
    """The reason to refuse this call, or None to let it through."""
    now = time.time() if now is None else now
    tool = str(event.get("tool_name", ""))
    args = event.get("tool_input") or {}
    if tool == "Bash":
        command = str(args.get("command", ""))
        if not shell_reads(command):
            return None
        width, logs, found = shell_window(command, now)
        shown = command
    elif tool.startswith("mcp__"):
        parts = tool.split("__")
        server, name = (parts[1] if len(parts) > 2 else ""), parts[-1]
        if server.lower() not in guarded_servers() and not SERIES_NAME.search(name):
            return None
        width, logs, found = mcp_window(name, args, now)
        shown = next((v for v in args.values() if isinstance(v, str) and QUERY.search(v)), "")
    else:
        return None
    if not found:
        return None
    s = settings()
    limit = float(s["log_hours"]) * HOUR if logs else float(s["max_days"]) * DAY
    try:
        with LOG.open("a") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')}\t{event.get('cwd', '')}\t{tool}\t"
                    f"{'log' if logs else 'other'}\t{'?' if width is None else round(width)}\t"
                    f"{' '.join(str(shown).split())[:300]}\n")
    except OSError:
        pass
    if width is not None and width <= limit + SLACK:
        return None
    if _override(now):
        return None
    what = "a log read" if logs else "a time-series read"
    if width is None:
        return ("Refused by Midway's window guard: this read's time window could not be worked out. Give it a plain "
                "window, such as the last hour or the last day.")
    return (f"Refused by Midway's window guard: {what} over {_size(width)}; the limit is {_size(limit)}. "
            "Observability tools charge by the window a query scans, not its filters. Narrow it: find the pattern "
            "over the last hour, confirm it over one day, ask for every grouping in one query, and prefer request, "
            "error or metric data to raw logs. If the question truly needs a longer window, stop and tell your "
            "orchestrator or principal why, in one line. Only the principal can allow a wider window; never create "
            f"{OVERRIDE} yourself.")


def hook(stdin: str):
    try:
        reason = decide(json.loads(stdin))
    except Exception:  # fail open: a broken guard must not stop work
        return
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}}))


NOTED = """SELECT DISTINCT ?server ?command WHERE { ?t a mw:Tool ; mw:provides mw:Observability ; mw:reachedBy ?b .
  FILTER NOT EXISTS { ?t mw:retired true } FILTER NOT EXISTS { ?b mw:retired true }
  OPTIONAL { ?b mw:mcpServer ?server } OPTIONAL { ?b mw:mode "cli" ; mw:command ?command } }"""


def note(o):
    """Note the observability connectors and command-line tools the ontology names, for the hook to read without
    loading the ontology (it runs before every MCP and shell call)."""
    rows = o.select(NOTED)
    found = {"servers": sorted({r["server"] for r in rows if r.get("server")}),
             "commands": sorted({r["command"] for r in rows if r.get("command")})}
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(found))
    except OSError:
        pass
