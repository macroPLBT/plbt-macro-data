"""Verify central-bank leaders against official institutional pages."""
from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

SOURCES = {
    "FED": "https://www.federalreserve.gov/aboutthefed/bios/board/default.htm",
    "ECB": "https://www.ecb.europa.eu/ecb/orga/html/index.en.html",
    "BoE": "https://www.bankofengland.co.uk/about/people/governors",
    "BoJ": "https://www.boj.or.jp/en/about/organization/policyboard/gv_ueda.htm",
}


def plain_text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).replace("&nbsp;", " ").split())


def verify_heads(data: dict, pages: dict[str, str], today: date) -> dict:
    banks = data.get("banks", {})
    if set(banks) != set(SOURCES):
        raise ValueError("Expected leader entries for FED, ECB, BoE and BoJ")
    for bank, info in banks.items():
        text = plain_text(pages[bank]).casefold()
        expected = [info.get("name", ""), *info.get("aliases", [])]
        if not any(" ".join(name.split()).casefold() in text for name in expected if name):
            raise ValueError(f"Official {bank} page no longer confirms the stored leader")
        if info.get("successor_start") and date.fromisoformat(info["successor_start"]) <= today:
            raise ValueError(f"Scheduled {bank} succession requires a fresh leader entry")
    result = dict(data)
    result["verified_on"] = today.isoformat()
    return result


def fetch(url: str) -> str:
    request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", "replace")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    data = json.loads(args.path.read_text(encoding="utf-8"))
    pages = {bank: fetch(url) for bank, url in SOURCES.items()}
    result = verify_heads(data, pages, datetime.now(UTC).date())
    args.path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    print(f"Official central-bank leaders verified: {result['verified_on']}")


if __name__ == "__main__":
    main()
