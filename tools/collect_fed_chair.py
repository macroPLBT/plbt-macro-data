"""Verify the current Fed chair against the official board directory."""
from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from tools.collect_fomc_sep import fetch

DIRECTORY = "https://www.federalreserve.gov/aboutthefed/bios/board/default.htm"


class ChairLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.href = None
        self.text: list[str] = []
        self.matches: list[dict] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.text = []

    def handle_data(self, data: str) -> None:
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.href:
            label = " ".join(" ".join(self.text).split())
            match = re.fullmatch(r"(.+),\s*(Chairman|Chairwoman|Chair)", label, re.I)
            url = urljoin(DIRECTORY, self.href)
            if match and url.startswith("https://www.federalreserve.gov/aboutthefed/bios/board/"):
                self.matches.append({"name": match[1], "source": url})
            self.href = None


def parse_chair(page: str) -> dict:
    parser = ChairLinks()
    parser.feed(page)
    matches = {item["source"]: item for item in parser.matches}
    if len(matches) != 1:
        raise ValueError("Could not identify one Fed chair")
    return next(iter(matches.values()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = {**parse_chair(fetch(DIRECTORY)), "directory": DIRECTORY,
              "verified_on": datetime.now(UTC).date().isoformat()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"Fed chair verified: {result['name']}")


if __name__ == "__main__":
    main()
