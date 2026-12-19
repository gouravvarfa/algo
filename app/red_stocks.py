"""One Red Stocks (owner, 19 Dec 2026): bullish F&O stocks picked LIVE in the market, One Red on their STOCK FUTURE. PAPER only.

What the owner asked for
  * "ese stocks ... jo khase uppar chal rahe hai jaise sunpharma", "jo all time high chal rahe hai", "bullish hai bhot jada like a volume
    shoker", "baki sare time frame rsi 60 ke uppar ho 15 minute hai hourly hai daily hai weekly hai or monthly", "5 minute par" RSI 40 ke
    aas paas, algo = One Red, "bus future par karna", "stocks live market me chunna hai" (not at the end of the day).
  * Data (owner: "angel one option choose karenge toh waha angelone ka ... sahi wala ... sahi ke liya, dono seperate rahenge"): a person who
    chose Sahi market data is scanned, charted and traded on Sahi's candles and ticks; a person on Angel One on Angel One's. The two run as
    separate pipelines (Pipe); a pipeline works only while someone on it has One Red Stocks switched on or holds a trade.
  * "itne ache se organized karna ki koi bhi dependency or latency or slow down system na aaye": the scan runs in its own background task,
    paced well below each source's candle limit (it never holds the trading loop); all the live checks use memory only; the state file is
    written only when something changed.

Rules (values the owner gave; the rest chosen here and shown on the page)
  1. Universe: today's F&O stocks (app/fo_list.py).
  2. Once a day (from 09:00): about 5 years of daily candles per stock -> the all-time high of that history, the 20-day average volume, and
     the daily / weekly / monthly closes. A wide pool is kept (daily RSI > POOL_RSI and within POOL_ATH_PCT of the high).
  3. Every SCAN_EVERY minutes: the pool's 5-minute candles (10 days); 15-minute and 1-hour candles are built from them (aligned to 09:15).
  4. LIVE list (re-checked every few seconds with the live price): RSI(14) > BIG_RSI on 15m, 1h, daily, weekly AND monthly; price within
     ATH_PCT of the all-time high; volume shocker = today's volume so far >= VOL_X x the 20-day average for the same part of the session.
  5. Trade (One Red on the stock future's own 5-minute candles): 1+ green then one red -> taken only if the stock is on the live list and its
     5-minute RSI is in one of RSI5_ZONES (38-45 or 58-65) at that red candle. BUY the future above the red high; stop = red low; the stop locks
     at 1:1.5, then 1:2, 1:3 ...; no entry after 15:00; out at 15:15.
     No follow-through (owner, 19 Dec 2026, as in One Red): only the 5-minute candle right after the red may enter; it must open above the
     red low and never go more than 1 point (R.NFT_POINTS) below it, else the setup is dropped.
  6. Size: risk% of the capital / (stop points x lot); the margin (MARGIN_PCT of the contract value) of one trade is at most capital / MAX_OPEN;
     at most MAX_OPEN trades open at once; one trade per stock.
PAPER ONLY: nothing here sends an order to a broker.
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

from app import one_red as R
from app.auto_picks import rsi_wilder

log = logging.getLogger(__name__)

STATE_PATH = Path("data/red_stocks/state.json")
SOURCES = ("sahi", "angel")
TF = 5
BIG_RSI = 60.0                       # 15m, 1h, daily, weekly, monthly
RSI5_ZONES = ((38.0, 45.0), (58.0, 65.0))   # 5-minute RSI at the red candle: "40 ke aas paas", and also 58-65 (owner, 19 Dec 2026:
                                            # "rsi 38 45 par le hi le par wah 58 65 par bhi lele")
ATH_PCT = 5.0                        # within 5% of the all-time high
VOL_X = 2.0                          # volume shocker
POOL_RSI, POOL_ATH_PCT = 50.0, 12.0  # the wide pool the intraday scan watches
DAILY_DAYS = 1900                    # about 5 years: the "all-time" high of that history
INTRA_DAYS = 10                      # 5-minute history (enough for the 1-hour RSI)
SCAN_EVERY = 5 * 60
PACE = {"sahi": 1.2, "angel": 3.0}   # seconds between this module's candle requests: well under each source's limit, room for everyone else
DEFAULT_CAPITAL, DEFAULT_RISK_PCT = 10_000_000, 1.0
MAX_OPEN = 5
MARGIN_PCT = 20.0
SESSION_MIN = 375                    # 09:15 - 15:30
EVAL_EVERY = 5.0                     # seconds between live-list checks


# ------------------------------------------------------------------------------------------------------------------ pure maths (tested)
def group_bars(rows: list[tuple], tf: int) -> list[tuple]:
    """(t, o, h, l, c, v) 5-minute rows -> tf-minute rows aligned to 09:15 each day (the forming one included)."""
    out: dict = {}
    for t, o, h, l, c, v in rows:
        k = (t.hour * 60 + t.minute - 555) // tf
        if k < 0:
            continue
        start = dt.datetime.combine(t.date(), R.SESSION_OPEN) + dt.timedelta(minutes=tf * k)
        b = out.get(start)
        out[start] = [o, h, l, c, v] if b is None else [b[0], max(b[1], h), min(b[2], l), c, b[4] + v]
    return [(s, *b) for s, b in sorted(out.items())]


def period_key(d: dt.date, kind: str) -> tuple:
    return (d.isocalendar()[0], d.isocalendar()[1]) if kind == "W" else (d.year, d.month)


def period_last(daily: list[tuple], kind: str) -> list[tuple]:
    """Daily (date, close) -> [(week or month key, last close)], oldest first."""
    out: dict = {}
    for d, c in daily:
        out[period_key(d, kind)] = c
    return sorted(out.items())


def with_today(periods: list[tuple], today: dt.date, kind: str, price: float) -> list[float]:
    """The period closes with today's live price as the current week's / month's close."""
    k = period_key(today, kind)
    cl = [c for _, c in periods]
    return cl[:-1] + [price] if periods and periods[-1][0] == k else cl + [price]


