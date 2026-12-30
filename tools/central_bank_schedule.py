"""Select upcoming dates from the verified central-bank calendars."""
from datetime import date


def upcoming(schedule: dict, today: date) -> list[dict]:
    result = []
    for bank, info in schedule.get("banks", {}).items():
        dates = sorted(date.fromisoformat(day) for day in info.get("decision_dates", []))
        next_day = next((day for day in dates if day >= today), None)
        result.append({"bank": bank, "date": next_day.isoformat() if next_day else None,
                       "source": info["source"], "verified_on": schedule.get("verified_on")})
    return result
