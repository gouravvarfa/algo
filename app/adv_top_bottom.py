"""Advanced Top Bottom (owner, 30 Dec 2026): the Top Bottom system run on a Heikin-Ashi line.

Two differences from Top Bottom, nothing else:
  * Candles are Heikin-Ashi, bodies only (HA open + HA close, no wicks) — app/strategy/top_bottom/heikin_ashi.py.
  * The line is MA 1 of the HA close, i.e. the HA close series itself.
Tops, bottoms, entries, the trailing stop and the reverse all work exactly as Top Bottom, but on that HA-close line:
the proven daily engine (app/strategy/top_bottom/backtest.py, close-driven) is fed HA closes as its `closes`. Because an
HA close is only known at a day's end, this is a daily (end-of-day) strategy — no intraday whipsaw on a half-formed bar.

Each PERSON picks their own stocks (add / remove); there is no admin list and no auto-picking here, and NOTHING places
a real order — paper only, like every other research page. State is this module's own file, separate from Top Bottom's.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

STATE_PATH = Path("data/adv_top_bottom/state.json")
DAILY_CACHE_DIR = STATE_PATH.parent / "daily_cache"   # one <token>.json per instrument: the last daily candles we fetched,
                                                      # kept on disk so a restart + an Angel throttle still shows the line
STOCK_BREAKEVEN_PCT = 0.03          # FRACTION, as the engine wants (entry x (1+pct)): stocks arm the breakeven stop at +3%,
                                    # exactly like Top Bottom. Indices pass breakeven_pct=None -> the engine's own 2% index rule.
DAILY_DAYS = 1900                    # ~5 years of daily candles, like the Top Bottom backtest
MAX_STOCKS = 30                      # per person, a sane cap
RECENT_TRADES = 40
# Tradeable indices a person can add (same F&O universe as Top Bottom): each resolves as an index for its daily candles
# and has a listed index future for its lot size. Space-less tokens, so _clean_symbol keeps them whole.
INDICES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50")


# ------------------------------------------------------------------------------------------------------------ state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return {"users": {}}


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(STATE_PATH.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f)
        os.replace(tmp, STATE_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def user_state(st: dict, uid: str) -> dict:
    u = st.setdefault("users", {}).setdefault(uid, {})
    u.setdefault("stocks", [])
    u.setdefault("log", [])
    return u


def universe() -> list[str]:
    """The add-box search list: the tradeable indices first, then the F&O stock names (liquid futures — app/fo_list.py,
    shipped with the code and self-updated daily). The indices are always offered even if the stock list cannot be read,
    and typing a full symbol always works too."""
    try:
        from app import fo_list
        stocks = sorted(fo_list.symbols())
    except Exception:
        log.debug("adv-top-bottom: F&O universe unavailable", exc_info=True)
        stocks = []
    return list(INDICES) + [s for s in stocks if s not in INDICES]


async def _future_info(symbol: str) -> tuple[str | None, str | None, int]:
    """The nearest listed future (stock FUTSTK or index FUTIDX) straight from Angel One's own scrip master — never
    guessed. Returns (trading_symbol, expiry_iso, lot_size), exactly like Top Bottom's "BANKNIFTY25JAN27F · exp
    2027-01-25". (None, None, 0) if the name has no listed future (then P&L stays in points, not rupees)."""
    try:
        from app.providers import angelone_scrip_master as sm
        up = symbol.strip().upper()
        contracts = [c for c in await sm.get_future_contracts(up) if c.underlying.upper() == up]
        if contracts:
            c = min(contracts, key=lambda c: c.expiry)
            return c.trading_symbol, c.expiry, int(c.lot_size or 0)
    except Exception:
        log.debug("adv-top-bottom: future lookup failed for %s", symbol, exc_info=True)
    return None, None, 0


