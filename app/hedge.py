"""Weekly Hedge (owner, 16 Dec 2026): a NIFTY weekly option-selling system with support / resistance lines each person draws by hand.

Rules (as the owner decided them)
  * Entry: the first session after a weekly expiry (Tuesday expiry -> Wednesday), at the close of the first 15-minute candle (09:30).
    One position at a time.
  * Which expiry: India VIX below 15 -> the week after (about 13 days); 15 or above -> the current week (about 6 days).
  * Both sides: SELL the OTM option priced closest to Rs 15.5 and BUY a further OTM hedge priced closest to Rs 4 (Rs 3-5), call and put.
  * Lines: each person draws any number of lines on the daily / weekly chart and drags them; the system reads them, it never draws them.
  * A 15-minute candle CLOSING below a line (support broken): the put side is closed; the call side is closed and a fresh Rs 15.5 call
    + Rs 4 hedge is sold (same expiry). Closing above a line (resistance broken): the call side is closed; the put side is closed and a
    fresh Rs 15.5 put + Rs 4 hedge is sold. Every further break does the same. There is no stop-loss: only the lines move the position.
  * Whatever is open at the expiry close settles at intrinsic value on the NIFTY close.
  * Size: the most lots whose worst case on one side (hedge distance minus the credit, times the lot) stays within 2% of the capital.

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
RISK_SHARE = 0.02
DEFAULT_CAPITAL = 10_000_000
MAX_LOTS = 60
SESSION_OPEN, SESSION_CLOSE = dt.time(9, 15), dt.time(15, 30)
ENTRY_BAR = dt.time(9, 30)
LAST_ENTRY = dt.time(15, 0)          # an entry missed at 09:30 (app restarted) is still taken until 15:00 that day
MAX_LINES = 40
POLL_SECONDS = 3.0


# ------------------------------------------------------------------------------------------------------------------ pure rules (tested)
def choose_expiry(expiries: list[dt.date], today: dt.date, vix: float) -> dt.date | None:
    fut = sorted(e for e in expiries if e > today)
    if not fut:
        return None
    if vix < VIX_CUT:
        return fut[1] if len(fut) > 1 else None
    return fut[0]


def pick_legs(rows: list[dict], spot: float, opt: str) -> tuple[dict, dict] | None:
    """rows: [{strike, ltp, token, symbol}] of ONE option type. Sell = OTM priced closest to Rs 15.5, hedge = further OTM closest to Rs 4."""
    otm = [r for r in rows if r.get("ltp") and ((r["strike"] > spot) if opt == "CE" else (r["strike"] < spot))]
    if not otm:
        return None
    sell = min(otm, key=lambda r: (abs(r["ltp"] - SELL_TARGET), abs(r["strike"] - spot)))
    if not SELL_BAND[0] <= sell["ltp"] <= SELL_BAND[1]:
        return None
    far = [r for r in otm if (r["strike"] > sell["strike"] if opt == "CE" else r["strike"] < sell["strike"])]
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


def plan(event: str) -> tuple[str, str]:
    """(side closed for good, side rolled): support broken -> put out, call rolled; resistance broken -> call out, put rolled."""
    return ("PE", "CE") if event == "support" else ("CE", "PE")


def lots_for(capital: float, lot_size: int, sides: list[tuple[dict, dict]]) -> int:
    """The most lots whose worst one-side loss stays within 2% of the capital (only one side can lose at expiry)."""
    worst = 0.0
    for sell, hedge in sides:
        worst = max(worst, (abs(hedge["strike"] - sell["strike"]) - (sell["ltp"] - hedge["ltp"])) * lot_size)
    if worst <= 0:
        return 1
    return max(1, min(MAX_LOTS, math.floor(capital * RISK_SHARE / worst)))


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


def side_pnl(leg_pair: dict, prices: dict) -> float | None:
    """Rupee P&L of one open side at the given prices {token: ltp}."""
    s, h = leg_pair["sell"], leg_pair["hedge"]
    ps, ph = prices.get(s["token"]), prices.get(h["token"])
    if ps is None or ph is None:
        return None
    return ((s["price"] - ps) - (h["price"] - ph)) * leg_pair["qty"]


# ------------------------------------------------------------------------------------------------------------------ state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"users": {}, "seen_expiries": [], "log": []}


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
    before = {(x["id"], x["price"]) for x in u["lines"]}
    after = {(x["id"], x["price"]) for x in clean}
    u["lines"] = clean
    if before != after:
        note(u, "lines: " + (", ".join(f"{x['price']:.0f} ({'weekly' if x['tf'] == 'W' else 'daily'})" for x in sorted(clean, key=lambda x: -x["price"])) or "none"), now)


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    """Polls every few seconds in NSE hours: entry on the session after an expiry, a line check at every 15-minute close, settlement at expiry."""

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
        ex = dt.date.fromisoformat(pos["expiry"])
        spot, lot, rows = await self.chain(ex)
        pk = pick_legs([r for r in rows if r["opt"] == opt], spot, opt)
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
        note(u, f"{why}: SELL {opt} {sell['strike']:.0f} @ {sell['ltp']:.2f}, BUY {opt} {hedge['strike']:.0f} @ {hedge['ltp']:.2f}, "
                f"{pos['lots']} lot ({qty} qty), NIFTY {spot:.2f}", now)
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
    async def enter(self, u: dict, now: dt.datetime, vix: float, spot_bar: float) -> None:
        exps = await asyncio.to_thread(self.expiries)
        ex = choose_expiry(exps, now.date(), vix)
        if ex is None:
            note(u, f"entry skipped: no expiry to use (VIX {vix:.2f})", now)
            return
        spot, lot, rows = await self.chain(ex)
        ce = pick_legs([r for r in rows if r["opt"] == "CE"], spot, "CE")
        pe = pick_legs([r for r in rows if r["opt"] == "PE"], spot, "PE")
        if not ce or not pe:
            note(u, f"entry waits: the live {ex} chain has no Rs 15-16 / Rs 3-5 pair on {'call' if not ce else 'put'} side yet", now)
            return
        lots = lots_for(u.get("capital") or DEFAULT_CAPITAL, lot, [ce, pe])
        u["position"] = {"id": uuid.uuid4().hex[:10], "expiry": ex.isoformat(), "vix": round(vix, 2), "lots": lots, "lot_size": lot,
                         "opened": now.strftime("%Y-%m-%d %H:%M"), "spot": spot_bar, "sides": {}, "realized": 0.0, "credit": 0.0,
                         "breaks": [], "rolls": 0}
        note(u, f"ENTRY: VIX {vix:.2f} -> expiry {ex.strftime('%d %b')} ({'VIX below 15: the week after' if vix < VIX_CUT else 'VIX 15 or more: current week'})"
                f", {lots} lot (2% of Rs {u.get('capital') or DEFAULT_CAPITAL:,.0f})", now)
        await self.open_side(u, "CE", now, "entry")
        await self.open_side(u, "PE", now, "entry")

    async def on_break(self, u: dict, event: str, close: float, line: float, now: dt.datetime) -> None:
        pos = u["position"]
        out, roll = plan(event)
        why = f"{event} {line:.0f} broken (15-min close {close:.2f})"
        pos["breaks"].append({"t": now.strftime("%Y-%m-%d %H:%M"), "event": event, "line": line, "close": close})
        ok = self.close_side(u, out, now, why)
        ok = self.close_side(u, roll, now, why) and ok
        if ok and await self.open_side(u, roll, now, f"roll after {event} break"):
            pos["rolls"] = pos.get("rolls", 0) + 1

    def settle(self, u: dict, close: float, now: dt.datetime) -> None:
        pos = u["position"]
        for opt in list(pos["sides"]):
            self.close_side(u, opt, now, "expiry settlement", settle=close)
        cyc = {k: pos.get(k) for k in ("id", "expiry", "vix", "lots", "opened", "realized", "rolls")}
        cyc["breaks"] = len(pos.get("breaks", []))
        cyc["closed"] = now.strftime("%Y-%m-%d %H:%M")
        cyc["legs"] = pos.get("closed_legs", [])
        u["cycles"].insert(0, cyc)
        del u["cycles"][200:]
        note(u, f"EXPIRY {pos['expiry']}: NIFTY closed {close:.2f}, week P&L Rs {pos.get('realized', 0):,.0f}", now)
        u["position"] = None

    # ---- the loop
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

    async def step(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, _last_session_before, market_open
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
        seen = set(st.get("seen_expiries", []))
        if exps and exps[0].isoformat() not in seen:
            seen.add(exps[0].isoformat())
            st["seen_expiries"] = sorted(seen)[-60:]
        prev = _last_session_before(today)
        # the session after an expiry; before the first expiry has been seen here (a fresh install), a Tuesday counts as one
        entry_day = prev.isoformat() in seen or (prev.weekday() == 1 and all(e >= today.isoformat() for e in seen))
        bars = self._bars(today)
        done = sorted(b for b in bars if b <= now - dt.timedelta(seconds=3))
        changed = False
        for uid in list(st.get("users", {})):
            u = user_state(st, uid)
            try:
                changed |= await self._user_step(u, now, done, bars, entry_day)
            except Exception:
                log.exception("hedge: step failed for %s", uid[:8])
        if changed or len(seen) != len(set(load_state().get("seen_expiries", []))):
            save_state(st)

    async def _user_step(self, u: dict, now: dt.datetime, done: list, bars: dict, entry_day: bool) -> bool:
        pos = u.get("position")
        if not u.get("enabled") and not pos:
            return False                           # switched off: no new entry (an open position is still managed till its expiry)
        today = now.date()
        changed = False
        if pos:
            self.pin([leg["token"] for s in pos["sides"].values() for leg in (s["sell"], s["hedge"])])
            ex = dt.date.fromisoformat(pos["expiry"])
            # expiry close: settle on the 15:30 bar
            if today >= ex and now.time() >= SESSION_CLOSE:
                close = bars.get(dt.datetime.combine(ex, SESSION_CLOSE)) or self.ltp(NIFTY_TOKEN)
                if close:
                    self.settle(u, float(close), now)
                    return True
            if today > ex:
                close = self.ltp(NIFTY_TOKEN)
                note(u, "expiry passed while the app was down: settled at the last NIFTY price seen", now)
                if close:
                    self.settle(u, float(close), now)
                    return True
            for opt in list(pos.get("pending", [])):
                if now.time() < dt.time(15, 25):
                    changed |= await self.open_side(u, opt, now, "retry")
            last = pos.get("last_bar")
            for b in done:
                key = b.strftime("%Y-%m-%d %H:%M")
                if last and key <= last:
                    continue
                if b.time() == SESSION_CLOSE and b.date() == ex:
                    break                          # the expiry close is a settlement, not a line check
                close = bars[b]
                lines = [x["price"] for x in u["lines"]]
                ev = crossed(pos.get("last_close"), close, lines)
                if ev:
                    hit = [x for x in lines if (pos["last_close"] >= x > close) or (pos["last_close"] <= x < close)]
                    line = max(hit) if ev == "support" else min(hit)
                    await self.on_break(u, ev, close, line, b)
                pos["last_bar"], pos["last_close"] = key, close
                changed = True
            return changed
        if not entry_day or now.time() < ENTRY_BAR or now.time() > LAST_ENTRY:
            return False
        if any(c.get("opened", "")[:10] == today.isoformat() for c in u["cycles"]):
            return False                           # already traded (and settled) a cycle that began today
        bar = dt.datetime.combine(today, ENTRY_BAR)
        if bar not in bars and now.time() < dt.time(9, 32):
            return False
        vix = self._vix()
        if vix is None:
            if not u["log"] or "no India VIX" not in u["log"][0]["msg"]:
                note(u, "entry waits: no India VIX price yet", now)
            return False
        await self.enter(u, now, vix, bars.get(bar) or self.ltp(NIFTY_TOKEN) or 0.0)
        if u.get("position"):
            pos = u["position"]
            last = max((b for b in done), default=None)
            if last is not None:
                pos["last_bar"], pos["last_close"] = last.strftime("%Y-%m-%d %H:%M"), bars[last]
            return True
        return True

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        await asyncio.sleep(20)
        while True:
            try:
                async with self.lock:
                    await self.step(now_ist())
            except Exception:
                log.exception("hedge loop step failed")
            await asyncio.sleep(POLL_SECONDS)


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
        out_pos = {**{k: v for k, v in pos.items() if k not in ("sides",)}, "sides": sides, "open_pnl": round(open_pnl, 2),
                   "total": round(open_pnl + (pos.get("realized") or 0.0), 2)}
    booked = sum(c.get("realized") or 0.0 for c in u.get("cycles", []))
    return {"enabled": u.get("enabled", False), "capital": u.get("capital", DEFAULT_CAPITAL), "lines": u.get("lines", []), "position": out_pos,
            "cycles": u.get("cycles", [])[:52], "booked": round(booked, 2), "log": u.get("log", [])[:100],
            "rules": {"sell": SELL_TARGET, "hedge": HEDGE_TARGET, "vix_cut": VIX_CUT, "risk": RISK_SHARE}}
