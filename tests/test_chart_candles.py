"""Charts kept between polls must show exactly what making them anew shows (owner, 23 Dec 2026: "charts turant open hojaye", "market open
ho tab koi latency nhi aani chahiye"): chart_candles.Day against channel_break.bars, the Top Bottom 15-minute chart against the code it
replaced, fast_json against FastAPI's own encoding, and the candle store without iterrows against the one with it. Prices are SYNTHETIC."""
import asyncio
import datetime as dt
import json
import math
import random
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.encoders import jsonable_encoder
from starlette.responses import JSONResponse

from app import channel_break as cb, chart_candles, fast_json, intraday_chart
from app.live import candle_store
from app.paper_trading.engine import intraday_candles

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
D = dt.date(2026, 12, 22)


def _walk(day, n, seed, start="09:15", gaps=0.05):
    rnd = random.Random(seed)
    t = dt.datetime.combine(day, dt.time.fromisoformat(start))
    px, out = 25000.0 + seed, []
    for _ in range(n):
        o = px
        px = round(px + rnd.uniform(-6, 6), 2)
        if rnd.random() >= gaps:                               # a minute without a trade now and then
            out.append((t, o, round(max(o, px) + rnd.uniform(0, 3), 2), round(min(o, px) - rnd.uniform(0, 3), 2), px))
        t += dt.timedelta(minutes=1)
    return out


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("tf", [3, 15])
def test_kept_candles_equal_candles_made_anew_on_every_poll_with_late_ticks(seed, tf):
    rnd = random.Random(seed)
    mins = _walk(D, 375, seed)
    have: dict = {}
    day = chart_candles.Day(tf, cb.SESSION_OPEN, cb.SESSION_CLOSE)
    for i, m in enumerate(mins):
        have[m[0]] = list(m)
        if rnd.random() < 0.3 and i > 2:                       # a late tick changes the minute before
            k = mins[i - 1][0]
            have[k][4] = round(have[k][4] + rnd.uniform(-2, 2), 2)
            have[k][2], have[k][3] = max(have[k][2], have[k][4]), min(have[k][3], have[k][4])
        if rnd.random() < 0.5:
            continue                                           # not every minute is polled
        look = lambda k: tuple(have[k]) if k in have else None
        got = json.loads(day.json("k", D, max(have), look))
        want = [{"time": cb._ts(b["t"]), "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"]}
                for b in cb.bars([tuple(v) for _k, v in sorted(have.items())], D, m[0], tf, partial=True)]
        assert got == want
    assert json.loads(day.json("new key", D, None, lambda k: None)) == []


def _aware_builder(minutes):
    bars = {}
    for tok, ms in minutes.items():
        bars[tok] = {t.replace(tzinfo=IST): [o, h, l, c] for t, o, h, l, c in ms}
    return SimpleNamespace(bars=bars, minutes=lambda tok: [(m, *b) for m, b in sorted(bars.get(tok, {}).items())])


def _old_chart(db, token, size, days, exch, feed, now):
    """The endpoint as it was before 23 Dec 2026."""
    since = now - dt.timedelta(days=days)
    stored = candle_store.get(token, "ONE_MINUTE", since, db=db)
    rows = [(t.to_pydatetime(), float(r.open), float(r.high), float(r.low), float(r.close)) for t, r in stored.iterrows()]
    ticks = [(t.replace(tzinfo=None), o, h, l, c) for t, o, h, l, c in feed.builder.minutes(token) if t.replace(tzinfo=None) >= since]
    return {"contract": "X", "minutes": size, "candles": intraday_candles(rows, ticks, size, exch)}


