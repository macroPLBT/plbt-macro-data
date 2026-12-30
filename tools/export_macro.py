"""Export the latest verified observations for the PLBT macro panel."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from tools.chair_history import link_speeches
from tools.central_bank_schedule import upcoming
from tools.policy_histories import attach_histories
from tools.policy_fx_factors import policy_fx_factors
from tools.boj_policy_factors import policy_factors as boj_policy_factors
from tools.boe_policy_factors import policy_factors as boe_policy_factors
from tools.ecb_policy_factors import policy_factors as ecb_policy_factors
from tools.macro_history_quality import SERIES as HISTORY_SERIES, audit_history
from tools.macro_regimes import (
    financial_stress_regime,
    growth_inflation_regime,
    liquidity_regime,
    risk_market_inputs,
    rate_cycle,
)
from tools.policy_rate_comparison import compare_policy_rates

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "BLS": "https://api.bls.gov/publicAPI/v1/timeseries/data/",
    "Treasury": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates",
    "NY Fed": "https://markets.newyorkfed.org/",
    "Federal Reserve": "https://www.federalreserve.gov/",
    "FRED": "https://fred.stlouisfed.org/",
}


def _row(db: sqlite3.Connection, table: str, series_id: str) -> dict[str, Any] | None:
    if table == "observations":
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'").fetchone():
            return None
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
                    "checked_at": row["ingested_at_utc"], "source": row["source"]}
    if table == "fred_observations":
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fred_observations'").fetchone():
            return None
        row = db.execute(
            "SELECT f.value_numeric,f.observation_date,f.ingested_at_utc,s.source "
            "FROM fred_observations f JOIN snapshots s ON s.id=f.snapshot_id "
            "WHERE f.series_id=? AND f.value_numeric IS NOT NULL "
            "ORDER BY f.observation_date DESC,f.realtime_start DESC,f.id DESC LIMIT 1",
            (series_id,),
        ).fetchone()
        if row:
            return {"value": row["value_numeric"], "as_of": row["observation_date"],
                    "checked_at": row["ingested_at_utc"], "source": row["source"]}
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
            "checked_at": row["calculated_at_utc"], "source": "Treasury"}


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
    if series_id in {"A191RL1Q225SBEA", "DTWEXBGS"}:
        source = "BEA" if series_id == "A191RL1Q225SBEA" else "Federal Reserve"
        source_url = f"https://fred.stlouisfed.org/series/{series_id}"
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
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'").fetchone():
        return {"id": series_id, "label": label, "value": None, "unit": "% г/г",
                "status": "Нет данных", "source": "Нет данных"}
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
    checked = rows[0]["ingested_at_utc"]
    checked_at = datetime.fromisoformat(checked.replace("Z", "+00:00"))
    age = (datetime.now(UTC) - checked_at).days
    return {"id": series_id, "label": label,
            "value": round((current_value / prior_value - 1) * 100, 2), "unit": "% г/г",
            "as_of": newest_date.isoformat(), "checked_at": checked,
            "source": "BLS", "source_url": SOURCES["BLS"],
            "status": "устарело" if age > 45 else "актуально"}


def _fed_policy_metrics(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """Export target bounds and the last observed change from official FRED series."""
    missing_range = {
        "id": "FED_POLICY_TARGET_RANGE", "label": "Целевой диапазон ставки ФРС",
        "value": None, "unit": "%", "status": "Нет данных", "source": "Нет данных",
    }
    missing_change = {
        "id": "FED_POLICY_LAST_CHANGE", "label": "Последнее изменение диапазона ФРС",
        "value": None, "unit": "", "status": "Нет данных", "source": "Нет данных",
    }
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fred_observations'"
    ).fetchone()
    if not exists:
        return [missing_range, missing_change]

    values: dict[str, dict[str, tuple[float, str]]] = {"DFEDTARL": {}, "DFEDTARU": {}}
    for series_id in values:
        rows = db.execute(
            "SELECT observation_date,value_numeric,ingested_at_utc FROM fred_observations "
            "WHERE series_id=? AND value_numeric IS NOT NULL "
            "ORDER BY observation_date,realtime_start,id",
            (series_id,),
        ).fetchall()
        for row in rows:
            values[series_id][row[0]] = (float(row[1]), row[2])

    common = sorted(set(values["DFEDTARL"]) & set(values["DFEDTARU"]))
    if not common:
        return [missing_range, missing_change]
    paired = [
        (day, values["DFEDTARL"][day][0], values["DFEDTARU"][day][0])
        for day in common
    ]
    latest_day, lower, upper = paired[-1]
    checked = max(values["DFEDTARL"][latest_day][1], values["DFEDTARU"][latest_day][1])
    age = (datetime.now(UTC) - datetime.fromisoformat(checked.replace("Z", "+00:00"))).days
    result = [{
        "id": "FED_POLICY_TARGET_RANGE", "label": "Целевой диапазон ставки ФРС",
        "value": f"{lower:.2f}–{upper:.2f}", "value_type": "text", "unit": "%", "as_of": latest_day,
        "checked_at": checked, "source": "Federal Reserve",
        "source_url": "https://fred.stlouisfed.org/series/DFEDTARL",
        "status": "устарело" if age > 7 else "актуально",
    }]

    last_change = None
    prior = None
    for day, low, high in paired:
        pair = (low, high)
        if prior is not None and pair != prior:
            last_change = (day, prior, pair)
        prior = pair
    if last_change is None:
        result.append(missing_change)
    else:
        day, before, after = last_change
        delta = ((after[0] + after[1]) - (before[0] + before[1])) / 2
        direction = "Повышение" if delta > 0 else "Снижение" if delta < 0 else "Изменение"
        change_checked = max(values["DFEDTARL"][day][1], values["DFEDTARU"][day][1])
        change_age = (datetime.now(UTC) - datetime.fromisoformat(change_checked.replace("Z", "+00:00"))).days
        result.append({
            "id": "FED_POLICY_LAST_CHANGE", "label": "Последнее изменение диапазона ФРС",
            "value": f"{direction} {abs(delta) * 100:.0f} б.п.", "value_type": "text", "unit": "", "as_of": day,
            "checked_at": change_checked, "source": "Federal Reserve",
            "source_url": "https://www.federalreserve.gov/monetarypolicy/openmarket.htm",
            "status": "устарело" if change_age > 365 else "актуально",
        })
    return result


def _fed_sep_projection_metrics(db: sqlite3.Connection) -> list[dict[str, Any]]:
    """Export the latest official FOMC median year-end rate projections (SEP)."""
    result: list[dict[str, Any]] = []
    table_exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fred_observations'"
    ).fetchone()
    for year in range(datetime.now(UTC).year, datetime.now(UTC).year + 4):
        metric_id = f"FED_SEP_MEDIAN_{year}"
        base = {
            "id": metric_id,
            "label": f"Медиана FOMC SEP на конец {year} года",
            "value": None,
            "unit": "%",
            "status": "Нет данных",
            "source": "Нет данных",
        }
        if not table_exists:
            result.append(base)
            continue
        row = db.execute(
            "SELECT observation_date,value_numeric,realtime_start,ingested_at_utc "
            "FROM fred_observations WHERE series_id='FEDTARMD' AND value_numeric IS NOT NULL "
            "AND observation_date LIKE ? ORDER BY realtime_start DESC,id DESC LIMIT 1",
            (f"{year}-%",),
        ).fetchone()
        if not row:
            result.append(base)
            continue
        checked = row["ingested_at_utc"]
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(checked.replace("Z", "+00:00"))).days
        except (ValueError, AttributeError):
            age = 181
        result.append({
            **base,
            "value": float(row["value_numeric"]),
            "as_of": row["realtime_start"],
            "checked_at": checked,
            "source": "Federal Reserve",
            "source_url": "https://fred.stlouisfed.org/series/FEDTARMD",
            "status": "устарело" if age > 180 else "актуально",
        })
    return result


def _fred_history(db: sqlite3.Connection, series: str) -> list[tuple[str, float]]:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fred_observations'").fetchone():
        return []
    rows = db.execute(
        "SELECT observation_date,value_numeric FROM fred_observations WHERE series_id=? "
        "AND value_numeric IS NOT NULL ORDER BY observation_date DESC,realtime_start DESC,id DESC",
        (series,),
    )
    values = {}
    for day, value in rows:
        if day not in values:
            values[day] = float(value)
    return list(values.items())


def _pce_yoy_metric(db: sqlite3.Connection) -> dict[str, Any]:
    history = _fred_history(db, "PCEPI")
    base = {"id": "PCE_YOY", "label": "Инфляция PCE, год к году", "unit": "%",
            "value": None, "status": "Нет данных", "source": "Нет данных"}
    if not history:
        return base
    day, value = history[0]
    current = date.fromisoformat(day)
    prior = next((v for d, v in history if date.fromisoformat(d).year == current.year - 1
                  and date.fromisoformat(d).month == current.month), None)
    if prior is None or prior <= 0:
        return base
    return {**base, "value": round((value / prior - 1) * 100, 2),
            "as_of": day, "checked_at": datetime.now(UTC).isoformat(),
            "source": "BEA через FRED", "source_url": "https://fred.stlouisfed.org/series/PCEPI",
            "status": "устарело" if (datetime.now(UTC).date() - current).days > 75 else "актуально"}


def _reserve_history(db: sqlite3.Connection) -> list[tuple[str, float]]:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'").fetchone():
        return []
    rows = db.execute(
        "SELECT period_code,value_numeric FROM observations WHERE series_id='FED_RESERVE_BALANCES' "
        "AND value_numeric IS NOT NULL ORDER BY period_code DESC,id DESC"
    )
    values = {}
    for day, value in rows:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and day not in values:
            values[day] = float(value)
    return list(values.items())


def _fed_policy_factors(db: sqlite3.Connection, metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Explain observable inputs without combining them into a rate forecast."""
    by_id = {metric["id"]: metric for metric in metrics}
    factors: list[dict[str, Any]] = []
    cpi = by_id.get("PCE_YOY", {})
    if cpi.get("value") is not None:
        gap = round(float(cpi["value"]) - 2.0, 2)
        tilt = "к более жёсткой политике" if gap > 0.25 else "к более мягкой политике" if gap < -0.25 else "без выраженного наклона"
        factors.append({
            "id": "inflation_gap", "label": "Инфляция PCE против цели 2%",
            "value": f"{float(cpi['value']):.2f}% г/г; отклонение {gap:+.2f} п.п.",
            "tilt": tilt,
            "explanation": "Годовое изменение PCE сравнивается с долгосрочной целью ФРС. Наклон отражает один фактор.",
            "as_of": cpi.get("as_of"), "source": "BEA через FRED",
            "source_url": cpi.get("source_url", "https://www.bls.gov/cpi/")
        })
    else:
        factors.append({"id":"inflation_gap","label":"Инфляция PCE против цели 2%","value":"Нет данных","tilt":"не оценён","explanation":"Нет сопоставимых значений PCE год к году.","source":"Нет данных"})

    labor = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'").fetchone()
    labor_rows = db.execute(
        "SELECT period_year,period_code,value_numeric FROM observations "
        "WHERE series_id='LNS14000000' AND value_numeric IS NOT NULL AND period_code GLOB 'M[01][0-9]' "
        "AND period_code<>'M13' ORDER BY period_year DESC,period_code DESC,id DESC"
    ).fetchall() if labor else []
    if len(labor_rows) >= 2:
        current = labor_rows[0]
        current_date = date(int(current[0]), int(current[1][1:]), 1)
        prior = next((row for row in labor_rows[1:] if
                      (current_date.year-int(row[0]))*12 + current_date.month-int(row[1][1:]) >= 3), None)
        if prior:
            delta = round(float(current[2])-float(prior[2]), 2)
            tilt = "к более мягкой политике" if delta >= 0.2 else "к более жёсткой политике" if delta <= -0.2 else "без выраженного наклона"
            factors.append({"id":"labor_trend","label":"Безработица: изменение за квартал",
                "value":f"{float(current[2]):.1f}% сейчас; {delta:+.2f} п.п. за 3+ месяца",
                "tilt":tilt,"explanation":"Рост безработицы означает охлаждение рынка труда; сравнение использует последнее наблюдение и доступное значение не моложе трёх месяцев.",
                "as_of":f"{current[0]}-{current[1][1:]}","source":"BLS",
                "source_url":"https://api.bls.gov/publicAPI/v1/timeseries/data/"})
        else:
            factors.append({"id":"labor_trend","label":"Безработица: изменение за квартал","value":"Нет сопоставимого значения за прошлый квартал","tilt":"не оценён","explanation":"Одного уровня безработицы недостаточно для оценки направления.","source":"BLS"})
    else:
        factors.append({"id":"labor_trend","label":"Безработица: изменение за квартал","value":"Нет данных","tilt":"не оценён","explanation":"Недостаточно месячных наблюдений.","source":"Нет данных"})

    target = by_id.get("FED_POLICY_TARGET_RANGE", {})
    core = by_id.get("CUSR0000SA0L1E", {})
    if target.get("value") and core.get("value") is not None:
        match = re.fullmatch(r"\s*([0-9.]+)[–-]([0-9.]+)\s*", str(target["value"]))
        if match:
            midpoint = (float(match.group(1))+float(match.group(2)))/2
            real_proxy = round(midpoint-float(core["value"]),2)
            factors.append({"id":"expost_real_policy_rate","label":"Простая ex-post реальная ставка",
                "value":f"{real_proxy:+.2f} п.п. (середина диапазона минус базовый CPI г/г)",
                "tilt":"не определён без оценки нейтральной ставки",
                "explanation":"Грубый backward-looking proxy; не является ожидаемой реальной ставкой и сам по себе не классифицирует политику как ограничительную.",
                "as_of":target.get("as_of"),"source":"Federal Reserve; BLS",
                "source_url":"https://fred.stlouisfed.org/series/DFEDTARL"})
    if not any(f["id"] == "expost_real_policy_rate" for f in factors):
        factors.append({"id":"expost_real_policy_rate","label":"Простая ex-post реальная ставка","value":"Нет данных","tilt":"не оценён","explanation":"Нужны действующий диапазон и базовый CPI.","source":"Нет данных"})

    growth = _fred_history(db, "A191RL1Q225SBEA")
    if growth:
        day, value = growth[0]
        previous = growth[1] if len(growth) > 1 else None
        comparison = f"; ранее {previous[1]:.2f}% ({previous[0]})" if previous else ""
        factors.append({
            "id": "growth", "label": "Рост реального ВВП США",
            "value": f"{value:.2f}% в годовом выражении{comparison}",
            "tilt": "не определён без оценки потенциального роста",
            "explanation": "Темп к предыдущему кварталу с пересчётом на год. Сильный спрос может поддерживать инфляцию, но один темп ВВП не определяет решение ФРС.",
            "as_of": day, "source": "BEA через FRED",
            "source_url": "https://fred.stlouisfed.org/series/A191RL1Q225SBEA",
        })
    else:
        factors.append({"id":"growth","label":"Рост экономики","value":"Нет данных","tilt":"не оценён","explanation":"Нет квартального темпа реального ВВП.","source":"Нет данных"})

    dollar = _fred_history(db, "DTWEXBGS")
    prior = None
    if dollar:
        current_day = date.fromisoformat(dollar[0][0])
        target_day = current_day - timedelta(days=90)
        prior = next((row for row in dollar if date.fromisoformat(row[0]) <= target_day), None)
        if prior and (target_day - date.fromisoformat(prior[0])).days > 10:
            prior = None
    if prior and prior[1] > 0 and dollar[0][1] > 0:
        change = (dollar[0][1] / prior[1] - 1) * 100
        factors.append({
            "id": "exchange_rate", "label": "Широкий индекс доллара США",
            "value": f"{dollar[0][1]:.2f}; {change:+.2f}% с {prior[0]}",
            "tilt": "зависит от переноса курса в цены",
            "explanation": "Укрепление доллара может снижать импортные цены и сдерживать спрос. Эффект зависит от причин изменения курса.",
            "as_of": dollar[0][0], "source": "Federal Reserve через FRED",
            "source_url": "https://fred.stlouisfed.org/series/DTWEXBGS",
        })
    else:
        factors.append({"id":"exchange_rate","label":"Широкий индекс доллара США","value":"Нет сопоставимых данных за 90 дней","tilt":"не оценён","explanation":"Для изменения курса нужны два наблюдения с сопоставимыми датами.","source":"Нет данных"})
    return factors


