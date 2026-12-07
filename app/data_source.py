"""Market data per person: Angel One (the default) or Sahi. A person's choice is the user setting "data_source".

Two paper engines run side by side:
  * the Angel One engine: everybody on Angel One, every MCX (gold / silver) strategy, and EVERY real order. Nothing here changes it.
  * the Sahi engine (only once the admin has saved a Sahi API key): the NSE / NFO strategies of the people who chose Sahi, with Sahi candles and
    Sahi live ticks, its own files under data/sahi/, no shadow account. Its strategies feed the SAME real executor as Angel One's: a person on Sahi who
    saved their OWN Sahi API key trades real in their own Sahi account (NSE / NFO); without that key Sahi is charts and paper only.
MCX stays on Angel One for everybody: Sahi's tick stream has no MCX segment.

Rules that keep real money on Angel One: a person whose account is in effective REAL mode cannot switch to Sahi, and a person on Sahi cannot switch
to REAL (app/broker/api.py asks real_blocked_by_source). Switching moves the person's NSE / NFO strategies to the other engine (same symbol, lots,
timeframe and history start); the strategy's paper history is replayed there from that source's candles.

EngineGroup stands where app.main.engine used to be a single PaperEngine: lookups search both engines, an add goes to the person's engine, and
everything else (the market bar, index charts, the real executor, the shadow account) is the Angel One engine's, exactly as before.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import time
from collections import ChainMap
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth_api import db, require
from app.paper_trading.engine import ALL
from app.providers.commodities import COMMODITIES
from app.providers.sahi_scrip_master import is_sahi_token
from app.services import sahi_credential_store

log = logging.getLogger("data_source")
router = APIRouter()
ANGEL, SAHI = "angel", "sahi"
SETTING = "data_source"
SAHI_DIR = Path("data/sahi")
SAHI_PATHS = {"STATE_PATH": SAHI_DIR / "watchlist.json", "SNAPSHOT_DIR": SAHI_DIR / "snapshots", "CONTRACTS_PATH": SAHI_DIR / "contracts.json",
              "INDEX_CLOSE_PATH": SAHI_DIR / "index_close.json", "JOURNAL_PATH": SAHI_DIR / "journal.jsonl", "JOURNAL_SEEN": SAHI_DIR / "journal_seen.json"}
CACHE_S = 5.0
_cache: dict[str, tuple[float, str]] = {}

group: "EngineGroup | None" = None           # set by app.main


# ------------------------------------------------------------------------------------------------------------------ the choice
def _read(c, user_id: str) -> str:
    r = c.execute("SELECT value_json FROM user_settings WHERE user_id=? AND key=?", (user_id, SETTING)).fetchone()
    try:
        v = json.loads(r["value_json"]) if r else ANGEL
    except (ValueError, TypeError):
        v = ANGEL
    return SAHI if v == SAHI else ANGEL


def source_of(user_id: str | None, c=None) -> str:
    """The person's market data source; anything unreadable is Angel One (the safe default)."""
    if not user_id:
        return ANGEL
    hit = _cache.get(user_id)
    if hit and time.monotonic() - hit[0] < CACHE_S and c is None:
        return hit[1]
    try:
        if c is not None:
            v = _read(c, user_id)
        else:
            from app.db import platform_db
            conn = platform_db.connect()
            try:
                v = _read(conn, user_id)
            finally:
                conn.close()
    except Exception:
        log.warning("could not read the data source of %s; using Angel One", user_id)
        return ANGEL
    _cache[user_id] = (time.monotonic(), v)
    return v


def _write(c, user_id: str, value: str) -> None:
    c.execute("INSERT INTO user_settings (user_id, key, value_json, updated_at) VALUES (?,?,?,?) "
              "ON CONFLICT(user_id, key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
              (user_id, SETTING, json.dumps(value), time.time()))
    c.commit()
    _cache.pop(user_id, None)


