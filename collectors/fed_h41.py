"""Federal Reserve H.4.1 reserve-balance and balance-sheet data archive."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from urllib.parse import urlparse
from xml.etree.ElementTree import iterparse

from collectors.market_rates import _record_rows, fetch
from tools.snapshot import ROOT, save_snapshot

ENDPOINT = "https://www.federalreserve.gov/releases/h41/data/FRB_h41_xml.zip"
SERIES = {
    "RESH4R_N.WW": "FED_RESERVE_BALANCES",
    "RESTBHT_N.WW": "FED_TREASURY_CASH_HOLDINGS",
    "RESPPLLR_N.WW": "FED_REVERSE_REPO_TOTAL",
    "RESPPMA_N.WW": "FED_TOTAL_ASSETS",
}
DATA_NS = "http://www.federalreserve.gov/structure/compact/H41_H41"
OBS_NS = "http://www.federalreserve.gov/structure/compact/common"


def parse_h41_zip(body: bytes) -> list[dict[str, str | None]]:
    rows: list[dict[str, str | None]] = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile as exc:
        raise ValueError("Federal Reserve H.4.1 payload is not a valid ZIP") from exc
    with archive:
        try:
            xml_stream = archive.open("H41_data.xml")
        except KeyError as exc:
            raise ValueError("Federal Reserve H.4.1 ZIP lacks H41_data.xml") from exc
        with xml_stream:
            for _, element in iterparse(xml_stream, events=("end",)):
                if element.tag != f"{{{DATA_NS}}}Series":
                    continue
                mapped_id = SERIES.get(element.attrib.get("SERIES_NAME", ""))
                if mapped_id:
                    for observation in element:
                        if observation.tag != f"{{{OBS_NS}}}Obs":
                            continue
                        date = observation.attrib.get("TIME_PERIOD")
                        value = observation.attrib.get("OBS_VALUE")
                        if date and value:
                            rows.append({"series_id": mapped_id, "date": date, "value": value})
                element.clear()
    if not rows:
        raise ValueError("Federal Reserve H.4.1 ZIP contained no configured observations")
    return rows


def collect(*, root: Path = ROOT, endpoint: str = ENDPOINT) -> dict[str, object]:
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or parsed.hostname != "www.federalreserve.gov":
        raise ValueError("H.4.1 endpoint must use HTTPS on www.federalreserve.gov")
    body, _ = fetch(endpoint, timeout=120)
    rows = parse_h41_zip(body)
    snapshot = save_snapshot(
        source="fed_h41",
        url=endpoint,
        body=body,
        content_type="application/zip",
        root=root,
    )
    _record_rows(root, rows, snapshot)
    return {
        "snapshot": snapshot,
        "observation_count": len(rows),
        "series_count": len(SERIES),
    }


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