def _fomc_communications() -> dict[str, Any] | None:
    path = ROOT / "data" / "fomc_communications.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    statements = sorted(data.get("statements", []), key=lambda s: s["date"])
    if len(statements) < 2:
        return None
    previous, current = statements[-2:]
    labels = {"activity": "Экономическая активность", "labor": "Рынок труда",
              "inflation": "Инфляция", "guidance": "Указания по политике"}
    comparison = []
    for key, label in labels.items():
        before = previous.get("topics", {}).get(key)
        after = current.get("topics", {}).get(key)
        if before and after:
            comparison.append({"topic": label, "previous": before, "current": after,
                               "changed": before != after})
    before = previous.get("guidance_excerpt", "").split()
    after = current.get("guidance_excerpt", "").split()
    excerpt_diff = []
    if before and after:
        for operation, i, j, k, l in SequenceMatcher(None, before, after).get_opcodes():
            if operation != "equal":
                excerpt_diff.append({"removed": " ".join(before[i:j]),
                                     "added": " ".join(after[k:l])})
    sep_path = ROOT / "data" / "fomc_sep.json"
    sep = json.loads(sep_path.read_text(encoding="utf-8")) if sep_path.exists() else None
    minutes_path = ROOT / "data" / "fomc_minutes.json"
    minutes = json.loads(minutes_path.read_text(encoding="utf-8")) if minutes_path.exists() else None
    curated_minutes = data.get("minutes") or {}
    if minutes and minutes.get("meeting_date") == curated_minutes.get("meeting_date"):
        minutes["summary"] = curated_minutes.get("summary", [])
    signals_path = ROOT / "data" / "fomc_statement_signals.json"
    signals = json.loads(signals_path.read_text(encoding="utf-8")) if signals_path.exists() else None
    verified = _verified_chair()
    chair = data.get("chair") or {}
    if verified:
        chair = {**(chair if chair.get("name") == verified.get("name") else {}), **verified}
    return {"verified_on": data.get("verified_on"), "verification": "curated",
            "chair": chair, "previous": previous, "current": current,
            "comparison": comparison, "minutes": minutes or curated_minutes,
            "sep_comparison": sep or data.get("sep_comparison"), "excerpt_diff": excerpt_diff,
            "statement_signals": signals}


