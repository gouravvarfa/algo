"""One Red filter report (owner, 18 Dec 2026: "filter karne ke liya 40 ya 60 ke ass pass support le toh wah trade or best horahe hai ajj ki
candel backtest karo"). PAPER research only: nothing here trades.

After the close (15:31 IST) the day's 3-minute candles of NIFTY and of the NIFTY calls near the money (the expiry One Red trades) are read
from the data source, One Red is replayed as the live runner plays it (the ATM call's own premium chart: 1+ green then one red, BUY above
the red high, stop = red low, ladder 1:1.5, 1:2, 1:3 ..., no entry after 15:00, out 15:15, the watched strike moves only 40+ NIFTY points
away and never while a setup waits) and every trade is tagged with the "40 / 60" supports at its red candle:

  * EMA 40 / EMA 60 of the call's premium: the red candle's low comes down to the average (within 2%) and it closes above it.
  * EMA 40 / EMA 60 of NIFTY: the same on the index (within 10 points).
  * RSI(14) of the premium near 40 (35-45) or near 60 (55-65) at the red candle.

The report says, for each filter, how many of the day's trades it keeps and their result in R (1 R = the planned risk, 1% of capital).
One day is a handful of trades: a report to watch over many days, not a verdict.
Candles: a bar's stop is taken before its high when both are inside one bar (the cautious reading); entry at the red high (or the open when
the bar opens above it).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

from app import one_red as R

log = logging.getLogger(__name__)

STUDY_DIR = Path("data/one_red/study")
RUN_AFTER = dt.time(15, 31)
EMA_NEAR_PCT = 0.02          # premium: low within 2% of the EMA
EMA_NEAR_PTS = 10.0          # NIFTY: low within 10 points of the EMA
FILTERS = ["all", "prem_ema40", "prem_ema60", "nifty_ema40", "nifty_ema60", "rsi40", "rsi60", "any_40_60"]


def ema(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = []
    k, e = 2 / (n + 1), None
    for i, v in enumerate(values):
        e = v if e is None else e + k * (v - e)
        out.append(e if i >= n - 1 else None)
    return out


def rsi(values: list[float], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) <= n:
        return out
    gains = [max(values[i] - values[i - 1], 0) for i in range(1, len(values))]
    losses = [max(values[i - 1] - values[i], 0) for i in range(1, len(values))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(values)):
        if i > n:
            ag = (ag * (n - 1) + gains[i - 1]) / n
            al = (al * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def with_indicators(bars: list[dict]) -> dict:
    """bars (t, open, high, low, close; oldest first, earlier days included for the warm-up) -> {t: bar + ema40, ema60, rsi}."""
    closes = [b["close"] for b in bars]
    e40, e60, r14 = ema(closes, 40), ema(closes, 60), rsi(closes, 14)
    return {b["t"]: {**b, "ema40": e40[i], "ema60": e60[i], "rsi": r14[i]} for i, b in enumerate(bars)}


def tags(cb: dict, nb: dict | None) -> dict:
    """The "40 / 60" supports at a red candle: cb = the call's bar (with indicators), nb = NIFTY's bar at the same time."""
    def near_prem(e):
        return e is not None and cb["low"] <= e * (1 + EMA_NEAR_PCT) and cb["close"] >= e
    def near_nifty(e):
        return nb is not None and e is not None and nb["low"] <= e + EMA_NEAR_PTS and nb["close"] >= e
    r = cb.get("rsi")
    t = {"prem_ema40": near_prem(cb.get("ema40")), "prem_ema60": near_prem(cb.get("ema60")),
         "nifty_ema40": near_nifty((nb or {}).get("ema40")), "nifty_ema60": near_nifty((nb or {}).get("ema60")),
         "rsi40": r is not None and 35 <= r <= 45, "rsi60": r is not None and 55 <= r <= 65}
    t["any_40_60"] = any(t.values())
    return t


def replay(day: dt.date, nifty: dict, calls: dict[float, dict]) -> list[dict]:
    """One Red over one day. nifty = {t: bar}, calls = {strike: {t: bar}} (with indicators). Returns the trades with their tags."""
    times = sorted(t for t in nifty if t.date() == day and R.SESSION_OPEN <= t.time() < R.SESSION_CLOSE)
    if not times or not calls:
        return []
    strikes = sorted(calls)
    atm = lambda px: min(strikes, key=lambda k: abs(k - px))
    watch = atm(nifty[times[0]]["open"])
    sig: dict = {"greens": 0, "setup": None}
    pos: dict | None = None
    trades: list[dict] = []
    for t in times:
        nb = nifty[t]
        cb = calls.get(watch, {}).get(t)
        end = t + dt.timedelta(minutes=3)
        # ---- the open trade, on its own call's bar
        if pos is not None:
            b = calls[pos["strike"]].get(t)
            if b is not None:
                if b["low"] <= pos["stop"]:
                    fill = min(b["open"], pos["stop"])
                    _close(pos, trades, t, fill, "STOP" if not pos["level"] else f"TRAIL {R.rr_text(pos['level'])}")
                    pos = None
                else:
                    R.trail(pos, b["high"])
                    if end.time() >= R.EXIT_AT:
                        _close(pos, trades, t, b["close"], "15:15")
                        pos = None
        # ---- the entry: the watched call trades above the red high
        elif sig["setup"] and cb is not None:
            s = sig["setup"]
            if t.time() >= R.LAST_ENTRY:
                sig["setup"] = None
            elif cb["high"] > s["high"]:
                fill = max(cb["open"], round(s["high"] + 0.05, 2))
                pos = {"strike": watch, "entered": t, "entry": fill, "nifty_entry": nb["close"], "stop": s["low"], "r_pts": round(fill - s["low"], 2),
                       "level": 0, "red": s["t"], "tags": s["tags"], "basis": "option"}
                R.trail(pos, fill)
                sig["setup"], sig["greens"] = None, 0
                if cb["low"] <= pos["stop"] and cb["close"] <= pos["stop"]:
                    _close(pos, trades, t, cb["close"], "STOP")
                    pos = None
                else:
                    R.trail(pos, cb["close"])
                continue                                    # the entry bar is not also a setup bar
        # ---- the bar through the setup machine (flat = no open trade)
        if cb is not None:
            ev = R.on_bar(sig, {"t": t, "open": cb["open"], "high": cb["high"], "low": cb["low"], "close": cb["close"]}, pos is None)
            if ev == "setup":
                sig["setup"]["tags"] = tags(cb, nb)
                sig["setup"]["strike"] = watch
                sig["setup"]["rsi"] = None if cb.get("rsi") is None else round(cb["rsi"], 1)
        # ---- the watched strike moves (never while a setup waits)
        if not sig["setup"] and abs(nb["close"] - watch) >= R.SWITCH_POINTS and atm(nb["close"]) != watch:
            watch, sig["greens"] = atm(nb["close"]), 0
    if pos is not None:
        last = max(calls[pos["strike"]])
        _close(pos, trades, last, calls[pos["strike"]][last]["close"], "DAY END")
    return trades


def _close(p: dict, trades: list, t: dt.datetime, fill: float, why: str) -> None:
    r = p["r_pts"] or 0
    trades.append({"strike": p["strike"], "red": p["red"][11:16], "in": p["entered"].strftime("%H:%M"), "out": t.strftime("%H:%M"),
                   "entry": p["entry"], "stop0": round(p["entry"] - r, 2), "exit": round(fill, 2), "why": why,
                   "r": round((fill - p["entry"]) / r, 2) if r > 0 else 0.0, "tags": p["tags"]})


def summary(trades: list[dict]) -> list[dict]:
    out = []
    for f in FILTERS:
        ts = trades if f == "all" else [x for x in trades if x["tags"].get(f)]
        out.append({"filter": f, "trades": len(ts), "wins": sum(1 for x in ts if x["r"] > 0), "total_r": round(sum(x["r"] for x in ts), 2),
                    "avg_r": round(sum(x["r"] for x in ts) / len(ts), 2) if ts else None})
    return out


def frame_bars(df) -> list[dict]:
    return [{"t": (t.to_pydatetime().replace(tzinfo=None)), "open": float(r.open), "high": float(r.high), "low": float(r.low), "close": float(r.close)}
            for t, r in df.iterrows()]


async def fetch(group, runner, day: dt.date) -> tuple[dict, dict[float, dict], str]:
    """The day's 3-minute candles (4 days back for the averages) of NIFTY and of the calls within 150 points of the day's range."""
    sahi = getattr(group, "sahi", None) if group is not None else None
    angel = getattr(group, "angel", None) if group is not None else None

    async def get(exch: str, token: str, sahi_token: str | None):
        if sahi is not None and sahi_token:
            return frame_bars(await sahi.provider.get_intraday_ohlc(exch, sahi_token, "THREE_MINUTE", 4, include_partial=False)), "Sahi"
        return frame_bars(await angel._candles(exch, token, "THREE_MINUTE", 4, include_partial=False)), "Angel One"

    sidx = None
    if sahi is not None:
        from app.providers import sahi_scrip_master
        m = await sahi_scrip_master.resolve_index(R.SYMBOL)
        sidx = m.token if m else None
    nb, src = await get("NSE", R.TOKEN, sidx)
    nifty = with_indicators(nb)
    today = [b for b in nb if b["t"].date() == day]
    if not today:
        return nifty, {}, src
    lo, hi = min(b["low"] for b in today), max(b["high"] for b in today)
    c = getattr(runner, "calls", None)
    if not c or c.get("day") != day.isoformat():
        await runner.atm_call(day)
        c = getattr(runner, "calls", None) or {}
    ids = {}
    if sahi is not None:
        if R._SAHI_IDS["day"] != day.isoformat():
            from app.providers import sahi_scrip_master
            import asyncio
            R._SAHI_IDS["ids"] = await asyncio.to_thread(R.sahi_ids_from_csv, await sahi_scrip_master._download())
            R._SAHI_IDS["day"] = day.isoformat()
        ids = R._SAHI_IDS["ids"]
    calls = {}
    for k, v in sorted((c.get("strikes") or {}).items()):
        if lo - 150 <= k <= hi + 150:
            sid = ids.get(str(v["token"]))
            try:
                bars, _ = await get("NFO", v["token"], f"S{sid}" if sid else None)
            except Exception as exc:
                log.warning("one red study: candles for %s refused: %s", k, str(exc)[:80])
                continue
            calls[float(k)] = with_indicators(bars)
    return nifty, calls, src


async def run(group, runner, day: dt.date) -> dict:
    nifty, calls, src = await fetch(group, runner, day)
    trades = replay(day, nifty, calls)
    out = {"day": day.isoformat(), "made": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "source": src, "expiry": (getattr(runner, "calls", None) or {}).get("expiry"),
           "strikes": sorted(calls), "trades": trades, "summary": summary(trades)}
    STUDY_DIR.mkdir(parents=True, exist_ok=True)
    (STUDY_DIR / f"{day.isoformat()}.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    log.info("one red study %s: %d trades from %d calls (%s)", day, len(trades), len(calls), src)
    return out


def latest() -> dict | None:
    files = sorted(STUDY_DIR.glob("*.json")) if STUDY_DIR.exists() else []
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


async def loop(group, runner) -> None:
    """Once a trading day after 15:31 IST (also right after a restart later that day)."""
    import asyncio
    from app.paper_trading.engine import now_ist
    await asyncio.sleep(60)
    while True:
        now = now_ist()
        day = now.date()
        if now.weekday() < 5 and now.time() >= RUN_AFTER and not (STUDY_DIR / f"{day.isoformat()}.json").exists():
            try:
                await run(group, runner, day)
            except Exception:
                log.exception("one red study failed")
                await asyncio.sleep(600)
        await asyncio.sleep(120)
