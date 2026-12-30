"""Read API credentials from the process environment or the local ``.env`` file.

Rules:
- A real environment variable wins (GitHub Actions secrets, CI).
- Otherwise ``ultra/.env`` is read. Scheduled tasks start without the owner's
  console, so shell variables set in a terminal are not visible to them.
- Values are never logged, printed or placed in exception messages.
- An empty value counts as "not set".
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_env_text(text: str) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines. Comments, blanks and malformed lines are skipped."""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key.replace("_", "").isalnum() or key[0].isdigit():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
    return values


def load_env_file(root: Path = ROOT) -> dict[str, str]:
    path = root / ".env"
    if not path.is_file():
        return {}
    # utf-8-sig: Windows Notepad may add a BOM, which would corrupt the first key.
    return parse_env_text(path.read_text(encoding="utf-8-sig"))


def get_secret(name: str, root: Path = ROOT) -> str | None:
    """Return the credential, or ``None`` when it is missing or empty."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    value = load_env_file(root).get(name, "").strip()
    return value or None


def require_secret(name: str, root: Path = ROOT) -> str:
    """Like ``get_secret`` but raises a helpful, value-free error."""
    value = get_secret(name, root)
    if value:
        return value
    hint = ""
    if not (root / ".env").exists() and (root / ".env.txt").exists():
        hint = " Found '.env.txt' instead of '.env': rename it (see docs/API_KEYS_SETUP.md)."
    raise RuntimeError(f"{name} is not set in the environment or in ultra/.env.{hint}")
