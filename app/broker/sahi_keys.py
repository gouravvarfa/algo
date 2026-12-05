"""A person's own Sahi API key (key id, secret, TOTP setup key), for REAL orders in their own Sahi account. Encrypted at rest; no API returns the
secret or the TOTP key. Charts and paper strategies on Sahi use the admin's single key (app/services/sahi_credential_store.py), never this one."""
from __future__ import annotations

import time

from app.security import crypto
from app.services.sahi_credential_store import SahiCredentials, mask


def save(c, user_id: str, key_id: str, secret: str, totp_secret: str | None, status: str = "connected", message: str | None = None) -> None:
    now = time.time()
    c.execute("INSERT INTO user_sahi_key (user_id, key_id, secret_enc, totp_enc, status, status_message, last_checked_at, updated_at) VALUES (?,?,?,?,?,?,?,?) "
              "ON CONFLICT(user_id) DO UPDATE SET key_id=excluded.key_id, secret_enc=excluded.secret_enc, totp_enc=excluded.totp_enc, status=excluded.status, "
              "status_message=excluded.status_message, last_checked_at=excluded.last_checked_at, updated_at=excluded.updated_at",
              (user_id, key_id, crypto.encrypt(secret), crypto.encrypt(totp_secret) if totp_secret else None, status, message, now, now))
    c.commit()
    from app.broker import store
    store.ensure_sahi_row(c, user_id)            # the row that carries the admin's real-access grant, for a person without Angel One


def delete(c, user_id: str) -> bool:
    n = c.execute("DELETE FROM user_sahi_key WHERE user_id=?", (user_id,)).rowcount
    c.commit()
    return n > 0


def row(c, user_id: str):
    return c.execute("SELECT * FROM user_sahi_key WHERE user_id=?", (user_id,)).fetchone()


def connected(c, user_id: str) -> bool:
    r = row(c, user_id)
    return r is not None and r["status"] == "connected"


def credentials(c, user_id: str) -> SahiCredentials | None:
    r = row(c, user_id)
    if r is None:
        return None
    return SahiCredentials(key_id=r["key_id"], secret=crypto.decrypt(r["secret_enc"]), totp_secret=crypto.decrypt(r["totp_enc"]) if r["totp_enc"] else None)


def public(r) -> dict:
    if r is None:
        return {"configured": False}
    return {"configured": True, "key_id": mask(r["key_id"]), "totp": bool(r["totp_enc"]), "status": r["status"], "status_message": r["status_message"],
            "last_checked_at": r["last_checked_at"], "updated_at": r["updated_at"]}
