"""Channel Break (owner, 22 Dec 2026): NIFTY FUTURES, 15-minute setups, 3-minute trend-channel break, ATM CALL or PUT. PAPER only.
It replaces One Red, One Red Stocks and the One Red Auto Stocks (owner: "one red hata ke isko dalo", "one red sab hatado", "sari chize").

Rules (as researched with the owner on the futures chart, 22 Dec 2026)
  1. Chart: the current-month NIFTY future. 15-minute candles for the setups and the support / resistance lines; 3-minute candles for the
     channel. Candles are built from the future's live ticks; today's earlier minutes are read once from Angel One after a restart.
  2. Support / resistance (15 minute, once a day from the stored 15-minute history, the research recipe): swing turns (3 candles each side)
     weighed by recency (half-life 75 candles = 3 days) and by how far price moved away (0.3-3 ATR); a price-density peak with 2+ turns within
     0.5 ATR is a line; snapped to a round 50 within 0.25 ATR; lines at least 1.2 ATR apart; weak ones (under 25 % of the strongest) dropped.
     Owner: "15 minute chart par bus support mark karna hai".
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
PAPER ONLY: fills are the option's live tick price; nothing here sends an order to any broker.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import math
import time
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

STATE_PATH = Path("data/channel_break/state.json")
CONTRACTS = Path("data/nifty_fut/contracts.json")      # written by app/nifty_fut_candles.py
SYMBOL = "NIFTY"
INDEX_TOKEN = "99926000"
DEFAULT_LOT = 65
DEFAULT_CAPITAL = 10_000_000
DEFAULT_RISK_PCT = 1.0
DELTA = 0.5                    # an ATM option moves about half of the future: the loss at the stop is estimated with it
RUN_GREENS, RUN_POINTS = 3, 60.0
REJ_MOVE = 40.0
RR = 2.0
SESSION_OPEN, LAST_BREAK, EXIT_AT, SESSION_CLOSE = dt.time(9, 15), dt.time(14, 30), dt.time(15, 15), dt.time(15, 30)
POLL_SECONDS = 1.0


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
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


def first_break(m3: list[dict], setup: dict, a: float) -> dict | None:
    """The first 3-minute close outside the setup's channel (rule 4), or None. m3 = today's completed 3-minute candles of the future.
    -> {t (the breaking candle's start), side CALL / PUT, entry (its close), stop, target, upper, lower, start (the turn's time)}."""
    mirror = setup["mirror"]
    rows = _flip(m3) if mirror else m3
    red_end = setup["t"] + dt.timedelta(minutes=15)
    pre = [r for r in rows if setup["run_t"] <= r["t"] < red_end]
    post = [r for r in rows if r["t"] >= red_end]
    if not pre or not post:
        return None
    top = max(range(len(pre)), key=lambda i: (pre[i]["high"], -i))
    seg = pre[top:] + post
    start = len(seg) - len(post)
    for m in range(max(start, 6), len(seg)):
        if seg[m]["t"].time() > LAST_BREAK:
            return None
        ch = channel(seg, m, a)
        if not ch:
            continue
        y0, k, off = ch
        up = y0 + k * m
        lo = up + off
        c = seg[m]["close"]
        if c > up:
            side, entry, stop = "CALL", c, lo - 1
        elif c < lo:
            side, entry, stop = "PUT", c, up + 1
        else:
            continue
        if mirror:                                   # back the right way up: the flipped CALL is a PUT
            side, entry, stop = ("PUT" if side == "CALL" else "CALL"), -entry, -stop
            upper, lower = -lo, -up
        else:
            upper, lower = up, lo
        r = abs(entry - stop)
        tgt = entry + RR * r if side == "CALL" else entry - RR * r
        return {"t": seg[m]["t"], "side": side, "entry": round(entry, 2), "stop": round(stop, 2), "target": round(tgt, 2),
                "upper": round(upper, 2), "lower": round(lower, 2), "start": seg[0]["t"], "slope": round(-k if mirror else k, 3)}
    return None


def live_channel(m3: list[dict], setup: dict, a: float) -> dict | None:
    """The channel as it stands now (drawn live on the chart before any break): {start, t, upper, lower, slope} at the newest candle."""
    mirror = setup["mirror"]
    rows = _flip(m3) if mirror else m3
    red_end = setup["t"] + dt.timedelta(minutes=15)
    pre = [r for r in rows if setup["run_t"] <= r["t"] < red_end]
    post = [r for r in rows if r["t"] >= red_end]
    if not pre:
        return None
    top = max(range(len(pre)), key=lambda i: (pre[i]["high"], -i))
    seg = pre[top:] + post
    for m in range(len(seg), 5, -1):
        ch = channel(seg, m, a)
        if ch:
            y0, k, off = ch
            up, lo = y0 + k * (m - 1), y0 + k * (m - 1) + off
            if mirror:
                up, lo, k = -lo, -up, -k
            return {"start": seg[0]["t"], "t": seg[m - 1]["t"], "upper": round(up, 2), "lower": round(lo, 2), "slope": round(k, 3)}
    return None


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
    """The current-month NIFTY future from contracts.json: {symbol, token, expiry, lot_size}."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = [{"symbol": k, **v} for k, v in (d.get("contracts") or {}).items() if str(v.get("expiry", "")) >= today.isoformat()]
    return min(rows, key=lambda r: r["expiry"]) if rows else None