def real_blocked_by_source(user_id: str, c=None) -> str | None:
    """Why REAL may not be switched on because of the data source (None = no objection)."""
    if source_of(user_id, c) == SAHI:
        from app.broker import sahi_keys
        close = c is None
        if close:
            from app.db import platform_db
            c = platform_db.connect()
        try:
            if not sahi_keys.connected(c, user_id):
                return "On Sahi, real orders go to your own Sahi account: save your own Sahi API key first (Settings, Sahi trading key)."
        finally:
            if close:
                c.close()
    return None


def runs_on_sahi(symbol: str) -> bool:
    """MCX gold / silver can never run on Sahi (no MCX in Sahi's tick stream)."""
    return symbol.strip().upper() not in COMMODITIES


# ------------------------------------------------------------------------------------------------------------------ feeds
class _Listeners(list):
    """engine.feed.listeners.append(fn) on the group registers fn on every feed, also on a Sahi feed started later."""

    def __init__(self, g: "EngineGroup") -> None:
        super().__init__()
        self._g = g

    def append(self, fn) -> None:
        super().append(fn)
        for e in self._g.engines():
            if fn not in e.feed.listeners:
                e.feed.listeners.append(fn)


class _Latest:
    def __init__(self, router: "FeedRouter") -> None:
        self._r = router

    def get(self, token, default=None):
        return self._r.feed_for(token).latest.get(token, default)

    def __contains__(self, token) -> bool:
        return token in self._r.feed_for(token).latest

    def __getitem__(self, token):
        return self._r.feed_for(token).latest[token]


class _Builder:
    def __init__(self, router: "FeedRouter") -> None:
        self._r = router

    def minutes(self, token: str):
        return self._r.feed_for(token).builder.minutes(token)


class FeedRouter:
    """One feed object for the browser stream and the chart routes: Sahi tokens ("S" + id) go to the Sahi feed, everything else to Angel One's."""

    def __init__(self, g: "EngineGroup") -> None:
        self._g = g
        self.listeners = _Listeners(g)
        self.latest = _Latest(self)
        self.builder = _Builder(self)

    def feed_for(self, token):
        s = self._g.sahi
        return s.feed if s is not None and is_sahi_token(token) else self._g.angel.feed

    def subscribe(self, exch_seg: str, token: str) -> None:
        if is_sahi_token(token) and self._g.sahi is None:
            return                                   # no Sahi engine (no key): nothing to subscribe to
        self.feed_for(token).subscribe(exch_seg, token)

    def age(self, token):
        return self.feed_for(token).age(token)

    def healthy(self, token=None) -> bool:
        return self.feed_for(token).healthy(token) if token else self._g.angel.feed.healthy()

    @property
    def connected(self) -> bool:
        return self._g.angel.feed.connected

    def status(self) -> dict:
        d = dict(self._g.angel.feed.status())
        if self._g.sahi is not None:
            d["sahi"] = self._g.sahi.feed.status()
        return d

    def __getattr__(self, name):
        return getattr(self._g.angel.feed, name)


