"""Export the latest verified observations for the PLBT macro panel."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "BLS": "https://api.bls.gov/publicAPI/v1/timeseries/data/",
    "Treasury": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates",
    "NY Fed": "https://markets.newyorkfed.org/",
    "Federal Reserve": "https://www.federalreserve.gov/",
}


def _latest_checked(db: sqlite3.Connection, snapshot_source: str) -> str | None:
    row = db.execute(
        "SELECT MAX(ingested_at_utc) FROM snapshots WHERE source=?", (snapshot_source,)
    ).fetchone()
    return row[0] if row and row[0] else None


def _row(db: sqlite3.Connection, table: str, series_id: str) -> dict[str, Any] | None:
    if table == "observations":
        row = db.execute(
            "SELECT o.value_numeric,o.period_year,o.period_code,o.ingested_at_utc,s.source "
            "FROM observations o JOIN snapshots s ON s.id=o.snapshot_id "
            "WHERE o.series_id=? AND o.value_numeric IS NOT NULL "
            "ORDER BY o.period_year DESC,o.period_code DESC,o.id DESC LIMIT 1",
            (series_id,),
        ).fetchone()
        if row:
            code = row["period_code"]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", code):
                period = code
            elif re.fullmatch(r"M\d{2}", code):
                period = f"{row['period_year']}-{code[1:]}"
            else:
                period = f"{row['period_year']}-{code}"
            return {"value": row["value_numeric"], "as_of": period,
                    "checked_at": _latest_checked(db, row["source"]) or row["ingested_at_utc"],
                    "source": row["source"]}
    if table == "fred_observations":
        row = db.execute(
            "SELECT f.value_numeric,f.observation_date,f.ingested_at_utc,s.source "
            "FROM fred_observations f JOIN snapshots s ON s.id=f.snapshot_id "
            "WHERE f.series_id=? AND f.value_numeric IS NOT NULL "
            "ORDER BY f.observation_date DESC,f.realtime_start DESC,f.id DESC LIMIT 1",
            (series_id,),
        ).fetchone()
        if row:
            return {"value": row["value_numeric"], "as_of": row["observation_date"],
                    "checked_at": _latest_checked(db, row["source"]) or row["ingested_at_utc"],
                    "source": row["source"]}
    return None


def _derived(db: sqlite3.Connection, series_id: str) -> dict[str, Any] | None:
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='derived_rates'"
    ).fetchone():
        return None
    row = db.execute(
        "SELECT value_numeric,period_date,calculated_at_utc FROM derived_rates "
        "WHERE series_id=? ORDER BY period_date DESC,id DESC LIMIT 1", (series_id,)
    ).fetchone()
    if not row:
        return None
    return {"value": row["value_numeric"], "as_of": row["period_date"],
            "checked_at": _latest_checked(db, "treasury_nominal") or row["calculated_at_utc"],
            "source": "Treasury"}


def _metric(db: sqlite3.Connection, series_id: str, label: str, unit: str,
            table: str = "observations", stale_days: int = 7) -> dict[str, Any]:
    item = _derived(db, series_id) if table == "derived_rates" else _row(db, table, series_id)
    if not item:
        return {"id": series_id, "label": label, "value": None, "unit": unit,
                "status": "Нет данных", "source": "Нет данных"}
    source = item["source"]
    source_url = SOURCES.get(source, "")
    source = {"bls_public_api_v1": "BLS", "bls_v1": "BLS", "fred_alfred": "FRED",
              "treasury_nominal_yield_curve": "Treasury",
              "treasury_real_yield_curve": "Treasury", "nyfed_reference_rates": "NY Fed",
              "fed_iorb": "Federal Reserve", "fed_h41": "Federal Reserve"}.get(source, source)
    if source.startswith("fred_"):
        source = "FRED"
    elif source.startswith("nyfed_"):
        source = "NY Fed"
    elif source == "treasury_nominal" or source == "treasury_real":
        source = "Treasury"
    if series_id == "STLFSI4":
        source = "Federal Reserve Bank of St. Louis"
        source_url = "https://fred.stlouisfed.org/series/STLFSI4"
    checked = item["checked_at"]
    try:
        checked_at = datetime.fromisoformat(checked.replace("Z", "+00:00"))
        age = (datetime.now(UTC) - checked_at).days
    except (ValueError, AttributeError):
        age = stale_days + 1
    return {"id": series_id, "label": label, "value": item["value"], "unit": unit,
            "as_of": item["as_of"], "checked_at": checked,
            "source": source, "source_url": source_url or SOURCES.get(source, ""),
            "status": "устарело" if age > stale_days else "актуально"}


def _bls_yoy(db: sqlite3.Connection, series_id: str, label: str) -> dict[str, Any]:
    rows = db.execute(
        "SELECT o.period_year,o.period_code,o.value_numeric,o.ingested_at_utc,s.source "
        "FROM observations o JOIN snapshots s ON s.id=o.snapshot_id "
        "WHERE o.series_id=? AND o.value_numeric IS NOT NULL AND o.period_code LIKE 'M%' "
        "ORDER BY o.period_year DESC,o.period_code DESC,o.id DESC", (series_id,)
    ).fetchall()
    if not rows:
        return {"id": series_id, "label": label, "value": None, "unit": "% г/г",
                "status": "Нет данных", "source": "Нет данных"}
    newest_date = date(int(rows[0]["period_year"]), int(rows[0]["period_code"][1:]), 1)
    target = newest_date - timedelta(days=365)
    prior = next((r for r in rows if date(int(r["period_year"]), int(r["period_code"][1:]), 1)
                  <= target), None)
    if prior is None or float(prior["value_numeric"]) == 0:
        return {"id": series_id, "label": label, "value": None, "unit": "% г/г",
                "status": "Нет данных", "source": "BLS", "as_of": newest_date.isoformat()}
    current_value = float(rows[0]["value_numeric"])
    prior_value = float(prior["value_numeric"])
    checked = _latest_checked(db, rows[0]["source"]) or rows[0]["ingested_at_utc"]
    checked_at = datetime.fromisoformat(checked.replace("Z", "+00:00"))
    age = (datetime.now(UTC) - checked_at).days
    return {"id": series_id, "label": label,
            "value": round((current_value / prior_value - 1) * 100, 2), "unit": "% г/г",
            "as_of": newest_date.isoformat(), "checked_at": checked,
            "source": "BLS", "source_url": SOURCES["BLS"],
            "status": "устарело" if age > 45 else "актуально"}


def build(db_path: Path) -> dict[str, Any]:
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        specs = [
            ("FED_IORB", "Ставка IORB", "%", "observations", 7),
            ("SOFR", "SOFR", "%", "observations", 7),
            ("DGS10", "Доходность США 10 лет", "%", "observations", 7),
            ("DGS2", "Доходность США 2 года", "%", "observations", 7),
            ("UST_2S10S", "Спред 10Y–2Y", "п.п.", "derived_rates", 7),
            ("DFII10", "Реальная доходность 10 лет", "%", "observations", 7),
            ("CUSR0000SA0", "ИПЦ, год к году", "%", "bls_yoy", 45),
            ("CUSR0000SA0L1E", "Базовый ИПЦ, год к году", "%", "bls_yoy", 45),
            ("LNS14000000", "Безработица США", "%", "observations", 45),
            ("CES0000000001", "Занятость вне сельского хозяйства", "тыс. человек",
             "observations", 45),
            ("STLFSI4", "Стресс финансовых рынков", "индекс", "fred_observations", 14),
            ("FED_RESERVE_BALANCES", "Резервы банков ФРС", "млн USD", "observations", 14),
            ("FED_TREASURY_CASH_HOLDINGS", "Счёт Казначейства в ФРС", "млн USD",
             "observations", 14),
            ("FED_REVERSE_REPO_TOTAL", "Обратное РЕПО ФРС", "млн USD", "observations", 14),
            ("FED_TOTAL_ASSETS", "Активы ФРС", "млн USD", "observations", 14),
        ]
        metrics = [
            ({"id": spec[0], "label": spec[1], "value": None, "unit": spec[2],
              "status": "Нет данных", "source": "Нет данных"}
             if spec[3] == "unavailable" else
             _bls_yoy(connection, spec[0], spec[1]) if spec[3] == "bls_yoy" else
             _metric(connection, *spec))
            for spec in specs
        ]
    source_health: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        source = metric.get("source")
        if not source or source == "Нет данных":
            continue
        entry = source_health.setdefault(source, {"source": source, "metrics": 0,
                                                   "stale": 0, "latest_checked_at": None})
        entry["metrics"] += 1
        entry["stale"] += int(metric.get("status") == "устарело")
        checked = metric.get("checked_at")
        if checked and (entry["latest_checked_at"] is None or checked > entry["latest_checked_at"]):
            entry["latest_checked_at"] = checked
    for entry in source_health.values():
        entry["status"] = "устарело" if entry["stale"] else "актуально"
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(),
            "metrics": metrics, "sources": list(source_health.values())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database", type=Path, default=ROOT / "data" / "ultra.sqlite3")
    args = parser.parse_args()
    result = build(args.database)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Exported {len(result['metrics'])} macro metrics to {args.output}")


if __name__ == "__main__":
    main()
