"""Describe Bank of England policy inputs using revised ONS series."""
from datetime import date

from tools.ecb_policy_factors import period_end


def policy_factors(ons: dict | None, bis: dict | None, today: date) -> list[dict]:
    if not ons or ons.get("area") != "GB":
        return []
    series = ons.get("series", {})
    result = []
    for key, label, max_age in (("inflation", "Инфляция к цели 2%", 75),
                                ("unemployment", "Изменение безработицы", 100),
                                ("growth", "Рост ВВП квартал к кварталу", 180)):
        entry = series.get(key)
        if not entry or not entry.get("points"):
            continue
        points = entry["points"]
        latest = points[-1]
        value, period = latest["value"], latest["period"]
        tilt = "без выраженного наклона"
        if key == "inflation":
            gap = round(value - 2, 2)
            display = f"CPI {value:g}% · отклонение {gap:+g} п.п."
            explanation = "Годовая инфляция к цели Банка Англии. Порог ±0,25 п.п. условный."
            if gap > 0.25:
                tilt = "к более жёсткой политике"
            elif gap < -0.25:
                tilt = "к более мягкой политике"
        elif key == "unemployment":
            display = f"{value:g}% · {latest.get('label', period)}"
            explanation = "Сезонно скорректированная скользящая трёхмесячная оценка."
            if len(points) >= 2:
                a, b = period_end(period), period_end(points[-2]["period"])
                if a.year * 12 + a.month == b.year * 12 + b.month + 1:
                    delta = round(value - points[-2]["value"], 2)
                    display += f" · {delta:+g} п.п. к предыдущей"
                    if delta >= 0.2:
                        tilt = "к более мягкой политике"
                    elif delta <= -0.2:
                        tilt = "к более жёсткой политике"
                else:
                    tilt = "не оценён"
        else:
            display = f"{value:+g}% за квартал"
            explanation = ("Реальный ВВП с сезонной корректировкой. "
                           "Спад может поддерживать смягчение.")
            tilt = "к более мягкой политике" if value < 0 else "не оценён"
        if (today - period_end(period)).days > max_age:
            tilt = "не оценён · устарело"
        explanation += " Источник ONS, OGL v3.0. Возможны пересмотры."
        result.append({"id": "boe_" + key, "label": "Банк Англии · " + label, "value": display,
                       "tilt": tilt, "explanation": explanation,
                       "as_of": period, "source": "ONS", "source_url": entry["source"]})
    rate = (bis or {}).get("rates", {}).get("GB")
    inflation = series.get("inflation", {}).get("points", [])
    if rate and inflation:
        point = inflation[-1]
        gap = round(rate["value"] - point["value"], 2)
        explanation = (f"Bank Rate {rate['value']:g}% ({rate['observed_on']}) минус "
                       f"CPI {point['value']:g}% г/г ({point['period']}). "
                       "Ожидания инфляции не учтены.")
        result.append({"id": "boe_real_proxy",
                       "label": "Банк Англии · реальная ставка, приближение",
                       "value": f"{gap:+g} п.п.", "tilt": "не оценён",
                       "explanation": explanation, "as_of": point["period"], "source": "ONS / БМР",
                       "source_url": series["inflation"]["source"]})
    return result