def _ecb_rates() -> dict | None:
    path = ROOT / "data" / "ecb_rates.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _bis_rates() -> dict | None:
    path = ROOT / "data" / "bis_rates.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _central_bank_schedule() -> list[dict]:
    path = ROOT / "data" / "central_bank_schedule.json"
    if not path.exists():
        return []
    return upcoming(json.loads(path.read_text(encoding="utf-8")), datetime.now(UTC).date())


def _central_bank_policy() -> dict | None:
    path = ROOT / "data" / "central_bank_policy.json"
    if not path.exists():
        return None
    policy = json.loads(path.read_text(encoding="utf-8"))
    survey_path = ROOT / "data" / "boe_policy_expectations.json"
    if survey_path.exists():
        survey = json.loads(survey_path.read_text(encoding="utf-8"))
        today = datetime.now(UTC).date()
        future = [point for point in survey.get("points", [])
                  if date.fromisoformat(point["meeting_date"]) >= today]
        boe = next((bank for bank in policy["banks"] if bank.get("id") == "BoE"), None)
        if future and boe:
            path_text = ", ".join(f"{point['meeting_date']}: {point['median']:g}%"
                                   for point in future[:4])
            next_point = future[0]
            boe["expectation_as_of"] = survey.get("published_on")
            boe["expectation"] = (
                f"Опрос участников рынка: медиана после заседания {next_point['meeting_date']} "
                f"{next_point['median']:g}% (p25–p75 {next_point['p25']:g}–{next_point['p75']:g}%, "
                f"ответов {next_point['responses']})."
            )
            boe["expectation_source"] = survey["source_url"]
            boe["trajectory"] = f"Медианный опросный путь: {path_text}. Это не решение MPC."
            boe["trajectory_source"] = survey["source_url"]
    ecb_survey_path = ROOT / "data" / "ecb_policy_expectations.json"
    schedule_path = ROOT / "data" / "central_bank_schedule.json"
    if ecb_survey_path.exists() and schedule_path.exists():
        survey = json.loads(ecb_survey_path.read_text(encoding="utf-8"))
        schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
        today = datetime.now(UTC).date()
        meeting = next((entry for entry in upcoming(schedule, today)
                        if entry.get("bank") == "ECB" and entry.get("date")), None)
        ecb = next((bank for bank in policy["banks"] if bank.get("id") == "ECB"), None)
        if meeting and ecb:
            target_month = meeting["date"][:7]
            future = [point for point in survey.get("points", [])
                      if re.fullmatch(r"[A-Za-z]{3}-\d{4}", point["period"])
                      and _ecb_period_month(point["period"]) >= target_month]
            first = next((point for point in future
                          if _ecb_period_month(point["period"]) == target_month), None)
            if first:
                path_text = ", ".join(f"{point['period']}: {point['median']:g}%"
                                       for point in future[:4])
                ecb["expectation_as_of"] = survey.get("published_on")
                ecb["expectation"] = (
                    f"Опрос SMA: медиана депозитной ставки после заседания {meeting['date']} "
                    f"{first['median']:g}% (p25–p75 {first['p25']:g}–{first['p75']:g}%, "
                    f"ответов {first['responses']})."
                )
                ecb["expectation_source"] = survey["source_url"]
                ecb["trajectory"] = f"Медианный опросный путь: {path_text}. Это не решение ЕЦБ."
                ecb["trajectory_source"] = survey["source_url"]
    return policy


