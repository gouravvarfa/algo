"""Auto stocks (owner, 8 Dec 2026: 'abb manually nhi automatically lega algo stocks bhi' ... 'uske liye abhi alag sa section banana').

Every trading day after the close the server picks stock futures with the scanner's Top-Bottom rule (scanner repo,
backend/strategies/top_bottom/setup.py, ported here) and keeps the owner's 'Auto stocks' in step with them:

  * candidates = the 'Best' stocks of the STRONG sectors only (owner, 8 Dec 2026: 'bus jo strong sector me aaraha hai ussi ka test ho'),
              each one's top-5 steady leaders, strongest 3-month sector first; the stock must also be ahead of Nifty 50 over 3 and 6 months with
              its lead still growing (rel_strength). Before that rule: the LEADING sector's top-5 steady leaders from the
              sector rotation, computed on this server (app/sector_rotation.py, no laptop, no Render); when none of them has a setup, each STRONG sector's top 5 (strongest 3-month sector first). F&O only.
  * a pick  = a candidate with weekly RSI(14) > 60 whose own Only-BUY backtest passes, whether its signal has come or not: the engine takes its
              NEXT BUY. BUY side only. 'near' marks the ones 0-3 % under the BUY point after 5+ sessions on the SELL side.
  * sector  = STRONG when its index has daily, weekly and monthly RSI(14) all > 60 (weekly / monthly include the current period).
  * a new pick is added as a 1D stock future, 1 lot, 'Only BUY', PAPER ONLY (Instrument.auto: the real executor never hears of it), while the
    estimated margin of all Auto stocks stays within MARGIN_CAP (owner: 'meri 50 lakh ki capital hai' / '30 lakh unused rahegi' -> 20 lakh) and
    the risk to the first stop stays within RISK_CAP (2 % of 50 lakh).
  * a stock no longer picked is removed only while it is FLAT; an open BUY stays until its own trailing stop closes it (never forced out).

The engine's own rules decide the trade (it takes the BUY when a daily close goes through the point); this module only chooses the list.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

CAPITAL = 5_000_000
MARGIN_CAP = 2_000_000              # the other 30 lakh stays unused (owner, 8 Dec 2026)
RISK_CAP = CAPITAL * 0.02           # 2 % of capital to the first stop (owner's standing rule)
MARGIN_RATE = 0.20                  # estimated margin of a stock future: 20 % of the contract value (SPAN + exposure, typical NSE stock future)
BAND_PCT = 3.0
FRESH_SESSIONS = 5
RSI_BUY = 60.0
SETUP_BARS = 250                    # the scanner runs the setup on the last 250 finished daily closes
STOCK_DAYS = 1500                   # calendar days of daily history for the weekly RSI (the scanner's MONTHLY_RSI_LOOKBACK_DAYS)
INDEX_DAYS = 1900                   # sector index history (the scanner's INDEX_HISTORY_DAYS)
RUN_AFTER = dt.time(16, 0)          # IST (owner, 8 Dec 2026: "4 baje ke bad hi update ho"): the NSE daily candle is final by then; MCX runs on Angel One, this reads Sahi
PACE = 0.35                         # seconds between two candle requests

STATE_PATH = Path("data/auto_picks/state.json")
FO_PATH = Path(__file__).parent / "providers" / "fo_stocks.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# sector key -> index names to try (Sahi's / Angel One's name of the index). Sectors without an index are never STRONG (as in the scanner).
SECTOR_INDEX = {
    "pharma": ["NIFTY PHARMA"], "psu_bank": ["NIFTY PSU BANK", "PSU BANK"], "bank": ["NIFTY BANK", "BANKNIFTY"],
    "fin_service": ["NIFTY FIN SERVICE", "FINNIFTY"], "realty": ["NIFTY REALTY"], "infra": ["NIFTY INFRASTRUCTURE", "NIFTY INFRA"],
    "media": ["NIFTY MEDIA"], "it": ["NIFTY IT"], "auto": ["NIFTY AUTO"], "fmcg": ["NIFTY FMCG"], "metal": ["NIFTY METAL"],
    "energy": ["NIFTY ENERGY"], "pvt_bank": ["NIFTY PVT BANK", "NIFTY PRIVATE BANK"], "pse": ["NIFTY PSE"], "cpse": ["NIFTY CPSE"],
}


# ---------------------------------------------------------------------------------------------------------------- indicators (scanner's exact maths)
def rsi_wilder(closes: list[float], period: int = 14) -> float | None:
    """Wilder RSI: first average = SIMPLE mean of the first `period` changes, then avg = (prev * 13 + x) / 14. 100 when no loss."""
    if len(closes) < period + 1:
        return None
    d = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    g = sum(max(x, 0.0) for x in d[:period]) / period
    l = sum(max(-x, 0.0) for x in d[:period]) / period
    for x in d[period:]:
        g = (g * (period - 1) + max(x, 0.0)) / period
        l = (l * (period - 1) + max(-x, 0.0)) / period
    if l == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + g / l)


def period_closes(df: pd.DataFrame, rule: str) -> list[float]:
    """Weekly ('W-FRI') or monthly ('ME') closes, the CURRENT unfinished period included (its last daily close)."""
    if not len(df):
        return []
    return [float(x) for x in df["close"].resample(rule).last().dropna()]


def sector_verdict(df: pd.DataFrame) -> dict:
    closes = [float(x) for x in df["close"]]
    d, w, m = rsi_wilder(closes), rsi_wilder(period_closes(df, "W-FRI")), rsi_wilder(period_closes(df, "ME"))
    if None in (d, w, m):
        v = "N/A"
    elif d > 60 and w > 60 and m > 60:
        v = "STRONG"
    elif d < 40 and w < 40 and m < 40:
        v = "WEAK"
    else:
        v = "MIXED"
    r = lambda x: None if x is None else round(x, 1)
    return {"d": r(d), "w": r(w), "m": r(m), "verdict": v}


# ---------------------------------------------------------------------------------------------------------------- the setup
@dataclass
class Setup:
    symbol: str
    state: str                       # SELL | FLAT | BUY
    point: float | None              # the BUY point
    close: float
    distance_pct: float | None       # (point - close) / point * 100
    days: int                        # sessions on the other side
    weekly_rsi: float | None
    stop: float | None = None        # the first stop a BUY would get (latest confirmed Bottom)
    as_of: str = ""
    rs: dict | None = None           # strength against Nifty 50 (rel_strength)
    bt: dict | None = None           # the stock's own Only-BUY backtest (owner, 8 Dec 2026: 'jo stock aye uska backtest bhi karna ... fir hi tool me dalna')
    entry: float | None = None       # BUY state: the BUY's fill level
    since: str | None = None         # BUY state: the day the BUY came


SCAN_V = 6                          # raise when the scan's rules change: the evening job then runs once more the same day
NO_BREAKEVEN = 1e9                  # a breakeven 'percent' never reached: the scanner's plain engine


def buy_setup(symbol: str, df: pd.DataFrame) -> Setup | None:
    """The scanner's BUY setup on finished daily candles (df: the stock's daily OHLC, oldest first, no unfinished today)."""
    from app.strategy.top_bottom.backtest import run_top_bottom_backtest
    from app.strategy.top_bottom.swing_detection import detect_confirmed_swings
    if len(df) < 30:
        return None
    wk = rsi_wilder(period_closes(df, "W-FRI"))
    s = df.iloc[-SETUP_BARS:]
    dates = [t.to_pydatetime() for t in s.index]
    closes = [float(x) for x in s["close"]]
    # the scanner's state (top_bottom_state): closes only, always reversing, no breakeven, so a trailing-stop move never resets the
    # session count and the BUY point is the SELL's trailing stop (the scanner, 8 Dec 2026: "only a reversal resets it")
    _sig, trades = run_top_bottom_backtest(symbol, symbol, "", "STOCK", 1, dates, closes, closes, None, None, None, NO_BREAKEVEN)
    swings = detect_confirmed_swings(dates, closes, 1, 1)
    tops = [w for w in swings if w.kind == "TOP"]
    bottoms = [w for w in swings if w.kind == "BOTTOM"]
    last = trades[-1] if trades else None
    if last is not None and _is_open(last):
        last.exit_date = None                                            # the engine closes an open trade at the last bar as END_OF_BACKTEST: it is open
    close, n = closes[-1], len(closes)
    if last is not None and last.exit_date is None and last.direction == "BUY":
        return Setup(symbol, "BUY", None, close, None, 0, wk, as_of=dates[-1].date().isoformat(), bt=backtest(symbol, df),
                     entry=round(float(last.entry_price), 2), since=last.entry_date.date().isoformat())
    if last is not None and last.exit_date is None:                      # in a SELL: the BUY point is its trailing stop
        point = float(last.active_stop)
        try:
            entry_idx = dates.index(last.entry_date)
        except ValueError:
            entry_idx = max(i for i, d in enumerate(dates) if d <= last.entry_date)
        days, state = n - 1 - entry_idx, "SELL"
    else:                                                                # flat: the latest confirmed Top
        exit_idx = -1 if last is None else max(i for i, d in enumerate(dates) if d <= last.exit_date)
        if last is not None and str(last.exit_reason or "").startswith("BREAKEVEN"):
            tops = [w for w in tops if w.confirmed_index > exit_idx]     # after a breakeven exit only a Top confirmed AFTER it opens a BUY (block_after)
        if not tops:
            return None
        point, state = float(tops[-1].price), "FLAT"
        days = n - 1 - max(exit_idx, 0)
    stop = float(bottoms[-1].price) if bottoms else None
    dist = (point - close) / point * 100 if point else None
    r = lambda x: None if x is None else round(x, 2)
    return Setup(symbol, state, r(point), r(close), r(dist), days, r(wk), r(stop), dates[-1].date().isoformat(), bt=backtest(symbol, df))


HOLD_DAYS = 10                      # owner, 8 Dec 2026: 'tin din se 10 din kardo 10 din ke bad change ho wah stock agar koi buy system point nhi aaye':
                                    # an Auto stock is neither removed nor replaced for 10 trading sessions after it was added (unless 3 losses take it out)


def held_days(inst, today: dt.date) -> int:
    """Trading sessions (Mon-Fri) since the stock was added, the day it was added not counted."""
    try:
        d = dt.date.fromisoformat(str(inst.added_at)[:10])
    except (AttributeError, ValueError):
        return HOLD_DAYS
    n = 0
    while d < today:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


LOSS_STREAK = 3                     # owner, 8 Dec 2026: 'lagatar 3 bar hit hojata hai stop loss ... toh fir dusra stock aajaye automatically'
BENCH_DAYS = 60                     # a stock taken out that way is not picked again for this long
BT_MIN_TRADES = 4
BT_MIN_PF = 1.3
BT_MAX_DD = 25.0                    # % (summed trade %): a stock whose Only-BUY run fell deeper than this is not added


def backtest(symbol: str, df: pd.DataFrame) -> dict:
    """The same Top-Bottom engine, 'Only BUY', on all the daily history read (~4 years): closed BUY trades valued at CLOSES (conservative), win %,
    total % (sum of trade %), profit factor, worst drawdown of the summed %. Passes with >= BT_MIN_TRADES trades, a positive total, profit factor
    >= BT_MIN_PF and a drawdown no deeper than BT_MAX_DD."""
    from app.paper_trading.engine import breakeven_pct_for, only_buy
    from app.strategy.top_bottom.backtest import run_top_bottom_backtest
    _sig, trades = run_top_bottom_backtest(symbol, symbol, "", "STOCK", 1, [t.to_pydatetime() for t in df.index], [float(x) for x in df["close"]],
                                           [float(x) for x in df["open"]], None, [float(x) for x in df["high"]], [float(x) for x in df["low"]],
                                           breakeven_pct_for(symbol))
    closes = df["close"]
    at = lambda d: float(closes.loc[closes.index <= d].iloc[-1])
    # Conservative fills: the CLOSE of the entry day and of the exit day, not the level. The engine fills at the level (a resting stop), which a
    # gap or a fast day does not give; a stock must still pass when every fill is a close.
    pcts = [(at(t.exit_date) - at(t.entry_date)) / at(t.entry_date) * 100 for t in only_buy(trades) if not _is_open(t)]
    gain, loss = sum(x for x in pcts if x > 0), -sum(x for x in pcts if x < 0)
    eq = peak = dd = 0.0
    for x in pcts:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    pf = round(gain / loss, 2) if loss > 0 else (99.0 if gain > 0 else 0.0)
    total = round(sum(pcts), 1)
    ok = len(pcts) >= BT_MIN_TRADES and total > 0 and pf >= BT_MIN_PF and dd <= BT_MAX_DD
    return {"trades": len(pcts), "wins": sum(1 for x in pcts if x > 0), "win_pct": round(100 * sum(1 for x in pcts if x > 0) / len(pcts)) if pcts else 0,
            "total_pct": total, "pf": pf, "max_dd_pct": round(dd, 1), "fills": "closes", "from": df.index[0].date().isoformat() if len(df) else None, "ok": ok}


def _is_open(t) -> bool:
    return t.exit_date is None or str(getattr(t, "exit_reason", "") or "") == "END_OF_BACKTEST"


RS_DAYS = (91, 182)                 # 3 and 6 months (calendar days)
RS_RISING_DAYS = 30                 # the stock / Nifty line is higher than a month ago


def rel_strength(df: pd.DataFrame, nifty: pd.DataFrame) -> dict:
    """Strength against Nifty 50 (owner, 8 Dec 2026: 'sirf wahi stock lein jo pichhle 3-6 mahine mein Nifty se aage chal rahe hon aur unki
    badhat aur badh rahi ho'): the stock's 3- and 6-month return minus Nifty's, and whether the stock / Nifty line is above its level a month ago."""
    from app.sector_rotation import ret_since
    j = pd.concat([df["close"].rename("s"), nifty["close"].rename("n")], axis=1).dropna()
    if len(j) < 30:
        return {"ok": False}
    ex = {}
    for d in RS_DAYS:
        a, b = ret_since(j[["s"]].rename(columns={"s": "close"}), d), ret_since(j[["n"]].rename(columns={"n": "close"}), d)
        ex[d] = None if a is None or b is None else round(a - b, 1)
    line = j["s"] / j["n"]
    past = line[line.index <= line.index[-1] - pd.Timedelta(days=RS_RISING_DAYS)]
    rising = bool(len(past)) and float(line.iloc[-1]) > float(past.iloc[-1])
    ok = all(v is not None and v > 0 for v in ex.values()) and rising
    return {"vs_nifty_3m": ex[RS_DAYS[0]], "vs_nifty_6m": ex[RS_DAYS[1]], "rising": rising, "ok": ok}


def near(st: Setup) -> bool:
    """The scanner's BUY setup: in a SELL / flat for FRESH_SESSIONS+, the close 0-BAND_PCT % under the BUY point (shown, and added first)."""
    return (st.state in ("SELL", "FLAT") and st.distance_pct is not None and 0 <= st.distance_pct <= BAND_PCT and st.days >= FRESH_SESSIONS)


def qualifies(st: Setup) -> bool:
    """A Best stock is added whether or not its signal has come (owner, 8 Dec 2026: 'unhe bhi daldo signal aye ya na aye jab signal ayega tab
    automatically trigger hojayega'): its own backtest passes and its weekly RSI is above 60. The engine takes the next BUY."""
    # weekly RSI > 60 is no longer a gate for paper (owner, 9 Dec 2026: 'properly stocks nhi aarahe ... apne app lag top bottom stretegy'):
    # the Top Bottom BUY signal itself is the entry; RSI stays on the PDF as the scanner's 'Ready' check
    return st.bt is not None and bool(st.bt.get("ok")) and (st.rs is None or bool(st.rs.get("ok")))


# ---------------------------------------------------------------------------------------------------------------- universe
def fo_symbols() -> list[str]:
    from app import fo_list                         # the self-updated list (owner, 14 Dec 2026), else the shipped one
    return fo_list.symbols()


# ---------------------------------------------------------------------------------------------------------------- state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"enabled": True, "log": []}


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str), encoding="utf-8")
    tmp.replace(STATE_PATH)


