"""Describe currency moves against USD from ECB reference observations."""
import math
from datetime import date


def policy_fx_factors(reference: dict | None, today: date) -> list[dict]:
    if not reference or not reference.get("source_url"):
        return []
    observations = reference.get("observations", [])
    result = []
    for key, bank, inverse in (("EURUSD", "ЕЦБ", False), ("GBPUSD", "Банк Англии", False),
                               ("USDJPY", "Банк Японии", True)):
        values = {}
        for row in observations:
            try:
                day = date.fromisoformat(row["date"])
                value = float(row[key])
            except (KeyError, TypeError, ValueError):
                continue
            if day <= today and math.isfinite(value) and value > 0:
                values[day] = value
        dates = sorted(values)
        if len(dates) < 21:
            continue
        first, last = dates[-21], dates[-1]
        ratio = values[first] / values[last] if inverse else values[last] / values[first]
        change = (ratio - 1) * 100
        change = round(change, 2)
        tilt = "не оценён"
        if change < -1:
            tilt = "возможное усиление импортной инфляции"
        elif change > 1:
            tilt = "возможное ослабление импортной инфляции"
        if (today - last).days > 14:
            tilt = "не оценён · устарело"
        result.append({"id": key.lower() + "_policy_fx", "label": bank + " · курс к USD",
                       "value": f"{change:+g}% за 20 наблюдений",
                       "tilt": tilt, "explanation": f"Изменение стоимости валюты в USD с {first} "
                       f"по {last}. Курс может влиять на импортные цены. Реакция ЦБ не определена.",
                       "as_of": last.isoformat(), "source": "ECB reference rates",
                       "source_url": reference["source_url"]})
    return result
