import datetime as dt

import pytest

from app import rsi_ha as r

D = dt.date(2026, 12, 24)


def T(hm: str) -> dt.datetime:
    return dt.datetime.combine(D, dt.time(int(hm[:2]), int(hm[3:])))


def bar(t, o, h, l, c):
    return {"t": t, "open": o, "high": h, "low": l, "close": c}


def test_heikin_ashi():
    ha = r.heikin([bar(T("09:15"), 100, 110, 90, 104), bar(T("09:18"), 104, 108, 100, 106)])
    assert ha[0]["close"] == pytest.approx(101.0) and ha[0]["open"] == pytest.approx(102.0)
    assert ha[1]["open"] == pytest.approx(101.5) and ha[1]["close"] == pytest.approx(104.5)
    assert ha[1]["high"] == 108 and ha[1]["low"] == 100


def test_rsi_wilder():
    up = r.rsi_series([float(x) for x in range(40)], 28)
    assert up[27] is None and up[28] == 100.0
    mixed = r.rsi_series([100 + (i % 2) * 2 - (i // 10) for i in range(60)], 28)
    assert all(v is None for v in mixed[:28]) and 0 < mixed[-1] < 100


def X(t, o, c, rsi, hi=None, lo=None):
    """A mirrored candle by hand: body o -> c."""
    return {"t": t, "top": max(o, c), "bot": min(o, c), "green": c > o, "red": c < o, "hi": hi if hi is not None else max(o, c),
            "lo": lo if lo is not None else min(o, c), "rsi": rsi}


def test_call_swing_machine():
    m = {"phase": None}
    assert r.swing_bar(m, X(T("10:00"), 110, 105, 40)) == []                     # RSI not near 30
    assert r.swing_bar(m, X(T("10:03"), 105, 100, 31.5)) == ["armed"]             # 31.5 <= 32: near 30 counts
    assert m["low"] == 100
    r.swing_bar(m, X(T("10:06"), 100, 96, 30))                                    # lower body: the low moves
    assert m["low"] == 96 and m["phase"] == "low"
    assert r.swing_bar(m, X(T("10:09"), 97, 101, 33)) == ["low_ok"]               # green above the low confirms it
    r.swing_bar(m, X(T("10:12"), 101, 108, 36))
    assert m["high"] == 108
    assert r.swing_bar(m, X(T("10:15"), 107, 104, 35)) == ["high_ok"]             # the first red under the high confirms it
    assert r.plan_of("CE", m) == {"side": "CE", "entry": 108, "stop": 96, "risk_pts": 12, "target": 121.8, "high_t": "2026-12-24 10:12",
                                  "low_t": "2026-12-24 10:06"}
    assert r.tick_cross(m, 107.9) is None
    assert r.tick_cross(m, 108.05) == "entry"


def test_call_cancel_and_new_low():
    m = {"phase": None}
    r.swing_bar(m, X(T("10:00"), 105, 100, 30))
    r.swing_bar(m, X(T("10:03"), 101, 104, 33))
    assert r.swing_bar(m, X(T("10:06"), 100, 98, 32)) == ["new_low"]              # a lower body before the high is confirmed
    assert m["phase"] == "low" and m["low"] == 98
    r.swing_bar(m, X(T("10:09"), 99, 103, 34))
    r.swing_bar(m, X(T("10:12"), 103, 101, 34))
    assert m["phase"] == "wait"
    assert r.tick_cross(m, 97.5) == "cancel" and m["phase"] == "low" and m["low"] == 98
    # at a close, a candle whose range went below the low cancels too
    m2 = {"phase": "wait", "low": 98, "high": 103}
    assert r.swing_bar(m2, X(T("10:15"), 100, 99, 35, lo=97)) == ["cancel"]
    m3 = {"phase": "wait", "low": 98, "high": 103}
    assert r.swing_bar(m3, X(T("10:15"), 101, 102, 35, hi=104)) == ["missed"] and m3["phase"] is None


def test_other_extreme_ends_watch():
    m = {"phase": None}
    r.swing_bar(m, X(T("10:00"), 105, 100, 30))
    assert r.swing_bar(m, X(T("10:03"), 101, 104, 69)) == ["reset"] and m["phase"] is None


def test_put_is_the_mirror():
    """Owner's example: RSI near 70, HIGH 25,400, LOW 25,360, BUY PUT below 25,360, SL 25,400, 70% at 25,314."""
    seq = [(25380, 25400, 69.0), (25400, 25392, 68.5), (25392, 25370, 65), (25370, 25360, 62), (25360, 25366, 60)]
    m = {"phase": None}
    evs = []
    for k, (o, c, rs) in enumerate(seq):
        ha = {"t": T("10:00") + dt.timedelta(minutes=3 * k), "open": o, "close": c}
        evs += r.swing_bar(m, r.mirror("PE", ha, {"high": max(o, c), "low": min(o, c)}, rs))
    assert evs == ["armed", "low_ok", "high_ok"]
    pl = r.plan_of("PE", m)
    assert pl["entry"] == 25360 and pl["stop"] == 25400 and pl["risk_pts"] == 40 and pl["target"] == 25314
    assert r.tick_cross(m, -25359.5) == "entry"          # NIFTY 25,359.50: below the LOW


def test_book_lots():
    assert r.book_lots(68) == 48 and r.book_lots(1) == 1 and r.book_lots(2) == 1 and r.book_lots(3) == 2


# ---------------------------------------------------------------------------------------------------------- the runner, with a fake feed
class Tick:
    def __init__(self, ltp):
        self.ltp = ltp
        self.exch_ts = dt.datetime.combine(D, dt.time(10))


class Builder:
    def minutes(self, token):
        return []


class Feed:
    def __init__(self):
        self.latest = {}
        self.builder = Builder()


class FakeOrr:
    def __init__(self, bars):
        self.feed = Feed()
        self.bars = bars
        self.pinned = []

    def ltp(self, token="99926000"):
        t = self.feed.latest.get(str(token))
        return float(t.ltp) if t else None

    def _fx_for(self, today):
        return {"idx": {1: 1}}

    def _fx_fetch(self, *a):
        pass

    def _live_from(self, fx, today):
        return None

    def _fresh_bars(self, fx, today, now):
        return list(self.bars)

    def pin(self, t):
        self.pinned.append(t)

    def pin_many(self, ts):
        self.pinned += list(ts)


def _hist():
    """40 falling candles of the day before (RSI warm-up), then today's."""
    out, p = [], 25600.0
    y = dt.datetime.combine(D - dt.timedelta(days=1), dt.time(12, 0))
    for k in range(40):
        out.append(bar(y + dt.timedelta(minutes=3 * k), p, p + 2, p - 8, p - 6))
        p -= 6
    return out


def test_runner_call_trade_books_70_then_runs(monkeypatch):
    bars = _hist()
    orr = FakeOrr(bars)
    run = r.Runner(orr)
    run.opts = {"day": D.isoformat(), "expiry": "2026-12-30", "lot": 65, "CE": {25350: {"token": "c1", "symbol": "NIFTY30DEC25350CE"}}, "PE": {}}
    st = {"users": {"u": {}}, "signal": {}}
    r.user_state(st, "u")
    orr.feed.latest["99926000"] = Tick(25340)
    run.tick(st, T("10:00"))                      # the first look: no candle of today yet -> nothing traded
    # today: set the machine by hand at "wait" (the swing tests cover how it gets there)
    st["signal"]["CE"] = {"phase": "wait", "low": 25300.0, "high": 25345.0, "low_t": "x", "high_t": "y"}
    orr.feed.latest["c1"] = Tick(120.0)
    orr.feed.latest["99926000"] = Tick(25345.5)
    run.looked_day = D.isoformat()
    assert run.tick(st, T("10:01"))
    p = st["users"]["u"]["position"]
    assert p["side"] == "CE" and p["entry"] == 120.0 and p["stop"] == 25300 and p["target"] == pytest.approx(25396.75)
    assert p["lots"] == 68 and p["book_lots"] == 48              # 1 L / (0.5 x 45 x 65) = 68.4 -> 68
    orr.feed.latest["99926000"] = Tick(25397)
    orr.feed.latest["c1"] = Tick(146.0)
    run.tick(st, T("10:30"))
    p = st["users"]["u"]["position"]
    assert len(p["legs"]) == 1 and p["legs"][0]["lots"] == 48 and p["legs"][0]["pnl"] == pytest.approx(26 * 48 * 65)
    orr.feed.latest["99926000"] = Tick(25350)                    # back down: the 30% keeps the original stop 25,300, no exit
    run.tick(st, T("11:00"))
    assert st["users"]["u"]["position"] is not None
    orr.feed.latest["c1"] = Tick(130.0)
    run.tick(st, T("15:15"))
    tr = st["users"]["u"]["trades"][0]
    assert st["users"]["u"]["position"] is None and tr["why"] == "15:15" and tr["booked"]
    assert tr["pnl"] == pytest.approx(26 * 48 * 65 + 10 * 20 * 65)
    v = r.view(st, st["users"]["u"], run, D)
    assert v["count"] == 1 and v["net"] < v["gross"]


def test_runner_put_stop_hits_all():
    orr = FakeOrr(_hist())
    run = r.Runner(orr)
    run.opts = {"day": D.isoformat(), "expiry": "2026-12-30", "lot": 65, "CE": {}, "PE": {25350: {"token": "p1", "symbol": "NIFTY30DEC25350PE"}}}
    st = {"users": {}, "signal": r._fresh_signal(D.isoformat())}
    r.user_state(st, "u")
    run.looked_day = D.isoformat()
    st["signal"]["PE"] = {"phase": "wait", "low": -25400.0, "high": -25360.0}
    orr.feed.latest["p1"] = Tick(100.0)
    orr.feed.latest["99926000"] = Tick(25359)
    run.tick(st, T("11:00"))
    p = st["users"]["u"]["position"]
    assert p["side"] == "PE" and p["stop"] == 25400 and p["target"] == 25314 and p["lots"] == 76
    orr.feed.latest["99926000"] = Tick(25400.5)
    orr.feed.latest["p1"] = Tick(82.0)
    run.tick(st, T("11:10"))
    tr = st["users"]["u"]["trades"][0]
    assert tr["why"] == "STOP" and not tr["booked"] and tr["pnl"] == pytest.approx(-18 * 76 * 65)


def test_no_entry_after_15_and_one_trade_at_a_time():
    orr = FakeOrr(_hist())
    run = r.Runner(orr)
    run.opts = {"day": D.isoformat(), "expiry": "2026-12-30", "lot": 65, "CE": {25350: {"token": "c1", "symbol": "C"}}, "PE": {}}
    st = {"users": {}, "signal": r._fresh_signal(D.isoformat())}
    u = r.user_state(st, "u")
    run.looked_day = D.isoformat()
    st["signal"]["CE"] = {"phase": "wait", "low": 25300.0, "high": 25345.0}
    orr.feed.latest["c1"] = Tick(100.0)
    orr.feed.latest["99926000"] = Tick(25346)
    run.tick(st, T("15:01"))
    assert u["position"] is None and st["signal"]["CE"]["phase"] is None
    u["position"] = {"side": "PE", "token": "x", "stop": 26000, "target": 25000, "legs": [], "entered": "2026-12-24 10:00:00", "lots": 1,
                     "lot_size": 65, "book_lots": 1, "entry": 10, "symbol": "P", "exit_due": None}
    st["signal"]["CE"] = {"phase": "wait", "low": 25300.0, "high": 25345.0}
    run.tick(st, T("11:00"))
    assert u["position"]["side"] == "PE" and st["signal"]["CE"]["phase"] is None


def test_restart_replay_does_not_trade():
    hist = _hist()
    today = []
    p = hist[-1]["close"]
    for k in range(10):                              # still falling today: RSI deep below 30 -> a CALL watch, no trade
        t = dt.datetime.combine(D, dt.time(9, 15)) + dt.timedelta(minutes=3 * k)
        today.append(bar(t, p, p + 1, p - 6, p - 5))
        p -= 5
    orr = FakeOrr(hist + today)
    run = r.Runner(orr)
    st = {"users": {}, "signal": {}}
    r.user_state(st, "u")
    orr.feed.latest["99926000"] = Tick(p)
    assert run.tick(st, T("09:46"))
    assert st["signal"]["CE"]["phase"] == "low" and st["users"]["u"]["position"] is None
    assert "none of them is traded" in st["signal"]["log"][0]["msg"]


def test_chart_has_no_wicks():
    orr = FakeOrr(_hist())
    run = r.Runner(orr)
    run.candles_now(T("10:00"))
    st = {"users": {}, "signal": {}}
    out = r.chart(st, r.user_state(st, "u"), run, D)
    assert out["candles"] and all(c["high"] == max(c["open"], c["close"]) and c["low"] == min(c["open"], c["close"]) for c in out["candles"])
    assert out["rsi"]


def test_option_chart_legs_and_bodies():
    orr = FakeOrr(_hist())
    run = r.Runner(orr)
    run.opts = {"day": D.isoformat(), "expiry": "2026-12-30", "lot": 65, "CE": {25350: {"token": "c1", "symbol": "C"}, 25400: {"token": "c2", "symbol": "C2"}},
                "PE": {25350: {"token": "p1", "symbol": "P"}}}
    orr.feed.latest["99926000"] = Tick(25362)
    st = {"users": {}, "signal": {}}
    u = r.user_state(st, "u")
    assert r.leg_of(u, run, "CE", D)["token"] == "c1" and r.leg_of(u, run, "PE", D)["token"] == "p1"
    u["position"] = {"side": "CE", "symbol": "C2", "strike": 25400, "expiry": "x", "token": "c2", "entry": 100.0, "lots": 10, "legs": []}
    assert r.leg_of(u, run, "CE", D) == {"symbol": "C2", "strike": 25400, "expiry": "x", "token": "c2", "held": True}
    assert r.option_lines(u, "CE")[0]["price"] == 100.0 and r.option_lines(u, "PE") == []
    b = r.ha_bodies([{"time": 1, "open": 100, "high": 110, "low": 90, "close": 104}, {"time": 2, "open": 104, "high": 108, "low": 100, "close": 106}])
    assert b[1] == {"time": 2, "open": 101.5, "high": 104.5, "low": 101.5, "close": 104.5}