# ------------------------------------------------------------------------------------------------------------------ the engines
class EngineGroup:
    def __init__(self, angel) -> None:
        self.angel = angel
        self.sahi = None
        self.feed = FeedRouter(self)

    def engines(self) -> list:
        return [e for e in (self.angel, self.sahi) if e is not None]

    def __getattr__(self, name):                     # real, ticker, index_chart, index_quote, shadow_view, adopt_orphans, last_tick, sweep_stats ...
        return getattr(self.angel, name)

    @property
    def instruments(self):
        return ChainMap(*[e.instruments for e in self.engines()])

    @property
    def snapshots(self):
        return ChainMap(*[e.snapshots for e in self.engines()])

    @property
    def errors(self):
        return ChainMap(*[e.errors for e in self.engines()])

    @property
    def faults(self):
        return ChainMap(*[e.faults for e in self.engines()])

    def engine_of(self, instrument_id: str):
        for e in self.engines():
            if instrument_id in e.instruments:
                return e
        return None

    def owned(self, instrument_id: str, owner):
        e = self.engine_of(instrument_id)
        return e.owned(instrument_id, owner) if e is not None else None

    def remove(self, instrument_id: str, owner=ALL) -> bool:
        e = self.engine_of(instrument_id)
        return e.remove(instrument_id, owner=owner) if e is not None else False

    async def refresh_one(self, inst) -> None:
        e = self.engine_of(inst.id)
        if e is not None:
            await e.refresh_one(inst)

    def target_for(self, owner: str | None, symbol: str):
        if self.sahi is not None and owner and runs_on_sahi(symbol) and source_of(owner) == SAHI:
            return self.sahi
        return self.angel

    async def add(self, symbol: str, instrument_type: str, timeframe: str, size: int, lookback_days, owner: str | None = None):
        return await self.target_for(owner, symbol).add(symbol, instrument_type, timeframe, size, lookback_days, owner=owner)

    def journal(self, limit: int = 300, owner=ALL) -> list[dict]:
        parts = [e.journal(limit, owner=owner) for e in self.engines()]
        if len(parts) == 1:
            return parts[0]
        merged = [x for p in parts for x in p]
        merged.sort(key=lambda e: str(e.get("at", "")), reverse=True)
        return merged[:limit]

    def overview(self, owner=ALL) -> dict:
        own = owner
        a = self.angel.overview(owner=own)
        for it in a["items"]:
            it["source"] = ANGEL
        if self.sahi is None:
            return a
        b = self.sahi.overview(owner=own)
        if not b["items"]:
            return a
        for it in b["items"]:
            it["source"] = SAHI
        items = a["items"] + b["items"]
        stats = [i["stats"] for i in items if i["stats"]]
        trades = sum(s["live_trades"] for s in stats)
        wins = sum(s["live_wins"] for s in stats)
        out = dict(a)
        out["items"] = items
        out["feeds"] = {ANGEL: a["feed"], SAHI: b["feed"]}
        if not a["items"]:
            out["feed"] = b["feed"]
        out["last_tick"] = max(x for x in (a.get("last_tick"), b.get("last_tick"), "") if x is not None) or None
        out["totals"] = {
            "live_realized": round(sum(s["live_realized"] for s in stats), 2),
            "unrealized": round(sum(s["unrealized"] for s in stats), 2),
            "live_trades": trades,
            "live_win_rate": round(wins / trades * 100.0, 1) if trades else None,
            "open_positions": len([i for i in items if i["position"]]),
        }
        return out

    # ---- the Sahi engine
    def start_sahi(self) -> bool:
        """Start the Sahi engine once a key exists (at start-up, or right after the admin saved one). True = running."""
        if self.sahi is not None:
            return True
        if not sahi_credential_store.is_configured():
            return False
        from app.live.sahi_ticks import SahiTickFeed
        from app.paper_trading.engine import PaperEngine
        from app.providers import sahi_scrip_master
        from app.providers.sahi_provider import SahiProvider
        e = PaperEngine(SahiProvider(), source=SAHI, paths=SAHI_PATHS, scrip=sahi_scrip_master, feed_factory=SahiTickFeed,
                        index_tokens={}, ticker_indices={})
        for fn in self.feed.listeners:
            e.feed.listeners.append(fn)
        e.real = getattr(self.angel, "real", None)       # one real executor: it sends each order to the broker of the instrument's contract
        self.sahi = e
        e.start()
        self._idx_task = asyncio.ensure_future(attach_sahi_indices(e))
        log.info("Sahi engine started (%d strategies)", len(e.instruments))
        return True

    async def stop_sahi(self) -> None:
        t = getattr(self, "_idx_task", None)
        if t is not None:
            t.cancel()
        e, self.sahi = self.sahi, None
        if e is not None:
            await e.stop()


