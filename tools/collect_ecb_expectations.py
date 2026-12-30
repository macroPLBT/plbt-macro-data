"""Collect the latest public ECB Survey of Monetary Analysts PDF."""
from __future__ import annotations

import argparse
import io
import json
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

from pypdf import PdfReader

INDEX = "https://www.ecb.europa.eu/stats/ecb_surveys/sma/html/index.en.html"
BASE = "https://www.ecb.europa.eu"
PDF_RE = re.compile(
    r"/stats/ecb_surveys/sma/shared/pdf/"
    r"(ecb\.smar(\d{2})(\d{2})(\d{2})_[^?]+\.pdf)"
)
ROW_RE = re.compile(
    r"(?m)^\s*((?:[A-Za-z]{3}-\d{4})|(?:\d{4}Q\d)|long run)\s+"
    r"(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+)\s*$", re.I)
MONTHS = {name.lower(): number for number, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"), start=1)}


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.href: str | None = None
        self.label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data: str) -> None:
        if self.href is not None:
            self.label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.href is not None:
            self.links.append((self.href, " ".join(" ".join(self.label).split())))
            self.href = None
            self.label = []


def latest_report(index: str) -> tuple[str, str]:
    links = Links()
    links.feed(index)
    results = []
    for href, label in links.links:
        match = PDF_RE.search(href)
        if not match or "Aggregate Results" not in label:
            continue
        year, month, day = (int(value) for value in match.groups()[1:])
        published = date(2000 + year, month, day)
        url = href if href.startswith("https://") else BASE + href
        results.append((published, url))
    if not results:
        raise ValueError("No ECB SMA aggregate report found")
    published, url = max(results)
    return url, published.isoformat()


def parse_report(pdf: bytes, url: str, published_on: str) -> dict:
    reader = PdfReader(io.BytesIO(pdf), strict=False)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    start = text.find("Expectations for the DFR")
    if start < 0:
        raise ValueError("ECB SMA PDF has no DFR table")
    end = text.find("Series key:", start)
    section = text[start:end if end >= 0 else start + 12000]
    points = []
    for match in ROW_RE.finditer(section):
        period, p25, median, p75, count = match.groups()
        points.append({"period": period, "p25": float(p25), "median": float(median),
                       "p75": float(p75), "responses": int(count)})
    if len(points) < 3 or points[0]["period"].lower() == "long run":
        raise ValueError("ECB SMA DFR table looks incomplete")
    return {"published_on": published_on, "source_url": url, "points": points,
            "collected_at": datetime.now(UTC).isoformat()}


def collect() -> dict:
    def fetch(url: str) -> bytes:
        request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
        with urlopen(request, timeout=60) as response:
            return response.read()

    index = fetch(INDEX).decode("utf-8", "replace")
    url, published_on = latest_report(index)
    return parse_report(fetch(url), url, published_on)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"ECB SMA published {result['published_on']}: {len(result['points'])} DFR horizons")


if __name__ == "__main__":
    main()
