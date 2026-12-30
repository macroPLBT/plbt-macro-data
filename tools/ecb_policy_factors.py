"""Describe individual ECB policy inputs from revised Eurostat observations."""
from __future__ import annotations

import calendar
from datetime import date


def period_end(period: str) -> date:
    if "-Q" in period:
        year, quarter = period.split("-Q")
        month = int(quarter) * 3
    else:
        year, month = period.split("-")
        month = int(month)
    return date(int(year), month, calendar.monthrange(int(year), month)[1])


def policy_factors(eurostat: dict | None, ecb: dict | None, today: date) -> list[dict]:
    if not eurostat or eurostat.get("area") != "EA21":
        return []
    series = eurostat.get("series", {})
    factors = []
    for key, label, max_age in (("inflation", "Инфляция к цели 2%", 75),
                                ("unemployment", "Изменение безработицы", 75),
                                ("growth", "Рост ВВП квартал к кварталу", 180)):
        entry = series.get(key)
        if not entry or not entry.get("points"):
            continue
        points = entry["points"]
        latest = points[-1]
        value, period = latest["value"], latest["period"]
        stale = (today - period_end(period)).days > max_age
        tilt = "без выраженного наклона"
        if key == "inflation":
            gap = round(value - 2, 2)
            display = f"HICP {value:g}% · отклонение {gap:+g} п.п."
            if gap > 0.25:
                tilt = "к более жёсткой политике"
            elif gap < -0.25:
                tilt = "к более мягкой политике"
            explanation = "Годовая инфляция к цели ЕЦБ. Порог ±0,25 п.п. условный."
        elif key == "unemployment":
            display = f"{value:g}% рабочей силы"
            explanation = "Сезонно скорректированный уровень. Изменение за месяц может быть шумом."
            if len(points) >= 2:
                previous = points[-2]
                a, b = period_end(period), period_end(previous["period"])
                consecutive = a.year * 12 + a.month == b.year * 12 + b.month + 1
                if consecutive:
                    delta = round(value - previous["value"], 2)
                    display += f" · {delta:+g} п.п. за месяц"
                    if delta >= 0.2:
                        tilt = "к более мягкой политике"
                    elif delta <= -0.2:
                        tilt = "к более жёсткой политике"
                else:
                    tilt = "не оценён"
        else:
            display = f"{value:+g}% за квартал"
            tilt = "к более мягкой политике" if value < 0 else "не оценён"
            explanation = ("Реальный ВВП с сезонной и календарной корректировкой. "
                           "Спад может поддерживать смягчение.")
        if stale:
            tilt = "не оценён · устарело"
        explanation += " Данные могут пересматриваться."
        if latest.get("flag"):
            explanation += f" Метка Eurostat: {latest['flag']}."
        factors.append({"id": "ecb_" + key, "label": "ЕЦБ · " + label, "value": display,
                        "tilt": tilt, "explanation": explanation,
                        "as_of": period, "source": "Eurostat", "source_url": entry["source"]})
    deposit = (ecb or {}).get("rates", {}).get("deposit")
    inflation = series.get("inflation", {}).get("points", [])
    if deposit and inflation:
        point = inflation[-1]
        gap = round(deposit["value"] - point["value"], 2)
        explanation = (f"Депозитная ставка {deposit['value']:g}% ({deposit['observed_on']}) минус "
                       f"HICP {point['value']:g}% г/г ({point['period']}). "
                       "Ожидания инфляции не учтены.")
        factors.append({"id": "ecb_real_proxy", "label": "ЕЦБ · реальная ставка, приближение",
                        "value": f"{gap:+g} п.п.", "tilt": "не оценён",
                        "explanation": explanation,
                        "as_of": point["period"], "source": "Eurostat / ЕЦБ",
                        "source_url": series["inflation"]["source"]})
    return factors
