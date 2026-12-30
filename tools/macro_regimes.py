"""Descriptive US growth/inflation regimes from revised quarterly observations.

These are live descriptive estimates, not point-in-time backtest signals.
"""
from datetime import date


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
