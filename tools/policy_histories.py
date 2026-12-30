"""Attach observed histories to policy factors for display."""
import math


def attach_histories(factors: list[dict], ea: dict | None, uk: dict | None,
                     jp_cpi: dict | None, jp_labour: dict | None,
                     jp_gdp: dict | None) -> list[dict]:
    sources = {}
    for prefix, data in (("ecb", ea), ("boe", uk)):
        for key in ("inflation", "unemployment", "growth"):
            entry = (data or {}).get("series", {}).get(key) or {}
            sources[f"{prefix}_{key}"] = entry.get("points", [])
    for key, data in (("inflation", jp_cpi), ("unemployment", jp_labour), ("growth", jp_gdp)):
        sources["boj_" + key] = (data or {}).get("points", [])
    result = []
    for factor in factors:
        points = []
        for point in sources.get(factor["id"], []):
            try:
                value = float(point["value"])
                period = str(point["period"])
            except (KeyError, ValueError, TypeError):
                continue
            if math.isfinite(value):
                points.append({"period": period, "value": value})
        item = dict(factor)
        if len(points) >= 2:
            item["history"] = sorted(points, key=lambda p: p["period"])[-4:]
        result.append(item)
    return result