async def attach_sahi_indices(e, tries: int = 6, wait: float = 60.0) -> bool:
    """Give the Sahi engine its own market bar and index prices (Sahi tokens), so a person on Sahi sees those from Sahi too. Needs Sahi's
    instrument list; if it cannot be read the bar stays empty for Sahi users (they get Angel One's bar) and it is tried again a few times."""
    from app.paper_trading.engine import TICKER_INDICES
    from app.providers import sahi_scrip_master as sm
    for n in range(tries):
        try:
            t = await sm.ticker_indices(TICKER_INDICES)
            break
        except Exception as exc:
            log.warning("Sahi market bar: instrument list not read (%s); again in %.0f s", str(exc)[:80], wait)
            await asyncio.sleep(wait)
    else:
        return False
    idx = {k: t[k][:2] for k in ("BANKNIFTY", "NIFTY") if k in t}
    e._index_tokens, e._ticker_indices = idx, t
    for ex, tok in idx.values():
        e.feed.subscribe(ex, tok)
    for key, (ex, tok, _label) in t.items():
        if key not in idx:
            e.feed.display_only.add(tok)
        e.feed.subscribe(ex, tok)
    log.info("Sahi market bar: %d indices", len(t))
    return True


def market_engine(owner):
    """The engine whose market bar / index charts a person sees: Sahi's for a person on Sahi once its bar is ready, else Angel One's."""
    g = group
    if g is None:
        return None
    if owner and g.sahi is not None and getattr(g.sahi, "_ticker_indices", None) and source_of(owner) == SAHI:
        return g.sahi
    return g.angel


# ------------------------------------------------------------------------------------------------------------------ switching
def _lookback_days(inst) -> int:
    try:
        start = dt.datetime.fromisoformat(inst.from_date).date()
    except ValueError:
        return 0
    return max(1, (dt.date.today() - start).days)


async def move_strategies(g: EngineGroup, user_id: str, to: str) -> dict:
    """Move the person's strategies that may run on `to` from the other engine: added there first (same symbol, type, timeframe, lots and
    history start), then removed here. A strategy that cannot be added there stays where it is and is reported."""
    from app.paper_trading.engine import PaperError
    src, dst = (g.angel, g.sahi) if to == SAHI else (g.sahi, g.angel)
    moved, kept = [], []
    if src is None or dst is None:
        return {"moved": moved, "kept": kept}
    for inst in [i for i in list(src.instruments.values()) if i.owner == user_id]:
        if to == SAHI and not runs_on_sahi(inst.symbol):
            kept.append({"symbol": inst.symbol, "why": "gold / silver (MCX) stay on Angel One: Sahi has no MCX live feed"})
            continue
        size = inst.lots if inst.instrument_type == "FUTURE" and inst.lots else inst.quantity
        try:
            new = await dst.add(inst.symbol, inst.instrument_type, inst.timeframe, size, _lookback_days(inst), owner=user_id,
                                added_at=inst.added_at, from_date=inst.from_date)        # the same strategy, not a new one that starts flat
        except (PaperError, Exception) as exc:
            kept.append({"symbol": inst.symbol, "why": str(exc)[:160]})
            continue
        if getattr(inst, "long_only", False):
            new.long_only = True                                                         # 'Only BUY' moves with the strategy
            dst._save()
            await dst.refresh_one(new)
        src.remove(inst.id, owner=user_id)
        moved.append({"symbol": inst.symbol, "from": inst.id, "to": new.id})
    return {"moved": moved, "kept": kept}


class SourceBody(BaseModel):
    source: str = Field(pattern="^(angel|sahi)$")


def _uid(request: Request) -> str:
    u = getattr(request.state, "user", None)
    if u is None:
        raise HTTPException(401, "Login required.")
    return u["id"]


@router.get("/api/me/data-source")
def get_my_source(request: Request, c=Depends(db)):
    uid = _uid(request)
    from app.broker import sahi_keys
    return {"source": source_of(uid, c), "sahi_available": bool(group is not None and group.sahi is not None), "sahi_trading": sahi_keys.connected(c, uid),
            "sahi_configured": sahi_credential_store.is_configured()}


