"""Collect votes from the latest released FOMC minutes."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

from tools.collect_fomc_sep import BASE, CALENDAR, fetch


class Paragraphs(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.paragraphs: list[str] = []
        self.current: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "p":
            self.current = []

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "p" and self.current is not None:
            self.paragraphs.append(" ".join(" ".join(self.current).split()))
            self.current = None


def latest_minutes(page: str) -> str:
    dates = sorted(set(re.findall(r"/monetarypolicy/fomcminutes(\d{8})\.htm", page)))
    if not dates:
        raise ValueError("No released minutes found")
    return dates[-1]


def names(text: str) -> list[str]:
    if re.match(r"^None\b", text, re.I):
        return []
    text = text.split(", who ", 1)[0].strip().rstrip(". ").strip()
    if text.lower() == "none":
        return []
    return [part.strip() for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", text)
            if part.strip()]


def parse_votes(page: str, token: str) -> dict:
    parser = Paragraphs()
    parser.feed(page)
    votes = {}
    for paragraph in parser.paragraphs:
        match = re.match(r"Voting (for|against) this action\s*:\s*(.*)", paragraph)
        if match:
            votes[match[1]] = names(match[2])
    if not votes.get("for") or "against" not in votes:
        raise ValueError("Unrecognized voting section")
    meeting = datetime.strptime(token, "%Y%m%d").date().isoformat()
    source = BASE + "/monetarypolicy/fomcminutes" + token + ".htm"
    return {"meeting_date": meeting, "source": source,
            "vote_for": len(votes["for"]), "vote_against": len(votes["against"]),
            "dissenters": votes["against"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    token = latest_minutes(fetch(CALENDAR))
    result = parse_votes(fetch(BASE + "/monetarypolicy/fomcminutes" + token + ".htm"), token)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"Minutes {result['meeting_date']}: {result['vote_for']} for, "
          f"{result['vote_against']} against")


if __name__ == "__main__":
    main()
