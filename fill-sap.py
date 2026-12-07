"""
Fill SAP working-hour start/end times from the ranges stored in time_ranges.json.
"""

import argparse
import json
from datetime import date, datetime, timedelta
from typing import Dict, List, Tuple

from playwright.sync_api import Page, sync_playwright

Range = Tuple[datetime, datetime]

# BASE = "application-ZHRCATS06TSHEET-manage-component---detail--tableWorkingHours-"
# end time would be __picker1-…
# the first row ends with 0-inner, the second with 1-inner, etc. (0-based index)
# START_TIME_SELECTOR = f'input[id^="__picker0-{BASE}"][id$="-inner"]'

TABS_TO_COPY_BUTTON = 6
TABS_TO_NEXT_DAY = 8


def load_ranges(path: str, start: date = None, end: date = None) -> Dict[date, List[Range]]:
    """Load query-aw.py output as {day: [(start, end), ...]}, optionally filtered by day."""
    with open(path) as f:
        data = json.load(f)

    ranges: Dict[date, List[Range]] = {}
    for day_str, entries in sorted(data["days"].items()):
        day = date.fromisoformat(day_str)
        if (start and day < start) or (end and day > end):
            continue
        ranges[day] = [
            (datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"]))
            for e in entries
        ]
    return ranges


class Keyboard:
    """Sends key presses and, after each one, waits for the network to settle.

    "Settled" means no request has been in flight for `settle_ms`; requests
    started during that grace period (e.g. debounced UI5 calls) restart the wait.
    """

    def __init__(self, page: Page, settle_ms: int, timeout_ms: int):
        self.page = page
        self.settle_ms = settle_ms
        self.timeout_ms = timeout_ms
        self.pending = set()
        # Playwright needs handlers it can set attributes on, so no bound builtins like set.add
        page.on("request", self._on_request)
        page.on("requestfinished", self._on_request_done)
        page.on("requestfailed", self._on_request_done)

    def _on_request(self, request) -> None:
        self.pending.add(request)

    def _on_request_done(self, request) -> None:
        self.pending.discard(request)

    def wait_until_settled(self) -> None:
        waited = 0
        while waited < self.timeout_ms:
            # wait_for_timeout also lets Playwright dispatch the request events
            while self.pending and waited < self.timeout_ms:
                self.page.wait_for_timeout(50)
                waited += 50
            self.page.wait_for_timeout(self.settle_ms)
            waited += self.settle_ms
            if not self.pending:
                return
        urls = ", ".join(r.url for r in list(self.pending)[:3])
        print(f"WARNING: network not settled after {self.timeout_ms} ms, continuing (pending: {urls})")
        self.pending.clear()

    def press(self, key: str, times: int = 1) -> None:
        for _ in range(times):
            self.page.keyboard.press(key)
            self.wait_until_settled()

    def enter_value(self, value: str) -> None:
        """Replace the content of the focused input with `value`, one keystroke at a time."""
        self.press("ControlOrMeta+a")
        for char in value:
            self.page.keyboard.type(char)
            self.wait_until_settled()

class bcolors:
    BOLD = '\033[1m'
    OKGREEN = '\033[92m'
    ENDC = '\033[0m'

def _round_5_minute(dt: datetime) -> datetime:
    return dt.replace(minute=dt.minute // 5 * 5, second=0)

def _minutes(td: timedelta) -> int:
    return int(td.total_seconds() // 60)

def fill(kb: Keyboard, ranges: Dict[date, List[Range]]) -> None:
    days = list(ranges.items())
    for d, (day, day_ranges) in enumerate(days):
        print("")
        for i, (start, end) in enumerate(day_ranges):
            start = _round_5_minute(start)
            end = _round_5_minute(end)
            kb.enter_value(start.strftime("%H:%M"))
            kb.press("Tab")
            kb.enter_value(end.strftime("%H:%M"))
            print(f"Filled {day:%d.%m.%Y} row {i + 1}: {start:%H:%M} - {end:%H:%M}")

            if i < len(day_ranges) - 1:
                kb.press("Tab", TABS_TO_COPY_BUTTON)
                kb.press("Enter")  # copies the row
                kb.press("Tab", 2) # focus next row's start time

        if d < len(days) - 1:
            kb.press("Tab", TABS_TO_NEXT_DAY)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ranges_file", nargs="?", default="time_ranges.json", help="output of query-aw.py (default: time_ranges.json)")
    parser.add_argument("--from", dest="start", type=date.fromisoformat, help="start date (inclusive, default: none), e.g. 2024-12-01")
    parser.add_argument("--to", dest="end", type=date.fromisoformat, help="end date (inclusive, default: none), e.g. 2024-12-18")
    parser.add_argument(
        "--settle", type=int, default=200,
        help="after each keystroke, ms without network requests before the next one (default: 200)",
    )
    parser.add_argument(
        "--network-timeout", type=int, default=15000,
        help="max ms to wait for the network to settle after a keystroke (default: 15000)",
    )
    args = parser.parse_args()

    ranges = load_ranges(args.ranges_file, args.start, args.end)

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://localhost:9222")
        page = browser.contexts[0].pages[-1]
        print(f"Connected to: {page.url}")

        print("\nProposed entries:\n")
        floored_diff_total = timedelta()
        for day, day_ranges in ranges.items():
            print(f"{day:%a %d.%m.%Y}")
            floored_diff_day = timedelta()
            for start, end in day_ranges:
                start_floor = _round_5_minute(start)
                end_floor = _round_5_minute(end)
                floored_diff = _minutes(end_floor - start_floor) - _minutes(end - start)
                print(f"    {bcolors.BOLD}{start_floor:%H:%M} - {end_floor:%H:%M}{bcolors.ENDC} ({start:%H:%M} - {end:%H:%M}); {floored_diff:+} min")
                floored_diff_total += timedelta(minutes=floored_diff)
                floored_diff_day += timedelta(minutes=floored_diff)
            print(f"    Floor diff day: {_minutes(floored_diff_day):+} min")

        print(f"\nFloor diff total: {_minutes(floored_diff_total):+} min")
        print(f"\nMake sure to: 1. {bcolors.BOLD}focus the start time{bcolors.ENDC} of the first day, 2. each day has exactly {bcolors.BOLD}one row{bcolors.ENDC}.")
        if input("\nProceed with filling? [y/N] ").lower() != "y":
            print("Cancelled.")
            return

        fill(Keyboard(page, args.settle, args.network_timeout), ranges)

        print(f"\n{bcolors.OKGREEN}All entries filled.{bcolors.ENDC}")
        print("Review the entries in SAP before saving.")
        input("\nPress Enter to disconnect...")
        browser.close()


if __name__ == "__main__":
    main()
