"""Save the public (no-login) DataGolf pages that embed data: pre-tournament predictions and
skill ratings for the current week.

DataGolf only shows the *current* week without a paid API key, so history has to be built by
running this every week (before round 1 and after the field is final). Run it on the always-on
machine. Output goes to data/raw/datagolf/, which is git-ignored: DataGolf's terms allow personal,
non-commercial use only and forbid redistribution, and this repository is public.

usage: python -m scripts.snapshot_datagolf
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import requests

from pgasim.http import RAW, write_cache

PAGES = {
    "predictions": ("https://datagolf.com/predictions/pga-tour", "probs"),
    "skill_ratings": ("https://datagolf.com/skill-ratings", "reload_data"),
}


def extract(html: str, var: str):
    m = re.search(r"var %s = JSON\.parse\('(.*?)'\);" % re.escape(var), html, re.S)
    if not m:
        return None
    s = m.group(1).encode().decode("unicode_escape")
    return json.loads(s)


def main() -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    for name, (url, var) in PAGES.items():
        html = requests.get(url, timeout=30, headers={"User-Agent": "pgasim-research/0.1"}).text
        data = extract(html, var)
        if data is None:
            print(f"{name}: variable {var!r} not found (page layout changed?)")
            continue
        write_cache(RAW / "datagolf" / name / f"{stamp}.json.gz", data)
        n = len(data) if isinstance(data, list) else len(data.get("data", data))
        print(f"{name}: saved {n} rows")


if __name__ == "__main__":
    main()