def test_the_top_bottom_15_minute_chart_is_the_same_as_before_while_the_day_goes_on(tmp_path, monkeypatch):
    db = tmp_path / "c.db"
    monkeypatch.setattr(candle_store, "DB", db)
    monkeypatch.setattr(intraday_chart, "READ_EVERY", 0.0)       # every ask reads again: each step checks a fresh read too
    intraday_chart._CHARTS.clear()
    days = [D - dt.timedelta(days=k) for k in range(14, 0, -1) if (D - dt.timedelta(days=k)).weekday() < 5]
    stored = [m for i, d in enumerate(days) for m in _walk(d, 375, i)]
    today_all = _walk(D, 375, 99, gaps=0.0)
    store_today = today_all[:100]                                 # the candle API has given the morning
    candle_store.put("7", "ONE_MINUTE", pd.DataFrame([m[1:] for m in stored + store_today], columns=["open", "high", "low", "close"],
                                                     index=pd.DatetimeIndex([m[0] for m in stored + store_today])), db=db)
    prev_ticks = [(t, o + 1, h + 1, l - 1, c) for t, o, h, l, c in _walk(days[-1], 375, 5)[200:260]]       # yesterday's ticks: fill only
    live = prev_ticks + today_all[90:]

    def put(ms):
        candle_store.put("7", "ONE_MINUTE", pd.DataFrame([m[1:] for m in ms], columns=["open", "high", "low", "close"], index=pd.DatetimeIndex([m[0] for m in ms])), db=db)

    async def run():
        for step, upto in enumerate((140, 141, 200, 260, 374)):
            put([(t, o, h + 0.5, l, c) for t, o, h, l, c in today_all[100:upto - 20]])     # the candle API gives more of the day (and wins)
            feed = SimpleNamespace(builder=_aware_builder({"7": [m for m in live if m[0].date() < D or m[0] <= today_all[upto][0]]}),
                                   latest={"7": SimpleNamespace(exch_ts=(today_all[upto][0] + dt.timedelta(seconds=40)).replace(tzinfo=IST))})
            now = today_all[upto][0] + dt.timedelta(seconds=45)
            for size in (15, 5):
                await intraday_chart.body("7", size, 10, "NFO", "X", feed, now)               # starts a fresh read of the store
                ch = intraday_chart._CHARTS[("7", 10)]
                if ch.task is not None:
                    await ch.task
                got = json.loads(await intraday_chart.body("7", size, 10, "NFO", "X", feed, now))
                assert got == _old_chart(db, "7", size, 10, "NFO", feed, now), (step, size)
        # after the close Angel One's closing price comes stamped after 15:30 (not a drawn minute): today's candles still show
        feed.latest["7"] = SimpleNamespace(exch_ts=dt.datetime.combine(D, dt.time(15, 45)).replace(tzinfo=IST))
        intraday_chart._CHARTS.clear()
        now = dt.datetime.combine(D, dt.time(15, 50))
        assert json.loads(await intraday_chart.body("7", 15, 10, "NFO", "X", feed, now)) == _old_chart(db, "7", 15, 10, "NFO", feed, now)

    asyncio.run(run())


def test_fast_json_writes_what_fastapi_writes_and_falls_back_where_it_cannot():
    import numpy as np
    snap = {"ltp": np.float64(25812.35), "candles": [{"time": 1, "open": np.float64(1.5), "high": 2.0, "low": 1, "close": 1.25}],
            "position": None, "ok": True, "name": "NIFTY ₹", "at": dt.datetime(2026, 12, 22, 9, 15), "day": dt.date(2026, 12, 22), "n": np.int64(3)}
    want = JSONResponse(jsonable_encoder({k: v for k, v in snap.items() if k != "n"})).body
    assert fast_json.dumps({k: v for k, v in snap.items() if k != "n"}) == want
    assert json.loads(fast_json.dumps(snap))["n"] == 3
    keyed = {dt.date(2026, 12, 22): 1}                            # json cannot write a date key: FastAPI's way is used
    assert fast_json.dumps(keyed) == JSONResponse(jsonable_encoder(keyed)).body
    with pytest.raises(ValueError):
        fast_json.dumps({"x": float("nan")})                      # as JSONResponse: a NaN is an error, never invalid JSON
    a = {"x": 1}
    assert fast_json.cached("k", a) is fast_json.cached("k", a)
    assert fast_json.cached("k", {"x": 2}) == b'{"x":2}'          # a new object (a new evaluation) is written anew


