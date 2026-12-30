"""FRED / ALFRED collector (stage 3A/3B): values with their revision history.

Two modes, both stored in table ``fred_observations``:

* ``vintages``: every revision of each observation (ALFRED real-time period
  1776-07-04..9999-12-31). This is what point-in-time lookups need (principle P4).
* ``latest``: the current values only. Rows are inserted when our archive first
  sees a new or changed value, so ``realtime_start`` then means "first seen by this
  archive", not the official release date.

Honesty rules (P2): ``realtime_start`` is a DATE from FRED, never a release
timestamp, so ``published_at_utc`` stays NULL. Missing values ("." in FRED) are kept
with ``value_numeric = NULL``. Nothing is inferred or filled in.

The API key is read from the environment or ``ultra/.env`` and is stripped from the
stored snapshot URL by ``tools.snapshot.redact_url``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from engine.config import load_config
from engine.env import require_secret
from tools.snapshot import ROOT, save_snapshot

SOURCE_ID = "fred_alfred"
ENDPOINT = "https://api.stlouisfed.org/fred/series/observations"
MAX_PAGE_LIMIT = 100_000  # documented maximum for series/observations
VINTAGE_START = "1776-07-04"  # documented earliest real-time date
VINTAGE_END = "9999-12-31"  # documented latest real-time date
MODES = ("vintages", "latest")


def build_url(
    series_id: str,
    api_key: str,
    *,
    mode: str,
    observation_start: str | None = None,
    offset: int = 0,
    limit: int = MAX_PAGE_LIMIT,
    endpoint: str = ENDPOINT,
) -> str:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if not 1 <= limit <= MAX_PAGE_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_LIMIT}")
    if offset < 0:
        raise ValueError("offset must not be negative")
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "offset": str(offset),
        "limit": str(limit),
        "sort_order": "asc",
    }
    if observation_start:
        params["observation_start"] = observation_start
    if mode == "vintages":
        params["realtime_start"] = VINTAGE_START
        params["realtime_end"] = VINTAGE_END
        params["output_type"] = "1"
    return f"{endpoint}?{urlencode(params)}"


def parse_response(
    body: bytes, series_id: str
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """Return ``(page_metadata, rows)``. API errors raise instead of becoming data."""
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("FRED response must be a JSON object")
    if "error_code" in payload:
        # Only the documented error fields are reported; the request URL is never included.
        raise ValueError(
            f"FRED request failed: {payload.get('error_code')} {payload.get('error_message', '')}"
        )
    items = payload.get("observations")
    if not isinstance(items, list):
        raise ValueError("FRED response has no observations list")
    rows = []
    for item in items:
        raw_value = str(item.get("value", ""))
        try:
            numeric = str(Decimal(raw_value))
        except InvalidOperation:
            numeric = None  # "." = value not available at that real-time period
        rows.append(
            {
                "series_id": series_id,
                "observation_date": str(item["date"]),
                "realtime_start": str(item["realtime_start"]),
                "realtime_end": str(item["realtime_end"]),
                "value_raw": raw_value,
                "value_numeric": numeric,
            }
        )
    meta = {
        "count": int(payload.get("count", len(rows))),
        "offset": int(payload.get("offset", 0)),
        "limit": int(payload.get("limit", MAX_PAGE_LIMIT)),
    }
    return meta, rows


def fetch_page(url: str, *, timeout: int = 60) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.stlouisfed.org":
        raise ValueError("FRED endpoint must be an HTTPS URL on api.stlouisfed.org")
    request = Request(url, headers={"User-Agent": "PLBT-ULTRA/0.3 (personal data archive)"})
    with urlopen(request, timeout=timeout) as response:
        return response.read()


def _init_db(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS fred_observations (
        id INTEGER PRIMARY KEY,
        snapshot_id INTEGER NOT NULL,
        series_id TEXT NOT NULL,
        observation_date TEXT NOT NULL,
        realtime_start TEXT NOT NULL,
        value_raw TEXT NOT NULL,
        value_numeric TEXT,
        mode TEXT NOT NULL,
        published_at_utc TEXT,
        ingested_at_utc TEXT NOT NULL,
        UNIQUE(series_id, observation_date, realtime_start)
    )""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_fred_series_date "
        "ON fred_observations(series_id, observation_date, realtime_start)"
    )


def store_rows(
    db: sqlite3.Connection,
    rows: list[dict[str, object]],
    *,
    snapshot_id: int,
    ingested_at_utc: str,
    mode: str,
) -> int:
    """Insert only new facts: a row is skipped when the value known at its
    ``realtime_start`` is identical. Returns the number of inserted rows."""
    inserted = 0
    for row in sorted(rows, key=lambda r: (r["observation_date"], r["realtime_start"])):
        previous = db.execute(
            "SELECT value_raw FROM fred_observations WHERE series_id=? AND observation_date=? "
            "AND realtime_start<=? ORDER BY realtime_start DESC LIMIT 1",
            (row["series_id"], row["observation_date"], row["realtime_start"]),
        ).fetchone()
        if previous is not None and previous[0] == row["value_raw"]:
            continue
        cursor = db.execute(
            """INSERT OR IGNORE INTO fred_observations(
                snapshot_id,series_id,observation_date,realtime_start,value_raw,
                value_numeric,mode,published_at_utc,ingested_at_utc
            ) VALUES(?,?,?,?,?,?,?,NULL,?)""",
            (
                snapshot_id,
                row["series_id"],
                row["observation_date"],
                row["realtime_start"],
                row["value_raw"],
                row["value_numeric"],
                mode,
                ingested_at_utc,
            ),
        )
        inserted += cursor.rowcount
    return inserted


def as_of_observations(
    db: sqlite3.Connection, series_id: str, as_of_date: str
) -> list[dict[str, object]]:
    """Values exactly as the archive knows them were visible on ``as_of_date`` (YYYY-MM-DD).

    Seed for the stage 11 ``as_of`` API. A value of ``None`` means FRED had the
    observation marked as unavailable at that time; it is not filled in.
    """
    cursor = db.execute(
        """SELECT o.observation_date, o.value_raw, o.value_numeric, o.realtime_start
           FROM fred_observations o
           WHERE o.series_id = ? AND o.realtime_start <= ?
             AND o.realtime_start = (
                 SELECT MAX(i.realtime_start) FROM fred_observations i
                 WHERE i.series_id = o.series_id AND i.observation_date = o.observation_date
                   AND i.realtime_start <= ?)
           ORDER BY o.observation_date""",
        (series_id, as_of_date, as_of_date),
    )
    return [
        {
            "observation_date": r[0],
            "value_raw": r[1],
            "value_numeric": r[2],
            "known_since": r[3],
        }
        for r in cursor
    ]


def configured_series(root: Path, mode: str) -> tuple[list[dict], str]:
    config = load_config(root / "config.yaml")
    source = next((item for item in config["sources"] if item.get("id") == SOURCE_ID), None)
    if source is None:
        raise ValueError(f"{SOURCE_ID} is not configured")
    if source.get("enabled") is False:
        raise RuntimeError(source.get("disabled_reason", "FRED collector is disabled"))
    key = "vintage_series" if mode == "vintages" else "latest_series"
    series = source.get(key, [])
    ids = [item["id"] for item in series]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{key} contains duplicate series ids")
    return series, source.get("endpoint", ENDPOINT)


def collect(
    *,
    mode: str,
    root: Path = ROOT,
    api_key: str | None = None,
    pause_seconds: float = 0.6,
) -> dict[str, object]:
    """Fetch every configured series of ``mode`` and archive raw pages + observations."""
    series_list, endpoint = configured_series(root, mode)
    key = api_key or require_secret("FRED_API_KEY", root)
    snapshots = 0
    observation_count = 0
    inserted_total = 0
    per_series: dict[str, dict[str, int]] = {}
    for item in series_list:
        series_id = item["id"]
        offset = 0
        series_rows = 0
        series_inserted = 0
        while True:
            url = build_url(
                series_id,
                key,
                mode=mode,
                observation_start=item.get("observation_start"),
                offset=offset,
                endpoint=endpoint,
            )
            body = fetch_page(url)
            meta, rows = parse_response(body, series_id)  # fail closed before storing
            snapshot = save_snapshot(
                source=f"fred_{series_id.lower()}",
                url=url,
                body=body,
                content_type="application/json",
                root=root,
            )
            snapshots += 1
            with sqlite3.connect(root / "data" / "ultra.sqlite3") as db:
                _init_db(db)
                series_inserted += store_rows(
                    db,
                    rows,
                    snapshot_id=snapshot["snapshot_id"],
                    ingested_at_utc=snapshot["ingested_at_utc"],
                    mode=mode,
                )
            series_rows += len(rows)
            offset += len(rows)
            if not rows or offset >= meta["count"]:
                break
            time.sleep(pause_seconds)
        per_series[series_id] = {"observations": series_rows, "inserted": series_inserted}
        observation_count += series_rows
        inserted_total += series_inserted
        time.sleep(pause_seconds)
    return {
        "mode": mode,
        "series_count": len(series_list),
        "snapshot_count": snapshots,
        "observation_count": observation_count,
        "rows_inserted": inserted_total,
        "series": per_series,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, required=True)
    args = parser.parse_args()
    print(json.dumps(collect(mode=args.mode), ensure_ascii=False, indent=2))