def history(daily: list[tuple], highs_max: float, vols: list[float]) -> dict:
    """A stock's daily-side history, worked out ONCE a day (evaluate() then only adds the live price)."""
    return {"d_closes": [c for _, c in daily][-400:], "wk": period_last(daily, "W")[-300:], "mo": period_last(daily, "M"),
            "ath": highs_max, "avg_vol": (sum(vols[-20:]) / len(vols[-20:])) if vols else 0.0, "bars5": []}


def rsi_live(closes: list[float], price: float | None, same_period: bool) -> float | None:
    """RSI(14) with the live price: it replaces the last close when the last bar is the current one, else it is added."""
    if price is None:
        return rsi_wilder(closes)
    cl = closes[:-1] + [price] if same_period and closes else closes + [price]
    return rsi_wilder(cl)


def rsi5_in_zone(v: float | None) -> bool:
    return v is not None and any(lo <= v <= hi for lo, hi in RSI5_ZONES)


def evaluate(h: dict, price: float, now: dt.datetime) -> dict:
    """One stock's live check (memory only). h: see history(); bars5 = the 5-minute rows (t, o, h, l, c, v) of the last days."""
    today = now.date()
    out = {"price": price}
    out["rsi_d"] = rsi_live(h["d_closes"], price, False)
    out["rsi_w"] = rsi_wilder(with_today(h["wk"], today, "W", price))
    out["rsi_m"] = rsi_wilder(with_today(h["mo"], today, "M", price))
    bars = h.get("bars5") or []
    for tf, key in ((15, "rsi_15"), (60, "rsi_1h"), (5, "rsi_5")):
        g = group_bars(bars, tf) if tf != 5 else bars
        cl = [b[4] for b in g]
        cur = bool(g) and g[-1][0] + dt.timedelta(minutes=tf) > now          # the forming bar is the last one
        out[key] = rsi_live(cl[-300:], price, cur)
    ath = max(h["ath"], max((b[2] for b in bars if b[0].date() == today), default=0.0), price)
    out["ath"], out["ath_gap"] = ath, round((ath - price) / ath * 100, 2) if ath else None
    vol = sum(b[5] for b in bars if b[0].date() == today)
    mins = max(5, min(SESSION_MIN, (now.hour * 60 + now.minute) - 555))
    exp = h["avg_vol"] * mins / SESSION_MIN if h.get("avg_vol") else 0
    out["vol_x"] = round(vol / exp, 2) if exp else None
    big = [out[k] for k in ("rsi_15", "rsi_1h", "rsi_d", "rsi_w", "rsi_m")]
    out["big_ok"] = all(x is not None and x > BIG_RSI for x in big)
    out["ath_ok"] = out["ath_gap"] is not None and out["ath_gap"] <= ATH_PCT
    out["vol_ok"] = out["vol_x"] is not None and out["vol_x"] >= VOL_X
    out["live"] = out["big_ok"] and out["ath_ok"] and out["vol_ok"]
    out["rsi5_ok"] = rsi5_in_zone(out["rsi_5"])
    return out


def in_pool(h: dict, last_close: float) -> bool:
    r = rsi_wilder(h["d_closes"])
    return r is not None and r > POOL_RSI and h["ath"] > 0 and (h["ath"] - last_close) / h["ath"] * 100 <= POOL_ATH_PCT


