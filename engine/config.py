"""Load and validate the shared ULTRA configuration."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_KEYS = {
    "version",
    "timezone",
    "instruments",
    "sources",
    "schedule",
    "thresholds",
    "storage",
}


def load_config(path: Path = ROOT / "config.yaml") -> dict:
    with path.open(encoding="utf-8") as stream:
        value = yaml.safe_load(stream)
    if not isinstance(value, dict):
        raise ValueError("config root must be a mapping")
    missing = REQUIRED_KEYS - value.keys()
    if missing:
        raise ValueError(f"missing config keys: {', '.join(sorted(missing))}")
    timezone = value["timezone"]
    if not isinstance(timezone, dict) or timezone.get("storage") != "UTC":
        raise ValueError("timezone.storage must be UTC")
    try:
        ZoneInfo(timezone.get("display", ""))
    except (ZoneInfoNotFoundError, TypeError) as exc:
        raise ValueError("timezone.display must be a valid IANA timezone") from exc
    instruments = value["instruments"]
    if (
        not isinstance(instruments, list)
        or not instruments
        or any(not isinstance(x, str) for x in instruments)
    ):
        raise ValueError("instruments must be a non-empty list of symbols")
    if len(set(instruments)) != len(instruments):
        raise ValueError("instruments must not contain duplicates")
    if not isinstance(value["sources"], list):
        raise ValueError("sources must be a list")
    source_ids = []
    for source in value["sources"]:
        if not isinstance(source, dict) or not isinstance(source.get("id"), str):
            raise ValueError("each source must be a mapping with a string id")
        source_ids.append(source["id"])
    if len(set(source_ids)) != len(source_ids):
        raise ValueError("source ids must be unique")
    for section in ("schedule", "thresholds", "storage"):
        if not isinstance(value[section], dict):
            raise ValueError(f"{section} must be a mapping")
    return value