def note(u: dict, msg: str, now: dt.datetime) -> None:
    u.setdefault("log", []).insert(0, {"at": now.strftime("%Y-%m-%d %H:%M"), "msg": msg})
    u["log"] = u["log"][:100]


def _clean_symbol(symbol: str) -> str:
    return "".join(ch for ch in (symbol or "").strip().upper() if ch.isalnum() or ch in "-&")


def add_stock(u: dict, symbol: str, now: dt.datetime) -> tuple[bool, str]:
    """Add a stock to this person's own list. Returns (changed, message)."""
    sym = _clean_symbol(symbol)
    if not sym:
        return False, "no symbol"
    if sym in u["stocks"]:
        return False, f"{sym} already in the list"
    if len(u["stocks"]) >= MAX_STOCKS:
        return False, f"at most {MAX_STOCKS} stocks"
    u["stocks"].append(sym)
    note(u, f"added {sym}", now)
    return True, f"added {sym}"


def remove_stock(u: dict, symbol: str, now: dt.datetime) -> tuple[bool, str]:
    """Remove one specific stock from this person's own list. Returns (changed, message)."""
    sym = _clean_symbol(symbol)
    if sym not in u["stocks"]:
        return False, f"{sym} not in the list"
    u["stocks"] = [s for s in u["stocks"] if s != sym]
    note(u, f"removed {sym}", now)
    return True, f"removed {sym}"


# ------------------------------------------------------------------------------------------------------ evaluation
def _iso(x) -> str:
    try:
        return x.isoformat()
    except AttributeError:
        return str(x)


def evaluate_series(symbol: str, dates: list, opens: list[float], highs: list[float], lows: list[float],
                    closes: list[float], breakeven_pct: float | None = STOCK_BREAKEVEN_PCT,
                    recent: int = RECENT_TRADES, instrument_class: str = "STOCK", lot_size: int = 0,
                    contract: str | None = None, expiry: str | None = None) -> dict:
    """Pure: real daily OHLC in, the Advanced Top Bottom view out. Transforms to Heikin-Ashi bodies, then runs the
    Top Bottom engine on the HA-close line (intraday=None -> pure close-driven), one lot of `lot_size` so the P&L is in
    rupees like Top Bottom (points when lot_size is 0). No I/O; unit-tested on its own."""
    from app.strategy.top_bottom.backtest import SWING_LEFT_BARS, SWING_RIGHT_BARS, run_top_bottom_backtest
    from app.strategy.top_bottom.swing_detection import detect_confirmed_swings
    from app.strategy.top_bottom.heikin_ashi import ha_series

    hd, ho, hh, hl, hc = ha_series(dates, opens, highs, lows, closes)
    if not hc:
        return {"symbol": symbol, "instrument_class": instrument_class, "lot_size": lot_size, "contract": contract,
                "expiry": expiry, "candles": [], "swings": [],
                "latest_top": None, "latest_bottom": None, "position": None, "trades": [], "last_close": None}

    _signals, trades = run_top_bottom_backtest(symbol, contract or symbol, expiry or "", instrument_class, lot_size, hd, hc, ho,
                                               intraday=None, highs=hh, lows=hl, breakeven_pct=breakeven_pct)
    swings = detect_confirmed_swings(hd, hc, SWING_LEFT_BARS, SWING_RIGHT_BARS)
    latest_top = next((s.price for s in reversed(swings) if s.kind == "TOP"), None)
    latest_bottom = next((s.price for s in reversed(swings) if s.kind == "BOTTOM"), None)

    last_close = hc[-1]
    open_trade = next((t for t in reversed(trades) if t.is_open), None)
    position = None
    if open_trade is not None:
        unreal = (last_close - open_trade.entry_price) if open_trade.direction == "BUY" else (open_trade.entry_price - last_close)
        position = {"direction": open_trade.direction, "entry_date": _iso(open_trade.entry_date),
                    "entry_price": round(open_trade.entry_price, 2), "system_point": round(open_trade.system_point, 2),
                    "initial_sl": round(open_trade.initial_sl, 2), "active_stop": round(open_trade.active_stop, 2),
                    "breakeven_armed": open_trade.breakeven_date is not None, "pnl_points": round(unreal, 2),
                    "pnl_rupees": round(unreal * lot_size, 2) if lot_size else None}

    def trade_row(t):
        return {"direction": t.direction, "entry_date": _iso(t.entry_date), "entry_price": round(t.entry_price, 2),
                "exit_date": _iso(t.exit_date) if t.exit_date else None,
                "exit_price": round(t.exit_price, 2) if t.exit_price is not None else None,
                "exit_reason": t.exit_reason, "pnl_points": round(t.pnl_points, 2) if t.pnl_points is not None else None,
                "pnl_rupees": round(t.pnl_amount, 2) if t.pnl_amount is not None else None, "open": t.is_open}

    return {
        "symbol": symbol,
        "instrument_class": instrument_class,
        "lot_size": lot_size,
        "contract": contract,
        "expiry": expiry,
        "candles": [{"date": _iso(d), "open": round(o, 2), "high": round(hi, 2), "low": round(lo, 2), "close": round(c, 2)}
                    for d, o, hi, lo, c in zip(hd, ho, hh, hl, hc)],
        "swings": [{"kind": s.kind, "date": _iso(s.pivot_date), "confirmed_date": _iso(s.confirmed_date), "price": round(s.price, 2)} for s in swings],
        "latest_top": round(latest_top, 2) if latest_top is not None else None,
        "latest_bottom": round(latest_bottom, 2) if latest_bottom is not None else None,
        "position": position,
        "trades": [trade_row(t) for t in list(reversed(trades))[:recent]],
        "last_close": round(last_close, 2),
    }