@router.put("/api/me/data-source")
async def put_my_source(body: SourceBody, request: Request, c=Depends(db)):
    uid = _uid(request)
    if group is None:
        raise HTTPException(503, "engine not running")
    cur = source_of(uid, c)
    if body.source == cur:
        return {"source": cur, "moved": [], "kept": []}
    if body.source == SAHI and group.sahi is None:
        raise HTTPException(409, "Sahi market data is not set up yet: the admin has to save a Sahi API key first.")
    from app.broker import store
    if store.effective_mode(store.row(c, uid)) == "real":
        # real orders follow the source (Angel One, or the person's own Sahi account): never changed under a live account
        raise HTTPException(409, "Your account is in REAL mode. Switch back to PAPER first, change the market data, then turn REAL on again.")
    rt = getattr(group.angel, "real", None)
    # gold / silver never move off Angel One, so their open real positions do not stop a switch (owner, 6 Dec 2026, Yogesh's halted GOLDTEN)
    busy = [s for s in (rt.has_open(c, uid) if rt is not None else []) if runs_on_sahi(s)]
    if busy:
        raise HTTPException(409, f"A real position or order is still open in {', '.join(busy)}. Close it first: it belongs to the broker it was opened at.")
    result = await move_strategies(group, uid, body.source)
    _write(c, uid, body.source)
    from app.db import audit
    audit.append(c, "me.data_source", actor_id=uid, actor_role=(getattr(request.state, "user", None) or {}).get("role", ""), target_type="user",
                 target_id=uid, detail={"from": cur, "to": body.source, "moved": len(result["moved"]), "kept": len(result["kept"])})
    return {"source": body.source, **result}


# ------------------------------------------------------------------------------------------------------------------ the admin's key
class SahiKeyBody(BaseModel):
    key_id: str = Field(min_length=6, max_length=200, pattern=r"^pk_[A-Za-z0-9_\-]+$")
    secret: str = Field(min_length=10, max_length=500)
    totp_secret: str | None = Field(default=None, max_length=200)


# ------------------------------------------------------------------------------------------------------------------ a person's OWN key (real orders)
@router.get("/api/me/sahi-key")
def my_sahi_key(request: Request, c=Depends(db)):
    from app.broker import sahi_keys
    return sahi_keys.public(sahi_keys.row(c, _uid(request)))


@router.put("/api/me/sahi-key")
async def my_sahi_key_save(body: SahiKeyBody, request: Request, c=Depends(db)):
    """A person's own Sahi API key, for REAL orders in their own Sahi account. Saved only after Sahi minted a token with the order scopes AND
    answered a funds read with it. Nothing is ordered here. The secret and the TOTP key are encrypted and never sent back."""
    from app.broker import sahi_broker, sahi_keys
    from app.providers.sahi_client import TRADE_SCOPES, SahiApiError, SahiClient
    from app.services.sahi_credential_store import SahiCredentials
    uid = _uid(request)
    totp = (body.totp_secret or "").replace(" ", "").upper() or None
    creds = SahiCredentials(key_id=body.key_id.strip(), secret=body.secret.strip(), totp_secret=totp)
    try:
        cl = SahiClient(creds=lambda: creds, scopes=TRADE_SCOPES)
        await cl.token()
        await cl.call("GET", "/v1/funds", "funds")
    except SahiApiError as exc:
        hint = " The key needs the scopes orders.write, orders.read, positions.read and funds.read (chosen when the key is made)." if exc.status in (401, 403) else ""
        raise HTTPException(400, f"Sahi did not accept this key: {exc}.{hint}")
    sahi_keys.save(c, uid, creds.key_id, creds.secret, totp)
    sahi_broker.forget(uid)
    from app.db import audit
    audit.append(c, "me.sahi_key", actor_id=uid, actor_role=(getattr(request.state, "user", None) or {}).get("role", ""), target_type="user", target_id=uid,
                 detail={"totp": bool(totp), "action": "saved"})
    return sahi_keys.public(sahi_keys.row(c, uid))


