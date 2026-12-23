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
  5. Stop: 1 point beyond the other side of the channel, read on the FUTURE. Target 1:2 on the future. Out at 15:15. One trade at a time:
     a break while a trade is open is not taken.
  6. Size: risk % of the capital (default 1 % of Rs 1 crore): lots = risk / (DELTA x stop points x lot), never more than the capital pays
     for in premium.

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
RR = 2.0
SESSION_OPEN, LAST_BREAK, EXIT_AT, SESSION_CLOSE = dt.time(9, 15), dt.time(14, 30), dt.time(15, 15), dt.time(15, 30)
ANGEL, SAHI = "angel", "sahi"
POLL_SECONDS = 1.0             # the loop wakes on every tick of the future; with no tick, once a second (exits at 15:15 etc.)
FRESH_SECONDS = 10.0           # a break is traded only when seen within this many seconds of its candle's close
ENTRY_TICK_AGE = 15.0          # the option price an entry is filled at is at most this old
EXIT_TICK_AGE = 60.0           # the future / option price an exit is read or filled at is at most this old
GAP_SECONDS = 10.0             # no tick of the future for this long inside the session = the live minutes may have a hole
LIVE_FROM = dt.time(9, 15, 1)  # the day's first tick of the future by then: the live minutes are complete from the open
HIST_RETRY_SECONDS = 30.0      # today's minutes are asked from the candle API at most this often while they are needed
PIN_STRIKES = 5                # strikes each side of the ATM kept subscribed: their live price is in memory when a break comes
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