def _old_put(token, interval, df):
    return [(str(token), interval, ts.strftime("%Y-%m-%d %H:%M:%S"), float(r.open), float(r.high), float(r.low), float(r.close),
             float(r.volume) if "volume" in df else 0.0) for ts, r in df.iterrows() if min(r.open, r.high, r.low, r.close) > 0]


@pytest.mark.parametrize("with_volume", [True, False])
def test_the_candle_store_without_iterrows_writes_and_reads_the_same_rows(tmp_path, with_volume):
    idx = pd.DatetimeIndex([dt.datetime(2026, 12, 22, 9, 15) + dt.timedelta(minutes=i) for i in range(6)])
    df = pd.DataFrame({"open": [1.0, 2, 0, 4, math.nan, 6], "high": [1.5, 2.5, 1, 4.5, 5, 6.5], "low": [0.5, 1.5, 0, 3.5, 4, 5.5], "close": [1.2, 2.2, 0.5, 4.2, 5, 6.2]}, index=idx)
    if with_volume:
        df["volume"] = [10, 20, 30, 40, 50, 60]
    db = tmp_path / "c.db"
    assert candle_store.put("7", "ONE_MINUTE", df, db=db) == len(_old_put("7", "ONE_MINUTE", df))
    import sqlite3
    got = sqlite3.connect(db).execute("SELECT token, interval, ts, open, high, low, close, volume FROM candles ORDER BY ts").fetchall()
    want = sorted(_old_put("7", "ONE_MINUTE", df), key=lambda r: r[2])
    assert [tuple(None if (isinstance(x, float) and math.isnan(x)) else x for x in r) for r in got] == \
           [tuple(None if (isinstance(x, float) and math.isnan(x)) else x for x in r) for r in want]
    old = [(t.to_pydatetime(), float(r.open), float(r.high), float(r.low), float(r.close)) for t, r in candle_store.get("7", "ONE_MINUTE", idx[1], db=db).iterrows()]
    assert candle_store.rows("7", "ONE_MINUTE", idx[1], db=db) == old


def test_the_channel_page_sends_an_unchanged_history_and_trade_list_as_null(tmp_path):
    import sys, pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import test_channel_break as T
    r, feed = T._runner(tmp_path)
    r.hist15 = [{"t": dt.datetime(2026, 12, 19, 9, 15) + dt.timedelta(minutes=15 * i), "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5} for i in range(20)]
    st = r.book.state()
    st.update(T._state(T.SETUP))
    u = cb.user_state(st, "a")
    u["trades"] = [{"id": "t1", "entered": "2026-12-19 10:00:00", "exited": "2026-12-19 11:00:00", "kind": "1R", "side": "CALL", "symbol": "S",
                    "token": "C1", "entry": 100.0, "exit": 110.0, "fut_entry": 1.0, "fut_exit": 2.0, "lots": 1, "qty": 65, "why": "TARGET", "pnl": 650.0}]
    full = json.loads(cb.page_json(st, u, r, T.T(10, 0), options=False))
    assert len(full["candles15_hist"]) == 20 and len(full["trades"]) == 1 and full["count"] == 1
    k = full["keys"]
    same = json.loads(cb.page_json(st, u, r, T.T(10, 0), have_hist=k["hist"], have_trades=k["trades"], options=False))
    assert same["candles15_hist"] is None and same["trades"] is None and same["booked"] == full["booked"]
    u["trades"].insert(0, {**u["trades"][0], "id": "t2", "pnl": -65.0})
    moved = json.loads(cb.page_json(st, u, r, T.T(10, 0), have_hist=k["hist"], have_trades=k["trades"], options=False))
    assert moved["candles15_hist"] is None and len(moved["trades"]) == 2 and moved["count"] == 2 and moved["keys"]["trades"] != k["trades"]
