"""One Red (owner, 17-18 Dec 2026): a NIFTY 3-minute system that BUYS the NIFTY ATM call. PAPER only.

Rules (as the owner gave them)
  * 3-minute candles of the NIFTY index from 09:15. One or more GREEN candles (close > open) in a row (two until 18 Dec 2026), then ONE RED candle (close < open):
    that red candle is the setup. A doji (close == open) neither adds to the green run nor breaks it.
  * Entry: the moment NIFTY trades above the red candle's HIGH -> BUY the ATM call (the strike nearest NIFTY then) of the nearest weekly
    expiry (on the expiry day itself: the next one). If the next candle does not break the high, a later one still may. The setup is
    cancelled only when a SECOND red candle closes before the entry; a break of the red low does not cancel it.
  * Exit, read on NIFTY: stop = the red candle's LOW. Trailing by R (R = NIFTY entry - stop; owner, 18 Dec 2026: "1:1 ka target hai shuru me,
    jaise hi 1:1 par aaye toh stop loss waha aajaye or fir 2 chal jaye or fir 3", "trail hoga"): when NIFTY reaches 1:1 the stop moves to
    the 1:1 level, at 1:2 to 1:2, at 1:3 to 1:3 and so on; no fixed target. Out at the stop or at 15:15. The call is sold at its live price.
    Changed the same day: the first level is 1:1.5, then 1:2, 1:3, 1:4 ... (see level_mult()).
  * Size (owner: "1 crore capital hai ... 1 percent risk par kitne lots", "sab nahi use karna"): only risk% of the capital is put at risk
    (1% of Rs 1 crore = Rs 1 lakh). An ATM call moves about half as much as NIFTY, so the loss at the stop per lot is about
    DELTA x (entry - stop) x lot size; lots = floor(risk / that), and never more than the capital can pay for in premium.
    The page shows the lots, the premium it uses and the rupee risk the moment a setup forms; at the entry they are worked out again.
  * Defaults added (owner did not object): no new entry after 15:00, an open trade is closed at 15:15, one trade at a time.

CHANGED 18 Dec 2026 (owner: "hame order option me lena hai", "entry wagera hame primium ke chart par lena hai"): from then on the
setup, the entry, the stop and the R ladder are read on the ATM CALL's own 3-minute premium chart, not on NIFTY. The call watched is the
ATM call; it changes to the new ATM only when no setup is waiting. Entry = the call trading above its red candle's high; stop = its red
low; levels 1:1.5, 1:2, 1:3 ... in premium; lots = risk / (stop points x lot) (no delta: the points are the call's own). Trades opened
before the change (basis missing) finish on the NIFTY rules.

ADDED 19 Dec 2026 (owner: "3 minute ka toh chal raha hai abb 5 minute 15 minute bhi add kardo tool me sab ek sath chalenge taki end of the
month pata chalga ... bina kisi filter ke"): the same rules also run, side by side and independently, on the ATM call's 5-minute and
15-minute premium candles (TIMEFRAMES). Each timeframe has its own setup, watched call and paper trades (3-minute: st["signal"] and the
person's own position / trades, as before; 5 and 15: st["signals"]["5" / "15"] and the person's books["5" / "15"]). The person's switch,
capital and risk % apply to all three. No filter on any of them. The page compares them from the day they started, with the estimated
charges (est_costs) taken off, since the paper P&L itself is before charges.

ADDED 19 Dec 2026 (owner: "jo no follow de wahi one red le"): NO FOLLOW-THROUGH, on every timeframe. A setup is taken only if the
candle right after the red one does the work: it opens above the red low, never trades more than NFT_POINTS below the red low, and
crosses the red high before it closes. Otherwise the setup is dropped (a later candle no longer counts). The 2026 backtest of this rule
on the real call premium: 3 min -180 L -> -111 L, 5 min -108 L -> -70 L, 15 min -3 L -> -13 L (Rs 1 crore, 1% risk, after costs).

BACK 24 Dec 2026 (owner: "jo one red wala system hai usko bhi karo deploy side bar me one red karke jo hamare purane rules the wah"):
removed on 22 Dec when Channel Break came, now back in the menu as it was then, next to Channel Break, with the rules above unchanged
and its old book (data/one_red/state.json) kept. Lighter on the trading loop it shares with Channel Break: the ATM call comes from the
contract list and the live NIFTY tick, with only the calls within NEAR_POINTS of it subscribed (before, the whole option chain, up to
700 tokens, was built and subscribed every 30 seconds); the state file is parsed only when it changed; chart history is read
without iterrows.

ADDED 24 Dec 2026, the 10★ "Fresh trend" book (owner: "karo", for the rules a peer sent): a fourth paper book next to the 3 / 5 / 15-minute
ones (key FRESH = 10: st["signals"]["10"] and the person's books["10"]; the same switch, capital and risk %), read on NIFTY's own 3-minute
candles, not on the call's premium:
  * Setup: 3+ green candles in a row (a doji neither counts nor breaks the run), then the first red. It is 10★ only if, at the red's close,
    ADX(14) < 20 and the rally's greens averaged 1.5x the volume of the 20 candles before them (the current-month future's volume: the
    index has none).
  * Entry: a 3-minute candle CLOSES above the red high (a touch is not enough) -> BUY the ATM call (the strike nearest NIFTY, the nearest
    weekly expiry; on the expiry day itself the next one, as above) at that moment. A red candle closing first cancels the setup.
  * Stop: NIFTY trades below the red low -> the call is sold. Out: a 3-minute close below the 10 EMA -> sold at the next candle's open (the
    moment that close is in). No fixed target. No setup or entry after 15:00, out at 15:15, fresh each day.
  * Size: risk% of the capital / (DELTA x (NIFTY entry - red low) x lot), never more than the capital pays for in premium.
  ADX and EMA run over the candle API's last FRESH_DAYS days and today's live candles (carried across days, as TradingView does). The
  volumes come from the candle API (the live feed has none), asked while a 3+ green run is on and at the red's close: a candidate whose
  volume is not in by the next candle's close is dropped. After an app restart the run counts again from the candles in hand and a waiting
  setup is dropped (no missed candle is traded). The peer tested it on daily stocks only (2021-26: 719 trades, +0.33R), not on NIFTY
  3-minute option premium: paper only.

The signal is the market's (one for everybody); each person has their own switch, capital, risk % and paper trades.
PAPER ONLY: fills are the call's live tick price; nothing here sends an order to any broker.
Candles are built from the live tick feed: after an app restart the green run counts again from the restart (no candle is guessed).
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
from pathlib import Path

log = logging.getLogger(__name__)

STATE_PATH = Path("data/one_red/state.json")
SYMBOL = "NIFTY"
TOKEN = "99926000"
DEFAULT_LOT = 65
DEFAULT_CAPITAL = 10_000_000
DEFAULT_RISK_PCT = 1.0
DELTA = 0.5                            # an ATM call moves about half of NIFTY's move: the loss at the stop is estimated with it
MIN_GREENS = 1                         # owner, 18 Dec 2026: "ek green ke bad bhi one red bane toh usme bhi entry lena hai" (was 2)
FIRST_LEVEL = 1.5                      # owner, 18 Dec 2026: "first 1.5 par hoga fir 2 par fir 3 fir age badhta jayega" (was 1:1)
RR = FIRST_LEVEL                       # the first level (shown on a setup); then the stop trails (see trail())
SESSION_OPEN, LAST_ENTRY, EXIT_AT, SESSION_CLOSE = dt.time(9, 15), dt.time(15, 0), dt.time(15, 15), dt.time(15, 30)
SWITCH_POINTS = 40                     # the watched call moves to the new ATM only once NIFTY is this far from its strike (strikes are 50 apart)
POLL_SECONDS = 1.0                    # the break of the red high is looked for every second
NO_FOLLOW = True                       # owner, 19 Dec 2026: only One Reds with no follow-through (see the module note)
NFT_POINTS = 1.0                       # the next candle may dip at most this many premium points below the red low
TIMEFRAMES = (3, 5, 15)                # candle sizes run side by side (owner, 19 Dec 2026); 3 is the original one
RUNNING = ()                           # owner, 24 Dec 2026: "one red me bus 10 star rehnedo baki 3 5 15 hata dena": only 10★ runs; the 3 / 5 / 15 books' records stay in the file
INTERVALS = {1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE", 15: "FIFTEEN_MINUTE"}   # chart candles asked from Sahi / Angel One
NEAR_POINTS = 500                      # the calls this close to the ATM stay subscribed all day: a new ATM's premium candles are already built
FRESH = 10                             # the 10★ "Fresh trend" book (owner, 24 Dec 2026): its key next to the 3 / 5 / 15-minute books
FRESH_TF = 3                           # 10★ reads NIFTY's own 3-minute candles (not the call's premium)
FRESH_GREENS = 3                       # 3+ green candles in a row (a doji neither counts nor breaks the run), then the first red
ADX_N, ADX_MAX = 14, 20.0              # ADX(14) below 20 at the red close: the trend is only starting
VOL_MULT, VOL_BASE = 1.5, 20           # the rally's green candles average 1.5x the volume of the 20 candles before them (the future's volume)
EMA_N = 10                             # out: a 3-minute close below the 10 EMA -> sold at the next candle's open
FRESH_DAYS = 5                         # calendar days of 3-minute candles asked once a day: the ADX / EMA warm-up and the volume baseline
FRESH_RETRY = 15.0                     # seconds between two candle requests while one is still needed (Angel One often refuses in market hours)
FRESH_KEEP = 300                       # the newest candles ADX / EMA are worked out on: the older ones weigh under 1e-8 in Wilder's smoothing


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
def three_min_bars(minutes: list[tuple], day: dt.date, now: dt.datetime) -> list[dict]:
    return tf_bars(minutes, day, now, 3)


def _day_groups(minutes: list[tuple], day: dt.date, tf: int) -> dict[int, list]:
    """{k: [open, high, low, close]} of the tf-minute candle k of `day` (09:15 + k x tf) from 1-minute bars (t, o, h, l, c), time-sorted as
    MinuteBuilder.minutes gives them (it keeps several days: the days before are skipped by a binary search, not read). Whole-minute
    arithmetic, no datetime per minute: the trading loop calls this every second (24 Dec 2026)."""
    i = bisect.bisect_left(minutes, dt.datetime.combine(day, SESSION_OPEN), key=lambda m: _naive(m[0]))
    base, close = 9 * 60 + 15, SESSION_CLOSE.hour * 60 + SESSION_CLOSE.minute
    out: dict[int, list] = {}
    for j in range(i, len(minutes)):
        m = minutes[j]
        t = m[0]
        d = t.date() if t.tzinfo is None else t.replace(tzinfo=None).date()
        if d != day:
            if d > day:
                break
            continue
        mm = t.hour * 60 + t.minute
        if mm < base or mm >= close:
            continue
        b = out.get((mm - base) // tf)
        if b is None:
            out[(mm - base) // tf] = [m[1], m[2], m[3], m[4]]
        else:
            if m[2] > b[1]:
                b[1] = m[2]
            if m[3] < b[2]:
                b[2] = m[3]
            b[3] = m[4]
    return out


def tf_bars(minutes: list[tuple], day: dt.date, now: dt.datetime, tf: int) -> list[dict]:
    """Completed tf-minute candles of `day` (09:15, 09:15 + tf, ...) from 1-minute bars (t, o, h, l, c), time-sorted. A candle counts only once
    its tf minutes are over (its end <= now)."""
    start = dt.datetime.combine(day, SESSION_OPEN)
    secs = (_naive(now) - start).total_seconds()
    out = _day_groups(minutes, day, tf)
    return [{"t": start + dt.timedelta(minutes=tf * k), "open": b[0], "high": b[1], "low": b[2], "close": b[3]}
            for k, b in sorted(out.items()) if (k + 1) * tf * 60 <= secs]


def sizing(capital: float, risk_pct: float, entry: float, stop: float, lot: int, premium: float | None, delta: float = DELTA) -> dict:
    """Lots for one trade: risk% of the capital / (delta x stop distance x lot), never more than the capital pays for in premium.
    delta = 1 when the stop is in the call's own premium (the option basis)."""
    pts = round(entry - stop, 2)
    budget = capital * risk_pct / 100.0
    per_lot = delta * pts * lot
    by_risk = math.floor(budget / per_lot) if per_lot > 0 else 0
    by_cash = math.floor(capital / (premium * lot)) if premium and lot else by_risk
    lots = max(0, min(by_risk, by_cash))
    return {"risk_pts": pts, "lots": lots, "qty": lots * lot, "risk_rs": round(lots * per_lot, 2), "budget": round(budget, 2),
            "premium": premium, "premium_rs": round(lots * lot * premium, 2) if premium else None,
            "target": round(entry + RR * pts, 2), "cash_capped": lots < by_risk}


