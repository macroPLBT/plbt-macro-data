"""Verify next central-bank meetings against the four official calendar pages."""
from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

SOURCES = {
    "BoE": "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates",
    "ECB": "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html",
    "BoJ": "https://www.boj.or.jp/en/mopo/mpmsche_minu/index.htm",
    "FED": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")
SHORT_MONTHS = ("Jan.", "Feb.", "Mar.", "Apr.", "May", "June", "July", "Aug.",
                "Sept.", "Oct.", "Nov.", "Dec.")


class PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def normalize_html(source: str) -> str:
    parser = PlainText()
    parser.feed(source)
    return " ".join(" ".join(parser.parts).split())


def next_date(values: list[str], today: date) -> date:
    parsed = sorted(date.fromisoformat(value) for value in values)
    result = next((value for value in parsed if value >= today), None)
    if result is None:
        raise ValueError("Calendar has no upcoming meeting date")
    return result


def verify_pages(schedule: dict, fomc: dict, pages: dict[str, str], today: date) -> dict:
    expected: dict[str, date] = {}
    for bank, info in schedule.get("banks", {}).items():
        expected[bank] = next_date(info.get("decision_dates", []), today)
    fed_meetings = [meeting for meeting in fomc.get("meetings", [])
                    if meeting.get("rate_decision", True)
                    and date.fromisoformat(meeting["end"]) >= today]
    if not fed_meetings:
        raise ValueError("FOMC schedule has no upcoming rate decision")
    fed_meeting = min(fed_meetings, key=lambda meeting: meeting["end"])
    expected["FED"] = date.fromisoformat(fed_meeting["end"])

    boe_text = pages["BoE"]
    boe_target = f"{expected['BoE'].day} {MONTHS[expected['BoE'].month - 1]} {expected['BoE'].year}"
    next_due = re.search(r"Next due:\s*(\d{1,2}\s+[A-Za-z]+\s+\d{4})", boe_text, re.I)
    if not next_due or next_due.group(1).lower() != boe_target.lower():
        raise ValueError("BoE next meeting differs from the stored calendar")

    ecb_target = expected["ECB"].strftime("%d/%m/%Y")
    ecb_pos = pages["ECB"].find(ecb_target)
    if ecb_pos < 0 or not re.search(r"monetary policy meeting.{0,100}Day 2",
                                    pages["ECB"][ecb_pos:ecb_pos + 300], re.I):
        raise ValueError("ECB next policy meeting differs from the stored calendar")

    boj_target = expected["BoJ"]
    month = SHORT_MONTHS[boj_target.month - 1]
    start_day = boj_target.day - 1
    pattern = rf"{re.escape(month)}\s+{start_day}\s+\([^)]*\),\s*{boj_target.day}\s+\([^)]*\)"
    if not re.search(pattern, pages["BoJ"], re.I):
        raise ValueError("BoJ next meeting differs from the stored calendar")

    fed_start = date.fromisoformat(fed_meeting["start"])
    fed_end = date.fromisoformat(fed_meeting["end"])
    fed_pattern = (rf"{MONTHS[fed_start.month - 1]}\s+{fed_start.day}\s*[-–]\s*"
                   rf"{fed_end.day}")
    fed_block = pages["FED"].split("2027 FOMC Meetings", 1)[-1]
    if fed_start.year > 2027:
        fed_block = pages["FED"].split(f"{fed_start.year} FOMC Meetings", 1)[-1]
    if not re.search(fed_pattern, fed_block, re.I):
        raise ValueError("FOMC next rate-decision meeting differs from the stored calendar")

    verified = today.isoformat()
    schedule["verified_on"] = verified
    schedule["verification_scope"] = (
        "Ближайшая дата сверена по официальным календарям BoE, ECB и BoJ"
    )
    fomc["last_verified_on"] = verified
    return {"schedule": schedule, "fomc": fomc,
            "checked": {name: day.isoformat() for name, day in expected.items()}}


def fetch(url: str) -> str:
    request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        return normalize_html(response.read().decode("utf-8", "replace"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schedule", type=Path)
    parser.add_argument("fomc", type=Path)
    args = parser.parse_args()
    schedule = json.loads(args.schedule.read_text(encoding="utf-8"))
    fomc = json.loads(args.fomc.read_text(encoding="utf-8"))
    pages = {name: fetch(url) for name, url in SOURCES.items()}
    result = verify_pages(schedule, fomc, pages, datetime.now(UTC).date())
    args.schedule.write_text(json.dumps(result["schedule"], ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    args.fomc.write_text(json.dumps(result["fomc"], ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    print(f"Official calendars verified: {result['checked']}")


if __name__ == "__main__":
    main()
