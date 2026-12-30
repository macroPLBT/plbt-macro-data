"""Collect Japan's national all-items CPI and derive year-on-year changes."""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
from datetime import UTC, datetime
from pathlib import Path

from tools.collect_japan_gdp import get

SOURCE = "https://www.stat.go.jp/data/cpi/1.html"
CSV = "https://www.stat.go.jp/data/cpi/2025/csv/zmi2025aa.csv"


def parse_cpi(content: bytes) -> list[dict]:
    rows = list(csv.reader(io.StringIO(content.decode("cp932"))))
    if not any(row[:2] == ["Group/Item", "All items"] for row in rows):
        raise ValueError("Unexpected Japan CPI series")
    indices = {}
    for row in rows:
        if len(row) < 2 or len(row[0]) != 6 or not row[0].isdigit():
            continue
        period = row[0]
        if not 1 <= int(period[4:]) <= 12 or period in indices:
            raise ValueError("Invalid or duplicate CPI period")
        try:
            value = float(row[1])
        except ValueError:
            continue
        if math.isfinite(value) and value > 0:
            indices[period] = value
    points = []
    for period, value in sorted(indices.items()):
        prior = str(int(period[:4]) - 1) + period[4:]
        if prior in indices:
            points.append({"period": period[:4] + "-" + period[4:],
                           "value": round((value / indices[prior] - 1) * 100, 2)})
    if len(points) < 2:
        raise ValueError("Insufficient CPI observations for annual changes")
    return points[-4:]


def collect() -> dict:
    return {"area": "JP", "collected_at": datetime.now(UTC).isoformat(),
            "source": SOURCE, "csv_url": CSV,
            "attribution": "Source: Statistics Bureau of Japan, national all-items CPI. "
                           "Year-on-year changes derived from published indices.",
            "points": parse_cpi(get(CSV))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("Japan CPI collected")


if __name__ == "__main__":
    main()