def _central_bank_statement_diffs() -> dict | None:
    path = ROOT / "data" / "central_bank_statement_diffs.json"
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else None


def _central_bank_heads() -> dict | None:
    path = ROOT / "data" / "central_bank_heads.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _ecb_period_month(period: str) -> str:
    month_names = {name: index for index, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )}
    month, year = period.split("-")
    return f"{int(year):04d}-{month_names[month]:02d}"


def _eurostat_ea() -> dict | None:
    path = ROOT / "data" / "eurostat_ea.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _japan_labour() -> dict | None:
    path = ROOT / "data" / "japan_labour.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _japan_cpi() -> dict | None:
    path = ROOT / "data" / "japan_cpi.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _japan_gdp() -> dict | None:
    path = ROOT / "data" / "japan_gdp.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _ons_uk() -> dict | None:
    path = ROOT / "data" / "ons_uk.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _fomc_survey(metrics: list[dict[str, Any]], reference: date | None = None) -> dict | None:
    path = ROOT / "data" / "fomc_survey.json"
    schedule_path = ROOT / "data" / "fomc_schedule.json"
    if not path.exists() or not schedule_path.exists():
        return None
    survey = json.loads(path.read_text(encoding="utf-8"))
    schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
    reference = reference or datetime.now(UTC).date()
    meeting = next((m["end"] for m in sorted(schedule["meetings"], key=lambda m: m["end"])
                    if m.get("rate_decision", True) and date.fromisoformat(m["end"]) >= reference), None)
    point = next((p for p in survey["points"] if p["date"] == meeting), None)
    last_change = next((m.get("as_of") for m in metrics
                        if m["id"] == "FED_POLICY_LAST_CHANGE"), None)
    return {"survey_date": survey["survey_date"], "due_date": survey["due_date"],
            "source_url": survey["source_url"], "meeting": meeting, "point": point,
            "superseded": bool(last_change and last_change > survey["due_date"])}


