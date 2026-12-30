"""Describe the observed Japanese growth input without forecasting a policy rate."""
from datetime import date

from tools.ecb_policy_factors import period_end


def policy_factors(gdp: dict | None, today: date) -> list[dict]:
    if not gdp or gdp.get("area") != "JP" or not gdp.get("points"):
        return []
    point = gdp["points"][-1]
    value, period = point["value"], point["period"]
    tilt = "к более мягкой политике" if value < 0 else "не оценён"
    if (today - period_end(period)).days > 180:
        tilt = "не оценён · устарело"
    return [{"id": "boj_growth", "label": "Банк Японии · рост ВВП квартал к кварталу",
             "value": f"{value:+g}% за квартал", "tilt": tilt,
             "explanation": ("Реальный ВВП с сезонной корректировкой. Спад может поддерживать "
                             "смягчение. Возможны пересмотры."),
             "as_of": period, "source": "ESRI Japan", "source_url": gdp["source"]}]
