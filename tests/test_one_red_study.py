"""One Red filter report: the replay and the 40/60 tags on synthetic candles."""
import datetime as dt

from app import one_red_study as S

DAY = dt.date(2026, 12, 21)
T = lambda h, m: dt.datetime(2026, 12, 21, h, m)


def b(t, o, h, l, c):
    return {"t": t, "open": o, "high": h, "low": l, "close": c}


def test_ema_and_rsi_shapes():
    e = S.ema([1.0] * 50, 40)
    assert e[38] is None and e[39] == 1.0
    r = S.rsi([float(i) for i in range(30)])
    assert r[13] is None and r[20] == 100.0


def test_replay_one_trade_on_the_premium_with_the_ladder():
    times = [T(9, 15) + dt.timedelta(minutes=3 * i) for i in range(8)]
    nifty = {t: {**b(t, 26100, 26105, 26095, 26100), "ema40": None, "ema60": None, "rsi": None} for t in times}
    prem = [b(times[0], 100, 104, 99, 103),          # green
            b(times[1], 104, 106, 100, 101),         # red: setup high 106 low 100
            b(times[2], 101, 107, 101, 106.5),       # breaks 106 -> entry 106.05, r 6.05
            b(times[3], 106, 116, 105, 115),         # 1:1.5 (115.125) -> stop 115.125
            b(times[4], 115, 115.5, 110, 111)]       # back through the stop -> out at 115.13 (open 115 < stop: the open)
    calls = {26100.0: {x["t"]: {**x, "ema40": 101.0, "ema60": 150.0, "rsi": 42.0} for x in prem}}
    tr = S.replay(DAY, nifty, calls)
    assert len(tr) == 1
    t = tr[0]
    assert (t["red"], t["in"], t["out"], t["entry"]) == ("09:18", "09:21", "09:27", 106.05) and t["why"] == "TRAIL 1:1.5"
    assert t["exit"] == 115.0 and t["r"] == round((115.0 - 106.05) / 6.05, 2)
    assert t["tags"]["prem_ema40"] and not t["tags"]["prem_ema60"] and t["tags"]["rsi40"] and not t["tags"]["rsi60"] and t["tags"]["any_40_60"]
    sm = {x["filter"]: x for x in S.summary(tr)}
    assert sm["all"]["trades"] == 1 and sm["prem_ema40"]["wins"] == 1 and sm["prem_ema60"]["trades"] == 0
