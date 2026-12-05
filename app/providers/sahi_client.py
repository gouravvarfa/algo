"""Sahi market-data client (docs.sahi.com, API v1): token mint, candles, LTP. Read-only: nothing in this module can place an order.

Hosts (from the docs and the official SDK sahiapi 0.5.0, app.sahi.env): REST https://direct.sahi.com/v1/..., token mint
https://apis.sahi.com/api/v1/apikeys/token, tick stream wss://direct.sahi.com/v1/stream/marketdata (app/live/sahi_ticks.py).

Auth: POST the key id + secret (+ a 6-digit TOTP for a TOTP key) to the mint endpoint; the answer's access_token is sent as
`Authorization: Bearer ...` on every call and lasts until the next 06:00 IST. There is no refresh token: a 401 means mint again.
At most 100 mints per key per day, so the token is cached and reused.

Prices come in integer PAISE and times in UTC epoch milliseconds; this module turns them into rupees and IST.
Rate limits used here (docs): candles 2/s (250/min), LTP and quotes 1/s. A 429 carries Retry-After (seconds).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable
from zoneinfo import ZoneInfo

import httpx

from app.services import sahi_credential_store

log = logging.getLogger("sahi")
IST = ZoneInfo("Asia/Kolkata")
API_BASE = "https://direct.sahi.com"
AUTH_BASE = "https://apis.sahi.com"
MINT_PATH = "/api/v1/apikeys/token"
USER_AGENT = "algo-trading-app/1.0 python-httpx"     # the stream's CDN refuses an upgrade without a User-Agent (SDK ws_client.py); sent on REST too
SCOPES = ["marketdata.read"]                         # the admin's key: market data only, it never gets order rights
TRADE_SCOPES = ["orders.write", "orders.read", "positions.read", "funds.read"]   # a person's OWN key, for real orders in their own Sahi account
MAX_CANDLES = 2500                                   # per response (docs); a longer range is paged backwards
MIN_GAP = {"candles": 0.55, "ltp": 1.05, "quotes": 1.05, "orders": 0.15, "reads": 0.25, "funds": 1.05}   # seconds between calls of one group (2/s and 1/s, with a small margin)
TOKEN_EARLY_S = 120                                  # mint a new token this long before the old one expires
SIZES = {"ONE_MINUTE": "1m", "THREE_MINUTE": "3m", "FIVE_MINUTE": "5m", "FIFTEEN_MINUTE": "15m", "THIRTY_MINUTE": "30m",
         "ONE_HOUR": "1h", "ONE_DAY": "1d"}           # the app's (Angel One) interval names -> Sahi candle sizes


class SahiApiError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.retry_after = status, code, retry_after


class SahiNotConfigured(SahiApiError):
    pass


@dataclass
class SahiToken:
    access_token: str
    expires_at: dt.datetime          # aware

    def fresh(self, now: dt.datetime | None = None) -> bool:
        now = now or dt.datetime.now(dt.timezone.utc)
        return (self.expires_at - now).total_seconds() > TOKEN_EARLY_S


def _err(resp: httpx.Response, what: str) -> SahiApiError:
    try:
        body = resp.json()
    except ValueError:
        body = {}
    code = str(body.get("code") or "") or None
    msg = str(body.get("message") or "") or resp.text[:120]
    ra = resp.headers.get("Retry-After")
    try:
        retry_after = float(ra) if ra is not None else None
    except ValueError:
        retry_after = None
    return SahiApiError(f"Sahi {what}: HTTP {resp.status_code} {code or ''} {msg}".strip(), resp.status_code, code, retry_after)


def _parse_expiry(raw: Any) -> dt.datetime:
    try:
        t = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=IST)
    except ValueError:
        return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)


async def mint(key_id: str, secret: str, totp_secret: str | None = None, transport: httpx.AsyncBaseTransport | None = None,
               scopes: list[str] | None = None) -> SahiToken:
    """One token for the day. A TOTP key sends the current 6-digit code; a Regular key must not send one (docs)."""
    body: dict[str, Any] = {"key_id": key_id, "secret": secret, "scopes": scopes or SCOPES}
    if totp_secret:
        from app.providers.angelone_client import generate_totp
        body["totp"] = generate_totp(totp_secret)
    async with httpx.AsyncClient(timeout=20.0, transport=transport, headers={"User-Agent": USER_AGENT}) as client:
        try:
            resp = await client.post(AUTH_BASE + MINT_PATH, json=body)
        except httpx.HTTPError as exc:
            raise SahiApiError(f"Could not reach Sahi: {exc}") from exc
    if resp.status_code != 200:
        e = _err(resp, "login")
        if resp.status_code == 403:
            e = SahiApiError("Sahi login refused (403): a Regular key must be approved in the Sahi API dashboard today, or use a TOTP key.",
                             403, e.code, e.retry_after)
        raise e
    data = resp.json()
    tok = data.get("access_token")
    if not tok:
        raise SahiApiError("Sahi login answered without an access token")
    if "expires_at" in data:
        exp = _parse_expiry(data["expires_at"])
    else:
        exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=float(data.get("expires_in") or 3600))
    return SahiToken(tok, exp)


def to_ist(ms: int | float) -> dt.datetime:
    return dt.datetime.fromtimestamp(float(ms) / 1000.0, IST)


class SahiClient:
    """One cached token for the whole server, a gap between calls of the same group, one re-mint on a 401."""

    def __init__(self, creds: Callable[[], sahi_credential_store.SahiCredentials | None] = sahi_credential_store.get_credentials,
                 transport: httpx.AsyncBaseTransport | None = None, sleep=asyncio.sleep, clock=time.monotonic, scopes: list[str] | None = None) -> None:
        self._creds, self._transport, self._sleep, self._clock = creds, transport, sleep, clock
        self._scopes = scopes
        self._token: SahiToken | None = None
        self._mint_lock = asyncio.Lock()
        self._gate: dict[str, tuple[asyncio.Lock, list[float]]] = {}
        self.mints = 0
        self.mint_times: list[float] = []            # wall-clock times of the token logins (Sahi allows 100 a day)
        self.calls = 0
        self.last_error: str | None = None
        self.stats: dict[str, dict] = {}             # per group (candles / ltp): calls, errors, rate_limited, timings (developer panel)

    # ---- token
    async def token(self) -> str:
        if self._token is not None and self._token.fresh():
            return self._token.access_token
        async with self._mint_lock:
            if self._token is None or not self._token.fresh():
                c = self._creds()
                if c is None:
                    raise SahiNotConfigured("No Sahi API key is set (admin: Settings, Sahi data key).")
                self._token = await mint(c.key_id, c.secret, c.totp_secret, transport=self._transport, scopes=self._scopes)
                self.mints += 1
                now = time.time()
                self.mint_times = [t for t in self.mint_times if now - t < 86400] + [now]
            return self._token.access_token

    def reset_token(self) -> None:
        self._token = None

    def token_expires_at(self) -> float | None:
        return self._token.expires_at.timestamp() if self._token is not None and self._token.expires_at else None

    def _note(self, group: str, ms: float, error: str | None = None, limited: bool = False) -> None:
        st = self.stats.setdefault(group, {"calls": 0, "errors": 0, "rate_limited": 0, "last_at": None, "last_ms": None, "max_ms": None, "last_error": None, "last_error_at": None})
        st["calls"] += 1
        st["last_at"], st["last_ms"] = time.time(), round(ms, 1)
        st["max_ms"] = round(max(st["max_ms"] or 0, ms), 1)
        if error:
            st["errors"] += 1
            st["last_error"], st["last_error_at"] = error[:200], time.time()
        if limited:
            st["rate_limited"] += 1

    # ---- REST
    async def _wait_turn(self, group: str) -> None:
        lock, last = self._gate.setdefault(group, (asyncio.Lock(), [float("-inf")]))
        async with lock:
            wait = MIN_GAP.get(group, 1.0) - (self._clock() - last[0])
            if wait > 0:
                await self._sleep(wait)
            last[0] = self._clock()

    def _done_turn(self, group: str) -> None:
        """The gap is counted from the ANSWER too: two calls sent 0.55 s apart can reach Sahi closer together (network jitter), and Sahi
        answered 429 to the third 1-minute page of a strategy on the 5 Dec 2026 restart."""
        g = self._gate.get(group)
        if g is not None:
            g[1][0] = max(g[1][0], self._clock())

    async def get(self, path: str, params: Any, group: str) -> dict:
        return await self.call("GET", path, group, params=params)

    async def call(self, method: str, path: str, group: str, params: Any = None, body: dict | None = None) -> dict:
        """One REST call. A 401 mints once and repeats; a 429 waits once and repeats (both mean Sahi did not take the request). A network error
        raises SahiApiError with status None: for an ORDER write that means the outcome is unknown (the caller treats it so)."""
        relogged = limited = False
        while True:
            tok = await self.token()
            await self._wait_turn(group)
            self.calls += 1
            t0 = time.perf_counter()
            async with httpx.AsyncClient(timeout=20.0, transport=self._transport, headers={"User-Agent": USER_AGENT}) as client:
                try:
                    resp = await client.request(method, API_BASE + path, params=params, json=body, headers={"Authorization": f"Bearer {tok}"})
                except httpx.HTTPError as exc:
                    self.last_error = f"network: {exc}"
                    self._note(group, (time.perf_counter() - t0) * 1000, self.last_error)
                    raise SahiApiError(f"Could not reach Sahi: {exc}") from exc
                finally:
                    self._done_turn(group)
            ms = (time.perf_counter() - t0) * 1000
            if resp.status_code == 401 and not relogged:
                relogged = True
                self._note(group, ms, "401: token expired, logging in again")
                self.reset_token()                    # expired or revoked: one fresh mint, then the same call once more
                continue
            if resp.status_code == 429 and not limited:
                limited = True                        # rate limited: wait what Sahi asks (Retry-After, at most 5 s) and send the same call once more
                e = _err(resp, path)
                self._note(group, ms, str(e), limited=True)
                await self._sleep(min(5.0, max(0.5, e.retry_after if e.retry_after is not None else 1.0)))
                continue
            if resp.status_code not in (200, 201, 204):
                e = _err(resp, path)
                self.last_error = str(e)
                self._note(group, ms, str(e), limited=resp.status_code == 429)
                raise e
            self.last_error = None
            self._note(group, ms)
            if resp.status_code == 204 or not resp.content:
                return {}
            return resp.json()

    async def candles(self, instrument_id: int, size: str, start: dt.datetime, end: dt.datetime, max_pages: int = 40,
                      include_partial: bool = False) -> list[list]:
        """[ts_ms, open, high, low, close, volume] in paise, oldest first, for [start, end]. A range past 2500 candles is paged backwards
        (the answer holds the most recent 2500 and has_more: the next request ends just before the first candle received)."""
        lo, hi = int(start.timestamp() * 1000), int(end.timestamp() * 1000)
        pages: list[list] = []
        for _ in range(max_pages):
            params = {"instrument_id": int(instrument_id), "size": size, "from": lo, "to": hi}
            if include_partial and not pages:            # only the newest page can hold the forming candle
                params["include_partial"] = "true"
            data = await self.get("/v1/marketdata/candles", params, "candles")
            rows = data.get("candles") or []
            if not rows:
                break
            pages.append(rows)
            if not data.get("has_more"):
                break
            hi = int(rows[0][0]) - 1
            if hi < lo:
                break
        out: list[list] = []
        for page in reversed(pages):
            out.extend(page)
        seen, uniq = set(), []
        for r in out:                                   # pages never overlap by the docs; a repeated timestamp is dropped anyway
            if r[0] not in seen:
                seen.add(r[0])
                uniq.append(r)
        return uniq

    async def ltp(self, instrument_ids: list[int]) -> dict[int, tuple[float, dt.datetime | None]]:
        """Last traded price in rupees (and its time, None for an index) per instrument id; unknown ids are left out."""
        out: dict[int, tuple[float, dt.datetime | None]] = {}
        ids = [int(i) for i in instrument_ids]
        for k in range(0, len(ids), 100):
            data = (await self.get("/v1/marketdata/ltp", [("i", i) for i in ids[k:k + 100]], "ltp")).get("data") or {}
            for key, v in data.items():
                if v and v.get("last_trade_price") is not None:
                    t = v.get("last_trade_time")
                    out[int(key)] = (float(v["last_trade_price"]) / 100.0, to_ist(t) if t else None)
        return out
