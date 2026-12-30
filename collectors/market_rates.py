"""Official Treasury curve and New York Fed reference-rate collectors."""

from __future__ import annotations

import json
import sqlite3
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from tools.snapshot import ROOT, save_snapshot

TREASURY_BASE = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
)
NYFED_BASE = "https://markets.newyorkfed.org/api/rates"
NYFED_RRP_ENDPOINT = (
    "https://markets.newyorkfed.org/api/rp/reverserepo/all/results/lastTwoWeeks.json"
)
IORB_ENDPOINT = "https://www.federalreserve.gov/monetarypolicy/prates/PRATES.json"
TREASURY_CURVES = {
    "nominal": "daily_treasury_yield_curve",
    "real": "daily_treasury_real_yield_curve",
}
TREASURY_FIELDS = {
    "nominal": {
        "BC_3MONTH": "DGS3MO",
        "BC_2YEAR": "DGS2",
        "BC_5YEAR": "DGS5",
        "BC_10YEAR": "DGS10",
        "BC_30YEAR": "DGS30",
    },
    "real": {
        "TC_5YEAR": "DFII5",
        "TC_7YEAR": "DFII7",
        "TC_10YEAR": "DFII10",
        "TC_20YEAR": "DFII20",
        "TC_30YEAR": "DFII30",
    },
}
NYFED_RATES = {"sofr": "secured/sofr", "effr": "unsecured/effr"}
ATOM = "http://www.w3.org/2005/Atom"
META = "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
DATA = "http://schemas.microsoft.com/ado/2007/08/dataservices"


def _number(raw: str | None) -> str | None:
    if raw is None or raw.strip() in {"", "NA", "N/A"}:
        return None
    try:
        return str(Decimal(raw.strip()))
    except InvalidOperation:
        return None


def parse_treasury_xml(body: bytes, curve: str) -> list[dict[str, str | None]]:
    if curve not in TREASURY_FIELDS:
        raise ValueError(f"unsupported Treasury curve: {curve}")
    root = ET.fromstring(body)
    rows: list[dict[str, str | None]] = []
    for entry in root.findall(f"{{{ATOM}}}entry"):
        props = entry.find(f"{{{ATOM}}}content/{{{META}}}properties")
        if props is None:
            continue
        date_node = props.find(f"{{{DATA}}}NEW_DATE")
        if date_node is None or not date_node.text:
            continue
        date = date_node.text[:10]
        for field, series_id in TREASURY_FIELDS[curve].items():
            value_node = props.find(f"{{{DATA}}}{field}")
            value = _number(value_node.text if value_node is not None else None)
            if value is not None:
                rows.append({"series_id": series_id, "date": date, "value": value})
    if not rows:
        raise ValueError("Treasury XML contained no recognized curve observations")
    return rows


def parse_nyfed_json(body: bytes, rate: str) -> list[dict[str, str | None]]:
    if rate not in NYFED_RATES:
        raise ValueError(f"unsupported New York Fed reference rate: {rate}")
    payload = json.loads(body)
    records = payload.get("refRates")
    if not isinstance(records, list):
        raise ValueError("New York Fed response has no refRates list")
    rows = []
    for record in records:
        if record.get("type", "").lower() != rate:
            continue
        value = _number(str(record.get("percentRate", "")))
        effective_date = record.get("effectiveDate")
        if value is not None and effective_date:
            rows.append({"series_id": rate.upper(), "date": effective_date, "value": value})
    if not rows:
        raise ValueError("New York Fed response contained no matching observations")
    return rows


def parse_iorb_json(body: bytes) -> list[dict[str, str | None]]:
    payload = json.loads(body)
    try:
        for_date = datetime.strptime(payload["ForDate"], "%m/%d/%Y").date()
        value = _number(str(payload["Value"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("Federal Reserve IORB response has invalid fields") from exc
    if value is None:
        raise ValueError("Federal Reserve IORB response has no numeric rate")
    return [{"series_id": "FED_IORB", "date": for_date.isoformat(), "value": value}]


def parse_nyfed_rrp_json(body: bytes) -> list[dict[str, str | None]]:
    payload = json.loads(body)
    operations = payload.get("repo", {}).get("operations")
    if not isinstance(operations, list):
        raise ValueError("New York Fed reverse repo response has no operations list")
    rows = []
    for operation in operations:
        if operation.get("auctionStatus", "").lower() != "results":
            continue
        date = operation.get("operationDate")
        amount = _number(str(operation.get("totalAmtAccepted", "")))
        if date and amount is not None:
            rows.append({"series_id": "NYFED_ON_RRP_ACCEPTED_USD", "date": date, "value": amount})
        for detail in operation.get("details", []):
            rate = _number(str(detail.get("percentAwardRate", "")))
            if date and rate is not None:
                rows.append({"series_id": "NYFED_ON_RRP_AWARD_RATE", "date": date, "value": rate})
    return rows


def _record_rows(
    root: Path, rows: list[dict[str, str | None]], snapshot: dict[str, object]
) -> None:
    with sqlite3.connect(root / "data" / "ultra.sqlite3") as db:
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY, snapshot_id INTEGER NOT NULL,
            series_id TEXT NOT NULL, period_year TEXT NOT NULL,
            period_code TEXT NOT NULL, period_name TEXT NOT NULL,
            value_raw TEXT NOT NULL, value_numeric TEXT, latest INTEGER NOT NULL,
            footnotes_json TEXT NOT NULL, published_at_utc TEXT,
            ingested_at_utc TEXT NOT NULL
        )""")
        db.executemany(
            """INSERT INTO observations(
                snapshot_id,series_id,period_year,period_code,period_name,value_raw,
                value_numeric,latest,footnotes_json,published_at_utc,ingested_at_utc
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    snapshot["snapshot_id"],
                    row["series_id"],
                    row["date"][:4],
                    row["date"],
                    row["date"],
                    row["value"],
                    row["value"],
                    0,
                    "[]",
                    None,
                    snapshot["ingested_at_utc"],
                )
                for row in rows
            ],
        )


