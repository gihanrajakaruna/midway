"""What each session has cost, read from Claude Code's transcripts when it is asked for, with no model.

A transcript notes the tokens of every request. Each request is counted once, though it is written once for every part of its
answer and copied when a session is forked (it is the session's whose id it carries), and what a session's helpers spent is its
own. Sessions are told by their title in their project's folder, so one that cleared, and the runs of one scheduled task, are
one line. Only counts, times, models and titles are read out, never what
was said. The amounts are list prices in US dollars: a plan or a discount makes the bill another figure, not the order.

Settings `"cost": {"warn": 40, "prices": {...}}`: the dollars in a day past which `midway status` names the session (0 is off),
and prices for models not listed here, as `"<start of the model's id>": [input, output, cache read, 5-minute write, 1-hour write]`
for a million tokens.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from .home import settings

# US dollars for a million tokens: input, output, cache read, five-minute cache write, one-hour cache write (the longest start wins)
PRICES = {
    "claude-fable-5-2": (8, 40, 0.20, 10, 16), "claude-mythos-5-2": (8, 40, 0.20, 10, 16),
    "claude-opus-5-5": (4, 20, 0.20, 5, 8), "claude-sonnet-5-5": (2, 10, 0.10, 2.5, 4),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125, 0.20),
}
LONG = {"claude-haiku-5-5": (100_000, 5)}  # past this many tokens of prompt a request costs this many times as much
FAST = 2  # times the price in fast mode
WARN = 40


def price(model: str, usage: dict, prices: dict) -> float | None:
    """What one request cost; None where the model has no price."""
    known = max((p for p in prices if model.startswith(p)), key=len, default=None)
    if known is None:
        return None
    given, made, read = (int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens"))
    wrote = int(usage.get("cache_creation_input_tokens") or 0)
    hour = int((usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0)
    cost = sum(n * p for n, p in zip((given, made, read, max(0, wrote - hour), hour), prices[known])) / 1e6
    past, times = LONG.get(known, (0, 1))
    if past and given + read + wrote > past:
        cost *= times
    return cost * (FAST if usage.get("speed") == "fast" else 1)


def given() -> tuple[dict, float]:
    """The prices, an install's own added where each is five numbers, and the dollars past which a day is named (0 is off)."""
    cost = settings().get("cost")
    cost = cost if isinstance(cost, dict) else {}
    own = cost.get("prices") if isinstance(cost.get("prices"), dict) else {}
    number = lambda n: isinstance(n, (int, float)) and not isinstance(n, bool) and n >= 0  # noqa: E731
    prices = {**PRICES, **{k: tuple(v) for k, v in own.items() if isinstance(v, list) and len(v) == 5 and all(map(number, v))}}
    warn = cost.get("warn", WARN)
    return prices, float(warn) if number(warn) else WARN


