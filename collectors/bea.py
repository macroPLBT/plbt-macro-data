"""BEA NIPA collector (stage 3C): primary-source values for GDP, income and PCE prices.

BEA's API returns the CURRENT values of a table; it has no revision history. So this
archive records a row when it FIRST SEES a new or changed value (``first_seen_utc``).
That is a true "known to this archive since" time, not the official release time:
``published_at_utc`` stays NULL (principle P2). Values before the archive started are
NOT reconstructed, so ``as_of_observations`` returns nothing for earlier dates.

``source_produced_utc`` keeps the ``UTCProductionTime`` the API reports for the page,
if present. It is stored as reported and is not treated as a publication time.

Missing values (``(NA)`` and similar) are kept with ``value_numeric = NULL``.
The UserID is read from the environment or ``ultra/.env`` and is stripped from the
stored snapshot URL by ``tools.snapshot.redact_url``.

STATUS: the owner's live run on 2026-11-30 accepted the three configured tables and the
response layout (recent-years mode: 2,791 observations). The first all-years request
returned HTTP 503, so backfill now asks in 10-year chunks and fetch_page retries
transient server errors. The owner's second live run (1990..2026, 12 requests) returned
36,383 observations without errors.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from engine.config import load_config
from engine.env import require_secret
from tools.snapshot import ROOT, save_snapshot

SOURCE_ID = "bea_nipa"
ENDPOINT = "https://apps.bea.gov/api/data"
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_DELAYS = (5, 20, 60)  # seconds before the 2nd, 3rd and 4th attempt
BACKFILL_CHUNK_YEARS = 10
DEFAULT_BACKFILL_START_YEAR = 1990
FREQUENCIES = {
    "A": re.compile(r"^\d{4}$"),
    "Q": re.compile(r"^\d{4}Q[1-4]$"),
    "M": re.compile(r"^\d{4}M(0[1-9]|1[0-2])$"),
}


def build_url(
    table_name: str,
    frequency: str,
    user_id: str,
    *,
    years: str = "ALL",
    endpoint: str = ENDPOINT,
) -> str:
    if frequency not in FREQUENCIES:
        raise ValueError(f"frequency must be one of {sorted(FREQUENCIES)}")
    if not re.fullmatch(r"[A-Za-z0-9]{3,20}", table_name):
        raise ValueError("table_name must be 3-20 letters/digits")
    if years != "ALL" and not re.fullmatch(r"\d{4}(,\d{4})*", years):
        raise ValueError("years must be 'ALL' or a comma list of four-digit years")
    params = {
        "UserID": user_id,
        "method": "GetData",
        "datasetname": "NIPA",
        "TableName": table_name,
        "Frequency": frequency,
        "Year": years,
        "ResultFormat": "JSON",
    }
    return f"{endpoint}?{urlencode(params)}"


def recent_years(count: int, now: datetime | None = None) -> str:
    """Comma list of the current UTC year and the ``count - 1`` years before it."""
    if count < 1:
        raise ValueError("count must be at least 1")
    year = (now or datetime.now(UTC)).year
    return ",".join(str(y) for y in range(year - count + 1, year + 1))


def backfill_year_chunks(
    start_year: int, now: datetime | None = None, chunk: int = BACKFILL_CHUNK_YEARS
) -> list[str]:
    """Comma lists of years from ``start_year`` to the current UTC year, ``chunk`` at a time."""
    end = (now or datetime.now(UTC)).year
    if start_year > end:
        raise ValueError("start_year is in the future")
    if chunk < 1:
        raise ValueError("chunk must be at least 1")
    years = list(range(start_year, end + 1))
    return [",".join(str(y) for y in years[i : i + chunk]) for i in range(0, len(years), chunk)]


def _find_error(payload: dict) -> str | None:
    """BEA reports errors with HTTP 200; look in both documented-looking places."""
    api = payload.get("BEAAPI")
    if not isinstance(api, dict):
        return "response has no BEAAPI object"
    results = api.get("Results")
    candidates = [api.get("Error")]
    if isinstance(results, dict):
        candidates.append(results.get("Error"))
    elif isinstance(results, list):
        candidates.extend(item.get("Error") for item in results if isinstance(item, dict))
    for error in candidates:
        if error:
            if isinstance(error, dict):
                code = error.get("APIErrorCode", "")
                text = error.get("APIErrorDescription", "")
                return f"{code} {text}".strip() or "unspecified error"
            return "unspecified error"
    return None


def parse_value(raw: str) -> str | None:
    """``"1,234.5"`` -> ``"1234.5"``; ``"(NA)"``, ``"n.a."`` or empty -> ``None``."""
    cleaned = raw.strip().replace(",", "")
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    return str(number) if number.is_finite() else None


def parse_response(
    body: bytes, table_name: str, frequency: str
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Return ``(page_metadata, rows)``. Errors and layout surprises raise."""
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("BEA response must be a JSON object")
    error = _find_error(payload)
    if error:
        raise ValueError(f"BEA request failed: {error}")
    results = payload["BEAAPI"].get("Results")
    if not isinstance(results, dict) or not isinstance(results.get("Data"), list):
        raise ValueError("BEA response has no Results.Data list")
    pattern = FREQUENCIES[frequency]
    rows = []
    for item in results["Data"]:
        if str(item.get("TableName", "")).upper() != table_name.upper():
            raise ValueError("BEA row belongs to a different table than requested")
        period = str(item["TimePeriod"])
        if not pattern.match(period):
            raise ValueError(f"unexpected TimePeriod {period!r} for frequency {frequency}")
        raw_value = str(item.get("DataValue", ""))
        rows.append(
            {
                "table_name": table_name,
                "series_code": str(item["SeriesCode"]),
                "line_number": str(item.get("LineNumber", "")),
                "line_description": str(item.get("LineDescription", "")),
                "time_period": period,
                "frequency": frequency,
                "unit": str(item.get("CL_UNIT", "")),
                "unit_mult": str(item.get("UNIT_MULT", "")),
                "value_raw": raw_value,
                "value_numeric": parse_value(raw_value),
            }
        )
    produced = results.get("UTCProductionTime")
    meta = {"row_count": len(rows), "source_produced_utc": str(produced) if produced else None}
    return meta, rows


