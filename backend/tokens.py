"""Remember the eduVPN token so approval is asked for once, not every launch.

This is a bearer token for the member's own VPN account, kept in their user
profile the same way the official eduVPN client keeps its own. It is written
with owner-only permissions and removed on sign-out.
"""
import json
import os
import time
from pathlib import Path


def store() -> Path:
    base = os.getenv("LOCALAPPDATA") or os.getenv("XDG_STATE_HOME") or Path.home()
    return Path(base) / "Arsip" / "eduvpn-token.json"


def save(token: dict) -> None:
    path = store()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(token), encoding="utf-8")
        path.chmod(0o600)
    except OSError:
        pass  # A cache that cannot be written just means approving again later.


def load() -> dict | None:
    try:
        token = json.loads(store().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not token.get("access_token"):
        return None
    return token


def fresh(token: dict | None) -> bool:
    # Treat anything within a minute of expiry as already gone.
    return bool(token) and float(token.get("expires_at") or 0) > time.time() + 60


def clear() -> None:
    try:
        store().unlink(missing_ok=True)
    except OSError:
        pass