# ------------------------------------------------------------------------------------------------------------------ state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"users": {}, "signal": {}}


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(STATE_PATH)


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


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    def __init__(self, engine):
        self.engine = engine                 # the Angel One PaperEngine: its TickFeed gives the future's and the options' ticks
        self.lock = asyncio.Lock()
        self.fut: dict | None = None
        self.lot_size = DEFAULT_LOT
        self.lines: list[dict] = []
        self.atr15 = 0.0
        self._lines_day = None
        self._hist: list[tuple] = []         # today's earlier 1-minute bars of the future from Angel One (after a restart)
        self._hist_day = None
        self._hist_at = -1e9
        self._chain_at = -1e9
        self.chain: dict | None = None

    @property
    def feed(self):
        return self.engine.feed

    def ltp(self, token: str) -> float | None:
        t = self.feed.latest.get(str(token))
        return float(t.ltp) if t is not None and t.ltp else None

    def minutes(self, today: dt.date) -> list[tuple]:
        """The future's 1-minute bars of today: Angel One's history, with the live tick-built minutes over it."""
        if self.fut is None:
            return []
        live = {(m[0].replace(tzinfo=None) if getattr(m[0], "tzinfo", None) else m[0]): m for m in self.feed.builder.minutes(self.fut["token"])}
        merged = {m[0]: m for m in (self._hist if self._hist_day == today else [])}
        merged.update(live)
        return [merged[k] for k in sorted(merged)]

    def _bg_history(self, now: dt.datetime) -> None:
        """Today's earlier minutes are read in the background: the 1-second loop (exits, entries) never waits for Angel One."""
        t = getattr(self, "_hist_task", None)
        if t is None or t.done():
            self._hist_task = asyncio.create_task(self._fill_history(now))

    async def _fill_history(self, now: dt.datetime) -> None:
        if self.fut is None or (self._hist_day == now.date() and self._hist) or time.monotonic() - self._hist_at < 120:
            return
        self._hist_at = time.monotonic()
        try:
            df = await self.engine._candles("NFO", str(self.fut["token"]), "ONE_MINUTE", 1, include_partial=True)
        except Exception as exc:
            log.info("channel break: today's future minutes not read yet (%s)", str(exc)[:80])
            return
        self._hist = [(t.to_pydatetime().replace(tzinfo=None), float(r.open), float(r.high), float(r.low), float(r.close)) for t, r in df.iterrows()]
        self._hist_day = now.date()

    def _day_lines(self, today: dt.date) -> None:
        """Support / resistance of the day from the stored 15-minute future candles before today (once a day)."""
        if self._lines_day == today or self.fut is None:
            return
        from app.live import candle_store
        df = candle_store.get(str(self.fut["token"]), "FIFTEEN_MINUTE", dt.datetime.combine(today - dt.timedelta(days=60), SESSION_OPEN))
        rows = [{"t": t.to_pydatetime(), "open": r.open, "high": r.high, "low": r.low, "close": r.close} for t, r in df.iterrows()
                if t.date() < today and t.time() < SESSION_CLOSE]
        self.hist15 = rows
        self.lines = levels(rows)
        self.atr15 = atr(rows)
        self._lines_day = today

    async def option(self, today: dt.date, side: str, fut_price: float) -> dict | None:
        """The live ATM call / put (strike nearest the future) of the nearest weekly expiry: {symbol, token, strike, expiry, ltp, lot}."""
        from app.options import api as options_api, master
        info = await asyncio.to_thread(master.load_underlying, SYMBOL)
        ex = pick_expiry(master.expiries(info), today)
        if ex is None:
            return None
        r = await options_api.live_chain(symbol=SYMBOL, expiry=ex.isoformat())
        if r.get("expiry") != ex.isoformat() or not r.get("rows"):
            return None
        lot = int(r.get("lot_size") or DEFAULT_LOT)
        self.lot_size = lot
        spot = self.ltp(INDEX_TOKEN) or fut_price
        row = min(r["rows"], key=lambda x: abs(x["strike"] - spot))
        o = row.get("CE" if side == "CALL" else "PE") or {}
        if not o.get("token") or not o.get("ltp") or o.get("src") != "live":
            return None
        sym = next((c.symbol for c in info.contracts if str(c.token) == str(o["token"])), str(o["token"]))
        return {"symbol": sym, "token": str(o["token"]), "strike": row["strike"], "expiry": ex.isoformat(), "ltp": float(o["ltp"]), "lot": lot}

    async def _keep_chain(self, today: dt.date) -> None:
        try:
            from app.options import api as options_api, master
            info = await asyncio.to_thread(master.load_underlying, SYMBOL)
            ex = pick_expiry(master.expiries(info), today)
            if ex is not None:
                await options_api.live_chain(symbol=SYMBOL, expiry=ex.isoformat())
        except Exception as exc:
            log.debug("channel break: chain refresh failed: %s", exc)

    async def option_charts(self, now: dt.datetime) -> dict:
        """The ATM CALL and PUT (strike nearest NIFTY; the open trade's own option for its side), 3-minute premium candles from Angel One
        (asked at most once a minute per option) with the live ticks on the newest one: {CALL: {symbol, ltp, candles}, PUT: {...}}."""
        from app.options import master
        today = now.date()
        cache = getattr(self, "_opt_cache", {})
        self._opt_cache = cache
        try:
            info = await asyncio.to_thread(master.load_underlying, SYMBOL)
        except Exception:
            return {}
        exs = sorted({c.expiry for c in info.contracts if c.expiry >= today})
        if not exs:
            return {}
        ex = exs[0] if exs[0] > today or now.time() < SESSION_CLOSE else (exs[1] if len(exs) > 1 else exs[0])
        spot = self.ltp(INDEX_TOKEN)
        if spot is None:
            m = self.minutes(today)
            spot = m[-1][4] if m else (self.hist15[-1]["close"] if getattr(self, "hist15", None) else None)
        if spot is None:
            return {}
        out = {}
        held = {}
        for u in load_state().get("users", {}).values():
            p = u.get("position")
            if p:
                held[p["side"]] = p
        for side, ot in (("CALL", "CE"), ("PUT", "PE")):
            if side in held:
                tok, sym = held[side]["token"], held[side]["symbol"]
            else:
                cs = [c for c in info.contracts if c.expiry == ex and c.option_type == ot]
                if not cs:
                    continue
                c = min(cs, key=lambda c: abs(c.strike - spot))
                tok, sym = str(c.token), c.symbol
            hit = cache.get(tok)
            if hit is None or time.monotonic() - hit[0] > 120:
                cache[tok] = hit = (time.monotonic(), hit[1] if hit else [])     # answered at once from the cache; the refresh runs on its own
                asyncio.create_task(self._load_opt(tok))
            day = max((r[0].date() for r in hit[1]), default=today)
            bs = bars(hit[1], day, now if day == today else dt.datetime.combine(day, SESSION_CLOSE), 3, partial=True)
            ltp = self.ltp(tok)
            if bs and ltp:
                bs[-1]["close"], bs[-1]["high"], bs[-1]["low"] = ltp, max(bs[-1]["high"], ltp), min(bs[-1]["low"], ltp)
            out[side] = {"symbol": sym, "ltp": ltp, "held": side in held,
                         "candles": [{"time": _ts(b["t"]), "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"]} for b in bs]}
        if len(cache) > 20:
            cache.pop(next(iter(cache)))
        return out

    async def _load_opt(self, tok: str) -> None:
        try:
            df = await self.engine._candles("NFO", tok, "THREE_MINUTE", 1, include_partial=True)
            rows = [(t.to_pydatetime().replace(tzinfo=None), float(r.open), float(r.high), float(r.low), float(r.close)) for t, r in df.iterrows()]
            self._opt_cache[tok] = (time.monotonic(), rows)
        except Exception as exc:
            log.debug("channel break: option candles %s: %s", tok, exc)

    def pin(self, token: str) -> None:
        from app.options import api as options_api
        options_api._PINS[str(token)] = time.time()
        options_api._OPTION_TOKENS.add(str(token))
        options_api._TOKEN_EXCH[str(token)] = "NFO"
        self.feed.subscribe_many("NFO", [str(token)])

    async def step(self, st: dict, now: dt.datetime) -> bool:
        today = now.date()
        sig = st.setdefault("signal", {})
        changed = False
        if sig.get("day") != today.isoformat():
            sig.update({"day": today.isoformat(), "setups": [], "last15": None, "log": sig.get("log", [])[:50]})
            changed = True
        fut = self.ltp(self.fut["token"]) if self.fut else None
        users = [user_state(st, uid) for uid in list(st.get("users", {}))]
        # ---- exits, read on the future (every open paper trade, also when its owner switched off)
        for u in users:
            p = u.get("position")
            if not p:
                continue
            self.pin(p["token"])
            why = p.get("exit_due") or (exit_reason(p, fut, now) if fut is not None else None)
            if why is None and p["entered"][:10] != today.isoformat():
                why = "NEXT DAY"
            if why:
                fill = self.ltp(p["token"])
                if fill is None:
                    if p.get("exit_due") != why:
                        p["exit_due"] = why
                        note(u, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                else:
                    self._close(u, now, fill, why, fut)
                changed = True
        # ---- new 15-minute setups
        m1 = self.minutes(today)
        b15 = bars(m1, today, now, 15)
        if b15 and _key(b15[-1]["t"]) != sig.get("last15"):
            rows = getattr(self, "hist15", []) + b15
            have = {s["t"] for s in sig.get("setups", [])}
            for s in setups(rows, self.lines, self.atr15 or atr(rows), today):
                k = _key(s["t"])
                if k in have or (sig.get("last15") and k <= sig["last15"]):
                    continue
                sig.setdefault("setups", []).append({**s, "t": k, "run_t": _key(s["run_t"]), "state": "watching"})
                self._sig_note(sig, f"setup {s['kind']} on the {k[11:]} 15-minute candle (high {s['high']:,.2f}, low {s['low']:,.2f}): "
                                    f"watching the 3-minute channel", now)
            sig["last15"] = _key(b15[-1]["t"])
            changed = True
        # ---- 3-minute channel breaks
        m3 = bars(m1, today, now, 3)
        if m3 and _key(m3[-1]["t"]) != sig.get("last3"):
            sig["last3"] = _key(m3[-1]["t"])
            changed = True
            a = self.atr15 or atr(b15)
            for s in sig.get("setups", []):
                if s["state"] != "watching":
                    continue
                sx = {**s, "t": dt.datetime.strptime(s["t"], "%Y-%m-%d %H:%M"), "run_t": dt.datetime.strptime(s["run_t"], "%Y-%m-%d %H:%M")}
                br = first_break(m3, sx, a)
                if br is None:
                    if now.time() > LAST_BREAK:
                        s["state"] = "no break by 14:30"
                    continue
                s["break"] = {**br, "t": _key(br["t"]), "start": _key(br["start"])}
                if br["t"] != m3[-1]["t"]:
                    s["state"] = "missed (broke while the app was down)"
                    continue
                busy = any(u.get("position") for u in users)
                if busy:
                    s["state"] = "not taken: a trade is open"
                    self._sig_note(sig, f"{s['kind']} {s['t'][11:]}: 3-minute close {br['entry']:,.2f} {'above' if br['side'] == 'CALL' else 'below'} "
                                        f"the channel, not taken (a trade is open)", now)
                    continue
                s["state"] = f"{br['side']} entry"
                self._sig_note(sig, f"{s['kind']} {s['t'][11:]}: 3-minute close {br['entry']:,.2f} {'above' if br['side'] == 'CALL' else 'below'} the channel "
                                    f"-> {br['side']}; stop {br['stop']:,.2f}, target {br['target']:,.2f} (future)", now)
                want = [u for u in users if u.get("enabled") and not u.get("position")]
                if want:
                    opt = await self.option(today, br["side"], fut or br["entry"])
                    if opt is None:
                        self._sig_note(sig, f"no live {br['side']} price yet: entry skipped", now)
                    else:
                        for u in want:
                            self._open(u, now, fut or br["entry"], s, br, opt)
        return changed

    def _sig_note(self, sig: dict, msg: str, now: dt.datetime) -> None:
        note(sig, msg, now)

    def _open(self, u: dict, now: dt.datetime, fut: float, s: dict, br: dict, opt: dict) -> None:
        pts = abs(br["entry"] - br["stop"])
        z = sizing(u["capital"], u["risk_pct"], pts, opt["lot"], opt["ltp"])
        if z["lots"] < 1:
            note(u, f"entry skipped: a stop {pts:,.2f} future points away needs more than {u['risk_pct']:g}% for 1 lot", now)
            return
        self.pin(opt["token"])
        u["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "kind": s["kind"], "setup": s["t"],
                         "side": br["side"], "fut_entry": round(fut, 2), "stop": br["stop"], "target": br["target"],
                         "symbol": opt["symbol"], "token": opt["token"], "strike": opt["strike"], "expiry": opt["expiry"], "entry": opt["ltp"],
                         "lots": z["lots"], "lot_size": opt["lot"], "qty": z["qty"], "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"]}
        note(u, f"BUY {opt['symbol']} {z['lots']} lots ({z['qty']}) @ {opt['ltp']:,.2f} ({br['side']}, {s['kind']} {s['t'][11:]}); "
                f"future {fut:,.2f}, stop {br['stop']:,.2f}, target {br['target']:,.2f}, Rs {z['risk_rs']:,.0f} at risk", now)

    def _close(self, u: dict, now: dt.datetime, fill: float, why: str, fut: float | None) -> None:
        p = u["position"]
        pts = round(fill - p["entry"], 2)
        tr = {**{k: p.get(k) for k in ("id", "entered", "kind", "setup", "side", "symbol", "strike", "expiry", "entry", "fut_entry", "stop", "target",
                                       "lots", "qty", "risk_rs", "premium_rs")},
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "exit": round(fill, 2), "fut_exit": fut, "why": why, "pts": pts, "pnl": round(pts * p["qty"], 2)}
        u["trades"].insert(0, tr)
        del u["trades"][500:]
        u["position"] = None
        note(u, f"EXIT {why}: SELL {p['symbol']} @ {fill:,.2f} ({pts:+,.2f}), Rs {tr['pnl']:+,.0f}" + (f"; future {fut:,.2f}" if fut else ""), now)

    async def tick(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        today = now.date()
        if self.fut is None or self.fut["expiry"] < today.isoformat():
            self.fut = future_contract(today)
            if self.fut is None:
                return
        if not market_open(now, NSE):
            # after the close the page still shows the chart: the lines and the stored 15-minute candles, today's minutes from Angel One
            await asyncio.to_thread(self._day_lines, today)
            self._bg_history(now)
            return
        self.feed.subscribe("NFO", str(self.fut["token"]))
        self.feed.subscribe("NSE", INDEX_TOKEN)
        self._bg_history(now)
        if time.monotonic() - self._chain_at > 30:              # the ATM call / put kept subscribed all day: a break finds a live price at once
            self._chain_at = time.monotonic()
            t = getattr(self, "_chain_task", None)
            if t is None or t.done():
                self._chain_task = asyncio.create_task(self._keep_chain(today))
        await asyncio.to_thread(self._day_lines, today)
        st = load_state()
        if await self.step(st, now):
            save_state(st)

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        await asyncio.sleep(20)
        while True:
            try:
                async with self.lock:
                    await self.tick(now_ist())
            except Exception:
                log.exception("channel break step failed")
            await asyncio.sleep(POLL_SECONDS)


# ------------------------------------------------------------------------------------------------------------------ view
def _ts(t: dt.datetime) -> int:
    import calendar
    return calendar.timegm(t.timetuple())        # IST wall clock encoded as UTC seconds (as every chart here)


def view(st: dict, u: dict, runner: Runner | None, now: dt.datetime) -> dict:
    today = now.date()
    sig = st.get("signal") or {}
    live = sig.get("day") == today.isoformat()
    fut = runner.ltp(runner.fut["token"]) if runner is not None and runner.fut else None
    p = u.get("position")
    pos = None
    if p:
        opt = runner.ltp(p["token"]) if runner is not None else None
        pos = {**p, "ltp": opt, "fut": fut, "open_pnl": round((opt - p["entry"]) * p["qty"], 2) if opt else None}
    trades = u.get("trades", [])
    rows = [{**t, **est_costs(t["entry"], t["exit"], t["qty"])} for t in trades[:200]]
    gross = sum(t["pnl"] for t in trades)
    costs = sum(r["charges"] + r["slippage"] for r in rows)
    m1 = runner.minutes(today) if runner is not None else []
    c15 = [{"time": _ts(b["t"]), "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"]}
           for b in ((getattr(runner, "hist15", [])[-250:] if runner is not None else []) + bars(m1, today, now, 15, partial=True))]
    c3 = [{"time": _ts(b["t"]), "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"]} for b in bars(m1, today, now, 3, partial=True)]
    a = (runner.atr15 if runner is not None else 0) or 20.0
    m3b = bars(m1, today, now, 3)
    live_ch = []
    for s_ in (sig.get("setups", []) if live else []):
        if s_.get("state") != "watching":
            continue
        sx = {**s_, "t": dt.datetime.strptime(s_["t"], "%Y-%m-%d %H:%M"), "run_t": dt.datetime.strptime(s_["run_t"], "%Y-%m-%d %H:%M")}
        ch = live_channel(m3b, sx, a)
        if ch:
            live_ch.append({**ch, "start": _key(ch["start"]), "t": _key(ch["t"]), "kind": s_["kind"]})
    return {"live_channels": live_ch, "enabled": u.get("enabled", False), "capital": u["capital"], "risk_pct": u["risk_pct"], "lot_size": runner.lot_size if runner else DEFAULT_LOT,
            "future": {"symbol": runner.fut["symbol"], "ltp": fut} if runner is not None and runner.fut else None,
            "lines": runner.lines if runner is not None else [], "setups": sig.get("setups", []) if live else [],
            "position": pos, "trades": rows, "booked": round(gross, 2), "net": round(gross - costs, 2),
            "wins": sum(1 for t in trades if t["pnl"] > 0), "count": len(trades),
            "signal_log": (sig.get("log") or [])[:60], "log": u.get("log", [])[:100], "candles15": c15, "candles3": c3,
            "rules": {"run_greens": RUN_GREENS, "run_points": RUN_POINTS, "rr": RR, "last_break": LAST_BREAK.strftime("%H:%M"),
                      "exit_at": EXIT_AT.strftime("%H:%M"), "delta": DELTA}}
