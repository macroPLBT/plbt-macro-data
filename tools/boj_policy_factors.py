"""Describe the observed Japanese growth input without forecasting a policy rate."""
from datetime import date

from tools.ecb_policy_factors import period_end


def policy_factors(gdp: dict | None, today: date, cpi: dict | None = None,
                   labour: dict | None = None, bis: dict | None = None) -> list[dict]:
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
    if labour and labour.get("area") == "JP" and labour.get("points"):
        points = labour["points"]
        point = points[-1]
        tilt = "не оценён"
        value = f"{point['value']:g}%"
        if len(points) >= 2:
            a = period_end(point["period"])
            b = period_end(points[-2]["period"])
            if a.year * 12 + a.month == b.year * 12 + b.month + 1:
                delta = round(point["value"] - points[-2]["value"], 2)
                value += f" · {delta:+g} п.п. к предыдущему месяцу"
                if delta >= 0.2:
                    tilt = "к более мягкой политике"
                elif delta <= -0.2:
                    tilt = "к более жёсткой политике"
        if (today - period_end(point["period"])).days > 75:
            tilt = "не оценён · устарело"
        result.append({"id": "boj_unemployment", "label": "Банк Японии · безработица",
                       "value": value, "tilt": tilt, "explanation": "Сезонно скорректированный "
                       "уровень безработицы. Порог изменения 0,2 п.п. условный.",
                       "as_of": point["period"], "source": "Statistics Bureau Japan",
                       "source_url": labour["source"]})
    rate = (bis or {}).get("rates", {}).get("JP")
    inflation = (cpi or {}).get("points", [])
    if rate and inflation:
        point = inflation[-1]
        gap = round(float(rate["value"]) - float(point["value"]), 2)
        result.append({
            "id": "boj_real_proxy",
            "label": "Банк Японии · реальная ставка, приближение",
            "value": f"{gap:+g} п.п.",
            "tilt": "не оценён",
            "explanation": (f"Ставка BoJ {rate['value']:g}% ({rate['observed_on']}) минус "
                            f"CPI {point['value']:g}% г/г ({point['period']}). "
                            "Ожидания инфляции не учтены, это не прогноз."),
            "as_of": point["period"],
            "source": "Statistics Bureau Japan / BIS",
            "source_url": cpi["source"],
            "sources": [
                {"label": "CPI · Statistics Bureau Japan", "url": cpi["source"]},
                {"label": "Ставка · BIS", "url": bis.get("source", "https://data.bis.org/topics/CBPOL")},
            ],
        })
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
