"""Read the Japan Statistics Bureau's seasonally adjusted unemployment series."""
from __future__ import annotations

import argparse
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from pathlib import Path

SOURCE = ("https://www.e-stat.go.jp/en/stat-search/files?cycle=0&layout=datalist&page=1"
          "&stat_infid=000031831358&tclass1=000001226851&tclass2=000001226852"
          "&tclass3val=0&toukei=00200531&toukei_kind=6&tstat=000001226583")
FILE = "https://www.e-stat.go.jp/en/stat-search/file-download?statInfId=000031831358&fileKind=0"
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def parse_unemployment(content: bytes) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        strings = ["".join(item.itertext()) for item in
                   ET.fromstring(book.read("xl/sharedStrings.xml")).findall("s:si", NS)]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows = sheet.findall(".//s:sheetData/s:row", NS)
    year = None
    points = []
    rate_header = False
    for row in rows:
        cells = {}
        for cell in row.findall("s:c", NS):
            ref = cell.get("r", "")
            column = re.sub(r"\d+$", "", ref)
            if column not in {"A", "B", "T"}:
                continue
            value = cell.findtext("s:v", "", NS)
            if cell.get("t") == "s" and value:
                value = strings[int(value)]
            cells[column] = value.strip()
        if "Unemployment rate" in cells.get("T", ""):
            rate_header = True
        a, b, rate = (cells.get(k, "") for k in ("A", "B", "T"))
        month = re.match(r"^(\d{1,2})月", b)
        if not month:
            continue
        m = int(month[1])
        if re.fullmatch(r"\d{4}", a):
            year = int(a)
        elif m == 1 and year and a:
            year += 1
        if not year or not 1 <= m <= 12 or not rate:
            continue
        try:
            value = float(rate)
        except ValueError:
            continue
        if 0 <= value <= 100:
            points.append({"period": f"{year}-{m:02d}", "value": round(value, 2)})
    if not rate_header or len(points) < 2:
        raise ValueError("Unexpected Japan unemployment workbook")
    if len({p["period"] for p in points}) != len(points):
        raise ValueError("Duplicate unemployment periods")
    return sorted(points, key=lambda p: p["period"])[-4:]


def collect() -> dict:
    import requests

    response = requests.get(FILE, timeout=60, headers={"User-Agent": "PLBT-Macro/1.0"})
    response.raise_for_status()
    return {"area": "JP", "collected_at": datetime.now(UTC).isoformat(),
            "source": SOURCE, "attribution": "Source: Statistics Bureau of Japan, "
            "Labour Force Survey, seasonally adjusted unemployment rate.",
            "points": parse_unemployment(response.content)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("Japan unemployment collected")


if __name__ == "__main__":
    main()

