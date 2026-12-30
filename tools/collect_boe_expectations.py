"""Collect the latest public Bank of England Market Participants Survey."""
from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

ROOT_URL = "https://www.bankofengland.co.uk"
SITEMAP = ROOT_URL + "/sitemap/markets"
MONTHS = {name.lower(): number for number, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"), start=1)}
URL_RE = re.compile(
    r"(https://www\.bankofengland\.co\.uk/markets/market-intelligence/survey-results/"
    r"(\d{4})/market-participants-survey-results-([a-z]+)-(\d{4}))", re.I)


class Rows(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def latest_survey_url(sitemap: str) -> str:
    entries = []
    for url, year, month, url_year in URL_RE.findall(sitemap):
        month_num = MONTHS.get(month.lower())
        if month_num and year == url_year:
            entries.append((int(year), month_num, url))
    if not entries:
        raise ValueError("No BoE Market Participants Survey pages found")
    return max(entries)[2]


def parse_results(page: str, url: str) -> dict:
    parser = Rows()
    parser.feed(page)
    points = []
    for row in parser.rows:
        if len(row) < 5 or "MPC" not in row[0]:
            continue
        match = re.fullmatch(r"(\d{1,2}) ([A-Za-z]+) (\d{4}) MPC", row[0].strip())
        if not match or match.group(2).lower() not in MONTHS:
            continue
        meeting = date(int(match.group(3)), MONTHS[match.group(2).lower()], int(match.group(1)))
        try:
            p25, median, p75 = (float(value) for value in row[1:4])
            count = int(row[4])
        except ValueError:
            continue
        if p25 > median or median > p75 or count < 1:
            raise ValueError("Invalid BoE policy-rate survey row")
        points.append({"meeting_date": meeting.isoformat(), "p25": p25, "median": median,
                       "p75": p75, "responses": count})
    if not points:
        raise ValueError("BoE survey page contains no rate-path table")
    # Page URL gives the release month; publication date is the observation timestamp.
    match = URL_RE.search(url)
    assert match
    year, month = int(match.group(2)), MONTHS[match.group(3).lower()]
    published_match = re.search(r"Published on\s+(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", page)
    published_on = None
    if published_match and published_match.group(2).lower() in MONTHS:
        published_on = date(int(published_match.group(3)),
                            MONTHS[published_match.group(2).lower()],
                            int(published_match.group(1))).isoformat()
    if published_on is None:
        raise ValueError("BoE survey page has no publication date")
    return {"survey_month": f"{year:04d}-{month:02d}",
            "published_on": published_on, "source_url": url, "points": points,
            "collected_at": datetime.now(UTC).isoformat()}


def collect() -> dict:
    def fetch(url: str) -> str:
        request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
        with urlopen(request, timeout=60) as response:
            return response.read().decode("utf-8", "replace")

    url = latest_survey_url(fetch(SITEMAP))
    return parse_results(fetch(url), url)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"BoE survey {result['survey_month']}: {len(result['points'])} meetings")


if __name__ == "__main__":
    main()
