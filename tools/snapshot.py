#!/usr/bin/env python3
"""Append-only raw snapshot writer for PLBT ULTRA."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

ROOT = Path(__file__).resolve().parents[1]
SECRET_QUERY_KEYS = {
    "api_key",
    "apikey",
    "key",
    "token",
    "access_token",
    "client_secret",
    "password",
    "secret",
    "signature",
    "sig",
    "authorization",
    "auth",
    "userid",
    "user_id",
}


def redact_url(url: str) -> str:
    parts = urlparse(url)
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        normalized = key.lower().replace("-", "_")
        if (
            normalized in SECRET_QUERY_KEYS
            or normalized.endswith("_token")
            or normalized.endswith("_key")
        ):
            value = "[REDACTED]"
        query.append((key, value))
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunparse((parts.scheme, host, parts.path, parts.params, urlencode(query), ""))


def utc_now() -> datetime:
    return datetime.now(UTC)


def save_snapshot(
    *,
    source: str,
    url: str,
    body: bytes,
    content_type: str = "application/octet-stream",
    published_at: str | None = None,
    root: Path = ROOT,
    ingested_at: datetime | None = None,
) -> dict[str, object]:
    """Persist bytes and an index row without overwriting an existing snapshot."""
    allowed_source_chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
    if not source or any(ch not in allowed_source_chars for ch in source):
        raise ValueError("source must contain only letters, digits, '-' or '_'")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("url must be an absolute HTTP(S) URL")
    stored_url = redact_url(url)
    if published_at is not None:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        if published.tzinfo is None:
            raise ValueError("published_at must include a timezone")
        published_at = published.astimezone(UTC).isoformat().replace("+00:00", "Z")

    ingested = ingested_at or utc_now()
    if ingested.tzinfo is None:
        raise ValueError("ingested_at must include a timezone")
    ingested = ingested.astimezone(UTC)
    ingested_text = ingested.isoformat().replace("+00:00", "Z")
    digest = hashlib.sha256(body).hexdigest()
    media_type = content_type.split(";", 1)[0].strip().lower()
    extension = {
        "application/json": ".json",
        "text/json": ".json",
        "text/html": ".html",
        "text/plain": ".txt",
        "text/calendar": ".ics",
        "application/xml": ".xml",
        "text/xml": ".xml",
        "application/zip": ".zip",
    }.get(media_type, ".json" if media_type.endswith("+json") else ".bin")
    day = ingested.strftime("%Y-%m-%d")
    folder = root / "data" / "raw" / source / day
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{ingested.strftime('%H%M%S%f')}_{digest[:16]}{extension}"
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(body)

    db_path = root / "data" / "ultra.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,
            url TEXT NOT NULL,
            published_at_utc TEXT,
            ingested_at_utc TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            content_type TEXT NOT NULL DEFAULT 'application/octet-stream'
        )""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(snapshots)")}
        if "content_type" not in columns:
            db.execute(
                "ALTER TABLE snapshots ADD COLUMN content_type TEXT "
                "NOT NULL DEFAULT 'application/octet-stream'"
            )
        cursor = db.execute(
            "INSERT INTO snapshots(source,url,published_at_utc,"
            "ingested_at_utc,sha256,relative_path,content_type) VALUES(?,?,?,?,?,?,?)",
            (
                source,
                stored_url,
                published_at,
                ingested_text,
                digest,
                target.relative_to(root).as_posix(),
                media_type,
            ),
        )
        snapshot_id = cursor.lastrowid
    return {
        "source": source,
        "url": stored_url,
        "published_at_utc": published_at,
        "ingested_at_utc": ingested_text,
        "sha256": digest,
        "relative_path": target.relative_to(root).as_posix(),
        "content_type": media_type,
        "snapshot_id": snapshot_id,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--published-at", help="ISO-8601 timestamp with timezone")
    parser.add_argument("--content-type", default="application/octet-stream")
    args = parser.parse_args()
    result = save_snapshot(
        source=args.source,
        url=args.url,
        body=args.input.read_bytes(),
        content_type=args.content_type,
        published_at=args.published_at,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
