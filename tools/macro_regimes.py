"""Descriptive US growth/inflation regimes from revised quarterly observations.

These are live descriptive estimates, not point-in-time backtest signals.
"""
from datetime import date, timedelta
from itertools import pairwise


def _advance(state: str | None, pending: str | None, count: int,
             value: float, lower: float, upper: float) -> tuple[str | None, str | None, int]:
    candidate = "low" if value < lower else "high" if value > upper else None
    if candidate is None or candidate == state:
        return state, None, 0
    count = count + 1 if candidate == pending else 1
    return (candidate, None, 0) if count >= 2 else (state, candidate, count)


def growth_inflation_regime(gdp: list[tuple[str, float]], pce: list[tuple[str, float]]) -> dict:
    """Use quarter-end PCE YoY and annualized real GDP growth, with two-quarter confirmation."""
    prices = {date.fromisoformat(day): value for day, value in pce if value > 0}
    quarters = []
    for day, growth in sorted(gdp):
        quarter = date.fromisoformat(day)
        if quarter.month not in (1, 4, 7, 10):
            continue
        end_month = quarter.month + 2
        end = date(quarter.year, end_month, 1)
        previous = date(quarter.year - 1, end_month, 1)
        if end not in prices or previous not in prices:
            continue
        inflation = (prices[end] / prices[previous] - 1) * 100
        quarters.append((quarter, growth, round(inflation, 4)))
    growth_state = inflation_state = gp = ip = None
    gc = ic = 0
    last = None
    history = []
    for quarter, growth, inflation in quarters:
        index = quarter.year * 4 + (quarter.month - 1) // 3
        if last is not None and index != last + 1:
            growth_state = inflation_state = gp = ip = None
            gc = ic = 0
        growth_state, gp, gc = _advance(growth_state, gp, gc, growth, 1.5, 2.5)
        inflation_state, ip, ic = _advance(inflation_state, ip, ic, inflation, 1.75, 2.25)
        history.append({"quarter": f"{quarter.year} Q{(quarter.month - 1) // 3 + 1}",
                        "growth": round(growth, 2), "pce_yoy": round(inflation, 2),
                        "growth_state": growth_state, "inflation_state": inflation_state})
        last = index
    return {"history": history[-8:], "method": "two_quarter_hysteresis",
            "growth_band": [1.5, 2.5], "inflation_band": [1.75, 2.25],
            "sources": ["https://fred.stlouisfed.org/series/A191RL1Q225SBEA",
                        "https://fred.stlouisfed.org/series/PCEPI"]}


def liquidity_regime(reserves: list[tuple[str, float]]) -> dict | None:
    """Four-week change in reserve balances, confirmed across two weekly observations."""
    rows = sorted((date.fromisoformat(d), v) for d, v in reserves if v > 0)
    state = pending = None
    count = 0
    latest = None
    for i in range(4, len(rows)):
        window = rows[i-4:i+1]
        if any(not 5 <= (b[0] - a[0]).days <= 9 for a, b in pairwise(window)):
            state = pending = None
            count = 0
            latest = None
            continue
        change = (window[-1][1] / window[0][1] - 1) * 100
        state, pending, count = _advance(state, pending, count, change, -1, 1)
        latest = {"as_of": window[-1][0].isoformat(), "from": window[0][0].isoformat(),
                  "change_pct": round(change, 2), "state": state}
    if latest is None:
        return None
    return {**latest, "source_url": "https://www.federalreserve.gov/releases/h41/",
            "method": "four_week_reserves_two_week_confirmation"}