def on_bar(sig: dict, bar: dict, flat: bool, tf: int = 3) -> str | None:
    """One completed tf-minute candle through the setup machine. sig: {greens, setup}. `flat` = nobody holds a One Red trade.
    Returns 'setup', 'cancel' or None."""
    green, red = bar["close"] > bar["open"], bar["close"] < bar["open"]
    if sig.get("setup"):
        if red:
            sig["setup"], sig["greens"] = None, 0
            return "cancel"                               # a second red before the entry
        return None
    if not flat:
        if red:
            sig["greens"] = 0
        return None
    if green:
        sig["greens"] = sig.get("greens", 0) + 1
    elif red:
        ok = sig.get("greens", 0) >= MIN_GREENS and bar["high"] > bar["low"] and (bar["t"] + dt.timedelta(minutes=tf)).time() <= LAST_ENTRY
        sig["greens"] = 0
        if ok:
            sig["setup"] = {"t": bar["t"].strftime("%Y-%m-%d %H:%M"), "high": bar["high"], "low": bar["low"]}
            return "setup"
    return None


def nft_arm(setup: dict, red_t: dt.datetime, tf: int, price: float | None, now: dt.datetime) -> None:
    """No follow-through: only the candle right after the red (it ends at `until`) may enter; the price as the red closes is its open."""
    setup["until"] = (red_t + dt.timedelta(minutes=2 * tf)).strftime("%Y-%m-%d %H:%M")
    if price is not None and now < red_t + dt.timedelta(minutes=2 * tf):
        setup["open"] = setup["min"] = float(price)


def nft_check(setup: dict, price: float | None, now: dt.datetime) -> str | None:
    """Why a waiting setup must be dropped under the no follow-through rule, or None (also for setups made before the rule)."""
    if not NO_FOLLOW or not setup.get("until") or price is None:
        return None
    if now.strftime("%Y-%m-%d %H:%M") >= setup["until"]:
        return "the next candle did not cross the red high"
    if setup.get("open") is None:
        setup["open"] = float(price)
    setup["min"] = min(setup.get("min", float(price)), float(price))
    if setup["open"] <= setup["low"]:
        return f"the next candle opened at {setup['open']:,.2f}, not above the red low {setup['low']:,.2f}"
    if setup["min"] < setup["low"] - NFT_POINTS:
        return f"follow-through: {setup['min']:,.2f} is more than {NFT_POINTS:g} point below the red low {setup['low']:,.2f}"
    return None


def candles(minutes: list[tuple], day: dt.date, tf: int) -> list[dict]:
    """1- or 3-minute candles of `day` for the chart, the forming one included; time = IST wall clock encoded as UTC seconds (as every chart here).
    `minutes` time-sorted (the live builder's and the candle APIs' rows are)."""
    import calendar
    base = calendar.timegm(dt.datetime.combine(day, SESSION_OPEN).timetuple())
    return [{"time": base + tf * 60 * k, "open": b[0], "high": b[1], "low": b[2], "close": b[3]} for k, b in sorted(_day_groups(minutes, day, tf).items())]


def level_mult(n: int) -> float:
    """The R multiple of ladder step n: 1 -> 1.5, 2 -> 2, 3 -> 3, ... (0 -> 0, the entry)."""
    return 0.0 if n <= 0 else FIRST_LEVEL if n == 1 else float(n)


def rr_text(n: int) -> str:
    m = level_mult(n)
    return f"1:{m:g}"


def is_option(p: dict) -> bool:
    return p.get("basis") == "option"


def ref_entry(p: dict) -> float:
    """The price the stop and levels are measured from: the call's fill (option basis) or NIFTY at the entry (older trades)."""
    return p["entry"] if is_option(p) else p["nifty_entry"]


def trail(p: dict, price: float) -> list[int]:
    """Moves the stop up the R ladder for every level NIFTY has reached: 1:1.5 -> stop at 1:1.5, 1:2 -> stop at 1:2, 1:3 -> 1:3, ...
    Returns the ladder steps reached now (for the log). p: nifty_entry, r_pts, level (step), stop, target (the next level); also lock / next texts."""
    r = p.get("r_pts") or 0
    if r <= 0:
        return []
    e = ref_entry(p)
    hit = []
    while price >= e + level_mult(p.get("level", 0) + 1) * r:
        p["level"] = p.get("level", 0) + 1
        p["stop"] = round(e + level_mult(p["level"]) * r, 2)
        hit.append(p["level"])
    lv = p.get("level", 0)
    p["target"] = round(e + level_mult(lv + 1) * r, 2)
    p["lock"], p["next"] = (rr_text(lv) if lv else None), rr_text(lv + 1)
    return hit


def est_costs(entry: float, exit_: float, qty: int) -> dict:
    """Estimated costs of one round trip (the same model as the backtests): STT 0.1% of the sell, exchange 0.03503% of buy + sell, Rs 40
    brokerage, GST 18% on exchange + brokerage, stamp 0.003% of the buy; slippage 1 point a unit (0.5 in, 0.5 out: paper fills at the tick)."""
    ex = 0.0003503 * (entry + exit_) * qty
    charges = 0.001 * exit_ * qty + ex + 40 + 0.18 * (ex + 40) + 0.00003 * entry * qty
    return {"charges": round(charges, 2), "slippage": round(1.0 * qty, 2)}


# ---- 10★ Fresh trend (owner, 24 Dec 2026): the pure rules on NIFTY's 3-minute candles
def ema_series(values: list[float], n: int = EMA_N) -> list[float]:
    """EMA(n) of every value (alpha 2 / (n + 1), started at the first value; the history before today makes the start not matter)."""
    out, e, k = [], None, 2.0 / (n + 1)
    for v in values:
        e = float(v) if e is None else e + k * (float(v) - e)
        out.append(e)
    return out


def _rma(vals: list[float], n: int) -> list[float | None]:
    """Wilder's moving average (as TradingView's ta.rma): the first value is the mean of the first n, then (prev x (n - 1) + x) / n."""
    out, s, acc = [], None, []
    for v in vals:
        if s is None:
            acc.append(v)
            if len(acc) == n:
                s = sum(acc) / n
        else:
            s = (s * (n - 1) + v) / n
        out.append(s)
    return out


def adx_series(bars: list[dict], n: int = ADX_N) -> list[float | None]:
    """Wilder's ADX(n) of candles [{high, low, close}] as TradingView's ta.dmi computes it; None until it is defined (2n candles)."""
    out: list[float | None] = [None] * len(bars)
    if len(bars) < 2:
        return out
    tr, pdm, mdm = [], [], []
    for i in range(1, len(bars)):
        h, lo, p = bars[i]["high"], bars[i]["low"], bars[i - 1]
        up, dn = h - p["high"], p["low"] - lo
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
        tr.append(max(h - lo, abs(h - p["close"]), abs(lo - p["close"])))
    trs, ps, ms = _rma(tr, n), _rma(pdm, n), _rma(mdm, n)
    dx, at = [], []
    for k in range(len(tr)):
        if trs[k] is None:
            continue
        plus, minus = (100 * ps[k] / trs[k], 100 * ms[k] / trs[k]) if trs[k] else (0.0, 0.0)
        dx.append(abs(plus - minus) / ((plus + minus) or 1))
        at.append(k + 1)                                   # the candle this DX belongs to
    for k, a in zip(at, _rma(dx, n)):
        out[k] = None if a is None else 100 * a
    return out


