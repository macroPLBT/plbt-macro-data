"""Compare a small, explicit dictionary across the latest FOMC statements."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from tools.collect_fomc_minutes import Paragraphs
from tools.collect_fomc_sep import BASE, CALENDAR, fetch

PHRASES = {
    "raise": "raise the target range",
    "hold": "maintain the target range",
    "lower": "lower the target range",
    "inflation_elevated": "inflation remains elevated",
    "inflation_high": "inflation is elevated",
    "employment_risk": "downside risks to employment",
    "inflation_risk": "upside risks to inflation",
    "more_information": "accumulation of more information",
    "policy_action": "today's policy action",
}


def statement_dates(page: str, today: str) -> list[str]:
    dates = set(re.findall(r"/newsevents/pressreleases/monetary(\d{8})a\.htm", page))
    valid = []
    for token in sorted(dates):
        try:
            datetime.strptime(token, "%Y%m%d")
        except ValueError:
            continue
        if token <= today:
            valid.append(token)
    return valid


def parse_statement(page: str, token: str) -> dict:
    parser = Paragraphs()
    parser.feed(page)
    paragraphs = parser.paragraphs
    start = next((i for i, p in enumerate(paragraphs)
                  if "approved the following statement for release" in p), None)
    if start is None:
        raise ValueError("Missing statement approval")
    vote = re.search(r"(\d+)\s*[-–]\s*(\d+)\s*vote", paragraphs[start])
    if not vote:
        raise ValueError("Missing statement vote")
    body = []
    for paragraph in paragraphs[start + 1:]:
        if paragraph.startswith(("For media inquiries", "Implementation Note")):
            break
        body.append(paragraph)
        if len(body) == 4:
            break
    text = " ".join(body).lower().replace("’", "'")
    signals = [key for key, phrase in PHRASES.items() if phrase in text]
    if not any(key in signals for key in ("raise", "hold", "lower")):
        raise ValueError("Unrecognized policy decision")
    return {"date": datetime.strptime(token, "%Y%m%d").date().isoformat(),
            "source": BASE + "/newsevents/pressreleases/monetary" + token + "a.htm",
            "vote_for": int(vote[1]), "vote_against": int(vote[2]), "signals": signals}


def compare(previous: dict, current: dict) -> dict:
    return {"previous": previous, "current": current,
            "added": [s for s in current["signals"] if s not in previous["signals"]],
            "removed": [s for s in previous["signals"] if s not in current["signals"]]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    dates = statement_dates(fetch(CALENDAR), datetime.now().strftime("%Y%m%d"))
    if len(dates) < 2:
        raise ValueError("Two released statements are required")
    statements = [parse_statement(fetch(BASE + "/newsevents/pressreleases/monetary" + token
                                       + "a.htm"), token) for token in dates[-2:]]
    result = compare(*statements)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(f"Statements compared through {result['current']['date']}")


if __name__ == "__main__":
    main()
