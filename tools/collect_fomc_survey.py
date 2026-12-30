"""Collect the latest publicly released NY Fed survey rate-path percentiles."""
from __future__ import annotations

import argparse
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

PAGE = "https://www.newyorkfed.org/markets/market-intelligence/survey-of-market-expectations"
BASE = "https://www.newyorkfed.org"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def latest_data_url(page: str) -> str:
    pattern = r"(/medialibrary/media/markets/survey/(\d{4})/([a-z]{3})-\2-data\.xlsx)"
    matches = [(int(year), MONTHS.index(month.lower()), path)
               for path, year, month in re.findall(pattern, page, re.I)
               if month.lower() in MONTHS]
    if not matches:
        raise ValueError("No released survey workbook found")
    return BASE + max(matches)[2]


def parse_rate_path(body: bytes, url: str) -> dict:
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            strings = ["".join(t.text or "" for t in s.findall(".//m:t", NS)) for s in root]
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    horizons: dict[str, dict] = {}
    release = due = None
    for row in sheet.findall(".//m:row", NS):
        cells = {}
        for cell in row.findall("m:c", NS):
            value = cell.findtext("m:v", default="", namespaces=NS)
            if cell.attrib.get("t") == "s" and value:
                value = strings[int(value)]
            cells[re.sub(r"\d+$", "", cell.attrib.get("r", ""))] = value
        if cells.get("C") != "Combined" or cells.get("D") != "3a":
            continue
        if cells.get("K") != "fftr_pathofmodes":
            continue
        day, tag = cells.get("P"), cells.get("T")
        if not day or tag not in ("pctl25", "pctl50", "pctl75", "count"):
            continue
        datetime.fromisoformat(day)
        release, due = cells.get("A"), cells.get("B")
        value = float(cells["U"])
        horizons.setdefault(day, {})[tag] = round(value if tag == "count" else value * 100, 4)
    points = [{"date": day, **values} for day, values in sorted(horizons.items())
              if all(k in values for k in ("pctl25", "pctl50", "pctl75", "count"))]
    if not points or not release or not due:
        raise ValueError("Survey workbook lacks combined rate-path percentiles")
    return {"survey_date": release, "due_date": due, "source_url": url,
            "points": points, "collected_at": datetime.now(UTC).isoformat()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    def fetch(url: str) -> bytes:
        request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
        with urlopen(request, timeout=60) as response:
            return response.read()

    url = latest_data_url(fetch(PAGE).decode("utf-8"))
    result = parse_rate_path(fetch(url), url)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"Survey {result['survey_date']}: {len(result['points'])} horizons")


if __name__ == "__main__":
    main()