def vol_ratio(bars: list[dict], vols: dict, run: list[str], base: int = VOL_BASE) -> tuple[float | None, str | None]:
    """(the rally's green candles' average volume / the average of the `base` candles before its first green, None) from the future's 3-minute
    volumes {start: volume}; (None, why) when the candles or a volume are not there (yet)."""
    if not run:
        return None, "no rally"
    ts = [dt.datetime.strptime(t, "%Y-%m-%d %H:%M") for t in run]
    pos = {b["t"]: k for k, b in enumerate(bars)}
    k0 = pos.get(ts[0])
    if k0 is None or k0 < base:
        return None, f"fewer than {base} candles before the rally"
    before = [bars[k]["t"] for k in range(k0 - base, k0)]
    miss = sum(1 for t in ts + before if vols.get(t) is None)
    if miss:
        return None, f"no future volume yet for {miss} of its candles"
    b = sum(vols[t] for t in before) / base
    return (sum(vols[t] for t in ts) / len(ts) / b if b > 0 else None), (None if b > 0 else "no volume before the rally")


def fresh_bar(sig: dict, b: dict, adx: float | None, flat: bool) -> list[dict]:
    """One completed 3-minute NIFTY candle of today through the 10★ setup machine. sig: {run (the green run's candle starts), setup (armed,
    the volume passed), pending (the volume not judged yet)}. Returns its events, in order: entry / late / cancel / expired, then
    candidate / not10.
      * A green candle adds to the run, a doji does nothing, a red one ends the run: after FRESH_GREENS+ greens (nobody in a 10★ trade, the
        red closing by 15:00) the red is a candidate if ADX(14) at its close is below 20 (its volume is judged next, see vol_ratio).
      * An armed setup: the first candle that CLOSES above the red high is the entry (a touch is not); a red candle closing before that
        cancels it (and may itself be the next candidate, after a new 3+ green run). A candle ending after 15:00 ends any setup."""
    ev: list[dict] = []
    green, red = b["close"] > b["open"], b["close"] < b["open"]
    end_ok = (b["t"] + dt.timedelta(minutes=FRESH_TF)).time() <= LAST_ENTRY
    s, w = sig.get("setup"), sig.get("pending")
    if s and b["close"] > s["high"]:
        sig["setup"] = None
        ev.append({"ev": "entry" if end_ok and flat else "late", "setup": s, "close": b["close"]})
    elif (s or w) and red:
        ev.append({"ev": "cancel", "setup": s or w})
        sig["setup"] = sig["pending"] = None
    elif (s or w) and not end_ok:
        ev.append({"ev": "expired", "setup": s or w})
        sig["setup"] = sig["pending"] = None
    if green:
        sig.setdefault("run", []).append(b["t"].strftime("%Y-%m-%d %H:%M"))
    elif red:
        run, sig["run"] = sig.get("run") or [], []
        if len(run) >= FRESH_GREENS and flat and end_ok and b["high"] > b["low"] and not sig.get("setup") and not sig.get("pending"):
            c = {"t": b["t"].strftime("%Y-%m-%d %H:%M"), "high": b["high"], "low": b["low"], "run": run, "adx": None if adx is None else round(adx, 2)}
            if adx is None or adx >= ADX_MAX:
                ev.append({"ev": "not10", "setup": c, "why": "ADX(14) not known yet" if adx is None else f"ADX(14) {adx:.1f} is not below {ADX_MAX:g}"})
            else:
                sig["pending"] = c
                ev.append({"ev": "candidate", "setup": c})
    return ev


def merge_index(api: dict, live: list[dict], live_from: dt.datetime | None) -> list[dict]:
    """NIFTY's 3-minute candles of every day in hand, oldest first: the candle API's {start: (o, h, l, c)}, and today's candles built from the
    live ticks where the ticks cover the whole candle (it starts at or after the first live minute) or the API has none yet."""
    out = {t: {"t": t, "open": o, "high": h, "low": lo, "close": c} for t, (o, h, lo, c) in api.items()}
    for b in live:
        if b["t"] not in out or (live_from is not None and b["t"] >= live_from):
            out[b["t"]] = b
    return [out[t] for t in sorted(out)]


def _naive(t) -> dt.datetime:
    return t.replace(tzinfo=None) if getattr(t, "tzinfo", None) else t


def near_calls(contracts, expiry: dt.date, spot: float, width: float = NEAR_POINTS) -> tuple[float, dict, int] | None:
    """(ATM strike, {strike: call contract} within `width` points of it, lot size) of one expiry: the ATM is the strike nearest NIFTY,
    as the live chain worked it out. None when the expiry has no call."""
    calls = {c.strike: c for c in contracts if c.expiry == expiry and c.option_type == "CE"}
    if not calls:
        return None
    atm = min(calls, key=lambda k: abs(k - spot))
    near = {k: c for k, c in calls.items() if abs(k - atm) <= width}
    return atm, near, int(calls[atm].lot_size or DEFAULT_LOT)


def pick_expiry(expiries: list[dt.date], today: dt.date) -> dt.date | None:
    """The nearest weekly expiry; on the expiry day itself the next one."""
    fut = sorted(e for e in expiries if e > today)
    return fut[0] if fut else None


# ------------------------------------------------------------------------------------------------------------------ state
_KEPT: dict = {"key": None, "st": None}          # the state last read or written, with the file's (path, mtime, size) then


def _file_key() -> tuple:
    s = STATE_PATH.stat()
    return str(STATE_PATH), s.st_mtime_ns, s.st_size


def load_state() -> dict:
    """The saved state. The runner reads it every second, so the file is parsed only when it changed since it was last read or written
    (the same object is handed out until then; the runner and the page use it under the runner's lock)."""
    try:
        key = _file_key()
        if _KEPT["key"] == key and _KEPT["st"] is not None:
            return _KEPT["st"]
        st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"users": {}, "signal": {}}
    _KEPT.update(key=key, st=st)
    return st


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(STATE_PATH)
    try:
        _KEPT.update(key=_file_key(), st=st)
    except OSError:
        _KEPT.update(key=None, st=None)


def user_state(st: dict, uid: str) -> dict:
    u = st.setdefault("users", {}).setdefault(uid, {})
    u.setdefault("enabled", False)
    u.setdefault("capital", DEFAULT_CAPITAL)
    u.setdefault("risk_pct", DEFAULT_RISK_PCT)
    u.setdefault("position", None)
    u.setdefault("trades", [])
    u.setdefault("log", [])
    return u


def signal_of(st: dict, tf: int) -> dict:
    """The market's setup state of one timeframe: 3 -> st["signal"] (as before); 5 / 15 -> st["signals"]["5" / "15"]."""
    if tf == 3:
        return st.setdefault("signal", {})
    return st.setdefault("signals", {}).setdefault(str(tf), {})


def book(st: dict, uid: str, tf: int) -> dict:
    """A person's paper book of one timeframe: 3 -> the person's own record (as before); 5 / 15 -> u["books"]["5" / "15"], which takes the
    person's switch, capital and risk % (one setting for all three)."""
    u = user_state(st, uid)
    if tf == 3:
        return u
    b = u.setdefault("books", {}).setdefault(str(tf), {})
    b.setdefault("position", None)
    b.setdefault("trades", [])
    b.setdefault("log", [])
    b["enabled"], b["capital"], b["risk_pct"] = u.get("enabled", False), u["capital"], u["risk_pct"]
    return b


def note(u: dict, msg: str, now: dt.datetime) -> None:
    if u["log"] and u["log"][0]["msg"] == msg:
        return
    u["log"].insert(0, {"t": now.strftime("%Y-%m-%d %H:%M:%S"), "msg": msg})
    del u["log"][300:]