def fetch_page(
    url: str, *, timeout: int = 90, retry_delays: tuple[int, ...] = RETRY_DELAYS
) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "apps.bea.gov":
        raise ValueError("BEA endpoint must be an HTTPS URL on apps.bea.gov")
    request = Request(url, headers={"User-Agent": "PLBT-ULTRA/0.4 (personal data archive)"})
    attempt = 0
    while True:
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except HTTPError as error:
            # Only transient server-side statuses are retried; anything else fails at once.
            if error.code not in RETRY_STATUS or attempt >= len(retry_delays):
                raise
            time.sleep(retry_delays[attempt])
            attempt += 1


def _init_db(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS bea_observations (
        id INTEGER PRIMARY KEY,
        snapshot_id INTEGER NOT NULL,
        table_name TEXT NOT NULL,
        series_code TEXT NOT NULL,
        line_number TEXT NOT NULL,
        line_description TEXT NOT NULL,
        time_period TEXT NOT NULL,
        frequency TEXT NOT NULL,
        unit TEXT NOT NULL,
        unit_mult TEXT NOT NULL,
        value_raw TEXT NOT NULL,
        value_numeric TEXT,
        source_produced_utc TEXT,
        published_at_utc TEXT,
        first_seen_utc TEXT NOT NULL,
        UNIQUE(table_name, series_code, line_number, time_period, first_seen_utc)
    )""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_bea_key ON bea_observations("
        "table_name, series_code, line_number, time_period, first_seen_utc)"
    )


def store_rows(
    db: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    snapshot_id: int,
    first_seen_utc: str,
    source_produced_utc: str | None = None,
) -> int:
    """Insert only new or changed values. Returns the number of inserted rows."""
    inserted = 0
    for row in rows:
        previous = db.execute(
            "SELECT value_raw FROM bea_observations WHERE table_name=? AND series_code=? "
            "AND line_number=? AND time_period=? ORDER BY first_seen_utc DESC LIMIT 1",
            (row["table_name"], row["series_code"], row["line_number"], row["time_period"]),
        ).fetchone()
        if previous is not None and previous[0] == row["value_raw"]:
            continue
        cursor = db.execute(
            """INSERT OR IGNORE INTO bea_observations(
                snapshot_id,table_name,series_code,line_number,line_description,time_period,
                frequency,unit,unit_mult,value_raw,value_numeric,source_produced_utc,
                published_at_utc,first_seen_utc
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)""",
            (
                snapshot_id,
                row["table_name"],
                row["series_code"],
                row["line_number"],
                row["line_description"],
                row["time_period"],
                row["frequency"],
                row["unit"],
                row["unit_mult"],
                row["value_raw"],
                row["value_numeric"],
                source_produced_utc,
                first_seen_utc,
            ),
        )
        inserted += cursor.rowcount
    return inserted


def as_of_observations(
    db: sqlite3.Connection, table_name: str, series_code: str, as_of_utc: str
) -> list[dict[str, object]]:
    """Values as this archive knew them at ``as_of_utc`` (ISO-8601 UTC, ``...Z``).

    Only what the archive itself had seen by then; nothing earlier is reconstructed.
    """
    cursor = db.execute(
        """SELECT o.time_period, o.line_number, o.value_raw, o.value_numeric, o.first_seen_utc
           FROM bea_observations o
           WHERE o.table_name = ? AND o.series_code = ? AND o.first_seen_utc <= ?
             AND o.first_seen_utc = (
                 SELECT MAX(i.first_seen_utc) FROM bea_observations i
                 WHERE i.table_name = o.table_name AND i.series_code = o.series_code
                   AND i.line_number = o.line_number AND i.time_period = o.time_period
                   AND i.first_seen_utc <= ?)
           ORDER BY o.time_period, o.line_number""",
        (table_name, series_code, as_of_utc, as_of_utc),
    )
    return [
        {
            "time_period": r[0],
            "line_number": r[1],
            "value_raw": r[2],
            "value_numeric": r[3],
            "known_since": r[4],
        }
        for r in cursor
    ]


def configured_tables(root: Path) -> tuple[list[dict], str, int, int]:
    config = load_config(root / "config.yaml")
    source = next((item for item in config["sources"] if item.get("id") == SOURCE_ID), None)
    if source is None:
        raise ValueError(f"{SOURCE_ID} is not configured")
    if source.get("enabled") is False:
        raise RuntimeError(source.get("disabled_reason", "BEA collector is disabled"))
    tables = source.get("tables", [])
    keys = [(t["table_name"], t["frequency"]) for t in tables]
    if len(set(keys)) != len(keys):
        raise ValueError("tables contains duplicate (table_name, frequency) pairs")
    return (
        tables,
        source.get("endpoint", ENDPOINT),
        int(source.get("recent_years", 3)),
        int(source.get("backfill_start_year", DEFAULT_BACKFILL_START_YEAR)),
    )


def collect(
    *,
    backfill: bool = False,
    root: Path = ROOT,
    user_id: str | None = None,
    pause_seconds: float = 1.0,
    now: datetime | None = None,
) -> dict[str, object]:
    """Fetch every configured table and archive the raw page plus changed values.

    ``backfill=True`` walks from ``backfill_start_year`` in 10-year chunks; the default
    asks for the recent years only, which keeps the daily raw archive small.
    """
    tables, endpoint, years_back, start_year = configured_tables(root)
    key = user_id or require_secret("BEA_USER_ID", root)
    chunks = backfill_year_chunks(start_year, now) if backfill else [recent_years(years_back, now)]
    snapshots = 0
    observation_count = 0
    inserted_total = 0
    per_table: dict[str, dict[str, int]] = {}
    for item in tables:
        table_name, frequency = item["table_name"], item["frequency"]
        table_rows = 0
        table_inserted = 0
        for years in chunks:
            url = build_url(table_name, frequency, key, years=years, endpoint=endpoint)
            body = fetch_page(url)
            meta, rows = parse_response(body, table_name, frequency)  # fail closed before storing
            snapshot = save_snapshot(
                source=f"bea_{table_name.lower()}_{frequency.lower()}",
                url=url,
                body=body,
                content_type="application/json",
                root=root,
            )
            snapshots += 1
            with sqlite3.connect(root / "data" / "ultra.sqlite3") as db:
                _init_db(db)
                table_inserted += store_rows(
                    db,
                    rows,
                    snapshot_id=snapshot["snapshot_id"],
                    first_seen_utc=snapshot["ingested_at_utc"],
                    source_produced_utc=meta["source_produced_utc"],
                )
            table_rows += len(rows)
            time.sleep(pause_seconds)
        per_table[f"{table_name}/{frequency}"] = {
            "observations": table_rows,
            "inserted": table_inserted,
        }
        observation_count += table_rows
        inserted_total += table_inserted
    return {
        "years": f"{chunks[0].split(',')[0]}..{chunks[-1].split(',')[-1]}",
        "request_count": len(chunks) * len(tables),
        "series_count": len(tables),
        "snapshot_count": snapshots,
        "observation_count": observation_count,
        "rows_inserted": inserted_total,
        "tables": per_table,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backfill", action="store_true", help="request all years")
    args = parser.parse_args()
    print(json.dumps(collect(backfill=args.backfill), ensure_ascii=False, indent=2))
