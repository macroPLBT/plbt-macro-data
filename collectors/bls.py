"""Collector for the public, unregistered BLS Public Data API v1."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from engine.config import load_config
from tools.snapshot import ROOT, save_snapshot

ENDPOINT = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
MAX_SERIES_PER_QUERY = 25
MAX_YEARS_PER_QUERY = 10


def parse_response(body: bytes) -> list[dict[str, object]]:
    payload = json.loads(body)
    if payload.get("status") != "REQUEST_SUCCEEDED":
        messages = "; ".join(payload.get("message", []))
        raise ValueError(
            f"BLS request failed: {messages or payload.get('status', 'unknown status')}"
        )
    results = payload.get("Results", {}).get("series")
    if not isinstance(results, list):
        raise ValueError("BLS response has no Results.series list")

    observations = []
    for series in results:
        series_id = series.get("seriesID")
        for item in series.get("data", []):
            raw_value = str(item.get("value", ""))
            try:
                numeric_value = str(Decimal(raw_value))
            except InvalidOperation:
                numeric_value = None
            observations.append(
                {
                    "series_id": series_id,
                    "year": str(item.get("year", "")),
                    "period": str(item.get("period", "")),
                    "period_name": str(item.get("periodName", "")),
                    "value_raw": raw_value,
                    "value_numeric": numeric_value,
                    "latest": item.get("latest") is True,
                    "footnotes": item.get("footnotes", []),
                    # BLS v1 gives period/year but not observation publication time.
                    "published_at_utc": None,
                }
            )
    return observations


def fetch_raw(
    series_ids: list[str],
    start_year: int,
    end_year: int,
    *,
    endpoint: str = ENDPOINT,
    timeout: int = 30,
) -> bytes:
    if not series_ids or len(series_ids) > MAX_SERIES_PER_QUERY:
        raise ValueError(f"BLS v1 accepts 1 to {MAX_SERIES_PER_QUERY} series per query")
    if start_year > end_year or end_year - start_year >= MAX_YEARS_PER_QUERY:
        raise ValueError(f"BLS v1 supports at most {MAX_YEARS_PER_QUERY} years per query")
    request_body = json.dumps(
        {"seriesid": series_ids, "startyear": str(start_year), "endyear": str(end_year)}
    ).encode("utf-8")
    request = Request(
        endpoint,
        data=request_body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "PLBT-ULTRA/0.2 (public data archive)",
        },
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        body = response.read()
    # Fail closed on an API error before persisting or indexing the response.
    observations = parse_response(body)
    payload = json.loads(body)
    actual_series = {str(series.get("seriesID", "")) for series in payload["Results"]["series"]}
    missing = set(series_ids) - actual_series
    if missing:
        raise ValueError(f"BLS response omitted series: {', '.join(sorted(missing))}")
    if any(row["series_id"] not in actual_series for row in observations):
        raise ValueError("BLS response contains an unexpected series")
    return body


def collect(
    *,
    start_year: int | None = None,
    end_year: int | None = None,
    root: Path = ROOT,
    endpoint: str | None = None,
) -> dict[str, object]:
    config = load_config(root / "config.yaml")
    source = next(
        (item for item in config["sources"] if item.get("id") == "bls_public_api_v1"), None
    )
    if source is None:
        raise ValueError("bls_public_api_v1 is not configured")
    if source.get("enabled") is False:
        raise RuntimeError(source.get("disabled_reason", "BLS API collector is disabled"))
    series = source.get("series", [])
    series_ids = [item["id"] for item in series]
    if len(series_ids) > MAX_SERIES_PER_QUERY:
        raise ValueError("configured BLS series exceed the unregistered API limit")

    endpoint_url = endpoint or source.get("endpoint", ENDPOINT)
    parsed_endpoint = urlparse(endpoint_url)
    if parsed_endpoint.scheme != "https" or parsed_endpoint.hostname != "api.bls.gov":
        raise ValueError("BLS endpoint must be an HTTPS URL on api.bls.gov")

    current_year = datetime.now(UTC).year
    end_year = end_year if end_year is not None else current_year
    start_year = start_year if start_year is not None else end_year - MAX_YEARS_PER_QUERY + 1
    raw = fetch_raw(series_ids, start_year, end_year, endpoint=endpoint_url)
    snapshot = save_snapshot(
        source="bls_v1",
        url=endpoint_url,
        body=raw,
        content_type="application/json",
        root=root,
    )
    rows = parse_response(raw)
    with sqlite3.connect(root / "data" / "ultra.sqlite3") as db:
        db.execute("""CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY,
            snapshot_id INTEGER NOT NULL,
            series_id TEXT NOT NULL,
            period_year TEXT NOT NULL,
            period_code TEXT NOT NULL,
            period_name TEXT NOT NULL,
            value_raw TEXT NOT NULL,
            value_numeric TEXT,
            latest INTEGER NOT NULL,
            footnotes_json TEXT NOT NULL,
            published_at_utc TEXT,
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
                    row["year"],
                    row["period"],
                    row["period_name"],
                    row["value_raw"],
                    row["value_numeric"],
                    int(bool(row["latest"])),
                    json.dumps(row["footnotes"], ensure_ascii=False),
                    row["published_at_utc"],
                    snapshot["ingested_at_utc"],
                )
                for row in rows
            ],
        )
    return {"snapshot": snapshot, "observation_count": len(rows), "series_count": len(series_ids)}


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