def size_future(capital: float, risk_pct: float, entry: float, stop: float, lot: int) -> dict:
    """Lots: risk% of capital / (stop points x lot), and the margin (MARGIN_PCT of contract value) within capital / MAX_OPEN."""
    pts = round(entry - stop, 2)
    by_risk = math.floor(capital * risk_pct / 100 / (pts * lot)) if pts > 0 and lot else 0
    by_margin = math.floor((capital / MAX_OPEN) / (entry * lot * MARGIN_PCT / 100)) if entry > 0 and lot else 0
    lots = max(0, min(by_risk, by_margin))
    return {"lots": lots, "qty": lots * lot, "risk_pts": pts, "risk_rs": round(lots * lot * pts, 2), "margin_capped": lots < by_risk,
            "margin_rs": round(lots * lot * entry * MARGIN_PCT / 100, 2), "target": round(entry + R.level_mult(1) * pts, 2)}


def trail(p: dict, price: float) -> list[int]:
    """The One Red ladder on the future: at 1:1.5 the stop locks there, then 1:2, 1:3 ..."""
    r, e, hit = p["r_pts"], p["entry"], []
    if r <= 0:
        return hit
    while price >= e + R.level_mult(p["level"] + 1) * r:
        p["level"] += 1
        p["stop"] = round(e + R.level_mult(p["level"]) * r, 2)
        hit.append(p["level"])
    p["target"] = round(e + R.level_mult(p["level"] + 1) * r, 2)
    p["lock"], p["next"] = (R.rr_text(p["level"]) if p["level"] else None), R.rr_text(p["level"] + 1)
    return hit


def est_costs(entry: float, exit_: float, qty: int) -> dict:
    """Stock futures, one round trip: STT 0.02% of the sell, exchange 0.00173% and SEBI 0.0001% of buy + sell, stamp 0.002% of the buy,
    Rs 40 brokerage, GST 18% on brokerage + exchange + SEBI; slippage 0.02% of the value each side (paper fills at the tick)."""
    b, s = entry * qty, exit_ * qty
    ex, sebi = 0.0000173 * (b + s), 0.000001 * (b + s)
    charges = 0.0002 * s + ex + sebi + 0.00002 * b + 40 + 0.18 * (40 + ex + sebi)
    return {"charges": round(charges, 2), "slippage": round(0.0002 * (b + s), 2)}


def pick_contract(contracts: list[dict], today: dt.date) -> dict | None:
    """The nearest stock future ({token, symbol, expiry, lot}); on its expiry day the next one."""
    live = sorted((c for c in contracts if str(c["expiry"]) > today.isoformat()), key=lambda c: str(c["expiry"]))
    return live[0] if live else None


# ------------------------------------------------------------------------------------------------------------------ state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"users": {}, "sources": {}}


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(STATE_PATH)


def user_state(st: dict, uid: str) -> dict:
    u = st.setdefault("users", {}).setdefault(uid, {})
    for k, v in (("enabled", False), ("capital", DEFAULT_CAPITAL), ("risk_pct", DEFAULT_RISK_PCT), ("positions", {}), ("trades", []), ("log", [])):
        u.setdefault(k, v)
    return u


def src_state(st: dict, name: str) -> dict:
    s = st.setdefault("sources", {}).setdefault(name, {})
    s.setdefault("sig", {})
    s.setdefault("log", [])
    return s


