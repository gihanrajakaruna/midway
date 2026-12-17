"""What each session has cost, read from Claude Code's transcripts when it is asked for, with no model.

A transcript notes the tokens of every request. Each request is counted once, though it is written once for every part of its
answer and copied when a session is forked, and what a session's helpers spent is its own. Sessions are told by their title, so
one that cleared, and the runs of one scheduled task, are one line. Only counts, times, models and titles are read out, never what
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


def sessions(since: datetime) -> tuple[dict[str, dict], set[str]]:
    """Each title's cost and requests since then, and the models with no price."""
    given = settings().get("cost")
    prices = {**PRICES, **{k: v for k, v in ((given or {}).get("prices") or {}).items() if isinstance(v, list) and len(v) == 5}} if isinstance(given, dict) else PRICES
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    titles: dict[Path, str] = {}
    requests: dict[str, tuple[Path, str, dict]] = {}
    for file in sorted(root.glob("*/**/*.jsonl"), key=lambda p: len(p.parts)):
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
                        elif entry.get("type") == "assistant" and datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")) >= since:
                            said, usage = entry["message"], entry["message"]["usage"]
                            before = requests.get(said["id"])
                            if not before or int(usage.get("output_tokens") or 0) > int(before[2].get("output_tokens") or 0):
                                requests[said["id"]] = (before[0] if before else main, str(said.get("model") or ""), usage)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue  # a line still being written, or of a kind this does not know
        except OSError:
            continue
    out: dict[str, dict] = {}
    unknown = set()
    for main, model, usage in requests.values():
        cost = price(model, usage, prices)
        if cost is None:
            if model != "<synthetic>":  # Claude Code's own words, which cost nothing
                unknown.add(model)
            continue
        row = out.setdefault(titles.get(main) or f"(no title) {main.stem[:8]}", {"cost": 0.0, "requests": 0})
        row["cost"] += cost
        row["requests"] += 1
    return out, unknown


def midnight(days: int = 1) -> datetime:
    """The start of today, or of the day that makes this many with it."""
    return (datetime.now() - timedelta(days=max(1, days) - 1)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone()


def warning(rows: dict[str, dict]) -> str:
    """One line for the session that has cost the most today, once past the amount; "" under it."""
    given = settings().get("cost")
    past = given.get("warn", WARN) if isinstance(given, dict) else WARN
    title, row = max(rows.items(), key=lambda r: r[1]["cost"], default=("", {"cost": 0}))
    if not past or isinstance(past, bool) or row["cost"] < float(past):
        return ""
    more = sum(r["cost"] >= float(past) for r in rows.values()) - 1
    return (f"{title} has cost US${row['cost']:.2f} today at list price, past the {float(past):g} set to be told of"
            + (f", and {more} more" if more else "") + ": `midway status --cost`.")


def today() -> str:
    """The warning for `midway status`, which it never stops."""
    try:
        return warning(sessions(midnight())[0])
    except Exception:  # noqa: BLE001
        return ""


def report(days: int = 1) -> str:
    rows, unknown = sessions(midnight(days))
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
    warned = warning(rows if days <= 1 else sessions(midnight())[0])
    return "\n".join(out + ([warned] if warned else []))