def _chair_history() -> dict | None:
    path = ROOT / "data" / "chair_speech_history.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    chair = _verified_chair()
    if not chair or data.get("chair_name") != chair.get("name"):
        return None
    return {"verified_on": data["verified_on"], **link_speeches(data["speeches"], data["decisions"])}


def _verified_chair() -> dict | None:
    path = ROOT / "data" / "fed_chair.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _fx_reference() -> dict | None:
    path = ROOT / "data" / "fx_reference.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {**data, "observations": data["observations"][-30:]}


def _next_fomc_metric(reference: date | None = None) -> dict[str, Any]:
    schedule_path = ROOT / "data" / "fomc_schedule.json"
    missing = {
        "id": "FOMC_NEXT_MEETING", "label": "Следующее заседание FOMC",
        "value": None, "unit": "", "status": "Нет данных", "source": "Нет данных",
    }
    if not schedule_path.exists():
        return missing
    schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
    reference = reference or datetime.now(UTC).date()
    meetings = sorted(schedule.get("meetings", []), key=lambda item: item["start"])
    meeting = next(
        (item for item in meetings if date.fromisoformat(item["end"]) >= reference), None
    )
    if meeting is None:
        return {**missing, "source": "Federal Reserve", "source_url": schedule.get("source"),
                "as_of": schedule.get("last_verified_on")}
    start = date.fromisoformat(meeting["start"])
    end = date.fromisoformat(meeting["end"])
    months = ("января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря")
    value = f"{start.day}–{end.day} {months[start.month - 1]} {start.year}"
    if not meeting.get("rate_decision", True):
        value += " · без решения по ставке"
    return {
        "id": "FOMC_NEXT_MEETING", "label": "Следующее заседание FOMC",
        "value": value, "value_type": "text", "unit": "", "as_of": schedule.get("last_verified_on"),
        "checked_at": datetime.now(UTC).isoformat(), "source": "Federal Reserve",
        "source_url": schedule.get("source"), "status": "предварительно",
    }


