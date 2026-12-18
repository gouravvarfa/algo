"""One Red (owner, 17-18 Dec 2026): a NIFTY 3-minute system that BUYS the NIFTY ATM call. PAPER only.

Rules (as the owner gave them)
  * 3-minute candles of the NIFTY index from 09:15. Two or more GREEN candles (close > open) in a row, then ONE RED candle (close < open):
    that red candle is the setup. A doji (close == open) neither adds to the green run nor breaks it.
  * Entry: the moment NIFTY trades above the red candle's HIGH -> BUY the ATM call (the strike nearest NIFTY then) of the nearest weekly
    expiry (on the expiry day itself: the next one). If the next candle does not break the high, a later one still may. The setup is
    cancelled only when a SECOND red candle closes before the entry; a break of the red low does not cancel it.
  * Exit, read on NIFTY: stop = the red candle's LOW; target = entry + 2 x (entry - stop) (1:2). The call is sold at its live price.
  * Size (owner: "1 crore capital hai ... 1 percent risk par kitne lots", "sab nahi use karna"): only risk% of the capital is put at risk
    (1% of Rs 1 crore = Rs 1 lakh). An ATM call moves about half as much as NIFTY, so the loss at the stop per lot is about
    DELTA x (entry - stop) x lot size; lots = floor(risk / that), and never more than the capital can pay for in premium.
    The page shows the lots, the premium it uses and the rupee risk the moment a setup forms; at the entry they are worked out again.
  * Defaults added (owner did not object): no new entry after 15:00, an open trade is closed at 15:15, one trade at a time.

The signal is the market's (one for everybody); each person has their own switch, capital, risk % and paper trades.
PAPER ONLY: fills are the call's live tick price; nothing here sends an order to any broker.
Candles are built from the live tick feed: after an app restart the green run counts again from the restart (no candle is guessed).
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

STATE_PATH = Path("data/one_red/state.json")
SYMBOL = "NIFTY"
TOKEN = "99926000"
DEFAULT_LOT = 65
DEFAULT_CAPITAL = 10_000_000
DEFAULT_RISK_PCT = 1.0
DELTA = 0.5                            # an ATM call moves about half of NIFTY's move: the loss at the stop is estimated with it
MIN_GREENS = 2
RR = 2.0
SESSION_OPEN, LAST_ENTRY, EXIT_AT, SESSION_CLOSE = dt.time(9, 15), dt.time(15, 0), dt.time(15, 15), dt.time(15, 30)
POLL_SECONDS = 2.0


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
def three_min_bars(minutes: list[tuple], day: dt.date, now: dt.datetime) -> list[dict]:
    """Completed 3-minute candles of `day` (09:15, 09:18, ...) from 1-minute bars (t, o, h, l, c). A candle counts only once its 3 minutes are
    over (its end <= now)."""
    out: dict[dt.datetime, dict] = {}
    for m in minutes:
        t = m[0].replace(tzinfo=None) if m[0].tzinfo else m[0]
        if t.date() != day or not (SESSION_OPEN <= t.time() < SESSION_CLOSE):
            continue
        k = (t.hour * 60 + t.minute - (9 * 60 + 15)) // 3
        start = dt.datetime.combine(day, SESSION_OPEN) + dt.timedelta(minutes=3 * k)
        b = out.get(start)
        if b is None:
            out[start] = {"t": start, "open": m[1], "high": m[2], "low": m[3], "close": m[4]}
        else:
            b["high"], b["low"], b["close"] = max(b["high"], m[2]), min(b["low"], m[3]), m[4]
    now = now.replace(tzinfo=None) if now.tzinfo else now
    return [b for s, b in sorted(out.items()) if s + dt.timedelta(minutes=3) <= now]


def sizing(capital: float, risk_pct: float, entry: float, stop: float, lot: int, premium: float | None) -> dict:
    """Lots for one trade: risk% of the capital / (DELTA x stop distance x lot), never more than the capital pays for in premium."""
    pts = round(entry - stop, 2)
    budget = capital * risk_pct / 100.0
    per_lot = DELTA * pts * lot
    by_risk = math.floor(budget / per_lot) if per_lot > 0 else 0
    by_cash = math.floor(capital / (premium * lot)) if premium and lot else by_risk
    lots = max(0, min(by_risk, by_cash))
    return {"risk_pts": pts, "lots": lots, "qty": lots * lot, "risk_rs": round(lots * per_lot, 2), "budget": round(budget, 2),
            "premium": premium, "premium_rs": round(lots * lot * premium, 2) if premium else None,
            "target": round(entry + RR * pts, 2), "cash_capped": lots < by_risk}


def on_bar(sig: dict, bar: dict, flat: bool) -> str | None:
    """One completed 3-minute candle through the setup machine. sig: {greens, setup}. `flat` = nobody holds a One Red trade.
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
        ok = sig.get("greens", 0) >= MIN_GREENS and bar["high"] > bar["low"] and (bar["t"] + dt.timedelta(minutes=3)).time() <= LAST_ENTRY
        sig["greens"] = 0
        if ok:
            sig["setup"] = {"t": bar["t"].strftime("%Y-%m-%d %H:%M"), "high": bar["high"], "low": bar["low"]}
            return "setup"
    return None


