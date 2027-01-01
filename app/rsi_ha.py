"""RSI Reversal · Heikin Ashi (owner, 24 Dec 2026): a NIFTY 3-minute system that BUYS the NIFTY ATM call or put. PAPER only.

Rules (as the owner gave them, 24 Dec 2026: "heko achi candel lena hai 3 minute ke chart par or rsi rahega 30 and 70 or length rahega 28",
"30 ke ass pass bhi ho or 70 ke ass pass tabh bhi", "candel me wicks ko htadena", "price bhi wahi rahegi")
  CHANGED the same day (owner: "option ke chart me dikhna chahiye wah setup fir entry plan hogi", then "rsi indices me hona chahiye bus entry
  call or put me hona chahiye or uske according entry hona chahiye"): NIFTY's RSI(28) (of its 3-minute HA closes) arms a side: 32 or below
  the CALL, 68 or above the PUT (the other side ends a watch); the swings and the entry are read on the ATM option's OWN 3-minute HA premium
  chart: the CALL on the ATM call's, the PUT on the ATM put's, both the same way up (a put's premium rises when NIFTY falls): its LOW -> its
  HIGH -> the premium trades above that HIGH = BUY that option; stop its LOW; 50% out at 1:1.5 in premium; lots = risk / (premium R x lot). The
  watched option is the ATM one; it moves to the new ATM only while its setup is not started (no RSI watch on) and NIFTY is 40 points
  from its strike. Its candles: the candle API's last days (asked once per option, the shared throttled queue) and the live ticks.
  As first given (NIFTY's candles; kept as the pure functions mirror() / real()):
  * NIFTY's 3-minute candles as Heikin Ashi (HA), drawn without wicks: every level is read on the HA BODY (its open / close), not on a
    wick and not on the plain candle. RSI(28) of the HA close (an indicator on an HA chart reads the HA candles), levels 30 / 70; "near"
    counts too: 32 or below is oversold, 68 or above overbought (NEAR).
  * CALL: RSI oversold -> the market makes a LOW (the lowest HA body bottom), confirmed by the first green HA candle above it -> then a HIGH
    (the highest HA body top after it), confirmed by the first red HA candle after it -> a small pullback -> the live NIFTY price trades
    above that HIGH = BUY the ATM call at once (no candle close waited for). Stop = the LOW.
  * PUT: the mirror. RSI overbought -> a HIGH (first red HA candle confirms) -> a LOW (first green HA candle confirms) -> a small bounce ->
    NIFTY trades below that LOW = BUY the ATM put at once. Stop = the HIGH.
  * Before the entry: the stop level traded through -> that swing is cancelled and the setup looks for a new one from there (a new LOW /
    HIGH and a new confirmation). The other extreme of the RSI (68+ for a CALL watch, 32- for a PUT watch) ends the watch.
  * Profit: at 1:1.5 (R = the entry level - the stop level, in NIFTY points) 50% of the lots are sold; the other 50% keep the ORIGINAL stop
    (not moved) until the stop or 15:15 (owner, 1 Jan 2027: was 70% at 1:1.15).
  * Size: 1% of Rs 1 crore (the person's capital and risk %) / (DELTA x R x lot), never more than the capital pays for in premium.
  * The ATM option (the strike nearest NIFTY) of the nearest weekly expiry (on the expiry day itself the next one, as One Red), one trade
    at a time, no entry after 15:00, out at 15:15, fresh each day.

The candles: the candle API's last days and today's live ticks (One Red's 10★ book already reads them: the same 3-minute NIFTY candles are
used, so no extra candle request is made). After an app restart today's candles are run through the rules again without trading: a setup
still waiting is kept (its levels are known), a break that happened while the app was down is not traded.
PAPER ONLY: fills are the option's live tick price; nothing here sends an order to any broker.
"""
from __future__ import annotations

import asyncio
import calendar
import datetime as dt
import json
import logging
import math
import time
import uuid
from pathlib import Path

from app import one_red as orl

log = logging.getLogger(__name__)

STATE_PATH = Path("data/rsi_ha/state.json")
TF = 3
RSI_N = 28
OVERSOLD, OVERBOUGHT = 30, 70
NEAR = 32.0                          # "30 ke ass pass": 32 or below = oversold; overbought mirrors it: 100 - 32 = 68 or above
RR_BOOK = 1.5                        # the partial booked at 1:1.5 (owner, 1 Jan 2027: was 1:1.15)
BOOK_PART = 0.50                     # book 50% at the target, the rest runs (owner, 1 Jan 2027: was 70%)
DELTA = orl.DELTA
NEAR_STRIKES = 300                   # the calls and puts this close to NIFTY stay subscribed (an entry is priced from a live tick at once)
OPT_REFRESH = 30.0
DEFAULT_CAPITAL, DEFAULT_RISK_PCT = orl.DEFAULT_CAPITAL, orl.DEFAULT_RISK_PCT
LAST_ENTRY, EXIT_AT = orl.LAST_ENTRY, orl.EXIT_AT
SIDES = ("CE", "PE")                 # CE = the CALL setup (oversold), PE = the PUT setup (overbought)
SIGN = {"CE": 1.0, "PE": -1.0}       # a PUT setup is the CALL machine on the mirrored prices (x -> -x) and RSI (r -> 100 - r)


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
def heikin(bars: list[dict]) -> list[dict]:
    """Heikin Ashi of candles [{t, open, high, low, close}], oldest first: close = (o + h + l + c) / 4, open = the mean of the previous HA open
    and close (the first: of its own open and close), high / low take in both."""
    out, po, pc = [], None, None
    for b in bars:
        c = (b["open"] + b["high"] + b["low"] + b["close"]) / 4.0
        o = (b["open"] + b["close"]) / 2.0 if po is None else (po + pc) / 2.0
        out.append({"t": b["t"], "open": o, "high": max(b["high"], o, c), "low": min(b["low"], o, c), "close": c})
        po, pc = o, c
    return out


