"""Validate the public macro snapshot without changing or fetching data."""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

BOUNDS: dict[str, tuple[float, float]] = {
    "FED_IORB": (-10, 50),
    "SOFR": (-10, 50),
    "DGS10": (-10, 50),
    "DGS2": (-10, 50),
    "UST_2S10S": (-20, 20),
    "DFII10": (-10, 50),
    "CUSR0000SA0": (-50, 100),
    "CUSR0000SA0L1E": (-50, 100),
    "LNS14000000": (0, 40),
    "CES0000000001": (0, 500_000),
    "STLFSI4": (-10, 10),
    "A191RL1Q225SBEA": (-100, 100),
    "DTWEXBGS": (1, 1000),
    "PCE_YOY": (-50, 100),
    "FED_SEP_MEDIAN_2026": (0, 20),
    "FED_SEP_MEDIAN_2027": (0, 20),
    "FED_SEP_MEDIAN_2028": (0, 20),
    "FED_SEP_MEDIAN_2029": (0, 20),
    "FED_RESERVE_BALANCES": (0, 20_000_000),
    "FED_TREASURY_CASH_HOLDINGS": (0, 20_000_000),
    "FED_REVERSE_REPO_TOTAL": (0, 20_000_000),
    "FED_TOTAL_ASSETS": (0, 20_000_000),
}
VALID_STATUSES = {"актуально", "устарело", "предварительно", "Нет данных"}


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def audit(snapshot: dict[str, Any], now: datetime | None = None) -> list[dict[str, str]]:
    """Return errors and warnings; missing source values remain valid and explicit."""
    now = now or datetime.now(UTC)
    findings: list[dict[str, str]] = []

    def add(severity: str, code: str, message: str, metric: str = "") -> None:
        finding = {"severity": severity, "code": code, "message": message}
        if metric:
            finding["metric"] = metric
        findings.append(finding)

    if snapshot.get("schema_version") != 1:
        add("error", "schema_version", "schema_version must equal 1")
    generated = _when(snapshot.get("generated_at"))
    if generated is None:
        add("error", "generated_at", "generated_at must be timezone-aware ISO-8601")
    elif generated > now:
        add("error", "future_export", "generated_at is in the future")

    metrics = snapshot.get("metrics")
    if not isinstance(metrics, list):
        add("error", "metrics", "metrics must be a list")
        return findings
    ids: set[str] = set()
    source_totals: dict[str, list[int]] = {}
    for metric in metrics:
        if not isinstance(metric, dict):
            add("error", "metric_type", "each metric must be an object")
            continue
        metric_id = metric.get("id")
        if not isinstance(metric_id, str) or not metric_id:
            add("error", "metric_id", "metric id must be a non-empty string")
            continue
        if metric_id in ids:
            add("error", "duplicate_id", "duplicate metric id", metric_id)
        ids.add(metric_id)
        value = metric.get("value")
        status = metric.get("status")
        if status not in VALID_STATUSES:
            add("error", "status", "unknown status", metric_id)
        source = metric.get("source")
        if value is None:
            if status != "Нет данных":
                add("error", "missing_status", "missing value must be marked Нет данных", metric_id)
            continue
        if metric.get("value_type") == "text":
            if not isinstance(value, str) or not value.strip():
                add("error", "value_type", "text value must be a non-empty string", metric_id)
                continue
            numeric_value = None
        else:
            if isinstance(value, bool):
                add("error", "value_type", "value must be numeric or null", metric_id)
                continue
            try:
                numeric_value = float(value)
            except (TypeError, ValueError):
                add("error", "value_type", "value must be numeric or null", metric_id)
                continue
            if not math.isfinite(numeric_value):
                add("error", "value_type", "value must be finite", metric_id)
                continue
        if not isinstance(source, str) or not source or source == "Нет данных":
            add("error", "source", "present value needs a source", metric_id)
        if not isinstance(metric.get("source_url"), str) or not metric["source_url"].startswith("https://"):
            add("error", "source_url", "present value needs an HTTPS source URL", metric_id)
        period = metric.get("as_of")
        try:
            if isinstance(period, str) and len(period) == 7:
                period_date = date.fromisoformat(f"{period}-01")
            else:
                period_date = date.fromisoformat(period[:10]) if isinstance(period, str) else None
        except ValueError:
            period_date = None
        if period_date is None:
            add("error", "as_of", "present value needs an ISO observation date", metric_id)
        elif period_date > now.date():
            add("error", "future_observation", "observation date is in the future", metric_id)
        checked = _when(metric.get("checked_at"))
        if checked is None:
            add("error", "checked_at", "present value needs timezone-aware checked_at", metric_id)
        elif generated and checked > generated:
            add("error", "check_after_export", "checked_at is later than generated_at", metric_id)
        if status == "Нет данных":
            add("error", "value_status", "numeric value cannot be marked Нет данных", metric_id)
        out_of_bounds = (
            numeric_value is not None
            and
            metric_id in BOUNDS
            and not BOUNDS[metric_id][0] <= numeric_value <= BOUNDS[metric_id][1]
        )
        if out_of_bounds:
            low, high = BOUNDS[metric_id]
            add(
                "warning",
                "out_of_range",
                f"value outside broad plausibility range [{low}, {high}]",
                metric_id,
            )
        if isinstance(source, str) and source and source != "Нет данных":
            totals = source_totals.setdefault(source, [0, 0])
            totals[0] += 1
            totals[1] += int(status == "устарело")

    sources = snapshot.get("sources")
    if not isinstance(sources, list):
        add("error", "sources", "sources must be a list")
        return findings
    health: dict[str, dict[str, Any]] = {}
    for entry in sources:
        if not isinstance(entry, dict) or not isinstance(entry.get("source"), str):
            add("error", "source_health", "each source health entry needs a source")
            continue
        name = entry["source"]
        if name in health:
            add("error", "duplicate_source", "duplicate source health entry", name)
        health[name] = entry
    for name, (count, stale) in source_totals.items():
        entry = health.get(name)
        if entry is None:
            add("error", "missing_source_health", "source has metrics but no health entry", name)
            continue
        expected = "устарело" if stale else "актуально"
        if entry.get("metrics") != count or entry.get("stale") != stale:
            add("error", "health_counts", "source health counts do not match metrics", name)
        if entry.get("status") != expected:
            add("error", "health_status", "source health status does not match metrics", name)
    for name in health.keys() - source_totals.keys():
        add("error", "orphan_source_health", "source health has no corresponding metric", name)

    statement_diffs = snapshot.get("central_bank_statement_diffs")
    if not isinstance(statement_diffs, dict) or not isinstance(statement_diffs.get("banks"), list):
        add("error", "statement_diffs", "central bank statement comparisons must include a banks list")
    else:
        banks = {row.get("id"): row for row in statement_diffs["banks"] if isinstance(row, dict)}
        required_hosts = {
            "FED": "federalreserve.gov",
            "ECB": "ecb.europa.eu",
            "BoE": "bankofengland.co.uk",
            "BoJ": "boj.or.jp",
        }
        if set(banks) != set(required_hosts):
            add("error", "statement_bank_coverage", "statement comparisons must cover FED, ECB, BoE and BoJ")
        for bank_id, host in required_hosts.items():
            row = banks.get(bank_id)
            if row is None:
                continue
            for field in ("previous_date", "current_date"):
                try:
                    parsed_date = date.fromisoformat(row.get(field, ""))
                except (TypeError, ValueError):
                    parsed_date = None
                if parsed_date is None:
                    add("error", "statement_date", f"{bank_id} needs valid {field}")
            previous_date = row.get("previous_date", "")
            current_date = row.get("current_date", "")
            if isinstance(previous_date, str) and isinstance(current_date, str) and previous_date >= current_date:
                add("error", "statement_order", f"{bank_id} statement dates must be chronological")
            for field in ("previous_source", "current_source"):
                url = row.get(field)
                parsed_url = urlsplit(url) if isinstance(url, str) else None
                hostname = (parsed_url.hostname or "").lower() if parsed_url else ""
                official_host = hostname == host or hostname.endswith("." + host)
                if (not parsed_url or parsed_url.scheme != "https" or not official_host
                        or parsed_url.username or parsed_url.password or parsed_url.port not in (None, 443)):
                    add("error", "statement_source", f"{bank_id} needs an official HTTPS {field}")
            if bank_id != "FED":
                diff = row.get("automatic_phrase_diff")
                if not isinstance(diff, dict) or diff.get("method") != "automatic_phrase_dictionary":
                    add("error", "statement_diff_method", f"{bank_id} needs a labeled automatic phrase diff")
                elif (diff.get("previous_date") != previous_date or diff.get("current_date") != current_date
                      or diff.get("previous_source") != row.get("previous_source")
                      or diff.get("current_source") != row.get("current_source")):
                    add("error", "statement_diff_consistency", f"{bank_id} diff metadata must match its bank row")
                else:
                    signal_fields = ("previous_signals", "current_signals", "added_signals", "removed_signals")
                    signal_lists = [diff.get(field) for field in signal_fields]
                    known_signals = {
                        "raise", "hold", "lower", "inflation_pressure", "inflation_easing",
                        "activity_resilient", "activity_weaker", "conditional_guidance",
                    }
                    valid_lists = all(
                        isinstance(values, list) and all(isinstance(item, str) for item in values)
                        and len(values) == len(set(values)) and set(values) <= known_signals
                        for values in signal_lists
                    )
                    if not valid_lists:
                        add("error", "statement_diff_signals", f"{bank_id} diff signals must be unique known labels")
                    else:
                        before, after, added, removed = signal_lists
                        expected_added = [item for item in after if item not in before]
                        expected_removed = [item for item in before if item not in after]
                        if added != expected_added or removed != expected_removed:
                            add("error", "statement_diff_math", f"{bank_id} added/removed signals do not match the two lists")
    communications = snapshot.get("fomc_communications")
    sep = communications.get("sep_comparison") if isinstance(communications, dict) else None
    dot_distribution = sep.get("dot_distribution") if isinstance(sep, dict) else None
    if not isinstance(dot_distribution, dict) or not dot_distribution:
        add("error", "sep_dot_distribution", "SEP rate participant distribution is missing")
    else:
        for horizon, bins in dot_distribution.items():
            if not isinstance(horizon, str) or not isinstance(bins, list) or not bins:
                add("error", "sep_dot_bins", "each SEP horizon needs a non-empty bin list")
                continue
            previous_high: float | None = None
            previous_total = current_total = 0
            for bin_row in bins:
                if not isinstance(bin_row, dict):
                    add("error", "sep_dot_bin", f"{horizon} contains a non-object bin")
                    continue
                low, high = bin_row.get("low"), bin_row.get("high")
                if (isinstance(low, bool) or isinstance(high, bool)
                        or not isinstance(low, (int, float)) or not isinstance(high, (int, float))
                        or low >= high or (previous_high is not None and low <= previous_high)):
                    add("error", "sep_dot_range", f"{horizon} has invalid or overlapping bins")
                    continue
                previous_high = high
                for field, tally in (("previous_count", "previous"), ("current_count", "current")):
                    count = bin_row.get(field)
                    if type(count) is not int or count < 0 or count > 20:
                        add("error", "sep_dot_count", f"{horizon} has invalid {field}")
                        continue
                    if tally == "previous":
                        previous_total += count
                    else:
                        current_total += count
            if not 1 <= previous_total <= 20 or not 1 <= current_total <= 20:
                add("error", "sep_dot_total", f"{horizon} participant totals must be between 1 and 20")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    findings = audit(snapshot)
    for finding in findings:
        metric = f" [{finding['metric']}]" if finding.get("metric") else ""
        print(f"{finding['severity'].upper()} {finding['code']}{metric}: {finding['message']}")
    errors = sum(finding["severity"] == "error" for finding in findings)
    warnings = len(findings) - errors
    print(f"Macro snapshot quality: {errors} errors, {warnings} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
