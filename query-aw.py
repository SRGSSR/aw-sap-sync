"""
Query ActivityWatch for events (regex-matched) and turn them into datetime ranges, grouped by day.

Gaps between events that are shorter than `max_break` (e.g. short
breaks or switching to an uncategorized app) are merged and rounded to whole minutes.
The ranges are then grouped by day, split at midnight, 
and filtered to only include ranges longer than `min_range`.

The result is printed for review and written to a JSON file:

    {
      "days": {
        "2026-12-01": [
          {"start": "2026-12-01T07:14:00+01:00", "end": "2026-12-01T09:02:00+01:00"},
          ...
        ]
      }
    }

Usage:
    python query-aw.py <regex> [--from YYYY-MM-DD] [--to YYYY-MM-DD]
                                [--hostname HOST] [--max-break SECONDS]
                                [--min-range SECONDS] [--output FILE]
"""

import argparse
import json
import logging
import socket
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Tuple

from aw_core import Event
from aw_transform import flood
from tabulate import tabulate

# Workdays start at 04:00 local time (same as query.py), so late-night work
# is still queried together with the preceding day.
DAY_OFFSET = timedelta(hours=4)
# Flooded events whose gap is at most this are considered contiguous.
CONTIGUOUS_EPSILON = timedelta(seconds=1)

Range = Tuple[datetime, datetime]


def workday_periods(start: date, end: date) -> List[Tuple[datetime, datetime]]:
    """One (start, stop) period per day from `start` to `end` (inclusive)."""
    days = (end - start).days + 1
    boundaries = [
        (datetime.combine(start + timedelta(days=i), time()) + DAY_OFFSET).astimezone()
        for i in range(days + 1)
    ]
    return list(zip(boundaries, boundaries[1:]))


def query_events(regex: str, timeperiods, hostname: str) -> List[dict]:
    """Return the raw AW query result (one {"events", "duration"} per period)."""
    import aw_client
    from aw_client import queries

    categories = [
        (["Work"], {"type": "regex", "regex": regex, "ignore_case": True}),
    ]
    aw = aw_client.ActivityWatchClient(client_name="working_hours")
    canonical = queries.canonicalEvents(
        queries.DesktopQueryParams(
            bid_window=f"aw-watcher-window_{hostname}",
            bid_afk=f"aw-watcher-afk_{hostname}",
            classes=categories,
            filter_classes=[["Work"]],
        )
    )
    query = f"""
    {canonical}
    duration = sum_durations(events);
    RETURN = {{"events": events, "duration": duration}};
    """
    return aw.query(query, timeperiods)


def events_to_ranges(events: List[dict], max_break: float) -> List[Range]:
    """Flood the events and merge them into contiguous (start, end) ranges."""
    flooded = flood([Event(**e) for e in events], max_break)
    ranges: List[Range] = []
    for e in flooded:
        start, end = e.timestamp, e.timestamp + e.duration
        if ranges and start - ranges[-1][1] <= CONTIGUOUS_EPSILON:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], end))
        else:
            ranges.append((start, end))
    return ranges


def _round_minute(dt: datetime) -> datetime:
    dt = dt.astimezone()  # local time, SAP is filled in local time
    floored = dt.replace(second=0, microsecond=0)
    return floored + timedelta(minutes=1) if dt - floored >= timedelta(seconds=30) else floored


def _split_at_midnight(r: Range) -> List[Range]:
    start, end = r
    parts = []
    while start.date() != end.date():
        midnight = datetime.combine(start.date() + timedelta(days=1), time(), start.tzinfo)
        parts.append((start, midnight))
        start = midnight
    parts.append((start, end))
    return parts


def group_by_day(ranges: List[Range], min_range: timedelta) -> Dict[date, List[Range]]:
    """Round to minutes, merge touching ranges, split at midnight, group by day."""
    rounded = sorted((_round_minute(s), _round_minute(e)) for s, e in ranges)

    merged: List[Range] = []
    for s, e in rounded:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    days: Dict[date, List[Range]] = defaultdict(list)
    for r in merged:
        for s, e in _split_at_midnight(r):
            if e - s >= min_range and e > s:
                days[s.date()].append((s, e))
    return dict(sorted(days.items()))


def _hm(td: timedelta) -> str:
    minutes = int(td.total_seconds() // 60)
    return f"{minutes // 60}:{minutes % 60:02d}"


def print_days(days: Dict[date, List[Range]]) -> None:
    rows = []
    total = timedelta()
    for day, ranges in days.items():
        day_total = sum((e - s for s, e in ranges), timedelta())
        total += day_total
        for i, (s, e) in enumerate(ranges):
            rows.append(
                [
                    f"{day:%a %d.%m.%Y}" if i == 0 else "",
                    f"{s:%H:%M}",
                    f"{e:%H:%M}",
                    _hm(e - s),
                    _hm(day_total) if i == len(ranges) - 1 else "",
                ]
            )
    print(tabulate(rows, headers=["Day", "Start", "End", "Duration", "Day total"]))
    print(f"\nTotal: {_hm(total)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("regex", help="regex matching work events (app/title/url), e.g. '.*' to match anything")
    today = datetime.now().astimezone().date()
    parser.add_argument("--from", dest="start", type=date.fromisoformat, default=today - timedelta(days=4), help="start date (inclusive, default: 4 days ago), e.g. 2024-12-01")
    parser.add_argument("--to", dest="end", type=date.fromisoformat, default=today, help="end date (inclusive, default: today), e.g. 2024-12-18")
    parser.add_argument("--hostname", default=socket.gethostname(), help="hostname tracked in ActivityWatch to query")
    parser.add_argument("--max-break", type=float, default=15 * 60, help="seconds of gap to flood (default: 900)")
    parser.add_argument("--min-range", type=float, default=60, help="drop ranges shorter than this many seconds (default: 60)")
    parser.add_argument("--output", default="time_ranges.json", help="output file for the time ranges (default: time_ranges.json)")
    args = parser.parse_args()

    if args.start > args.end:
        parser.error("--from must not be after --to")
    
    timeperiods = workday_periods(args.start, args.end)
    print(f"Querying {args.hostname} from {args.start} to {args.end} (regex: {args.regex})...")
    res = query_events(args.regex, timeperiods, args.hostname)

    ranges = [r for period in res for r in events_to_ranges(period["events"], args.max_break)]
    days = group_by_day(ranges, timedelta(seconds=args.min_range))
    days = {d: rs for d, rs in days.items() if args.start <= d <= args.end}

    print(f"max_break={args.max_break:g}s, min_range={args.min_range:g}s\n")
    print_days(days)

    out = {
        "days": {
            d.isoformat(): [{"start": s.isoformat(), "end": e.isoformat()} for s, e in rs]
            for d, rs in days.items()
        },
    }
    with open(args.output, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nSaved to {args.output}")


if __name__ == "__main__":
    # ignore log warnings in aw_transform
    logging.getLogger("aw_transform").setLevel(logging.ERROR)
    main()
