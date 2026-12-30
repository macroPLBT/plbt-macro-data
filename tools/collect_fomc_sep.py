"""Collect median projections from the Fed's accessible SEP table."""
from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

BASE = "https://www.federalreserve.gov"
CALENDAR = BASE + "/monetarypolicy/fomccalendars.htm"
PATTERN = r"/monetarypolicy/fomcprojtabl(\d{8})\.htm"


class FirstTable(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.depth = 0
        self.finished = False
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if self.finished:
            return
        if tag == "table":
            self.depth += 1
        elif self.depth == 1 and tag == "tr":
            self.row = []
        elif self.depth == 1 and tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.depth == 1 and tag in ("td", "th") and self.cell is not None:
            if self.row is not None:
                self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif self.depth == 1 and tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.depth:
            self.depth -= 1
            if not self.depth:
                self.finished = True



class AllTables(HTMLParser):
    """Collect HTML tables without interpreting prose or chart captions."""
    def __init__(self) -> None:
        super().__init__()
        self.depth = 0
        self.tables: list[list[list[str]]] = []
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.rows = []
        elif self.depth == 1 and tag == "tr":
            self.row = []
        elif self.depth == 1 and tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.depth == 1 and tag in ("td", "th") and self.cell is not None:
            if self.row is not None:
                self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif self.depth == 1 and tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self.tables.append(self.rows)

def projection_dates(page: str, today: date) -> list[date]:
    dates = set()
    for token in re.findall(PATTERN, page):
        try:
            day = datetime.strptime(token, "%Y%m%d").date()
        except ValueError:
            continue
        if day <= today:
            dates.add(day)
    return sorted(dates)


def parse_rate_dot_distribution(page: str) -> dict[str, list[dict]]:
    parser = AllTables()
    parser.feed(page)
    for table in parser.tables:
        if len(table) < 3 or not table[0] or table[0][0].lower() != "percent range":
            continue
        years = table[0][1:]
        if len(years) < 4 or years[:4] != ["2026", "2027", "2028", "2029"]:
            continue
        rows = [row for row in table[2:] if row and re.fullmatch(
            r"\s*\d+\.\d{2}\s*[-–]\s*\d+\.\d{2}\s*", row[0]
        )]
        if not rows:
            continue
        result = {year: [] for year in years}
        for row in rows:
            match = re.fullmatch(r"\s*(\d+\.\d{2})\s*[-–]\s*(\d+\.\d{2})\s*", row[0])
            if not match:
                continue
            low, high = map(float, match.groups())
            for i, year in enumerate(years):
                previous_count = int(row[1 + i * 2] or 0)
                current_count = int(row[2 + i * 2] or 0)
                result[year].append({"low": low, "high": high,
                                     "previous_count": previous_count,
                                     "current_count": current_count})
        if all(sum(bin_row["current_count"] for bin_row in result[year]) > 0 for year in years[:4]):
            return result
    raise ValueError("Federal funds rate dot distribution table not found")


def parse_projections(page: str, current: date, previous: date) -> dict:
    parser = FirstTable()
    parser.feed(page)
    rows = parser.rows
    if len(rows) < 3 or rows[0][:2] != ["Variable", "Median 1"]:
        raise ValueError("Unrecognized SEP table")
    years = rows[1][:5]
    if len(years) != 5 or years[-1].lower() != "longer run":
        raise ValueError("Unrecognized SEP years")
    names = {"Change in real GDP": "gdp", "Unemployment rate": "unemployment",
             "PCE inflation": "pce", "Core PCE inflation 4": "core_pce",
             "Federal funds rate": "rate"}
    variables = {}
    distribution = {}
    def interval(raw: str) -> dict[str, float] | None:
        value = raw.strip().replace("−", "-")
        if not value:
            return None
        parts = re.split(r"\s*[–-]\s*", value)
        if len(parts) == 1:
            number = float(parts[0])
            return {"low": number, "high": number}
        if len(parts) == 2:
            low, high = map(float, parts)
            if low <= high:
                return {"low": low, "high": high}
        raise ValueError(f"Invalid SEP range: {raw!r}")

    for i, row in enumerate(rows[:-1]):
        if not row or row[0] not in names:
            continue
        prior = rows[i + 1]
        if not prior or not prior[0].endswith(" projection"):
            raise ValueError("Missing previous projection")
        if len(row) < 16 or len(prior) < 16:
            raise ValueError("SEP table is missing median, central tendency or range columns")
        key = names[row[0]]
        values = []
        distributions = []
        groups = ((1, 6), (6, 11), (11, 16))
        for column, year in enumerate(years[:4]):
            median_previous = float(prior[1 + column])
            median_current = float(row[1 + column])
            values.append({"year": int(year), "previous": median_previous, "current": median_current})
            central_previous = interval(prior[6 + column])
            central_current = interval(row[6 + column])
            range_previous = interval(prior[11 + column])
            range_current = interval(row[11 + column])
            distributions.append({
                "year": int(year),
                "median": {"previous": median_previous, "current": median_current},
                "central_tendency": {"previous": central_previous, "current": central_current},
                "range": {"previous": range_previous, "current": range_current},
            })
        variables[key] = values
        distribution[key] = distributions
    if not variables.get("rate"):
        raise ValueError("Missing federal funds rate projection")
    return {"previous_date": previous.isoformat(), "current_date": current.isoformat(),
            "source": BASE + "/monetarypolicy/fomcprojtabl" + current.strftime("%Y%m%d") + ".htm",
            "years": variables["rate"], "variables": variables, "distribution": distribution,
            "dot_distribution": parse_rate_dot_distribution(page)}


def fetch(url: str) -> str:
    request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    dates = projection_dates(fetch(CALENDAR), datetime.now(UTC).date())
    if len(dates) < 2:
        raise ValueError("Two released SEP dates are required")
    current, previous = dates[-1], dates[-2]
    url = BASE + "/monetarypolicy/fomcprojtabl" + current.strftime("%Y%m%d") + ".htm"
    result = parse_projections(fetch(url), current, previous)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"SEP {current}: {len(result['years'])} rate horizons")


if __name__ == "__main__":
    main()
