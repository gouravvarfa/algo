"""Channel Break (owner, 22 Dec 2026): NIFTY FUTURES, 15-minute setups, 3-minute trend-channel break, ATM CALL or PUT. PAPER only.
It replaces One Red and One Red Stocks (owner: "one red hata ke isko dalo"); Auto Stocks stays as it was.

Rules (as researched with the owner on the futures chart, 22 Dec 2026)
  1. Chart: the current-month NIFTY future. 15-minute candles for the setups and the support / resistance lines; 3-minute candles for the
     channel. Candles are built from the future's live ticks; after a restart or a feed gap today's minutes are read from the candle API.
  2. Support / resistance (15 minute, once a day from the 15-minute history before today, the research recipe): swing turns (3 candles each
     side) weighed by recency (half-life 75 candles = 3 days) and by how far price moved away (0.3-3 ATR); a price-density peak with 2+ turns
     within 0.5 ATR is a line; snapped to a round 50 within 0.25 ATR; lines at least 1.2 ATR apart; weak ones (under 25 % of the strongest)
     dropped. Owner: "15 minute chart par bus support mark karna hai".
  3. Setups on a completed 15-minute candle of today:
       * One Red  (1R): 3+ green candles that moved 60+ points, then the first red candle  -> the pullback is watched for a break
       * One Green (1G): 3+ red candles that fell 60+ points, then the first green candle  -> the bounce is watched
       * Resistance rejection (owner: "rasistance se reverse horaha hai toh put me entry"): a red candle that opened and closed under a line
         and reached it (high within 0.15 ATR of it) after a 40+ point move up
  4. Entry (owner: "3 minute par trend line break par karo", "agar niche tute toh put side me entry ho"): on 3-minute candles from the turn
     (the pullback's top / the move's low) the channel = the line through the turn and the tightest swing (wicks, 2+ touches) and the
     parallel line through the other side (1+ touch); all closes inside; not steeper than 0.25 x the 15-minute ATR a candle.
     A 3-minute CLOSE above the channel -> BUY the ATM CALL; a close below -> BUY the ATM PUT. At the close of that candle, until 14:30.
  5. Stop: 1 point beyond the other side of the channel, read on the FUTURE. Target 1:1.5 on the future: the profit is booked there
     (owner, 23 Dec 2026: "pehle wala rule hi kardo", "market 1.5 par aye toh profit book karlena chahiye"; it was 1:2). Out at 15:15.
     One trade at a time: a break while a trade is open is not taken.
  6. Size: risk % of the capital (default 1 % of Rs 1 crore): lots = risk / (DELTA x stop points x lot), never more than the capital pays
     for in premium.
  7. Option Selling (owner, 23 Dec 2026: "directional hedging", "usme hame time decay ka paisa bhi milega", "dono ke P&L alag alag rahe"):
     a second paper book on the SAME breaks, shown as its own tab. A break up -> SELL the PUT one strike under the ATM and BUY the PUT
     HEDGE_GAP points lower (the hedge); a break down -> SELL the CALL one strike over the ATM and BUY the CALL HEDGE_GAP points higher.
     Same stop / 1:1.5 target / 15:15 on the future; same risk % of the capital = the spread's loss at the stop (Black-76 with each leg's
     implied vol), never more lots than an estimated margin the capital covers. Its own switch, position, trades, log and P&L, never mixed
     with Option Buying's. Decided right after the buying entries, so Option Buying's decision time is unchanged.
  8. Expiry Break (owner, 23 Dec 2026: "ek alag algo banao ussi algo application me", "side bar me alag se"): the 5-year study of these
     rules on real option prices (Nov 2021 - Nov 2026: the live rule lost; the breaks paid only on the expiry day) made into a third paper
     book on the SAME breaks, with its own page in the menu. Only on an expiry day of the NIFTY weekly options; only the break in the
     direction of the 15-minute run that made the setup (One Red / a rejection at a resistance -> CALL, One Green -> PUT); BUY the option
     of the expiry that ends TODAY, EXP_ITM points in the money (the CALL under the ATM, the PUT over it), sized by its own delta so the
     stop costs the risk %. No fixed target: the channel stop until a 1-minute close of the future is EXP_TRAIL_AT x the stop distance in
     profit, then the stop goes to the entry and follows EXP_TRAIL_GAP x the stop distance behind the best 1-minute close; out at 15:15.
     Its own switch, position, trades, log and P&L. Decided after the other two books, so their decision times are unchanged.

Data source (owner, 22 Dec 2026: "sahi par bhi option chain aani chahiye agar sahi wala option choose ho or angel one par angel one se sab
aaye"): one runner per market-data source. A person whose data source is Sahi (app/data_source.py) is traded by the Sahi runner: the NIFTY
future, the NIFTY index, the ATM calls / puts, their ticks and candles and the 15-minute lines all come from Sahi (the lines from Angel One's
stored candles of the same contract only when Sahi's cannot be read, and the page says so). Everybody else by the Angel One runner, all from
Angel One. One paper book per person (data/channel_break/state.json, both runners); a trade is always managed by the runner that opened it.
PAPER ONLY: fills are the option's live tick price; nothing here sends an order to any broker.
"""
from __future__ import annotations

import asyncio
import bisect
import datetime as dt
import json
import logging
import math
import time
import uuid
import hashlib
from dataclasses import dataclass
from pathlib import Path

from app import chart_candles, fast_json

log = logging.getLogger(__name__)

STATE_PATH = Path("data/channel_break/state.json")
CONTRACTS = Path("data/nifty_fut/contracts.json")      # written by app/nifty_fut_candles.py (Angel One)
SYMBOL = "NIFTY"
INDEX_TOKEN = "99926000"                                # Angel One's NIFTY 50
DEFAULT_LOT = 65
DEFAULT_CAPITAL = 10_000_000
DEFAULT_RISK_PCT = 1.0
DELTA = 0.5                    # an ATM option moves about half of the future: the loss at the stop is estimated with it
RUN_GREENS, RUN_POINTS = 3, 60.0
REJ_MOVE = 40.0
RR = 1.5                       # the target: RR x the stop distance from the entry (rule 5); was 2.0 until 23 Dec 2026
SESSION_OPEN, LAST_BREAK, EXIT_AT, SESSION_CLOSE = dt.time(9, 15), dt.time(14, 30), dt.time(15, 15), dt.time(15, 30)
ANGEL, SAHI = "angel", "sahi"
POLL_SECONDS = 1.0             # the loop wakes on every tick of the future; with no tick, once a second (exits at 15:15 etc.)
FRESH_SECONDS = 10.0           # a break is traded only when seen within this many seconds of its candle's close
HEADROOM = 12.0                # fake-breakout guard (owner, 28 Dec 2026): skip a break with a 15-minute S/R line this few points ahead of it
ENTRY_TICK_AGE = 15.0          # the option price an entry is filled at is at most this old
EXIT_TICK_AGE = 60.0           # the future / option price an exit is read or filled at is at most this old
GAP_SECONDS = 10.0             # no tick of the future for this long inside the session = the live minutes may have a hole
LIVE_FROM = dt.time(9, 15, 1)  # the day's first tick of the future by then: the live minutes are complete from the open
HIST_RETRY_SECONDS = 30.0      # today's minutes are asked from the candle API at most this often while they are needed
PIN_STRIKES = 5                # strikes each side of the ATM kept subscribed: their live price is in memory when a break comes
# Option Selling (rule 7)
SELL_OTM = 50.0                # the strike sold: one strike out of the money (the PUT under the ATM on a break up, the CALL over it on a break down)
HEDGE_GAP = 300.0              # the hedge bought: this many points farther out than the strike sold
EXPOSURE_PCT = 3.0             # margin estimate (the cap on lots): the spread's most loss + this % of NIFTY on the sold leg (exposure margin)
# Expiry Break (rule 8)
EXP_ITM = 100.0                # the option bought: this many points in the money (2 strikes), of the expiry that ends today
EXP_TRAIL_AT = 1.5             # once the future's 1-minute close is this many x the stop distance in profit: the stop to the entry ...
EXP_TRAIL_GAP = 1.5            # ... and then this many x the stop distance behind the best 1-minute close (never back)
EXP_PIN = 3                    # strikes each side of the in-the-money ones kept subscribed on an expiry day
ATM_HOLD = 10.0                # the option charts move to the next strike only when NIFTY is this many points past the halfway mark (display only)
OPT_REFRESH = 600.0            # an option chart's minutes are asked from the candle API again after this many seconds (when the live ones miss the day)
OPT_RETRY = 30.0               # ... and after only this many when the last ask failed or gave nothing
OPT_GAP = 1.0                  # seconds between two option charts' asks: one at a time, never a burst (Angel One pauses every candle ask after a refusal)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_M1, _M3, _M15 = dt.timedelta(minutes=1), dt.timedelta(minutes=3), dt.timedelta(minutes=15)


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
def _naive(t: dt.datetime) -> dt.datetime:
    return t.replace(tzinfo=None) if getattr(t, "tzinfo", None) else t


def bars(minutes: list[tuple], day: dt.date, now: dt.datetime, tf: int, partial: bool = False) -> list[dict]:
    """tf-minute candles of `day` from 1-minute bars (t, o, h, l, c), aligned to 09:15; only completed ones unless partial."""
    out: dict[dt.datetime, dict] = {}
    for m in minutes:
        t = m[0].replace(tzinfo=None) if getattr(m[0], "tzinfo", None) else m[0]
        if t.date() != day or not (SESSION_OPEN <= t.time() < SESSION_CLOSE):
            continue
        k = (t.hour * 60 + t.minute - (9 * 60 + 15)) // tf
        s = dt.datetime.combine(day, SESSION_OPEN) + dt.timedelta(minutes=tf * k)
        b = out.get(s)
        if b is None:
            out[s] = {"t": s, "open": m[1], "high": m[2], "low": m[3], "close": m[4]}
        else:
            b["high"], b["low"], b["close"] = max(b["high"], m[2]), min(b["low"], m[3]), m[4]
    now = now.replace(tzinfo=None) if now.tzinfo else now
    return [b for s, b in sorted(out.items()) if partial or s + dt.timedelta(minutes=tf) <= now]


def atr(rows: list[dict], n: int = 14) -> float:
    if len(rows) < 2:
        return 0.0
    tr = [max(r["high"] - r["low"], abs(r["high"] - p["close"]), abs(r["low"] - p["close"])) for p, r in zip(rows, rows[1:])]
    tr = tr[-n:]
    return sum(tr) / len(tr)


def levels(rows: list[dict], view: int = 200, sw: int = 3, half_life: float = 75.0) -> list[dict]:
    """Support / resistance lines from 15-minute candles (oldest first): [{price, touches}] low to high. See rule 2."""
    import numpy as np
    n = len(rows)
    if n < 2 * sw + 20:
        return []
    H = np.array([r["high"] for r in rows]); L = np.array([r["low"] for r in rows]); C = np.array([r["close"] for r in rows])
    tr = np.maximum(H[1:] - L[1:], np.maximum(abs(H[1:] - C[:-1]), abs(L[1:] - C[:-1])))
    A = np.r_[np.full(14, tr[:14].mean()), np.convolve(tr, np.ones(14) / 14, "valid")]
    a = float(A[-1])
    piv = []
    for i in range(sw, n - sw):
        for v, hi in ((H[i], True), (L[i], False)):
            w = (H if hi else L)[i - sw:i + sw + 1]
            if v != (w.max() if hi else w.min()):
                continue
            j = slice(i + 1, min(n, i + 10))
            away = (v - L[j].min()) if hi else (H[j].max() - v)
            piv.append((float(v), i, 0.5 ** ((n - 1 - i) / half_life) * min(3.0, max(0.3, away / A[i]))))
    if not piv or a <= 0:
        return []
    p = np.array([x[0] for x in piv]); wt = np.array([x[2] for x in piv])
    lo, hi = L[-view:].min() - 2 * a, H[-view:].max() + 2 * a
    grid = np.arange(lo, hi, a / 20)
    dens = (wt[None, :] * np.exp(-0.5 * ((grid[:, None] - p[None, :]) / (0.25 * a)) ** 2)).sum(axis=1)
    found = []
    for k in range(1, len(grid) - 1):
        if not (dens[k] >= dens[k - 1] and dens[k] > dens[k + 1]):
            continue
        near = [x for x in piv if abs(x[0] - grid[k]) <= 0.5 * a]
        if len(near) < 2:
            continue
        line = float(grid[k])
        r = round(line / 50) * 50
        if abs(r - line) <= 0.25 * a:
            line = float(r)
        found.append({"price": round(line, 2), "score": float(dens[k]), "touches": len(near)})
    found.sort(key=lambda x: -x["score"])
    keep: list[dict] = []
    for x in found:
        if all(abs(x["price"] - y["price"]) >= 1.2 * a for y in keep):
            keep.append(x)
    if not keep:
        return []
    top = keep[0]["score"]
    return sorted(({"price": x["price"], "touches": x["touches"]} for x in keep if x["score"] >= 0.25 * top), key=lambda x: x["price"])


def setups(rows: list[dict], lines: list[dict], a: float, day: dt.date) -> list[dict]:
    """The setups of rule 3 on 15-minute candles (oldest first; earlier days count for the runs), only candles of `day`:
    [{t, kind, run_t, high, low, mirror}] (mirror = watch the move UP from its low; else the pullback down from its top)."""
    out, greens, reds, run_lo, run_hi = [], 0, 0, None, None
    used = set()
    for i, b in enumerate(rows):
        o, h, l, c = b["open"], b["high"], b["low"], b["close"]
        today = b["t"].date() == day
        if c > o:
            if reds >= RUN_GREENS and run_hi - min(x["low"] for x in rows[i - reds:i + 1]) >= RUN_POINTS and today:
                out.append({"t": b["t"], "kind": "1G", "run_t": rows[i - reds]["t"], "high": h, "low": l, "mirror": True}); used.add(i)
            reds, run_hi = 0, None
            greens += 1
            run_lo = l if greens == 1 else min(run_lo, l)
        elif c < o:
            if greens >= RUN_GREENS and max(x["high"] for x in rows[i - greens:i + 1]) - run_lo >= RUN_POINTS and today:
                out.append({"t": b["t"], "kind": "1R", "run_t": rows[i - greens]["t"], "high": h, "low": l, "mirror": False}); used.add(i)
            greens, run_lo = 0, None
            reds += 1
            run_hi = h if reds == 1 else max(run_hi, h)
    for i in range(1, len(rows)):
        b = rows[i]
        if i in used or b["t"].date() != day or b["close"] >= b["open"]:
            continue
        for lv in lines:
            P = lv["price"]
            if b["open"] < P and b["close"] < P and b["high"] >= P - 0.15 * a and b["low"] < P - 0.3 * a:
                j0 = max(0, i - 8)
                lo_i = min(range(j0, i + 1), key=lambda j: rows[j]["low"])
                if lo_i < i and b["high"] - rows[lo_i]["low"] >= REJ_MOVE:
                    out.append({"t": b["t"], "kind": f"R{P:.0f}", "run_t": rows[lo_i]["t"], "high": b["high"], "low": b["low"], "mirror": True})
                break
    return sorted(out, key=lambda s: s["t"])


def _flip(rows: list[dict]) -> list[dict]:
    """The chart upside down: a rise becomes a fall (high <-> -low), so one channel routine serves both sides."""
    return [{"t": r["t"], "open": -r["open"], "high": -r["low"], "low": -r["high"], "close": -r["close"]} for r in rows]


