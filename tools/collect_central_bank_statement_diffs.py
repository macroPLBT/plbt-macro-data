"""Compare small phrase dictionaries across official English BoE and BoJ decisions."""
from __future__ import annotations

import argparse
import io
import json
import re
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from pypdf import PdfReader

BOE_HOME = "https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate"
ECB_RSS = "https://www.ecb.europa.eu/rss/press.html"
BOJ_YEAR = "https://www.boj.or.jp/en/mopo/mpmdeci/state_{year}/index.htm"
BOJ_PDF = "https://www.boj.or.jp"
SIGNAL_PATTERNS = {
    "inflation_pressure": r"inflationary pressure|upside risks? to inflation|prices remain elevated|higher energy prices",
    "inflation_easing": r"lower peak|energy prices have fallen|disinflation|inflation is expected to fall",
    "activity_resilient": r"activity.{0,30}(?:resilient|stronger than expected)|economy has continued to grow|economy has recovered moderately",
    "activity_weaker": r"growth.{0,30}(?:slower|weaker)|activity.{0,30}(?:slower|weaker)|economic activity.{0,30}weakness",
    "conditional_guidance": r"depending on the evidence|incoming data|timing and pace|as necessary",
}


class TextBlocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.capture = False
        self.current: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("p", "h1", "h2", "h3"):
            self.capture = True
            self.current = []

    def handle_data(self, data: str) -> None:
        if self.capture:
            self.current.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("p", "h1", "h2", "h3") and self.capture:
            text = " ".join(" ".join(self.current).split())
            if text:
                self.blocks.append(text)
            self.capture = False


def fetch_bytes(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "PLBT-Macro/1.0 public data"})
    with urlopen(request, timeout=60) as response:
        return response.read()


def boe_statement_urls(index_html: str) -> list[str]:
    found = set(re.findall(
        r"href=[\"']([^\"']*/monetary-policy-summary-and-minutes/(\d{4})/([a-z]+-\d{4}))[\"']",
        index_html, re.I))
    dated = []
    months = {name.lower(): number for number, name in enumerate(
        ("January", "February", "March", "April", "May", "June", "July", "August",
         "September", "October", "November", "December"), 1)}
    for path, year, slug in found:
        month = slug.split("-")[0].lower()
        if month in months:
            dated.append((int(year), months[month], urljoin("https://www.bankofengland.co.uk", path)))
    return [url for _, _, url in sorted(dated, reverse=True)]


def boe_summary_text(html: str) -> str:
    parser = TextBlocks()
    parser.feed(html)
    blocks = parser.blocks
    start = next((i for i, block in enumerate(blocks)
                  if block.lower().startswith("monetary policy summary")), None)
    if start is None:
        raise ValueError("BoE summary heading not found")
    selected = []
    for block in blocks[start + 1:]:
        if block.lower().startswith("minutes of the monetary policy committee"):
            break
        selected.append(block)
    if not selected:
        raise ValueError("BoE summary body is empty")
    return " ".join(selected)


def boj_statement_urls(index_html: str, year: int) -> list[str]:
    links = set(re.findall(r"href=[\"']([^\"']*/mopo/mpmdeci/mpr_" + str(year)
                           + r"/k(\d{6})a\.pdf)[\"']", index_html, re.I))
    rows = []
    for path, token in links:
        try:
            when = datetime.strptime(token, "%y%m%d").date()
        except ValueError:
            continue
        rows.append((when, urljoin(BOJ_PDF, path)))
    return [url for _, url in sorted(rows, reverse=True)]


def boj_text(pdf: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    text = " ".join((page.extract_text() or "") for page in reader.pages[:2])
    if not text.strip():
        raise ValueError("BoJ decision PDF has no extractable text")
    return " ".join(text.split())


def detect_signals(text: str) -> list[str]:
    lowered = " ".join(text.lower().replace("’", "'").split())
    signals = [key for key, pattern in SIGNAL_PATTERNS.items()
               if re.search(pattern, lowered, re.I)]
    return signals


def boe_action(text: str) -> str:
    match = re.search(r"voted by a majority of \d+\s*[-–]\s*\d+ to (increase|raise|maintain|hold|reduce|lower) Bank Rate",
                      text, re.I)
    if not match:
        raise ValueError("BoE primary vote direction not found")
    return {"increase": "raise", "raise": "raise", "maintain": "hold", "hold": "hold",
            "reduce": "lower", "lower": "lower"}[match[1].lower()]


def make_diff(previous: dict, current: dict) -> dict:
    before = previous["signals"]
    after = current["signals"]
    return {"previous_date": previous["date"], "current_date": current["date"],
            "previous_source": previous["source"], "current_source": current["source"],
            "previous_signals": before, "current_signals": after,
            "added_signals": [signal for signal in after if signal not in before],
            "removed_signals": [signal for signal in before if signal not in after],
            "method": "automatic_phrase_dictionary"}


def update_bank(data: dict, bank_id: str, statements: list[dict]) -> None:
    if len(statements) < 2:
        raise ValueError(f"Need two released statements for {bank_id}")
    previous, current = statements[-2:]
    bank = next((row for row in data["banks"] if row["id"] == bank_id), None)
    if bank is None:
        raise ValueError(f"Unknown bank {bank_id}")
    for statement in (previous, current):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(statement.get("date", ""))):
            raise ValueError(f"Invalid or missing statement date for {bank_id}")
        if not str(statement.get("source", "")).startswith("https://"):
            raise ValueError(f"Invalid or missing official source for {bank_id}")
        if not isinstance(statement.get("signals"), list):
            raise ValueError(f"Invalid signals for {bank_id}")
    if previous["date"] >= current["date"]:
        raise ValueError(f"Statements are not in chronological order for {bank_id}")
    new_diff = make_diff(previous, current)
    bank["automatic_phrase_diff"] = new_diff
    bank["previous_date"], bank["current_date"] = previous["date"], current["date"]
    bank["previous_source"], bank["current_source"] = previous["source"], current["source"]


