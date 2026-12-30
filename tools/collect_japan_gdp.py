"""Collect Japan's real, seasonally adjusted quarterly GDP growth from ESRI."""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

TOP = "https://www.esri.cao.go.jp/en/sna/sokuhou/sokuhou_top.html"
HOST = "https://www.esri.cao.go.jp"


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.href = ""
        self.text = ""

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href", "")
            self.text = ""

    def handle_data(self, data):
        if self.href:
            self.text += data

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((self.href, self.text.strip()))
            self.href = ""


def get(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"}),
                 timeout=60) as response:
        return response.read()


def links(content: bytes) -> list[tuple[str, str]]:
    parser = Links()
    parser.feed(content.decode("utf-8"))
    return parser.links


def find_release(content: bytes) -> str:
    for href, label in links(content):
        if label == "Time series table" and re.fullmatch(
                r"/en/sna/data/sokuhou/files/\d{4}/qe\d+_\d+/gdemenuea\.html", href):
            return urljoin(HOST, href)
    raise ValueError("ESRI quarterly table not found")


def find_csv(content: bytes) -> str:
    for href, label in links(content):
        parsed = urlsplit(urljoin(HOST, href))
        if (label.startswith("Real, Seasonally Adjusted Series (Quarter-to-Quarter)")
                and parsed.hostname == "www.esri.cao.go.jp"
                and re.fullmatch(r"/jp/sna/data/data_list/sokuhou/files/\d{4}/"
                                 r"qe\d+_\d+/tables/ritu-jk\d+\.csv",
                                 parsed.path)):
            return parsed.geturl()
    raise ValueError("ESRI real quarterly growth CSV not found")


def parse_growth(content: bytes) -> list[dict]:
    rows = list(csv.reader(io.StringIO(content.decode("cp932"))))
    if not any(row[:2] == ["", "GDP(Expenditure Approach)"] for row in rows):
        raise ValueError("Unexpected ESRI GDP series")
    points = []
    year = None
    quarters = {(1, 3): 1, (4, 6): 2, (7, 9): 3, (10, 12): 4}
    for row in rows:
        if len(row) < 2:
            continue
        label = row[0].strip()
        match = re.fullmatch(r"(?:(\d{4})/\s*)?(\d{1,2})-\s*(\d{1,2})\.", label)
        if not match:
            continue
        if match[1]:
            year = int(match[1])
        quarter = quarters.get((int(match[2]), int(match[3])))
        if year is None or quarter is None:
            continue
        try:
            value = float(row[1].strip())
        except ValueError:
            continue
        points.append({"period": f"{year}-Q{quarter}", "value": value})
    if len(points) < 2 or len({p["period"] for p in points}) != len(points):
        raise ValueError("Insufficient or duplicate ESRI observations")
    return sorted(points, key=lambda p: p["period"])[-4:]


def collect() -> dict:
    release = find_release(get(TOP))
    csv_url = find_csv(get(release))
    return {"area": "JP", "collected_at": datetime.now(UTC).isoformat(),
            "source": release, "csv_url": csv_url,
            "attribution": "Source: Cabinet Office, Government of Japan, ESRI. Derived display.",
            "points": parse_growth(get(csv_url))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print("Japan quarterly GDP collected")


if __name__ == "__main__":
    main()