@router.delete("/api/me/sahi-key")
def my_sahi_key_remove(request: Request, c=Depends(db)):
    from app.broker import sahi_broker, sahi_keys, store
    uid = _uid(request)
    rt = getattr(getattr(group, "angel", None), "real", None) if group is not None else None
    busy = rt.has_open(c, uid) if rt is not None else []
    if busy and source_of(uid, c) == SAHI:
        raise HTTPException(409, f"A real position or order is still open in {', '.join(busy)}: close it first, the app needs this key to manage it.")
    if source_of(uid, c) == SAHI and store.effective_mode(store.row(c, uid)) == "real":
        store.set_mode(c, uid, "paper", "sahi key removed")
    sahi_keys.delete(c, uid)
    sahi_broker.forget(uid)
    from app.db import audit
    audit.append(c, "me.sahi_key", actor_id=uid, actor_role=(getattr(request.state, "user", None) or {}).get("role", ""), target_type="user", target_id=uid,
                 detail={"action": "removed"})
    return {"configured": False}


@router.get("/api/admin/sahi")
def sahi_status(actor=Depends(require("system.manage"))):
    out = sahi_credential_store.status()
    out["engine_running"] = bool(group is not None and group.sahi is not None)
    if group is not None and group.sahi is not None:
        out["feed"] = group.sahi.feed.status()
        out["strategies"] = len(group.sahi.instruments)
    return out


@router.put("/api/admin/sahi")
async def sahi_save(body: SahiKeyBody, actor=Depends(require("system.manage")), c=Depends(db)):
    """Saved only after a real token mint worked with it; the secret is never sent back."""
    from app.providers.sahi_client import SahiApiError, mint
    totp = (body.totp_secret or "").replace(" ", "").upper() or None
    try:
        await mint(body.key_id.strip(), body.secret.strip(), totp)
    except SahiApiError as exc:
        raise HTTPException(400, f"Sahi did not accept this key: {exc}")
    sahi_credential_store.save_credentials(sahi_credential_store.SahiCredentials(
        key_id=body.key_id.strip(), secret=body.secret.strip(), totp_secret=totp, connected_at=dt.datetime.now(dt.timezone.utc).isoformat()))
    from app.db import audit
    audit.append(c, "admin.sahi_key", actor_id=actor["id"], actor_role=actor["role"], target_type="system", target_id="sahi",
                 detail={"actor": actor["username"], "totp": bool(totp)})
    started = group.start_sahi() if group is not None else False
    if group is not None and group.sahi is not None:
        group.sahi.provider.reset_session()          # a new key: the next call mints with it
    return {**sahi_credential_store.status(), "engine_running": started}


@router.delete("/api/admin/sahi")
async def sahi_remove(actor=Depends(require("system.manage")), c=Depends(db)):
    """Everybody on Sahi goes back to Angel One (their strategies move back), then the Sahi engine stops and the key is deleted."""
    back = []
    if group is not None and group.sahi is not None:
        users = sorted({i.owner for i in group.sahi.instruments.values() if i.owner})
        for r in c.execute("SELECT user_id FROM user_settings WHERE key=?", (SETTING,)).fetchall():
            if source_of(r["user_id"], c) == SAHI and r["user_id"] not in users:
                users.append(r["user_id"])
        for uid in users:
            res = await move_strategies(group, uid, ANGEL)
            _write(c, uid, ANGEL)
            back.append({"user_id": uid, "moved": len(res["moved"]), "kept": len(res["kept"])})
        await group.stop_sahi()
    else:
        c.execute("UPDATE user_settings SET value_json=? WHERE key=?", (json.dumps(ANGEL), SETTING))
        c.commit()
        _cache.clear()
    sahi_credential_store.clear_credentials()
    from app.db import audit
    audit.append(c, "admin.sahi_key_removed", actor_id=actor["id"], actor_role=actor["role"], target_type="system", target_id="sahi",
                 detail={"actor": actor["username"], "users_moved_back": len(back)})
    return {"configured": False, "users_moved_back": back}


