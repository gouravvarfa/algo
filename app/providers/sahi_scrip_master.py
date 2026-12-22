"""Sahi's scrip master (https://assets.sahi.com/external/instruments.csv): the same lookups the engine makes on Angel One's master
(app/providers/angelone_scrip_master.py), with the same result classes, so a second PaperEngine can run on Sahi data.

The CSV is rebuilt once a day before 06:00 IST and is immutable for the day (docs). Columns are read by header name:
id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size,tick_size,...
`id` is the instrument_id every market-data call takes (the exchange `token` column is NOT accepted by the API).

Tokens handed to the rest of the app are "S" + id ("S1963491"): they can never be mistaken for an Angel One token in the shared candle
store, the live-price maps or the browser stream. Only NSE cash / indices and NFO futures are kept: Sahi's tick stream has no MCX segment
(its ExchangeSegment enum is NSE, BSE, NFO, BFO), so gold and silver stay on Angel One. Of the options (most of the file) only the NIFTY
index options are kept (Channel Break's ATM call / put for a person on Sahi, owner 22 Dec 2026), with their strike and CE / PE.
"""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
import json
import logging
import time
from pathlib import Path

import httpx

from app.providers.angelone_scrip_master import FutureContract, ScripMatch

log = logging.getLogger("sahi")
URL = "https://assets.sahi.com/external/instruments.csv"
CACHE_PATH = Path("data/sahi/instruments.json")
CACHE_VERSION = 3                     # raised whenever parse_csv keeps different rows (2: SENSEX, 5 Dec 2026; 3: NIFTY options, 22 Dec 2026): an older copy is read again
PREFIX = "S"
KEEP_TYPES = {"IDX", "STK", "FUTSTK", "FUTIDX"}
OPTION_UNDERLYINGS = {"NIFTY"}        # index options kept (OPTIDX on NFO): Channel Break (app/channel_break.py)
INDEX_NAMES = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK", "FINNIFTY": "NIFTY FIN SERVICE", "MIDCPNIFTY": "NIFTY MID SELECT",
               "INDIAVIX": "INDIA VIX", "NIFTYIT": "NIFTY IT"}      # Sahi's company_name of each index (checked in instruments.csv, 5 Dec 2026)
# The market bar's indices (engine.TICKER_INDICES keys) by their name in Sahi's list; SENSEX is the one BSE index kept.
TICKER_NAMES = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK", "SENSEX": "SENSEX", "FINNIFTY": "NIFTY FIN SERVICE", "MIDCPNIFTY": "NIFTY MID SELECT",
                "INDIA VIX": "INDIA VIX", "NIFTYNXT50": "NIFTY NEXT 50", "NIFTY MIDCAP 100": "NIFTY MIDCAP 100", "NIFTY SMLCAP 100": "NIFTY SMALLCAP 100",
                "NIFTY IT": "NIFTY IT", "NIFTY AUTO": "NIFTY AUTO", "NIFTY FMCG": "NIFTY FMCG", "NIFTY PHARMA": "NIFTY PHARMA", "NIFTY METAL": "NIFTY METAL",
                "NIFTY ENERGY": "NIFTY ENERGY", "NIFTY REALTY": "NIFTY REALTY", "NIFTY MEDIA": "NIFTY MEDIA", "NIFTY PSU BANK": "NIFTY PSU BANK",
                "NIFTY INFRA": "NIFTY INFRASTRUCTURE"}
BSE_INDICES = {"SENSEX"}
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

_rows: list[dict] | None = None
_loaded_for: str | None = None        # the trading day (06:00 IST to 06:00 IST) the rows belong to
_lock = asyncio.Lock()


def token_of(instrument_id) -> str:
    return f"{PREFIX}{int(instrument_id)}"


def id_of(token: str) -> int:
    t = str(token)
    if not t.upper().startswith(PREFIX):
        raise ValueError(f"not a Sahi token: {token!r}")
    return int(t[1:])


def is_sahi_token(token) -> bool:
    t = str(token)
    return len(t) > 1 and t[0] in "Ss" and t[1:].isdigit()


def _trading_day(now: dt.datetime | None = None) -> str:
    now = (now or dt.datetime.now(IST)).astimezone(IST)
    return (now - dt.timedelta(hours=6)).date().isoformat()


def _iso_expiry(raw: str) -> str:
    raw = (raw or "").strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _num(raw, cast=float, default=0):
    try:
        return cast(float(raw))
    except (TypeError, ValueError):
        return default


def parse_csv(text: str) -> list[dict]:
    """The rows the app needs, as small dicts (NSE cash + indices, NFO futures, the NIFTY index options with strike / opt)."""
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        it = (r.get("instrument_type") or "").strip().upper()
        opt = it == "OPTIDX" and (r.get("underlying_symbol") or "").strip().upper() in OPTION_UNDERLYINGS
        if it not in KEEP_TYPES and not opt:
            continue
        seg = (r.get("segment") or "").strip().upper()
        if opt and seg != "NFO":
            continue
        if it == "STK" and seg != "NSE":
            continue
        if it == "IDX" and not (seg == "NSE" or (seg == "BSE" and (r.get("company_name") or "").strip().upper() in BSE_INDICES)):
            continue
        if it in ("FUTSTK", "FUTIDX") and seg != "NFO":
            continue
        try:
            iid = int(r["id"])
        except (KeyError, TypeError, ValueError):
            continue
        row = {"id": iid, "symbol": (r.get("symbol") or "").strip().upper(), "name": (r.get("company_name") or "").strip().upper(),
               "underlying": (r.get("underlying_symbol") or "").strip().upper(), "segment": seg, "type": it,
               "expiry": _iso_expiry(r.get("expiry_date") or ""), "lot_size": _num(r.get("lot_size"), int, 0),
               "tick_size": round(_num(r.get("tick_size"), float, 0.0), 4), "series": (r.get("series") or "").strip().upper()}
        if opt:
            row["strike"] = round(_num(r.get("strike_price"), float, 0.0), 2)
            row["opt"] = (r.get("option_type") or "").strip().upper()
            if row["opt"] not in ("CE", "PE") or row["strike"] <= 0 or not row["expiry"]:
                continue
        out.append(row)
    return out