def rsi_series(closes: list[float], n: int = RSI_N) -> list[float | None]:
    """Wilder's RSI(n), as TradingView's ta.rsi: None until n changes are in."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) < 2:
        return out
    ch = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    up, dn = orl._rma([max(x, 0.0) for x in ch], n), orl._rma([max(-x, 0.0) for x in ch], n)
    for k in range(len(ch)):
        if up[k] is None:
            continue
        out[k + 1] = 100.0 if dn[k] == 0 else 100.0 - 100.0 / (1.0 + up[k] / dn[k])
    return out


def mirror(side: str, ha: dict, bar: dict, rsi: float | None) -> dict:
    """One completed candle as the CALL machine sees it: body top / bottom of the HA candle, green / red, the real candle's high / low (a
    break while the app was down is seen at the close), the RSI; for a PUT all mirrored (x -> -x, r -> 100 - r)."""
    s = SIGN[side]
    o, c = s * ha["open"], s * ha["close"]
    hi, lo = (bar["high"], bar["low"]) if s > 0 else (-bar["low"], -bar["high"])
    return {"t": ha["t"], "top": max(o, c), "bot": min(o, c), "green": c > o, "red": c < o, "hi": hi, "lo": lo,
            "rsi": None if rsi is None else (rsi if s > 0 else 100.0 - rsi)}


def swing_bar(m: dict, x: dict) -> list[str]:
    """One completed candle (mirror()) through one side's machine m = {phase, low, high, low_t, high_t} (mirrored prices). Phases:
      None   watching for the RSI: at NEAR or below -> "low", the low = this candle's body bottom
      "low"  the low is the lowest body bottom; a green candle whose body is above it confirms it -> "up", the high = its body top
      "up"   a lower body -> back to "low" with it; a higher body top -> the new high; a red candle below the high confirms it -> "wait"
      "wait" (the levels: entry above the high, stop at the low) the live price does the rest (tick()); at the close the real candle's
             range is checked as well: below the low -> "cancel" (back to "low"), above the high untraded -> "missed" (back to None).
    The other extreme (100 - NEAR or beyond) ends any watch but "wait". Returns the events: armed, low_ok, new_low, high_ok, cancel,
    missed, reset."""
    ev: list[str] = []
    t = x["t"].strftime("%Y-%m-%d %H:%M") if isinstance(x["t"], dt.datetime) else x["t"]
    ph = m.get("phase")
    if ph == "wait":
        if x["lo"] < m["low"]:
            m.update(phase="low", low=min(m["low"], x["bot"]), low_t=t, high=None, high_t=None)
            ev.append("cancel")
        elif x["hi"] > m["high"]:
            m.update(phase=None, low=None, high=None, low_t=None, high_t=None)
            ev.append("missed")
        return ev
    if ph is not None and x["rsi"] is not None and x["rsi"] >= 100.0 - NEAR:
        m.update(phase=None, low=None, high=None, low_t=None, high_t=None)
        ev.append("reset")
        ph = None
    if ph is None:
        if x["rsi"] is not None and x["rsi"] <= NEAR:
            m.update(phase="low", low=x["bot"], low_t=t, high=None, high_t=None, rsi_t=t)
            ev.append("armed")
        return ev
    if ph == "low":
        if x["bot"] < m["low"]:
            m.update(low=x["bot"], low_t=t)
        elif x["green"] and x["bot"] > m["low"]:
            m.update(phase="up", high=x["top"], high_t=t)
            ev.append("low_ok")
        return ev
    # "up"
    if x["bot"] < m["low"]:
        m.update(phase="low", low=x["bot"], low_t=t, high=None, high_t=None)
        ev.append("new_low")
    elif x["top"] > m["high"]:
        m.update(high=x["top"], high_t=t)
    elif x["red"]:
        m["phase"] = "wait"
        ev.append("high_ok")
    return ev


def tick_cross(m: dict, price_m: float) -> str | None:
    """A waiting setup against the live price (mirrored): above the high -> "entry"; below the low -> "cancel" (back to "low")."""
    if m.get("phase") != "wait":
        return None
    if price_m > m["high"]:
        return "entry"
    if price_m < m["low"]:
        m.update(phase="low", high=None, high_t=None)
        return "cancel"
    return None


def real(side: str, v: float | None) -> float | None:
    """A mirrored level back in NIFTY points."""
    return None if v is None else round(SIGN[side] * v, 2)


def plan_of(side: str, m: dict) -> dict | None:
    """A waiting setup's levels in NIFTY points: entry, stop, R, the 1:1.15 target."""
    if m.get("phase") != "wait":
        return None
    r = m["high"] - m["low"]
    return {"side": side, "entry": real(side, m["high"]), "stop": real(side, m["low"]), "risk_pts": round(r, 2),
            "target": real(side, m["high"] + RR_BOOK * r), "high_t": m.get("high_t"), "low_t": m.get("low_t")}


