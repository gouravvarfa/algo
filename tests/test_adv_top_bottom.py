"""Advanced Top Bottom (app/adv_top_bottom.py): HA-line engine + the per-user add / remove list."""
import datetime as dt
import json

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