# ------------------------------------------------------------------------------------------------------------------ one data source
class Pipe:
    """Everything of one source (Sahi or Angel One): its contracts, histories, live list and setups. Its own scan task; never shares
    tokens or candles with the other source."""

    def __init__(self, name: str, engine_of):
        self.name = name
        self.engine_of = engine_of          # () -> the source's PaperEngine or None (Sahi not started)
        self.contracts: dict[str, dict] = {}   # sym -> {eq, fut, fut_symbol, lot, expiry}
        self.hist: dict[str, dict] = {}        # sym -> histories (see evaluate)
        self.pool: list[str] = []
        self.rows: dict[str, dict] = {}        # sym -> last live check
        self.daily_day: str | None = None
        self.daily_at = 0.0
        self.intra_at = 0.0
        self.task: asyncio.Task | None = None
        self.status = {"phase": "idle", "error": None, "daily_done": 0, "daily_total": 0, "last_scan": None}
        self._eval_at = 0.0
        self.retry_at = 0.0

    @property
    def engine(self):
        return self.engine_of()

    def ltp(self, token: str | None) -> float | None:
        e = self.engine
        if e is None or not token:
            return None
        t = e.feed.latest.get(str(token))
        return float(t.ltp) if t is not None and t.ltp else None

    async def _candles(self, token: str, interval: str, days: int):
        e = self.engine
        if e is None:
            raise RuntimeError(f"{self.name} is not running")
        await asyncio.sleep(PACE[self.name])
        return await e._candles("NSE", token, interval, days)

    async def _maps(self) -> tuple[dict, dict]:
        """symbol -> cash token, and symbol -> its stock futures, from this source's own instrument list: read once and turned into maps
        in a worker thread (the lists are large; the event loop is never held)."""
        if self.name == "sahi":
            from app.providers import sahi_scrip_master as sm
            rows = await sm.rows()

            def build():
                eq, fut = {}, {}
                for r in rows:
                    if r["type"] == "STK" and (r["symbol"] not in eq or r["series"] == "EQ"):
                        eq[r["symbol"]] = sm.token_of(r["id"])
                    elif r["type"] == "FUTSTK" and r["expiry"]:
                        fut.setdefault(r["underlying"], []).append({"token": sm.token_of(r["id"]), "symbol": r["symbol"], "expiry": r["expiry"], "lot": int(r["lot_size"])})
                return eq, fut
        else:
            from app.providers import angelone_scrip_master as sm
            rows = await sm._fetch_scrip_master()

            def build():
                eq, fut = {}, {}
                for r in rows:
                    if r.get("exch_seg") == "NSE" and r.get("instrumenttype") == "" and str(r.get("symbol", "")).endswith("-EQ"):
                        eq[str(r.get("name", "")).upper()] = str(r["token"])
                    elif r.get("exch_seg") == "NFO" and r.get("instrumenttype") == "FUTSTK":
                        fut.setdefault(str(r.get("name", "")).upper(), []).append(
                            {"token": str(r["token"]), "symbol": r["symbol"], "expiry": sm._parse_expiry(r.get("expiry", "")).date().isoformat(),
                             "lot": int(float(r.get("lotsize") or 0))})
                return eq, fut
        return await asyncio.to_thread(build)

    async def scan_daily(self, now: dt.datetime) -> None:
        """Once a day: contracts and ~5 years of daily candles for every F&O stock -> the pool."""
        from app import fo_list
        syms = sorted(set(s.upper() for s in fo_list.symbols()))
        self.status.update(phase="daily", daily_done=0, daily_total=len(syms), error=None)
        eqs, futs = await self._maps()
        contracts, hist, pool = {}, {}, []
        for sym in syms:
            try:
                f = pick_contract(futs.get(sym, []), now.date())
                if sym not in eqs or f is None or f["lot"] < 1:
                    continue
                c = {"eq": eqs[sym], "fut": f["token"], "fut_symbol": f["symbol"], "lot": f["lot"], "expiry": f["expiry"]}
                df = await self._candles(c["eq"], "ONE_DAY", DAILY_DAYS)
                if df is None or len(df) < 30:
                    continue
                df = df[df.index.date < now.date()]
                daily = list(zip(df.index.date, df["close"].astype(float).tolist()))
                h = await asyncio.to_thread(history, daily, float(df["high"].max()), df["volume"].astype(float).tolist())
                contracts[sym], hist[sym] = c, h
                if in_pool(h, daily[-1][1]):
                    pool.append(sym)
            except Exception as exc:
                self.status["error"] = f"{sym}: {str(exc)[:80]}"
                log.debug("red stocks %s daily %s: %s", self.name, sym, exc)
            finally:
                self.status["daily_done"] += 1
        if not hist:                                         # nothing read (source down?): try again in 10 minutes, not at once
            self.retry_at = time.monotonic() + 600
            raise RuntimeError(self.status.get("error") or "no daily candles read")
        self.contracts, self.hist, self.pool = contracts, hist, pool
        self.daily_day = now.date().isoformat()
        self.intra_at = 0.0
        log.info("red stocks %s: %d stocks read, pool %d", self.name, len(hist), len(pool))

    async def scan_intraday(self) -> None:
        """The pool's 5-minute candles (15m and 1h are built from them)."""
        self.status["phase"] = "intraday"
        for sym in list(self.pool):
            c = self.contracts.get(sym)
            if c is None:
                continue
            try:
                df = await self._candles(c["eq"], "FIVE_MINUTE", INTRA_DAYS)
                self.hist[sym]["bars5"] = list(zip([t.to_pydatetime() for t in df.index], *(df[k].astype(float).tolist() for k in ("open", "high", "low", "close", "volume"))))
            except Exception as exc:
                self.status["error"] = f"{sym}: {str(exc)[:80]}"
                log.debug("red stocks %s 5m %s: %s", self.name, sym, exc)
        self.status["last_scan"] = time.strftime("%H:%M:%S")

    async def _scan(self, now: dt.datetime) -> None:
        try:
            if self.daily_day != now.date().isoformat():
                if time.monotonic() < self.retry_at:
                    return
                await self.scan_daily(now)
            await self.scan_intraday()
            self.status["phase"] = "watching"
        except Exception as exc:
            self.status.update(phase="error", error=str(exc)[:120])
            log.warning("red stocks %s scan failed: %s", self.name, exc)

    def maybe_scan(self, now: dt.datetime) -> None:
        """Starts a scan in the background when one is due (daily part from 09:00, 5-minute part every SCAN_EVERY from 09:15), only on a
        trading day; never waits for it."""
        from app.paper_trading.engine import NSE, market_open
        if self.task is not None and not self.task.done():
            return
        if not (dt.time(9, 0) <= now.time() <= R.EXIT_AT) or not market_open(now.replace(hour=11, minute=0), NSE):
            return
        daily_due = self.daily_day != now.date().isoformat() and time.monotonic() >= self.retry_at
        intra_due = now.time() >= R.SESSION_OPEN and time.monotonic() - self.intra_at > SCAN_EVERY
        if daily_due or intra_due:
            self.intra_at = time.monotonic()
            self.task = asyncio.create_task(self._scan(now))

    def subscribe(self, tokens: dict[str, str]) -> None:
        """token -> exchange; only tokens not yet subscribed reach the broker (subscribe_many), so calling this often costs nothing."""
        e = self.engine
        if e is None or not tokens:
            return
        by: dict[str, list] = {}
        for tok, exch in tokens.items():
            by.setdefault(exch, []).append(tok)
        for exch, toks in by.items():
            e.feed.subscribe_many(exch, toks)

    def evaluate_pool(self, now: dt.datetime) -> None:
        """The live list from memory and live prices (no network)."""
        if time.monotonic() - self._eval_at < EVAL_EVERY:
            return
        self._eval_at = time.monotonic()
        self.subscribe({self.contracts[s]["eq"]: "NSE" for s in self.pool if s in self.contracts})
        rows = {}
        for sym in self.pool:
            c, h = self.contracts.get(sym), self.hist.get(sym)
            if not c or not h or not h["d_closes"]:
                continue
            px = self.ltp(c["eq"]) or (h["bars5"][-1][4] if h["bars5"] else h["d_closes"][-1])
            try:
                rows[sym] = {**evaluate(h, px, now), "fut_symbol": c["fut_symbol"], "lot": c["lot"]}
            except Exception as exc:
                log.debug("red stocks eval %s: %s", sym, exc)
        self.rows = rows
        live = [s for s, r in rows.items() if r["live"]]
        self.subscribe({self.contracts[s]["fut"]: "NFO" for s in live})


