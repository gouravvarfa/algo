"""Weekly Hedge (owner, 16 Dec 2026): a NIFTY weekly option-selling system with support / resistance lines each person draws by hand.

Rules (as the owner decided them; the weekly cycle as changed on 16 Dec 2026)
  * Every weekly expiry day (Tuesday; Monday when Tuesday is a holiday) at 09:30 (the close of the first 15-minute candle): the whole
    position is squared off at live prices and the new one is entered at once. One position at a time.
  * Which expiries (the expiring contract itself is never used): India VIX below 15 -> SELL in the week after (about 14 days) and the
    HEDGE in the current week (the next expiry, about 7 days); VIX 15 or above -> sell and hedge both in the current week.
    The hedge therefore never outlives the position: everything is closed on the morning the hedge expires.
  * Both sides: SELL the OTM option priced closest to Rs 15.5; BUY a hedge priced closest to Rs 4 (Rs 3-5) at the sold strike or
    further out (strictly further when both are the same expiry), call and put.
  * Lines: each person draws any number of lines on the daily / weekly chart and drags them. The SYSTEM also draws lines (owner,
    22 Dec 2026): 3 resistances + 3 supports on the daily and on the weekly chart (auto_levels: the research recipe), worked out at the
    entry and kept for the week; and on the entry day the nearest 15-minute resistance above / support below, if one formed that day,
    kept for the week too. A 15-minute close beyond ANY of these lines (the person's or the system's) is a break.
  * A 15-minute candle CLOSING below a line (support broken): the put side is closed; the call side is closed and a fresh Rs 15.5 call
    + Rs 4 hedge is sold (same expiry). Closing above a line (resistance broken): the call side is closed; the put side is closed and a
    fresh Rs 15.5 put + Rs 4 hedge is sold. Every further break does the same. There is no stop-loss: only the lines move the position.
  * The weekly roll keeps the week's direction (owner, 18 Dec 2026: "jis side market hai uss side karna hai ... tuesday ko call hi sqaure off
    karenge koi nayi non directional entry nhi banayenge", option b): a week that ended with both sides open enters both sides again; a week
    in which a line was broken (only the rolled side open) enters ONLY that side in the new week. A one-side week in which no line breaks
    goes back to both sides (non-directional) at the next weekly roll (owner, 19 Dec 2026: "agar one side entry hai or agle weekly tak wah
    hata nhi toh hmm non directional banayenge"): the choice is made by that week's own breaks.
  * Size: the most lots whose worst case on one side (hedge distance, at least 100 points, minus the credit, times the lot) stays within
    2% of the capital.

PAPER ONLY: fills are the live tick price of each leg; nothing here sends an order to any broker.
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

STATE_PATH = Path("data/hedge/state.json")
SYMBOL = "NIFTY"
NIFTY_TOKEN = "99926000"
VIX_TOKEN = "99926017"
SELL_TARGET, HEDGE_TARGET = 15.5, 4.0
SELL_BAND, HEDGE_BAND = (8.0, 30.0), (1.0, 9.0)     # a pick outside these is refused (a broken chain), never forced
VIX_CUT = 15.0
RISK_SHARE = 0.02                    # kept for old screens; the size is LOTS_PER_CRORE below
DEFAULT_CAPITAL = 10_000_000
LOTS_PER_CRORE = 67                  # the owner's rule (21 Dec 2026, "The 2%" slide): Rs 1 cr sells 67 lots (4,355 qty of NIFTY)
MONTH_TARGET = 0.02                  # ... and the target is 2 % a month: Rs 2 lakh on Rs 1 cr = 46 points a month = about 12 points a week
MAX_LOTS = 67
SESSION_OPEN, SESSION_CLOSE = dt.time(9, 15), dt.time(15, 30)
ENTRY_BAR = dt.time(9, 30)
LAST_ENTRY = dt.time(15, 0)          # an entry missed at 09:30 (app restarted) is still taken until 15:00 that day
CLOSE_BAR = dt.time(15, 20)          # owner, 30 Dec 2026: the WHOLE position is squared off near here on the trading day BEFORE an event / result day
MIN_WIDTH = 100.0                    # points: the sizing never treats a hedge closer than this as a cap (a calendar hedge can sit at the sold strike)
MAX_LINES = 40
POLL_SECONDS = 3.0
# one-time (owner, 22 Dec 2026: "pehle user ki call 15 ke paas shift kardo"): this position's call, sold at Rs 10 by the 14:23 catch-up roll
# while the chain lacked prices, is closed and sold again near Rs 15.5 once a Rs 14-17 call is in the live chain
REPICK = {"58f60c014b": "CE"}
REPICK_BAND = (14.0, 17.0)


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
def choose_expiries(expiries: list[dt.date], today: dt.date, vix: float) -> tuple[dt.date, dt.date] | None:
    """(sell expiry, hedge expiry): VIX below 15 -> sell the week after, hedge the current week; else both the current week.
    'Current' is the next expiry after today (the contract expiring today is never used)."""
    fut = sorted(e for e in expiries if e > today)
    if not fut:
        return None
    if vix < VIX_CUT:
        return (fut[1], fut[0]) if len(fut) > 1 else None
    return fut[0], fut[0]


def pick_legs(rows: list[dict], spot: float, opt: str, hedge_rows: list[dict] | None = None) -> tuple[dict, dict] | None:
    """rows: [{strike, ltp, token}] of ONE option type (the sell expiry). Sell = OTM priced closest to Rs 15.5. Hedge (from hedge_rows,
    another expiry, else the same rows) = priced closest to Rs 4 at the sold strike or further out (strictly further in the same expiry)."""
    otm = [r for r in rows if r.get("ltp") and ((r["strike"] > spot) if opt == "CE" else (r["strike"] < spot))]
    if not otm:
        return None
    sell = min(otm, key=lambda r: (abs(r["ltp"] - SELL_TARGET), abs(r["strike"] - spot)))
    if not SELL_BAND[0] <= sell["ltp"] <= SELL_BAND[1]:
        return None
    same = hedge_rows is None
    pool = [r for r in (rows if same else hedge_rows) if r.get("ltp")]
    if same:
        far = [r for r in pool if (r["strike"] > sell["strike"] if opt == "CE" else r["strike"] < sell["strike"])]
    else:
        far = [r for r in pool if (r["strike"] >= sell["strike"] if opt == "CE" else r["strike"] <= sell["strike"])]
    if not far:
        return None
    hedge = min(far, key=lambda r: (abs(r["ltp"] - HEDGE_TARGET), abs(r["strike"] - sell["strike"])))
    if not HEDGE_BAND[0] <= hedge["ltp"] <= HEDGE_BAND[1]:
        return None
    return sell, hedge


def crossed(prev: float | None, close: float, lines: list[float]) -> str | None:
    """'support' when the candle closed below a line the previous close was on or above; 'resistance' the other way; else None."""
    if prev is None:
        return None
    if any(prev >= x > close for x in lines):
        return "support"
    if any(prev <= x < close for x in lines):
        return "resistance"
    return None


def auto_levels(o, h, l, c, sw: int, half_life: float, n_each: int = 3, max_dist_atr: float = 6.0) -> list[dict]:
    """The research recipe (22 Dec 2026) for one timeframe's support / resistance LINES, as arrays of open/high/low/close:
    swing highs / lows (sw bars a side), each weighed by recency (half-life in bars; Chung & Bellotti 2021: bounce odds fall with the
    time since the last bounce) x reaction (how far price went away, in ATR, 0.3-3); a level = a peak of the weighted density of the pivot
    prices (bandwidth 0.25 ATR) with 2+ pivots within 0.5 ATR (more earlier bounces -> more likely again); the line snaps to a round
    100 / 50 within 0.25 ATR (Osler 2003: orders cluster at round numbers). n_each resistances above the last close, n_each supports
    below, within max_dist_atr ATR of it (a line further away does not matter to a week), at least 1 ATR apart, best score first."""
    import numpy as np
    o, h, l, c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
    n = len(c)
    if n < 2 * sw + 15:
        return []
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    atr = np.r_[np.full(14, tr[:14].mean()), np.convolve(tr, np.ones(14) / 14, "valid")]
    a = float(atr[-1])
    piv = []
    for i in range(sw, n - sw):
        for v, high in ((h[i], True), (l[i], False)):
            w = (h if high else l)[i - sw:i + sw + 1]
            if v != (w.max() if high else w.min()):
                continue
            j = slice(i + 1, min(n, i + 3 * sw + 1))
            away = (v - l[j].min()) if high else (h[j].max() - v)
            piv.append((float(v), i, 0.5 ** ((n - 1 - i) / half_life) * min(3.0, max(0.3, away / atr[i]))))
    if not piv:
        return []
    p = np.array([x[0] for x in piv]); wt = np.array([x[2] for x in piv])
    grid = np.arange(l.min() - a, h.max() + a, a / 20)
    dens = (wt[None, :] * np.exp(-0.5 * ((grid[:, None] - p[None, :]) / (0.25 * a)) ** 2)).sum(axis=1)
    found = []
    for k in range(1, len(grid) - 1):
        if not (dens[k] >= dens[k - 1] and dens[k] > dens[k + 1]):
            continue
        near = [x for x in piv if abs(x[0] - grid[k]) <= 0.5 * a]
        if len(near) < 2:
            continue
        line = float(grid[k])
        for step in (100, 50):
            r = round(line / step) * step
            if abs(r - line) <= 0.25 * a:
                line = float(r); break
        found.append({"price": round(line, 2), "score": float(dens[k]) + (0.5 if line % 50 == 0 else 0), "touches": len(near),
                      "last": max(x[1] for x in near)})
    out = []
    found = [x for x in found if abs(x["price"] - c[-1]) <= max_dist_atr * a]
    for kind, side in (("R", [x for x in found if x["price"] > c[-1]]), ("S", [x for x in found if x["price"] < c[-1]])):
        pick: list[dict] = []
        for x in sorted(side, key=lambda x: -x["score"]):
            if all(abs(x["price"] - y["price"]) >= a for y in pick):
                pick.append(x)
            if len(pick) == n_each:
                break
        out += [{**x, "kind": kind, "rank": i + 1, "score": round(x["score"], 2)} for i, x in enumerate(pick)]
    return out


def system_lines(daily: list[tuple]) -> list[dict]:
    """The system's daily and weekly lines from daily NIFTY candles (date, open, high, low, close), before today: 3 resistances and 3
    supports on each chart; a daily line within 0.5 daily ATR of a weekly one is left out (the weekly one is kept)."""
    if len(daily) < 60:
        return []
    import pandas as pd
    df = pd.DataFrame(daily, columns=["d", "o", "h", "l", "c"]).set_index("d")
    df.index = pd.to_datetime(df.index)
    wk = df.resample("W-FRI").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna()
    dl = auto_levels(df.o, df.h, df.l, df.c, 5, 120)
    wl = auto_levels(wk.o, wk.h, wk.l, wk.c, 3, 26)
    tr = (df.h - df.l).tail(14).mean()
    out = [{"id": f"auto-W-{x['kind']}{x['rank']}", "price": x["price"], "tf": "W", "auto": True, "kind": x["kind"], "touches": x["touches"]} for x in wl]
    for x in dl:
        if all(abs(x["price"] - y["price"]) > 0.5 * tr for y in out):
            out.append({"id": f"auto-D-{x['kind']}{x['rank']}", "price": x["price"], "tf": "D", "auto": True, "kind": x["kind"], "touches": x["touches"]})
    return sorted(out, key=lambda x: -x["price"])


M15_AWAY = 30.0                      # points: a 15-minute turn counts when price went at least this far away from it


def touched_15m(bars15: list[tuple], price: float, sw: int = 2, away: float = M15_AWAY) -> dict:
    """The single MOST-TOUCHED 15-minute support / resistance (owner, 29 Dec 2026: "jo sabse jada touch point hai wahi wala 15 minute
    karna hai ... har 15 minute nhi, warna har tutne ke bad square hojayega"): not every 15-minute level, only the strongest, so a weak
    nearby level never rolls the week on noise. From 15-minute candles (t, open, high, low, close), a turn is a swing high above (swing low
    below) `sw` candles each side from which price then ran `away` points; turns within ~0.4 ATR are ONE level and its touches are how many
    turns it holds; returns the most-touched resistance above `price` and the most-touched support below it ({price, touches}), the nearer
    of two equal-touch levels. None when the window is too short or no level qualifies."""
    H = [float(b[2]) for b in bars15]; L = [float(b[3]) for b in bars15]; C = [float(b[4]) for b in bars15]
    n = len(C)
    if n < 2 * sw + 5:
        return {"R": None, "S": None}
    trs = [max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1])) for i in range(1, n)]
    atr = sum(trs[-14:]) / min(14, len(trs))
    tol = max(10.0, 0.4 * atr)                       # two turns this close are the same level
    highs: list[float] = []; lows: list[float] = []
    for i in range(sw, n - sw):
        fwd_l = L[i + 1:i + 1 + 2 * sw]; fwd_h = H[i + 1:i + 1 + 2 * sw]
        if H[i] > max(H[i - sw:i] + H[i + 1:i + sw + 1]) and (H[i] - min(fwd_l or [H[i]])) >= away:
            highs.append(H[i])
        if L[i] < min(L[i - sw:i] + L[i + 1:i + sw + 1]) and (max(fwd_h or [L[i]]) - L[i]) >= away:
            lows.append(L[i])

    def best(pivots: list[float], above: bool) -> dict | None:
        picked = None
        for p in [x for x in pivots if (x > price) == above]:
            near = [q for q in pivots if abs(q - p) <= tol]
            lvl = {"price": round(sum(near) / len(near), 2), "touches": len(near)}
            if picked is None or lvl["touches"] > picked["touches"] or (
                    lvl["touches"] == picked["touches"] and abs(lvl["price"] - price) < abs(picked["price"] - price)):
                picked = lvl
        return picked

    return {"R": best(highs, True), "S": best(lows, False)}


def all_lines(u: dict, pos: dict | None) -> list[float]:
    """Every line a 15-minute close is checked against: the person's own, the system's daily / weekly ones and the entry day's 15-minute ones."""
    out = [x["price"] for x in u.get("lines", [])]
    if pos:
        out += [x["price"] for x in pos.get("auto_lines", [])] + [x["price"] for x in pos.get("m15_lines", [])]
    return out


def plan(event: str) -> tuple[str, str]:
    """(side closed for good, side rolled): support broken -> put out, call rolled; resistance broken -> call out, put rolled."""
    return ("PE", "CE") if event == "support" else ("CE", "PE")


def is_event_day(st: dict, day: dt.date) -> bool:
    """Owner (Malkansview rule 1, "Don't trade on event and result days"; mechanics set 30 Dec 2026): the Weekly Hedge stays FLAT across an
    event / result day (RBI, Fed, Budget, big results). The whole position is squared off near 15:20 on the trading day BEFORE the event
    (see CLOSE_BAR), nothing is held or rolled on the event day itself, and a fresh week is entered at 09:30 on the first trading day AFTER it
    (so an event on the Tuesday expiry starts the new week on Wednesday). The owner keeps the ISO 'YYYY-MM-DD' dates in the state; the market
    stays open and every other strategy is untouched."""
    return day.isoformat() in (st.get("event_days") or [])


def lots_for(capital: float, lot_size: int, sides: list[tuple[dict, dict]]) -> int:
    """The owner's rule (21 Dec 2026): 67 lots for every Rs 1 crore of capital, whatever the strikes (`lot_size`, `sides` kept for the callers)."""
    return max(1, math.floor(capital / 10_000_000 * LOTS_PER_CRORE))


def month_view(u: dict, capital: float, open_total: float, today: dt.date) -> dict:
    """This month against the 2 % target: weeks closed this month plus the open week."""
    ym = today.strftime("%Y-%m")
    booked = sum(c.get("realized") or 0.0 for c in u.get("cycles", []) if str(c.get("closed", ""))[:7] == ym)
    return {"month": ym, "target": round(capital * MONTH_TARGET, 2), "booked": round(booked, 2), "pnl": round(booked + open_total, 2),
            "points_month": round(capital * MONTH_TARGET / (capital / 10_000_000 * LOTS_PER_CRORE * 65), 1)}


def bar_closes(minutes: list[tuple], day: dt.date) -> dict[dt.datetime, float]:
    """15-minute candle closes of one session from 1-minute bars (t, o, h, l, c): boundary time -> the last minute's close before it."""
    out: dict[dt.datetime, float] = {}
    for m in minutes:
        t = m[0].replace(tzinfo=None) if m[0].tzinfo else m[0]
        if t.date() != day or not (SESSION_OPEN <= t.time() < SESSION_CLOSE):
            continue
        mins = (t.hour * 60 + t.minute) - (9 * 60 + 15)
        b = dt.datetime.combine(day, dt.time(9, 15)) + dt.timedelta(minutes=(mins // 15 + 1) * 15)
        out[b] = m[4]
    return out


FIRST_BAR = dt.time(9, 30)          # the close of the day's first 15-minute candle


def _naive_t(t):
    return t.replace(tzinfo=None) if getattr(t, "tzinfo", None) else t


def candle_ohl(minutes: list[tuple], end: dt.datetime) -> tuple[float, float, float] | None:
    """(open, high, low) of the 15-minute candle that closes at `end`, from 1-minute bars (t, o, h, l, c)."""
    rows = [m for m in minutes if end - dt.timedelta(minutes=15) <= _naive_t(m[0]) < end]
    if not rows:
        return None
    rows.sort(key=lambda m: _naive_t(m[0]))
    return float(rows[0][1]), max(float(m[2]) for m in rows), min(float(m[3]) for m in rows)


def first_beyond(minutes: list[tuple], after: dt.datetime, trigger: float, event: str) -> tuple[dt.datetime, float] | None:
    """The first minute from `after` (same day) that trades below `trigger` (support) / above it (resistance): (its time, the trigger price)."""
    for m in sorted(minutes, key=lambda m: _naive_t(m[0])):
        t = _naive_t(m[0])
        if t < after or t.date() != after.date():
            continue
        if (float(m[3]) < trigger) if event == "support" else (float(m[2]) > trigger):
            return t + dt.timedelta(minutes=1), float(trigger)
    return None


def side_pnl(leg_pair: dict, prices: dict) -> float | None:
    """Rupee P&L of one open side at the given prices {token: ltp}."""
    s, h = leg_pair["sell"], leg_pair["hedge"]
    ps, ph = prices.get(s["token"]), prices.get(h["token"])
    if ps is None or ph is None:
        return None
    return ((s["price"] - ps) - (h["price"] - ph)) * leg_pair["qty"]


# ------------------------------------------------------------------------------------------------------------------ costs
def est_costs(entry: float, exit_: float, qty: int) -> dict:
    """Estimated round-trip cost of ONE option leg — the same model the backtests and Channel Break use (owner is cost-sensitive): STT 0.1 %
    of the sell, exchange 0.03503 %, Rs 40 brokerage, GST 18 %, stamp 0.003 % on the buy; slippage 1 point a leg. `entry` = the buy price, `exit_` = the sell price."""
    ex = 0.0003503 * (entry + exit_) * qty
    charges = 0.001 * exit_ * qty + ex + 40 + 0.18 * (ex + 40) + 0.00003 * entry * qty
    return {"charges": round(charges, 2), "slippage": round(1.0 * qty, 2)}


def side_cost(sell_entry: float, sell_exit: float, hedge_entry: float, hedge_exit: float, qty: int) -> dict:
    """Round-trip cost of one side: the sold option (sold at entry, bought back at exit) plus the hedge (bought at entry, sold at exit)."""
    c1 = est_costs(sell_exit, sell_entry, qty)      # the sold option: BUY it back (entry) at sell_exit, it was SOLD (exit_) at sell_entry
    c2 = est_costs(hedge_entry, hedge_exit, qty)    # the hedge: BOUGHT at hedge_entry, SOLD at hedge_exit
    return {"charges": round(c1["charges"] + c2["charges"], 2), "slippage": round(c1["slippage"] + c2["slippage"], 2)}


def leg_cost(leg: dict) -> dict:
    """Round-trip cost of a closed-side record (from a position's `closed_legs` / a cycle's `legs`): its entry fills and the exit it closed at."""
    return side_cost(leg["sell"]["price"], leg.get("exit_sell", leg["sell"]["price"]),
                     leg["hedge"]["price"], leg.get("exit_hedge", leg["hedge"]["price"]), leg.get("qty") or 0)


def costs_sum(legs: list) -> dict:
    """Total round-trip cost of a list of closed-side records."""
    return {"charges": round(sum(leg_cost(l)["charges"] for l in legs), 2),
            "slippage": round(sum(leg_cost(l)["slippage"] for l in legs), 2)}


def cycles_cost(cycles: list) -> dict:
    """Total round-trip cost across whole cycles (each cycle keeps its closed sides in `legs`)."""
    return costs_sum([l for c in cycles for l in (c.get("legs") or [])])


# ------------------------------------------------------------------------------------------------------------------ state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"users": {}, "log": []}


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(STATE_PATH)


def user_state(st: dict, uid: str) -> dict:
    u = st.setdefault("users", {}).setdefault(uid, {})
    u.setdefault("enabled", False)
    u.setdefault("capital", DEFAULT_CAPITAL)
    u.setdefault("lines", [])
    u.setdefault("position", None)
    u.setdefault("cycles", [])
    u.setdefault("log", [])
    return u


def note(u: dict, msg: str, now: dt.datetime) -> None:
    if u["log"] and u["log"][0]["msg"] == msg:
        return                                       # a wait repeated every poll is written once
    u["log"].insert(0, {"t": now.strftime("%Y-%m-%d %H:%M:%S"), "msg": msg})
    del u["log"][300:]


def set_lines(u: dict, lines: list[dict], now: dt.datetime) -> None:
    clean = []
    for x in lines[:MAX_LINES]:
        try:
            p = round(float(x["price"]), 2)
        except (KeyError, TypeError, ValueError):
            continue
        if not 1000 < p < 200000:
            continue
        clean.append({"id": str(x.get("id") or uuid.uuid4().hex[:8]), "price": p, "tf": "W" if x.get("tf") == "W" else "D"})
    u["lines"] = clean                   # a line drawn / dragged is no longer written to the log (owner, 22 Dec 2026: "jo log hai unhe hatado")


def set_event_days(st: dict, dates: list) -> list[str]:
    """Owner rule 1: store the market-wide event / result days (ISO 'YYYY-MM-DD') on which the Weekly Hedge takes no new entry and no roll.
    Returns the clean, de-duplicated, sorted list; a value that is not a date is dropped (the list is short and picked from a date field)."""
    clean = []
    for d in dates[:200]:
        try:
            clean.append(dt.date.fromisoformat(str(d)[:10]).isoformat())
        except (ValueError, TypeError):
            continue
    clean = sorted(set(clean))
    st["event_days"] = clean
    return clean


def _auto_flat(st: dict) -> dict:
    """The auto event sources flattened (macro first, then results); a day that carries both reads 'macro · results'."""
    flat: dict[str, str] = {}
    auto = st.get("events_auto") or {}
    if isinstance(auto, dict):
        for src in ("macro", "results"):
            for d, l in (auto.get(src) or {}).items():
                flat[d] = f"{flat[d]} · {l}" if d in flat else l
    return flat


def recompute_events(st: dict, today: dt.date) -> None:
    """Rebuild the effective event days + labels (owner, 30 Dec 2026) from the auto sources, the owner's manual adds and the dates he removed
    (suppressed). Dates more than 45 days past are dropped so the stored list stays small; the gating only ever looks at today / the next day."""
    supp = set(st.get("events_suppressed") or [])
    labels: dict[str, str] = {}
    for d, l in _auto_flat(st).items():
        if d not in supp:
            labels[d] = l
    for d, l in (st.get("events_manual") or {}).items():
        labels.setdefault(d, l)
    cut = (today - dt.timedelta(days=45)).isoformat()
    labels = {d: l for d, l in labels.items() if d >= cut}
    st["event_days"] = sorted(labels)
    st["event_labels"] = labels


def add_manual_event(st: dict, date: str, today: dt.date, label: str = "Added by you") -> None:
    """The owner adds a date by hand: kept as a manual event (and un-suppressed if he had removed it before)."""
    d = dt.date.fromisoformat(str(date)[:10]).isoformat()
    st.setdefault("events_manual", {})[d] = label
    supp = st.get("events_suppressed") or []
    if d in supp:
        supp.remove(d)
        st["events_suppressed"] = supp
    recompute_events(st, today)


def remove_event(st: dict, date: str, today: dt.date) -> None:
    """The owner removes a date: dropped from the manual list, and if it is an auto date it is suppressed so the nightly refresh does not re-add it."""
    d = str(date)[:10]
    man = st.get("events_manual") or {}
    if d in man:
        del man[d]
        st["events_manual"] = man
    if d in _auto_flat(st):
        supp = st.setdefault("events_suppressed", [])
        if d not in supp:
            supp.append(d)
    recompute_events(st, today)


def next_trading_day(day: dt.date, is_closed) -> dt.date:
    """The first weekday after `day` the market does not close (weekends and the calendar's holidays skipped); `is_closed(date) -> bool`."""
    d = day + dt.timedelta(days=1)
    for _ in range(14):
        if d.weekday() < 5 and not is_closed(d):
            return d
        d += dt.timedelta(days=1)
    return d


def event_notice(event_days: list, today: dt.date, next_td, labels: dict | None = None) -> dict:
    """The Weekly Hedge page's event banner (owner, 30 Dec 2026): whether today IS an event / result day (flat, no trade), or the trading day
    BEFORE one (the whole position is squared off near CLOSE_BAR today), the next event date, and when trading resumes (09:30 the trading day
    after the event). `next_td(date) -> date` is the next-trading-day function."""
    evs = sorted({str(e)[:10] for e in (event_days or [])})
    ti = today.isoformat()
    today_event = ti in evs
    pre_event = (not today_event) and (next_td(today).isoformat() in evs)
    future = [e for e in evs if e >= ti]
    ne = future[0] if future else None
    resume = None
    if ne:
        try:
            resume = next_td(dt.date.fromisoformat(ne)).isoformat()
        except (ValueError, TypeError):
            resume = None
    return {"today_event": today_event, "pre_event": pre_event, "next_event": ne, "resume": resume, "close_time": CLOSE_BAR.strftime("%H:%M"),
            "next_label": ((labels or {}).get(ne) if ne else None)}


HAND_LINES_CLEARED = "2026-12-23"


def clear_hand_lines_once(now: dt.datetime) -> int:
    """Once (owner, 23 Dec 2026: "weekly hedge jo hamne line banayi woh sare user ki hata dena", asked: the hand-drawn lines): every
    person's own lines leave the chart and the break check; the system's daily / weekly and 15-minute lines stay and keep working. The
    removed lines are kept in the state ("lines_removed") and written in each person's log. Returns how many were removed."""
    st = load_state()
    if st.get("hand_lines_cleared") == HAND_LINES_CLEARED:
        return 0
    n = 0
    for u in st.get("users", {}).values():
        old = u.get("lines") or []
        if old:
            u.setdefault("lines_removed", []).append({"t": now.strftime("%Y-%m-%d %H:%M:%S"), "lines": old})
            u["lines"] = []
            u.setdefault("log", [])
            note(u, "your hand-drawn lines were removed (" + ", ".join(f"{x['price']:.0f}" for x in old) + "); the system's lines stay", now)
            n += len(old)
    st["hand_lines_cleared"] = HAND_LINES_CLEARED
    save_state(st)
    log.info("weekly hedge: %d hand-drawn line(s) removed (the system's lines stay)", n)
    return n


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    """Polls every few seconds in NSE hours: on each weekly expiry day at 09:30 the square-off and the new entry; a line check at every
    15-minute close in between."""

    def __init__(self, engine):
        self.engine = engine            # the Angel One PaperEngine: its TickFeed gives NIFTY, VIX and the legs' prices
        self.lock = asyncio.Lock()

    # ---- prices
    @property
    def feed(self):
        return self.engine.feed

    def ltp(self, token: str) -> float | None:
        t = self.feed.latest.get(str(token))
        return t.ltp if t is not None else None

    def pin(self, tokens: list[str]) -> None:
        from app.options import api as options_api
        now = time.time()
        for tok in tokens:
            options_api._PINS[str(tok)] = now
            options_api._OPTION_TOKENS.add(str(tok))
            options_api._TOKEN_EXCH[str(tok)] = "NFO"
        self.feed.subscribe_many("NFO", [str(t) for t in tokens])

    async def chain(self, expiry: dt.date) -> tuple[float, int, list[dict]]:
        """(spot, lot size, rows) of the live NIFTY chain of one expiry (subscribes it; prices are live ticks or today's stored closes)."""
        from app.options import api as options_api
        r = await options_api.live_chain(symbol=SYMBOL, expiry=expiry.isoformat())
        rows = []
        for row in r["rows"]:
            for o in ("CE", "PE"):
                x = row.get(o)
                if x and x.get("ltp") and x.get("src") == "live":
                    rows.append({"strike": row["strike"], "opt": o, "ltp": float(x["ltp"]), "token": str(x["token"])})
        return float(r["underlying"]), int(r.get("lot_size") or 65), rows

    def _info(self):
        """NIFTY's option contracts, read from the cached scrip master once a day (not on every poll)."""
        from app.options import master
        day = dt.datetime.now(master.IST).date()
        hit = getattr(self, "_info_cache", None)
        if hit is None or hit[0] != day:
            hit = self._info_cache = (day, master.load_underlying(SYMBOL))
        return hit[1]

    def expiries(self) -> list[dt.date]:
        from app.options import master
        return master.expiries(self._info())

    def symbol_of(self, token: str) -> str:
        info = self._info()
        for c in info.contracts:
            if str(c.token) == str(token):
                return c.symbol
        return str(token)

    # ---- one side
    async def open_side(self, u: dict, opt: str, now: dt.datetime, why: str) -> bool:
        pos = u["position"]
        sx = dt.date.fromisoformat(pos["expiry"])
        hx = dt.date.fromisoformat(pos.get("hedge_expiry") or pos["expiry"])
        spot, lot, rows = await self.chain(sx)
        hrows = None
        if hx != sx:
            _s, _l, hr = await self.chain(hx)
            hrows = [r for r in hr if r["opt"] == opt]
        pk = pick_legs([r for r in rows if r["opt"] == opt], spot, opt, hrows)
        if not pk:
            note(u, f"{opt}: no Rs 15-16 / Rs 3-5 pair in the live chain yet ({why}); tried again at the next poll", now)
            pos.setdefault("pending", [])
            if opt not in pos["pending"]:
                pos["pending"].append(opt)
            return False
        sell, hedge = pk
        qty = pos["lots"] * lot
        pos["sides"][opt] = {"qty": qty, "opened": now.strftime("%Y-%m-%d %H:%M"),
                             "sell": {"strike": sell["strike"], "token": sell["token"], "symbol": self.symbol_of(sell["token"]), "price": sell["ltp"]},
                             "hedge": {"strike": hedge["strike"], "token": hedge["token"], "symbol": self.symbol_of(hedge["token"]), "price": hedge["ltp"]}}
        pos["pending"] = [p for p in pos.get("pending", []) if p != opt]
        self.pin([sell["token"], hedge["token"]])
        pos["credit"] = round(pos.get("credit", 0.0) + (sell["ltp"] - hedge["ltp"]) * qty, 2)
        note(u, f"{why}: SELL {opt} {sell['strike']:.0f} {sx.strftime('%d %b')} @ {sell['ltp']:.2f}, BUY {opt} {hedge['strike']:.0f} {hx.strftime('%d %b')} @ {hedge['ltp']:.2f}, "
                f"{pos['lots']} lot ({qty} qty), NIFTY {spot:.2f}", now)
        return True

    async def repick(self, u: dict, opt: str, now: dt.datetime) -> bool:
        """Once: the side is closed and sold again near Rs 15.5, only when the live chain has a sell priced Rs 14-17 (else the next poll)."""
        pos = u["position"]
        spot, _lot, rows = await self.chain(dt.date.fromisoformat(pos["expiry"]))
        hx, sx = pos.get("hedge_expiry") or pos["expiry"], pos["expiry"]
        hrows = [r for r in (await self.chain(dt.date.fromisoformat(hx)))[2] if r["opt"] == opt] if hx != sx else None
        pk = pick_legs([r for r in rows if r["opt"] == opt], spot, opt, hrows)
        if not pk or not (REPICK_BAND[0] <= pk[0]["ltp"] <= REPICK_BAND[1]):
            return False
        why = f"re-sold near Rs 15 (owner, 22 Dec 2026: the 14:23 roll sold {opt} at Rs {pos['sides'][opt]['sell']['price']:.2f})"
        if not self.close_side(u, opt, now, why):
            return False
        pos["repicked"] = True
        await self.open_side(u, opt, now, why)
        return True

    def close_side(self, u: dict, opt: str, now: dt.datetime, why: str, settle: float | None = None) -> bool:
        pos = u["position"]
        s = pos["sides"].get(opt)
        if not s:
            return True
        if settle is not None:
            px = {s["sell"]["token"]: max(0.0, (settle - s["sell"]["strike"]) if opt == "CE" else (s["sell"]["strike"] - settle)),
                  s["hedge"]["token"]: max(0.0, (settle - s["hedge"]["strike"]) if opt == "CE" else (s["hedge"]["strike"] - settle))}
        else:
            px = {s["sell"]["token"]: self.ltp(s["sell"]["token"]), s["hedge"]["token"]: self.ltp(s["hedge"]["token"])}
        pnl = side_pnl(s, px)
        if pnl is None:
            note(u, f"{opt}: no live price for a leg yet; the close ({why}) waits for the next poll", now)
            return False
        pos["realized"] = round(pos.get("realized", 0.0) + pnl, 2)
        pos.setdefault("closed_legs", []).append({**s, "opt": opt, "closed": now.strftime("%Y-%m-%d %H:%M"), "why": why,
                                                  "exit_sell": px[s["sell"]["token"]], "exit_hedge": px[s["hedge"]["token"]], "pnl": round(pnl, 2)})
        del pos["sides"][opt]
        note(u, f"{why}: closed {opt} {s['sell']['strike']:.0f}/{s['hedge']['strike']:.0f} at {px[s['sell']['token']]:.2f}/{px[s['hedge']['token']]:.2f}, "
                f"P&L Rs {pnl:,.0f}", now)
        return True

    # ---- events
    async def enter(self, u: dict, now: dt.datetime, vix: float, spot_bar: float, sides: tuple[str, ...] = ("CE", "PE")) -> None:
        exps = await asyncio.to_thread(self.expiries)
        pair = choose_expiries(exps, now.date(), vix)
        if pair is None:
            note(u, f"entry skipped: no expiry to use (VIX {vix:.2f})", now)
            return
        ex, hx = pair
        spot, lot, rows = await self.chain(ex)
        hrows = (await self.chain(hx))[2] if hx != ex else None
        ce = pick_legs([r for r in rows if r["opt"] == "CE"], spot, "CE", [r for r in hrows if r["opt"] == "CE"] if hrows is not None else None)
        pe = pick_legs([r for r in rows if r["opt"] == "PE"], spot, "PE", [r for r in hrows if r["opt"] == "PE"] if hrows is not None else None)
        need = {"CE": ce, "PE": pe}
        miss = [o for o in sides if not need[o]]
        if miss:
            note(u, f"entry waits: the live chain has no Rs 15-16 / Rs 3-5 pair on the {'call' if miss[0] == 'CE' else 'put'} side yet", now)
            return
        lots = lots_for(u.get("capital") or DEFAULT_CAPITAL, lot, [need[o] for o in sides])
        u["position"] = {"id": uuid.uuid4().hex[:10], "expiry": ex.isoformat(), "hedge_expiry": hx.isoformat(), "close_on": hx.isoformat(),
                         "vix": round(vix, 2), "lots": lots, "lot_size": lot,
                         "opened": now.strftime("%Y-%m-%d %H:%M"), "spot": spot_bar, "sides": {}, "realized": 0.0, "credit": 0.0,
                         "breaks": [], "rolls": 0}
        note(u, f"ENTRY: VIX {vix:.2f} -> sell {ex.strftime('%d %b')}, hedge {hx.strftime('%d %b')} "
                f"({'VIX below 15: sell the week after, hedge the current week' if vix < VIX_CUT else 'VIX 15 or more: both the current week'}); "
                f"squared off on {hx.strftime('%a %d %b')} 09:30"
                f", {lots} lots ({LOTS_PER_CRORE} a crore on Rs {u.get('capital') or DEFAULT_CAPITAL:,.0f}; target 2 % a month)"
                + ("" if len(sides) == 2 else f"; ONLY the {'call' if sides[0] == 'CE' else 'put'} side: last week ended one-sided after a line break"), now)
        for o in sides:
            await self.open_side(u, o, now, "entry")

    async def on_break(self, u: dict, event: str, close: float, line: float, now: dt.datetime) -> None:
        pos = u["position"]
        out, roll = plan(event)
        why = f"{event} {line:.0f} broken (15-min close {close:.2f})"
        pos["breaks"].append({"t": now.strftime("%Y-%m-%d %H:%M"), "event": event, "line": line, "close": close})
        ok = self.close_side(u, out, now, why)
        ok = self.close_side(u, roll, now, why) and ok
        if ok and await self.open_side(u, roll, now, f"roll after {event} break"):
            pos["rolls"] = pos.get("rolls", 0) + 1

    def square_off(self, u: dict, now: dt.datetime, why: str, settle: float | None = None) -> bool:
        """Close every open side (live prices, or intrinsic at `settle`); the week goes into the cycles. False while a price is missing."""
        pos = u["position"]
        for opt in list(pos["sides"]):
            self.close_side(u, opt, now, why, settle=settle)
        if pos["sides"]:
            return False
        self.finish(u, now, why)
        return True

    def settle(self, u: dict, close: float, now: dt.datetime) -> None:
        pos = u["position"]
        for opt in list(pos["sides"]):
            self.close_side(u, opt, now, "expiry settlement", settle=close)
        self.finish(u, now, f"expiry settlement, NIFTY {close:.2f}")

    def finish(self, u: dict, now: dt.datetime, why: str) -> None:
        pos = u["position"]
        cyc = {k: pos.get(k) for k in ("id", "expiry", "hedge_expiry", "vix", "lots", "opened", "realized", "rolls")}
        cyc["breaks"] = len(pos.get("breaks", []))
        cyc["closed"] = now.strftime("%Y-%m-%d %H:%M")
        cyc["legs"] = pos.get("closed_legs", [])
        u["cycles"].insert(0, cyc)
        del u["cycles"][200:]
        note(u, f"WEEK CLOSED ({why}): P&L Rs {pos.get('realized', 0):,.0f}", now)
        u["position"] = None

    # ---- the loop
    def _minutes(self) -> list:
        try:
            return self.feed.builder.minutes(NIFTY_TOKEN)
        except Exception:
            return []

    def _bars(self, day: dt.date) -> dict[dt.datetime, float]:
        return bar_closes(self.feed.builder.minutes(NIFTY_TOKEN), day)

    def _vix(self) -> float | None:
        v = self.ltp(VIX_TOKEN)
        if v:
            return v
        try:
            for it in self.engine.ticker():
                if it.get("key") == "INDIA VIX" and it.get("price"):
                    return float(it["price"])
        except Exception:
            pass
        return None

    def _is_closed(self, day: dt.date) -> bool:
        """The market calendar closes `day` for NSE (a holiday or a special session); weekends are judged by next_trading_day itself."""
        try:
            from app.ops import market_calendar
            return market_calendar.closes_day(market_calendar.entry(day, "NSE"))
        except Exception:
            return False

    def _next_trading_day(self, day: dt.date) -> dt.date:
        return next_trading_day(day, self._is_closed)

    async def step(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        if not market_open(now, NSE) and not (now.time() >= SESSION_CLOSE and now.time() < dt.time(15, 40)):
            return
        self.feed.subscribe("NSE", NIFTY_TOKEN)
        self.feed.subscribe("NSE", VIX_TOKEN)
        st = load_state()
        today = now.date()
        try:
            exps = await asyncio.to_thread(self.expiries)
        except Exception as exc:
            log.warning("hedge: no expiries: %s", exc)
            return
        roll_day = bool(exps) and exps[0] == today          # a weekly expiry day: square-off and new entry at 09:30
        event_day = is_event_day(st, today)                  # owner rule 1: the event / result day itself -> stay flat, no trade
        next_td = await asyncio.to_thread(self._next_trading_day, today)
        pre_event = (not event_day) and is_event_day(st, next_td)   # the trading day before an event: square off near 15:20, re-enter after it
        bars = self._bars(today)
        done = sorted(b for b in bars if b <= now - dt.timedelta(seconds=3))
        changed = False
        for uid in list(st.get("users", {})):
            u = user_state(st, uid)
            try:
                changed |= await self._user_step(u, now, done, bars, roll_day, event_day, pre_event, next_td)
            except Exception:
                log.exception("hedge: step failed for %s", uid[:8])
        if changed:
            save_state(st)

    async def _user_step(self, u: dict, now: dt.datetime, done: list, bars: dict, roll_day: bool, event_day: bool = False,
                         pre_event: bool = False, next_td: dt.date | None = None) -> bool:
        pos = u.get("position")
        if not u.get("enabled") and not pos:
            return False                           # switched off: no new entry (an open position is still managed till its expiry)
        today = now.date()
        changed = False
        if pos:
            self.pin([leg["token"] for s in pos["sides"].values() for leg in (s["sell"], s["hedge"])])
            ex = dt.date.fromisoformat(pos["expiry"])
            close_on = dt.date.fromisoformat(pos.get("close_on") or pos["expiry"])
            entry_bar = dt.datetime.combine(today, ENTRY_BAR)
            # owner, 30 Dec 2026 (Malkansview rule 1): square off the WHOLE position near 15:20 on the trading day BEFORE an event / result
            # day, so nothing is held through the event; the new week is entered on the first trading day AFTER it (09:30, via await_entry)
            if pre_event and now.time() >= CLOSE_BAR:
                if (u.get("carry") or {}).get("day") != today.isoformat():
                    open_now = sorted(set(pos["sides"]) | set(pos.get("pending", [])))
                    u["carry"] = {"day": today.isoformat(), "sides": open_now if pos.get("breaks") and open_now else ["CE", "PE"]}
                ev_on = next_td.isoformat() if next_td else "the next trading day"
                if self.square_off(u, now, f"event / result day on {ev_on}: squared off near {CLOSE_BAR.strftime('%H:%M')} the day before (owner rule 1)"):
                    u["await_entry"] = {"sides": (u.get("carry") or {}).get("sides") or ["CE", "PE"], "since": today.isoformat(), "reason": "event"}
                    u.pop("carry", None)
                    note(u, f"flat for the event on {ev_on}: no trade on the event day; the new week starts 09:30 on the next trading day after it", now)
                return True
            # the weekly square-off: 09:30 on the expiry morning of the hedge (or later, when the app was down then)
            if today > close_on or (today == close_on and (entry_bar in done or now.time() >= dt.time(9, 32))):
                why = "weekly square-off 09:30" if today == close_on else f"weekly square-off (due {close_on}, app was down)"
                if (u.get("carry") or {}).get("day") != today.isoformat():
                    open_now = sorted(set(pos["sides"]) | set(pos.get("pending", [])))
                    u["carry"] = {"day": today.isoformat(), "sides": open_now if pos.get("breaks") and open_now else ["CE", "PE"]}
                if self.square_off(u, now, why):
                    pos = None
                elif now.time() >= SESSION_CLOSE:
                    close = bars.get(dt.datetime.combine(today, SESSION_CLOSE)) or self.ltp(NIFTY_TOKEN)
                    if close and today >= ex:
                        self.settle(u, float(close), now)
                        pos = None
                if pos is not None:
                    return True                    # a leg had no price yet: tried again at the next poll
                return await self._entry(u, now, done, bars, roll_day, event_day, pre_event, next_td) or True
            for opt in list(pos.get("pending", [])):
                if now.time() < dt.time(15, 25):
                    changed |= await self.open_side(u, opt, now, "retry")
            if "auto_lines" not in pos:                  # a position opened before the system drew lines (22 Dec 2026): its lines now
                await self._set_system_lines(u, pos, now)
                changed = True
            if "prev_close" not in pos:
                changed |= await self._entry_bar_catch_up(u, pos, today, bars, now)
            opt = REPICK.get(pos.get("id"))
            if opt and not pos.get("repicked") and opt in pos["sides"] and now.time() < dt.time(15, 25):
                changed |= await self.repick(u, opt, now)
            if not event_day:                                # owner rule 1: no roll on an event / result day; the move is re-checked next day
                last = pos.get("last_bar")
                for b in done:
                    key = b.strftime("%Y-%m-%d %H:%M")
                    if last and key <= last:
                        continue
                    close = bars[b]
                    lines = all_lines(u, pos)
                    prev = pos.get("last_close")
                    w = pos.get("wait_break")
                    if w and ((close > w["line"]) if w["event"] == "support" else (close < w["line"])):   # back across the line before the trigger broke
                        pos.pop("wait_break")
                        lines = [x for x in lines if x != w["line"]]
                        note(u, f"gap {'down' if w['event'] == 'support' else 'up'}: the {key[11:]} close {close:.2f} is back across {w['line']:g} before "
                                f"the first 15-minute {'low' if w['event'] == 'support' else 'high'} {w['trigger']:g} broke: no roll", b)
                    ev = crossed(prev, close, lines)
                    if ev:
                        await self._broken(u, pos, ev, prev, close, lines, b, b)
                    pos["last_bar"], pos["last_close"] = key, close
                    changed = True
            w = pos.get("wait_break")
            if w and w["bar"][:10] != today.isoformat():
                pos.pop("wait_break")
                note(u, f"gap of {w['bar'][:10]}: the first 15-minute {'low' if w['event'] == 'support' else 'high'} {w['trigger']:g} never broke that day: no roll", now)
                changed = True
            elif w and not event_day:
                hit = first_beyond(self._minutes(), dt.datetime.fromisoformat(w["bar"]), w["trigger"], w["event"])
                if hit:
                    pos.pop("wait_break")
                    note(u, f"gap: the first 15-minute {'low' if w['event'] == 'support' else 'high'} {w['trigger']:g} broke at {hit[0].strftime('%H:%M')} ({hit[1]:.2f}): rolling", hit[0])
                    await self.on_break(u, w["event"], hit[1], w["line"], hit[0])
                    changed = True
            return changed
        return await self._entry(u, now, done, bars, roll_day, event_day, pre_event, next_td)

    async def _broken(self, u: dict, pos: dict, ev: str, prev: float, close: float, lines: list[float], b: dt.datetime, at: dt.datetime) -> None:
        """A 15-minute close (bar `b`) beyond a line: roll at once, or on a GAP day wait for the first 15-minute low / high."""
        hit = [x for x in lines if (prev >= x > close) or (prev <= x < close)]
        line = max(hit) if ev == "support" else min(hit)
        c = candle_ohl(self._minutes(), b) if b.time() == FIRST_BAR else None
        if c and ((c[0] < line) if ev == "support" else (c[0] > line)):
            # GAP (owner, 21 Dec 2026): the day OPENED beyond the line -> wait until the first 15-minute candle's low (gap down)
            # / high (gap up) is broken, then roll; a normal break during the day rolls at once on its 15-minute close
            trig = c[2] if ev == "support" else c[1]
            pos["wait_break"] = {"event": ev, "line": line, "bar": b.strftime("%Y-%m-%d %H:%M"), "trigger": trig}
            note(u, f"gap {'down below support' if ev == 'support' else 'up above resistance'} {line:g} (open {c[0]:.2f}): waiting until "
                    f"the first 15-minute {'low' if ev == 'support' else 'high'} {trig:g} breaks", at)
        else:
            await self.on_break(u, ev, close, line, at)

    def _prev_close(self, day: dt.date) -> float | None:
        """NIFTY's last 15-minute close before `day` (the stored candles; the daily close if there is none)."""
        try:
            from app.live import candle_store
            since = dt.datetime.combine(day - dt.timedelta(days=12), dt.time())
            df = candle_store.get(NIFTY_TOKEN, "FIFTEEN_MINUTE", since)
            df = df[[t.date() < day and t.time() < SESSION_CLOSE for t in df.index]]
            if df.empty:
                df = candle_store.get(NIFTY_TOKEN, "ONE_DAY", since)
                df = df[[t.date() < day for t in df.index]]
            return float(df["close"].iloc[-1]) if not df.empty else None
        except Exception:
            log.exception("hedge: previous NIFTY close not read")
            return None

    def _daily(self, day: dt.date) -> list[tuple]:
        """Stored daily NIFTY candles before `day` (date, open, high, low, close)."""
        try:
            from app.live import candle_store
            df = candle_store.get(NIFTY_TOKEN, "ONE_DAY", dt.datetime(2015, 1, 1))
            return [(t.date(), r.open, r.high, r.low, r.close) for t, r in df.iterrows() if t.date() < day]
        except Exception:
            log.exception("hedge: daily NIFTY candles not read")
            return []

    def system_lines_for(self, day: dt.date) -> list[dict]:
        """The system's daily / weekly lines for `day` (worked out once a day)."""
        cache = getattr(self, "_sys_lines", None)
        if cache and cache[0] == day:
            return cache[1]
        lines = system_lines(self._daily(day))
        if lines:
            self._sys_lines = (day, lines)
        return lines

    async def _set_system_lines(self, u: dict, pos: dict, now: dt.datetime) -> None:
        """The system's daily / weekly lines AND the most-touched 15-minute line for this week (owner, 22 Dec 2026: "weekly or daily me
        support abb tumh khud mark karoge"; 29 Dec 2026: the 15-minute line is the single most-touched one): worked out at the entry and
        kept for the whole week, so a roll is never decided by a line that moved."""
        lines = await asyncio.to_thread(self.system_lines_for, now.date())
        pos["auto_lines"] = lines
        if lines:
            note(u, "system lines for this week: " + ", ".join(f"{x['price']:.0f} ({'weekly' if x['tf'] == 'W' else 'daily'} "
                                                              f"{'resistance' if x['kind'] == 'R' else 'support'})" for x in lines), now)
        m15 = await asyncio.to_thread(self._m15_touched_lines, now.date(), pos.get("spot") or 0.0)
        pos["m15_lines"] = m15
        note(u, "15-minute most-touched lines: " + (", ".join(f"{x['price']:.0f} ({'resistance' if x['kind'] == 'R' else 'support'}, "
                                                              f"{x['touches']} touches)" for x in m15) or "none"), now)

    def _m15_touched_lines(self, day: dt.date, price: float) -> list[dict]:
        """This week's 15-minute lines (owner, 29 Dec 2026): the single MOST-TOUCHED resistance above the entry price and support below it,
        from the stored 15-minute NIFTY candles of the last few weeks (not every 15-minute level, so a weak nearby level does not roll on noise)."""
        if not price:
            return []
        try:
            from app.live import candle_store
            since = dt.datetime.combine(day - dt.timedelta(days=25), dt.time())
            df = candle_store.get(NIFTY_TOKEN, "FIFTEEN_MINUTE", since)
            end = dt.datetime.combine(day, ENTRY_BAR)
            bars15 = [(t, r.open, r.high, r.low, r.close) for t, r in df.iterrows() if _naive_t(t) < end]
        except Exception:
            log.exception("hedge: 15-minute candles for the most-touched line not read")
            return []
        nb = touched_15m(bars15, float(price))
        return [{"id": f"m15-{k}", "price": lvl["price"], "tf": "15", "auto": True, "kind": k, "touches": lvl["touches"]}
                for k, lvl in (("R", nb["R"]), ("S", nb["S"])) if lvl is not None]

    def _stored_close(self, b: dt.datetime) -> float | None:
        """The close of the stored 15-minute NIFTY candle that ENDS at `b` (the store keys a candle by its start)."""
        try:
            from app.live import candle_store
            start = b - dt.timedelta(minutes=15)
            df = candle_store.get(NIFTY_TOKEN, "FIFTEEN_MINUTE", start)
            df = df[df.index == start]
            return float(df["close"].iloc[0]) if not df.empty else None
        except Exception:
            log.exception("hedge: stored 15-minute close not read")
            return None

    async def _entry_bar_catch_up(self, u: dict, pos: dict, today: dt.date, bars: dict, now: dt.datetime) -> bool:
        """Once, for a position entered before the entry-bar check existed (22 Dec 2026): a line the 09:30 entry candle itself closed
        beyond (against the previous day's close) was never seen; it is acted on now, at live prices."""
        pos["prev_close"] = None
        b = dt.datetime.combine(today, ENTRY_BAR)
        if pos.get("opened") != b.strftime("%Y-%m-%d %H:%M") or pos.get("breaks"):
            return True
        close = bars.get(b) or await asyncio.to_thread(self._stored_close, b)      # after a restart the 1-minute bars may start later
        prev = await asyncio.to_thread(self._prev_close, today)
        pos["prev_close"] = prev
        if close is None or prev is None:
            return True
        lines = all_lines(u, pos)
        ev = crossed(prev, close, lines)
        if ev:
            note(u, f"the 09:30 entry candle closed {close:.2f} beyond a line (previous close {prev:.2f}); missed then, acted on now", now)
            await self._broken(u, pos, ev, prev, close, lines, b, now)
        return True

    async def _entry(self, u: dict, now: dt.datetime, done: list, bars: dict, roll_day: bool, event_day: bool = False,
                     pre_event: bool = False, next_td: dt.date | None = None) -> bool:
        today = now.date()
        await_entry = u.get("await_entry")                    # a weekly entry deferred off an event / result day, waiting for a normal day
        if not u.get("enabled") or (not roll_day and not await_entry) or now.time() < ENTRY_BAR or now.time() > LAST_ENTRY:
            return False
        if any(c.get("opened", "")[:10] == today.isoformat() for c in u["cycles"]):
            return False                           # already traded (and settled) a cycle that began today
        bar = dt.datetime.combine(today, ENTRY_BAR)
        if bar not in bars and now.time() < dt.time(9, 32):
            return False
        carry = u.get("carry") or {}
        if await_entry and await_entry.get("sides"):
            sides = tuple(await_entry["sides"])               # keep the direction decided at the deferred week's square-off
        elif carry.get("day") == today.isoformat() and carry.get("sides"):
            sides = tuple(carry["sides"])
        else:
            sides = ("CE", "PE")
        if event_day or pre_event:                            # owner rule 1: no new trade on the event day OR the trading day before it
            if (u.get("await_entry") or {}).get("sides") != list(sides):
                u["await_entry"] = {"sides": list(sides), "since": today.isoformat(), "reason": "event"}
                u.pop("carry", None)
                if event_day:
                    note(u, f"event / result day {today}: no new trade (owner rule 1, Malkansview); the new week starts on the next trading day 09:30", now)
                else:
                    note(u, f"event / result day on {next_td.isoformat() if next_td else 'the next trading day'}: no entry today; the new week starts the trading day after the event, 09:30", now)
            return True
        vix = self._vix()
        if vix is None:
            if not u["log"] or "no India VIX" not in u["log"][0]["msg"]:
                note(u, "entry waits: no India VIX price yet", now)
            return False
        await self.enter(u, now, vix, bars.get(bar) or self.ltp(NIFTY_TOKEN) or 0.0, sides)
        if u.get("position"):
            u.pop("carry", None)
            u.pop("await_entry", None)
            pos = u["position"]
            await self._set_system_lines(u, pos, now)
            last = max((b for b in done), default=None)
            pos["prev_close"] = None
            if last == bar:
                # entered on the 09:30 close: that candle itself is checked against the previous day's close at the next poll, so a line
                # it closed beyond is acted on (owner, 22 Dec 2026: support 25472 broken by the 09:30 candle was never rolled)
                prev = await asyncio.to_thread(self._prev_close, today)
                pos["prev_close"] = prev
                if prev is not None:
                    pos["last_bar"], pos["last_close"] = (bar - dt.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M"), prev
                    return True
            if last is not None:
                pos["last_bar"], pos["last_close"] = last.strftime("%Y-%m-%d %H:%M"), bars[last]
            return True
        return True

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        try:
            async with self.lock:
                clear_hand_lines_once(now_ist())
        except Exception:
            log.exception("hedge: removing the hand-drawn lines failed")
        await asyncio.sleep(20)
        while True:
            try:
                async with self.lock:
                    await self.step(now_ist())
            except Exception:
                log.exception("hedge loop step failed")
            await asyncio.sleep(POLL_SECONDS)

    async def refresh_events(self, now: dt.datetime) -> None:
        """Rebuild the market-wide event calendar (owner, 30 Dec 2026): the built-in macro days (US Fed / RBI / Budget) always, and the NIFTY
        heavyweights' result days fetched live from NSE. A failed fetch keeps the last good results; the built-in macro is never lost. Off the trading path."""
        from app import hedge_events
        today = now.date()
        is_closed, next_td = self._is_closed, self._next_trading_day
        try:
            macro = await asyncio.to_thread(hedge_events.builtin_macro, today, is_closed, next_td)
        except Exception:
            log.exception("hedge events: building the macro calendar failed")
            macro = None
        try:
            rows = await hedge_events.fetch_board_meetings()
            results = await asyncio.to_thread(hedge_events.parse_results, rows, today, is_closed, next_td)
            res_err = None
        except Exception as exc:
            results, res_err = None, str(exc)
            log.warning("hedge events: the NSE results fetch failed (keeping the last good ones): %s", exc)
        async with self.lock:
            st = load_state()
            auto = st.get("events_auto")
            auto = auto if isinstance(auto, dict) else {}
            if macro is not None:
                auto["macro"] = macro
            if results is not None:
                auto["results"] = results
            st["events_auto"] = auto
            if "events_manual" not in st and st.get("event_days"):      # keep any date added through the old endpoint, until the refresh re-labels it
                st["events_manual"] = {d: "Added earlier" for d in st.get("event_days", []) if d not in _auto_flat(st)}
            recompute_events(st, today)
            st["events_synced"] = {"at": now.strftime("%Y-%m-%d %H:%M:%S"),
                                   "results": (len(results) if results is not None else None), "results_error": res_err,
                                   "macro": (len(macro) if macro is not None else None)}
            save_state(st)

    async def event_calendar_loop(self) -> None:
        """At start, then every 12 hours: refresh the event calendar by itself (owner: "auto update ho jaaye, hame kuch na karna pade")."""
        from app.paper_trading.engine import now_ist
        while True:
            try:
                await self.refresh_events(now_ist())
            except Exception:
                log.exception("hedge events: refresh failed")
            await asyncio.sleep(12 * 3600)


# ------------------------------------------------------------------------------------------------------------------ view
def view(u: dict, runner: Runner | None) -> dict:
    pos = u.get("position")
    out_pos = None
    if pos:
        prices = {}
        if runner is not None:
            for s in pos["sides"].values():
                for leg in (s["sell"], s["hedge"]):
                    prices[leg["token"]] = runner.ltp(leg["token"])
        sides = []
        open_pnl = 0.0
        for opt, s in pos["sides"].items():
            p = side_pnl(s, prices)
            open_pnl += p or 0.0
            sides.append({"opt": opt, "qty": s["qty"], "opened": s["opened"], "pnl": None if p is None else round(p, 2),
                          "sell": {**s["sell"], "ltp": prices.get(s["sell"]["token"])}, "hedge": {**s["hedge"], "ltp": prices.get(s["hedge"]["token"])}})
        total = round(open_pnl + (pos.get("realized") or 0.0), 2)
        wk = costs_sum(pos.get("closed_legs", []))      # the sides already closed this week (rolls / square-offs): a real round-trip cost
        wk_charges, wk_slip = wk["charges"], wk["slippage"]
        for s in pos["sides"].values():                 # the still-open sides: estimate their round-trip at the live price
            oc = side_cost(s["sell"]["price"], prices.get(s["sell"]["token"]) or s["sell"]["price"],
                           s["hedge"]["price"], prices.get(s["hedge"]["token"]) or s["hedge"]["price"], s.get("qty") or 0)
            wk_charges += oc["charges"]
            wk_slip += oc["slippage"]
        wk_charges, wk_slip = round(wk_charges, 2), round(wk_slip, 2)
        out_pos = {**{k: v for k, v in pos.items() if k not in ("sides", "closed_legs")}, "sides": sides, "open_pnl": round(open_pnl, 2),
                   "total": total, "gross": total, "charges": wk_charges, "slippage": wk_slip, "net": round(total - wk_charges - wk_slip, 2)}
    else:
        wk_charges = wk_slip = 0.0
    all_cycles = u.get("cycles", [])
    booked = round(sum(c.get("realized") or 0.0 for c in all_cycles), 2)
    bc = cycles_cost(all_cycles)                        # charges + slippage across every booked week
    cycles_out = []
    for c in all_cycles[:52]:
        cc = costs_sum(c.get("legs", []))
        cycles_out.append({**c, "charges": cc["charges"], "slippage": cc["slippage"],
                           "net": round((c.get("realized") or 0.0) - cc["charges"] - cc["slippage"], 2)})
    from app.paper_trading.engine import now_ist
    today = now_ist().date()
    month = month_view(u, u.get("capital", DEFAULT_CAPITAL), (out_pos or {}).get("total") or 0.0, today)   # open week incl. its rolls
    ym = today.strftime("%Y-%m")
    mc = cycles_cost([c for c in all_cycles if str(c.get("closed", ""))[:7] == ym])
    month["costs"] = round(mc["charges"] + mc["slippage"] + wk_charges + wk_slip, 2)   # this month's booked costs + the open week's
    month["pnl_net"] = round(month["pnl"] - month["costs"], 2)
    if pos:
        sys_lines = list(pos.get("auto_lines", [])) + list(pos.get("m15_lines", []))
    else:                                           # no open week: the lines the next entry would use (today's, worked out once a day)
        try:
            sys_lines = runner.system_lines_for(today) if runner is not None else []
        except Exception:
            sys_lines = []
    return {"month_target": month, "enabled": u.get("enabled", False), "capital": u.get("capital", DEFAULT_CAPITAL), "lines": u.get("lines", []),
            "system_lines": sys_lines, "position": out_pos,
            "cycles": cycles_out, "booked": booked, "booked_net": round(booked - bc["charges"] - bc["slippage"], 2),
            "booked_charges": bc["charges"], "booked_slippage": bc["slippage"], "log": u.get("log", [])[:100],
            "rules": {"sell": SELL_TARGET, "hedge": HEDGE_TARGET, "vix_cut": VIX_CUT, "risk": RISK_SHARE, "sell_band": list(SELL_BAND),
                      "hedge_band": list(HEDGE_BAND), "max_lots": lots_for(u.get("capital", DEFAULT_CAPITAL), 65, []), "lots_per_crore": LOTS_PER_CRORE, "month_target": MONTH_TARGET, "min_width": MIN_WIDTH, "entry": ENTRY_BAR.strftime("%H:%M"),
                      "last_entry": LAST_ENTRY.strftime("%H:%M")}}