def ecb_feed_items(xml: bytes) -> list[dict]:
    root = ElementTree.fromstring(xml)
    items = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip().replace("europa.eu//", "europa.eu/")
        published = item.findtext("pubDate") or ""
        if title.lower() != "monetary policy decisions" or not link or not published:
            continue
        when = parsedate_to_datetime(published).date().isoformat()
        items.append({"date": when, "source": link})
    return sorted(items, key=lambda row: row["date"])


def html_text(html: str) -> str:
    parser = TextBlocks()
    parser.feed(html)
    return " ".join(parser.blocks)


def collect_ecb(data: dict) -> list[dict]:
    bank = next(row for row in data["banks"] if row["id"] == "ECB")
    items = ecb_feed_items(fetch_bytes(ECB_RSS))
    if not items:
        raise ValueError("ECB RSS has no monetary policy decision")
    latest = items[-1]
    if latest["date"] > bank["current_date"]:
        pair = [{"date": bank["current_date"], "source": bank["current_source"]}, latest]
    else:
        pair = [
            {"date": bank["previous_date"], "source": bank["previous_source"]},
            {"date": bank["current_date"], "source": bank["current_source"]},
        ]
    statements = []
    for item in pair:
        text = html_text(fetch_bytes(item["source"]).decode("utf-8", errors="replace"))
        action_match = re.search(
            r"(?:decided to|decision is to)\s+(raise|increase|keep|maintain|lower|reduce)\b",
            text, re.I)
        signals = detect_signals(text)
        if action_match:
            action = {"raise": "raise", "increase": "raise", "keep": "hold",
                      "maintain": "hold", "lower": "lower", "reduce": "lower"}[
                          action_match[1].lower()]
            signals.insert(0, action)
        statements.append({**item, "signals": signals})
    return statements


def collect_boe() -> list[dict]:
    home = fetch_bytes(BOE_HOME).decode("utf-8", errors="replace")
    urls = boe_statement_urls(home)
    statements = []
    for url in urls[:2]:
        html = fetch_bytes(url).decode("utf-8", errors="replace")
        text = boe_summary_text(html)
        date_match = re.search(r"meeting ending on (\d{1,2}) ([A-Za-z]+) (\d{4})", text)
        if not date_match:
            raise ValueError("BoE meeting date not found")
        token = f"{date_match[1]} {date_match[2]} {date_match[3]}"
        when = datetime.strptime(token, "%d %B %Y").date().isoformat()
        signals = detect_signals(text)
        signals.insert(0, boe_action(text))
        statements.append({"date": when, "source": url, "signals": signals})
    return sorted(statements, key=lambda row: row["date"])


def boj_action_signals(statements: list[dict]) -> list[dict]:
    """Return the latest pair with rate-direction labels for both decisions when known."""
    ordered = sorted((dict(row) for row in statements), key=lambda row: row["date"])
    if len(ordered) < 2:
        raise ValueError("BoJ archive has fewer than two released policy decisions")
    if ordered[-2].get("rate_pct") is None or ordered[-1].get("rate_pct") is None:
        raise ValueError("BoJ rate is missing from one of the latest two decision PDFs")
    first_comparable = max(1, len(ordered) - 2)
    for index in range(first_comparable, len(ordered)):
        previous_rate = ordered[index - 1].get("rate_pct")
        current_rate = ordered[index].get("rate_pct")
        if previous_rate is None or current_rate is None:
            continue
        action = "raise" if current_rate > previous_rate else "lower" if current_rate < previous_rate else "hold"
        signals = ordered[index].setdefault("signals", [])
        ordered[index]["signals"] = [signal for signal in signals if signal not in {"raise", "hold", "lower"}]
        ordered[index]["signals"].insert(0, action)
    return ordered[-2:]


def collect_boj(today: date | None = None) -> list[dict]:
    today = today or datetime.now(UTC).date()
    html = fetch_bytes(BOJ_YEAR.format(year=today.year)).decode("utf-8", errors="replace")
    urls = boj_statement_urls(html, today.year)
    statements = []
    for url in urls[:3]:
        text = boj_text(fetch_bytes(url))
        date_match = re.search(r"\b([A-Z][a-z]+ \d{1,2}, \d{4})\b", text)
        if not date_match:
            raise ValueError("BoJ decision date not found")
        when = datetime.strptime(date_match[1], "%B %d, %Y").date()
        if when > today:
            continue
        rate_match = re.search(r"remain at around\s+([\d.]+)\s*percent", text, re.I)
        if not rate_match:
            rate_match = re.search(r"rate to remain at around\s+([\d.]+)\s*percent", text, re.I)
        rate = float(rate_match[1]) if rate_match else None
        statements.append({"date": when.isoformat(), "source": url, "rate_pct": rate,
                           "signals": detect_signals(text)})
        if len(statements) == 3:
            break
    return boj_action_signals(statements)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = json.loads(args.output.read_text(encoding="utf-8-sig"))
    update_bank(data, "ECB", collect_ecb(data))
    update_bank(data, "BoE", collect_boe())
    update_bank(data, "BoJ", collect_boj())
    data["verified_on"] = datetime.now(UTC).date().isoformat()
    data["method"] = ("ФРС: ручная сводка и отдельный словарный collector FOMC; "
                      "ЕЦБ, BoE и BoJ: автоматическая сверка ограниченного словаря официальных текстов.")
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Updated phrase comparisons for BoE and BoJ")


if __name__ == "__main__":
    main()
