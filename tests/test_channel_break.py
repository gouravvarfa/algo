"""Channel Break (owner, 22 Dec 2026): 15-minute setups on the NIFTY future, 3-minute channel break picks CALL / PUT. Paper only."""
import asyncio
import datetime as dt
from types import SimpleNamespace

from app import channel_break as cb

D = dt.date(2026, 12, 22)


def T(h, m, day=D):
    return dt.datetime.combine(day, dt.time(h, m))


def bar(t, o, h, l, c):
    return {"t": t, "open": o, "high": h, "low": l, "close": c}


def test_bars_are_built_from_minutes_and_only_completed_ones_count():
    mins = [(T(9, 15) + dt.timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(7)]
    b3 = cb.bars(mins, D, T(9, 22), 3)
    assert [b["t"] for b in b3] == [T(9, 15), T(9, 18)]                    # the 09:21 candle is still forming
    assert b3[0] == {"t": T(9, 15), "open": 100, "high": 103, "low": 99, "close": 102.5}
    assert len(cb.bars(mins, D, T(9, 22), 3, partial=True)) == 3


def test_one_red_and_one_green_and_a_rejection_at_resistance_are_setups():
    rows = [bar(T(9, 15), 100, 125, 99, 124), bar(T(9, 30), 124, 145, 123, 144), bar(T(9, 45), 144, 170, 143, 169),
            bar(T(10, 0), 169, 172, 150, 152)]                               # 3 greens, 73 points, then a red
    s = cb.setups(rows, [], 20.0, D)
    assert [(x["kind"], x["t"], x["run_t"], x["mirror"]) for x in s] == [("1R", T(10, 0), T(9, 15), False)]
    rows = [bar(T(9, 15), 200, 201, 180, 181), bar(T(9, 30), 181, 182, 160, 161), bar(T(9, 45), 161, 162, 135, 136),
            bar(T(10, 0), 136, 150, 134, 148)]                               # the mirror: 3 reds, 66 points, then a green
    assert [(x["kind"], x["mirror"]) for x in cb.setups(rows, [], 20.0, D)] == [("1G", True)]
    rows = [bar(T(9, 15), 100, 110, 95, 108), bar(T(9, 30), 108, 112, 104, 106), bar(T(9, 45), 106, 140, 105, 138),
            bar(T(10, 0), 138, 149, 120, 125)]                               # up 54 into the 150 line, rejected under it
    s = cb.setups(rows, [{"price": 150.0, "touches": 3}], 20.0, D)
    assert [(x["kind"], x["run_t"], x["mirror"]) for x in s] == [("R150", T(9, 15), True)]
    assert cb.setups(rows, [{"price": 150.0, "touches": 3}], 20.0, dt.date(2026, 12, 23)) == []   # only today's candles


def _pullback(then):
    """A rally to 200 by 10:15, a falling 3-minute channel (highs 200, 196, 192 ...), then `then` (the close of the breaking candle)."""
    m3 = [bar(T(9, 15) + dt.timedelta(minutes=3 * i), 150 + 10 * i, 151 + 10 * i, 149 + 10 * i, 150 + 10 * i) for i in range(5)]
    t0 = T(9, 15) + dt.timedelta(minutes=15)
    hi = [200, 197, 193, 196, 189, 186, 189, 182, 179, 182]                 # lower highs with two swing highs on the line top - 4 x
    for j, h in enumerate(hi):
        m3.append(bar(t0 + dt.timedelta(minutes=3 * j), h - 3, h, h - 10, h - 4))
    t = t0 + dt.timedelta(minutes=3 * len(hi))
    m3.append(bar(t, then - 2, max(then, 180), min(then, 160), then))
    return m3, t


def test_a_close_above_the_channel_is_a_call_and_below_it_a_put():
    setup = {"t": T(9, 30), "run_t": T(9, 15), "mirror": False, "kind": "1R"}
    m3, t = _pullback(190.0)
    br = cb.first_break(m3, setup, 20.0)
    assert br is not None and br["side"] == "CALL" and br["t"] == t and br["entry"] == 190.0
    assert br["stop"] == round(br["lower"] - 1, 2) and abs(br["target"] - (190.0 + 2 * (190.0 - br["stop"]))) < 0.02
    m3, t = _pullback(150.0)
    br = cb.first_break(m3, setup, 20.0)
    assert br["side"] == "PUT" and br["stop"] == round(br["upper"] + 1, 2) and br["target"] < 150.0
    m3, _ = _pullback(180.0)                                                # still inside: no break yet
    assert cb.first_break(m3[:-1], setup, 20.0) is None


def test_the_mirror_setup_reads_the_rising_channel_upside_down():
    m3, t = _pullback(150.0)
    flipped = cb._flip(m3)                                                  # the same picture upside down: a rising channel broken upward
    br = cb.first_break(flipped, {"t": T(9, 30), "run_t": T(9, 15), "mirror": True, "kind": "1G"}, 20.0)
    assert br["side"] == "CALL" and br["entry"] == -150.0


def test_sizing_and_exits():
    z = cb.sizing(10_000_000, 1.0, 40.0, 65, 120.0)
    assert z["lots"] == 76 and z["qty"] == 76 * 65 and z["risk_rs"] == 76 * 0.5 * 40 * 65
    assert cb.sizing(100_000, 1.0, 40.0, 65, 120.0)["lots"] == 0
    p = {"side": "PUT", "stop": 210.0, "target": 170.0, "entered": "2026-12-22 10:00:00"}
    assert cb.exit_reason(p, 211.0, T(10, 30)) == "STOP" and cb.exit_reason(p, 169.0, T(10, 30)) == "TARGET 1:2"
    assert cb.exit_reason(p, 190.0, T(15, 15)) == "15:15" and cb.exit_reason(p, 190.0, T(11, 0)) is None


def test_levels_find_lines_where_price_turned_again_and_again():
    rows, t = [], T(9, 15, dt.date(2026, 12, 1))
    import math
    for i in range(300):                                                    # swings between ~100 and ~200
        c = 150 + 50 * math.sin(i / 6)
        rows.append(bar(t + dt.timedelta(minutes=15 * i), c - 1, c + 3, c - 3, c + 1))
    lv = cb.levels(rows)
    assert lv and min(abs(x["price"] - 200) for x in lv) < 10 and min(abs(x["price"] - 100) for x in lv) < 10


def test_future_contract_is_the_nearest_not_expired(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"contracts": {"NIFTY29DEC26FUT": {"token": "58875", "expiry": "2026-12-29", "lot_size": 65},'
                 ' "NIFTY25JAN27FUT": {"token": "54749", "expiry": "2027-01-25", "lot_size": 65}}}')
    assert cb.future_contract(D, p)["token"] == "58875"
    assert cb.future_contract(dt.date(2026, 12, 30), p)["token"] == "54749"


class _Feed:
    def __init__(self, ticks, minutes):
        self.latest = {k: SimpleNamespace(ltp=v) for k, v in ticks.items()}
        self.builder = SimpleNamespace(minutes=lambda tok: minutes.get(tok, []))

    def subscribe_many(self, *_):
        pass


def test_the_runner_takes_a_break_only_on_the_newest_candle_and_one_trade_at_a_time(monkeypatch):
    m3, t = _pullback(190.0)
    mins = []
    for b in m3:                                                            # each 3-minute candle as three 1-minute bars
        for k in range(3):
            mins.append((b["t"] + dt.timedelta(minutes=k), b["open"], b["high"], b["low"], b["close"]))
    r = cb.Runner(SimpleNamespace(feed=_Feed({"58875": 190.0, "OPT": 100.0}, {"58875": mins})))
    r.fut = {"symbol": "NIFTY29DEC26FUT", "token": "58875", "expiry": "2026-12-29"}
    r.atr15, r.lines, r.hist15 = 20.0, [], []
    monkeypatch.setattr(r, "pin", lambda tok: None)

    async def opt(today, side, price):
        return {"symbol": f"NIFTY ATM {side}", "token": "OPT", "strike": 25500, "expiry": "2026-12-30", "ltp": 100.0, "lot": 65}
    monkeypatch.setattr(r, "option", opt)
    st = {"users": {"a": {"enabled": True}, "b": {"enabled": False}}, "signal": {}}
    now = t + dt.timedelta(minutes=3, seconds=5)
    st["signal"] = {"day": D.isoformat(), "last15": None, "log": [],
                    "setups": [{"t": "2026-12-22 09:30", "run_t": "2026-12-22 09:15", "kind": "1R", "high": 200, "low": 150, "mirror": False, "state": "watching"}]}
    asyncio.run(r.step(st, now))
    a, b = st["users"]["a"], st["users"]["b"]
    assert a["position"]["side"] == "CALL" and a["position"]["symbol"] == "NIFTY ATM CALL" and b["position"] is None   # only the switched-on one
    assert st["signal"]["setups"][0]["state"] == "CALL entry"
    r.feed.latest["58875"] = SimpleNamespace(ltp=a["position"]["stop"] - 0.5)  # the future falls through the stop
    r.feed.latest["OPT"] = SimpleNamespace(ltp=80.0)
    asyncio.run(r.step(st, now + dt.timedelta(seconds=5)))
    assert a["position"] is None and a["trades"][0]["why"] == "STOP" and a["trades"][0]["pnl"] == round(-20.0 * a["trades"][0]["qty"], 2)


def test_a_break_seen_late_after_a_restart_is_not_taken(monkeypatch):
    m3, t = _pullback(190.0)
    m3.append(bar(t + dt.timedelta(minutes=3), 190, 192, 188, 191))       # one more candle after the break
    mins = [(b["t"] + dt.timedelta(minutes=k), b["open"], b["high"], b["low"], b["close"]) for b in m3 for k in range(3)]
    r = cb.Runner(SimpleNamespace(feed=_Feed({"58875": 191.0}, {"58875": mins})))
    r.fut = {"symbol": "F", "token": "58875", "expiry": "2026-12-29"}
    r.atr15, r.lines, r.hist15 = 20.0, [], []
    st = {"users": {"a": {"enabled": True}}, "signal": {"day": D.isoformat(), "last15": None, "log": [],
          "setups": [{"t": "2026-12-22 09:30", "run_t": "2026-12-22 09:15", "kind": "1R", "high": 200, "low": 150, "mirror": False, "state": "watching"}]}}
    asyncio.run(r.step(st, t + dt.timedelta(minutes=6, seconds=5)))
    assert st["users"]["a"]["position"] is None and st["signal"]["setups"][0]["state"].startswith("missed")