def _flip1(r: dict) -> dict:
    return {"t": r["t"], "open": -r["open"], "high": -r["low"], "low": -r["high"], "close": -r["close"]}


def channel(seg: list[dict], m: int, a: float) -> tuple | None:
    """The falling channel on seg[0..m-1] (seg[0] = the top): (y0, k, off) with upper = y0 + k*x, lower = upper + off; None = no clean one."""
    hs = [r["high"] for r in seg[:m]]; ls = [r["low"] for r in seg[:m]]; cs = [r["close"] for r in seg[:m]]
    piv = [p for p in range(2, m - 2) if hs[p] >= max(hs[p - 2:p + 3]) and hs[p] < hs[0]]
    if not piv:
        return None
    k = max((hs[p] - hs[0]) / p for p in piv)
    if abs(k) > 0.25 * a:
        return None
    up = [hs[0] + k * x for x in range(m)]
    off = min(l - u for l, u in zip(ls, up))
    t_up = sum(1 for p in [0] + piv if abs(hs[p] - up[p]) <= 4)
    t_lo = sum(1 for x in range(m) if abs(ls[x] - (up[x] + off)) <= 4)
    if t_up < 2 or t_lo < 1 or any(c > u + 0.01 for c, u in zip(cs, up)) or any(c < u + off - 0.01 for c, u in zip(cs, up)):
        return None
    return hs[0], k, off


def seg_of(m3: list[dict], setup: dict) -> tuple[list[dict] | None, int]:
    """(seg, start): the 3-minute candles the setup's channel is drawn on (upside down for a mirror setup), from the move's turn (the
    pullback's top / the bounce's low) to the newest candle, and the index of the first candle after the setup's own 15-minute candle.
    (None, 0) = no candle of the move yet."""
    rows = _flip(m3) if setup["mirror"] else m3
    red_end = setup["t"] + _M15
    pre = [r for r in rows if setup["run_t"] <= r["t"] < red_end]
    if not pre:
        return None, 0
    post = [r for r in rows if r["t"] >= red_end]
    top = max(range(len(pre)), key=lambda i: (pre[i]["high"], -i))
    seg = pre[top:] + post
    return seg, len(seg) - len(post)


def judge(seg: list[dict], m: int, ch: tuple, mirror: bool) -> dict | None:
    """Candle m of seg against the channel ch = (y0, k, off) made from candles 0..m-1: the break (rule 4) or None.
    -> {t (the breaking candle's start), side CALL / PUT, entry (its close), stop, target, upper, lower, start (the turn's time), slope}."""
    y0, k, off = ch
    up = y0 + k * m
    lo = up + off
    c = seg[m]["close"]
    if c > up:
        side, entry, stop = "CALL", c, lo - 1
    elif c < lo:
        side, entry, stop = "PUT", c, up + 1
    else:
        return None
    if mirror:                                   # back the right way up: the flipped CALL is a PUT
        side, entry, stop = ("PUT" if side == "CALL" else "CALL"), -entry, -stop
        upper, lower = -lo, -up
    else:
        upper, lower = up, lo
    r = abs(entry - stop)
    tgt = entry + RR * r if side == "CALL" else entry - RR * r
    return {"t": seg[m]["t"], "side": side, "entry": round(entry, 2), "stop": round(stop, 2), "target": round(tgt, 2),
            "upper": round(upper, 2), "lower": round(lower, 2), "start": seg[0]["t"], "slope": round(-k if mirror else k, 3)}


def next_channel(seg: list[dict], start: int, a: float) -> tuple | None:
    """The channel the NEXT 3-minute candle (index len(seg)) will be judged against, made only from the candles before it: worked out as
    soon as a candle closes, so the break check at the next close is one comparison. None = too early or no clean channel."""
    m = len(seg)
    return channel(seg, m, a) if m >= max(start, 6) else None


def first_break(m3: list[dict], setup: dict, a: float) -> dict | None:
    """The first 3-minute close outside the setup's channel (rule 4) over the day so far, or None. m3 = today's completed 3-minute candles.
    The live runner judges candle by candle with next_channel + judge; this is the same rule over the whole day (after a restart)."""
    seg, start = seg_of(m3, setup)
    if seg is None or start >= len(seg):
        return None
    for m in range(max(start, 6), len(seg)):
        if seg[m]["t"].time() > LAST_BREAK:
            return None
        ch = channel(seg, m, a)
        if ch:
            br = judge(seg, m, ch, setup["mirror"])
            if br:
                return br
    return None


