"""Compare dated policy-rate proxies for the three core currency pairs."""
from __future__ import annotations

import re


def compare_policy_rates(metrics: list[dict], ecb: dict | None, bis: dict | None) -> list[dict]:
    rates = {}
    fed = next((m for m in metrics if m.get("id") == "FED_POLICY_TARGET_RANGE"), None)
    if fed and fed.get("status") == "актуально":
        pattern = r"\s*(\d+(?:\.\d+)?)\s*[–—-]\s*(\d+(?:\.\d+)?)\s*"
        match = re.fullmatch(pattern, str(fed.get("value")))
        if match and fed.get("as_of"):
            low, high = map(float, match.groups())
            if low <= high:
                rates["USD"] = {"value": (low + high) / 2, "date": fed["as_of"],
                                "basis": "середина диапазона ФРС", "source": fed.get("source_url")}
    if ecb and (deposit := ecb.get("rates", {}).get("deposit")):
        rates["EUR"] = {"value": deposit["value"], "date": deposit["observed_on"],
                        "basis": "депозитная ставка ЕЦБ", "source": ecb.get("source")}
    if bis:
        for area, currency in (("GB", "GBP"), ("JP", "JPY")):
            if rate := bis.get("rates", {}).get(area):
                rates[currency] = {"value": rate["value"], "date": rate["observed_on"],
                                   "basis": rate["national_source"], "source": bis.get("source")}
    result = []
    for base, quote in (("EUR", "USD"), ("GBP", "USD"), ("USD", "JPY")):
        if base not in rates or quote not in rates:
            continue
        a, b = rates[base], rates[quote]
        result.append({"pair": base + quote, "base": a, "quote": b,
                       "spread_pp": round(a["value"] - b["value"], 4)})
    return result
