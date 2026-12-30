"""Descriptive checks on the latest available observations, not release vintages."""
from datetime import date
from itertools import pairwise
from statistics import median

SERIES = {
    "STLFSI4": (14, 0.5),
    "A191RL1Q225SBEA": (120, 3.0),
    "DTWEXBGS": (10, 3.0),
    "PCEPI": (45, 1.5),
    "DFEDTARU": (10, 0.5),
}


def audit_history(series: str, values: list[tuple[str, float]]) -> dict:
    gap_days, minimum_jump = SERIES[series]
    rows = sorted((date.fromisoformat(d), float(v)) for d, v in values)
    if len(rows) < 3:
        return {"series": series, "status": "нет истории", "warnings": []}
    warnings = []
    for (a, _), (b, _) in list(pairwise(rows))[-12:]:
        if (b - a).days > gap_days:
            warnings.append({"type": "gap", "from": a.isoformat(), "to": b.isoformat()})
    changes = [b[1] - a[1] for a, b in pairwise(rows)]
    prior = changes[-25:-1]
    if len(prior) >= 12:
        center = median(prior)
        mad = median(abs(v - center) for v in prior)
        threshold = max(minimum_jump, 6 * 1.4826 * mad)
        if abs(changes[-1] - center) > threshold:
            warnings.append({"type": "jump", "date": rows[-1][0].isoformat(),
                             "change": round(changes[-1], 4), "threshold": round(threshold, 4)})
    return {"series": series, "as_of": rows[-1][0].isoformat(),
            "status": "проверить" if warnings else "без флагов", "warnings": warnings}