# ------------------------------------------------------------------------------------------------------------------ the runner (paper)
class Runner:
    def __init__(self, group):
        self.group = group
        self.lock = asyncio.Lock()
        self.pipes = {"sahi": Pipe("sahi", lambda: getattr(self.group, "sahi", None)),
                      "angel": Pipe("angel", lambda: getattr(self.group, "angel", None))}

    @staticmethod
    def source_of(uid: str) -> str:
        from app import data_source
        return data_source.SAHI if data_source.source_of(uid) == data_source.SAHI else data_source.ANGEL

    def active(self, st: dict, name: str) -> bool:
        for uid, u in st.get("users", {}).items():
            if (u.get("enabled") and self.source_of(uid) == name) or any(p.get("source") == name for p in u.get("positions", {}).values()):
                return True
        return False

    def step(self, st: dict, pipe: Pipe, now: dt.datetime) -> bool:
        """Exits, entries and new 5-minute candles of one source's futures. Returns True when the state changed."""
        s = src_state(st, pipe.name)
        today = now.date().isoformat()
        changed = False
        if s.get("day") != today:
            s.update(day=today, sig={})
            changed = True
        users = {uid: user_state(st, uid) for uid in st.get("users", {})}
        pipe.subscribe({p["token"]: "NFO" for u in users.values() for p in u["positions"].values() if p.get("source") == pipe.name})
        # ---- exits (every open trade of this source, also when its owner switched off)
        for uid, u in users.items():
            for sym, p in list(u["positions"].items()):
                if p.get("source") != pipe.name:
                    continue
                px = pipe.ltp(p["token"])
                if px is None:
                    if p["entered"][:10] != today:
                        p["exit_due"] = "NEXT DAY"
                    continue
                hit = trail(p, px)
                if hit:
                    R.note(u, f"{p['symbol']} {px:,.2f} reached {R.rr_text(hit[-1])}: stop locked at {p['stop']:,.2f}, next {p['next']} at {p['target']:,.2f}", now)
                    changed = True
                why = p.get("exit_due") or (("STOP" if not p["level"] else f"TRAIL {R.rr_text(p['level'])}") if px <= p["stop"]
                                            else "15:15" if now.time() >= R.EXIT_AT else "NEXT DAY" if p["entered"][:10] != today else None)
                if why:
                    self._close(u, sym, now, px, why)
                    changed = True
        # ---- setups and entries on the live list's futures
        for sym, row in pipe.rows.items():
            c = pipe.contracts.get(sym)
            sig = s["sig"].get(sym)
            if c is None or (not row["live"] and not sig):
                continue
            sig = s["sig"].setdefault(sym, {"greens": 0, "setup": None, "last_bar": None})
            holders = [u for u in users.values() if sym in u["positions"]]
            px = pipe.ltp(c["fut"])
            st_ = sig.get("setup")
            why = R.nft_check(st_, px, now) if st_ else None
            if why:                                               # no follow-through rule (owner, 19 Dec 2026: "stocks me bhi yahi kar")
                R.signal_note(s, f"{sym}: setup {st_['t'][11:]} dropped (no follow-through rule): {why}", now)
                sig["setup"], sig["greens"] = None, 0
                st_ = None
                changed = True
            if st_ and px is not None:
                if now.time() > R.LAST_ENTRY:
                    sig["setup"] = None
                    changed = True
                elif px > st_["high"]:
                    for uid, u in users.items():
                        if u.get("enabled") and self.source_of(uid) == pipe.name and sym not in u["positions"] and len(u["positions"]) < MAX_OPEN:
                            self._open(u, sym, now, px, st_, c, pipe.name)
                    R.signal_note(s, f"{sym}: {c['fut_symbol']} {px:,.2f} broke the red high {st_['high']:,.2f} (red {st_['t'][11:]})", now)
                    sig["setup"], sig["greens"] = None, 0
                    changed = True
            bars = R.tf_bars(pipe.engine.feed.builder.minutes(c["fut"]), now.date(), now, TF) if pipe.engine is not None else []
            for b in bars:
                key = b["t"].strftime("%Y-%m-%d %H:%M")
                if sig.get("last_bar") and key <= sig["last_bar"]:
                    continue
                first = sig.get("last_bar") is None
                ev = R.on_bar(sig, b, not holders, TF)
                sig["last_bar"] = key
                changed = True
                if ev == "setup":
                    if first and b is not bars[-1]:
                        sig["setup"] = None                       # an old candle from before this stock was watched
                        continue
                    if not (row["live"] and row["rsi5_ok"]):
                        R.signal_note(s, f"{sym}: red {key[11:]} not taken (live list {'yes' if row['live'] else 'no'}, 5m RSI {row['rsi_5'] or 0:.1f})", now)
                        sig["setup"] = None
                        continue
                    sig["setup"]["rsi5"] = row["rsi_5"]
                    R.nft_arm(sig["setup"], b["t"], TF, px, now)
                    R.signal_note(s, f"{sym}: setup red {key[11:]} on {c['fut_symbol']} high {b['high']:,.2f} low {b['low']:,.2f}, 5m RSI {row['rsi_5']:.1f}: BUY above {b['high']:,.2f}", now)
        return changed

    def _open(self, u: dict, sym: str, now: dt.datetime, px: float, setup: dict, c: dict, source: str) -> None:
        z = size_future(u["capital"], u["risk_pct"], px, setup["low"], c["lot"])
        if z["lots"] < 1:
            R.note(u, f"{sym}: entry skipped at {px:,.2f}: a stop {z['risk_pts']:,.2f} points away does not fit even 1 lot", now)
            return
        p = {"id": uuid.uuid4().hex[:8], "source": source, "entered": now.strftime("%Y-%m-%d %H:%M:%S"), "symbol": c["fut_symbol"], "token": c["fut"],
             "expiry": c["expiry"], "entry": round(px, 2), "stop": setup["low"], "r_pts": z["risk_pts"], "level": 0, "lots": z["lots"], "lot_size": c["lot"],
             "qty": z["qty"], "risk_rs": z["risk_rs"], "margin_rs": z["margin_rs"], "red": setup, "rsi5": setup.get("rsi5")}
        trail(p, px)
        u["positions"][sym] = p
        R.note(u, f"BUY {c['fut_symbol']} {z['lots']} lots ({z['qty']}) @ {px:,.2f}; stop {setup['low']:,.2f} ({z['risk_pts']:,.2f} pts, Rs {z['risk_rs']:,.0f} at risk), "
                  f"1:1.5 at {p['target']:,.2f}" + (" - lots cut to the margin limit" if z["margin_capped"] else ""), now)

    def _close(self, u: dict, sym: str, now: dt.datetime, fill: float, why: str) -> None:
        p = u["positions"].pop(sym)
        pts = round(fill - p["entry"], 2)
        tr = {**{k: p[k] for k in ("id", "source", "entered", "symbol", "entry", "stop", "lots", "qty", "risk_rs", "level")}, "stock": sym,
              "exited": now.strftime("%Y-%m-%d %H:%M:%S"), "exit": round(fill, 2), "why": why, "pts": pts, "pnl": round(pts * p["qty"], 2)}
        u["trades"].insert(0, tr)
        del u["trades"][1000:]
        R.note(u, f"EXIT {why}: SELL {p['symbol']} @ {fill:,.2f} ({pts:+,.2f}), Rs {tr['pnl']:+,.0f}", now)

    async def tick(self, now: dt.datetime) -> None:
        from app.paper_trading.engine import NSE, market_open
        st = load_state()
        dirty = False
        for name, pipe in self.pipes.items():
            if pipe.engine is None or not self.active(st, name):
                continue
            pipe.maybe_scan(now)
            if not market_open(now, NSE):
                continue
            pipe.evaluate_pool(now)
            if self.step(st, pipe, now):
                dirty = True
        if dirty:
            save_state(st)

    async def loop(self) -> None:
        from app.paper_trading.engine import now_ist
        await asyncio.sleep(30)
        while True:
            try:
                async with self.lock:
                    await self.tick(now_ist())
            except Exception:
                log.exception("red stocks step failed")
            await asyncio.sleep(1.0)


