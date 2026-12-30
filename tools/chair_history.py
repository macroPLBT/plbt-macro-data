"""Descriptive associations in a small, manually annotated speech sample."""
from datetime import date


def link_speeches(speeches: list[dict], decisions: list[dict]) -> dict:
    ordered = sorted(decisions, key=lambda row: row["date"])
    events = []
    counts: dict[str, dict[str, int]] = {}
    for speech in sorted(speeches, key=lambda row: row["date"]):
        day = date.fromisoformat(speech["date"])
        decision = next((d for d in ordered if date.fromisoformat(d["date"]) > day), None)
        if not decision:
            continue
        events.append({"speech": speech, "decision": decision})
        for term in set(speech["terms"]):
            actions = counts.setdefault(term, {})
            action = decision["action"]
            actions[action] = actions.get(action, 0) + 1
    return {"events": events, "term_counts": counts}