def fetch(url: str, *, timeout: int = 30) -> tuple[bytes, str]:
    request = Request(url, headers={"User-Agent": "PLBT-ULTRA/0.2 (public data archive)"})
    with urlopen(request, timeout=timeout) as response:
        return response.read(), response.headers.get("Content-Type", "application/octet-stream")


def collect_treasury(
    *,
    year: int | None = None,
    month: str | None = None,
    curve: str = "nominal",
    root: Path = ROOT,
    endpoint: str | None = None,
) -> dict[str, object]:
    if curve not in TREASURY_CURVES:
        raise ValueError(f"unsupported Treasury curve: {curve}")
    if month is None and year is None:
        month = datetime.now(UTC).strftime("%Y%m")
    query_values = (
        {"data": TREASURY_CURVES[curve], "field_tdr_date_value_month": month}
        if month is not None
        else {"data": TREASURY_CURVES[curve], "field_tdr_date_value": year}
    )
    query = urlencode(query_values)
    url = endpoint or f"{TREASURY_BASE}?{query}"
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "home.treasury.gov":
        raise ValueError("Treasury endpoint must use HTTPS on home.treasury.gov")
    body, content_type = fetch(url)
    rows = parse_treasury_xml(body, curve)
    snapshot = save_snapshot(
        source=f"treasury_{curve}", url=url, body=body, content_type=content_type, root=root
    )
    _record_rows(root, rows, snapshot)
    return {
        "snapshot": snapshot,
        "observation_count": len(rows),
        "series_count": len(TREASURY_FIELDS[curve]),
    }


def collect_nyfed(
    *,
    rate: str = "sofr",
    start_date: str | None = None,
    end_date: str | None = None,
    root: Path = ROOT,
    endpoint: str | None = None,
) -> dict[str, object]:
    if rate not in NYFED_RATES:
        raise ValueError(f"unsupported New York Fed reference rate: {rate}")
    today = datetime.now(UTC).date()
    start_date = start_date or today.replace(day=1).isoformat()
    end_date = end_date or today.isoformat()
    params = urlencode(
        {
            "startDate": datetime.fromisoformat(start_date).strftime("%m/%d/%Y"),
            "endDate": datetime.fromisoformat(end_date).strftime("%m/%d/%Y"),
        }
    )
    url = endpoint or f"{NYFED_BASE}/{NYFED_RATES[rate]}/search.json?{params}"
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "markets.newyorkfed.org":
        raise ValueError("New York Fed endpoint must use HTTPS on markets.newyorkfed.org")
    body, content_type = fetch(url)
    rows = parse_nyfed_json(body, rate)
    snapshot = save_snapshot(
        source=f"nyfed_{rate}", url=url, body=body, content_type=content_type, root=root
    )
    _record_rows(root, rows, snapshot)
    return {"snapshot": snapshot, "observation_count": len(rows), "series_count": 1}


def collect_iorb(*, root: Path = ROOT, endpoint: str = IORB_ENDPOINT) -> dict[str, object]:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != "www.federalreserve.gov":
        raise ValueError("IORB endpoint must use HTTPS on www.federalreserve.gov")
    body, content_type = fetch(endpoint)
    rows = parse_iorb_json(body)
    snapshot = save_snapshot(
        source="fed_iorb", url=endpoint, body=body, content_type=content_type, root=root
    )
    _record_rows(root, rows, snapshot)
    return {"snapshot": snapshot, "observation_count": len(rows), "series_count": 1}


def collect_nyfed_rrp(
    *, root: Path = ROOT, endpoint: str = NYFED_RRP_ENDPOINT
) -> dict[str, object]:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != "markets.newyorkfed.org":
        raise ValueError("New York Fed RRP endpoint must use its official HTTPS host")
    body, content_type = fetch(endpoint)
    rows = parse_nyfed_rrp_json(body)
    snapshot = save_snapshot(
        source="nyfed_rrp", url=endpoint, body=body, content_type=content_type, root=root
    )
    _record_rows(root, rows, snapshot)
    return {"snapshot": snapshot, "observation_count": len(rows), "series_count": 2}
