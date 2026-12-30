"""Collect euro-area macro observations from Eurostat JSON-stat."""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
SERIES = {
    "inflation": ("prc_hicp_minr", {"freq": "M", "unit": "RCH_A", "coicop18": "TOTAL",
                                   "geo": "EA21"}),
    "unemployment": ("une_rt_m", {"freq": "M", "unit": "PC_ACT", "sex": "T", "age": "TOTAL",
                                "geo": "EA21", "s_adj": "SA"}),
    "growth": ("namq_10_gdp", {"freq": "Q", "unit": "CLV_PCH_PRE", "s_adj": "SCA",
                             "na_item": "B1GQ", "geo": "EA21"}),
}


def parse_series(data: dict, filters: dict) -> list[dict]:
    ids, sizes = data["id"], data["size"]
    if len(ids) != len(sizes) or "time" not in ids:
        raise ValueError("Invalid Eurostat dimensions")
    for name, size in zip(ids, sizes, strict=True):
        if name != "time":
            index = data["dimension"][name]["category"]["index"]
            if size != 1 or (name in filters and filters[name] not in index):
                raise ValueError("Unexpected Eurostat series dimensions")
    times = data["dimension"]["time"]["category"]["index"]
    values, flags = data.get("value", {}), data.get("status", {})
    points = []
    for period, position in sorted(times.items(), key=lambda item: item[1]):
        value = values.get(str(position)) if isinstance(values, dict) else values[position]
        if value is not None:
            points.append({"period": period, "value": float(value),
                           "flag": flags.get(str(position)) if isinstance(flags, dict) else None})
    if len(points) < 2:
        raise ValueError("Insufficient Eurostat observations")
    return points[-4:]


def collect() -> dict:
    series = {}
    for name, (dataset, filters) in SERIES.items():
        query = urlencode({**filters, "lastTimePeriod": 4, "lang": "en"})
        request = Request(BASE + dataset + "?" + query,
                          headers={"User-Agent": "PLBT-Macro/1.0 public data"})
        with urlopen(request, timeout=60) as response:
            data = json.load(response)
        source = f"https://ec.europa.eu/eurostat/databrowser/view/{dataset}/default/table?lang=en"
        series[name] = {"dataset": dataset, "updated": data.get("updated"), "source": source,
                        "points": parse_series(data, filters)}
    return {"area": "EA21", "collected_at": datetime.now(UTC).isoformat(), "series": series}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("Eurostat euro-area series collected")


if __name__ == "__main__":
    main()