def build(db_path: Path) -> dict[str, Any]:
    with closing(sqlite3.connect(db_path)) as connection, connection:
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
            ("A191RL1Q225SBEA", "Рост реального ВВП США", "% годовых", "fred_observations", 120),
            ("DTWEXBGS", "Широкий индекс доллара США", "индекс", "fred_observations", 14),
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
        metrics.extend(_fed_policy_metrics(connection))
        metrics.extend(_fed_sep_projection_metrics(connection))
        metrics.append(_pce_yoy_metric(connection))
        policy_factors = _fed_policy_factors(connection, metrics)
        regimes = growth_inflation_regime(_fred_history(connection, "A191RL1Q225SBEA"),
                                           _fred_history(connection, "PCEPI"))
        regimes["liquidity"] = liquidity_regime(_reserve_history(connection))
        regimes["rates"] = rate_cycle(_fred_history(connection, "DFEDTARU"))
        regimes["risk"] = financial_stress_regime(_fred_history(connection, "STLFSI4"),
                                                 _fred_history(connection, "DTWEXBGS"))
        regimes["risk_inputs"] = risk_market_inputs({
            series: _fred_history(connection, series)
            for series in ("VIXCLS", "BAMLH0A0HYM2", "BAMLC0A0CM", "NFCI")
        }, datetime.now(UTC).date())
        history_quality = [audit_history(s, _fred_history(connection, s)) for s in HISTORY_SERIES]
    metrics.append(_next_fomc_metric())
    policy_factors.extend(ecb_policy_factors(_eurostat_ea(), _ecb_rates(), datetime.now(UTC).date()))
    policy_factors.extend(boe_policy_factors(_ons_uk(), _bis_rates(), datetime.now(UTC).date()))
    policy_factors.extend(boj_policy_factors(_japan_gdp(), datetime.now(UTC).date(),
                                             _japan_cpi(), _japan_labour(), _bis_rates()))
    policy_factors.extend(policy_fx_factors(_fx_reference(), datetime.now(UTC).date()))
    policy_factors = attach_histories(policy_factors, _eurostat_ea(), _ons_uk(),
                                     _japan_cpi(), _japan_labour(), _japan_gdp())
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
            "metrics": metrics, "sources": list(source_health.values()),
            "policy_factors": policy_factors, "fomc_communications": _fomc_communications(),
              "market_regimes": regimes, "fomc_survey": _fomc_survey(metrics), "ecb_rates": _ecb_rates(),
              "bis_rates": _bis_rates(),
              "central_bank_schedule": _central_bank_schedule(),
              "central_bank_policy": _central_bank_policy(),
              "central_bank_heads": _central_bank_heads(),
              "central_bank_statement_diffs": _central_bank_statement_diffs(),
              "policy_rate_comparison": compare_policy_rates(metrics, _ecb_rates(), _bis_rates()),
            "chair_history": _chair_history(), "fx_reference": _fx_reference(),
            "history_quality": history_quality}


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