# ------------------------------------------------------------------------------------------------------------------ view
ROW_KEYS = ("price", "rsi_m", "rsi_w", "rsi_d", "rsi_1h", "rsi_15", "rsi_5", "ath", "ath_gap", "vol_x", "big_ok", "ath_ok", "vol_ok", "live", "rsi5_ok", "fut_symbol", "lot")


def view(st: dict, uid: str, runner: Runner | None, today: dt.date) -> dict:
    u = user_state(st, uid)
    name = Runner.source_of(uid)
    pipe = runner.pipes[name] if runner is not None else None
    s = src_state(st, name)
    sigs = s.get("sig", {}) if s.get("day") == today.isoformat() else {}
    rows = []
    if pipe is not None:
        for sym, r in pipe.rows.items():
            sg = sigs.get(sym) or {}
            rows.append({"stock": sym, **{k: (round(r[k], 2) if isinstance(r.get(k), float) else r.get(k)) for k in ROW_KEYS},
                         "fut_ltp": pipe.ltp(pipe.contracts.get(sym, {}).get("fut")), "greens": sg.get("greens", 0), "setup": sg.get("setup")})
    rows.sort(key=lambda r: (not r["live"], -(r["rsi_d"] or 0)))
    pos = []
    for sym, p in u["positions"].items():
        ltp = runner.pipes[p["source"]].ltp(p["token"]) if runner is not None else None
        pos.append({**{k: v for k, v in p.items() if k != "red"}, "stock": sym, "ltp": ltp, "open_pnl": round((ltp - p["entry"]) * p["qty"], 2) if ltp else None})
    trades = [{**t, **est_costs(t["entry"], t["exit"], t["qty"])} for t in u["trades"][:300]]
    gross = sum(t["pnl"] for t in u["trades"])
    cost = [est_costs(t["entry"], t["exit"], t["qty"]) for t in u["trades"]]
    ch, sl = sum(c["charges"] for c in cost), sum(c["slippage"] for c in cost)
    return {"source": name, "source_running": pipe is not None and pipe.engine is not None, "status": dict(pipe.status) if pipe else {},
            "pool": len(pipe.pool) if pipe else 0, "enabled": u["enabled"], "capital": u["capital"], "risk_pct": u["risk_pct"],
            "rows": rows, "positions": pos, "trades": trades, "count": len(u["trades"]), "wins": sum(1 for t in u["trades"] if t["pnl"] > 0),
            "gross": round(gross, 2), "charges": round(ch, 2), "slippage": round(sl, 2), "net": round(gross - ch - sl, 2),
            "log": u["log"][:80], "signal_log": s.get("log", [])[:80],
            "rules": {"big_rsi": BIG_RSI, "rsi5": [list(z) for z in RSI5_ZONES], "ath_pct": ATH_PCT, "vol_x": VOL_X, "max_open": MAX_OPEN, "margin_pct": MARGIN_PCT,
                      "tf": TF, "last_entry": R.LAST_ENTRY.strftime("%H:%M"), "exit_at": R.EXIT_AT.strftime("%H:%M")}}