def book_lots(lots: int) -> int:
    """The 70% sold at 1:1.15 (at least 1 lot; all of a 1-lot trade)."""
    return max(1, min(lots, int(round(lots * BOOK_PART))))


# ------------------------------------------------------------------------------------------------------------------ state
_KEPT: dict = {"key": None, "st": None}


def load_state() -> dict:
    try:
        s = STATE_PATH.stat()
        key = (s.st_mtime_ns, s.st_size)
        if _KEPT["key"] == key and _KEPT["st"] is not None:
            return _KEPT["st"]
        st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _KEPT["st"] if _KEPT["st"] is not None and not STATE_PATH.exists() else {"users": {}, "signal": {}}
    _KEPT.update(key=key, st=st)
    return st


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(STATE_PATH)
    try:
        s = STATE_PATH.stat()
        _KEPT.update(key=(s.st_mtime_ns, s.st_size), st=st)
    except OSError:
        _KEPT.update(key=None, st=None)


def user_state(st: dict, uid: str) -> dict:
    u = st.setdefault("users", {}).setdefault(uid, {})
    u.setdefault("enabled", True)        # paper only: on from the first look (owner, 24 Dec 2026: "yah algo deploy karo")
    u.setdefault("capital", DEFAULT_CAPITAL)
    u.setdefault("risk_pct", DEFAULT_RISK_PCT)
    u.setdefault("position", None)
    u.setdefault("trades", [])
    u.setdefault("log", [])
    return u


def note(lg: dict, msg: str, now: dt.datetime, keep: int = 300) -> None:
    lst = lg.setdefault("log", [])
    if lst and lst[0]["msg"] == msg:
        return
    lst.insert(0, {"t": now.strftime("%Y-%m-%d %H:%M:%S"), "msg": msg})
    del lst[keep:]


def _fresh_signal(day: str) -> dict:
    return {"day": day, "CE": {"phase": None}, "PE": {"phase": None}}


def plan_prem(m: dict) -> dict | None:
    """A waiting setup's levels on the option's premium: entry above the HIGH, stop the LOW, R, the 1:1.15 target."""
    if m.get("phase") != "wait":
        return None
    r = m["high"] - m["low"]
    return {"entry": round(m["high"], 2), "stop": round(m["low"], 2), "risk_pts": round(r, 2), "target": round(m["high"] + RR_BOOK * r, 2),
            "high_t": m.get("high_t"), "low_t": m.get("low_t")}


