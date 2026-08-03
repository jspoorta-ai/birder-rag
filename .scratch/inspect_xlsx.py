"""
One-off schema inspection helper, not part of the shipped pipeline.

Used to check actual sheet names / column headers / sample rows of a source
xlsx before writing a dlt resource loader against it, instead of guessing
column names from memory. Works against a local file or a URL.

Run:
    uv run --with pandas --with openpyxl --with requests python .scratch/inspect_xlsx.py <path-or-url> [sheet]
    uv run --with pandas --with openpyxl --with requests python .scratch/inspect_xlsx.py .inspect/ioc_multiling.xlsx List
    uv run --with pandas --with openpyxl --with requests python .scratch/inspect_xlsx.py data/raw/birdbase.xlsx Data

Notes learned so far (2026-07-26):
- worldbirdnames.org rejects requests without a descriptive User-Agent
  (plain urllib/pandas default gets HTTP 465) — fetch with `requests` and a
  UA header into a BytesIO buffer rather than handing pandas the URL directly.
- figshare (springernature.figshare.com and figshare.com/ndownloader — used
  by both BIRDBASE and AVONET) is behind an AWS WAF bot challenge and returns
  202/403 to any non-browser client regardless of headers. Those two files
  must be downloaded manually in a browser; this script only helps once
  they're already sitting on disk.
- Console output on Windows can crash on non-ASCII species/language names
  (cp1252 codec) — stdout is reconfigured to utf-8 with replacement below.
"""

from __future__ import annotations

import io
import os
import sys

import pandas as pd
import requests

# Read from CONTACT_EMAIL (see .env.example) rather than hardcoded, so the
# maintainer's email isn't committed to source. Not loaded via dotenv here -
# this is a one-off tool typically run standalone; export it manually if needed.
USER_AGENT = f"birder-rag-inspect/1.0 ({os.environ.get('CONTACT_EMAIL', 'no-email-provided')})"


def load_excel(path_or_url: str) -> pd.ExcelFile:
    if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
        resp = requests.get(path_or_url, headers={"User-Agent": USER_AGENT}, timeout=30)
        resp.raise_for_status()
        return pd.ExcelFile(io.BytesIO(resp.content))
    return pd.ExcelFile(path_or_url)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    source = sys.argv[1]
    requested_sheet = sys.argv[2] if len(sys.argv) > 2 else None

    xl = load_excel(source)
    print(f"source: {source}")
    print(f"sheets: {xl.sheet_names}")

    sheets = [requested_sheet] if requested_sheet else xl.sheet_names
    for sheet in sheets:
        print(f"\n--- sheet {sheet!r} ---")
        df = pd.read_excel(xl, sheet_name=sheet, nrows=8)
        print("columns:", list(df.columns))
        print(df.head(5).to_string())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