def sessions(since: datetime, today: datetime | None = None) -> tuple[dict[str, dict], set[str], dict[str, dict]]:
    """Each session's cost and requests since then, the models with no price, and the same since `today`. A session is its
    title in its project's folder, so one that cleared and the runs of one scheduled task are one line, and a session of
    another project with the same title is another."""
    prices = given()[0]
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    titles: dict[Path, str] = {}
    made: dict[tuple[str, str], Path | None] = {}  # (folder, session id): that session's transcript, where there is one
    requests: dict[str, tuple] = {}  # message id: (session, model, counts, time)
    keep = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    for file in sorted(root.glob("*/**/*.jsonl"), key=lambda p: (len(p.parts), str(p))):
        parts = file.relative_to(root).parts
        main = root / parts[0] / (parts[1] if len(parts) == 2 else parts[1] + ".jsonl")  # a helper's file is in its session's folder
        try:
            if file.stat().st_mtime < since.timestamp():
                continue
            with file.open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    if '"usage"' not in line and '-title"' not in line:
                        continue
                    try:
                        entry = json.loads(line)
                        if str(entry.get("type")).endswith("-title"):
                            if entry["type"] == "custom-title" or main not in titles:
                                titles[main] = str(entry.get("customTitle") or entry.get("aiTitle") or "")
                        elif entry.get("type") == "assistant":
                            stamp, said = entry["timestamp"], entry["message"]
                            if datetime.fromisoformat(stamp.replace("Z", "+00:00")) < since:
                                continue
                            usage = said["usage"]
                            counts = {k: int(usage.get(k) or 0) for k in keep}
                            counts["hour"] = int((usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0)
                            counts["fast"] = usage.get("speed") == "fast"
                            sid = (parts[0], str(entry.get("sessionId") or ""))  # a copy keeps the id of the session that made it
                            if sid not in made:
                                made[sid] = root / sid[0] / f"{sid[1]}.jsonl" if sid[1] and (root / sid[0] / f"{sid[1]}.jsonl").exists() else None
                            before = requests.get(said["id"])
                            best = counts if not before or counts["output_tokens"] > before[2]["output_tokens"] else before[2]
                            requests[said["id"]] = (made[sid] or (before[0] if before else main), before[1] if before else str(said.get("model") or ""), best, stamp)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue  # a line still being written, or of a kind this does not know
        except OSError:
            continue
    out: dict[str, dict] = {}
    day: dict[str, dict] = {}
    unknown = set()
    for main, model, counts, stamp in requests.values():
        usage = {**{k: counts[k] for k in keep}, "cache_creation": {"ephemeral_1h_input_tokens": counts["hour"]}, "speed": "fast" if counts["fast"] else ""}
        cost = price(model, usage, prices)
        if cost is None:
            if model != "<synthetic>":  # Claude Code's own words, which cost nothing
                unknown.add(model)
            continue
        name = (main.parent.name, titles.get(main) or f"(no title) {main.stem[:8]}")
        for rows, counted in ((out, True), (day, today is not None and datetime.fromisoformat(stamp.replace("Z", "+00:00")) >= today)):
            if counted:
                row = rows.setdefault(name, {"cost": 0.0, "requests": 0})
                row["cost"] += cost
                row["requests"] += 1
    named = lambda rows: {f"{t}" if sum(n[1] == t for n in rows) == 1 else f"{t} ({p})": r for (p, t), r in rows.items()}  # noqa: E731
    return named(out), unknown, named(day)


def midnight(days: int = 1) -> datetime:
    """The start of today, or of the day that makes this many with it."""
    return (datetime.now() - timedelta(days=max(1, days) - 1)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone()


def warning(rows: dict[str, dict]) -> str:
    """One line naming each session past the amount today; "" where none is."""
    past = given()[1]
    over = sorted(((t, r["cost"]) for t, r in rows.items() if past and r["cost"] >= past), key=lambda r: -r[1])
    if not over:
        return ""
    names = "; ".join(f"{t[:60]} US${c:.2f}" for t, c in over[:5]) + (f"; and {len(over) - 5} more" if over[5:] else "")
    return f"Past US${past:g} today at list price: {names}. `midway status --cost`."


def today() -> str:
    """The warning for `midway status`, which it never stops."""
    try:
        return warning(sessions(midnight())[0])
    except Exception:  # noqa: BLE001
        return ""


def report(days: int = 1) -> str:
    rows, unknown, day = sessions(midnight(days), midnight())
    if not rows and not unknown:
        return "No request noted in that time."
    total = sum(r["cost"] for r in rows.values())
    out = [f"US$ at list price, {'today' if days <= 1 else f'the last {days} days'}: {total:.2f}", f"{'US$':>9}  {'requests':>8}  session"]
    ranked = sorted(rows.items(), key=lambda r: -r[1]["cost"])
    out += [f"{r['cost']:9.2f}  {r['requests']:8d}  {title[:80]}" for title, r in ranked[:15]]
    if ranked[15:]:
        out.append(f"{sum(r['cost'] for _, r in ranked[15:]):9.2f}  {sum(r['requests'] for _, r in ranked[15:]):8d}  {len(ranked) - 15} more")
    if unknown:
        out.append(f"Not counted, with no price known: {', '.join(sorted(unknown))} (settings `cost.prices`).")
    warned = warning(day)
    return "\n".join(out + ([warned] if warned else []))