def rate_cycle(target: list[tuple[str, float]]) -> dict | None:
    """Describe net target-rate movement over 90 days from observed upper bounds."""
    rows = sorted((date.fromisoformat(d), v) for d, v in target)
    if not rows:
        return None
    day, value = rows[-1]
    cutoff = day - timedelta(days=90)
    prior = next((r for r in reversed(rows) if r[0] <= cutoff), None)
    if not prior or (cutoff - prior[0]).days > 7:
        return None
    delta = round((value - prior[1]) * 100, 2)
    window = [prior] + [r for r in rows if r[0] > prior[0]]
    moves = [b[1] - a[1] for a, b in pairwise(window) if b[1] != a[1]]
    direction = ("mixed" if any(v > 0 for v in moves) and any(v < 0 for v in moves)
                 else "hiking" if moves and moves[-1] > 0
                 else "cutting" if moves and moves[-1] < 0 else "unchanged")
    return {"as_of": day.isoformat(), "from": prior[0].isoformat(), "change_bp": delta,
            "state": direction,
            "source_url": "https://fred.stlouisfed.org/series/DFEDTARU"}


def financial_stress_regime(stress: list[tuple[str, float]],
                            dollar: list[tuple[str, float]]) -> dict | None:
    """Weekly stress classification with a separately reported, date-aligned dollar change."""
    rows = sorted((date.fromisoformat(d), v) for d, v in stress)
    state = pending = None
    count = 0
    latest = None
    previous_day = None
    for day, value in rows:
        if previous_day and not 5 <= (day - previous_day).days <= 9:
            state = pending = None
            count = 0
        state, pending, count = _advance(state, pending, count, value, -0.15, 0.15)
        latest = {"as_of": day.isoformat(), "index": round(value, 3), "state": state}
        previous_day = day
    if latest is None:
        return None
    day = date.fromisoformat(latest["as_of"])
    dollars = sorted((date.fromisoformat(d), v) for d, v in dollar if v > 0)
    end = next((r for r in reversed(dollars) if r[0] <= day), None)
    start = next((r for r in reversed(dollars) if r[0] <= day - timedelta(days=28)), None)
    if (end and start and (day - end[0]).days <= 7
            and (day - timedelta(days=28) - start[0]).days <= 7):
        latest["dollar_change_pct"] = round((end[1] / start[1] - 1) * 100, 2)
        latest["dollar_from"] = start[0].isoformat()
        latest["dollar_as_of"] = end[0].isoformat()
    return {**latest, "source_url": "https://fred.stlouisfed.org/series/STLFSI4",
            "dollar_url": "https://fred.stlouisfed.org/series/DTWEXBGS"}


def risk_market_inputs(series: dict[str, list[tuple[str, float]]],
                       today: date) -> list[dict]:
    """Report risk-market observations without turning them into a trading signal."""
    definitions = {
        "VIXCLS": ("VIX", "индексных пунктов", "https://fred.stlouisfed.org/series/VIXCLS", 10),
        "BAMLH0A0HYM2": ("Спред high-yield США", "п.п.",
                         "https://fred.stlouisfed.org/series/BAMLH0A0HYM2", 10),
        "BAMLC0A0CM": ("Спред корпоративных облигаций США", "п.п.",
                       "https://fred.stlouisfed.org/series/BAMLC0A0CM", 10),
        "NFCI": ("Условия финансового рынка США", "пункта индекса",
                 "https://fred.stlouisfed.org/series/NFCI", 18),
    }
    result = []
    for key, (label, unit, source, max_age) in definitions.items():
        rows = sorted((date.fromisoformat(day), float(value)) for day, value in series.get(key, [])
                      if date.fromisoformat(day) <= today)
        if not rows:
            continue
        end_day, value = rows[-1]
        if (today - end_day).days > max_age:
            continue
        target = end_day - timedelta(days=28)
        start = next((row for row in reversed(rows[:-1]) if row[0] <= target), None)
        change = None
        if start and (target - start[0]).days <= 10:
            change = round(value - start[1], 3)
        result.append({"id": key, "label": label, "value": round(value, 3), "unit": unit,
                       "as_of": end_day.isoformat(), "change_28d": change,
                       "source_url": source,
                       "note": "Отдельный рыночный показатель; не самостоятельный сигнал сделки."})
    return result
