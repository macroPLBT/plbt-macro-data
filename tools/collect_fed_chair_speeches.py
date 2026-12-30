"""Append the Fed Chair's publicly listed speeches while preserving annotations."""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

BASE = "https://www.federalreserve.gov"


class SpeechIndex(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.item: dict | None = None
        self.active: str | None = None
        self.buffer: list[str] = []
        self.rows: list[dict] = []

    def _finish(self) -> None:
        if self.item and self.item.get("date_raw") and self.item.get("source"):
            self.rows.append(self.item)
        self.item = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        classes = attributes.get("class", "").split()
        if tag == "time":
            self._finish()
            self.item = {"date_raw": "", "title": "", "speaker": ""}
            self.active = "date"
            self.buffer = []
        elif tag == "a" and self.item:
            href = attributes.get("href", "")
            if "/newsevents/speech/" in href or "/newsevents/testimony/" in href:
                self.item["source"] = urljoin(BASE, href)
                self.active = "title"
                self.buffer = []
        elif tag == "p" and self.item and "news__speaker" in classes:
            self.active = "speaker"
            self.buffer = []

    def handle_data(self, data: str) -> None:
        if self.active:
            self.buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if (tag == "time" and self.active == "date" or tag == "a" and self.active == "title"
                or tag == "p" and self.active == "speaker"):
            value = " ".join(" ".join(self.buffer).split())
            if self.item:
                key = {"date": "date_raw", "title": "title", "speaker": "speaker"}[self.active]
                self.item[key] = value
            self.active = None
            self.buffer = []

    def finish(self) -> list[dict]:
        self._finish()
        return self.rows


def parse_speeches(html: str, chair_name: str, year: int) -> list[dict]:
    parser = SpeechIndex()
    parser.feed(html)
    result = []
    expected = chair_name.casefold()
    for row in parser.finish():
        speaker = row.get("speaker", "").casefold()
        if expected not in speaker or "chair" not in speaker:
            continue
        try:
            day = datetime.strptime(row["date_raw"], "%m/%d/%Y").date()
        except ValueError:
            continue
        if day.year != year:
            continue
        result.append({"date": day.isoformat(), "title": row["title"], "terms": [],
                       "source": row["source"]})
    return result


def merge_history(data: dict, speeches: list[dict], today: str) -> dict:
    known = {item["source"]: item for item in data.get("speeches", [])}
    for speech in speeches:
        old = known.get(speech["source"], {})
        known[speech["source"]] = {**speech, **old, "date": speech["date"],
                                   "title": speech["title"]}
    ordered = sorted(known.values(), key=lambda item: (item["date"], item["source"]))
    return {**data, "verified_on": today, "scope":
            "Officially listed Chair speeches; terms on selected entries are manually annotated.",
            "speeches": ordered}


def fetch(url: str) -> str:
    request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", "replace")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = json.loads(args.output.read_text(encoding="utf-8"))
    year = datetime.now(UTC).year
    index = f"{BASE}/newsevents/speech/{year}-speeches.htm"
    speeches = parse_speeches(fetch(index), data["chair_name"], year)
    if not speeches:
        raise ValueError("No current-year chair speeches found on the official index")
    result = merge_history(data, speeches, datetime.now(UTC).date().isoformat())
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"Official Chair speech entries: {len(result['speeches'])}")


if __name__ == "__main__":
    main()