def signal_note(sig: dict, msg: str, now: dt.datetime) -> None:
    lg = sig.setdefault("log", [])
    if lg and lg[0]["msg"] == msg:
        return
    lg.insert(0, {"t": now.strftime("%Y-%m-%d %H:%M:%S"), "msg": msg})
    del lg[200:]


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    def __init__(self, engine):
        self.engine = engine            # the Angel One PaperEngine: its TickFeed gives NIFTY ticks / 1-minute bars and the calls' prices
        self.lock = asyncio.Lock()
        self.lot_size = DEFAULT_LOT
        self.atm_now: dict | None = None    # the ATM call last read (for the page's premium estimate and chart)
        self.watch_now: dict | None = None  # the call whose premium candles make the setups (see watch())
        self._atm_at = 0.0
        self._bars_kept: dict[tuple, tuple] = {}   # (token, tf) -> (the newest completed candle then, its candles): see bars_of()

    @property
    def feed(self):
        return self.engine.feed

    def ltp(self, token: str = TOKEN) -> float | None:
        t = self.feed.latest.get(str(token))
        return float(t.ltp) if t is not None and t.ltp else None

    def bars_of(self, token: str, now: dt.datetime, tf: int) -> list[dict]:
        """tf_bars of a token's live minutes, built once per completed candle: the poll asks every second, and the list of COMPLETED candles
        changes only when the next one completes (24 Dec 2026: the old books built them from every minute kept, three times a second).
        Kept only once it holds the newest completed candle; until then it is built again on every poll, as before."""
        today = now.date()
        n = ((now.hour * 60 + now.minute) - (9 * 60 + 15)) // tf
        newest = dt.datetime.combine(today, SESSION_OPEN) + dt.timedelta(minutes=tf * (n - 1))
        k = (str(token), tf)
        hit = self._bars_kept.get(k)
        if hit is not None and hit[0] == newest:
            return hit[1]
        bars = tf_bars(self.feed.builder.minutes(token), today, now, tf)
        if bars and bars[-1]["t"] == newest:
            if len(self._bars_kept) > 40:
                self._bars_kept.clear()
            self._bars_kept[k] = (newest, bars)
        return bars

    def pin(self, token: str) -> None:
        self.pin_many([token])

    def pin_many(self, tokens) -> None:
        """Keep these calls subscribed: pinned in the option module (its chain clean-up never drops a pinned token) and on the feed."""
        from app.options import api as options_api
        now, toks = time.time(), [str(t) for t in tokens]
        for t in toks:
            options_api._PINS[t] = now
            options_api._OPTION_TOKENS.add(t)
            options_api._TOKEN_EXCH[t] = "NFO"
        self.feed.subscribe_many("NFO", toks)

    async def atm_call(self, today: dt.date) -> dict | None:
        """The live ATM call of the nearest weekly expiry: {strike, token, symbol, expiry, ltp, lot}. None = no live price yet.
        From the contract list and the live NIFTY tick; the calls within NEAR_POINTS of the ATM are kept subscribed (no chain is built)."""
        from app.options import master
        info = await asyncio.to_thread(master.load_underlying, SYMBOL)
        ex = pick_expiry(master.expiries(info), today)
        spot = self.ltp()
        if ex is None or not spot:
            return None
        got = near_calls(info.contracts, ex, spot)
        if got is None:
            return None
        atm, near, lot = got
        self.lot_size = lot
        self.pin_many(c.token for c in near.values())
        self.calls = {"day": today.isoformat(), "at": time.monotonic(), "expiry": ex.isoformat(), "lot": lot,
                      "strikes": {k: {"token": str(c.token), "symbol": c.symbol} for k, c in near.items()}}
        ce = near[atm]
        tick = self.feed.latest.get(str(ce.token))
        live = tick is not None and tick.ltp and tick.exch_ts.date() == today          # a tick of today (what the chain called "live")
        self.atm_now = {"strike": atm, "token": str(ce.token), "symbol": ce.symbol, "expiry": ex.isoformat(),
                        "ltp": float(tick.ltp) if live else None, "lot": lot}
        # no live tick yet (just subscribed): the chart already knows its call; an entry still waits for a live price
        return self.atm_now if live else None

    def quick_call(self, today: dt.date, price: float) -> dict | None:
        """At the break: the call of the strike nearest NIFTY from the chain read in the last 2 minutes, priced from its live tick
        (no network call, so the entry is not delayed). None -> the full chain read is used instead."""
        c = getattr(self, "calls", None)
        if not c or c["day"] != today.isoformat() or time.monotonic() - c["at"] > 120 or not c["strikes"]:
            return None
        k = min(c["strikes"], key=lambda s: abs(s - price))
        if abs(k - price) > 50:
            return None
        ltp = self.ltp(c["strikes"][k]["token"])
        if not ltp:
            return None
        return {"strike": k, "token": c["strikes"][k]["token"], "symbol": c["strikes"][k]["symbol"], "expiry": c["expiry"], "ltp": float(ltp), "lot": c["lot"]}

    def watch(self, st: dict, now: dt.datetime, tf: int = 3) -> dict | None:
        """The call whose premium chart makes the setups: the ATM call; it moves to a new ATM strike only while no setup waits.
        A switch counts the green run again from that call's candles (an older setup on it is not taken)."""
        sig = signal_of(st, tf)
        today = now.date().isoformat()
        if sig.get("day") != today:
            sig.update({"day": today, "greens": 0, "setup": None, "last_bar": None, "watch": None})
        w, a, nifty = sig.get("watch"), self.atm_now, self.ltp()
        far = w is not None and nifty is not None and abs(nifty - w["strike"]) >= SWITCH_POINTS   # no flip-flop at the half-way point
        if a and a.get("token") and (w is None or (w["token"] != a["token"] and far and not sig.get("setup"))):
            sig["watch"] = w = {k: a[k] for k in ("strike", "token", "symbol", "expiry", "lot")}
            sig.update({"greens": 0, "last_bar": None, "replay": True})
            signal_note(sig, f"watching {w['symbol']} (the ATM call now): its {tf}-minute premium candles make the setups", now)
        if tf == 3:
            self.watch_now = w
        return w

    async def step(self, st: dict, now: dt.datetime, price: float | None, bars: list[dict], tf: int = 3) -> bool:
        """One poll: exits, an entry at the live price, then any newly completed 3-minute candles. price / bars = the watched call's
        premium and candles (signal["watch"]). Returns True when the state changed."""
        sig = signal_of(st, tf)
        today = now.date().isoformat()
        changed = False
        if sig.get("day") != today:
            sig.update({"day": today, "greens": 0, "setup": None, "last_bar": None, "watch": None})
            changed = True
        nifty = self.ltp()
        users = [book(st, uid, tf) for uid in list(st.get("users", {}))]
        # ---- exits, read on NIFTY (every open paper trade, also when its owner switched off)
        for u in users:
            p = u.get("position")
            if not p:
                continue
            self.pin(p["token"])
            why = p.get("exit_due")
            px = self.ltp(p["token"]) if is_option(p) else nifty      # option basis: the call's own premium; older trades: NIFTY
            name = "premium" if is_option(p) else "NIFTY"
            if why is None and px is not None:
                if p.get("r_pts") is None:                     # a trade opened before the trailing rule: its ladder starts now
                    p["r_pts"], p["level"] = round(ref_entry(p) - p["stop"], 2), 0
                hit = trail(p, px)
                if hit:
                    lv = hit[-1]
                    note(u, f"{name} {px:,.2f} reached {rr_text(lv)}" + (f" ({rr_text(hit[0])}..{rr_text(lv)} at once)" if len(hit) > 1 else "")
                         + f": stop locked at {p['stop']:,.2f}, next {rr_text(lv + 1)} at {p['target']:,.2f}", now)
                    changed = True
                why = (("STOP" if not p.get("level") else f"TRAIL {rr_text(p['level'])}") if px <= p["stop"]
                       else "15:15" if now.time() >= EXIT_AT else None)
            if why is None and p["entered"][:10] != today:
                why = "NEXT DAY"                           # never carried overnight (the app was down at 15:15)
            if why:
                fill = self.ltp(p["token"])
                if fill is None:
                    p["exit_due"] = why
                    note(u, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                else:
                    self._close(u, now, fill, why, nifty)
                changed = True
        # ---- no follow-through: the candle right after the red must open above the red low, stay within NFT_POINTS of it and break the high
        setup = sig.get("setup")
        why = nft_check(setup, price, now) if setup else None
        if why:
            sig["setup"], sig["greens"] = None, 0
            signal_note(sig, f"setup {setup['t'][11:]} dropped (no follow-through rule): {why}", now)
            setup = None
            changed = True
        # ---- entry at the live price
        if setup and price is not None:
            if now.time() > LAST_ENTRY:
                sig["setup"] = None
                signal_note(sig, f"setup {setup['t'][11:]} cancelled: no entry after 15:00", now)
                changed = True
            elif price > setup["high"] and sig.get("watch") and tf in RUNNING:
                want = [u for u in users if u.get("enabled") and not u.get("position")]
                call = {**sig["watch"], "ltp": float(price)}  # the very call whose chart made the setup, at its live premium
                for u in want:
                    self._open(u, now, nifty, setup, call)
                sig["setup"], sig["greens"] = None, 0
                signal_note(sig, f"entry: {call['symbol']} {price:,.2f} broke its red high {setup['high']:,.2f} (red candle {setup['t'][11:]})"
                                 + (f": BUY @ {price:,.2f}" if want else ""), now)
                changed = True
        # ---- newly completed 3-minute candles
        flat = not any(u.get("position") for u in users)
        last = sig.get("last_bar")
        last_t = dt.datetime.strptime(last, "%Y-%m-%d %H:%M") if last else None     # compared as times: no text made for every candle, every second
        for b in bars:
            if last_t is not None and b["t"] <= last_t:
                continue
            key = b["t"].strftime("%Y-%m-%d %H:%M")
            had = sig.get("setup")
            ev = on_bar(sig, b, flat, tf)
            sig["last_bar"] = key
            changed = True
            if ev == "setup":
                s = sig["setup"]
                s["symbol"] = (sig.get("watch") or {}).get("symbol")
                nft_arm(s, b["t"], tf, price, now)
                if sig.get("replay") and b is not bars[-1]:
                    sig["setup"] = None                    # an older red candle of a call just switched to: not taken
                    continue
                signal_note(sig, f"setup: {s['symbol']} red candle {key[11:]} high {s['high']:,.2f} low {s['low']:,.2f} after {MIN_GREENS}+ greens: "
                                 f"BUY it when its premium trades above {s['high']:,.2f}", now)
            elif ev == "cancel":
                signal_note(sig, f"setup {had['t'][11:]} cancelled: a second red candle closed at {key[11:]}", now)
        if bars:
            sig.pop("replay", None)
        return changed

    def _open(self, u: dict, now: dt.datetime, nifty: float | None, setup: dict, call: dict) -> None:
        z = sizing(u["capital"], u["risk_pct"], call["ltp"], setup["low"], call["lot"], call["ltp"], delta=1.0)
        if z["lots"] < 1:
            note(u, f"entry skipped at {call['symbol']} {call['ltp']:,.2f}: a stop {z['risk_pts']:,.2f} points away needs more than {u['risk_pct']:g}% for even 1 lot", now)
            return
        self.pin(call["token"])
        u["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "basis": "option",
                         "nifty_entry": round(nifty, 2) if nifty else None,
                         "stop": setup["low"], "target": z["target"], "r_pts": z["risk_pts"], "level": 0, "lock": None, "next": rr_text(1), "red": setup, "strike": call["strike"], "token": call["token"],
                         "symbol": call["symbol"], "expiry": call["expiry"], "entry": call["ltp"], "lots": z["lots"], "lot_size": call["lot"],
                         "qty": z["qty"], "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"], "cash_capped": z["cash_capped"]}
        note(u, f"BUY {call['symbol']} {z['lots']} lots ({z['qty']}) @ {call['ltp']:,.2f} = Rs {z['premium_rs']:,.0f} premium; "
                f"stop {setup['low']:,.2f} ({z['risk_pts']:,.2f} premium pts, Rs {z['risk_rs']:,.0f} at risk), first level {rr_text(1)} at {z['target']:,.2f}"
                + (" - lots cut to what the capital pays for" if z["cash_capped"] else ""), now)

    def _close(self, u: dict, now: dt.datetime, fill: float, why: str, nifty: float | None) -> None:
        p = u["position"]
        pts = round(fill - p["entry"], 2)
        tr = {**{k: p[k] for k in ("id", "entered", "symbol", "strike", "expiry", "entry", "nifty_entry", "stop", "target", "lots", "qty", "risk_rs", "premium_rs")},
              "level": p.get("level", 0),
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "exit": round(fill, 2), "nifty_exit": nifty, "why": why, "pts": pts, "pnl": round(pts * p["qty"], 2)}
        u["trades"].insert(0, tr)
        del u["trades"][500:]
        u["position"] = None
        note(u, f"EXIT {why}: SELL {p['symbol']} @ {fill:,.2f} ({pts:+,.2f}), Rs {tr['pnl']:+,.0f}" + (f"; NIFTY {nifty:,.2f}" if nifty else ""), now)

    # ---- 10★ Fresh trend (owner, 24 Dec 2026): NIFTY's 3-minute candles, ADX / EMA / the future's volume, the ATM call bought at a close
    def _fx_for(self, today: dt.date) -> dict:
        fx = getattr(self, "_fx", None)
        if fx is None or fx["day"] != today:
            fut = None
            try:
                from app import channel_break
                fut = channel_break.future_contract(today)          # the current-month NIFTY future: its volume stands in for the index's
            except Exception as exc:
                log.warning("one red 10★: no NIFTY future contract: %s", exc)
            fx = self._fx = {"day": today, "fut": fut, "idx": {}, "vol": {}, "idx_try": -1e9, "vol_try": -1e9, "task": None, "ema": None,
                             "adx": None, "why": None}
        return fx

    def _fx_fetch(self, fx: dict, idx: bool, vol: bool) -> None:
        """Ask the candle API (the engine's shared, throttled queue; closed candles only) in the background: the poll never waits for it.
        idx: NIFTY's 3-minute candles of the last FRESH_DAYS days; vol: the future's (for their volume). Each at most every FRESH_RETRY s."""
        t = fx.get("task")
        if t is not None and not t.done():
            return
        now = time.monotonic()
        idx = idx and now - fx["idx_try"] >= FRESH_RETRY
        vol = vol and fx.get("fut") is not None and now - fx["vol_try"] >= FRESH_RETRY
        if not (idx or vol):
            return
        if idx:
            fx["idx_try"] = now
        if vol:
            fx["vol_try"] = now

        async def run():
            for kind, exch, tok in (("idx", "NSE", TOKEN), ("vol", "NFO", str((fx.get("fut") or {}).get("token")))):
                if not (idx if kind == "idx" else vol):
                    continue
                try:
                    df = await self.engine._candles(exch, tok, INTERVALS[FRESH_TF], FRESH_DAYS)
                    if kind == "idx":
                        fx["idx"].update({_naive(r[0]): (r[1], r[2], r[3], r[4]) for r in frame_rows(df)})
                    elif df is not None and len(df) and "volume" in df:
                        fx["vol"].update(zip((_naive(x) for x in df.index.to_pydatetime()), df["volume"].astype(float).tolist()))
                    if (fx.get("why") or "").startswith("NIFTY" if kind == "idx" else "future"):
                        fx["why"] = None                      # read now: that earlier refusal is no longer shown on the page
                except Exception as exc:
                    fx["why"] = f"{'NIFTY' if kind == 'idx' else 'future'} candles not read: {str(exc)[:100]}"
                    if time.monotonic() - fx.get("why_at", -1e9) > 300:          # at most once in 5 minutes in the log
                        fx["why_at"] = time.monotonic()
                        log.info("one red 10★: %s; asked again in %.0f s", fx["why"], FRESH_RETRY)
        fx["task"] = asyncio.create_task(run())

    def _live_from(self, fx: dict, today: dt.date) -> dt.datetime | None:
        """The first 3-minute candle of today the live ticks hold whole: the first that starts after the first live minute (that minute may
        have begun before the app did). Found once a day; today's candles before it come from the candle API."""
        lf = fx.get("live_from")
        if lf is None:
            first = next((_naive(m[0]) for m in self.feed.builder.minutes(TOKEN) if _naive(m[0]).date() == today), None)
            if first is not None:
                k = -(-((first.hour * 60 + first.minute + 1) - (9 * 60 + 15)) // FRESH_TF)
                lf = fx["live_from"] = dt.datetime.combine(today, SESSION_OPEN) + dt.timedelta(minutes=FRESH_TF * max(k, 0))
        return lf

    def _fresh_bars(self, fx: dict, today: dt.date, now: dt.datetime) -> list[dict]:
        """The candle API's and the live ticks' 3-minute NIFTY candles, the newest FRESH_KEEP of them."""
        return merge_index(fx["idx"], tf_bars(self.feed.builder.minutes(TOKEN), today, now, FRESH_TF), self._live_from(fx, today))[-FRESH_KEEP:]

    def fresh_tick(self, st: dict, now: dt.datetime) -> bool:
        """One poll of the 10★ book: the stop on the live NIFTY price, 15:15; then each newly completed 3-minute candle: the 10 EMA exit,
        the setup machine (fresh_bar), a candidate's volume, the entry. The candles and their ADX / EMA are worked out again only when a
        candle completes or the candle API answers, so the poll every second stays light. Returns True when the state changed."""
        today, day = now.date(), now.date().isoformat()
        fx = self._fx_for(today)
        sig = signal_of(st, FRESH)
        changed = False
        if sig.get("day") != day:
            sig.update({"day": day, "run": [], "setup": None, "pending": None, "last_bar": None})
            changed = True
        a = self.atm_now
        if a and (sig.get("watch") or {}).get("token") != a["token"]:
            sig["watch"] = {k: a[k] for k in ("strike", "token", "symbol", "expiry", "lot")}
            changed = True
        users = [book(st, uid, FRESH) for uid in list(st.get("users", {}))]
        nifty = self.ltp()
        # ---- exits on the tick: the red low broken on NIFTY, 15:15, never overnight
        for u in users:
            p = u.get("position")
            if not p:
                continue
            self.pin(p["token"])
            why = p.get("exit_due")
            if why is None and nifty is not None and nifty < p["stop"]:
                why = "STOP"
            if why is None and now.time() >= EXIT_AT:
                why = "15:15"
            if why is None and p["entered"][:10] != day:
                why = "NEXT DAY"
            if why:
                changed |= self._fresh_out(u, now, why, nifty)
        # ---- the candle API: the days before today once (the ADX / EMA warm-up, the volume baseline), today's candles from before the
        #      ticks (after an app restart), the future's volumes while a 3+ green run or a candidate needs them
        open_ = dt.datetime.combine(today, SESSION_OPEN)
        n_done = ((now.hour * 60 + now.minute) - (9 * 60 + 15)) // FRESH_TF
        done = open_ + dt.timedelta(minutes=FRESH_TF * (n_done - 1)) if n_done >= 1 else None     # the newest completed candle
        lf = self._live_from(fx, today)
        want = None if done is None else (lf if lf is not None else done + dt.timedelta(minutes=FRESH_TF)) - dt.timedelta(minutes=FRESH_TF)
        gap = (want is not None and want >= open_ and want not in fx["idx"]
               and now < want + dt.timedelta(minutes=FRESH_TF + 10))                  # given up 10 minutes after that candle closed
        wv = fx.get("want_vol")
        self._fx_fetch(fx, not fx["idx"] or (gap and now >= want + dt.timedelta(minutes=FRESH_TF)), wv is not None and wv not in fx["vol"])
        if done is None:
            return changed
        last_done = done.strftime("%Y-%m-%d %H:%M")
        vkey = (len(fx["vol"]), len(fx["idx"]))
        if fx.get("looked") and last_done <= (sig.get("last_bar") or "") and not (sig.get("pending") and fx.get("vkey") != vkey):
            return changed
        bkey = (last_done, len(fx["idx"]), lf)
        if fx.get("bkey") != bkey or (fx.get("short") and time.monotonic() - fx.get("bars_at", 0.0) >= 5):
            bars = self._fresh_bars(fx, today, now)
            adx, ema = adx_series(bars), ema_series([b["close"] for b in bars])
            fx.update(bkey=bkey, bars=bars, adxs=adx, emas=ema, bars_at=time.monotonic(), short=not bars or bars[-1]["t"] < done)
            if bars:
                fx["ema"], fx["adx"] = round(ema[-1], 2), (None if adx[-1] is None else round(adx[-1], 2))
        bars, adx, ema = fx["bars"], fx["adxs"], fx["emas"]
        if not bars:
            return changed
        if not fx.get("looked"):                              # the first look today, or after an app restart: the run so far, no candle traded
            if gap and now < want + dt.timedelta(minutes=FRESH_TF, seconds=90):
                return changed                                # today's candles from before the ticks are asked from the candle API first
            fx["looked"] = True
            run: list[str] = []
            for b in bars:
                if b["t"].date() == today and b["t"] <= done:
                    if b["close"] < b["open"]:
                        run = []
                    elif b["close"] > b["open"]:
                        run.append(b["t"].strftime("%Y-%m-%d %H:%M"))
            old = sig.get("setup") or sig.get("pending")
            sig.update(run=run, setup=None, pending=None, last_bar=last_done)
            signal_note(sig, f"10★ watching NIFTY's 3-minute candles from {last_done[11:]}: green run {len(run)}, ADX(14) "
                             f"{'–' if fx['adx'] is None else format(fx['adx'], '.1f')}, 10 EMA {fx['ema']:,.2f}"
                             + (f"; the setup of {old['t'][11:]} is not carried over the app restart" if old else ""), now)
            return True
        changed |= self._fresh_volume(sig, fx, bars, now)    # a verdict that came in counts for the candles below
        last = sig.get("last_bar") or ""
        new = []
        for i in range(len(bars) - 1, -1, -1):
            if bars[i]["t"].date() != today or bars[i]["t"].strftime("%Y-%m-%d %H:%M") <= last:
                break
            new.append(i)
        for i in reversed(new):
            b = bars[i]
            key = b["t"].strftime("%Y-%m-%d %H:%M")
            sig["last_bar"] = key
            changed = True
            for u in users:                                   # the 10 EMA exit: a close below it, out at the next candle's open (now)
                p = u.get("position")
                if p and not p.get("exit_due") and key > p.get("bar", "") and b["close"] < ema[i]:
                    self._fresh_out(u, now, "EMA10", nifty, note_px=f"NIFTY 3-min close {b['close']:,.2f} below the 10 EMA {ema[i]:,.2f}")
            w = sig.get("pending")
            if w:                                             # its volume was not in before this candle closed: not taken
                sig["pending"] = None
                signal_note(sig, f"10★ candidate {w['t'][11:]} dropped: the future's volume was not read before the next candle closed"
                                 + (f" ({fx['why']})" if fx.get("why") else ""), now)
            flat = not any(u.get("position") for u in users)
            for e in fresh_bar(sig, b, adx[i], flat):
                s = e["setup"]
                if e["ev"] == "candidate":
                    signal_note(sig, f"10★ candidate: red {s['t'][11:]} high {s['high']:,.2f} low {s['low']:,.2f} after {len(s['run'])} greens, "
                                     f"ADX(14) {s['adx']:.1f} below {ADX_MAX:g}: the future's volume is checked next", now)
                elif e["ev"] == "not10":
                    signal_note(sig, f"red {s['t'][11:]} after {len(s['run'])} greens is not 10★: {e['why']}", now)
                elif e["ev"] == "cancel":
                    signal_note(sig, f"10★ setup {s['t'][11:]} cancelled: a red candle closed at {key[11:]} before a close above {s['high']:,.2f}", now)
                elif e["ev"] == "expired":
                    signal_note(sig, f"10★ setup {s['t'][11:]} ended: no entry after {LAST_ENTRY.strftime('%H:%M')}", now)
                elif e["ev"] == "late":
                    signal_note(sig, f"10★ setup {s['t'][11:]}: closed above its high at {key[11:]}, after {LAST_ENTRY.strftime('%H:%M')}: not taken", now)
                elif e["ev"] == "entry":
                    want_in = [u for u in users if u.get("enabled") and not u.get("position")]
                    for u in want_in:
                        self._fresh_in(u, now, s, b, key, nifty)
                    signal_note(sig, f"10★ entry: NIFTY's {key[11:]} candle closed {b['close']:,.2f} above the red high {s['high']:,.2f} "
                                     f"(red {s['t'][11:]})" + ("" if want_in else " (nobody switched on)"), now)
        changed |= self._fresh_volume(sig, fx, bars, now)    # a candidate made just now: judged at once when its volumes are in
        # ---- the future's volumes asked ahead: a 3+ green run (nobody in a trade) or a candidate waiting needs its rally and the 20 before
        flat = not any(u.get("position") for u in users)
        w, run = sig.get("pending"), sig.get("run") or []
        need = w["run"][-1] if w else (run[-1] if len(run) >= FRESH_GREENS and flat and not sig.get("setup") else None)
        fx["want_vol"] = dt.datetime.strptime(need, "%Y-%m-%d %H:%M") if need and fx.get("fut") is not None else None
        if fx["want_vol"] is not None and fx["want_vol"] not in fx["vol"]:
            self._fx_fetch(fx, False, True)                   # asked now; again every FRESH_RETRY s from the top of the poll
        fx["vkey"] = (len(fx["vol"]), len(fx["idx"]))
        return changed

    def _fresh_volume(self, sig: dict, fx: dict, bars: list[dict], now: dt.datetime) -> bool:
        """A waiting candidate's volume: the rally's greens against the 20 candles before them, on the future. Armed at VOL_MULT or more,
        else dropped. Nothing yet while the volumes are still being read (the next candle's close is its deadline)."""
        w = sig.get("pending")
        if not w:
            return False
        if fx.get("fut") is None:
            r, why = None, "no NIFTY future contract to read the volume from"
        else:
            r, why = vol_ratio(bars, fx["vol"], w["run"])
            if r is None and why and (why.startswith("no future volume") or (why.startswith("fewer than") and not fx["idx"])):
                return False
        if r is None:
            sig["pending"] = None
            signal_note(sig, f"10★ candidate {w['t'][11:]} dropped: {why}", now)
        elif r >= VOL_MULT:
            sig["setup"], sig["pending"] = {**w, "vol_x": round(r, 2)}, None
            signal_note(sig, f"10★ setup armed: red {w['t'][11:]}, ADX(14) {w['adx']:.1f}, rally volume {r:.2f}x the 20 candles before it: BUY the "
                             f"ATM call when a 3-minute candle CLOSES above {w['high']:,.2f}, stop NIFTY {w['low']:,.2f}", now)
        else:
            sig["pending"] = None
            signal_note(sig, f"red {w['t'][11:]} is not 10★: rally volume {r:.2f}x, below {VOL_MULT:g}x", now)
        return True

    def _fresh_in(self, u: dict, now: dt.datetime, s: dict, b: dict, key: str, nifty: float | None) -> None:
        spot = nifty or b["close"]
        call = self.quick_call(now.date(), spot)                 # the strike nearest NIFTY now, priced from its live tick
        if call is None:
            note(u, f"10★ entry skipped at {key[11:]}: no live price of the call nearest NIFTY {spot:,.2f}", now)
            return
        z = sizing(u["capital"], u["risk_pct"], spot, s["low"], call["lot"], call["ltp"], delta=DELTA)
        if z["lots"] < 1:
            note(u, f"10★ entry skipped: a stop {z['risk_pts']:,.2f} NIFTY points away needs more than {u['risk_pct']:g}% for even 1 lot", now)
            return
        self.pin(call["token"])
        u["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "basis": "fresh", "bar": key,
                         "nifty_entry": round(spot, 2), "stop": s["low"], "target": None, "r_pts": z["risk_pts"], "level": 0, "lock": None,
                         "next": "10 EMA", "red": {k: s[k] for k in ("t", "high", "low", "adx") if k in s} | {"vol_x": s.get("vol_x")},
                         "strike": call["strike"], "token": call["token"], "symbol": call["symbol"], "expiry": call["expiry"], "entry": call["ltp"],
                         "lots": z["lots"], "lot_size": call["lot"], "qty": z["qty"], "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"],
                         "cash_capped": z["cash_capped"]}
        note(u, f"10★ BUY {call['symbol']} {z['lots']} lots ({z['qty']}) @ {call['ltp']:,.2f} = Rs {z['premium_rs']:,.0f} premium; NIFTY {spot:,.2f}, "
                f"stop NIFTY {s['low']:,.2f} ({z['risk_pts']:,.2f} pts, about Rs {z['risk_rs']:,.0f} at risk); out below the 10 EMA"
                + (" - lots cut to what the capital pays for" if z["cash_capped"] else ""), now)

    def _fresh_out(self, u: dict, now: dt.datetime, why: str, nifty: float | None, note_px: str = "") -> bool:
        p = u["position"]
        fill = self.ltp(p["token"])
        if fill is None:
            if p.get("exit_due") != why:
                p["exit_due"] = why
                note(u, f"10★ exit ({why}) waits for a live price of {p['symbol']}", now)
                return True
            return False
        self._close(u, now, fill, why, nifty)
        if note_px:
            note(u, f"10★ {why}: {note_px}", now)
        return True

    async def tick(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        if not market_open(now, NSE):
            return
        self.feed.subscribe("NSE", TOKEN)
        fast = self.atm_now is None or not self.atm_now.get("ltp")    # after a restart: found within seconds, not after 30 s
        if time.monotonic() - self._atm_at > (5 if fast else 30):              # keep the ATM call (and the strikes near it) subscribed all day: its chart is built from ticks
            self._atm_at = time.monotonic()
            try:
                await self.atm_call(now.date())
            except Exception as exc:
                log.debug("one red: ATM refresh failed: %s", exc)
        st = load_state()
        dirty = "compare_from" not in st
        st.setdefault("compare_from", now.date().isoformat())      # the day the 3 / 5 / 15 comparison started
        for tf in TIMEFRAMES:
            if tf not in RUNNING and not any(book(st, uid, tf).get("position") for uid in list(st.get("users", {}))):
                continue                                      # stopped (24 Dec 2026); a trade still open would be seen to its exit
            sig = signal_of(st, tf)
            before = (sig.get("watch") or {}).get("token"), sig.get("day")
            w = self.watch(st, now, tf)
            moved = ((w or {}).get("token"), sig.get("day")) != before
            if w is not None:
                self.pin(w["token"])
            bars = self.bars_of(w["token"], now, tf) if w else []
            if await self.step(st, now, self.ltp(w["token"]) if w else None, bars, tf) or moved:
                dirty = True
        try:
            dirty |= self.fresh_tick(st, now)                 # the 10★ book (owner, 24 Dec 2026): a failure there never stops the other three
        except Exception:
            log.exception("one red 10★ step failed")
        if dirty:
            save_state(st)

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        await asyncio.sleep(20)
        while True:
            try:
                async with self.lock:
                    await self.tick(now_ist())
            except Exception:
                log.exception("one red step failed")
            await asyncio.sleep(POLL_SECONDS)


# ------------------------------------------------------------------------------------------------------------------ Sahi candles for the chart
_SAHI_IDS: dict = {"day": None, "ids": {}}
_SAHI_CACHE: dict[tuple, tuple[float, list]] = {}
_HIST: dict[tuple, dict] = {}


def history_now(key: tuple, load) -> list[dict] | None:
    """The day's candles for a chart WITHOUT waiting (owner, 18 Dec 2026: "chart turant nhi dikhta"): the last answer at once, and a refresh
    started in the background (the loaders keep their own caches and throttles). The first request of a call shows the live ticks only;
    the day's history fills in at the next refresh, 2 seconds later."""
    ent = _HIST.setdefault(key, {"data": None, "task": None})
    t = ent["task"]
    if t is None or t.done():
        async def run():
            try:
                got = await load()
                if got:
                    ent["data"] = got
            except Exception as exc:
                log.debug("one red history %s: %s", key, exc)
        ent["task"] = asyncio.create_task(run())
    if len(_HIST) > 60:
        for k in [k for k in list(_HIST) if k != key][:20]:
            _HIST.pop(k, None)
    return ent["data"]
_SAHI_LOCK = asyncio.Lock()
SAHI_REFRESH_SECONDS = 15


def sahi_ids_from_csv(text: str) -> dict[str, int]:
    """NIFTY index options in Sahi's instrument file: exchange token (the same number Angel One uses) -> Sahi instrument id."""
    import csv
    import io
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        if (r.get("instrument_type") or "").strip().upper() == "OPTIDX" and (r.get("underlying_symbol") or "").strip().upper() == SYMBOL:
            try:
                out[str(int(r["token"]))] = int(r["id"])
            except (KeyError, TypeError, ValueError):
                continue
    return out


def frame_rows(df) -> list[tuple]:
    """(t, open, high, low, close) rows of a candle frame, column by column (no iterrows: the chart shares the loop with trading)."""
    if df is None or not len(df):
        return []
    cols = (df[c].astype(float).tolist() for c in ("open", "high", "low", "close"))
    return list(zip(list(df.index.to_pydatetime()), *cols))


_WHY: dict[str, float] = {}


def _why(msg: str) -> None:
    """What the Sahi chart path did, written to the log at most once every 5 minutes per message kind."""
    k = msg.split(":")[0][:40]
    if time.monotonic() - _WHY.get(k, -1e9) > 300:
        _WHY[k] = time.monotonic()
        log.info("one red chart: %s", msg)


async def sahi_candles(group, token: str, tf: int, today: dt.date) -> list[dict] | None:
    """The call's candles straight from Sahi's market-data API (owner, 18 Dec 2026: "chart sahi application wali api se bhi dekhna"), asked at
    most every SAHI_REFRESH_SECONDS per call and size. None when Sahi is not connected or does not answer (the page then uses the live ticks)."""
    sahi = getattr(group, "sahi", None) if group is not None else None
    if sahi is None:
        _why("no Sahi engine is running")
        return None
    from app.providers import sahi_scrip_master
    async with _SAHI_LOCK:
        if _SAHI_IDS["day"] != today.isoformat():
            try:
                _SAHI_IDS["ids"] = await asyncio.to_thread(sahi_ids_from_csv, await sahi_scrip_master._download())
                _SAHI_IDS["day"] = today.isoformat()
            except Exception as exc:
                log.warning("one red: Sahi instrument file unavailable: %s", str(exc)[:80])
                return None
        sid = _SAHI_IDS["ids"].get(str(token))
        if sid is None:
            _why(f"token {token} is not in Sahi's file ({len(_SAHI_IDS['ids'])} NIFTY options read)")
            return None
    return await _sahi_fetch(sahi, "NFO", f"S{sid}", tf, today)


async def sahi_index_candles(group, tf: int, today: dt.date) -> list[dict] | None:
    """NIFTY's own candles from Sahi (for the NIFTY chart of a person on Sahi)."""
    sahi = getattr(group, "sahi", None) if group is not None else None
    if sahi is None:
        return None
    from app.providers import sahi_scrip_master
    try:
        m = await sahi_scrip_master.resolve_index(SYMBOL)
    except Exception:
        m = None
    if m is None:
        _why("NIFTY index not found in Sahi's list")
        return None
    return await _sahi_fetch(sahi, "NSE", m.token, tf, today)


async def _sahi_fetch(sahi, exch: str, stoken: str, tf: int, today: dt.date) -> list[dict] | None:
    key = (stoken, tf)
    hit = _SAHI_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < SAHI_REFRESH_SECONDS:
        return hit[1]
    try:
        df = await sahi.provider.get_intraday_ohlc(exch, stoken, INTERVALS.get(tf, "THREE_MINUTE"), 1, include_partial=True)
    except Exception as exc:
        log.warning("one red: Sahi candles for %s refused: %s", stoken, str(exc)[:80])
        return hit[1] if hit else None
    rows = frame_rows(df)
    out = candles(rows, today, tf)
    _why(f"Sahi {stoken}: {len(df)} rows from the API, {len(out)} candles today" + (f" ({rows[0][0]} .. {rows[-1][0]})" if rows else ""))
    _SAHI_CACHE[key] = (time.monotonic(), out)
    if len(_SAHI_CACHE) > 50:
        _SAHI_CACHE.pop(next(iter(_SAHI_CACHE)))
    return out


_ANGEL_CACHE: dict[tuple, tuple[float, list]] = {}
ANGEL_REFRESH_SECONDS = 120          # Angel One's candle API is shared with every strategy (and refuses often): the day's history is asked rarely


async def angel_candles(angel, token: str, tf: int, today: dt.date, exch: str = "NFO") -> list[dict] | None:
    """The call's candles from Angel One's candle API (for a person whose data source is Angel One), through the engine's shared, throttled
    candle queue, at most every ANGEL_REFRESH_SECONDS per call; the live ticks keep the newest candle moving in between."""
    if angel is None:
        return None
    key = (str(token), tf)
    hit = _ANGEL_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < ANGEL_REFRESH_SECONDS:
        return hit[1]
    try:
        df = await angel._candles(exch, str(token), INTERVALS.get(tf, "THREE_MINUTE"), 1, include_partial=True)
    except Exception as exc:
        _why(f"Angel One candles for {token} refused: {str(exc)[:60]}")
        if hit:
            _ANGEL_CACHE[key] = (time.monotonic() - ANGEL_REFRESH_SECONDS + 30, hit[1])     # try again in 30 s
            return hit[1]
        _ANGEL_CACHE[key] = (time.monotonic() - ANGEL_REFRESH_SECONDS + 30, [])
        return None
    rows = frame_rows(df)
    out = candles(rows, today, tf)
    _why(f"Angel One {token}: {len(out)} candles today")
    _ANGEL_CACHE[key] = (time.monotonic(), out)
    if len(_ANGEL_CACHE) > 50:
        _ANGEL_CACHE.pop(next(iter(_ANGEL_CACHE)))
    return out


def merge_live(base: list[dict], live: list[dict], ltp: float | None) -> list[dict]:
    """The day's candles (Sahi) with the live ticks laid over the newest ones: a tick-built candle at or after Sahi's last one replaces it /
    is added, and the last traded price moves the last candle at once (owner: "turant chart par price aani chahiye")."""
    out = {c["time"]: dict(c) for c in base}
    last = max(out) if out else None
    for c in live:
        if last is None or c["time"] >= last:
            prev = out.get(c["time"])
            out[c["time"]] = ({**c, "open": prev["open"], "high": max(prev["high"], c["high"]), "low": min(prev["low"], c["low"])} if prev else dict(c))
    rows = [out[k] for k in sorted(out)]
    if rows and ltp:
        r = rows[-1]
        r["close"], r["high"], r["low"] = ltp, max(r["high"], ltp), min(r["low"], ltp)
    return rows


# ------------------------------------------------------------------------------------------------------------------ view
def chart_call(u: dict, runner: Runner | None) -> dict | None:
    p = u.get("position")
    if p:
        return {k: p[k] for k in ("symbol", "strike", "expiry", "token")}
    if runner is not None and runner.atm_now:
        return {k: runner.atm_now[k] for k in ("symbol", "strike", "expiry", "token")}
    return None


def chart(u: dict, runner: Runner | None, today: dt.date, tf: int, watch: dict | None = None) -> dict:
    """The call to chart: the person's open call, else today's ATM call. Candles come from the live ticks since the call was subscribed
    (the ATM is kept subscribed all day; after an app restart the chart starts again from the restart)."""
    p = u.get("position")
    w = watch or ((runner.watch_now or runner.atm_now) if runner is not None else None)     # watch: the call of a 5 / 15-minute book
    c = ({k: p[k] for k in ("symbol", "strike", "expiry", "token")} if p else
         ({k: w[k] for k in ("symbol", "strike", "expiry", "token")} if runner is not None and w else None))
    if c is None or runner is None:
        return {"call": None, "candles": [], "entry": None}
    data = candles(runner.feed.builder.minutes(c["token"]), today, tf)
    return {"call": c, "candles": data, "entry": p["entry"] if p else None, "ltp": runner.ltp(c["token"]), "held": bool(p),
            "lots": p["lots"] if p else None, "qty": p["qty"] if p else None}


def nifty_lines(st: dict, u: dict, today: dt.date) -> list[dict]:
    """The lines drawn on the NIFTY chart: the open trade's entry, its stop (as it trails) and the next level; else the setup's BUY-above,
    stop and 1:1 (owner, 18 Dec 2026: "dikhna bhi chahiye stop loss ki line or kitne lots liya hai")."""
    p = u.get("position")
    if p and is_option(p):
        return [{"price": p["nifty_entry"], "title": f"BUY {p['lots']} lots (NIFTY then)", "color": "#2563eb"}] if p.get("nifty_entry") else []
    if p:
        lv = p.get("level") or 0
        return [{"price": p["nifty_entry"], "title": f"BUY {p['lots']} lots ({p['qty']})", "color": "#2563eb"},
                {"price": p["stop"], "title": f"SL{' ' + rr_text(lv) + ' locked' if lv else ''}", "color": "#d02d3c"},
                {"price": p["target"], "title": rr_text(lv + 1), "color": "#0a8a58"}]
    return []                                              # setups are on the call's premium chart now (call_lines)


def call_lines(st: dict, u: dict, ltp: float | None, today: dt.date, sig: dict | None = None) -> list[dict]:
    """The same lines on the call's own chart, in premium (owner, 18 Dec 2026: "option chart me entry chahiye ... usme stop loss or target
    ana chahiye"). The rules run on NIFTY, so the call's stop and level are estimates: premium = entry +/- DELTA x NIFTY points (marked ~)."""
    p = u.get("position")
    if p and is_option(p):
        lv = p.get("level") or 0
        return [{"price": p["entry"], "title": f"BUY {p['lots']} lots ({p['qty']})", "color": "#2563eb"},
                {"price": p["stop"], "title": f"SL{' ' + rr_text(lv) + ' locked' if lv else ''}", "color": "#d02d3c"},
                {"price": p["target"], "title": rr_text(lv + 1), "color": "#0a8a58"}]
    if p:
        lv = p.get("level") or 0
        at = lambda n: round(max(p["entry"] + DELTA * (n - p["nifty_entry"]), 0.05), 2)
        return [{"price": p["entry"], "title": f"BUY {p['lots']} lots ({p['qty']})", "color": "#2563eb"},
                {"price": at(p["stop"]), "title": f"SL ~{' ' + rr_text(lv) + ' locked' if lv else ''}", "color": "#d02d3c"},
                {"price": at(p["target"]), "title": f"{rr_text(lv + 1)} ~", "color": "#0a8a58"}]
    sig = sig if sig is not None else (st.get("signal") or {})            # sig: the setup state of the timeframe charted
    s = sig.get("setup") if sig.get("day") == today.isoformat() else None
    if s:
        r = s["high"] - s["low"]
        return [{"price": s["high"], "title": "BUY above", "color": "#2563eb"}, {"price": s["low"], "title": "SL", "color": "#d02d3c"},
                {"price": round(s["high"] + RR * r, 2), "title": rr_text(1), "color": "#0a8a58"}]
    return []


def compare(st: dict, uid: str, runner: Runner | None, today: dt.date) -> dict:
    """The 3 / 5 / 15-minute books side by side, from the day the comparison started: trades, wins, P&L before and after estimated costs,
    the setup waiting and the open trade now, and each one's trades (owner, 19 Dec 2026: "end of the month pata chalega kaise result deta hai")."""
    since = st.get("compare_from") or today.isoformat()
    rows = []
    for tf in TIMEFRAMES + (FRESH,):                       # FRESH: the 10★ book (24 Dec 2026), its own row
        sig, b = signal_of(st, tf), book(st, uid, tf)
        live = sig.get("day") == today.isoformat()
        tr = [t for t in b.get("trades", []) if t["entered"][:10] >= since]
        cost = [est_costs(t["entry"], t["exit"], t["qty"]) for t in tr]
        gross = sum(t["pnl"] for t in tr)
        ch, sl = sum(c["charges"] for c in cost), sum(c["slippage"] for c in cost)
        p = b.get("position")
        ltp = runner.ltp(p["token"]) if (p and runner is not None) else None
        s = sig.get("setup") if live else None
        greens = (len(sig.get("run") or []) if tf == FRESH else sig.get("greens", 0)) if live else 0
        row = {"tf": tf, "count": len(tr), "wins": sum(1 for t in tr if t["pnl"] > 0), "gross": round(gross, 2), "charges": round(ch, 2),
               "slippage": round(sl, 2), "net": round(gross - ch - sl, 2), "greens": greens,
               "watch": (sig.get("watch") or {}).get("symbol") if live else None,
               "setup": {"t": s["t"], "high": s["high"], "low": s["low"]} if s else None,
               "position": ({**{k: p.get(k) for k in ("entered", "symbol", "entry", "stop", "target", "lots", "qty", "lock", "next")}, "ltp": ltp,
                             "open_pnl": round((ltp - p["entry"]) * p["qty"], 2) if ltp else None} if p else None),
               "trades": [{**t, **est_costs(t["entry"], t["exit"], t["qty"])} for t in tr[:200]]}
        if tf == FRESH:                                    # what the 10★ rules read now: ADX, the 10 EMA, a candidate whose volume is checked
            fx = getattr(runner, "_fx", None) if runner is not None else None
            fx = fx if fx and fx.get("day") == today else {}
            w = sig.get("pending") if live else None
            row["fresh"] = {"adx": fx.get("adx"), "ema": fx.get("ema"), "vol_x": s.get("vol_x") if s else None, "red_adx": s.get("adx") if s else None,
                            "pending": {k: w[k] for k in ("t", "high", "low", "adx")} if w else None,
                            "nifty_entry": p.get("nifty_entry") if p else None, "why": fx.get("why"),
                            "log": (sig.get("log") or [])[:30], "book_log": (b.get("log") or [])[:30]}
        rows.append(row)
    return {"since": since, "rows": rows}


def fresh_nifty_lines(sig: dict, u: dict, runner: Runner | None, today: dt.date) -> list[dict]:
    """The 10★ lines on NIFTY's 3-minute chart: the open trade's NIFTY entry and its stop (the red low), else the armed setup's close-above
    level and stop (or a candidate's, while its volume is checked); and the 10 EMA, the exit line."""
    fx = getattr(runner, "_fx", None) if runner is not None else None
    ema = fx.get("ema") if fx and fx.get("day") == today else None
    p = u.get("position")
    out: list[dict] = []
    if p:
        out += [{"price": p["nifty_entry"], "title": f"BUY {p['lots']} lots (NIFTY then)", "color": "#2563eb"},
                {"price": p["stop"], "title": "SL (red low)", "color": "#d02d3c"}]
    elif sig.get("day") == today.isoformat() and (sig.get("setup") or sig.get("pending")):
        s = sig.get("setup") or sig.get("pending")
        out += [{"price": s["high"], "title": "BUY on a close above" if sig.get("setup") else "red high (volume check)", "color": "#2563eb"},
                {"price": s["low"], "title": "SL", "color": "#d02d3c"}]
    if ema:
        out.append({"price": ema, "title": "10 EMA (exit below)" if p else "10 EMA", "color": "#b45309"})
    return out


def fresh_call_lines(u: dict) -> list[dict]:
    """The 10★ trade on its call's chart: the buy, and the stop estimated in premium (entry - DELTA x the NIFTY points to the red low, ~)."""
    p = u.get("position")
    if not p:
        return []
    sl = round(max(p["entry"] - DELTA * ((p.get("nifty_entry") or p["stop"]) - p["stop"]), 0.05), 2)
    return [{"price": p["entry"], "title": f"BUY {p['lots']} lots ({p['qty']})", "color": "#2563eb"},
            {"price": sl, "title": "SL ~ (NIFTY red low)", "color": "#d02d3c"}]


def view(st: dict, u: dict, runner: Runner | None, today: dt.date) -> dict:
    sig = st.get("signal") or {}
    price = runner.ltp() if runner is not None else None
    lot = runner.lot_size if runner is not None else DEFAULT_LOT
    atm = (runner.watch_now or runner.atm_now) if runner is not None else None
    setup = sig.get("setup") if sig.get("day") == today.isoformat() else None
    plan = {**setup, **sizing(u["capital"], u["risk_pct"], setup["high"], setup["low"], lot, setup["high"], delta=1.0)} if setup else None
    if plan is not None and atm:
        plan["call"] = {**{k: atm[k] for k in ("symbol", "strike", "expiry")}, "ltp": runner.ltp(atm["token"])}
    p = u.get("position")
    pos = None
    if p:
        opt = runner.ltp(p["token"]) if runner is not None else None
        pos = {**p, "ltp": opt, "nifty": price, "open_pnl": round((opt - p["entry"]) * p["qty"], 2) if opt else None}
    trades = u.get("trades", [])
    return {"enabled": u.get("enabled", False), "capital": u["capital"], "risk_pct": u["risk_pct"], "lot_size": lot, "nifty": price,
            "greens": sig.get("greens", 0) if sig.get("day") == today.isoformat() else 0, "setup": plan, "position": pos,
            "trades": trades[:200], "booked": round(sum(t["pnl"] for t in trades), 2), "wins": sum(1 for t in trades if t["pnl"] > 0), "count": len(trades),
            "signal_log": (sig.get("log") or [])[:60], "log": u.get("log", [])[:100],
            "rules": {"min_greens": MIN_GREENS, "rr": RR, "last_entry": LAST_ENTRY.strftime("%H:%M"), "exit_at": EXIT_AT.strftime("%H:%M"), "delta": 1.0,
                      "fresh": {"tf": FRESH_TF, "greens": FRESH_GREENS, "adx_n": ADX_N, "adx_max": ADX_MAX, "vol_mult": VOL_MULT, "vol_base": VOL_BASE,
                                "ema": EMA_N, "delta": DELTA}},
            "watch": (sig.get("watch") or {}).get("symbol") if sig.get("day") == today.isoformat() else None}
