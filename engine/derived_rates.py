"""Deterministic Treasury term-spread calculations with input provenance."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from tools.snapshot import ROOT

SPREADS = {
    "UST_2S10S": ("DGS2", "DGS10"),
    "UST_3M10Y": ("DGS3MO", "DGS10"),
}


def build_derived_rates(root: Path = ROOT) -> dict[str, int]:
    database = root / "data" / "ultra.sqlite3"
    if not database.exists():
        return {name: 0 for name in SPREADS}
    inserted = {name: 0 for name in SPREADS}
    calculated_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    with sqlite3.connect(database) as db:
        db.row_factory = sqlite3.Row
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"observations", "snapshots"}.issubset(tables):
            return inserted
        observations = db.execute(
            """SELECT o.series_id, o.period_code, o.value_numeric, o.snapshot_id,
                      o.ingested_at_utc, s.sha256
               FROM observations AS o JOIN snapshots AS s ON s.id=o.snapshot_id
               WHERE s.source='treasury_nominal'
                 AND o.series_id IN ('DGS3MO','DGS2','DGS10')
               ORDER BY o.ingested_at_utc DESC, o.id DESC"""
        ).fetchall()
        latest: dict[str, dict[str, sqlite3.Row]] = {}
        for row in observations:
            latest.setdefault(row["series_id"], {}).setdefault(row["period_code"], row)

        db.execute("""CREATE TABLE IF NOT EXISTS derived_rates (
            id INTEGER PRIMARY KEY,
            series_id TEXT NOT NULL,
            period_date TEXT NOT NULL,
            value_numeric TEXT NOT NULL,
            unit TEXT NOT NULL,
            formula TEXT NOT NULL,
            input_snapshot_ids_json TEXT NOT NULL,
            input_hashes_json TEXT NOT NULL,
            calculated_at_utc TEXT NOT NULL,
            UNIQUE(series_id, period_date, input_hashes_json)
        )""")
        for spread, (left_series, right_series) in SPREADS.items():
            common_dates = latest.get(left_series, {}).keys() & latest.get(right_series, {}).keys()
            for date in sorted(common_dates):
                left = latest[left_series][date]
                right = latest[right_series][date]
                value = Decimal(right["value_numeric"]) - Decimal(left["value_numeric"])
                input_ids = [left["snapshot_id"], right["snapshot_id"]]
                input_hashes = [left["sha256"], right["sha256"]]
                cursor = db.execute(
                    """INSERT OR IGNORE INTO derived_rates(
                        series_id,period_date,value_numeric,unit,formula,
                        input_snapshot_ids_json,input_hashes_json,calculated_at_utc
                    ) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        spread,
                        date,
                        str(value),
                        "percentage_points",
                        f"{right_series} - {left_series}",
                        json.dumps(input_ids),
                        json.dumps(input_hashes),
                        calculated_at,
                    ),
                )
                inserted[spread] += cursor.rowcount
    return inserted