def pick_expiry(expiries: list[dt.date], today: dt.date) -> dt.date | None:
    """The nearest weekly expiry; on the expiry day itself the next one."""
    fut = sorted(e for e in expiries if e > today)
    return fut[0] if fut else None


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
        self.atm_now: dict | None = None    # the ATM call last read (for the page's premium estimate)

    @property
    def feed(self):
        return self.engine.feed

    def ltp(self, token: str = TOKEN) -> float | None:
        t = self.feed.latest.get(str(token))
        return float(t.ltp) if t is not None and t.ltp else None

    def pin(self, token: str) -> None:
        from app.options import api as options_api
        options_api._PINS[str(token)] = time.time()
        options_api._OPTION_TOKENS.add(str(token))
        options_api._TOKEN_EXCH[str(token)] = "NFO"
        self.feed.subscribe_many("NFO", [str(token)])

    async def atm_call(self, today: dt.date) -> dict | None:
        """The live ATM call of the nearest weekly expiry (subscribes the chain): {strike, token, symbol, expiry, ltp, lot}. None = no live price yet."""
        from app.options import api as options_api, master
        info = await asyncio.to_thread(master.load_underlying, SYMBOL)
        ex = pick_expiry(master.expiries(info), today)
        if ex is None:
            return None
        r = await options_api.live_chain(symbol=SYMBOL, expiry=ex.isoformat())
        if r.get("expiry") != ex.isoformat():
            return None
        lot = int(r.get("lot_size") or DEFAULT_LOT)
        self.lot_size = lot
        row = next((x for x in r["rows"] if x["strike"] == r["atm"]), None)
        ce = (row or {}).get("CE") or {}
        if not ce.get("ltp") or ce.get("src") != "live":
            return None
        sym = next((c.symbol for c in info.contracts if str(c.token) == str(ce["token"])), str(ce["token"]))
        self.atm_now = {"strike": r["atm"], "token": str(ce["token"]), "symbol": sym, "expiry": ex.isoformat(), "ltp": float(ce["ltp"]), "lot": lot}
        return self.atm_now

    async def step(self, st: dict, now: dt.datetime, price: float | None, bars: list[dict]) -> bool:
        """One poll: exits, an entry at the live price, then any newly completed 3-minute candles. Returns True when the state changed."""
        sig = st.setdefault("signal", {})
        today = now.date().isoformat()
        changed = False
        if sig.get("day") != today:
            sig.update({"day": today, "greens": 0, "setup": None, "last_bar": None})
            changed = True
        users = [user_state(st, uid) for uid in list(st.get("users", {}))]
        # ---- exits, read on NIFTY (every open paper trade, also when its owner switched off)
        for u in users:
            p = u.get("position")
            if not p:
                continue
            self.pin(p["token"])
            why = p.get("exit_due")
            if why is None and price is not None:
                why = "STOP" if price <= p["stop"] else "TARGET" if price >= p["target"] else "15:15" if now.time() >= EXIT_AT else None
            if why is None and p["entered"][:10] != today:
                why = "NEXT DAY"                           # never carried overnight (the app was down at 15:15)
            if why:
                fill = self.ltp(p["token"])
                if fill is None:
                    p["exit_due"] = why
                    note(u, f"exit ({why}) waits for a live price of {p['symbol']}", now)
                else:
                    self._close(u, now, fill, why, price)
                changed = True
        # ---- entry at the live price
        setup = sig.get("setup")
        if setup and price is not None:
            if now.time() > LAST_ENTRY:
                sig["setup"] = None
                signal_note(sig, f"setup {setup['t'][11:]} cancelled: no entry after 15:00", now)
                changed = True
            elif price > setup["high"]:
                want = [u for u in users if u.get("enabled") and not u.get("position")]
                call = await self.atm_call(now.date()) if want else None
                if want and call is None:
                    signal_note(sig, f"NIFTY {price:,.2f} broke the red high {setup['high']:,.2f}: waiting for a live ATM call price", now)
                    return True                            # the setup stays: tried again at the next poll
                for u in want:
                    self._open(u, now, price, setup, call)
                sig["setup"], sig["greens"] = None, 0
                signal_note(sig, f"entry: NIFTY {price:,.2f} broke the red high {setup['high']:,.2f} (red candle {setup['t'][11:]})"
                                 + (f": BUY {call['symbol']} @ {call['ltp']:,.2f}" if call else ""), now)
                changed = True
        # ---- newly completed 3-minute candles
        flat = not any(u.get("position") for u in users)
        for b in bars:
            key = b["t"].strftime("%Y-%m-%d %H:%M")
            if sig.get("last_bar") and key <= sig["last_bar"]:
                continue
            had = sig.get("setup")
            ev = on_bar(sig, b, flat)
            sig["last_bar"] = key
            changed = True
            if ev == "setup":
                s = sig["setup"]
                signal_note(sig, f"setup: red candle {key[11:]} high {s['high']:,.2f} low {s['low']:,.2f} after {MIN_GREENS}+ greens: "
                                 f"BUY the ATM call when NIFTY trades above {s['high']:,.2f}", now)
                try:
                    await self.atm_call(now.date())        # subscribe the chain now, so the call has a live price at the break
                except Exception:
                    pass
            elif ev == "cancel":
                signal_note(sig, f"setup {had['t'][11:]} cancelled: a second red candle closed at {key[11:]}", now)
        return changed

    def _open(self, u: dict, now: dt.datetime, price: float, setup: dict, call: dict) -> None:
        z = sizing(u["capital"], u["risk_pct"], price, setup["low"], call["lot"], call["ltp"])
        if z["lots"] < 1:
            note(u, f"entry skipped at NIFTY {price:,.2f}: a stop {z['risk_pts']:,.2f} points away needs more than {u['risk_pct']:g}% for even 1 lot", now)
            return
        self.pin(call["token"])
        u["position"] = {"id": uuid.uuid4().hex[:8], "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "nifty_entry": round(price, 2),
                         "stop": setup["low"], "target": z["target"], "red": setup, "strike": call["strike"], "token": call["token"],
                         "symbol": call["symbol"], "expiry": call["expiry"], "entry": call["ltp"], "lots": z["lots"], "lot_size": call["lot"],
                         "qty": z["qty"], "risk_rs": z["risk_rs"], "premium_rs": z["premium_rs"], "cash_capped": z["cash_capped"]}
        note(u, f"BUY {call['symbol']} {z['lots']} lots ({z['qty']}) @ {call['ltp']:,.2f} = Rs {z['premium_rs']:,.0f} premium; NIFTY {price:,.2f}, "
                f"stop {setup['low']:,.2f} ({z['risk_pts']:,.2f} pts, about Rs {z['risk_rs']:,.0f} at risk), target {z['target']:,.2f}"
                + (" - lots cut to what the capital pays for" if z["cash_capped"] else ""), now)

    def _close(self, u: dict, now: dt.datetime, fill: float, why: str, nifty: float | None) -> None:
        p = u["position"]
        pts = round(fill - p["entry"], 2)
        tr = {**{k: p[k] for k in ("id", "entered", "symbol", "strike", "expiry", "entry", "nifty_entry", "stop", "target", "lots", "qty", "risk_rs", "premium_rs")},
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "exit": round(fill, 2), "nifty_exit": nifty, "why": why, "pts": pts, "pnl": round(pts * p["qty"], 2)}
        u["trades"].insert(0, tr)
        del u["trades"][500:]
        u["position"] = None
        note(u, f"EXIT {why}: SELL {p['symbol']} @ {fill:,.2f} ({pts:+,.2f}), Rs {tr['pnl']:+,.0f}" + (f"; NIFTY {nifty:,.2f}" if nifty else ""), now)

    async def tick(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        if not market_open(now, NSE):
            return
        self.feed.subscribe("NSE", TOKEN)
        bars = three_min_bars(self.feed.builder.minutes(TOKEN), now.date(), now)
        st = load_state()
        if await self.step(st, now, self.ltp(), bars):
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


# ------------------------------------------------------------------------------------------------------------------ view
def view(st: dict, u: dict, runner: Runner | None, today: dt.date) -> dict:
    sig = st.get("signal") or {}
    price = runner.ltp() if runner is not None else None
    lot = runner.lot_size if runner is not None else DEFAULT_LOT
    atm = runner.atm_now if runner is not None else None
    setup = sig.get("setup") if sig.get("day") == today.isoformat() else None
    plan = {**setup, **sizing(u["capital"], u["risk_pct"], setup["high"], setup["low"], lot, (atm or {}).get("ltp"))} if setup else None
    if plan is not None and atm:
        plan["call"] = {k: atm[k] for k in ("symbol", "strike", "expiry", "ltp")}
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
            "rules": {"min_greens": MIN_GREENS, "rr": RR, "last_entry": LAST_ENTRY.strftime("%H:%M"), "exit_at": EXIT_AT.strftime("%H:%M"), "delta": DELTA}}