def sizing(capital: float, risk_pct: float, fut_pts: float, lot: int, premium: float | None) -> dict:
    budget = capital * risk_pct / 100.0
    per_lot = DELTA * fut_pts * lot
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
        return "TARGET 1:2"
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
    return u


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
        ex = pick_expiry(master.expiries(info), today)
        opts = [Opt(c.symbol, str(c.token), float(c.strike), c.expiry, c.option_type, int(c.lot_size)) for c in info.contracts if c.expiry == ex]
        return {"fut": {"symbol": f["symbol"], "token": str(f["token"]), "expiry": str(f["expiry"]), "lot_size": int(f.get("lot_size") or DEFAULT_LOT)},
                "index": INDEX_TOKEN, "index_exch": "NSE", "expiry": ex, "options": opts}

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
        ex = pick_expiry(sorted({dt.date.fromisoformat(r["expiry"]) for r in rows if r.get("expiry")}), today)
        opts = [Opt(r["symbol"], sm.token_of(r["id"]), float(r["strike"]), ex, r["opt"], int(r["lot_size"] or DEFAULT_LOT))
                for r in rows if ex is not None and r.get("expiry") == ex.isoformat()]
        if not opts:
            raise RuntimeError("no NIFTY options in Sahi's instrument list")
        return {"fut": {"symbol": f.trading_symbol, "token": f.token, "expiry": f.expiry, "lot_size": int(f.lot_size or DEFAULT_LOT)},
                "index": idx.token, "index_exch": idx.exch_seg, "expiry": ex, "options": opts}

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
        self._tasks: dict[str, asyncio.Task] = {}
        self._fails: dict[str, float] = {}
        self.stats = {"boundaries": 0, "last_us": None, "max_us": 0, "entries": 0}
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
        keys = self._book["keys"] if self._book else []
        if not keys:
            return None
        i = bisect.bisect_left(keys, spot)
        return min(keys[max(0, i - 1):i + 1], key=lambda k: abs(k - spot))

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
        rows, src = await self.src.lines_rows(fut, today)
        lines, a = await asyncio.to_thread(lambda: (levels(rows), atr(rows)))
        if str(fut["token"]) != self._fut_tok:      # a new contract: its own minutes
            self._mins, self._tick_day, self._need, self._eff = {}, None, None, None
            self._hist, self._hist_map, self._hist_day, self._hist_last, self._hist_for = [], {}, None, None, None
            self._ver += 1
        self.fut, self._fut_tok = fut, str(fut["token"])
        self.index_tok, self.index_exch = str(d["index"]), d.get("index_exch") or "NSE"
        self._book = {"day": today, "expiry": d["expiry"], "strikes": strikes, "keys": sorted(strikes)}
        self.lot_size = next((o.lot_size for o in d["options"]), int(fut.get("lot_size") or DEFAULT_LOT))
        self.hist15, self.lines, self.atr15, self.lines_from = rows, lines, a, src
        self._day = today
        log.info("channel break (%s): %s, %d strikes of %s, %d lines (ATR %.1f) from %s", self.source, fut["symbol"], len(strikes),
                 d["expiry"], len(lines), a, src)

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
        """This runner's open paper trades (also of a person who switched off): read on the future, filled at the option's live price."""
        changed = False
        fut = None
        for _uid, u in users:
            p = u.get("position")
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
            fill = self.live_ltp(p["token"], today)
            if fill is None:
                if p.get("exit_due") != why:
                    p["exit_due"] = why
                    note(u, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                    changed = True
                continue
            self._close(u, now, fill, why, fut)
            changed = True
        return changed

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
                s["state"] = f"missed: seen {late:.0f} s after the candle closed"
                note(sig, f"{what}; not traded: seen {late:.0f} s late", now)
                continue
            if any(u.get("position") and u["position"].get("src", ANGEL) == self.source for _, u in users):
                s["state"] = "not taken: a trade is open"
                note(sig, f"{what}; not taken (a trade is open)", now)
                continue
            want = [u for uid, u in users if u.get("enabled") and not u.get("position") and self._serves(uid)]
            if not want:
                s["state"] = f"{side} break (nobody switched on)"
                note(sig, f"{what}; nobody on {self.src.label} has Channel Break switched on", now)
                continue
            opt = self.option_now(side, today)
            if opt is None:
                s["state"] = f"{side} break: no live option price, not taken"
                note(sig, f"{what}; not taken: no live price of the ATM {side} on {self.src.label}", now)
                continue
            for u in want:
                self._open(u, now, s, br, opt)
            us = round((time.perf_counter() - t0) * 1e6)
            ms = round(max(late, 0.0) * 1000)
            s["state"], s["lag_ms"], s["decide_us"] = f"{side} entry", ms, us
            self.stats["entries"] += 1
            note(sig, f"{what}: BUY {opt['symbol']} @ {opt['ltp']:,.2f}; decided {us} µs after the tick that closed the candle "
                      f"({ms} ms after its close); stop {br['stop']:,.2f}, target {br['target']:,.2f} (future)", now)
        return changed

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
        """The strikes near the ATM (and this runner's open trades' options) stay subscribed, so their live price is in memory."""
        toks: set[str] = set()
        b = self._book
        spot = self._spot(today)
        if b is not None and b["day"] == today and spot is not None and b["keys"]:
            i = bisect.bisect_left(b["keys"], spot)
            for k in b["keys"][max(0, i - PIN_STRIKES):i + PIN_STRIKES]:
                toks.update(str(c.token) for c in b["strikes"][k].values())
        for u in self.book.state().get("users", {}).values():
            p = u.get("position")
            if p and p.get("src", ANGEL) == self.source:
                toks.add(str(p["token"]))
        if toks:
            self.src.pin(toks)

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
        df = await self.src.engine._candles("NFO", tok, "ONE_MINUTE", days, include_partial=True)
        rows = _rows1(df)
        self._opt_cache[tok] = (time.monotonic(), rows, {r[0]: r for r in rows}, rows[-1][0] if rows else None)

    def option_charts_json(self, now: dt.datetime) -> str:
        """The ATM CALL and PUT (an open trade's own option for its side), 3-minute premium candles, as JSON text: the live ticks' minutes, the
        candle API's minutes (asked in the background, at most every 10 minutes and only when the live ones do not cover the day); the API's
        minutes are the record before the newest one it gave, the live ones after it and wherever it has none. Kept between polls."""
        today = now.date()
        b, feed = self._book, self.feed
        if b is None or feed is None:
            return "{}"
        held = {}
        for u in self.book.state().get("users", {}).values():
            p = u.get("position")
            if p and p.get("src", ANGEL) == self.source:
                held[p["side"]] = p
        spot = self._spot(today)
        if spot is None:
            day = self._chart_day(today)
            n = self._fut_newest(day)
            m = self._minute(n) if n is not None else None
            spot = m[4] if m else (self.hist15[-1]["close"] if self.hist15 else None)
        open_m = dt.datetime.combine(today, SESSION_OPEN)
        out = []
        for side, ot in (("CALL", "CE"), ("PUT", "PE")):
            if side in held:
                tok, sym = str(held[side]["token"]), held[side]["symbol"]
            else:
                k = self._nearest(spot) if spot is not None else None
                c = b["strikes"].get(k, {}).get(ot) if k is not None else None
                if c is None:
                    continue
                tok, sym = str(c.token), c.symbol
            tmap, conv = chart_candles.tick_minutes(feed, tok)

            def live(k, tmap=tmap, conv=conv):
                v = tmap.get(conv(k)) if k.date() == today else None
                return (k, v[0], v[1], v[2], v[3]) if v is not None else None

            hit = self._opt_cache.get(tok)
            if live(open_m) is None and (hit is None or time.monotonic() - hit[0] > 600):
                self._opt_cache[tok] = hit = (time.monotonic(), *(hit[1:] if hit else ([], {}, None)))
                self._task("opt " + tok, lambda tok=tok: self._load_opt(tok, 1 if now.weekday() < 5 and now.time() >= SESSION_OPEN else 5))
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
            arr = ser.json((day, rkey), day, newest, look)
            ltp = self.ltp(tok)
            out.append(json.dumps(side) + ':{"symbol":' + json.dumps(sym, ensure_ascii=False) + ',"token":' + json.dumps(tok) + ',"ltp":' + (json.dumps(ltp) if ltp is not None and math.isfinite(ltp) else "null")
                       + ',"held":' + ("true" if side in held else "false") + ',"candles":' + arr + "}")
        while len(self._opt_cache) > 20:
            self._opt_cache.pop(next(iter(self._opt_cache)))
        while len(self._pg_opt) > 20:
            self._pg_opt.pop(next(iter(self._pg_opt)))
        if len(self._pg_onew) > 50:
            self._pg_onew.clear()
        return "{" + ",".join(out) + "}"

    def option_charts(self, now: dt.datetime) -> dict:
        return json.loads(self.option_charts_json(now))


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


def _trades_part(u: dict) -> tuple:
    """(key, JSON text of the newest 200 trades with their est. costs, booked, net, wins, count), written again only after a new trade."""
    trades = u.get("trades", [])
    sig = (len(trades), trades[0].get("id") if trades else None)
    hit = _TRADES.get(id(u))
    if hit is not None and hit[0] is u and hit[1] == sig:
        return hit[2]
    rows = [{**t, **est_costs(t["entry"], t["exit"], t["qty"])} for t in trades[:200]]
    gross = sum(t["pnl"] for t in trades)
    costs = sum(c["charges"] + c["slippage"] for c in (est_costs(t["entry"], t["exit"], t["qty"]) for t in trades))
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


def page_json(st: dict, u: dict, runner: Runner | None, now: dt.datetime, have_hist: str = "", have_trades: str = "", options: bool = True) -> str:
    """GET /api/channel-break as JSON text (owner, 23 Dec 2026: "charts turant open hojaye", "market open ho tab koi latency nhi aani chahiye").
    Every open browser asks every 3 s, on the event loop the trading decisions use, so nothing here is made twice: the candles are kept
    between polls, the 15-minute history / trade list / logs are JSON text written once per change, and the text is put together directly
    (no FastAPI walk of every value). A full day's poll: ~39 ms before, well under 1 ms now. `have_hist` / `have_trades`: the keys the
    browser already holds; an unchanged history or trade list is sent as null and the browser keeps its copy."""
    today = now.date()
    sig = st.get(runner.src.sig_key if runner is not None else "signal") or {}
    live = sig.get("day") == today.isoformat()
    fut = runner.ltp(runner._fut_tok) if runner is not None and runner._fut_tok else None
    p = u.get("position")
    pos = None
    if p:
        own = RUNNERS.get(p.get("src", ANGEL)) or runner
        opt = own.ltp(p["token"]) if own is not None else None
        pos = {**p, "ltp": opt, "fut": fut, "open_pnl": round((opt - p["entry"]) * p["qty"], 2) if opt else None}
    tkey, ttext, booked, net, wins, count = _trades_part(u)
    hkey, htext, c15, c3 = runner.page_charts(today) if runner is not None else ("", "[]", "[]", "[]")
    head = {"enabled": u.get("enabled", False), "capital": u["capital"], "risk_pct": u["risk_pct"], "lot_size": runner.lot_size if runner else DEFAULT_LOT,
            "source": runner.src.label if runner is not None else "Angel One", "lines_from": runner.lines_from if runner is not None else "",
            "speed": dict(runner.stats) if runner is not None else {},
            "future": {"symbol": runner.fut["symbol"], "ltp": fut, "token": runner._fut_tok} if runner is not None and runner.fut else None,
            "lines": runner.lines if runner is not None else [], "setups": sig.get("setups", []) if live else [],
            "live_channels": runner.live_channels() if runner is not None and live else [],
            "position": pos, "booked": booked, "net": net, "wins": wins, "count": count,
            "rules": {"run_greens": RUN_GREENS, "run_points": RUN_POINTS, "rr": RR, "last_break": LAST_BREAK.strftime("%H:%M"),
                      "exit_at": EXIT_AT.strftime("%H:%M"), "delta": DELTA},
            "keys": {"hist": hkey, "trades": tkey}}
    opt_text = "{}"
    if options and runner is not None:
        try:
            opt_text = runner.option_charts_json(now)
        except Exception:
            log.exception("channel break option charts")
    return "".join((json.dumps(head, **_JSON)[:-1],
                    ',"signal_log":', _log_text(sig.get("log") or [], 60), ',"log":', _log_text(u.get("log", []), 100),
                    ',"candles15_hist":', "null" if have_hist and have_hist == hkey else htext,
                    ',"candles15":', c15, ',"candles3":', c3,
                    ',"trades":', "null" if have_trades and have_trades == tkey else ttext,
                    ',"options":', opt_text, "}"))


def view(st: dict, u: dict, runner: Runner | None, now: dt.datetime) -> dict:
    """The page's data as one dict (the settings answer, tests): page_json's content with the 15-minute history and the day's candles in one
    list, without the option charts."""
    d = json.loads(page_json(st, u, runner, now, options=False))
    d["candles15"] = (d.pop("candles15_hist") or []) + d["candles15"]
    d.pop("options", None)
    return d