def boundary(t: dt.datetime, tf: int) -> dt.datetime | None:
    """The newest tf-minute candle boundary (09:15 + n x tf) at or before t (capped at the close); None before the open."""
    open_ = dt.datetime.combine(t.date(), SESSION_OPEN)
    if t < open_:
        return None
    t = min(t, dt.datetime.combine(t.date(), SESSION_CLOSE))
    return open_ + dt.timedelta(minutes=tf * (int((t - open_).total_seconds() // 60) // tf))


def holes(m1: list[tuple], upto: dt.datetime) -> list[dt.datetime]:
    """Minutes from 09:15 up to `upto` (not included) with no 1-minute candle."""
    have = {_naive(m[0]) for m in m1}
    t = dt.datetime.combine(upto.date(), SESSION_OPEN)
    out = []
    while t < upto:
        if t not in have:
            out.append(t)
        t += _M1
    return out


def sizing(capital: float, risk_pct: float, fut_pts: float, lot: int, premium: float | None, delta: float = DELTA) -> dict:
    budget = capital * risk_pct / 100.0
    per_lot = delta * fut_pts * lot
    by_risk = math.floor(budget / per_lot) if per_lot > 0 else 0
    by_cash = math.floor(capital / (premium * lot)) if premium and lot else by_risk
    lots = max(0, min(by_risk, by_cash))
    return {"lots": lots, "qty": lots * lot, "risk_rs": round(lots * per_lot, 2), "budget": round(budget, 2),
            "premium_rs": round(lots * lot * premium, 2) if premium else None, "cash_capped": lots < by_risk}


def exit_reason(p: dict, fut: float, now: dt.datetime) -> str | None:
    call = p["side"] == "CALL"
    if (fut <= p["stop"]) if call else (fut >= p["stop"]):
        return "STOP"
    if (fut >= p["target"]) if call else (fut <= p["target"]):
        return f"TARGET 1:{RR:g}"
    if now.time() >= EXIT_AT:
        return "15:15"
    if p["entered"][:10] != now.date().isoformat():
        return "NEXT DAY"
    return None


def est_costs(entry: float, exit_: float, qty: int) -> dict:
    """Estimated round-trip costs (as the backtests): STT 0.1 % of the sell, exchange 0.03503 %, Rs 40 brokerage, GST 18 %, stamp; slippage 1 pt."""
    ex = 0.0003503 * (entry + exit_) * qty
    charges = 0.001 * exit_ * qty + ex + 40 + 0.18 * (ex + 40) + 0.00003 * entry * qty
    return {"charges": round(charges, 2), "slippage": round(1.0 * qty, 2)}


# ---- Option Selling (rule 7): pure, tested
def _ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def black(fwd: float, k: float, vol: float, t: float, cp: str) -> float:
    """Black-76 price of a CE / PE on the forward `fwd`, `t` years to go (no discounting over a few days)."""
    if t <= 0 or vol <= 0:
        return max(0.0, fwd - k) if cp == "CE" else max(0.0, k - fwd)
    v = vol * math.sqrt(t)
    d1 = (math.log(fwd / k) + 0.5 * v * v) / v
    d2 = d1 - v
    return fwd * _ncdf(d1) - k * _ncdf(d2) if cp == "CE" else k * _ncdf(-d2) - fwd * _ncdf(-d1)


def implied_vol(px: float, fwd: float, k: float, t: float, cp: str) -> float | None:
    """The vol at which black() gives `px` (0.5 % .. 300 %), or None when no vol gives it (a price at / under its intrinsic). Newton's
    steps from the price curve's turning point (they close in from one side, a few steps: ~10 µs); bisection if they ever leave the range."""
    if not (px > 0 and fwd > 0 and k > 0 and t > 0):
        return None
    if px <= (max(0.0, fwd - k) if cp == "CE" else max(0.0, k - fwd)) or black(fwd, k, 3.0, t, cp) < px:
        return None
    lf, st = math.log(fwd / k), math.sqrt(t)
    vol = math.sqrt(2.0 * abs(lf) / t) if abs(lf) > 1e-4 else math.sqrt(2.0 * math.pi / t) * px / fwd
    vol = min(max(vol, 0.01), 3.0)
    for _ in range(12):
        v = vol * st
        d1 = (lf + 0.5 * v * v) / v
        d2 = d1 - v
        diff = (fwd * _ncdf(d1) - k * _ncdf(d2) if cp == "CE" else k * _ncdf(-d2) - fwd * _ncdf(-d1)) - px
        if abs(diff) < 1e-7:
            return vol
        vega = fwd * math.exp(-0.5 * d1 * d1) * st / math.sqrt(2.0 * math.pi)
        nv = vol - diff / vega if vega > 1e-10 else -1.0
        if not 0.005 <= nv <= 3.0:
            break
        vol = nv
    lo, hi = 0.005, 3.0
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        if black(fwd, k, mid, t, cp) < px:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def spread_strikes(keys: list[float], atm: float, side: str) -> tuple[float, float] | None:
    """(strike sold, hedge strike) for a break to `side`, from the sorted listed strikes: CALL (up) -> PUTs, one strike under the ATM and the
    hedge HEDGE_GAP under that; PUT (down) -> CALLs, one strike over the ATM and the hedge HEDGE_GAP over that. The hedge is the listed strike
    nearest that point, always farther out than the strike sold."""
    sgn = -1.0 if side == "CALL" else 1.0
    ks = atm + sgn * SELL_OTM
    i = bisect.bisect_left(keys, ks)
    if i >= len(keys) or keys[i] != ks:
        return None
    target = ks + sgn * HEDGE_GAP
    j = bisect.bisect_left(keys, target)
    cands = [keys[x] for x in (j - 1, j) if 0 <= x < len(keys) and ((keys[x] < ks) if sgn < 0 else (keys[x] > ks))]
    if not cands:
        nxt = i - 1 if sgn < 0 else i + 1
        return (ks, keys[nxt]) if 0 <= nxt < len(keys) else None
    return ks, min(cands, key=lambda k: abs(k - target))


def spread_sizing(capital: float, risk_pct: float, fut_pts: float, side: str, sell_px: float, hedge_px: float, k_sell: float, k_hedge: float,
                  fwd: float, t: float, lot: int, spot: float) -> dict:
    """Lots of a directional hedge (rule 7) so that the future reaching the stop costs risk % of the capital: each leg repriced (Black-76,
    its own implied vol) with the future moved to the stop at once; without an implied vol, DELTA x stop points. Never more lots than an
    estimated margin the capital covers (the spread's most loss + EXPOSURE_PCT % of NIFTY on the sold leg)."""
    budget = capital * risk_pct / 100.0
    cp = "PE" if side == "CALL" else "CE"
    credit = sell_px - hedge_px
    most = abs(k_sell - k_hedge) - credit                   # the most a unit can lose: the hedge reached
    out = {"lots": 0, "qty": 0, "risk_rs": 0.0, "budget": round(budget, 2), "credit": round(credit, 2), "loss_pts": None, "margin_rs": 0.0,
           "max_loss_rs": 0.0, "margin_capped": False, "iv": [None, None], "why": None}
    if credit <= 0 or most <= 0:
        out["why"] = f"no sensible credit (sell {sell_px:,.2f}, hedge {hedge_px:,.2f})"
        return out
    move = -fut_pts if side == "CALL" else fut_pts        # the stop is against the break
    iv_s, iv_h = implied_vol(sell_px, fwd, k_sell, t, cp), implied_vol(hedge_px, fwd, k_hedge, t, cp)
    if iv_s is not None and iv_h is not None and fwd + move > 0:
        loss = (black(fwd + move, k_sell, iv_s, t, cp) - sell_px) - (black(fwd + move, k_hedge, iv_h, t, cp) - hedge_px)
    else:
        loss = DELTA * fut_pts
    loss = min(max(loss, 0.01), most)
    per_lot = loss * lot
    m_lot = (most + EXPOSURE_PCT / 100.0 * spot) * lot
    by_risk = math.floor(budget / per_lot)
    by_margin = math.floor(capital / m_lot) if m_lot > 0 else by_risk
    lots = max(0, min(by_risk, by_margin))
    out.update({"lots": lots, "qty": lots * lot, "risk_rs": round(lots * per_lot, 2), "loss_pts": round(loss, 2), "margin_rs": round(lots * m_lot, 2),
                "max_loss_rs": round(lots * lot * most, 2), "margin_capped": by_margin < by_risk,
                "iv": [round(iv_s, 4) if iv_s is not None else None, round(iv_h, 4) if iv_h is not None else None]})
    if lots < 1:
        out["why"] = (f"a stop {fut_pts:,.2f} future points away loses {loss:,.2f} a unit: more than {risk_pct:g}% for 1 lot" if by_risk < 1
                      else "the estimated margin of 1 lot is more than the capital")
    return out


# ---- Expiry Break (rule 8): pure, tested
def with_run(kind: str, side: str) -> bool:
    """Only the break in the direction of the 15-minute run that made the setup: a One Red (after a rally) and a rejection at a resistance
    (after a move up) -> the CALL; a One Green (after a fall) -> the PUT. In the 5-year study the breaks against the run lost."""
    up = kind == "1R" or kind.startswith("R")
    return side == ("CALL" if up else "PUT")


def _near(keys: list[float], spot: float) -> float | None:
    """The listed strike nearest `spot` (keys sorted)."""
    if not keys:
        return None
    i = bisect.bisect_left(keys, spot)
    return min(keys[max(0, i - 1):i + 1], key=lambda k: abs(k - spot))


def itm_strike(keys: list[float], atm: float, side: str, pts: float = EXP_ITM) -> float | None:
    """The listed strike `pts` in the money from the ATM: under it for a CALL, over it for a PUT; None when it is not listed."""
    want = atm - pts if side == "CALL" else atm + pts
    i = bisect.bisect_left(keys, want - 0.01)
    return keys[i] if i < len(keys) and abs(keys[i] - want) < 0.01 else None


def itm_delta(px: float, fwd: float, k: float, t: float, cp: str) -> float:
    """How much the option moves with the future: its Black-76 delta at its own implied vol (0.3 .. 1). A price at / under its intrinsic
    (no vol gives it: a deep in-the-money option on its last day) moves like the future: 1. Anything else no vol gives: DELTA."""
    v = implied_vol(px, fwd, k, t, cp)
    if v is None:
        intrinsic = max(0.0, fwd - k) if cp == "CE" else max(0.0, k - fwd)
        return 1.0 if px <= intrinsic + 0.5 else DELTA
    d1 = (math.log(fwd / k) + 0.5 * v * v * t) / (v * math.sqrt(t))
    n = _ncdf(d1)
    return min(1.0, max(0.3, n if cp == "CE" else 1.0 - n))


def trail_stop(p: dict, close: float) -> bool:
    """Rule 8's stop after one 1-minute close of the future (p: the position's side, rule_entry, r_pts = the stop distance, stop, best):
    the best close so far (points of profit) is kept; once it is EXP_TRAIL_AT x the stop distance the stop goes to the entry, then it
    stays EXP_TRAIL_GAP x the stop distance behind the best close; it never goes back. True when the stop moved."""
    call = p["side"] == "CALL"
    e, r = p["rule_entry"], p["r_pts"]
    best = max(p.get("best", 0.0), (close - e) if call else (e - close))
    p["best"] = round(best, 2)
    if r <= 0 or best < EXP_TRAIL_AT * r - 1e-9:
        return False
    lvl = round(e + best - EXP_TRAIL_GAP * r, 2) if call else round(e - best + EXP_TRAIL_GAP * r, 2)
    if (lvl > p["stop"]) if call else (lvl < p["stop"]):
        p["stop"] = lvl
        return True
    return False


def exp_exit_reason(p: dict, fut: float, now: dt.datetime) -> str | None:
    """Rule 8's exits, read on every tick of the future: the stop (the channel's = STOP, moved to the entry = BREAKEVEN, trailing above it
    = TRAIL STOP), 15:15, the next day."""
    call = p["side"] == "CALL"
    if (fut <= p["stop"]) if call else (fut >= p["stop"]):
        if p["stop"] == p.get("stop0", p["stop"]):
            return "STOP"
        return "BREAKEVEN" if abs(p["stop"] - p["rule_entry"]) < 0.01 else "TRAIL STOP"
    if now.time() >= EXIT_AT:
        return "15:15"
    if p["entered"][:10] != now.date().isoformat():
        return "NEXT DAY"
    return None


def _expired(p: dict, now: dt.datetime) -> bool:
    """The position's option is no longer traded: its expiry day is over (the last trade at 15:30)."""
    e, d = str(p.get("expiry") or "")[:10], now.date().isoformat()
    return bool(e) and (e < d or (e == d and now.time() >= SESSION_CLOSE))


def pick_expiry(expiries: list[dt.date], today: dt.date) -> dt.date | None:
    fut = sorted(e for e in expiries if e > today)
    return fut[0] if fut else None


def future_contract(today: dt.date, path: Path = CONTRACTS) -> dict | None:
    """The current-month NIFTY future from contracts.json (Angel One): {symbol, token, expiry, lot_size}."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = [{"symbol": k, **v} for k, v in (d.get("contracts") or {}).items() if str(v.get("expiry", "")) >= today.isoformat()]
    return min(rows, key=lambda r: r["expiry"]) if rows else None


# ------------------------------------------------------------------------------------------------------------------ state
def load_state(path: Path = STATE_PATH) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"users": {}, "signal": {}}


def save_state(st: dict, path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, default=str), encoding="utf-8")
    tmp.replace(path)


def user_state(st: dict, uid: str) -> dict:
    u = st.setdefault("users", {}).setdefault(uid, {})
    u.setdefault("enabled", False)
    u.setdefault("capital", DEFAULT_CAPITAL)
    u.setdefault("risk_pct", DEFAULT_RISK_PCT)
    u.setdefault("position", None)
    u.setdefault("trades", [])
    u.setdefault("log", [])
    sell_book(u)
    expiry_book(u)
    return u


def sell_book(u: dict) -> dict:
    """A person's Option Selling book (rule 7): its own switch, position, trades and log; its P&L is never mixed with Option Buying's (the
    person's own top-level book). Made switched on when Option Buying is on (owner, 23 Dec 2026: "isko set kardo"). Paper only."""
    b = u.get("sell")
    if b is None:
        b = u["sell"] = {"enabled": bool(u.get("enabled", False)), "position": None, "trades": [], "log": []}
    else:
        b.setdefault("enabled", False)
        b.setdefault("position", None)
        b.setdefault("trades", [])
        b.setdefault("log", [])
    return b


def expiry_book(u: dict) -> dict:
    """A person's Expiry Break book (rule 8): its own switch, position, trades and log; its P&L is never mixed with the other two. Made
    switched on when Option Buying is on, as Option Selling's was. Paper only."""
    b = u.get("expiry")
    if b is None:
        b = u["expiry"] = {"enabled": bool(u.get("enabled", False)), "position": None, "trades": [], "log": []}
    else:
        b.setdefault("enabled", False)
        b.setdefault("position", None)
        b.setdefault("trades", [])
        b.setdefault("log", [])
    return b


def note(u: dict, msg: str, now: dt.datetime) -> None:
    lg = u.setdefault("log", [])
    if lg and lg[0]["msg"] == msg:
        return
    lg.insert(0, {"t": now.strftime("%Y-%m-%d %H:%M:%S"), "msg": msg})
    del lg[300:]


def _key(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M")


def _parse(s: dict) -> dict:
    return {**s, "t": dt.datetime.strptime(s["t"], "%Y-%m-%d %H:%M"), "run_t": dt.datetime.strptime(s["run_t"], "%Y-%m-%d %H:%M")}


def _skey(s: dict) -> str:
    return f"{s['t']} {s['kind']}"


def _brk(br: dict) -> dict:
    return {**br, "t": _key(br["t"]), "start": _key(br["start"])}


class Book:
    """Everybody's Channel Break paper book (both runners, one file). Kept in memory and written when it changes, so a decision never
    waits for a file; the file must only be edited by hand with the app stopped."""

    def __init__(self, path: Path = STATE_PATH) -> None:
        self.path = path
        self._st: dict | None = None

    def state(self) -> dict:
        if self._st is None:
            self._st = load_state(self.path)
        return self._st

    def save(self) -> None:
        if self._st is not None:
            save_state(self._st, self.path)


BOOK = Book()
RUNNERS: dict[str, "Runner"] = {}


# ------------------------------------------------------------------------------------------------------------------ data sources
@dataclass(frozen=True)
class Opt:
    symbol: str
    token: str
    strike: float
    expiry: dt.date
    option_type: str        # CE | PE
    lot_size: int


def _rows15(df, today: dt.date) -> list[dict]:
    out = []
    for r in df.itertuples():
        t = _naive(r.Index.to_pydatetime())
        if t.date() < today and SESSION_OPEN <= t.time() < SESSION_CLOSE:
            out.append({"t": t, "open": float(r.open), "high": float(r.high), "low": float(r.low), "close": float(r.close)})
    return out


def _rows1(df) -> list[tuple]:
    out = []
    for r in df.itertuples():
        t = _naive(r.Index.to_pydatetime())
        if SESSION_OPEN <= t.time() < SESSION_CLOSE:
            out.append((t, float(r.open), float(r.high), float(r.low), float(r.close)))
    return out


def _stored_15m(token: str, today: dt.date) -> list[dict]:
    """The 15-minute candles of a future before today from the candle store (Angel One's, filled hourly by app/nifty_fut_candles.py)."""
    from app.live import candle_store
    df = candle_store.get(str(token), "FIFTEEN_MINUTE", dt.datetime.combine(today - dt.timedelta(days=60), SESSION_OPEN))
    return _rows15(df, today)


class AngelSource:
    """Everything from Angel One: the future of contracts.json, NIFTY 50, the options of Angel One's instrument master, its tick feed."""
    name, label, sig_key = ANGEL, "Angel One", "signal"

    def __init__(self, engine) -> None:
        self.engine = engine

    @property
    def feed(self):
        return self.engine.feed

    async def day(self, today: dt.date) -> dict:
        from app.options import master
        f = future_contract(today)
        if f is None:
            raise RuntimeError("no current NIFTY future in data/nifty_fut/contracts.json")
        info = await asyncio.to_thread(master.load_underlying, SYMBOL)
        exps = master.expiries(info)
        ex = pick_expiry(exps, today)
        ex0 = today if today in exps else None              # an expiry day: the options that end today (Expiry Break, rule 8)
        opts = [Opt(c.symbol, str(c.token), float(c.strike), c.expiry, c.option_type, int(c.lot_size)) for c in info.contracts if c.expiry == ex]
        opts0 = [Opt(c.symbol, str(c.token), float(c.strike), c.expiry, c.option_type, int(c.lot_size))
                 for c in info.contracts if ex0 is not None and c.expiry == ex0]
        return {"fut": {"symbol": f["symbol"], "token": str(f["token"]), "expiry": str(f["expiry"]), "lot_size": int(f.get("lot_size") or DEFAULT_LOT)},
                "index": INDEX_TOKEN, "index_exch": "NSE", "expiry": ex, "options": opts, "expiry0": ex0, "options0": opts0}

    async def lines_rows(self, fut: dict, today: dt.date) -> tuple[list[dict], str]:
        return await asyncio.to_thread(_stored_15m, fut["token"], today), "Angel One's 15-minute candles"

    def pin(self, tokens: set[str]) -> None:
        """Kept subscribed: pinned in the options module too, so its own clean-up never drops them."""
        from app.options import api as options_api
        at = time.time()
        for t in tokens:
            options_api._PINS[t] = at
        options_api._OPTION_TOKENS.update(tokens)
        options_api._TOKEN_EXCH.update({t: "NFO" for t in tokens})
        self.feed.subscribe_many("NFO", tokens)


class SahiSource:
    """Everything from Sahi: the NIFTY future, NIFTY 50 and the NIFTY options of Sahi's instrument list, Sahi's candles and tick feed.
    Inactive while the Sahi engine is not running (no Sahi key): its people are traded by the Angel One runner then."""
    name, label, sig_key = SAHI, "Sahi", "signal_sahi"

    def __init__(self, group) -> None:
        self.group = group

    @property
    def engine(self):
        return getattr(self.group, "sahi", None) if self.group is not None else None

    @property
    def feed(self):
        e = self.engine
        return e.feed if e is not None else None

    async def day(self, today: dt.date) -> dict:
        from app.providers import sahi_scrip_master as sm
        futs = [c for c in await sm.get_future_contracts(SYMBOL) if c.is_index and c.expiry >= today.isoformat()]
        if not futs:
            raise RuntimeError("no current NIFTY future in Sahi's instrument list")
        f = futs[0]
        idx = await sm.resolve_index(SYMBOL)
        if idx is None:
            raise RuntimeError("NIFTY 50 is not in Sahi's instrument list")
        rows = await sm.option_rows(SYMBOL)
        exps = sorted({dt.date.fromisoformat(r["expiry"]) for r in rows if r.get("expiry")})
        ex = pick_expiry(exps, today)
        ex0 = today if today in exps else None              # an expiry day: the options that end today (Expiry Break, rule 8)
        opts = [Opt(r["symbol"], sm.token_of(r["id"]), float(r["strike"]), ex, r["opt"], int(r["lot_size"] or DEFAULT_LOT))
                for r in rows if ex is not None and r.get("expiry") == ex.isoformat()]
        if not opts:
            raise RuntimeError("no NIFTY options in Sahi's instrument list")
        opts0 = [Opt(r["symbol"], sm.token_of(r["id"]), float(r["strike"]), ex0, r["opt"], int(r["lot_size"] or DEFAULT_LOT))
                 for r in rows if ex0 is not None and r.get("expiry") == ex0.isoformat()]
        return {"fut": {"symbol": f.trading_symbol, "token": f.token, "expiry": f.expiry, "lot_size": int(f.lot_size or DEFAULT_LOT)},
                "index": idx.token, "index_exch": idx.exch_seg, "expiry": ex, "options": opts, "expiry0": ex0, "options0": opts0}

    async def lines_rows(self, fut: dict, today: dt.date) -> tuple[list[dict], str]:
        try:
            rows = _rows15(await self.engine._candles("NFO", fut["token"], "FIFTEEN_MINUTE", 60), today)
            if len(rows) >= 100:
                return rows, "Sahi's 15-minute candles"
            why = f"only {len(rows)} candles"
        except Exception as exc:
            why = str(exc)[:80]
        same = future_contract(today)                  # the same contract in Angel One's list: the exchange's prices are the same
        if same is not None and str(same["expiry"]) == str(fut["expiry"]):
            return (await asyncio.to_thread(_stored_15m, same["token"], today),
                    f"Angel One's stored 15-minute candles of the same contract (Sahi's not read: {why})")
        raise RuntimeError(f"Sahi's 15-minute candles not read ({why})")

    def pin(self, tokens: set[str]) -> None:
        f = self.feed
        if f is not None:
            f.subscribe_many("NFO", tokens)


def runner_for(uid: str | None) -> "Runner | None":
    """The runner that trades (and shows) a person: Sahi's when their market data is Sahi and the Sahi engine runs, else Angel One's."""
    a, s = RUNNERS.get(ANGEL), RUNNERS.get(SAHI)
    if s is not None and uid and s.feed is not None:
        try:
            from app import data_source
            if data_source.source_of(uid) == data_source.SAHI:
                return s
        except Exception:
            log.debug("channel break: the data source of %s was not read", uid)
    return a if a is not None else s


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    """The live paper runner of one data source.

    Speed (owner: "micro sec me entry honi chahiye", "live market me koi latency nahi"):
      * the feed hands every tick to _on_tick (a few microseconds): the future's ticks build this runner's own 1-minute candles and wake the
        loop at once (no polling)
      * a 3-minute candle is closed by the first tick of the next minute (exchange time); the channel every waiting setup is judged against
        was worked out when the previous candle closed, so the break check is one comparison, and the ATM call / put with its live price is
        read from memory (contracts loaded once a day, the strikes near the ATM kept subscribed): no file, no chain, no network on the way
      * the decision time is measured (stats; written into every entry); the book is written to disk after the decision; the candle API
        (Angel One / Sahi) is only ever asked in the background
    Safety ("koi dikkat nahi aani chahiye"):
      * no candle is judged while today's minutes may have a hole: a late start (app restart), a feed reconnect or 10+ s without a tick make
        the runner read the minutes from the candle API first (the page says so); a break found that way is "missed", never traded late
      * a break seen more than FRESH_SECONDS after its candle closed, or with no fresh option price, is not traded
      * a price older than ENTRY_TICK_AGE / EXIT_TICK_AGE is never used; the stop is read on every tick of the future
    """

    def __init__(self, source, book: Book | None = None, route: bool = False) -> None:
        self.src = source
        self.book = book if book is not None else BOOK
        self.fut: dict | None = None
        self._fut_tok: str | None = None
        self.index_tok: str | None = None
        self.index_exch = "NSE"
        self.lot_size = DEFAULT_LOT
        self.lines: list[dict] = []
        self.atr15 = 0.0
        self.hist15: list[dict] = []
        self.lines_from = ""
        self._book: dict | None = None       # the day's options of the entry expiry: {day, expiry, strikes {strike: {CE, PE}}, keys}
        self._book0: dict | None = None      # an expiry day: the options that end TODAY, as _book (Expiry Break, rule 8); None on other days
        self._trail_upto: dict[str, dt.datetime] = {}   # rule 8: the newest 1-minute close each open position's stop has seen (by id)
        self._day = None
        self._day_at = -1e9
        # the future's minutes: built here from its live ticks; the candle API's after a restart / a gap
        self._mins: dict[dt.datetime, list[float]] = {}
        self._tick_day = None
        self._need: dt.datetime | None = None   # the live minutes up to this one may be incomplete: the candle API must cover it
        self._last_recv = 0.0
        self._rc = None
        self._eff: dt.datetime | None = None
        self._hist: list[tuple] = []
        self._hist_map: dict = {}
        self._hist_day = None
        self._hist_last: dt.datetime | None = None
        self._hist_for = None
        self._hist_at = -1e9
        self._ver = 0
        self._ok_key = None
        self._ok_upto: dt.datetime | None = None
        # candles and channels
        self._m3: list[dict] = []
        self._m3_key = None
        self._arms: dict[str, dict] = {}
        self._b3: dt.datetime | None = None
        self._wait_note = None
        # housekeeping
        self._mine: set[str] | None = set() if route else None   # the people this runner trades for (None = everybody: tests)
        self._mine_at = self._pin_at = self._sub_at = -1e9
        self._listening = None
        self._wake: asyncio.Event | None = None
        self._opt_cache: dict[str, tuple[float, list]] = {}
        self._opt_q: list[str] = []                             # option charts waiting for their minutes from the candle API (_ask_opt)
        self._atm_shown: tuple[dt.date, float] | None = None   # the ATM the option charts show (_chart_atm)
        self._tasks: dict[str, asyncio.Task] = {}
        self._fails: dict[str, float] = {}
        self.stats = {"boundaries": 0, "last_us": None, "max_us": 0, "entries": 0, "sell_entries": 0, "sell_last_us": None,
                      "exp_entries": 0, "exp_last_us": None}
        # the page (page_json): its candles and texts kept between polls, never on the trading path
        self._pg_c15 = chart_candles.Day(15, SESSION_OPEN, SESSION_CLOSE)
        self._pg_c3 = chart_candles.Day(3, SESSION_OPEN, SESSION_CLOSE)
        self._pg_hist: tuple | None = None
        self._pg_opt: dict[str, chart_candles.Day] = {}
        self._pg_onew: dict[str, dt.datetime] = {}

    @property
    def source(self) -> str:
        return self.src.name

    @property
    def feed(self):
        return self.src.feed

    def sig(self, st: dict) -> dict:
        return st.setdefault(self.src.sig_key, {})

    def _serves(self, uid: str) -> bool:
        return self._mine is None or uid in self._mine

    # ---- prices (from memory)
    def ltp(self, token) -> float | None:
        f = self.feed
        t = f.latest.get(str(token)) if f is not None and token else None
        return float(t.ltp) if t is not None and t.ltp else None

    def live_ltp(self, token, today: dt.date, max_age: float = EXIT_TICK_AGE) -> float | None:
        """Today's latest tick of a token, at most max_age seconds old; else None (an old price is never traded)."""
        f = self.feed
        t = f.latest.get(str(token)) if f is not None and token else None
        if t is None or not t.ltp:
            return None
        ts = getattr(t, "exch_ts", None)
        if ts is not None and ts.date() != today:
            return None
        recv = getattr(t, "recv_at", None)
        if recv is not None and time.time() - recv > max_age:
            return None
        return float(t.ltp)

    def _spot(self, today: dt.date) -> float | None:
        return self.live_ltp(self.index_tok, today) or self.live_ltp(self._fut_tok, today)

    def _nearest(self, spot: float) -> float | None:
        return _near(self._book["keys"] if self._book else [], spot)

    def _chart_atm(self, today: dt.date) -> float | None:
        """The ATM strike the option charts and the rules card show (owner, 23 Dec 2026: "ajj put ki candel sari nhi dikh rahi", "wah uppar
        niche horaha hai"). Picked afresh on every poll, it flipped the CALL / PUT charts between two strikes every few seconds, each time
        with another option's candles: when NIFTY hovered at the halfway mark between two strikes, and when NIFTY's tick was a minute old
        so the future (about 35 pts higher) stood in for it. Now it is read on NIFTY's own latest price of today, whatever its age (the
        future only while NIFTY has none), and kept until NIFTY is ATM_HOLD points past the halfway mark to another strike. Display only:
        an entry still takes the strike nearest NIFTY at the break (option_now / spread_now)."""
        b = self._book
        if b is None:
            return None
        spot = self.live_ltp(self.index_tok, today, max_age=float("inf")) if self.index_tok else None
        if spot is None:
            spot = self._spot(today)
        if spot is None:                                              # no live price at all (the market closed): the newest future candle
            day = self._chart_day(today)
            n = self._fut_newest(day)
            m = self._minute(n) if n is not None else None
            spot = m[4] if m else (self.hist15[-1]["close"] if self.hist15 else None)
        k = self._nearest(spot) if spot is not None else None
        held = self._atm_shown
        cur = held[1] if held is not None and held[0] == b["day"] and held[1] in b["strikes"] else None
        if k is not None and (cur is None or abs(spot - cur) - abs(spot - k) >= 2 * ATM_HOLD):
            cur = k
        self._atm_shown = (b["day"], cur) if cur is not None else None
        return cur

    def option_now(self, side: str, today: dt.date) -> dict | None:
        """The ATM CALL / PUT (strike nearest NIFTY now) at its live price, from memory: {symbol, token, strike, expiry, ltp, lot}."""
        b = self._book
        spot = self._spot(today)
        if b is None or b["day"] != today or spot is None:
            return None
        k = self._nearest(spot)
        c = b["strikes"].get(k, {}).get("CE" if side == "CALL" else "PE") if k is not None else None
        if c is None:
            return None
        px = self.live_ltp(c.token, today, ENTRY_TICK_AGE)
        if px is None:
            return None
        return {"symbol": c.symbol, "token": str(c.token), "strike": k, "expiry": b["expiry"].isoformat(), "ltp": px, "lot": c.lot_size}

    def option_itm(self, side: str, today: dt.date) -> dict | None:
        """Rule 8: the CALL / PUT of the expiry that ends TODAY, EXP_ITM points in the money from the strike nearest NIFTY now (the CALL under
        it, the PUT over it), at its live price, from memory: {symbol, token, strike, atm, expiry, ltp, lot, spot}. None on a day with no
        expiry, when that strike is not listed, or without a fresh price."""
        b = self._book0
        spot = self._spot(today)
        if b is None or b["day"] != today or spot is None:
            return None
        atm = _near(b["keys"], spot)
        k = itm_strike(b["keys"], atm, side) if atm is not None else None
        c = b["strikes"].get(k, {}).get("CE" if side == "CALL" else "PE") if k is not None else None
        if c is None:
            return None
        px = self.live_ltp(c.token, today, ENTRY_TICK_AGE)
        if px is None:
            return None
        return {"symbol": c.symbol, "token": str(c.token), "strike": k, "atm": atm, "expiry": b["expiry"].isoformat(), "ltp": px,
                "lot": c.lot_size, "spot": spot}

    def expiry_info(self, today: dt.date) -> dict:
        """Rule 8 on the page: the expiry its book trades on (today's on an expiry day, else the next one) and whether that is today."""
        b0, b = self._book0, self._book
        e = b0["expiry"] if b0 is not None and b0["day"] == today else (b["expiry"] if b is not None else None)
        return {"date": e.isoformat() if e else None, "today": e == today}

    # ---- the future's ticks (called by the feed for every tick: keep it tiny)
    def _on_tick(self, t) -> None:
        if t.token != self._fut_tok:
            return
        ts = t.exch_ts
        tm = ts.time()
        if tm < SESSION_OPEN or tm >= SESSION_CLOSE or ts.weekday() >= 5:
            return                                   # the last price resent outside the session: never part of a candle
        minute = dt.datetime(ts.year, ts.month, ts.day, ts.hour, ts.minute)
        day = minute.date()
        if self._tick_day is not None and day < self._tick_day:
            return                                   # an old day's price resent: never today's
        f = self.feed
        rc = getattr(f, "reconnects", 0) if f is not None else 0
        if day != self._tick_day:
            self._tick_day, self._mins = day, {}
            self._need = None if tm <= LIVE_FROM else minute
        elif t.recv_at - self._last_recv > GAP_SECONDS or rc != self._rc:
            self._need = minute if self._need is None or minute > self._need else self._need
        self._last_recv, self._rc = t.recv_at, rc
        px = t.ltp
        b = self._mins.get(minute)
        if b is None:
            self._mins[minute] = [px, px, px, px]
        else:
            if px > b[1]:
                b[1] = px
            if px < b[2]:
                b[2] = px
            b[3] = px
        if self._wake is not None:
            self._wake.set()

    def _eff_now(self, today: dt.date) -> dt.datetime | None:
        """Exchange time of the newest tick of the future today (naive IST), never going back; None before today's first tick."""
        f = self.feed
        t = f.latest.get(self._fut_tok) if f is not None and self._fut_tok else None
        ts = getattr(t, "exch_ts", None) if t is not None else None
        if ts is not None:
            ts = _naive(ts)
            if ts.date() == today and (self._eff is None or ts > self._eff):
                self._eff = ts
        return self._eff if self._eff is not None and self._eff.date() == today else None

    # ---- the future's minutes
    def minutes(self, day: dt.date) -> list[tuple]:
        """The future's 1-minute candles of `day` (t naive IST, o, h, l, c): the candle API's minutes up to the newest one it gave (the
        exchange's record), this runner's live minutes after that and in any minute it lacks."""
        live = self._mins if self._tick_day == day else {}
        if self._hist_day != day or not self._hist:
            return [(k, *v) for k, v in sorted(live.items())]
        last = self._hist_last
        merged = dict(self._hist_map)
        for k, v in live.items():
            if k > last or k not in merged:
                merged[k] = (k, *v)
        return [merged[k] for k in sorted(merged)]

    def chart_minutes(self, today: dt.date) -> tuple[dt.date, list[tuple]]:
        """For the page: today's minutes, or (market closed, none today) the last day the candle API gave."""
        m = self.minutes(today)
        if m or self._hist_day is None or self._hist_day == today:
            return today, m
        return self._hist_day, self.minutes(self._hist_day)

    def _minute(self, k: dt.datetime) -> tuple | None:
        if self._hist_day == k.date() and self._hist_last is not None and k <= self._hist_last:
            m = self._hist_map.get(k)
            if m is not None:
                return m
        v = self._mins.get(k) if self._tick_day == k.date() else None
        return (k, *v) if v is not None else None

    def _candle(self, t0: dt.datetime) -> dict | None:
        """The 3-minute candle starting at t0 from its minutes (as bars() makes it)."""
        ms = [m for m in (self._minute(t0), self._minute(t0 + _M1), self._minute(t0 + 2 * _M1)) if m is not None]
        if not ms:
            return None
        return {"t": t0, "open": ms[0][1], "high": max(m[2] for m in ms), "low": min(m[3] for m in ms), "close": ms[-1][4]}

    def _hist_ok(self, today: dt.date) -> bool:
        need = self._need
        return need is None or (self._hist_day == today and self._hist_last is not None and self._hist_last >= need)

    def _data_ok(self, today: dt.date, b3: dt.datetime) -> str | None:
        """None when every minute of today up to b3 is known; else what is missing (the candle API is then asked in the background)."""
        if self._tick_day != today:
            return "no tick of the future yet today"
        if not self._hist_ok(today):
            return f"today's future minutes up to {self._need:%H:%M} are read from {self.src.label} first (app restart / feed gap)"
        lo = dt.datetime.combine(today, SESSION_OPEN)
        if self._ok_key == (today, self._ver) and self._ok_upto is not None:
            lo = max(lo, self._ok_upto)
        if self._hist_day == today and self._hist_last is not None:
            lo = max(lo, self._hist_last + _M1)          # up to there the candle API is the record (a minute it lacks had no trade)
        miss = []
        t = lo
        while t < b3:
            if self._minute(t) is None:
                miss.append(t)
            t += _M1
        if miss:
            self._need = miss[-1] if self._need is None or miss[-1] > self._need else self._need
            return f"today's future minutes have a hole at {miss[0]:%H:%M}: read from {self.src.label} first"
        self._ok_key, self._ok_upto = (today, self._ver), b3
        return None

    def _apply_hist(self, rows: list[tuple], today: dt.date) -> None:
        """The candle API's 1-minute candles (t naive IST, o, h, l, c) of the newest day they hold up to today."""
        rows = [r for r in rows if r[0].date() <= today]
        if not rows:
            raise RuntimeError("no 1-minute candles of the future")
        day = rows[-1][0].date()
        rows = [r for r in rows if r[0].date() == day]
        self._hist, self._hist_map, self._hist_day, self._hist_last = rows, {r[0]: r for r in rows}, day, rows[-1][0]
        self._hist_for = today
        self._ver += 1

    async def _fill_history(self, today: dt.date, days: int) -> None:
        df = await self.src.engine._candles("NFO", self._fut_tok, "ONE_MINUTE", days)
        self._apply_hist(_rows1(df), today)

    # ---- the day's contracts and lines (once a day, in the background)
    async def _load_day(self, today: dt.date) -> None:
        d = await self.src.day(today)
        fut = d["fut"]
        strikes: dict[float, dict] = {}
        for o in d["options"]:
            strikes.setdefault(o.strike, {})[o.option_type] = o
        strikes0: dict[float, dict] = {}                     # an expiry day: the options that end today (rule 8)
        for o in d.get("options0") or ():
            strikes0.setdefault(o.strike, {})[o.option_type] = o
        rows, src = await self.src.lines_rows(fut, today)
        lines, a = await asyncio.to_thread(lambda: (levels(rows), atr(rows)))
        if str(fut["token"]) != self._fut_tok:      # a new contract: its own minutes
            self._mins, self._tick_day, self._need, self._eff = {}, None, None, None
            self._hist, self._hist_map, self._hist_day, self._hist_last, self._hist_for = [], {}, None, None, None
            self._ver += 1
        self.fut, self._fut_tok = fut, str(fut["token"])
        self.index_tok, self.index_exch = str(d["index"]), d.get("index_exch") or "NSE"
        self._book = {"day": today, "expiry": d["expiry"], "strikes": strikes, "keys": sorted(strikes)}
        self._book0 = ({"day": today, "expiry": d["expiry0"], "strikes": strikes0, "keys": sorted(strikes0)}
                       if strikes0 and d.get("expiry0") else None)
        self.lot_size = next((o.lot_size for o in d["options"]), int(fut.get("lot_size") or DEFAULT_LOT))
        self.hist15, self.lines, self.atr15, self.lines_from = rows, lines, a, src
        self._day = today
        log.info("channel break (%s): %s, %d strikes of %s, %d lines (ATR %.1f) from %s; %s", self.source, fut["symbol"], len(strikes),
                 d["expiry"], len(lines), a, src,
                 f"an expiry day: {len(strikes0)} strikes of {d['expiry0']} (Expiry Break)" if self._book0 else "not an expiry day")

    def _task(self, name: str, make) -> None:
        """A background job: never awaited by the trading loop; one at a time per name; a failure is logged (at most every 5 minutes)."""
        t = self._tasks.get(name)
        if t is not None and not t.done():
            return

        async def run():
            try:
                await make()
            except Exception as exc:
                now = time.monotonic()
                if now - self._fails.get(name, -1e9) > 300:
                    self._fails[name] = now
                    log.warning("channel break (%s): %s failed: %s", self.source, name, str(exc)[:160])
        self._tasks[name] = asyncio.create_task(run())

    # ---- one wake
    def step(self, st: dict, now: dt.datetime) -> bool:
        """Exits on every wake; when a 3-minute candle has closed: the breaks (entries) first, then the new 15-minute setups, then the
        channels for the next candle. Returns True when the book changed."""
        t0 = time.perf_counter()
        today = now.date()
        sig = self.sig(st)
        changed = False
        if sig.get("day") != today.isoformat():
            sig.update({"day": today.isoformat(), "setups": [], "last15": None, "last3": None, "log": (sig.get("log") or [])[:50]})
            self._arms, self._m3, self._m3_key, self._b3 = {}, [], None, None
            changed = True
        users = [(uid, user_state(st, uid)) for uid in list(st.get("users", {}))]
        changed |= self._exits(users, now, today)
        eff = self._eff_now(today)
        b3 = boundary(eff, 3) if eff is not None else None
        if b3 is None or b3 == self._b3 or b3 <= dt.datetime.combine(today, SESSION_OPEN):
            return changed
        why = self._data_ok(today, b3)
        if why:
            if self._wait_note != why:
                self._wait_note = why
                note(sig, f"waiting: {why}; no candle is judged until then", now)
                changed = True
            return changed
        self._wait_note = None
        return self._on_boundary(sig, users, now, today, b3, t0) or changed

    def _on_boundary(self, sig: dict, users: list, now: dt.datetime, today: dt.date, b3: dt.datetime, t0: float) -> bool:
        prev, self._b3 = self._b3, b3
        self.stats["boundaries"] += 1
        new = None
        if prev is not None and b3 - prev == _M3 and self._m3_key == (today, self._ver) and self._m3:
            new = self._candle(b3 - _M3)
        if new is not None and new["t"] > self._m3[-1]["t"]:
            self._m3.append(new)                                    # the usual case: one more candle
        else:
            self._m3 = bars(self.minutes(today), today, b3, 3)      # first candle of the day / after a restart or new minutes
            self._m3_key = (today, self._ver)
            self._arms = {}
        m3 = self._m3
        if not m3:
            return False
        a = self.atr15 or 20.0
        changed = self._judge(sig, users, m3, now, today, a, t0)
        us = round((time.perf_counter() - t0) * 1e6)
        self.stats["last_us"], self.stats["max_us"] = us, max(self.stats["max_us"], us)
        changed |= self._new_setups(sig, now, today, b3, a)
        self._arm(sig, m3, a)
        k3 = _key(m3[-1]["t"])
        if sig.get("last3") != k3:
            sig["last3"] = k3
            changed = True
        return changed

    def _exits(self, users: list, now: dt.datetime, today: dt.date) -> bool:
        """This runner's open paper trades (also of a person who switched off), Option Buying's, Option Selling's and Expiry Break's: read
        on the future, filled at the options' live prices."""
        changed = False
        fut = None
        for _uid, u in users:
            for p, b in ((u.get("position"), None), ((u.get("sell") or {}).get("position"), u.get("sell"))):
                if not p or p.get("src", ANGEL) != self.source:
                    continue
                if fut is None:
                    fut = self.live_ltp(self._fut_tok, today)
                why = p.get("exit_due") or (exit_reason(p, fut, now) if fut is not None else None)
                if not why and now.time() >= EXIT_AT:
                    why = "15:15"
                if not why and p["entered"][:10] != today.isoformat():
                    why = "NEXT DAY"
                if not why:
                    continue
                if b is None:
                    fill = self.live_ltp(p["token"], today)
                    if fill is None:
                        if p.get("exit_due") != why:
                            p["exit_due"] = why
                            note(u, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                            changed = True
                        continue
                    self._close(u, now, fill, why, fut)
                else:
                    fs, fh = self.live_ltp(p["sell"]["token"], today), self.live_ltp(p["hedge"]["token"], today)
                    if fs is None or fh is None:
                        if p.get("exit_due") != why:
                            p["exit_due"] = why
                            miss = " and ".join(x["symbol"] for x, f in ((p["sell"], fs), (p["hedge"], fh)) if f is None)
                            note(b, f"exit ({why}) waits for a live price of {miss} (both legs leave together)", now)
                            changed = True
                        continue
                    self._close_sell(b, now, fs, fh, why, fut)
                changed = True
            e = u.get("expiry")                                      # Expiry Break (rule 8): after the other two books
            ep = e.get("position") if e else None
            if ep and ep.get("src", ANGEL) == self.source:
                if fut is None:
                    fut = self.live_ltp(self._fut_tok, today)
                try:
                    changed = self._exit_exp(e, ep, fut, now, today) or changed
                except Exception:                                    # never stops the other two books
                    self._failed("expiry break exit")
        return changed

    def _failed(self, what: str) -> None:
        """A failure of Expiry Break's own code (rule 8), logged with its traceback at most every 5 minutes; Channel Break's two books go on."""
        mono = time.monotonic()
        if mono - self._fails.get(what, -1e9) > 300:
            self._fails[what] = mono
            log.exception("channel break (%s): %s failed", self.source, what)

    def _exit_exp(self, b: dict, p: dict, fut: float | None, now: dt.datetime, today: dt.date) -> bool:
        """Rule 8's open trade on this wake: its stop after the 1-minute closes since the last look (_trail), then its exits, read on the
        future and filled at the option's live price. An option that has expired with no live price left (the app was down through the
        expiry) is closed at its last price seen. True when the book changed."""
        changed = False
        if self._trail(p, today):
            changed = True
            if not p.get("trailing"):
                p["trailing"] = True
                note(b, f"stop moved to {p['stop']:,.2f} (the entry {p['rule_entry']:,.2f}): the future was {EXP_TRAIL_AT:g}x the stop distance "
                        f"in profit; from here it stays {EXP_TRAIL_GAP * p['r_pts']:,.2f} points behind the best 1-minute close", now)
        why = p.get("exit_due") or (exp_exit_reason(p, fut, now) if fut is not None else None)
        if not why and now.time() >= EXIT_AT:
            why = "15:15"
        if not why and p["entered"][:10] != today.isoformat():
            why = "NEXT DAY"
        if not why:
            return changed
        fill = self.live_ltp(p["token"], today)
        if fill is None and _expired(p, now):
            last = self.ltp(p["token"]) or p.get("mark")
            fill = last if last is not None else p["entry"]
            note(b, f"{p['symbol']} has expired with no live price: closed at its last price seen, {fill:,.2f}"
                    + ("" if last is not None else " (none seen: the entry price)"), now)
        if fill is None:
            if p.get("exit_due") != why:
                p["exit_due"] = why
                note(b, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                changed = True
            return changed
        self._close_exp(b, now, fill, why, fut)
        return True

    def _trail(self, p: dict, today: dt.date) -> bool:
        """Rule 8: the stop after every 1-minute candle of the future closed since the last look (trail_stop on its close), on the day of
        the entry; then the option's live price kept as its mark. True when the stop moved."""
        if p["entered"][:10] != today.isoformat():
            return False
        eff = self._eff_now(today)
        if eff is None:
            return False
        last = eff.replace(second=0, microsecond=0) - _M1             # the newest closed minute
        pid = p.get("id", "")
        up = self._trail_upto.get(pid)
        if up is None:                                                # after a restart: from the book
            try:
                up = dt.datetime.strptime(p["best_upto"], "%Y-%m-%d %H:%M")
            except (KeyError, TypeError, ValueError):
                up = dt.datetime.strptime(p["entered"][:16], "%Y-%m-%d %H:%M")
        if last <= up:
            self._trail_upto[pid] = up
            return False
        moved, k = False, up + _M1
        while k <= last:
            m = self._minute(k)
            if m is not None:
                moved = trail_stop(p, m[4]) or moved
            k += _M1
        self._trail_upto[pid] = last
        p["best_upto"] = _key(last)
        px = self.live_ltp(p["token"], today)
        if px is not None:
            p["mark"] = px
        return moved

    def _judge(self, sig: dict, users: list, m3: list[dict], now: dt.datetime, today: dt.date, a: float, t0: float) -> bool:
        """The candle that just closed, for every waiting setup: a close outside its channel is the trade (rule 4)."""
        changed = False
        newest = m3[-1]
        for s in sig.get("setups", []):
            if s.get("state") != "watching":
                continue
            arm = self._arms.get(_skey(s))
            br = None
            if arm is not None and arm["i"] == len(arm["seg"]) and newest["t"] >= arm["red_end"]:   # the usual case: the channel was ready
                seg = arm["seg"]
                seg.append(_flip1(newest) if arm["mirror"] else newest)
                m = len(seg) - 1
                if newest["t"].time() > LAST_BREAK:
                    s["state"] = "no break by 14:30"
                    changed = True
                    continue
                if arm["ch"] and m >= max(arm["start"], 6):
                    br = judge(seg, m, arm["ch"], arm["mirror"])
            else:                                                    # first look (after a restart / new minutes): the day so far
                br = first_break(m3, _parse(s), a)
                if br is not None and br["t"] != newest["t"]:
                    s["break"], s["state"] = _brk(br), "missed (it broke while today's data was incomplete)"
                    note(sig, f"{s['kind']} {s['t'][11:]}: broke at {_key(br['t'])[11:]} while today's data was incomplete: not traded", now)
                    changed = True
                    continue
                if br is None and newest["t"].time() > LAST_BREAK:
                    s["state"] = "no break by 14:30"
                    changed = True
                    continue
            if br is None:
                continue
            changed = True
            s["break"] = _brk(br)
            side = br["side"]
            what = (f"{s['kind']} {s['t'][11:]}: the {_key(br['t'])[11:]} 3-minute close {br['entry']:,.2f} is "
                    f"{'above' if side == 'CALL' else 'below'} the channel -> {side}")
            late = (now - (br["t"] + _M3)).total_seconds()
            if late > FRESH_SECONDS:
                s["state"] = s["sell_state"] = s["exp_state"] = f"missed: seen {late:.0f} s after the candle closed"
                note(sig, f"{what}; not traded: seen {late:.0f} s late", now)
                continue
            room = self._headroom(br)                                          # fake-breakout guard: no room to a 15-minute S/R just ahead
            if room is not None:
                s["state"] = s["sell_state"] = s["exp_state"] = f"{side} break skipped: a 15-min level only {room:.1f} pts ahead"
                note(sig, f"{what}; not taken: a 15-minute S/R is only {room:.1f} points ahead (needs {HEADROOM:g}) -> likely a fake breakout", now)
                continue
            self._buy_entry(sig, s, br, what, users, now, today, late, t0)     # Option Buying first: its decision time is as before
            self._sell_entry(sig, s, br, what, users, now, today, t0)          # then Option Selling (rule 7), its own book
            try:
                self._exp_entry(sig, s, br, what, users, now, today, t0)       # then Expiry Break (rule 8), its own book
            except Exception:                                                  # never stops the other setups / books
                s["exp_state"] = "not taken: an error (see the server log)"
                self._failed("expiry break entry")
        return changed

    def _headroom(self, br: dict) -> float | None:
        """Fake-breakout guard (owner, 28 Dec 2026: "esa kuch system karo ki fake breakout mile hi na"): the points to the nearest 15-minute
        S/R line ahead of the break (above a CALL, below a PUT), or None when there is room. A break with a level right in front of it (e.g.
        28 Dec's up-break into R2, 3 points away) tends to be rejected there -> not taken."""
        entry = br["entry"]
        if br["side"] == "CALL":
            ahead = [x["price"] for x in self.lines if x["price"] > entry + 0.5]
            room = (min(ahead) - entry) if ahead else None
        else:
            ahead = [x["price"] for x in self.lines if x["price"] < entry - 0.5]
            room = (entry - max(ahead)) if ahead else None
        return round(room, 2) if room is not None and room < HEADROOM else None

    def _buy_entry(self, sig: dict, s: dict, br: dict, what: str, users: list, now: dt.datetime, today: dt.date, late: float, t0: float) -> None:
        """Option Buying: the ATM CALL / PUT for everybody switched on (rules 4-6)."""
        side = br["side"]
        if any(u.get("position") and u["position"].get("src", ANGEL) == self.source for _, u in users):
            s["state"] = "not taken: a trade is open"
            note(sig, f"{what}; not taken (a trade is open)", now)
            return
        want = [u for uid, u in users if u.get("enabled") and not u.get("position") and self._serves(uid)]
        if not want:
            s["state"] = f"{side} break (nobody switched on)"
            note(sig, f"{what}; nobody on {self.src.label} has Option Buying switched on", now)
            return
        opt = self.option_now(side, today)
        if opt is None:
            s["state"] = f"{side} break: no live option price, not taken"
            note(sig, f"{what}; not taken: no live price of the ATM {side} on {self.src.label}", now)
            return
        for u in want:
            self._open(u, now, s, br, opt)
        us = round((time.perf_counter() - t0) * 1e6)
        ms = round(max(late, 0.0) * 1000)
        s["state"], s["lag_ms"], s["decide_us"] = f"{side} entry", ms, us
        self.stats["entries"] += 1
        note(sig, f"{what}: BUY {opt['symbol']} @ {opt['ltp']:,.2f}; decided {us} µs after the tick that closed the candle "
                  f"({ms} ms after its close); stop {br['stop']:,.2f}, target {br['target']:,.2f} (future)", now)

    def _sell_entry(self, sig: dict, s: dict, br: dict, what: str, users: list, now: dt.datetime, today: dt.date, t0: float) -> None:
        """Option Selling (rule 7): the same break into everybody's selling book (switched on, flat, served here). Both legs need a live
        price: an option is never sold without its hedge (owner: "hedge proper buy hone chahiye")."""
        side = br["side"]
        books = [(uid, sell_book(u), u) for uid, u in users]
        if any(b["position"] and b["position"].get("src", ANGEL) == self.source for _, b, _ in books):
            s["sell_state"] = "not taken: a trade is open"
            if any(b["enabled"] for _, b, _ in books):
                note(sig, f"{what}; option selling: not taken (a trade is open)", now)
            return
        want = [(b, u) for uid, b, u in books if b["enabled"] and not b["position"] and self._serves(uid)]
        if not want:
            s["sell_state"] = f"{side} break (nobody switched on)"
            return
        sp = self.spread_now(side, today)
        if sp is None:
            s["sell_state"] = f"{side} break: no live price of the option to sell or of its hedge, not taken"
            note(sig, f"{what}; option selling not taken: no live price of the {'PUT' if side == 'CALL' else 'CALL'} to sell or of its hedge "
                      f"on {self.src.label} (never sold without the hedge)", now)
            return
        opened = sum(self._open_sell(b, u, now, s, br, sp) for b, u in want)
        if not opened:
            s["sell_state"] = f"{side} break: entry skipped (the size, see the log)"
            return
        us = round((time.perf_counter() - t0) * 1e6)
        s["sell_state"], s["sell_decide_us"] = f"{side} entry", us
        self.stats["sell_entries"] += 1
        self.stats["sell_last_us"] = us
        note(sig, f"{what}: option selling: BUY {sp['hedge']['symbol']} @ {sp['hedge']['entry']:,.2f} (hedge, first), then SELL "
                  f"{sp['sell']['symbol']} @ {sp['sell']['entry']:,.2f}; decided {us} µs after the tick that closed the candle", now)

    def _exp_entry(self, sig: dict, s: dict, br: dict, what: str, users: list, now: dt.datetime, today: dt.date, t0: float) -> None:
        """Expiry Break (rule 8): the same break into everybody's expiry book (switched on, flat, served here), only on an expiry day and
        only in the direction of the setup's run: BUY the option of today's expiry EXP_ITM points in the money."""
        side = br["side"]
        b0 = self._book0
        if b0 is None or b0["day"] != today:
            s["exp_state"] = "not an expiry day"
            return
        if not with_run(s["kind"], side):
            s["exp_state"] = f"{side} break against the {s['kind']} run: not taken"
            return
        books = [(uid, expiry_book(u), u) for uid, u in users]
        if any(b["position"] and b["position"].get("src", ANGEL) == self.source for _, b, _ in books):
            s["exp_state"] = "not taken: a trade is open"
            if any(b["enabled"] for _, b, _ in books):
                note(sig, f"{what}; expiry break: not taken (a trade is open)", now)
            return
        want = [(b, u) for uid, b, u in books if b["enabled"] and not b["position"] and self._serves(uid)]
        if not want:
            s["exp_state"] = f"{side} break (nobody switched on)"
            return
        opt = self.option_itm(side, today)
        if opt is None:
            s["exp_state"] = f"{side} break: no live price of today's in-the-money {side}, not taken"
            note(sig, f"{what}; expiry break not taken: no live price of today's {side} {EXP_ITM:g} points in the money on {self.src.label}", now)
            return
        opened = sum(self._open_exp(b, u, now, s, br, opt) for b, u in want)
        if not opened:
            s["exp_state"] = f"{side} break: entry skipped (the size, see the log)"
            return
        us = round((time.perf_counter() - t0) * 1e6)
        s["exp_state"], s["exp_decide_us"] = f"{side} entry", us
        self.stats["exp_entries"] += 1
        self.stats["exp_last_us"] = us
        note(sig, f"{what}: expiry break: BUY {opt['symbol']} @ {opt['ltp']:,.2f} ({EXP_ITM:g} points in the money, expires today); decided "
                  f"{us} µs after the tick that closed the candle", now)

    def _new_setups(self, sig: dict, now: dt.datetime, today: dt.date, b3: dt.datetime, a: float) -> bool:
        """Setups on the newest closed 15-minute candle (also any the app has not seen yet today, e.g. after a restart)."""
        top = boundary(b3, 15)
        if top is None or top <= dt.datetime.combine(today, SESSION_OPEN) or sig.get("last15") == _key(top - _M15):
            return False
        b15 = bars(self.minutes(today), today, b3, 15)
        if not b15:
            return False
        have = {_skey(x) for x in sig.get("setups", [])}
        for x in setups(self.hist15[-120:] + b15, self.lines, a, today):
            k = _key(x["t"])
            if f"{k} {x['kind']}" in have or (sig.get("last15") and k <= sig["last15"]):
                continue
            s = {**x, "t": k, "run_t": _key(x["run_t"]), "state": "watching"}
            if x["t"] + _M15 < b3:                           # seen late (after a restart): it may have broken already
                br = first_break(self._m3, x, a)
                if br is not None:
                    s["break"], s["state"] = _brk(br), "missed (it broke before the app saw the setup)"
            sig.setdefault("setups", []).append(s)
            note(sig, f"setup {x['kind']} on the {k[11:]} 15-minute candle (high {x['high']:,.2f}, low {x['low']:,.2f}): "
                      + ("watching the 3-minute channel" if s["state"] == "watching" else s["state"]), now)
        sig["last15"] = _key(b15[-1]["t"])
        return True

    def _arm(self, sig: dict, m3: list[dict], a: float) -> None:
        """For every waiting setup, the channel its NEXT 3-minute candle will be judged against (from the candles closed so far)."""
        arms = {}
        for s in sig.get("setups", []):
            if s.get("state") != "watching":
                continue
            k = _skey(s)
            arm = self._arms.get(k)
            if arm is None or arm["i"] + 1 != len(arm["seg"]):     # not judged through its arm this candle: from the day's candles
                sx = _parse(s)
                seg, start = seg_of(m3, sx)
                if seg is None:
                    continue
                arm = {"seg": seg, "start": start, "mirror": sx["mirror"], "kind": s["kind"], "red_end": sx["t"] + _M15}
            arm["i"] = len(arm["seg"])
            arm["ch"] = next_channel(arm["seg"], arm["start"], a)
            arms[k] = arm
        self._arms = arms

    def live_channels(self) -> list[dict]:
        """The channels being watched, as they stand (for the 3-minute chart): [{start, t, upper, lower, slope, kind}] at the newest candle."""
        out = []
        for arm in self._arms.values():
            ch, i = arm.get("ch"), arm.get("i", 0)
            if not ch or i < 1 or i > len(arm["seg"]):
                continue
            y0, k, off = ch
            up, lo, kk = y0 + k * (i - 1), y0 + k * (i - 1) + off, k
            if arm["mirror"]:
                up, lo, kk = -lo, -up, -k
            out.append({"start": _key(arm["seg"][0]["t"]), "t": _key(arm["seg"][i - 1]["t"]), "upper": round(up, 2), "lower": round(lo, 2),
                        "slope": round(kk, 3), "kind": arm["kind"]})
        return out

    def _open(self, u: dict, now: dt.datetime, s: dict, br: dict, opt: dict) -> None:
        fut = self.live_ltp(self._fut_tok, now.date()) or br["entry"]
        pts = abs(br["entry"] - br["stop"])
        z = sizing(u["capital"], u["risk_pct"], pts, opt["lot"], opt["ltp"])
        if z["lots"] < 1:
            note(u, f"entry skipped: a stop {pts:,.2f} future points away needs more than {u['risk_pct']:g}% for 1 lot", now)
            return
        u["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "kind": s["kind"], "setup": s["t"],
                         "side": br["side"], "fut_entry": round(fut, 2), "stop": br["stop"], "target": br["target"],
                         "symbol": opt["symbol"], "token": opt["token"], "strike": opt["strike"], "expiry": opt["expiry"], "entry": opt["ltp"],
                         "lots": z["lots"], "lot_size": opt["lot"], "qty": z["qty"], "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"],
                         "src": self.source}
        note(u, f"BUY {opt['symbol']} {z['lots']} lots ({z['qty']}) @ {opt['ltp']:,.2f} ({br['side']}, {s['kind']} {s['t'][11:]}, "
                f"{self.src.label}); future {fut:,.2f}, stop {br['stop']:,.2f}, target {br['target']:,.2f}, Rs {z['risk_rs']:,.0f} at risk", now)
        self.src.pin({opt["token"]})

    def _close(self, u: dict, now: dt.datetime, fill: float, why: str, fut: float | None) -> None:
        p = u["position"]
        pts = round(fill - p["entry"], 2)
        tr = {**{k: p.get(k) for k in ("id", "entered", "kind", "setup", "side", "symbol", "strike", "expiry", "entry", "fut_entry", "stop", "target",
                                       "lots", "qty", "risk_rs", "premium_rs", "src")},
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "exit": round(fill, 2), "fut_exit": fut, "why": why, "pts": pts, "pnl": round(pts * p["qty"], 2)}
        u["trades"].insert(0, tr)
        del u["trades"][500:]
        u["position"] = None
        note(u, f"EXIT {why}: SELL {p['symbol']} @ {fill:,.2f} ({pts:+,.2f}), Rs {tr['pnl']:+,.0f}" + (f"; future {fut:,.2f}" if fut else ""), now)

    # ---- manual entry (owner, 28 Dec 2026: "paper par order lo trend ke break se ... manually"): one paper order at the live price,
    #      as if a break to `side` just happened, into THIS person's Option Buying and Option Selling books. No auto-rule changes.
    def _manual_stop(self, side: str, fut: float) -> float:
        lv = [x["price"] for x in levels(self.hist15)] if self.hist15 else []
        pad = max(atr(self.hist15) if self.hist15 else 0.0, 20.0)
        if side == "PUT":
            above = [p for p in lv if p > fut + 2]
            return round((min(above) if above else fut + pad) + 1, 2)
        below = [p for p in lv if p < fut - 2]
        return round((max(below) if below else fut - pad) - 1, 2)

    def manual_break(self, u: dict, now: dt.datetime, side: str) -> dict:
        """Place one manual paper trade for person `u` at the live future price, both books. Returns a small summary for the caller."""
        today = now.date()
        if self._day != today:
            return {"ok": False, "why": "today's contracts are not loaded yet"}
        fut = self.live_ltp(self._fut_tok, today)
        if fut is None:
            return {"ok": False, "why": f"no live future price on {self.src.label}"}
        fut = round(fut, 2)
        stop = self._manual_stop(side, fut)
        r = abs(fut - stop)
        target = round(fut - RR * r if side == "PUT" else fut + RR * r, 2)
        br = {"t": now, "side": side, "entry": fut, "stop": stop, "target": target,
              "upper": fut, "lower": fut, "start": now, "slope": 0.0}
        s = {"kind": "MANUAL", "t": _key(now), "mirror": False, "state": "watching"}
        out = {"ok": True, "side": side, "entry": fut, "stop": stop, "target": target, "buy": None, "sell": None}
        if u.get("position") and u["position"].get("src", ANGEL) == self.source:
            out["buy"] = "a trade is already open"
        else:
            opt = self.option_now(side, today)
            if opt is None:
                out["buy"] = "no live ATM option price"
            else:
                before = u.get("position")
                self._open(u, now, s, br, opt)
                out["buy"] = f"BUY {opt['symbol']} @ {opt['ltp']:,.2f}" if u.get("position") is not before else "size < 1 lot"
        sb = sell_book(u)
        if sb.get("position") and sb["position"].get("src", ANGEL) == self.source:
            out["sell"] = "a trade is already open"
        else:
            sp = self.spread_now(side, today)
            if sp is None:
                out["sell"] = "no live price of the option to sell or its hedge"
            else:
                out["sell"] = "opened" if self._open_sell(sb, u, now, s, br, sp) else "size < 1 lot"
        note(self.book.state().setdefault("signal", {}), f"MANUAL {side} at {fut:,.2f} (owner): buy={out['buy']}, sell={out['sell']}", now)
        self.book.save()
        return out

    # ---- Option Selling (rule 7)
    def spread_now(self, side: str, today: dt.date) -> dict | None:
        """The directional hedge for a break to `side` at live prices, from memory: CALL (up) -> SELL the PUT one strike under the ATM + BUY
        the PUT HEDGE_GAP under it; PUT (down) -> SELL the CALL one strike over the ATM + BUY the CALL HEDGE_GAP over it. None unless both
        legs have a fresh price."""
        b = self._book
        spot = self._spot(today)
        if b is None or b["day"] != today or spot is None:
            return None
        atm = self._nearest(spot)
        kk = spread_strikes(b["keys"], atm, side) if atm is not None else None
        if kk is None:
            return None
        ot = "PE" if side == "CALL" else "CE"
        cs, ch = b["strikes"].get(kk[0], {}).get(ot), b["strikes"].get(kk[1], {}).get(ot)
        if cs is None or ch is None:
            return None
        ps, ph = self.live_ltp(cs.token, today, ENTRY_TICK_AGE), self.live_ltp(ch.token, today, ENTRY_TICK_AGE)
        if ps is None or ph is None:
            return None
        return {"type": ot, "sell": {"symbol": cs.symbol, "token": str(cs.token), "strike": kk[0], "entry": ps},
                "hedge": {"symbol": ch.symbol, "token": str(ch.token), "strike": kk[1], "entry": ph},
                "expiry": b["expiry"], "lot": cs.lot_size, "spot": spot}

    def _years_fwd(self, now: dt.datetime, fut: float, spot: float, expiry: dt.date) -> tuple[float, float]:
        """Years to the options' expiry and their forward: the index plus the future's premium in proportion to the time (the future
        itself when there is no index price)."""
        year = 365.0 * 86400.0
        t = max((dt.datetime.combine(expiry, SESSION_CLOSE) - now).total_seconds(), 60.0) / year
        fwd = fut
        try:
            fe = dt.date.fromisoformat(str(self.fut["expiry"])[:10]) if self.fut else None
        except ValueError:
            fe = None
        if fe is not None and spot and spot != fut:
            tf = max((dt.datetime.combine(fe, SESSION_CLOSE) - now).total_seconds(), 60.0) / year
            fwd = spot + (fut - spot) * min(1.0, t / tf)
        return t, fwd

    def _open_sell(self, b: dict, u: dict, now: dt.datetime, s: dict, br: dict, sp: dict) -> int:
        """One person's directional hedge, in the order a broker needs it: the hedge BOUGHT first, then the option SOLD (paper fills at the
        live prices). Returns 1 when opened."""
        today = now.date()
        fut = self.live_ltp(self._fut_tok, today) or br["entry"]
        pts = abs(br["entry"] - br["stop"])
        t, fwd = self._years_fwd(now, fut, sp["spot"], sp["expiry"])
        z = spread_sizing(u["capital"], u["risk_pct"], pts, br["side"], sp["sell"]["entry"], sp["hedge"]["entry"], sp["sell"]["strike"],
                          sp["hedge"]["strike"], fwd, t, sp["lot"], sp["spot"])
        if z["lots"] < 1:
            note(b, f"entry skipped ({br['side']} break, {s['kind']} {s['t'][11:]}): {z['why']}", now)
            return 0
        b["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "kind": s["kind"], "setup": s["t"],
                         "side": br["side"], "type": sp["type"], "fut_entry": round(fut, 2), "stop": br["stop"], "target": br["target"],
                         "hedge": dict(sp["hedge"]), "sell": dict(sp["sell"]), "expiry": sp["expiry"].isoformat(), "credit": z["credit"],
                         "lots": z["lots"], "lot_size": sp["lot"], "qty": z["qty"], "risk_rs": z["risk_rs"], "margin_rs": z["margin_rs"],
                         "max_loss_rs": z["max_loss_rs"], "iv": z["iv"], "src": self.source}
        h, x = sp["hedge"], sp["sell"]
        note(b, f"1) BUY {h['symbol']} @ {h['entry']:,.2f} (hedge)  2) SELL {x['symbol']} @ {x['entry']:,.2f}: {z['lots']} lots ({z['qty']}), "
                f"credit {z['credit']:,.2f} a unit ({br['side']} break, {s['kind']} {s['t'][11:]}, {self.src.label}); future {fut:,.2f}, stop "
                f"{br['stop']:,.2f}, target {br['target']:,.2f}; Rs {z['risk_rs']:,.0f} at risk at the stop, margin about Rs {z['margin_rs']:,.0f}", now)
        self.src.pin({h["token"], x["token"]})
        return 1

    def _close_sell(self, b: dict, now: dt.datetime, fs: float, fh: float, why: str, fut: float | None) -> None:
        """Out of a directional hedge, in the safe order: the sold option BOUGHT back first, then the hedge SOLD (paper fills at the live prices)."""
        p = b["position"]
        q = p["qty"]
        se, he = p["sell"]["entry"], p["hedge"]["entry"]
        pts = round((se - fs) + (fh - he), 2)
        c1, c2 = est_costs(fs, se, q), est_costs(he, fh, q)        # (bought, sold): the sold leg is bought at the exit, the hedge sold at it
        tr = {**{k: p.get(k) for k in ("id", "entered", "kind", "setup", "side", "type", "expiry", "fut_entry", "stop", "target", "lots", "qty",
                                       "risk_rs", "margin_rs", "src")},
              "symbol": p["sell"]["symbol"], "hedge_symbol": p["hedge"]["symbol"], "sell_entry": se, "sell_exit": round(fs, 2),
              "hedge_entry": he, "hedge_exit": round(fh, 2), "entry": round(se - he, 2), "exit": round(fs - fh, 2),
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "fut_exit": fut, "why": why, "pts": pts, "pnl": round(pts * q, 2),
              "charges": round(c1["charges"] + c2["charges"], 2), "slippage": round(c1["slippage"] + c2["slippage"], 2)}
        b["trades"].insert(0, tr)
        del b["trades"][500:]
        b["position"] = None
        note(b, f"EXIT {why}: 1) BUY back {p['sell']['symbol']} @ {fs:,.2f}  2) SELL {p['hedge']['symbol']} @ {fh:,.2f} (hedge): {pts:+,.2f} a unit, "
                f"Rs {tr['pnl']:+,.0f}" + (f"; future {fut:,.2f}" if fut else ""), now)

    # ---- Expiry Break (rule 8)
    def _open_exp(self, b: dict, u: dict, now: dt.datetime, s: dict, br: dict, opt: dict) -> int:
        """One person's Expiry Break trade: BUY the in-the-money option of today's expiry (paper fill at its live price), sized by its own
        delta (Black-76 at its implied vol) so that the future reaching the stop costs the risk %. Returns 1 when opened."""
        today = now.date()
        fut = self.live_ltp(self._fut_tok, today) or br["entry"]
        pts = abs(br["entry"] - br["stop"])
        call = br["side"] == "CALL"
        t, fwd = self._years_fwd(now, fut, opt["spot"], dt.date.fromisoformat(opt["expiry"]))
        dl = itm_delta(opt["ltp"], fwd, opt["strike"], t, "CE" if call else "PE")
        z = sizing(u["capital"], u["risk_pct"], pts, opt["lot"], opt["ltp"], delta=dl)
        if z["lots"] < 1:
            note(b, f"entry skipped ({br['side']} break, {s['kind']} {s['t'][11:]}): a stop {pts:,.2f} future points away needs more than "
                    f"{u['risk_pct']:g}% for 1 lot (delta {dl:.2f})", now)
            return 0
        e = br["entry"]
        be = round(e + EXP_TRAIL_AT * pts if call else e - EXP_TRAIL_AT * pts, 2)
        b["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "kind": s["kind"], "setup": s["t"],
                         "side": br["side"], "fut_entry": round(fut, 2), "rule_entry": e, "r_pts": round(pts, 2), "stop": br["stop"],
                         "stop0": br["stop"], "be_at": be, "best": 0.0, "best_upto": _key(br["t"] + 2 * _M1),
                         "symbol": opt["symbol"], "token": opt["token"], "strike": opt["strike"], "atm": opt["atm"], "expiry": opt["expiry"],
                         "entry": opt["ltp"], "delta": round(dl, 3), "lots": z["lots"], "lot_size": opt["lot"], "qty": z["qty"],
                         "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"], "src": self.source}
        note(b, f"BUY {opt['symbol']} {z['lots']} lots ({z['qty']}) @ {opt['ltp']:,.2f} ({br['side']}, {EXP_ITM:g} points in the money, expires "
                f"today; {s['kind']} {s['t'][11:]}, {self.src.label}); future {fut:,.2f}, stop {br['stop']:,.2f}, delta {dl:.2f}, Rs "
                f"{z['risk_rs']:,.0f} at risk; at {be:,.2f} the stop goes to the entry and then trails", now)
        self.src.pin({opt["token"]})
        return 1

    def _close_exp(self, b: dict, now: dt.datetime, fill: float, why: str, fut: float | None) -> None:
        p = b["position"]
        pts = round(fill - p["entry"], 2)
        tr = {**{k: p.get(k) for k in ("id", "entered", "kind", "setup", "side", "symbol", "strike", "atm", "expiry", "entry", "fut_entry",
                                       "rule_entry", "r_pts", "stop0", "stop", "be_at", "best", "delta", "lots", "qty", "risk_rs", "premium_rs",
                                       "src")},
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "exit": round(fill, 2), "fut_exit": fut, "why": why, "pts": pts,
              "pnl": round(pts * p["qty"], 2)}
        b["trades"].insert(0, tr)
        del b["trades"][500:]
        b["position"] = None
        self._trail_upto.pop(p.get("id", ""), None)
        note(b, f"EXIT {why}: SELL {p['symbol']} @ {fill:,.2f} ({pts:+,.2f}), Rs {tr['pnl']:+,.0f}" + (f"; future {fut:,.2f}" if fut else ""), now)

    # ---- the loop
    def tick(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        today = now.date()
        feed = self.feed
        if feed is None:
            return                                   # Sahi without a running Sahi engine: its people are on the Angel One runner
        if self._listening is not feed:
            feed.listeners.append(self._on_tick)
            self._listening = feed
        is_open = market_open(now, NSE)
        if is_open:
            st = self.book.state()
            if self._day == today:
                changed = self.step(st, now)
            else:                                    # today's contracts not loaded yet: no new trade, but open ones are still managed
                changed = self._exits([(uid, user_state(st, uid)) for uid in list(st.get("users", {}))], now, today)
            if changed:
                self.book.save()                     # after the decision, never before it
        self._housekeeping(now, today, is_open)

    def _housekeeping(self, now: dt.datetime, today: dt.date, is_open: bool) -> None:
        """Everything that is not a decision, after the decision: the day's contracts, subscriptions, who is traded here, the strikes
        kept live, today's minutes from the candle API when needed. Timers only; the slow parts run as background jobs."""
        mono = time.monotonic()
        if self._day != today and mono - self._day_at > 60:
            self._day_at = mono
            self._task("day", lambda: self._load_day(today))
        if self._fut_tok is None:
            return
        f = self.feed
        if mono - self._sub_at > 5:
            self._sub_at = mono
            f.subscribe_many("NFO", [self._fut_tok])              # before the open too, so the day's first trade is in the 09:15 minute
            if self.index_tok:
                f.subscribe_many(self.index_exch, [self.index_tok])
        if self._mine is not None and mono - self._mine_at > 15:
            self._mine_at = mono
            self._mine = {uid for uid in self.book.state().get("users", {}) if runner_for(uid) is self}
        if mono - self._pin_at > 30:
            self._pin_at = mono
            self._pin(today)
            self._warm_charts(now)
        if is_open:
            if (self._need is not None and not self._hist_ok(today) and mono - self._hist_at > HIST_RETRY_SECONDS
                    and now >= self._need + dt.timedelta(seconds=63)):
                self._hist_at = mono
                self._task("minutes", lambda: self._fill_history(today, 1))
        elif self._hist_for != today and mono - self._hist_at > 600:
            # market closed: the page still shows the day; its minutes are read once if the live ones are not complete
            self._hist_at = mono
            end = min(now, dt.datetime.combine(today, SESSION_CLOSE)).replace(second=0, microsecond=0)
            if now.weekday() >= 5 or now.time() < SESSION_OPEN or holes(self.minutes(today), end):
                self._task("minutes", lambda: self._fill_history(today, 5))
            else:
                self._hist_for = today

    def _pin(self, today: dt.date) -> None:
        """The strikes near the ATM, Option Selling's hedges, on an expiry day Expiry Break's in-the-money options of today's expiry, and this
        runner's open trades' options stay subscribed, so their live price is in memory."""
        toks: set[str] = set()
        b = self._book
        spot = self._spot(today)
        if b is not None and b["day"] == today and spot is not None and b["keys"]:
            keys = b["keys"]
            i = bisect.bisect_left(keys, spot)
            for k in keys[max(0, i - PIN_STRIKES):i + PIN_STRIKES]:
                toks.update(str(c.token) for c in b["strikes"][k].values())
            # Option Selling's hedges (HEDGE_GAP beyond the strike sold): the PUTs that far under the price, the CALLs that far over it
            for at, ot in ((spot - SELL_OTM - HEDGE_GAP, "PE"), (spot + SELL_OTM + HEDGE_GAP, "CE")):
                for k in keys[bisect.bisect_left(keys, at - 2 * SELL_OTM):bisect.bisect_right(keys, at + 2 * SELL_OTM)]:
                    c = b["strikes"][k].get(ot)
                    if c is not None:
                        toks.add(str(c.token))
        b0 = self._book0
        if b0 is not None and b0["day"] == today and spot is not None and b0["keys"]:
            # Expiry Break (rule 8): today's CALLs EXP_ITM under the price and PUTs EXP_ITM over it, EXP_PIN strikes each side
            try:
                k0 = b0["keys"]
                for at, ot in ((spot - EXP_ITM, "CE"), (spot + EXP_ITM, "PE")):
                    i = bisect.bisect_left(k0, at)
                    for k in k0[max(0, i - EXP_PIN):i + EXP_PIN]:
                        c = b0["strikes"][k].get(ot)
                        if c is not None:
                            toks.add(str(c.token))
            except Exception:
                self._failed("expiry break pins")
        for u in self.book.state().get("users", {}).values():
            toks.update(self._held_tokens(u))
        if toks:
            self.src.pin(toks)

    def _held_tokens(self, u: dict) -> set[str]:
        """The options of a person's open trades on this runner, in all three books."""
        out: set[str] = set()
        p = u.get("position")
        if p and p.get("src", ANGEL) == self.source:
            out.add(str(p["token"]))
        sp = (u.get("sell") or {}).get("position")
        if sp and sp.get("src", ANGEL) == self.source:
            out.update((str(sp["sell"]["token"]), str(sp["hedge"]["token"])))
        ep = (u.get("expiry") or {}).get("position")
        if ep and ep.get("src", ANGEL) == self.source and ep.get("token"):
            out.add(str(ep["token"]))
        return out

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        self._wake = asyncio.Event()
        await asyncio.sleep(20)
        while True:
            self._wake.clear()
            try:
                self.tick(now_ist())
            except Exception:
                log.exception("channel break (%s) step failed", self.source)
            try:
                await asyncio.wait_for(self._wake.wait(), POLL_SECONDS)
            except asyncio.TimeoutError:
                pass

    # ---- the page (never on the trading path: every open browser asks every 3 s, in market hours too, on the event loop the decisions use)
    def _chart_day(self, today: dt.date) -> dt.date:
        """The day the page draws: today once it has a minute, else (market closed) the last day the candle API gave."""
        has = (self._tick_day == today and bool(self._mins)) or (self._hist_day == today and bool(self._hist))
        return today if has or self._hist_day is None or self._hist_day == today else self._hist_day

    def _fut_newest(self, day: dt.date) -> dt.datetime | None:
        c = []
        if self._tick_day == day and self._mins:
            c.append(max(self._mins))
        if self._hist_day == day and self._hist_last is not None:
            c.append(self._hist_last)
        return max(c) if c else None

    def page_charts(self, today: dt.date) -> tuple[str, str, str, str]:
        """(key of the 15-minute history, its candles, the chart day's 15-minute candles, its 3-minute candles): JSON texts. The history is
        written once a day; the day's candles are kept between polls (chart_candles.Day: a poll makes only the newest two)."""
        day = self._chart_day(today)
        h = self.hist15
        hit = self._pg_hist
        if hit is None or hit[0] is not h or hit[1] != day:
            cs = (chart_candles.candle_json(r["t"], r["open"], r["high"], r["low"], r["close"]) for r in h[-250:] if r["t"].date() < day)
            text = "[" + ",".join(x for x in cs if x) + "]"
            self._pg_hist = hit = (h, day, text, hashlib.sha1(text.encode()).hexdigest()[:12])
        key = (day, self._fut_tok, self._ver, self._tick_day)
        newest = self._fut_newest(day)
        return hit[3], hit[2], self._pg_c15.json(key, day, newest, self._minute), self._pg_c3.json(key, day, newest, self._minute)

    async def _load_opt(self, tok: str, days: int) -> None:
        """One option's minutes from the candle API, for its chart. A failed or empty answer (Angel One's 403 in market hours, a Sahi
        hiccup) keeps the minutes it had (before, an empty one wiped the chart's morning until the next ask 10 minutes later) and is
        asked again in OPT_RETRY seconds."""
        try:
            df = await self.src.engine._candles("NFO", tok, "ONE_MINUTE", days, include_partial=True)
            rows = _rows1(df) if df is not None else []
        except Exception:
            self._opt_again_soon(tok)
            raise
        if not rows:
            self._opt_again_soon(tok)
            return
        self._opt_cache[tok] = (time.monotonic(), rows, {r[0]: r for r in rows}, rows[-1][0])

    def _opt_due(self, tok: str, now: dt.datetime, feed, tmap=None, conv=None) -> bool:
        """An option chart's minutes are asked from the candle API when the live ones miss the session's first minute (after a restart, or a
        strike subscribed late) and the last ask is OPT_REFRESH old (OPT_RETRY after a failure); never while the decisions wait for their
        own minutes from the same API: those come first."""
        if not self._hist_ok(now.date()):
            return False
        if tmap is None:
            tmap, conv = chart_candles.tick_minutes(feed, tok)
        hit = self._opt_cache.get(tok)
        return tmap.get(conv(dt.datetime.combine(now.date(), SESSION_OPEN))) is None and (hit is None or time.monotonic() - hit[0] > OPT_REFRESH)

    def _ensure_opt(self, tok: str, now: dt.datetime, feed, tmap=None, conv=None):
        """The option's cache entry as it stands now; its minutes queued for the candle API when due (_opt_due)."""
        if self._opt_due(tok, now, feed, tmap, conv):
            hit = self._opt_cache.get(tok)
            self._opt_cache[tok] = (time.monotonic(), *(hit[1:] if hit else ([], {}, None)))      # asked: not queued again meanwhile
            if tok not in self._opt_q:
                self._opt_q.append(tok)
            days = 1 if now.weekday() < 5 and now.time() >= SESSION_OPEN else 5
            self._task("opt", lambda: self._ask_opts(days))
        return self._opt_cache.get(tok)

    async def _ask_opts(self, days: int) -> None:
        """The queued option charts' minutes, ONE ask at a time, OPT_GAP apart (a burst of asks made Angel One refuse and pause every candle
        ask of the app, the strategies' too). A refusal ends the round: the rest are asked again in OPT_RETRY seconds."""
        first = True
        while self._opt_q:
            if not first:
                await asyncio.sleep(OPT_GAP)
            first = False
            tok = self._opt_q.pop(0)
            try:
                await self._load_opt(tok, days)
            except Exception:
                for rest in self._opt_q:
                    self._opt_again_soon(rest)
                self._opt_q.clear()
                raise

    def _warm_charts(self, now: dt.datetime) -> None:
        """The option charts' minutes asked AHEAD, every 30 s with _pin, so a page opened after a restart or after the strike moved finds
        the whole day in memory at once (owner, 23 Dec 2026: "dekhna data turant aana chahiye"): the CALL / PUT of both tabs and Option
        Selling's hedges as the page shows them now, and the open trades' own options. Only a background ask; the loop never waits."""
        b, feed = self._book, self.feed
        today = now.date()
        if b is None or feed is None or b["day"] != today:
            return
        toks: set[str] = set()
        atm = self._chart_atm(today)
        if atm is not None:
            for ot in ("CE", "PE"):
                c = b["strikes"].get(atm, {}).get(ot)
                if c is not None:
                    toks.add(str(c.token))
            # Option Selling: the CALL a break DOWN sells (and its hedge), the PUT a break UP sells (and its hedge)
            for brk, ot in (("PUT", "CE"), ("CALL", "PE")):
                for k in spread_strikes(b["keys"], atm, brk) or ():
                    c = b["strikes"].get(k, {}).get(ot)
                    if c is not None:
                        toks.add(str(c.token))
            # Expiry Break (rule 8), on an expiry day: today's in-the-money CALL and PUT as its page shows them
            b0 = self._book0
            if b0 is not None and b0["day"] == today:
                try:
                    toks.update(c[1] for c in self._exp_chart_opts(b0, atm))
                except Exception:
                    self._failed("expiry break charts")
        for u in self.book.state().get("users", {}).values():
            toks.update(self._held_tokens(u))
        for tok in sorted(toks):
            self._ensure_opt(tok, now, feed)

    def _opt_again_soon(self, tok: str) -> None:
        old = self._opt_cache.get(tok)
        self._opt_cache[tok] = (time.monotonic() - OPT_REFRESH + OPT_RETRY, *(old[1:] if old else ([], {}, None)))

    def _opt_json(self, tok: str, now: dt.datetime, feed) -> str:
        """One option's 3-minute premium candles as JSON text: the live ticks' minutes, the candle API's minutes (asked in the background, at
        most every 10 minutes and only when the live ones do not cover the day); the API's minutes are the record before the newest one it
        gave, the live ones after it and wherever it has none. Kept between polls."""
        today = now.date()
        tmap, conv = chart_candles.tick_minutes(feed, tok)

        def live(k, tmap=tmap, conv=conv):
            v = tmap.get(conv(k)) if k.date() == today else None
            return (k, v[0], v[1], v[2], v[3]) if v is not None else None

        hit = self._ensure_opt(tok, now, feed, tmap, conv)
        rmap, rlast = (hit[2], hit[3]) if hit else (_NO_ROWS, None)
        rkey = (id(hit[1]), len(hit[1]), rlast) if hit else None          # the candle API's copy these candles came from

        def look(k, rmap=rmap, rlast=rlast, live=live):
            if rlast is not None and k < rlast:
                r = rmap.get(k)
                return r if r is not None else live(k)
            v = live(k)
            return v if v is not None else rmap.get(k)

        known = self._pg_onew.get(tok)
        nm = chart_candles.newest_minute(tmap, conv, getattr(feed.latest.get(tok), "exch_ts", None), today, SESSION_CLOSE, known)
        cand = [m for m in (rlast, known if known is not None and known.date() == today else None, nm) if m is not None]
        newest = max(cand) if cand else None
        if newest is not None and newest.date() == today:
            self._pg_onew[tok] = newest
        day = newest.date() if newest is not None else today
        ser = self._pg_opt.get(tok)
        if ser is None:
            ser = self._pg_opt[tok] = chart_candles.Day(3, SESSION_OPEN, SESSION_CLOSE)
        return ser.json((day, rkey), day, newest, look)

    def _ltp_text(self, tok: str) -> str:
        ltp = self.ltp(tok)
        return json.dumps(ltp) if ltp is not None and math.isfinite(ltp) else "null"

    def _exp_chart_opts(self, bk: dict, atm: float | None) -> list[tuple[str, str, str, float]]:
        """Rule 8's charts: (side, token, symbol, strike) of the CALL EXP_ITM points under and the PUT EXP_ITM points over the strike of
        `bk` nearest the charts' ATM."""
        a0 = _near(bk["keys"], atm) if atm is not None else None
        out = []
        if a0 is None:
            return out
        for side, ot in (("CALL", "CE"), ("PUT", "PE")):
            k = itm_strike(bk["keys"], a0, side)
            c = bk["strikes"].get(k, {}).get(ot) if k is not None else None
            if c is not None:
                out.append((side, str(c.token), c.symbol, k))
        return out

    def _exp_charts_json(self, now: dt.datetime, feed) -> str:
        """Expiry Break's option charts (rule 8): the CALL and the PUT it buys, EXP_ITM points in the money, of the expiry that ends today
        (on another day: of the next expiry, the contracts its next expiry day trades); an open trade's own option for its side."""
        today = now.date()
        b0 = self._book0
        bk = b0 if b0 is not None and b0["day"] == today else self._book
        held = {}
        for u in self.book.state().get("users", {}).values():
            p = (u.get("expiry") or {}).get("position")
            if p and p.get("src", ANGEL) == self.source:
                held[p["side"]] = p
        shown = {side: (tok, sym, k) for side, tok, sym, k in self._exp_chart_opts(bk, self._chart_atm(today))}
        out = []
        for side in ("CALL", "PUT"):
            if side in held:
                p = held[side]
                tok, sym, k = str(p["token"]), p["symbol"], p.get("strike")
            elif side in shown:
                tok, sym, k = shown[side]
            else:
                continue
            out.append(json.dumps(side) + ':{"symbol":' + json.dumps(sym, ensure_ascii=False) + ',"token":' + json.dumps(tok) + ',"strike":'
                       + json.dumps(k) + ',"ltp":' + self._ltp_text(tok) + ',"held":' + ("true" if side in held else "false")
                       + ',"candles":' + self._opt_json(tok, now, feed) + "}")
        return "{" + ",".join(out) + "}"

    def _trim_caches(self) -> None:
        while len(self._opt_cache) > 20:
            self._opt_cache.pop(next(iter(self._opt_cache)))
        while len(self._pg_opt) > 20:
            self._pg_opt.pop(next(iter(self._pg_opt)))
        if len(self._pg_onew) > 50:
            self._pg_onew.clear()

    def option_charts_json(self, now: dt.datetime, book: str = "buy") -> str:
        """The option charts of a tab, 3-minute premium candles as JSON text {CALL: {...}, PUT: {...}}. Option Buying: the ATM CALL and PUT
        (an open trade's own option for its side). Option Selling (rule 7): the CALL that a break down sells and the PUT that a break up
        sells (an open trade's own legs for its side), each with its hedge (symbol, token, price). Expiry Break (rule 8): _exp_charts_json."""
        today = now.date()
        ob, feed = self._book, self.feed
        if ob is None or feed is None:
            return "{}"
        if book == "expiry":
            text = self._exp_charts_json(now, feed)
            self._trim_caches()
            return text
        sell = book == "sell"
        held = {}
        for u in self.book.state().get("users", {}).values():
            p = (u.get("sell") or {}).get("position") if sell else u.get("position")
            if p and p.get("src", ANGEL) == self.source:
                held["CALL" if (p["type"] == "CE" if sell else p["side"] == "CALL") else "PUT"] = p
        atm = self._chart_atm(today)                                  # held near the halfway mark: the charts do not flip between strikes
        out = []
        def hedge_text(sym: str, tok: str, k) -> str:
            # the hedge's own 3-minute chart too, shown now, before any trade (owner, 23 Dec 2026: "selling me jab hedge buy karega tab
            # uska chart bhi aana chahiye", "matlab abhi hi aajaye uss strike ka chart")
            return (',"hedge":{"symbol":' + json.dumps(sym, ensure_ascii=False) + ',"token":' + json.dumps(tok) + ',"strike":' + json.dumps(k)
                    + ',"ltp":' + self._ltp_text(tok) + ',"candles":' + self._opt_json(tok, now, feed) + "}")

        for side, ot in (("CALL", "CE"), ("PUT", "PE")):
            hedge = ""
            if side in held:
                p = held[side]
                leg = p["sell"] if sell else p
                tok, sym, k = str(leg["token"]), leg["symbol"], leg.get("strike")
                if sell:
                    hedge = hedge_text(p["hedge"]["symbol"], str(p["hedge"]["token"]), p["hedge"].get("strike"))
            elif sell:
                kk = spread_strikes(ob["keys"], atm, "PUT" if side == "CALL" else "CALL") if atm is not None else None
                cs = ob["strikes"].get(kk[0], {}).get(ot) if kk else None
                ch = ob["strikes"].get(kk[1], {}).get(ot) if kk else None
                if cs is None or ch is None:
                    continue
                tok, sym, k = str(cs.token), cs.symbol, kk[0]
                hedge = hedge_text(ch.symbol, str(ch.token), kk[1])
            else:
                c = ob["strikes"].get(atm, {}).get(ot) if atm is not None else None
                if c is None:
                    continue
                tok, sym, k = str(c.token), c.symbol, atm
            arr = self._opt_json(tok, now, feed)
            out.append(json.dumps(side) + ':{"symbol":' + json.dumps(sym, ensure_ascii=False) + ',"token":' + json.dumps(tok) + ',"strike":' + json.dumps(k)
                       + ',"ltp":' + self._ltp_text(tok) + ',"held":' + ("true" if side in held else "false") + hedge + ',"candles":' + arr + "}")
        self._trim_caches()
        return "{" + ",".join(out) + "}"

    def option_charts(self, now: dt.datetime, book: str = "buy") -> dict:
        return json.loads(self.option_charts_json(now, book))


def start(group) -> dict[str, Runner]:
    """Both runners (app.main): Angel One's on the Angel One engine, Sahi's on the Sahi engine whenever that one runs."""
    RUNNERS[ANGEL] = Runner(AngelSource(group.angel), route=True)
    RUNNERS[SAHI] = Runner(SahiSource(group), route=True)
    for r in RUNNERS.values():
        asyncio.create_task(r.loop())
    return RUNNERS


# ------------------------------------------------------------------------------------------------------------------ view
def _ts(t: dt.datetime) -> int:
    import calendar
    return calendar.timegm(t.timetuple())        # IST wall clock encoded as UTC seconds (as every chart here)


_JSON = {"ensure_ascii": False, "allow_nan": False, "separators": (",", ":"), "default": fast_json._default}
_NO_ROWS: dict = {}
_TRADES: dict[int, tuple] = {}
_LOGS: dict[int, tuple] = {}


def _costs(t: dict) -> dict:
    """A closed trade's est. costs: kept in an Option Selling trade (two legs), worked out for an Option Buying one."""
    if "charges" in t:
        return {"charges": t["charges"], "slippage": t["slippage"]}
    return est_costs(t["entry"], t["exit"], t["qty"])


def _trades_part(u: dict) -> tuple:
    """(key, JSON text of the newest 200 trades with their est. costs, booked, net, wins, count) of one book (a person's Option Buying or
    their Option Selling), written again only after a new trade."""
    trades = u.get("trades", [])
    sig = (len(trades), trades[0].get("id") if trades else None)
    hit = _TRADES.get(id(u))
    if hit is not None and hit[0] is u and hit[1] == sig:
        return hit[2]
    rows = [{**t, **_costs(t)} for t in trades[:200]]
    gross = sum(t["pnl"] for t in trades)
    costs = sum(c["charges"] + c["slippage"] for c in (_costs(t) for t in trades))
    text = json.dumps(rows, **_JSON)
    out = (hashlib.sha1(text.encode()).hexdigest()[:12], text, round(gross, 2), round(gross - costs, 2), sum(1 for t in trades if t["pnl"] > 0), len(trades))
    if len(_TRADES) > 500:
        _TRADES.clear()
    _TRADES[id(u)] = (u, sig, out)
    return out


def _log_text(lg: list, n: int) -> str:
    """JSON text of a log's newest n entries (newest first), written again only when the log changed."""
    first = lg[0] if lg else None
    hit = _LOGS.get(id(lg))
    if hit is not None and hit[0] is lg and hit[1] == len(lg) and hit[2] is first and hit[3] == n:
        return hit[4]
    text = json.dumps(lg[:n], **_JSON)
    if len(_LOGS) > 500:
        _LOGS.clear()
    _LOGS[id(lg)] = (lg, len(lg), first, n, text)
    return text


def page_json(st: dict, u: dict, runner: Runner | None, now: dt.datetime, have_hist: str = "", have_trades: str = "", options: bool = True,
              book: str = "buy") -> str:
    """GET /api/channel-break as JSON text (owner, 23 Dec 2026: "charts turant open hojaye", "market open ho tab koi latency nhi aani chahiye").
    Every open browser asks every 3 s, on the event loop the trading decisions use, so nothing here is made twice: the candles are kept
    between polls, the 15-minute history / trade list / logs are JSON text written once per change, and the text is put together directly
    (no FastAPI walk of every value). A full day's poll: ~39 ms before, well under 1 ms now. `have_hist` / `have_trades`: the keys the
    browser already holds; an unchanged history or trade list is sent as null and the browser keeps its copy. `book`: "buy" (Option
    Buying, the person's own book), "sell" (Option Selling, rule 7) or "expiry" (Expiry Break, rule 8, its own page): the same lines,
    setups and candles, that book's switch, position, trades, P&L and log, and its option charts."""
    today = now.date()
    book = book if book in ("sell", "expiry") else "buy"
    sell = book == "sell"
    bk = sell_book(u) if sell else expiry_book(u) if book == "expiry" else u
    sig = st.get(runner.src.sig_key if runner is not None else "signal") or {}
    live = sig.get("day") == today.isoformat()
    fut = runner.ltp(runner._fut_tok) if runner is not None and runner._fut_tok else None
    p = bk.get("position")
    pos = None
    if p:
        own = RUNNERS.get(p.get("src", ANGEL)) or runner
        if sell:
            ls = own.ltp(p["sell"]["token"]) if own is not None else None
            lh = own.ltp(p["hedge"]["token"]) if own is not None else None
            pos = {**p, "sell": {**p["sell"], "ltp": ls}, "hedge": {**p["hedge"], "ltp": lh}, "fut": fut,
                   "open_pnl": round(((p["sell"]["entry"] - ls) + (lh - p["hedge"]["entry"])) * p["qty"], 2) if ls and lh else None}
        else:
            opt = own.ltp(p["token"]) if own is not None else None
            pos = {**p, "ltp": opt, "fut": fut, "open_pnl": round((opt - p["entry"]) * p["qty"], 2) if opt else None}
    tkey, ttext, booked, net, wins, count = _trades_part(bk)
    hkey, htext, c15, c3 = runner.page_charts(today) if runner is not None else ("", "[]", "[]", "[]")
    head = {"book": book, "enabled": bk.get("enabled", False), "capital": u["capital"], "risk_pct": u["risk_pct"],
            "lot_size": runner.lot_size if runner else DEFAULT_LOT,
            "source": runner.src.label if runner is not None else "Angel One", "lines_from": runner.lines_from if runner is not None else "",
            "speed": dict(runner.stats) if runner is not None else {},
            "future": {"symbol": runner.fut["symbol"], "ltp": fut, "token": runner._fut_tok} if runner is not None and runner.fut else None,
            "lines": runner.lines if runner is not None else [], "setups": sig.get("setups", []) if live else [],
            "live_channels": runner.live_channels() if runner is not None and live else [],
            "position": pos, "booked": booked, "net": net, "wins": wins, "count": count,
            "rules": {"run_greens": RUN_GREENS, "run_points": RUN_POINTS, "rr": RR, "last_break": LAST_BREAK.strftime("%H:%M"),
                      "exit_at": EXIT_AT.strftime("%H:%M"), "delta": DELTA, "sell_otm": SELL_OTM, "hedge_gap": HEDGE_GAP,
                      "itm": EXP_ITM, "trail_at": EXP_TRAIL_AT, "trail_gap": EXP_TRAIL_GAP},
            "keys": {"hist": hkey, "trades": tkey}}
    if book == "expiry":
        head["expiry"] = runner.expiry_info(today) if runner is not None else {"date": None, "today": False}
    opt_text = "{}"
    if options and runner is not None:
        try:
            opt_text = runner.option_charts_json(now, book)
        except Exception:
            log.exception("channel break option charts")
    return "".join((json.dumps(head, **_JSON)[:-1],
                    ',"signal_log":', _log_text(sig.get("log") or [], 60), ',"log":', _log_text(bk.get("log", []), 100),
                    ',"candles15_hist":', "null" if have_hist and have_hist == hkey else htext,
                    ',"candles15":', c15, ',"candles3":', c3,
                    ',"trades":', "null" if have_trades and have_trades == tkey else ttext,
                    ',"options":', opt_text, "}"))


def view(st: dict, u: dict, runner: Runner | None, now: dt.datetime, book: str = "buy") -> dict:
    """The page's data as one dict (the settings answer, tests): page_json's content with the 15-minute history and the day's candles in one
    list, without the option charts."""
    d = json.loads(page_json(st, u, runner, now, options=False, book=book))
    d["candles15"] = (d.pop("candles15_hist") or []) + d["candles15"]
    d.pop("options", None)
    return d