HIST_DAYS = 5                        # days of the option's 3-minute candles asked once (the RSI(28) warm-up)
HIST_RETRY = 20.0
SWITCH_POINTS = orl.SWITCH_POINTS
BASIS = "nifty-rsi"                  # NIFTY's RSI arms, the option's own premium chart makes the swings and the entry (24 Dec 2026, 15:00)


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    def __init__(self, orr):
        self.orr = orr                      # One Red's runner: its tick feed (NIFTY, the options' ticks and 1-minute bars), pins
        self.lock = asyncio.Lock()
        self.opts: dict | None = None
        self._opt_at = -1e9
        self.hist: dict[str, dict] = {}     # option token -> {rows: {start: (o, h, l, c)}, ok, try, task}
        self.calc: dict[str, dict] = {}     # side -> {key, token, bars, ha, rsi}
        self.live_from: dict[str, dt.datetime] = {}

    @property
    def feed(self):
        return self.orr.feed

    def ltp(self, token: str = orl.TOKEN) -> float | None:
        return self.orr.ltp(token)

    async def refresh_options(self, today: dt.date) -> None:
        """The calls and puts within NEAR_STRIKES of NIFTY of the nearest weekly expiry, subscribed and pinned (no chain is built)."""
        from app.options import master
        info = await asyncio.to_thread(master.load_underlying, orl.SYMBOL)
        ex = orl.pick_expiry(master.expiries(info), today)
        spot = self.ltp()
        if ex is None or not spot:
            return
        got: dict = {"CE": {}, "PE": {}}
        lot = orl.DEFAULT_LOT
        for c in info.contracts:
            if c.expiry == ex and c.option_type in got and abs(c.strike - spot) <= NEAR_STRIKES:
                got[c.option_type][c.strike] = {"token": str(c.token), "symbol": c.symbol}
                lot = int(c.lot_size or lot)
        if not got["CE"] or not got["PE"]:
            return
        self.orr.pin_many([v["token"] for side in got.values() for v in side.values()])
        self.opts = {"day": today.isoformat(), "expiry": ex.isoformat(), "lot": lot, **got}

    def atm(self, side: str, today: dt.date) -> dict | None:
        o, spot = self.opts, self.ltp()
        if not o or o["day"] != today.isoformat() or not o[side] or not spot:
            return None
        k = min(o[side], key=lambda s: abs(s - spot))
        return {"side": side, "strike": k, **o[side][k], "expiry": o["expiry"], "lot": o["lot"]}

    # ---- an option's 3-minute candles: the candle API's days (once) and today's live ticks
    def _fetch(self, token: str) -> None:
        h = self.hist.setdefault(token, {"rows": {}, "ok": False, "try": -1e9, "task": None})
        if h["ok"] or (h["task"] is not None and not h["task"].done()) or time.monotonic() - h["try"] < HIST_RETRY:
            return
        h["try"] = time.monotonic()
        eng = self.orr.engine

        async def run():
            try:
                df = await eng._candles("NFO", token, orl.INTERVALS[TF], HIST_DAYS)
                h["rows"].update({orl._naive(r[0]): (r[1], r[2], r[3], r[4]) for r in orl.frame_rows(df)})
                h["ok"] = True
            except Exception as exc:
                h["why"] = str(exc)[:100]
        h["task"] = asyncio.create_task(run())

    def _live_from(self, token: str, today: dt.date) -> dt.datetime | None:
        lf = self.live_from.get(token)
        if lf is None or lf.date() != today:
            first = next((orl._naive(m[0]) for m in self.feed.builder.minutes(token) if orl._naive(m[0]).date() == today), None)
            if first is None:
                return None
            k = -(-((first.hour * 60 + first.minute + 1) - (9 * 60 + 15)) // TF)
            lf = self.live_from[token] = dt.datetime.combine(today, orl.SESSION_OPEN) + dt.timedelta(minutes=TF * max(k, 0))
        return lf

    def side_bars(self, side: str, token: str, now: dt.datetime) -> dict:
        """{bars, ha, rsi} of the watched option's completed 3-minute candles, worked out again only when a candle completes or the
        candle API answers (the poll every second stays light)."""
        today = now.date()
        self._fetch(token)
        h = self.hist[token]
        n_done = ((now.hour * 60 + now.minute) - (9 * 60 + 15)) // TF
        done = dt.datetime.combine(today, orl.SESSION_OPEN) + dt.timedelta(minutes=TF * (n_done - 1)) if n_done >= 1 else None
        lf = self._live_from(token, today)
        key = (token, done, len(h["rows"]), lf)
        c = self.calc.get(side)
        if c is not None and c["key"] == key:
            return c
        live = orl.tf_bars(self.feed.builder.minutes(token), today, now, TF)
        bars = [b for b in orl.merge_index(h["rows"], live, lf) if done is None or b["t"] <= done][-300:]
        ha = heikin(bars)
        c = self.calc[side] = {"key": key, "token": token, "bars": bars, "ha": ha, "rsi": rsi_series([x["close"] for x in ha]), "ok": h["ok"], "done": done}
        return c

    def premium_bars(self, token: str, now: dt.datetime) -> list[dict]:
        """Any option token's completed 3-minute premium candles, read-only (self.calc untouched): used to draw a held option's own
        chart once it has drifted away from the ATM and is no longer the side's watched option (its candles are no longer in calc)."""
        today = now.date()
        self._fetch(token)
        h = self.hist.get(token) or {"rows": {}}
        n_done = ((now.hour * 60 + now.minute) - (9 * 60 + 15)) // TF
        done = dt.datetime.combine(today, orl.SESSION_OPEN) + dt.timedelta(minutes=TF * (n_done - 1)) if n_done >= 1 else None
        live = orl.tf_bars(self.feed.builder.minutes(token), today, now, TF)
        return [b for b in orl.merge_index(h["rows"], live, self._live_from(token, today)) if done is None or b["t"] <= done][-300:]

    def nifty_rsi(self, now: dt.datetime) -> dict:
        """RSI(28) of NIFTY's 3-minute Heikin Ashi closes {candle start: rsi} (owner, 24 Dec 2026: "rsi indices me hona chahiye bus entry call or
        put me"): One Red's 10★ store of NIFTY's candles (the candle API's days and the live ticks), worked out once per completed candle."""
        orr, today = self.orr, now.date()
        fx = orr._fx_for(today)
        if not fx["idx"]:
            orr._fx_fetch(fx, True, False)
        n_done = ((now.hour * 60 + now.minute) - (9 * 60 + 15)) // TF
        done = dt.datetime.combine(today, orl.SESSION_OPEN) + dt.timedelta(minutes=TF * (n_done - 1)) if n_done >= 1 else None
        key = (done, len(fx["idx"]), orr._live_from(fx, today))
        c = getattr(self, "_nr", None)
        if c is not None and c["key"] == key:
            return c
        bars = [b for b in orr._fresh_bars(fx, today, now) if done is None or b["t"] <= done]
        ha = heikin(bars)
        rs = rsi_series([h["close"] for h in ha])
        c = self._nr = {"key": key, "map": {b["t"]: v for b, v in zip(bars, rs) if v is not None}, "last": rs[-1] if rs else None, "ok": bool(fx["idx"])}
        return c

    def tick(self, st: dict, now: dt.datetime) -> bool:
        today, day = now.date(), now.date().isoformat()
        sig = st.setdefault("signal", {})
        changed = False
        if sig.get("day") != day or sig.get("basis") != BASIS:
            log_ = sig.get("log", [])
            st["signal"] = sig = _fresh_signal(day)
            sig["basis"], sig["log"] = BASIS, log_
            changed = True
        users = [user_state(st, uid) for uid in list(st.get("users", {}))]
        nifty = self.ltp()
        for u in users:                                    # open trades: 1:1.15 (70% out), the stop, 15:15, never overnight (on the premium)
            p = u.get("position")
            if p:
                self.orr.pin(p["token"])
                changed |= self._manage(u, p, now)
        for side in SIDES:
            changed |= self._side(st, sig, side, users, nifty, now)
        return changed

    def _side(self, st: dict, sig: dict, side: str, users: list[dict], nifty: float | None, now: dt.datetime) -> bool:
        m, n = sig[side], self._name(side)
        today = now.date()
        changed = False
        # ---- the watched option: the ATM one; a new ATM only while this side's setup has not started
        a = self.atm(side, today)
        w = m.get("w")
        if a is not None and (w is None or (w["token"] != a["token"] and m.get("phase") is None and nifty is not None
                                            and abs(nifty - w["strike"]) >= SWITCH_POINTS)):
            m.clear()
            m.update(phase=None, w={k: a[k] for k in ("strike", "token", "symbol", "expiry", "lot")}, looked=False, last_bar=None)
            note(sig, f"{n}: watching {a['symbol']} (the ATM {n.lower()} now): its own 3-minute Heikin Ashi premium chart makes the setup", now)
            w = m["w"]
            changed = True
        if w is None:
            return changed
        self.orr.pin(w["token"])
        c = self.side_bars(side, w["token"], now)
        bars, ha = c["bars"], c["ha"]
        nr = self.nifty_rsi(now)
        rmap = nr["map"]

        def rv(t):                                         # NIFTY's RSI at that candle: as it is for the CALL, mirrored (100 - r) for the PUT
            v = rmap.get(t)
            return None if v is None else (v if side == "CE" else 100.0 - v)
        idx = [i for i in range(len(bars)) if bars[i]["t"].date() == today]
        if not m.get("looked"):
            if (not c["ok"] or not nr["ok"]) and time.monotonic() - self.hist[w["token"]]["try"] < 90 and now.time() > dt.time(9, 20):
                return changed                             # the earlier candles first, up to 90 s
            if not bars:
                return changed
            for i in idx:
                swing_bar(m, mirror("CE", ha[i], bars[i], rv(bars[i]["t"])))
                m["last_bar"] = bars[i]["t"].strftime("%Y-%m-%d %H:%M")
            m["looked"] = True
            r = nr["last"]
            note(sig, f"{n} {w['symbol']}: {len(bars)} premium candles read, NIFTY RSI({RSI_N}) {'–' if r is None else format(r, '.1f')}, setup {m.get('phase') or 'none'}"
                      " (today's candles so far are read again, none of them is traded)", now)
            return True
        last = m.get("last_bar") or ""
        for i in idx:
            key = bars[i]["t"].strftime("%Y-%m-%d %H:%M")
            if key <= last:
                continue
            m["last_bar"] = key
            changed = True
            r = rmap.get(bars[i]["t"])
            for e in swing_bar(m, mirror("CE", ha[i], bars[i], rv(bars[i]["t"]))):
                self._bar_note(sig, side, e, m, key, r, now)
        # ---- the entry, the moment the option's premium trades through its waiting HIGH
        px = self.ltp(w["token"])
        if m.get("phase") == "wait" and px is not None:
            if now.time() > LAST_ENTRY:
                m.update(phase=None, low=None, high=None)
                note(sig, f"{n} setup ended: no entry after {LAST_ENTRY.strftime('%H:%M')}", now)
                return True
            pl = plan_prem(m)
            ev = tick_cross(m, px)
            if ev == "cancel":
                note(sig, f"{n} setup cancelled: {w['symbol']} {px:,.2f} traded below its LOW {pl['stop']:,.2f} before the entry; a new swing is looked for", now)
                changed = True
            elif ev == "entry":
                m.update(phase=None, low=None, high=None)
                busy = any(u.get("position") for u in users)
                want = [u for u in users if u.get("enabled") and not u.get("position")]
                for u in want:
                    self._open(u, side, w, pl, px, nifty, now)
                note(sig, f"{n} entry: {w['symbol']} {px:,.2f} broke its HIGH {pl['entry']:,.2f} (stop {pl['stop']:,.2f}, {pl['risk_pts']:,.2f} pts)"
                          + ("" if want else " - not taken: a trade is already open" if busy else " - nobody switched on"), now)
                changed = True
        return changed

    @staticmethod
    def _name(side: str) -> str:
        return "CALL" if side == "CE" else "PUT"

    def _bar_note(self, sig: dict, side: str, e: str, m: dict, key: str, r: float | None, now: dt.datetime) -> None:
        n, hhmm, sym = self._name(side), key[11:], (m.get("w") or {}).get("symbol", "")
        rs = "–" if r is None else f"{r:.1f}"
        if e == "armed":
            note(sig, f"{hhmm} {n} {sym}: NIFTY RSI({RSI_N}) {rs} {'oversold' if side == 'CE' else 'overbought'}: a setup is watched on this {n.lower()}; its LOW so far {m['low']:,.2f}", now)
        elif e == "low_ok":
            note(sig, f"{hhmm} {n} {sym}: LOW {m['low']:,.2f} confirmed by a green Heikin Ashi candle; now its HIGH", now)
        elif e == "new_low":
            note(sig, f"{hhmm} {n} {sym}: a new LOW {m['low']:,.2f}; its HIGH is looked for again", now)
        elif e == "high_ok":
            pl = plan_prem(m)
            note(sig, f"{hhmm} {n} setup ready on {sym}: HIGH {pl['entry']:,.2f} confirmed by a red Heikin Ashi candle. BUY it the moment its premium "
                      f"trades above {pl['entry']:,.2f}; stop {pl['stop']:,.2f} ({pl['risk_pts']:,.2f} pts), {int(BOOK_PART * 100)}% out at {pl['target']:,.2f}", now)
        elif e == "cancel":
            note(sig, f"{hhmm} {n} setup cancelled: the candle traded below the LOW; its LOW is now {m['low']:,.2f}", now)
        elif e == "missed":
            note(sig, f"{hhmm} {n}: the HIGH was crossed without a trade (no live price then); the setup starts again", now)
        elif e == "reset":
            note(sig, f"{hhmm} {n} watch ended: NIFTY RSI {rs} reached the other side", now)

    def _open(self, u: dict, side: str, w: dict, pl: dict, px: float, nifty: float | None, now: dt.datetime) -> None:
        z = orl.sizing(u["capital"], u["risk_pct"], pl["entry"], pl["stop"], w["lot"], px, delta=1.0)
        if z["lots"] < 1:
            note(u, f"{self._name(side)} entry skipped: a stop {pl['risk_pts']:,.2f} premium points away needs more than {u['risk_pct']:g}% for even 1 lot", now)
            return
        self.orr.pin(w["token"])
        b = book_lots(z["lots"])
        u["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "side": side, "basis": "premium",
                         "symbol": w["symbol"], "strike": w["strike"], "token": w["token"], "expiry": w["expiry"], "entry": round(px, 2),
                         "lot_size": w["lot"], "lots": z["lots"], "qty": z["qty"], "book_lots": b, "level": pl["entry"],
                         "nifty_entry": None if nifty is None else round(nifty, 2), "stop": pl["stop"], "target": pl["target"],
                         "risk_pts": pl["risk_pts"], "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"], "cash_capped": z["cash_capped"],
                         "legs": [], "exit_due": None}
        note(u, f"BUY {w['symbol']} {z['lots']} lots ({z['qty']}) @ {px:,.2f} = Rs {z['premium_rs']:,.0f} premium; it broke its HIGH {pl['entry']:,.2f}; "
                f"stop {pl['stop']:,.2f} ({pl['risk_pts']:,.2f} pts, about Rs {z['risk_rs']:,.0f} at risk); {b} lots out at {pl['target']:,.2f} (1:{RR_BOOK:g})"
                + (" - lots cut to what the capital pays for" if z["cash_capped"] else ""), now)

    def _manage(self, u: dict, p: dict, now: dt.datetime) -> bool:
        """An open trade on its own premium (a trade of the first, NIFTY-read rules finishes on NIFTY)."""
        prem = p.get("basis") == "premium"
        s = 1.0 if prem else SIGN[p["side"]]
        px = self.ltp(p["token"]) if prem else self.ltp()
        day = now.date().isoformat()
        why = p.get("exit_due")
        if why is None and px is not None:
            if s * px <= s * p["stop"]:
                why = "STOP"
            elif not p["legs"] and s * px >= s * p["target"]:
                fill = self.ltp(p["token"])
                if fill is None:
                    return False
                b = p["book_lots"]
                self._leg(p, b, fill, f"1:{RR_BOOK:g}", now)
                note(u, f"1:{RR_BOOK:g} reached: SELL {b} lots ({b * p['lot_size']}) of {p['symbol']} @ {fill:,.2f} ({fill - p['entry']:+,.2f}); "
                        f"{p['lots'] - b} lots run with the stop at {p['stop']:,.2f} until 15:15", now)
                if p["lots"] - b <= 0:
                    self._finish(u, p, now)
                return True
        if why is None and now.time() >= EXIT_AT:
            why = "15:15"
        if why is None and p["entered"][:10] != day:
            why = "NEXT DAY"
        if not why:
            return False
        fill = self.ltp(p["token"])
        if fill is None:
            if p.get("exit_due") != why:
                p["exit_due"] = why
                note(u, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                return True
            return False
        left = p["lots"] - sum(g["lots"] for g in p["legs"])
        self._leg(p, left, fill, why, now)
        note(u, f"EXIT {why}: SELL {left} lots of {p['symbol']} @ {fill:,.2f} ({fill - p['entry']:+,.2f})", now)
        self._finish(u, p, now)
        return True

    @staticmethod
    def _leg(p: dict, lots: int, fill: float, why: str, now: dt.datetime) -> None:
        qty = lots * p["lot_size"]
        p["legs"].append({"t": now.strftime("%Y-%m-%d %H:%M:%S"), "lots": lots, "qty": qty, "exit": round(fill, 2), "why": why,
                          "pnl": round((fill - p["entry"]) * qty, 2)})

    @staticmethod
    def _finish(u: dict, p: dict, now: dt.datetime) -> None:
        legs = p["legs"]
        tr = {**{k: p.get(k) for k in ("id", "entered", "side", "basis", "symbol", "strike", "expiry", "entry", "nifty_entry", "level", "stop", "target",
                                         "risk_pts", "lots", "qty", "risk_rs", "premium_rs")},
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "legs": legs, "why": legs[-1]["why"] if legs else "",
              "booked": any(g["why"].startswith("1:") for g in legs), "pnl": round(sum(g["pnl"] for g in legs), 2)}
        u["trades"].insert(0, tr)
        del u["trades"][500:]
        u["position"] = None

    async def step(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        if not market_open(now, NSE):
            return
        fast = not self.opts or self.opts.get("day") != now.date().isoformat()
        if time.monotonic() - self._opt_at > (5 if fast else OPT_REFRESH):
            self._opt_at = time.monotonic()
            try:
                await self.refresh_options(now.date())
            except Exception as exc:
                log.debug("rsi ha: option refresh failed: %s", exc)
        st = load_state()
        if self.tick(st, now):
            save_state(st)

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        await asyncio.sleep(25)
        while True:
            try:
                async with self.lock:
                    await self.step(now_ist())
            except Exception:
                log.exception("rsi ha step failed")
            await asyncio.sleep(1.0)


# ------------------------------------------------------------------------------------------------------------------ the page
def _ts(t: dt.datetime) -> int:
    return calendar.timegm(t.timetuple())            # IST wall clock as UTC seconds, as every chart here


def costs_of(tr: dict) -> tuple[float, float]:
    ch = sl = 0.0
    for g in tr.get("legs", []):
        c = orl.est_costs(tr["entry"], g["exit"], g["qty"])
        ch, sl = ch + c["charges"], sl + c["slippage"]
    return round(ch, 2), round(sl, 2)


def view(st: dict, u: dict, runner: Runner | None, today: dt.date) -> dict:
    sig = st.get("signal") or {}
    live = sig.get("day") == today.isoformat() and sig.get("basis") == BASIS
    nifty = runner.ltp() if runner is not None else None
    nr = getattr(runner, "_nr", None) if runner is not None else None
    r = nr["last"] if nr else None
    sides = {}
    for side in SIDES:
        m = (sig.get(side) or {}) if live else {}
        w = m.get("w")
        sides[side] = {"phase": m.get("phase"), "low": m.get("low"), "high": m.get("high"), "low_t": m.get("low_t"), "high_t": m.get("high_t"),
                       "plan": plan_prem(m), "symbol": (w or {}).get("symbol"), "rsi": None if r is None else round(r, 2),
                       "ltp": runner.ltp(w["token"]) if runner is not None and w else None}
    p = u.get("position")
    pos = None
    if p:
        ltp = runner.ltp(p["token"]) if runner is not None else None
        left = p["lots"] - sum(g["lots"] for g in p["legs"])
        done = sum(g["pnl"] for g in p["legs"])
        pos = {**p, "ltp": ltp, "left": left, "nifty": nifty,
               "open_pnl": round(done + ((ltp - p["entry"]) * left * p["lot_size"] if ltp else 0.0), 2)}
    trades = []
    for t in u.get("trades", []):
        ch, sl = costs_of(t)
        trades.append({**t, "charges": ch, "slippage": sl, "net": round(t["pnl"] - ch - sl, 2)})
    return {"enabled": u["enabled"], "capital": u["capital"], "risk_pct": u["risk_pct"], "nifty": nifty, "rsi": None if r is None else round(r, 2), "sides": sides, "position": pos,
            "trades": trades, "count": len(trades), "wins": sum(1 for t in trades if t["net"] > 0),
            "gross": round(sum(t["pnl"] for t in trades), 2), "net": round(sum(t["net"] for t in trades), 2),
            "charges": round(sum(t["charges"] + t["slippage"] for t in trades), 2),
            "log": (sig.get("log") or [])[:40], "notes": u.get("log", [])[:40],
            "rules": {"tf": TF, "rsi": RSI_N, "oversold": OVERSOLD, "overbought": OVERBOUGHT, "near": NEAR, "near_ob": 100 - NEAR,
                      "rr": RR_BOOK, "book_pct": int(BOOK_PART * 100), "last_entry": LAST_ENTRY.strftime("%H:%M"), "exit_at": EXIT_AT.strftime("%H:%M")}}


def ha_bodies(cs: list[dict]) -> list[dict]:
    """Candles {t | time, open, high, low, close} as Heikin Ashi bodies for a chart (no wicks)."""
    out = heikin([{"t": c.get("t", c.get("time")), **c} for c in cs])
    return [{"time": h["t"] if isinstance(h["t"], int) else _ts(h["t"]), "open": round(h["open"], 2), "high": round(max(h["open"], h["close"]), 2),
             "low": round(min(h["open"], h["close"]), 2), "close": round(h["close"], 2)} for h in out]


def _with_forming(bars: list[dict], live: list[dict]) -> list[dict]:
    out = list(bars)
    if live:
        f = live[-1]
        t = dt.datetime(1970, 1, 1) + dt.timedelta(seconds=f["time"])
        if not out or t > out[-1]["t"]:
            out.append({"t": t, "open": f["open"], "high": f["high"], "low": f["low"], "close": f["close"]})
    return out


def option_chart(st: dict, u: dict, runner: Runner | None, side: str, now: dt.datetime, keep: int = 160) -> dict:
    """The option a side's setup is read on (the person's open option of that side while it is held): its 3-minute Heikin Ashi premium
    bodies (the signal's own candles, the forming one from the live ticks), RSI(28) of them, and the setup's or the trade's lines."""
    today = now.date()
    sig = st.get("signal") or {}
    m = (sig.get(side) or {}) if sig.get("day") == today.isoformat() and sig.get("basis") == BASIS else {}
    p = u.get("position")
    held = bool(p and p["side"] == side)
    w = ({k: p[k] for k in ("symbol", "strike", "expiry", "token")} if held else m.get("w"))
    if runner is None or not w:
        return {"side": side, "option": None, "candles": [], "rsi": [], "lines": [], "ltp": None}
    c = runner.calc.get(side)
    bars = c["bars"] if c and c["token"] == w["token"] else runner.premium_bars(w["token"], now)
    bars = _with_forming(bars, orl.candles(runner.feed.builder.minutes(w["token"]), today, TF))
    ha = heikin(bars)
    cut = max(0, len(ha) - keep)
    lines: list[dict] = []
    if held:
        left = p["lots"] - sum(g["lots"] for g in p["legs"])
        lines += [{"price": p["entry"], "title": f"BOUGHT {p['lots']} lots ({left} open)", "color": "#2563eb"},
                  {"price": p["stop"], "title": "SL", "color": "#dc2626"}]
        lines += ([{"price": p["target"], "title": f"1:{RR_BOOK:g} · {p['book_lots']} lots out", "color": "#d97706"}] if not p["legs"] else
                  [{"price": g["exit"], "title": f"SOLD {g['lots']} lots", "color": "#d97706"} for g in p["legs"]])
    else:
        pl = plan_prem(m)
        if pl:
            lines += [{"price": pl["entry"], "title": "BUY above (HIGH)", "color": "#2563eb"}, {"price": pl["stop"], "title": "SL (LOW)", "color": "#dc2626"},
                      {"price": pl["target"], "title": f"1:{RR_BOOK:g} · {int(BOOK_PART * 100)}%", "color": "#d97706"}]
        elif m.get("phase") in ("low", "up"):
            lines.append({"price": round(m["low"], 2), "title": "LOW", "color": "#7c3aed"})
            if m.get("phase") == "up" and m.get("high") is not None:
                lines.append({"price": round(m["high"], 2), "title": "HIGH (forming)", "color": "#64748b"})
    return {"side": side, "option": {**w, "held": held}, "candles": [
                {"time": _ts(h["t"]), "open": round(h["open"], 2), "high": round(max(h["open"], h["close"]), 2),
                 "low": round(min(h["open"], h["close"]), 2), "close": round(h["close"], 2)} for h in ha[cut:]],
            "lines": lines, "ltp": runner.ltp(w["token"]), "phase": m.get("phase")}


def chart(st: dict, u: dict, runner: Runner | None, today: dt.date, keep: int = 160) -> dict:
    """NIFTY's 3-minute Heikin Ashi bodies (the forming one too) and their RSI(28), which arms the setups."""
    if runner is None:
        return {"candles": [], "rsi": [], "lines": [], "ltp": None}
    fx = runner.orr._fx_for(today)
    now = dt.datetime.combine(today, dt.time(23, 59))       # every candle in hand, the forming one too
    bars = runner.orr._fresh_bars(fx, today, now)
    ha = heikin(bars)
    rs = rsi_series([h["close"] for h in ha])
    i0 = next((i for i, b in enumerate(bars) if b["t"].date() == today), len(bars))
    i0 = max(0, min(i0, len(bars) - keep))
    cs = [{"time": _ts(h["t"]), "open": round(h["open"], 2), "high": round(max(h["open"], h["close"]), 2),
           "low": round(min(h["open"], h["close"]), 2), "close": round(h["close"], 2)} for h in ha[i0:]]
    return {"candles": cs, "rsi": [{"time": _ts(ha[i]["t"]), "value": round(rs[i], 2)} for i in range(i0, len(ha)) if rs[i] is not None],
            "lines": [], "ltp": runner.ltp()}
