"""Collect UK inflation, labour and GDP series from the ONS time-series feeds."""
from __future__ import annotations

import argparse
import calendar
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

BASE = "https://www.ons.gov.uk"
SERIES = {
    "inflation": ("D7G7", "/economy/inflationandpriceindices/timeseries/d7g7/mm23", "months"),
    "unemployment": ("MGSX", "/employmentandlabourmarket/peoplenotinwork/unemployment/"
                     "timeseries/mgsx/lms", "months"),
    "growth": ("IHYQ", "/economy/grossdomesticproductgdp/timeseries/ihyq/qna", "quarters"),
}


def parse_series(data: dict, code: str, frequency: str) -> list[dict]:
    if data.get("description", {}).get("cdid", "").upper() != code:
        raise ValueError("Unexpected ONS series")
    months = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
    points = []
    for row in data.get(frequency, []):
        try:
            year = int(row["year"])
            if frequency == "quarters":
                quarter = int(row["quarter"].removeprefix("Q"))
                if quarter not in range(1, 5):
                    continue
                period = f"{year}-Q{quarter}"
            else:
                month = months[row["month"].lower()]
                period = f"{year}-{month:02d}"
            value = float(row["value"])
        except (KeyError, ValueError, TypeError):
            continue
        points.append({"period": period, "label": row.get("label", period), "value": value})
    points.sort(key=lambda point: point["period"])
    if len(points) < 2 or len({p["period"] for p in points}) != len(points):
        raise ValueError("Insufficient or duplicate ONS observations")
    return points[-4:]


def collect() -> dict:
    series = {}
    for name, (code, path, frequency) in SERIES.items():
        request = Request(BASE + path + "/data",
                          headers={"User-Agent": "PLBT-Macro/1.0 public data"})
        with urlopen(request, timeout=60) as response:
            data = json.load(response)
        series[name] = {"code": code, "source": BASE + path,
                        "release_date": data["description"].get("releaseDate"),
                        "points": parse_series(data, code, frequency)}
    attribution = "Source: Office for National Statistics, licensed under OGL v3.0."
    return {"area": "GB", "collected_at": datetime.now(UTC).isoformat(), "series": series,
            "attribution": attribution}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("ONS UK series collected")


if __name__ == "__main__":
    main()
