"""The admin's Sahi API key (one key for the whole server, like the Angel One data account): key id, secret and, for a TOTP key, the TOTP setup key.

Stored on the server only, in data/sahi_credentials.json (owner read/write only where the OS allows it). The API never sends the secret or the
TOTP setup key back: status() shows the key id masked. Market data needs only the key's `marketdata.read` scope; nothing here can place an order.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel

CREDENTIAL_PATH = Path("data/sahi_credentials.json")


class SahiCredentials(BaseModel):
    key_id: str                      # pk_...
    secret: str                      # sahi_sk_...
    totp_secret: str | None = None   # the TOTP setup key (base32) of a TOTP key; None = a Regular key approved each day in the Sahi dashboard
    connected_at: str | None = None  # set only after a real, successful token mint


def get_credentials() -> SahiCredentials | None:
    try:
        return SahiCredentials.model_validate(json.loads(CREDENTIAL_PATH.read_text()))
    except (OSError, ValueError):
        return None


def save_credentials(creds: SahiCredentials) -> None:
    CREDENTIAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CREDENTIAL_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(creds.model_dump(), indent=2))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(CREDENTIAL_PATH)


def clear_credentials() -> None:
    try:
        CREDENTIAL_PATH.unlink()
    except FileNotFoundError:
        pass


def is_configured() -> bool:
    return get_credentials() is not None


def mask(key_id: str) -> str:
    return key_id[:5] + "…" + key_id[-4:] if len(key_id) > 10 else "…"


def status() -> dict:
    c = get_credentials()
    if c is None:
        return {"configured": False}
    return {"configured": True, "key_id": mask(c.key_id), "totp": bool(c.totp_secret), "connected_at": c.connected_at}
