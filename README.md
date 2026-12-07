![](aw-sap-sync-clipped-1.5.mp4)

<video width="320" height="240" controls>
  <source src="aw-sap-sync-clipped-1.5.mp4" type="video/mp4">
</video>

# Requirements

- A `./time_ranges.json` file. `query-aw.py` connects to the ActivityWatch server to extract working hours and write this file. You can also provide such a JSON file without using `query-aw.py`. See `time_ranges.example.json`.
- Chrome browser

# Procedure

1. `python query-aw.py <regex> [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--hostname]` (writes `time_ranges.json`)
   (regex can be `.*` to match all entries, hostname is visible in the AW UI (e.g. in the footer))
2. `open -na "Google Chrome" --args --remote-debugging-port=9222 --user-data-dir=/tmp/chrome-sap`
3. Login to SAP Fiore
4. Manually make sure in SAP every day in the range has exactly one row.
5. Manually focus the first column (start time) of the first day.
6. `python fill-sap.py [time_ranges.json] [--from YYYY-MM-DD] [--to YYYY-MM-DD]`
   (confirm the prompt showing the ranges to be entered)
7. When `fill-sap.py` finished, review & save the changes in SAP


# Run with python

Install `uv` for python first. Then:

```bash
uv run query-aw.py … # --help for docs
uv run fill-sap.py … # --help for docs
```

For example:

```bash
uv run query-aw.py --from 2026-12-02 --to 2026-12-04 --hostname MBP-work.local '.*'
uv run fill-sap.py
```

# Run as native executable

Pre-built executables for MacOS are available in `dist/query-aw` and `dist/fill-sap`.