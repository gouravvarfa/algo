"""Sector rotation and steady leaders, computed on the algo server (owner, 8 Dec 2026: 'render band hojata hai mujhe laptop wala system nhi chahiye
tumh directly kardo pick'). A port of the scanner's evening job (scanner backend/eod/rotation.py), so Auto stocks need neither the owner's PC nor Render.

  * members  = app/providers/sector_members.json (the scanner's NSE constituent lists + NSE industry tags; scripts/build_sector_members.py).
               Not used: pvt_bank, healthcare, cpse (as in the scanner). A sector needs >= 3 stocks.
  * now      = per sector the MEDIAN of its members' close-to-close return over 30 / 91 / 182 calendar days (m1 / m3 / m6); only members whose
               last bar is within 10 days of the newest bar count. Leading sector = highest m3 (ties: m6).
  * years    = a stock's calendar-year return counts when it has >= 150 trading days that year; sector year = median of its members; market
               year = median of every member stock. Outperform years = FINISHED years with sector > market.
  * steady leaders ('consistent') = members with data in >= 4 outperform years and liquid (last bar within 10 days, median close x volume of the
               last 63 bars >= 2 crore); excess = stock - sector per outperform year; sorted by hit rate, hits, average excess; top 15 kept.

Finished years never change: they are read once from 2017 (Sahi keeps 10 years) and kept in data/auto_picks/years.json; each evening only the last ~13 months are read.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import statistics
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

MEMBERS_PATH = Path(__file__).parent / "providers" / "sector_members.json"
YEARS_PATH = Path("data/auto_picks/years.json")
SKIP = {"pvt_bank", "healthcare", "cpse"}
FIRST_YEAR = 2017                   # Sahi keeps 10 years of daily candles (checked 8 Dec 2026: from 9 Dec 2016); the scanner uses 2010+
MIN_DAYS_YEAR = 150
MIN_STOCKS = 3
MIN_YEARS = 4
MIN_YEARS_FLOOR = 2
LIQ_RUPEES = 2e7
FRESH_DAYS = 10
TOP_N = 15
RECENT_DAYS = 400
PROGRESS: dict = {"running": False, "done": 0, "total": 0}      # for the developer panel


def sectors() -> dict[str, list[str]]:
    d = json.loads(MEMBERS_PATH.read_text(encoding="utf-8"))["sectors"]
    return {k: v for k, v in d.items() if k not in SKIP}


def year_returns(df: pd.DataFrame, upto_year: int) -> dict[str, float]:
    """Calendar-year close-to-close return (%) for each year < upto_year with >= 150 bars (the first year from its first close)."""
    out = {}
    if not len(df):
        return out
    closes = df["close"]
    prev = None
    for y, g in closes.groupby(closes.index.year):
        if y < upto_year and len(g) >= MIN_DAYS_YEAR:
            base = prev if prev is not None else float(g.iloc[0])
            out[str(y)] = round((float(g.iloc[-1]) / base - 1) * 100, 2)
        prev = float(g.iloc[-1])
    return out


def ret_since(df: pd.DataFrame, days: int) -> float | None:
    if not len(df):
        return None
    last_t, last = df.index[-1], float(df["close"].iloc[-1])
    past = df[df.index <= last_t - pd.Timedelta(days=days)]
    if not len(past):
        return None
    return (last / float(past["close"].iloc[-1]) - 1) * 100


def recent_stats(df: pd.DataFrame, upto_year: int) -> dict:
    """What the evening run needs from the last ~13 months: m1 / m3 / m6, last bar, liquidity, and the year just finished (if it is not stored yet)."""
    if not len(df):
        return {}
    tail = df.iloc[-63:]
    liq = float(statistics.median((tail["close"] * tail["volume"]).tolist())) if "volume" in df and len(tail) else 0.0
    return {"last": df.index[-1].date().isoformat(), "m1": ret_since(df, 30), "m3": ret_since(df, 91), "m6": ret_since(df, 182), "liq": liq,
            "years": year_returns(df, upto_year)}


def _median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def rotation(secs: dict[str, list[str]], years: dict[str, dict[str, float]], recent: dict[str, dict], this_year: int) -> dict:
    """Pure: the scanner's rotation.json fields the picks use (sectors[].key / now / outperform_years / consistent)."""
    newest = max((r["last"] for r in recent.values() if r.get("last")), default=None)
    fresh_from = (dt.date.fromisoformat(newest) - dt.timedelta(days=FRESH_DAYS)).isoformat() if newest else "9999"
    fresh = {s for s, r in recent.items() if r.get("last") and r["last"] >= fresh_from}
    all_members = sorted({s for v in secs.values() for s in v})
    yrs = [str(y) for y in range(FIRST_YEAR, this_year)]
    market = {y: _median([years.get(s, {}).get(y) for s in all_members]) for y in yrs}
    out = []
    for key, mem in secs.items():
        if len(mem) < MIN_STOCKS:
            continue
        now = {k: _median([recent[s][k] for s in mem if s in fresh and recent[s].get(k) is not None]) for k in ("m1", "m3", "m6")}
        now = {k: (round(v, 1) if v is not None else None) for k, v in now.items()}
        sec_year = {y: _median([years.get(s, {}).get(y) for s in mem]) for y in yrs}
        outp = [y for y in yrs if sec_year[y] is not None and market[y] is not None and sec_year[y] > market[y]]
        # the scanner needs 4 outperform years out of 2010+; with 2017+ (Sahi keeps 10 years) a sector may have fewer: then all of them, at least 2
        need = max(MIN_YEARS_FLOOR, min(MIN_YEARS, len(outp)))
        cons = []
        for s in mem:
            r = recent.get(s) or {}
            if s not in fresh or (r.get("liq") or 0) < LIQ_RUPEES:
                continue
            ex = [years[s][y] - sec_year[y] for y in outp if y in years.get(s, {})]
            if len(ex) < need:
                continue
            hits = sum(1 for x in ex if x > 0)
            cons.append({"symbol": s, "hits": hits, "years": len(ex), "hit_rate": round(hits / len(ex) * 100), "avg_excess": round(sum(ex) / len(ex), 1)})
        cons.sort(key=lambda c: (-c["hit_rate"], -c["hits"], -c["avg_excess"]))
        out.append({"key": key, "stocks": len(mem), "now": now, "outperform_years": [int(y) for y in outp], "consistent": cons[:TOP_N]})
    return {"as_of": newest, "sectors": out}