def _read_cache() -> dict:
    return json.loads(CACHE_PATH.read_text())


async def _download(transport: httpx.AsyncBaseTransport | None = None) -> str:
    async with httpx.AsyncClient(timeout=60.0, transport=transport, follow_redirects=True) as client:
        resp = await client.get(URL)
    resp.raise_for_status()
    return resp.text


async def rows(transport: httpx.AsyncBaseTransport | None = None, now: dt.datetime | None = None) -> list[dict]:
    """Today's rows: from memory, else today's cached copy on disk, else one download (shared by concurrent callers)."""
    global _rows, _loaded_for
    day = _trading_day(now)
    if _rows is not None and _loaded_for == day:
        return _rows
    async with _lock:
        if _rows is not None and _loaded_for == day:
            return _rows
        try:
            cached = await asyncio.to_thread(_read_cache)          # ~10 MB: off the event loop, so live ticks never wait for it
            if cached.get("day") == day and cached.get("rows") and cached.get("version") == CACHE_VERSION:
                _rows, _loaded_for = cached["rows"], day
                return _rows
        except (OSError, ValueError):
            pass
        t0 = time.monotonic()
        try:
            parsed = await asyncio.to_thread(parse_csv, await _download(transport))   # ~110k lines: off the event loop
        except Exception as exc:
            if _rows is not None:                    # yesterday's list is still right for every contract that has not expired
                log.warning("Sahi scrip master download failed (%s); keeping the previous list", str(exc)[:80])
                return _rows
            try:
                cached = json.loads(CACHE_PATH.read_text())
                if cached.get("rows"):
                    log.warning("Sahi scrip master download failed (%s); using the copy of %s", str(exc)[:80], cached.get("day"))
                    _rows, _loaded_for = cached["rows"], None
                    return _rows
            except (OSError, ValueError):
                pass
            raise
        _rows, _loaded_for = parsed, day
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps({"day": day, "version": CACHE_VERSION, "rows": parsed}))
            tmp.replace(CACHE_PATH)
        except OSError:
            log.warning("could not store the Sahi scrip master copy")
        log.info("Sahi scrip master: %d rows kept in %.1f s", len(parsed), time.monotonic() - t0)
        return _rows


def _reset_for_tests(data: list[dict] | None = None, day: str | None = None) -> None:
    global _rows, _loaded_for
    _rows, _loaded_for = data, day


async def resolve_index(name: str) -> ScripMatch | None:
    want = INDEX_NAMES.get(name.upper(), name.upper())
    for r in await rows():
        if r["type"] == "IDX" and (r["name"] == want or r["name"].replace(" ", "") == want.replace(" ", "")):
            return ScripMatch(token=token_of(r["id"]), trading_symbol=name.upper(), exch_seg="BSE" if r.get("segment") == "BSE" else "NSE")
    return None


async def ticker_indices(labels: dict[str, tuple[str, str, str]]) -> dict[str, tuple[str, str, str]]:
    """The market bar for the Sahi engine: {key: (exchange, Sahi token, label)} for every key of `labels` (engine.TICKER_INDICES) found in
    Sahi's list; a missing one is left out (never guessed)."""
    by_name = {r["name"]: r for r in await rows() if r["type"] == "IDX"}
    out = {}
    for key, (_ex, _tok, label) in labels.items():
        r = by_name.get(TICKER_NAMES.get(key, ""))
        if r is not None:
            out[key] = ("BSE" if r.get("segment") == "BSE" else "NSE", token_of(r["id"]), label)
    return out


async def resolve_equity(symbol: str) -> ScripMatch | None:
    s = symbol.upper()
    hits = [r for r in await rows() if r["type"] == "STK" and r["symbol"] == s]
    hits.sort(key=lambda r: r["series"] != "EQ")      # the EQ series first
    return ScripMatch(token=token_of(hits[0]["id"]), trading_symbol=s, exch_seg="NSE") if hits else None


async def option_rows(underlying: str) -> list[dict]:
    """The kept index options of an underlying (OPTION_UNDERLYINGS): rows with id, symbol, expiry (ISO), strike, opt (CE / PE), lot_size."""
    u = underlying.upper()
    return [r for r in await rows() if r["type"] == "OPTIDX" and r["underlying"] == u]


async def get_future_contracts(underlying: str) -> list[FutureContract]:
    u = underlying.upper()
    out = [FutureContract(underlying=u, trading_symbol=r["symbol"], token=token_of(r["id"]), exch_seg="NFO", expiry=r["expiry"],
                          is_index=r["type"] == "FUTIDX", lot_size=int(r["lot_size"]), tick_size=float(r["tick_size"]))
           for r in await rows() if r["type"] in ("FUTSTK", "FUTIDX") and r["underlying"] == u and r["expiry"]]
    return sorted(out, key=lambda c: c.expiry)


async def resolve_stock_future(symbol: str) -> ScripMatch | None:
    today = dt.datetime.now(IST).date().isoformat()
    live = [c for c in await get_future_contracts(symbol) if c.expiry >= today]
    if not live:
        return None
    c = live[0]
    return ScripMatch(token=c.token, trading_symbol=c.trading_symbol, exch_seg=c.exch_seg)