# ------------------------------------------------------------------------------------------- the daily-candle cache
# Stocks are fetched from Angel One on demand (unlike NIFTY, they are not in the live feed), and Angel throttles the
# candle endpoint hard (HTTP 403) on quiet days; a deploy/restart then empties the in-memory view cache, so the next
# request hit a throttle with nothing to fall back on and the page read "could not evaluate". So every successful fetch
# is also written to disk: a throttle (even straight after a restart) then serves the last saved line, and a copy
# already fetched for the session is served without calling Angel at all — far less load on the shared data account.
def _daily_cache_path(token: str) -> Path:
    return DAILY_CACHE_DIR / f"{token}.json"


def _load_daily_cache(token: str) -> dict | None:
    try:
        data = json.loads(_daily_cache_path(token).read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("dates") or not all(
            k in data for k in ("dates", "open", "high", "low", "close")):
        return None                                   # ignore a partial/old-shape file rather than crash evaluate()
    return data


def _market_open(now: dt.datetime):
    """True / False if the NSE cash session is open at `now`, or None when that cannot be told — never assume either."""
    try:
        from app.paper_trading.engine import NSE, market_open
        return bool(market_open(now, NSE))
    except Exception:
        log.debug("adv-top-bottom: market_open check failed", exc_info=True)
        return None


def _save_daily_cache(token: str, sym: str, now: dt.datetime, dates: list, opens, highs, lows, closes) -> None:
    payload = {
        "token": str(token), "symbol": sym, "fetched_at": now.isoformat(),
        "session_complete": _market_open(now) is False,   # fetched after the close -> today's finished bar is in here
        "dates": [d.isoformat() if hasattr(d, "isoformat") else str(d) for d in dates],
        "open": [float(x) for x in opens], "high": [float(x) for x in highs],
        "low": [float(x) for x in lows], "close": [float(x) for x in closes],
    }
    DAILY_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(DAILY_CACHE_DIR), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, _daily_cache_path(token))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _view_from_cache(cache: dict, sym: str, klass: str, breakeven, lot: int, contract, expiry, *, stale: bool) -> dict:
    """Rebuild the view straight from a saved daily series — same inputs evaluate_series got live, so the same output."""
    dates = [dt.datetime.fromisoformat(d) for d in cache["dates"]]
    view = evaluate_series(sym, dates, cache["open"], cache["high"], cache["low"], cache["close"],
                           breakeven_pct=breakeven, instrument_class=klass, lot_size=lot, contract=contract, expiry=expiry)
    if stale:
        view["stale"] = True
        view["data_as_of"] = (cache.get("fetched_at") or "")[:10] or None
    return view


