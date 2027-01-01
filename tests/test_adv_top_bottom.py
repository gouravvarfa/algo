"""Advanced Top Bottom (app/adv_top_bottom.py): HA-line engine + the per-user add / remove list."""
import asyncio
import datetime as dt
import json

import pandas as pd

from app import adv_top_bottom as adv


def _ohlc(path):
    dates = [dt.datetime(2026, 1, 1) + dt.timedelta(days=i) for i in range(len(path))]
    opens, highs, lows, closes = [], [], [], []
    prev = path[0]
    for c in path:
        o = prev
        opens.append(o)
        closes.append(c)
        highs.append(max(o, c) + 1.0)
        lows.append(min(o, c) - 1.0)
        prev = c
    return dates, opens, highs, lows, closes


def test_evaluate_series_runs_the_engine_on_the_ha_close_line():
    path = [100, 102, 104, 106, 108, 110, 109, 107, 105, 103, 101, 103, 105, 107, 109, 111, 113, 115, 114, 112]
    dates, o, h, l, c = _ohlc(path)
    v = adv.evaluate_series("TEST", dates, o, h, l, c)
    assert v["symbol"] == "TEST"
    assert len(v["candles"]) == len(path)
    assert set(v["candles"][0].keys()) == {"date", "open", "high", "low", "close"}   # HA candle with wicks
    assert abs(v["candles"][0]["close"] - round((o[0] + h[0] + l[0] + c[0]) / 4, 2)) < 0.01   # HA close line
    assert isinstance(v["swings"], list) and len(v["swings"]) >= 1           # tops / bottoms detected on the HA line
    assert isinstance(v["trades"], list)
    assert v["last_close"] is not None
    assert isinstance(v["candles"][0]["date"], str)                          # ISO, JSON-safe
    if v["position"] is not None:
        assert set(v["position"]) >= {"direction", "entry_price", "active_stop", "system_point", "pnl_points"}
        assert v["position"]["direction"] in ("BUY", "SELL")
    json.dumps(v)                                                           # fully serialisable for the API


def test_empty_series_is_handled():
    v = adv.evaluate_series("X", [], [], [], [], [])
    assert v["candles"] == [] and v["position"] is None and v["last_close"] is None


def test_add_and_remove_a_specific_stock():
    st = {}
    u = adv.user_state(st, "u1")
    now = dt.datetime(2026, 12, 30, 10)
    ok, _ = adv.add_stock(u, "reliance", now)
    assert ok and u["stocks"] == ["RELIANCE"]
    ok, _ = adv.add_stock(u, "RELIANCE", now)              # duplicate refused
    assert not ok and u["stocks"] == ["RELIANCE"]
    adv.add_stock(u, "TCS", now)
    assert u["stocks"] == ["RELIANCE", "TCS"]
    ok, _ = adv.remove_stock(u, "reliance", now)           # case-insensitive remove of one specific stock
    assert ok and u["stocks"] == ["TCS"]
    ok, _ = adv.remove_stock(u, "NOPE", now)               # not in the list
    assert not ok and u["stocks"] == ["TCS"]
    assert u["log"]                                        # every change is logged


def test_state_round_trips(tmp_path, monkeypatch):
    monkeypatch.setattr(adv, "STATE_PATH", tmp_path / "state.json")
    st = {}
    u = adv.user_state(st, "u2")
    adv.add_stock(u, "INFY", dt.datetime(2026, 12, 30, 10))
    adv.save_state(st)
    again = adv.load_state()
    assert again["users"]["u2"]["stocks"] == ["INFY"]


# --------------------------------------------------------------------------- the daily-candle cache (throttle-proofing)
_PATH = [100, 102, 104, 106, 108, 110, 109, 107, 105, 103, 101, 103, 105, 107, 109, 111, 113, 115, 114, 112]


class _Meta:
    exch_seg = "NSE"
    token = "9999"


class _Prov:
    """A stand-in provider: counts its daily-candle calls so a test can prove when Angel was (not) hit."""
    def __init__(self, df=None, fail=False):
        self._df, self._fail, self.calls = df, fail, 0

    async def resolve_index(self, sym):
        return _Meta()

    async def resolve_equity(self, sym):
        return _Meta()

    async def get_daily_ohlc_range(self, exch, token, since, now):
        self.calls += 1
        if self._fail:
            raise RuntimeError("AngelOneApiError: HTTP 403")
        return self._df


def _frame(path):
    dates, o, h, l, c = _ohlc(path)
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c}, index=pd.DatetimeIndex(dates))


async def _no_future(sym):
    return (None, None, 0)


def test_daily_cache_round_trips_to_the_same_view(tmp_path, monkeypatch):
    monkeypatch.setattr(adv, "DAILY_CACHE_DIR", tmp_path / "dc")
    dates, o, h, l, c = _ohlc(_PATH)
    live = adv.evaluate_series("TEST", dates, o, h, l, c, instrument_class="STOCK", lot_size=50)
    adv._save_daily_cache("9999", "TEST", dt.datetime(2027, 1, 1, 16), dates, o, h, l, c)
    view = adv._view_from_cache(adv._load_daily_cache("9999"), "TEST", "STOCK", adv.STOCK_BREAKEVEN_PCT,
                                50, None, None, stale=True)
    assert view["candles"] == live["candles"]             # byte-for-byte the same engine output off the saved series
    assert view["trades"] == live["trades"]
    assert view["last_close"] == live["last_close"]
    assert view["stale"] is True and view["data_as_of"] == "2027-01-01"


def test_evaluate_serves_the_saved_line_when_angel_throttles(tmp_path, monkeypatch):
    monkeypatch.setattr(adv, "DAILY_CACHE_DIR", tmp_path / "dc")
    monkeypatch.setattr(adv, "_future_info", _no_future)
    monkeypatch.setattr(adv, "_market_open", lambda now: True)
    ok = _Prov(df=_frame(_PATH))
    first = asyncio.run(adv.evaluate(ok, "TEST", dt.datetime(2027, 1, 1, 14)))   # fills the disk cache
    assert ok.calls == 1 and not first.get("stale")
    bad = _Prov(fail=True)                                                       # another day, Angel now throttling
    later = asyncio.run(adv.evaluate(bad, "TEST", dt.datetime(2027, 1, 2, 14)))
    assert bad.calls == 1                                                        # it did try Angel first
    assert later.get("stale") is True                                           # ...then fell back, marked stale
    assert later["candles"] == first["candles"]                                 # last-known line, never "could not evaluate"


def test_evaluate_reuses_the_sessions_copy_without_calling_angel(tmp_path, monkeypatch):
    monkeypatch.setattr(adv, "DAILY_CACHE_DIR", tmp_path / "dc")
    monkeypatch.setattr(adv, "_future_info", _no_future)
    monkeypatch.setattr(adv, "_market_open", lambda now: True)
    prov = _Prov(df=_frame(_PATH))
    asyncio.run(adv.evaluate(prov, "TEST", dt.datetime(2027, 1, 1, 14)))         # first: fetch + save
    assert prov.calls == 1
    again = asyncio.run(adv.evaluate(prov, "TEST", dt.datetime(2027, 1, 1, 14, 30)))   # same session: from disk
    assert prov.calls == 1 and not again.get("stale")                           # no second Angel call, and it is fresh
