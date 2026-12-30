"""Describe the observed Japanese growth input without forecasting a policy rate."""
from datetime import date

from tools.ecb_policy_factors import period_end


def policy_factors(gdp: dict | None, today: date, cpi: dict | None = None) -> list[dict]:
    result = []
    if cpi and cpi.get("area") == "JP" and cpi.get("points"):
        point = cpi["points"][-1]
        gap = round(point["value"] - 2, 2)
        tilt = "без выраженного наклона"
        if gap > 0.25:
            tilt = "к более жёсткой политике"
        elif gap < -0.25:
            tilt = "к более мягкой политике"
        if (today - period_end(point["period"])).days > 75:
            tilt = "не оценён · устарело"
        result.append({"id": "boj_inflation", "label": "Банк Японии · CPI к цели 2%",
                       "value": f"CPI {point['value']:g}% · отклонение {gap:+g} п.п.",
                       "tilt": tilt, "explanation": "Годовое изменение общего CPI рассчитано "
                       "по национальному индексу. Порог ±0,25 п.п. условный.",
                       "as_of": point["period"], "source": "Statistics Bureau Japan",
                       "source_url": cpi["source"]})
    if not gdp or gdp.get("area") != "JP" or not gdp.get("points"):
        return result
    point = gdp["points"][-1]
    value, period = point["value"], point["period"]
    tilt = "к более мягкой политике" if value < 0 else "не оценён"
    if (today - period_end(period)).days > 180:
        tilt = "не оценён · устарело"
    result.append({"id": "boj_growth", "label": "Банк Японии · рост ВВП квартал к кварталу",
             "value": f"{value:+g}% за квартал", "tilt": tilt,
             "explanation": ("Реальный ВВП с сезонной корректировкой. Спад может поддерживать "
                             "смягчение. Возможны пересмотры."),
             "as_of": period, "source": "ESRI Japan", "source_url": gdp["source"]})
    return result