async def evaluate(provider, symbol: str, now: dt.datetime) -> dict:
    """Fetch this instrument's real daily candles and return its Advanced Top Bottom view. An index resolves as an index
    (the engine's own 2% breakeven rule); every other name is an F&O stock (3%). It is sized at one lot of the real
    futures lot size, like Top Bottom. Reads candles only; never places an order."""
    from app.indicators.confirmed_bars import drop_incomplete_trailing_daily_bar
    sym = _clean_symbol(symbol)
    is_index = sym in INDICES
    if is_index:
        m = await provider.resolve_index(sym)
        klass, breakeven = "INDEX", None          # None -> the engine's own index breakeven rule (2%)
    else:
        m = await provider.resolve_equity(sym)
        klass, breakeven = "STOCK", STOCK_BREAKEVEN_PCT
    if m is None:
        raise LookupError(f"{sym}: not found")
    contract, expiry, lot = await _future_info(sym)
    since = now - dt.timedelta(days=DAILY_DAYS)

    # Serve the saved copy without touching Angel when it already holds this session's completed history: during market
    # hours today's bar is still forming and is dropped anyway, and after the close a copy fetched post-close already
    # has today's finished bar. This is what cuts the shared-account load; only a new session needs a fresh fetch.
    cache = _load_daily_cache(m.token)
    open_now = _market_open(now)
    if cache and cache.get("fetched_at", "")[:10] == now.date().isoformat() and (
            open_now is True or (open_now is False and cache.get("session_complete"))):
        return _view_from_cache(cache, sym, klass, breakeven, lot, contract, expiry, stale=False)

    try:
        df = await provider.get_daily_ohlc_range(m.exch_seg, m.token, since, now)
    except Exception as exc:
        # Angel One throttles candle requests (HTTP 403) hard on quiet days, and a restart has just emptied the
        # in-memory view cache; serve the last saved daily copy (marked stale) so a throttle shows the last-known line
        # instead of "could not evaluate". Only if nothing was ever saved, fall back to the live store, then give up.
        if cache:
            log.warning("adv-top-bottom: %s daily from the disk cache (%s)", sym, str(exc)[:60])
            return _view_from_cache(cache, sym, klass, breakeven, lot, contract, expiry, stale=True)
        from app.live import candle_store
        df = candle_store.get(m.token, "ONE_DAY", since)
        if not len(df):
            raise
        log.warning("adv-top-bottom: %s daily from the live store (%s)", sym, str(exc)[:60])
    if len(df):
        df = df[df.index.dayofweek < 5]
        df = drop_incomplete_trailing_daily_bar(df, now)
    if not len(df):
        return {"symbol": sym, "instrument_class": klass, "lot_size": lot, "contract": contract, "expiry": expiry,
                "candles": [], "swings": [],
                "latest_top": None, "latest_bottom": None, "position": None, "trades": [], "last_close": None}
    dates = [d.to_pydatetime() if hasattr(d, "to_pydatetime") else d for d in df.index]
    opens, highs, lows, closes = list(df["open"]), list(df["high"]), list(df["low"]), list(df["close"])
    _save_daily_cache(m.token, sym, now, dates, opens, highs, lows, closes)   # survive the next restart + throttle
    return evaluate_series(sym, dates, opens, highs, lows, closes,
                           breakeven_pct=breakeven, instrument_class=klass, lot_size=lot, contract=contract, expiry=expiry)