def report_token() -> str:
    """The secret code in the Auto Stocks PDF link (owner, 8 Dec 2026: 'login wale ko hatao'): opens without a login, only for whoever has the link."""
    import secrets
    st = load_state()
    if not st.get("report_token"):
        st["report_token"] = secrets.token_urlsafe(24)
        save_state(st)
    return st["report_token"]


def _log(st: dict, msg: str) -> None:
    st.setdefault("log", []).insert(0, {"at": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M"), "msg": msg})
    st["log"] = st["log"][:200]
    log.info("AUTO %s", msg)


# ---------------------------------------------------------------------------------------------------------------- one run
async def _daily(provider, token_of, name: str, days: int, now: dt.datetime) -> pd.DataFrame:
    from app.indicators.confirmed_bars import drop_incomplete_trailing_daily_bar
    m = await token_of(name)
    if m is None:
        raise LookupError(f"{name}: not found")
    df = await provider.get_daily_ohlc_range(m.exch_seg, m.token, now - dt.timedelta(days=days), now)
    if len(df):
        df = df[df.index.dayofweek < 5]          # a weekend special session (muhurat, Sun 8 Nov 2026 in Sahi's data) is not a session: it shifted every count
    return drop_incomplete_trailing_daily_bar(df, now) if len(df) else df


BEST_N = 5                          # rows per sector on the PDF (the scanner's Best list)
PICK_N = 10                         # leaders per strong sector tested for paper: 5 left too few after the backtest
ROTATION_URL = "https://a-group-scanner.vercel.app/eod/rotation.json"
ROTATION_MAX_AGE_DAYS = 7           # the scanner writes it on the owner's PC at ~18:45: a few days old is still the same leaders


async def scanner_rotation(now: dt.datetime) -> dict | None:
    """The scanner's rotation.json when it is fresh (steady leaders judged from 2010, 4+ outperform years; the scanner, 8 Dec 2026: 'steady leaders
    must match the scanner'); None when it cannot be read or is older than the last trading day, then the algo computes its own (2017+), so a
    PC or Render that is off for over a week never stops the list (owner: 'laptop wala system nhi chahiye')."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=20) as cl:
            r = await cl.get(ROTATION_URL)
            r.raise_for_status()
            rot = r.json()
        oldest = (_last_trading_day(now) - dt.timedelta(days=ROTATION_MAX_AGE_DAYS)).isoformat()
        if not isinstance(rot.get("sectors"), list) or str(rot.get("as_of") or "") < oldest:   # yearly leaders barely move day to day
            return None
        return rot
    except Exception:
        return None
BG_PACE = 1.0                       # seconds between two candle requests of the evening run: slow on purpose, the live app keeps the bandwidth


def best_candidates(rot: dict, strong: set[str], fo: set[str]) -> tuple[str | None, list[tuple[str, list[str]]]]:
    """'Best' stocks (owner via the scanner, 8 Dec 2026): the LEADING sector's top-5 steady leaders first, then each STRONG sector's top 5 (by 3-month
    strength), as [(sector key, [F&O symbols])] in that order. Leading = the highest 3-month median return (ties: 6-month)."""
    secs = [x for x in rot.get("sectors") or [] if (x.get("now") or {}).get("m3") is not None]
    secs.sort(key=lambda x: (x["now"]["m3"], x["now"].get("m6") or -1e9), reverse=True)
    leading = secs[0]["key"] if secs else None
    top = lambda x: [c["symbol"] for c in (x.get("consistent") or [])[:PICK_N] if c.get("symbol") in fo]
    # only STRONG sectors are tested and picked (owner, 8 Dec 2026: 'bus jo strong sector me aaraha hai ussi ka test ho'); the leading one
    # first when it is strong itself
    # the leading sector always counts, strong or not, so a day with few strong sectors still has stocks
    return leading, [(x["key"], top(x)) for x in secs if x["key"] in strong or x["key"] == leading]


async def scan(provider, now: dt.datetime | None = None, sleep=asyncio.sleep, rotation: dict | None = None) -> dict:
    """Sector verdicts, the Best candidates and their setups. Reads candles only (no order, no change)."""
    now = now or dt.datetime.now(IST).replace(tzinfo=None)
    sectors, strong = [], set()
    for key, names in SECTOR_INDEX.items():
        row = {"key": key, "index": names[0], "verdict": "N/A"}
        for nm in names:
            try:
                df = await _daily(provider, provider.resolve_index, nm, INDEX_DAYS, now)
                row.update(index=nm, **sector_verdict(df))
                break
            except Exception:              # name unknown to this source: try the next name
                pass
            finally:
                await sleep(PACE)
        if row["verdict"] == "STRONG":
            strong.add(key)
        sectors.append(row)
    fo = set(fo_symbols())
    leading, order = best_candidates(rotation or {}, strong, fo)
    try:
        nifty = await _daily(provider, provider.resolve_index, "NIFTY", STOCK_DAYS, now)
    except Exception:
        nifty = None
    await sleep(PACE)
    setups: dict[str, dict] = {}
    failed = []
    secs_by_key = {x["key"]: x for x in (rotation or {}).get("sectors") or []}
    best_secs = [(k, [c for c in (secs_by_key[k].get("consistent") or [])[:BEST_N]]) for k, _ in order]   # every Best row, cash stocks too (the PDF)
    for sym in [c["symbol"] for _k, rows in best_secs for c in rows] + [x for _k, syms in order for x in syms]:
        if True:
            if sym in setups:
                continue
            try:
                df = await _daily(provider, provider.resolve_equity, sym, STOCK_DAYS, now)
                st = buy_setup(sym, df)
                if st is not None:
                    st.rs = rel_strength(df, nifty) if nifty is not None and len(nifty) else {"ok": False, "why": "Nifty not read"}
            except Exception as exc:
                failed.append({"symbol": sym, "why": str(exc)[:120]})
                st = None
            await sleep(PACE)
            setups[sym] = asdict(st) if st is not None else None
    picks, seen, cand = [], set(), []
    for i, (key, syms) in enumerate(order):
        got = []
        for sym in syms:
            d = setups.get(sym)
            if d is None:
                continue
            cand.append(d | {"sectors": [key]})
            if sym not in seen and qualifies(Setup(**d)):
                got.append(d | {"sectors": [key], "tier": "leading" if i == 0 else "strong", "near": near(Setup(**d))})
                seen.add(sym)
        picks += got                                                    # the leading sector's Best first, then each strong sector's (by 3-month strength)
    seen_best, best = set(), []
    for key, rows in best_secs:
        out = []
        for c in rows:
            d = setups.get(c["symbol"]) or {}
            out.append({**{k: c.get(k) for k in ("symbol", "hits", "years", "avg_excess")}, "fno": c["symbol"] in fo, "dup": c["symbol"] in seen_best,
                        **{k: d.get(k) for k in ("state", "point", "close", "distance_pct", "days", "weekly_rsi", "entry", "since", "as_of")},
                        "rs": d.get("rs"), "bt": {k: (d.get("bt") or {}).get(k) for k in ("ok", "trades", "pf", "max_dd_pct")} if d.get("bt") else None})
            seen_best.add(c["symbol"])
        best.append({"key": key, "now": secs_by_key[key].get("now"), "rows": out})
    return {"ran_at": now.isoformat(timespec="minutes"), "sectors": sectors, "strong": sorted(strong), "leading": leading, "best": best,
            "universe": len(setups), "picks": picks, "near": [c for c in cand if c["distance_pct"] is not None and 0 <= c["distance_pct"] <= 5],
            "rotation_as_of": (rotation or {}).get("as_of"), "failed": failed}


def auto_instruments(group, owner: str) -> list:
    return [i for i in group.instruments.values() if i.owner == owner and getattr(i, "auto", False)]


async def apply(group, owner: str, result: dict, st: dict) -> None:
    """Keep the owner's Auto stocks in step with today's picks (paper only)."""
    picked = {p["symbol"]: p for p in result["picks"]}
    today = dt.datetime.now(IST).date()
    benched = {k: v for k, v in (st.get("benched") or {}).items() if v >= today.isoformat()}
    for inst in auto_instruments(group, owner):                          # 0) 3 losing BUYs in a row since it was added: out, another pick takes its place
        snap = group.snapshots.get(inst.id) or {}
        if snap.get("position"):
            continue
        done = item_pnl(st, inst, snap)["done"]                         # only trades since it became auto (not the owner's older ones)
        if len(done) >= LOSS_STREAK and all(t["status"] == "LOSS" for t in done[-LOSS_STREAK:]):
            bank_pnl(st, inst, snap)
            group.remove(inst.id, owner=owner)
            benched[inst.symbol] = (today + dt.timedelta(days=BENCH_DAYS)).isoformat()
            _log(st, f"{inst.symbol} removed: its last {LOSS_STREAK} BUYs all hit the stop at a loss; not picked again until {benched[inst.symbol]}")
    st["benched"] = benched
    adopt(group, owner, st, set(picked))
    for sym in [x for x in picked if x in benched]:
        picked.pop(sym)
    # 1) nothing is removed just for leaving the list (owner, 8 Dec 2026: 'jab tak 20 lakh tak kharidari nhi hui ... replace na kare bus naya add
    #    hojaye'): a stock only makes room when the margin is full (step 2), or after 3 losses in a row (step 0)
    have = {i.symbol for i in group.instruments.values() if i.owner == owner}
    used = 0.0
    for inst in auto_instruments(group, owner):
        snap = group.snapshots.get(inst.id) or {}
        used += float(snap.get("ltp") or 0) * (inst.quantity or 0) * MARGIN_RATE
    for sym, p in picked.items():                                       # 2) add the new ones, nearest first, within the caps
        if sym in have:
            continue
        try:
            from app.providers import angelone_scrip_master as asm
            contracts = await asm.get_future_contracts(sym)
            lot = min((c for c in contracts if c.underlying == sym), key=lambda c: c.expiry).lot_size if contracts else None
        except Exception:
            lot = None
        if not lot:
            _log(st, f"{sym} skipped: no futures contract found")
            continue
        margin = p["close"] * lot * MARGIN_RATE
        risk = (p["point"] - p["stop"]) * lot if p.get("stop") is not None and p["point"] > p["stop"] else None
        order = list(picked)
        rank = order.index(sym)
        rank_of = lambda i: order.index(i.symbol) if i.symbol in picked else len(order)          # no longer picked = the lowest rank
        if used + margin > MARGIN_CAP:               # full: the new pick replaces the worst-ranked Auto stocks that are FLAT (no BUY) and 10+ sessions old
            m_of = lambda i: float((group.snapshots.get(i.id) or {}).get("ltp") or 0) * (i.quantity or 0) * MARGIN_RATE
            flat = sorted([i for i in auto_instruments(group, owner) if not (group.snapshots.get(i.id) or {}).get("position")
                           and rank_of(i) > rank and held_days(i, today) >= HOLD_DAYS], key=rank_of, reverse=True)
            out, freed = [], 0.0
            for i in flat:
                if used - freed + margin <= MARGIN_CAP:
                    break
                out.append(i)
                freed += m_of(i)
            if out and used - freed + margin <= MARGIN_CAP:              # only when that really makes room: never removed for nothing
                for worst in out:
                    bank_pnl(st, worst, group.snapshots.get(worst.id) or {})
                    group.remove(worst.id, owner=owner)
                    _log(st, f"{worst.symbol} replaced by {sym}: margin full, no BUY in {held_days(worst, today)} sessions, {sym} ranks higher")
                used -= freed
        if used + margin > MARGIN_CAP:
            _log(st, f"{sym} skipped: margin ~₹{margin:,.0f} would pass the ₹{MARGIN_CAP:,.0f} cap (used ~₹{used:,.0f})")
            continue
        if risk is not None and risk > RISK_CAP:
            _log(st, f"{sym} skipped: risk to the first stop ~₹{risk:,.0f} is above ₹{RISK_CAP:,.0f}")
            continue
        try:
            inst = await group.add(sym, "FUTURE", "1D", 1, None, owner=owner, long_only=True, auto=True)
        except Exception as exc:
            _log(st, f"{sym} not added: {str(exc)[:120]}")
            continue
        if not getattr(inst, "auto", False):                            # the owner already had this symbol by hand: leave theirs alone
            continue
        used += margin
        st.setdefault("auto_since", {})[inst.id] = dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M")
        where = (f"BUY point {p['point']}, {p['distance_pct']}% below" if p.get("point") is not None else "its BUY signal already came, waits for the next")
        bt = p.get("bt") or {}
        _log(st, f"{sym} added (paper, Only BUY): close {p['close']}, {where}, weekly RSI {round(p['weekly_rsi'] or 0, 1)}, sector {', '.join(p['sectors'])}, "
                 f"backtest {bt.get('trades')} trades PF {bt.get('pf')} DD {bt.get('max_dd_pct')}%, margin ~₹{margin:,.0f}")


def adopt(group, owner: str, st: dict, picked: set) -> bool:
    """Auto stocks under another account (the old legacy_owner.txt) move to the owner's own Only-BUY copy; runs in apply and when the page opens
    (9 Dec 2026), so no scan is needed. True when something changed."""
    picked = set(picked) | {p.get("symbol") for p in st.get("picks") or []}
    changed = False
    moved = set()
    for inst in [i for i in group.instruments.values() if getattr(i, "auto", False) and i.owner != owner]:   # auto stocks under another account
        if not (group.snapshots.get(inst.id) or {}).get("position"):                                         # (the old owner file): flat ones go
            group.remove(inst.id, owner=inst.owner)
            moved.add(inst.symbol)
            changed = True
            _log(st, f"{inst.symbol} (auto, other account) removed: Auto Stocks belong to the owner's own account")
    for inst in [i for i in group.instruments.values() if i.owner == owner and not getattr(i, "auto", False) and getattr(i, "long_only", False)
                 and i.timeframe == "1D" and i.symbol in picked | moved]:
        st.setdefault("auto_since", {})[inst.id] = dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M")
        inst.auto, changed = True, True                    # the owner's own Only-BUY copy of a pick IS the auto stock (DIVISLAB, LAURUSLABS on Sahi)
        e = group.engine_of(inst.id)
        if e is not None:
            e._save()
        _log(st, f"{inst.symbol} taken into Auto Stocks: the owner's Only-BUY {inst.symbol} already runs it")
    return changed


def auto_since(st: dict, inst) -> str:
    """When this instrument became an Auto Stock ('YYYY-MM-DD HH:MM'): its own record, else the log line of the move (DIVISLAB / LAURUSLABS ran as
    the owner's own strategy from 10 Nov and became auto on 9 Dec 2026), else when it was added."""
    got = (st.get("auto_since") or {}).get(inst.id)
    if got:
        return got
    for l in reversed(st.get("log") or []):
        if l.get("msg", "").startswith(f"{inst.symbol} taken into Auto Stocks"):
            return l["at"]
    return str(getattr(inst, "added_at", "") or "").replace("T", " ")[:16]


def item_pnl(st: dict, inst, snap: dict) -> dict:
    """Paper P&L of one Auto Stock counted only from trades entered after it became auto (owner, 14 Dec 2026: 'sab chize proper')."""
    since = auto_since(st, inst)
    rows = [t for t in snap.get("trades") or [] if t.get("live") and str(t.get("entry_date") or "") >= since]
    done = [t for t in rows if t.get("status") in ("WIN", "LOSS", "BREAKEVEN")]
    return {"since": since, "done": sorted(done, key=lambda t: str(t.get("exit_date") or "")),
            "realized": round(sum(float(t.get("pnl_amount") or 0) for t in done), 2),
            "unrealized": round(sum(float(t.get("pnl_amount") or 0) for t in rows if t.get("status") == "OPEN"), 2),
            "trades": len(done), "wins": len([t for t in done if float(t.get("pnl_amount") or 0) > 0])}


def bank_pnl(st: dict, inst, snap: dict) -> None:
    """A stock leaving Auto Stocks keeps its paper P&L in the Auto Stocks total (owner, 9 Dec 2026: 'p and l alag se maintain hoga ... total sab
    stock ke milakar'): its realized P&L since it became auto goes to st['closed']."""
    p = item_pnl(st, inst, snap)
    st.setdefault("closed", []).append({"symbol": inst.symbol, "added_at": p["since"][:10], "removed_at": dt.datetime.now(IST).date().isoformat(),
                                        "trades": p["trades"], "wins": p["wins"], "pnl": p["realized"]})
    (st.get("auto_since") or {}).pop(inst.id, None)


def pnl_summary(st: dict, items: list[dict]) -> dict:
    """The Auto Stocks P&L, apart from every other strategy: running stocks' realized + open P&L since they were added, plus stocks already removed."""
    closed = st.get("closed") or []
    realized = sum(i.get("realized") or 0 for i in items) + sum(c["pnl"] for c in closed)
    open_ = sum(i.get("unrealized") or 0 for i in items)
    trades = sum(i.get("trades") or 0 for i in items) + sum(c["trades"] for c in closed)
    wins = sum(i.get("wins") or 0 for i in items) + sum(c["wins"] for c in closed)
    return {"total": round(realized + open_, 2), "realized": round(realized, 2), "open": round(open_, 2), "trades": trades, "wins": wins,
            "win_pct": round(wins / trades * 100, 1) if trades else None, "closed": closed[-50:]}


def owner_id() -> str | None:
    """The owner's account: the first developer, made by scripts/create_owner.py (created_by empty), the same rule as authz.is_owner. 9 Dec 2026:
    the old legacy_owner.txt pointed at another account, so the Auto Stocks page (the logged-in owner) showed none."""
    try:
        from app.db import platform_db
        r = platform_db.connect().execute("SELECT id FROM users WHERE role='developer' AND created_by IS NULL AND status='ACTIVE' ORDER BY rowid LIMIT 1").fetchone()
        if r:
            return r[0]
    except Exception:
        pass
    from app.paper_trading.engine import LEGACY_OWNER_PATH
    try:
        return LEGACY_OWNER_PATH.read_text().strip() or None
    except OSError:
        return None


_running = asyncio.Lock()


async def run_once(group, force: bool = False) -> dict:
    async with _running:
        st = load_state()
        if not st.get("enabled", True) and not force:
            return st
        owner = owner_id()
        if owner is None:
            _log(st, "no owner account yet: nothing done")
            save_state(st)
            return st
        eng = group.sahi or group.angel
        try:
            from app import sector_rotation
            now = dt.datetime.now(IST).replace(tzinfo=None)
            _log(st, f"Best stocks: reading {st.get('rotation_stocks') or 'about 660'} stocks in the background on "
                     f"{'Sahi' if eng is group.sahi else 'Angel One'} (slow on purpose, the app is not loaded)")
            save_state(st)
            try:                                                        # the F&O list first: the scan picks only F&O stocks
                from app import fo_list
                ch = await fo_list.refresh()
                if ch:
                    _log(st, f"F&O list updated: added {', '.join(ch['added']) or 'none'}; removed {', '.join(ch['removed']) or 'none'}")
            except Exception as exc:
                _log(st, f"F&O list not refreshed (the last list stays): {str(exc)[:120]}")
            rot = await scanner_rotation(now)
            if rot is not None:
                _log(st, f"steady leaders from the scanner's rotation.json ({rot.get('as_of')}, from 2010)")
            else:                                                       # the scanner's file is old or not there: our own (from 2017), no laptop needed
                rot = await sector_rotation.build(eng.provider, now, pace=BG_PACE)
            st["rotation_stocks"] = rot.get("read")
            st["rotation"] = {"as_of": rot["as_of"], "sectors": [{"key": x["key"], "now": x["now"], "consistent": x["consistent"][:PICK_N]}
                                                               for x in rot["sectors"]]}
            result = await scan(eng.provider, rotation=rot, sleep=asyncio.sleep)
        except Exception as exc:
            from app import sector_rotation
            sector_rotation.PROGRESS["running"] = False
            _log(st, f"scan failed: {str(exc)[:160]}")
            save_state(st)
            return st
        st.update(result)
        st["source"] = "Sahi" if eng is group.sahi else "Angel One"
        _log(st, f"scan done on {st['source']}: leading {result['leading']}, strong {', '.join(result['strong']) or 'none'}; "
                 f"{len(result['picks'])} pick(s) of {result['universe']} Best stocks (rotation {result['rotation_as_of']})")
        if st.get("enabled", True):
            await apply(group, owner, result, st)
        st["last_day"] = dt.datetime.now(IST).date().isoformat()
        st["scan_v"] = SCAN_V
        save_state(st)
        return st


async def loop(group) -> None:
    """Once a trading day (Mon-Fri, not an NSE holiday) after RUN_AFTER IST. The F&O list is also checked once a minute after start-up (a deploy
    shows a change the same day) and then with every scan."""
    await asyncio.sleep(60)
    try:
        from app import fo_list
        ch = await fo_list.refresh()
        if ch:
            st = load_state()
            _log(st, f"F&O list updated: added {', '.join(ch['added']) or 'none'}; removed {', '.join(ch['removed']) or 'none'}")
            save_state(st)
    except Exception:
        log.exception("F&O list refresh failed")
    while True:
        try:
            now = dt.datetime.now(IST)
            st = load_state()
            due = st.get("last_day") != now.date().isoformat() or st.get("scan_v") != SCAN_V   # also once after a deploy that changed the scan
            if now.weekday() < 5 and now.time() >= RUN_AFTER and due and _trading_day(now.date()):
                await run_once(group)
        except Exception:
            log.exception("auto picks run failed")
        await asyncio.sleep(300)


def _last_trading_day(now: dt.datetime) -> dt.date:
    """The latest day whose close is final at `now` (today after 15:30, else the day before), skipping weekends and holidays."""
    d = now.date() if now.time() >= dt.time(15, 30) else now.date() - dt.timedelta(days=1)
    while d.weekday() >= 5 or not _trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def _trading_day(d: dt.date) -> bool:
    try:
        from app.ops import market_calendar
        return not market_calendar.closes_day(market_calendar.entry(d))
    except Exception:
        return True