# ------------------------------------------------------------------------------------------------------------------ developer panel
def _sahi_client():
    e = group.sahi if group is not None else None
    return getattr(getattr(e, "provider", None), "client", None)


@router.get("/api/dev/sahi")
def dev_sahi(_=Depends(require("system.read")), c=Depends(db)):
    """Everything about the Sahi data side in one place: the key (masked), the engine, its live stream, the API calls it made, the instrument
    list, who uses Sahi and their strategies. Nothing here is a secret and nothing is sent to Sahi."""
    from app.providers import sahi_scrip_master as sm
    names = {r["id"]: r["username"] for r in c.execute("SELECT id, username FROM users")}
    users = [{"username": names.get(r["user_id"], r["user_id"][:6]), "user_id": r["user_id"]}
             for r in c.execute("SELECT user_id, value_json FROM user_settings WHERE key=?", (SETTING,)) if r["value_json"] == json.dumps(SAHI)]
    e = group.sahi if group is not None else None
    out: dict = {"key": sahi_credential_store.status(), "engine_running": e is not None}
    cl = _sahi_client()
    if cl is not None:
        now = time.time()
        out["api"] = {"mints_24h": len([t for t in cl.mint_times if now - t < 86400]), "mint_limit": 100, "last_mint_at": cl.mint_times[-1] if cl.mint_times else None,
                      "token_expires_at": cl.token_expires_at(), "calls": cl.calls, "last_error": cl.last_error,
                      "groups": [{"group": k, **v} for k, v in sorted(cl.stats.items())]}
    if e is not None:
        out["feed"] = e.feed.status()
        insts = []
        for i in e.instruments.values():
            s = e.snapshots.get(i.id) or {}
            insts.append({"id": i.id, "symbol": i.symbol, "type": i.instrument_type, "timeframe": i.timeframe, "trading_symbol": i.trading_symbol, "token": i.token,
                          "owner": names.get(i.owner, (i.owner or "")[:6]), "ltp": s.get("ltp"), "updated_at": s.get("updated_at"), "candles": len(s.get("candles") or []),
                          "latest_top": s.get("latest_top"), "latest_bottom": s.get("latest_bottom"), "position": (s.get("position") or {}).get("direction"),
                          "error": e.errors.get(i.id)})
        out["strategies"] = sorted(insts, key=lambda x: (x["owner"] or "", x["symbol"]))
        for u in users:
            u["strategies"] = len([i for i in e.instruments.values() if i.owner == u["user_id"]])
    out["users"] = [{k: v for k, v in u.items() if k != "user_id"} for u in users]
    out["scrip_master"] = {"rows": len(sm._rows) if sm._rows is not None else None, "day": sm._loaded_for}
    return out


@router.post("/api/dev/sahi/probe")
async def dev_sahi_probe(actor=Depends(require("system.manage")), c=Depends(db)):
    """One live NIFTY 50 price from Sahi, timed (token login + LTP call). Read-only."""
    cl = _sahi_client()
    if cl is None:
        raise HTTPException(409, "The Sahi engine is not running (no Sahi key saved).")
    from app.providers import sahi_scrip_master as sm
    t0 = time.perf_counter()
    try:
        await cl.token()
        t1 = time.perf_counter()
        m = await sm.resolve_index("NIFTY")
        px = (await cl.ltp([sm.id_of(m.token)])).get(sm.id_of(m.token)) if m else None
        out = {"ok": px is not None, "token_ms": round((t1 - t0) * 1000, 1), "ltp_ms": round((time.perf_counter() - t1) * 1000, 1), "nifty": px[0] if px else None}
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    from app.db import audit
    audit.append(c, "dev.sahi_probe", actor_id=actor["id"], actor_role=actor["role"], target_type="system", target_id="sahi", detail={"ok": out["ok"]})
    return out
