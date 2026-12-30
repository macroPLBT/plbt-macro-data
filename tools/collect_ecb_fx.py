"""Collect daily ECB reference rates. Cross rates are explicitly derived."""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
SOURCE = "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"


def parse_reference(body: bytes, limit: int = 120) -> dict:
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        text = archive.read("eurofxref-hist.csv").decode("utf-8-sig")
    points = {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            day = date.fromisoformat(row["Date"]).isoformat()
            usd, gbp, jpy = (float(row[c]) for c in ("USD", "GBP", "JPY"))
            if not all(math.isfinite(v) and v > 0 for v in (usd, gbp, jpy)):
                continue
        except (KeyError, ValueError, TypeError):
            continue
        points[day] = {"date": day, "EURUSD": round(usd, 8),
                       "GBPUSD": round(usd / gbp, 8), "USDJPY": round(jpy / usd, 8)}
    if not points or limit < 1:
        raise ValueError("No complete ECB reference observations")
    return {"source": "European Central Bank", "source_url": SOURCE,
            "method": "EURUSD direct; GBPUSD=EURUSD/EURGBP; USDJPY=EURJPY/EURUSD",
            "observations": [points[d] for d in sorted(points)[-limit:]],
            "usage": "reference_only"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    request = Request(URL, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        data = parse_reference(response.read())
    data["collected_at"] = datetime.now(UTC).isoformat()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"ECB reference observations: {len(data['observations'])}")


if __name__ == "__main__":
    main()
