"""Collect ECB official deposit, refinancing and marginal lending rates."""
from __future__ import annotations

import argparse
import csv
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://data-api.ecb.europa.eu/service/data/FM/"
SOURCE = "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/key_ecb_interest_rates/html/index.en.html"
SERIES = {"deposit": "DFR", "refinancing": "MRR_RT", "marginal": "MLFR"}


def parse_rates(body: str, key: str) -> dict:
    rows = list(csv.DictReader(io.StringIO(body)))
    points = []
    for row in rows:
        if row.get("KEY") != key or not row.get("OBS_VALUE"):
            continue
        day = datetime.strptime(row["TIME_PERIOD"], "%Y-%m-%d").date().isoformat()
        points.append((day, float(row["OBS_VALUE"])))
    points.sort()
    if not points or len({day for day, _ in points}) != len(points):
        raise ValueError("Missing or duplicate ECB observations")
    changes = []
    for day, value in points:
        if not changes or changes[-1]["value"] != value:
            changes.append({"date": day, "value": value})
    return {"series": key, "observed_on": points[-1][0], "value": points[-1][1],
            "last_change": changes[-1]["date"] if len(changes) > 1 else None,
            "changes": changes[-12:]}


def collect() -> dict:
    start = (datetime.now(UTC).date() - timedelta(days=730)).isoformat()
    rates = {}
    for name, code in SERIES.items():
        key = f"FM.D.U2.EUR.4F.KR.{code}.LEV"
        query = urlencode({"format": "csvdata", "startPeriod": start})
        url = BASE + key.removeprefix("FM.") + "?" + query
        request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
        with urlopen(request, timeout=60) as response:
            rates[name] = parse_rates(response.read().decode("utf-8-sig"), key)
    return {"source": SOURCE, "rates": rates}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("ECB rates collected")


if __name__ == "__main__":
    main()
