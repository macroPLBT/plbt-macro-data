"""Scheduled source capture; log run metadata without response payloads."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

from collectors.bea import collect as collect_bea
from collectors.bls import collect
from collectors.fred import collect as collect_fred
from collectors.market_rates import (
    collect_iorb,
    collect_nyfed,
    collect_nyfed_rrp,
    collect_treasury,
)
from engine.derived_rates import build_derived_rates
from engine.env import get_secret
from tools.snapshot import ROOT


def collect_fred_optional() -> dict[str, object]:
    """Run both FRED modes when a key exists; otherwise report a clear skip.

    Called after the keyless sources are stored, so a FRED failure cannot lose them.
    """
    if not get_secret("FRED_API_KEY"):
        return {"status": "skipped", "reason": "FRED_API_KEY is not set"}
    summary: dict[str, object] = {"status": "ok"}
    for mode in ("vintages", "latest"):
        result = collect_fred(mode=mode)
        summary[mode] = {
            key: result[key]
            for key in ("series_count", "snapshot_count", "observation_count", "rows_inserted")
        }
    return summary


def collect_bea_optional() -> dict[str, object]:
    """Run the BEA collector when a UserID exists; otherwise report a clear skip."""
    if not get_secret("BEA_USER_ID"):
        return {"status": "skipped", "reason": "BEA_USER_ID is not set"}
    result = collect_bea()
    summary: dict[str, object] = {"status": "ok"}
    summary.update(
        {
            key: result[key]
            for key in ("series_count", "snapshot_count", "observation_count", "rows_inserted")
        }
    )
    return summary


def main() -> int:
    log_path = ROOT / "data" / "logs" / "daily.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("ultra.daily")
    logger.setLevel(logging.INFO)
    logger.addHandler(RotatingFileHandler(log_path, maxBytes=2_000_000, backupCount=7))
    try:
        results = {
            "bls": collect(),
            "treasury_nominal": collect_treasury(curve="nominal"),
            "treasury_real": collect_treasury(curve="real"),
            "nyfed_sofr": collect_nyfed(rate="sofr"),
            "nyfed_effr": collect_nyfed(rate="effr"),
            "fed_iorb": collect_iorb(),
            "nyfed_rrp": collect_nyfed_rrp(),
        }
        derived = build_derived_rates()
        record = {
            "status": "ok",
            "run_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "sources": {
                name: {
                    "snapshot_id": result["snapshot"]["snapshot_id"],
                    "sha256": result["snapshot"]["sha256"],
                    "observation_count": result["observation_count"],
                    "series_count": result["series_count"],
                }
                for name, result in results.items()
            },
            "derived_rate_rows_inserted": derived,
        }
        try:
            record["fred"] = collect_fred_optional()
        except Exception as exc:  # keyless sources above are already stored
            record["status"] = "partial"
            record["fred"] = {"status": "error", "error_type": type(exc).__name__}
        try:
            record["bea"] = collect_bea_optional()
        except Exception as exc:  # keyless sources above are already stored
            record["status"] = "partial"
            record["bea"] = {"status": "error", "error_type": type(exc).__name__}
        logger.info(json.dumps(record, ensure_ascii=False))
        print(json.dumps(record, ensure_ascii=False))
        return 0 if record["status"] == "ok" else 1
    except Exception as exc:  # keep scheduler errors useful without response bodies
        record = {
            "status": "error",
            "run_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "error_type": type(exc).__name__,
        }
        logger.error(json.dumps(record, ensure_ascii=False))
        print(json.dumps(record, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
