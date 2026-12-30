"""Collect UK and Japan policy rates from the BIS bulk statistics file."""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

URL = "https://data.bis.org/static/bulk/WS_CBPOL_csv_col.zip"
SOURCE = "https://data.bis.org/topics/CBPOL"


def parse_rates(body: bytes) -> dict:
    result = {}
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        with archive.open("WS_CBPOL_csv_col.csv") as raw:
            rows = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
            for row in rows:
                area = row.get("REF_AREA")
                if row.get("FREQ") != "D" or area not in ("GB", "JP"):
                    continue
                points = []
                for day, value in row.items():
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and value:
                        datetime.strptime(day, "%Y-%m-%d")
                        points.append((day, float(value)))
                points.sort()
                if not points:
                    continue
                changes = []
                for day, value in points:
                    if not changes or changes[-1]["value"] != value:
                        changes.append({"date": day, "value": value})
                result[area] = {"observed_on": points[-1][0], "value": points[-1][1],
                                "last_change": changes[-1]["date"] if len(changes) > 1 else None,
                                "national_source": row["SOURCE_REF"]}
    if set(result) != {"GB", "JP"}:
        raise ValueError("Missing BIS country series")
    return {"source": SOURCE, "rates": result,
            "translation_note": "Перевод названий не является официальным переводом БМР."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    request = Request(URL, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        result = parse_rates(response.read())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("BIS policy rates collected")


if __name__ == "__main__":
    main()
