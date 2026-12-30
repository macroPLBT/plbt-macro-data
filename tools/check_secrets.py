"""Conservative, value-redacting local secret scan for the ULTRA repository."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules", "raw", "logs"}
PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    (
        "credential-assignment",
        re.compile(
            r"(?i)(?<![A-Za-z0-9])[A-Za-z0-9_-]*"
            r"(?:api[_-]?key|secret|password|access[_-]?token|user[_-]?id)"
            r"\b[ \t]*[:=][ \t]*['\"]?([^\s'\"]{12,})"
        ),
    ),
)
PLACEHOLDERS = {"your_api_key", "replace_me", "changeme", "example", ""}


def scan(root: Path = ROOT) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    for path in root.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        # .env is the owner's local, gitignored credential file; it is meant to hold keys.
        if path.name in {".env", ".env.example"} or path.stat().st_size > 2_000_000:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for label, pattern in PATTERNS:
            for match in pattern.finditer(content):
                if label == "credential-assignment":
                    value = match.group(1).strip().lower().strip("\"'")
                    if value in PLACEHOLDERS or value.startswith(
                        ("${", "<", "process.env", "os.environ")
                    ):
                        continue
                findings.append((path.relative_to(root).as_posix(), label))
    return findings


def main() -> int:
    findings = scan()
    if findings:
        print("Potential credentials found (values redacted):")
        for path, label in findings:
            print(f"- {path}: {label}")
        return 1
    print("No credential patterns found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
