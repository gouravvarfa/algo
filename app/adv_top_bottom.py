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
STOCK_BREAKEVEN_PCT = 3.0            # the Top Bottom stock rule (index is 2%); Advanced is user-picked stocks
DAILY_DAYS = 1900                    # ~5 years of daily candles, like the Top Bottom backtest
MAX_STOCKS = 30                      # per person, a sane cap
RECENT_TRADES = 40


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
    """The F&O stock list (liquid, tradeable names), for the add-stock search suggestions. Shipped with the code and
    self-updated daily (app/fo_list.py); [] if it cannot be read, so the add box still works by typing a full symbol."""
    try:
        from app import fo_list
        return sorted(fo_list.symbols())
    except Exception:
        log.debug("adv-top-bottom: F&O universe unavailable", exc_info=True)
        return []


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
                    recent: int = RECENT_TRADES) -> dict:
    """Pure: real daily OHLC in, the Advanced Top Bottom view out. Transforms to Heikin-Ashi bodies, then runs the
    Top Bottom engine on the HA-close line (intraday=None -> pure close-driven). No I/O; unit-tested on its own."""
    from app.strategy.top_bottom.backtest import SWING_LEFT_BARS, SWING_RIGHT_BARS, run_top_bottom_backtest
    from app.strategy.top_bottom.swing_detection import detect_confirmed_swings
    from app.strategy.top_bottom.heikin_ashi import ha_series

    hd, ho, hh, hl, hc = ha_series(dates, opens, highs, lows, closes)
    if not hc:
        return {"symbol": symbol, "candles": [], "swings": [], "latest_top": None, "latest_bottom": None,
                "position": None, "trades": [], "last_close": None}

    _signals, trades = run_top_bottom_backtest(symbol, symbol, "", "STOCK", 0, hd, hc, ho,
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
                    "active_stop": round(open_trade.active_stop, 2), "pnl_points": round(unreal, 2)}

    def trade_row(t):
        return {"direction": t.direction, "entry_date": _iso(t.entry_date), "entry_price": round(t.entry_price, 2),
                "exit_date": _iso(t.exit_date) if t.exit_date else None,
                "exit_price": round(t.exit_price, 2) if t.exit_price is not None else None,
                "exit_reason": t.exit_reason, "pnl_points": round(t.pnl_points, 2) if t.pnl_points is not None else None,
                "open": t.is_open}

    return {
        "symbol": symbol,
        "candles": [{"date": _iso(d), "open": round(o, 2), "close": round(c, 2)} for d, o, c in zip(hd, ho, hc)],
        "swings": [{"kind": s.kind, "date": _iso(s.pivot_date), "confirmed_date": _iso(s.confirmed_date), "price": round(s.price, 2)} for s in swings],
        "latest_top": round(latest_top, 2) if latest_top is not None else None,
        "latest_bottom": round(latest_bottom, 2) if latest_bottom is not None else None,
        "position": position,
        "trades": [trade_row(t) for t in list(reversed(trades))[:recent]],
        "last_close": round(last_close, 2),
    }


async def evaluate(provider, symbol: str, now: dt.datetime) -> dict:
    """Fetch this stock's real daily candles and return its Advanced Top Bottom view. Reads candles only; no order."""
    from app.indicators.confirmed_bars import drop_incomplete_trailing_daily_bar
    m = await provider.resolve_equity(symbol)
    if m is None:
        raise LookupError(f"{symbol}: not found")
    df = await provider.get_daily_ohlc_range(m.exch_seg, m.token, now - dt.timedelta(days=DAILY_DAYS), now)
    if len(df):
        df = df[df.index.dayofweek < 5]
        df = drop_incomplete_trailing_daily_bar(df, now)
    if not len(df):
        return {"symbol": symbol, "candles": [], "swings": [], "latest_top": None, "latest_bottom": None,
                "position": None, "trades": [], "last_close": None}
    dates = [d.to_pydatetime() if hasattr(d, "to_pydatetime") else d for d in df.index]
    return evaluate_series(symbol, dates, list(df["open"]), list(df["high"]), list(df["low"]), list(df["close"]))