# ---------------------------------------------------------------- chart of one stock's future (owner, 19 Dec 2026: "alag alag stock dikhe ... or chart bhi dikhe")
CHART_REFRESH = 60.0                 # seconds between candle requests per future; the live ticks move the newest candle in between
_CHART: dict[tuple, tuple] = {}      # (source, token) -> (monotonic time, candles, day)


async def _fut_candles(pipe: Pipe, token: str) -> tuple[list[dict], str] | None:
    """The future's 5-minute candles of its last session (today's while the market is open, else the last trading day's), through the
    source's own shared, throttled candle queue, at most every CHART_REFRESH seconds per future."""
    key = (pipe.name, str(token))
    hit = _CHART.get(key)
    if hit and time.monotonic() - hit[0] < CHART_REFRESH:
        return hit[1], hit[2]
    e = pipe.engine
    if e is None:
        return (hit[1], hit[2]) if hit else None
    try:
        df = await e._candles("NFO", str(token), R.INTERVALS[TF], 5, include_partial=True)
    except Exception as exc:
        log.debug("red stocks chart %s %s: %s", pipe.name, token, exc)
        if hit:
            _CHART[key] = (time.monotonic() - CHART_REFRESH + 20, hit[1], hit[2])     # try again in 20 s
        return (hit[1], hit[2]) if hit else None
    rows = [(t.to_pydatetime().replace(tzinfo=None), float(r.open), float(r.high), float(r.low), float(r.close)) for t, r in df.iterrows()]
    day = max((x[0].date() for x in rows), default=None)
    out = R.candles(rows, day, TF) if day else []
    _CHART[key] = (time.monotonic(), out, day.isoformat() if day else "")
    if len(_CHART) > 80:
        for k in sorted(_CHART, key=lambda k: _CHART[k][0])[:20]:
            _CHART.pop(k, None)
    return out, (day.isoformat() if day else "")