def load_years() -> dict:
    try:
        return json.loads(YEARS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"symbols": {}}


def save_years(d: dict) -> None:
    YEARS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = YEARS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(YEARS_PATH)


async def build(provider, now: dt.datetime, sleep=asyncio.sleep, pace: float = 0.35) -> dict:
    """Read candles (no order, no change) and return the rotation. The first run reads every member from 2010 (a long run, once)."""
    secs = sectors()
    store = load_years()
    yrs = store.setdefault("symbols", {})
    this_year = now.year
    recent: dict[str, dict] = {}
    failed = 0
    todo = sorted({s for v in secs.values() for s in v})
    PROGRESS.update(running=True, done=0, total=len(todo), started=now.isoformat(timespec="minutes"))
    for sym in todo:
        PROGRESS["done"] += 1
        known = yrs.get(sym)
        need_hist = known is None or known.get("_upto", 0) < this_year         # a year finished since: read it once more
        start = dt.datetime(FIRST_YEAR - 1, 12, 1) if known is None else now - dt.timedelta(days=RECENT_DAYS)
        try:
            m = await provider.resolve_equity(sym)
            if m is None:
                raise LookupError("not found")
            df = await provider.get_daily_ohlc_range(m.exch_seg, m.token, start, now)
        except Exception:
            failed += 1
            await sleep(pace)
            continue
        await sleep(pace)
        from app.indicators.confirmed_bars import drop_incomplete_trailing_daily_bar
        df = drop_incomplete_trailing_daily_bar(df, now) if len(df) else df
        st = await asyncio.to_thread(recent_stats, df, this_year)
        recent[sym] = st
        if need_hist:
            merged = {k: v for k, v in (known or {}).items() if k != "_upto"}
            merged.update(st.pop("years", {}) if known is not None else year_returns(df, this_year))
            merged["_upto"] = this_year
            yrs[sym] = merged
    await asyncio.to_thread(save_years, store)
    clean = {s: {k: v for k, v in y.items() if k != "_upto"} for s, y in yrs.items()}
    rot = await asyncio.to_thread(rotation, secs, clean, recent, this_year)       # the maths off the event loop: ticks and pages never wait
    PROGRESS.update(running=False, failed=failed)
    rot["read"], rot["failed"] = len(recent), failed
    return rot