_TASKS: dict[tuple, asyncio.Task] = {}


def _fut_candles_now(pipe: Pipe, token: str) -> tuple[list[dict], str] | None:
    """The last candles at once (the page never waits on the candle queue); a refresh starts in the background when they are stale."""
    key = (pipe.name, str(token))
    hit = _CHART.get(key)
    t = _TASKS.get(key)
    if (hit is None or time.monotonic() - hit[0] >= CHART_REFRESH) and (t is None or t.done()):
        _TASKS[key] = asyncio.create_task(_fut_candles(pipe, token))
        if len(_TASKS) > 80:
            for k in [k for k, v in _TASKS.items() if v.done()]:
                _TASKS.pop(k, None)
    return (hit[1], hit[2]) if hit else None


def chart_lines(u: dict, sig: dict | None, sym: str) -> list[dict]:
    """The open trade's entry (lots), trailing stop and next level; else today's setup: BUY above, SL and 1:1.5."""
    p = u["positions"].get(sym)
    if p:
        lv = p.get("level") or 0
        return [{"price": p["entry"], "title": f"BUY {p['lots']} lots ({p['qty']})", "color": "#2563eb"},
                {"price": p["stop"], "title": f"SL{' ' + R.rr_text(lv) + ' locked' if lv else ''}", "color": "#d02d3c"},
                {"price": p["target"], "title": R.rr_text(lv + 1), "color": "#0a8a58"}]
    s = (sig or {}).get("setup")
    if s:
        r = s["high"] - s["low"]
        return [{"price": s["high"], "title": "BUY above", "color": "#2563eb"}, {"price": s["low"], "title": "SL", "color": "#d02d3c"},
                {"price": round(s["high"] + R.RR * r, 2), "title": R.rr_text(1), "color": "#0a8a58"}]
    return []


def chart(st: dict, uid: str, runner: Runner | None, stock: str, today: dt.date) -> dict:
    """One stock's future on the person's own data source: its 5-minute candles with the trade's or the setup's lines."""
    u = user_state(st, uid)
    name = Runner.source_of(uid)
    p = u["positions"].get(stock)
    if p:
        name = p.get("source") or name
    pipe = runner.pipes.get(name) if runner is not None else None
    c = pipe.contracts.get(stock) if pipe is not None else None
    token, symbol = (p["token"], p["symbol"]) if p else ((c["fut"], c["fut_symbol"]) if c else (None, None))
    s = src_state(st, name)
    sig = s.get("sig", {}).get(stock) if s.get("day") == today.isoformat() else None
    out = {"stock": stock, "symbol": symbol, "source": "Sahi" if name == "sahi" else "Angel One", "candles": [], "day": None,
           "ltp": None, "lines": chart_lines(u, sig, stock), "tf": TF}
    if pipe is None or token is None:
        return out
    got = _fut_candles_now(pipe, token)
    base, day = got if got else ([], "")
    ltp = pipe.ltp(token)
    live = R.candles(pipe.engine.feed.builder.minutes(token), today, TF) if pipe.engine is not None else []
    if live or day == today.isoformat():
        base = R.merge_live(base if day == today.isoformat() else [], live, ltp)
        day = today.isoformat()
    out.update(candles=base, day=day or None, ltp=ltp)
    return out
