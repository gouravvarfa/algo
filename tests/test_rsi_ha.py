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
    assert r.plan_of("CE", m) == {"side": "CE", "entry": 108, "stop": 96, "risk_pts": 12, "target": 126.0, "high_t": "2026-12-24 10:12",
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
    """Owner's example: RSI near 70, HIGH 25,400, LOW 25,360, BUY PUT below 25,360, SL 25,400, 50% at 25,300."""
    seq = [(25380, 25400, 69.0), (25400, 25392, 68.5), (25392, 25370, 65), (25370, 25360, 62), (25360, 25366, 60)]
    m = {"phase": None}
    evs = []
    for k, (o, c, rs) in enumerate(seq):
        ha = {"t": T("10:00") + dt.timedelta(minutes=3 * k), "open": o, "close": c}
        evs += r.swing_bar(m, r.mirror("PE", ha, {"high": max(o, c), "low": min(o, c)}, rs))
    assert evs == ["armed", "low_ok", "high_ok"]
    pl = r.plan_of("PE", m)
    assert pl["entry"] == 25360 and pl["stop"] == 25400 and pl["risk_pts"] == 40 and pl["target"] == 25300
    assert r.tick_cross(m, -25359.5) == "entry"          # NIFTY 25,359.50: below the LOW


def test_book_lots():
    assert r.book_lots(68) == 34 and r.book_lots(1) == 1 and r.book_lots(2) == 1 and r.book_lots(3) == 2


# ---------------------------------------------------------------------------------------------------------- the runner, with a fake feed
class Tick:
    def __init__(self, ltp):
        self.ltp = ltp
        self.exch_ts = dt.datetime.combine(D, dt.time(10))


class Builder:
    def __init__(self):
        self.mins = {}

    def minutes(self, token):
        return self.mins.get(str(token), [])


class Feed:
    def __init__(self):
        self.latest = {}
        self.builder = Builder()


class FakeOrr:
    engine = None

    def __init__(self, nifty_bars=()):
        self.feed = Feed()
        self.pinned = []
        self.nbars = list(nifty_bars)

    def _fx_for(self, today):
        return {"idx": {1: 1} if self.nbars else {}}

    def _fx_fetch(self, *a):
        pass

    def _live_from(self, fx, today):
        return None

    def _fresh_bars(self, fx, today, now):
        return list(self.nbars)

    def ltp(self, token="99926000"):
        t = self.feed.latest.get(str(token))
        return float(t.ltp) if t else None

    def pin(self, t):
        self.pinned.append(t)

    def pin_many(self, ts):
        self.pinned += list(ts)


OPTS = {"day": D.isoformat(), "expiry": "2026-12-30", "lot": 65,
        "CE": {25300: {"token": "c1", "symbol": "NIFTY30DEC2625300CE"}, 25400: {"token": "c2", "symbol": "NIFTY30DEC2625400CE"}},
        "PE": {25300: {"token": "p1", "symbol": "NIFTY30DEC2625300PE"}}}


def _rows(start: dt.datetime, n: int, p: float, step: float) -> dict:
    out = {}
    for k in range(n):
        out[start + dt.timedelta(minutes=3 * k)] = (p, p + 1, p - abs(step) - 1, p + step)
        p += step
    return out


def runner_with(hist: dict, nifty_bars=()) -> tuple:
    orr = FakeOrr(nifty_bars)
    run = r.Runner(orr)
    run.opts = OPTS
    for tok, rows in hist.items():
        run.hist[tok] = {"rows": rows, "ok": True, "try": 0.0, "task": None}
    orr.feed.latest["99926000"] = Tick(25310)
    st = {"users": {}, "signal": {}}
    r.user_state(st, "u")
    return orr, run, st


def _nifty(rows: dict) -> list:
    return [bar(t, *v) for t, v in sorted(rows.items())]


def test_nifty_rsi_arms_the_call_on_the_call_premium_after_a_restart():
    """NIFTY's RSI (owner: "rsi indices me hona chahiye") arms the CALL; its LOW / HIGH are on the call's own premium."""
    y = dt.datetime.combine(D - dt.timedelta(days=1), dt.time(12, 0))
    td = dt.datetime.combine(D, dt.time(9, 15))
    nifty = _nifty(_rows(y, 40, 25600.0, -6.0) | _rows(td, 8, 25360.0, -6.0))       # NIFTY falling: RSI deep under 32
    prem = _rows(y, 40, 200.0, 1.0) | _rows(td, 8, 120.0, -2.0)                       # the call's own premium (its RSI would be high)
    orr, run, st = runner_with({"c1": prem, "p1": _rows(y, 40, 50.0, 1.0) | _rows(td, 8, 60.0, 2.0)}, nifty)
    assert run.tick(st, T("09:40"))
    ce, pe = st["signal"]["CE"], st["signal"]["PE"]
    assert ce["w"]["token"] == "c1" and ce["looked"] and ce["phase"] == "low"            # NIFTY oversold: the call's LOW is watched
    assert ce["low"] < 120.0                                                             # a body of the call's premium, not NIFTY
    assert pe["phase"] is None                                                           # NIFTY not overbought: no PUT watch
    assert st["users"]["u"]["position"] is None
    assert any("none of them is traded" in x["msg"] for x in st["signal"]["log"])


def _armed(run, st, side="CE", tok="c1", low=100.0, high=112.0):
    run.tick(st, T("10:00"))
    m = st["signal"][side]
    m.update(phase="wait", low=low, high=high, looked=True, last_bar="2026-12-24 23:59")
    return m


def test_premium_trade_books_part_then_runs_to_1515():
    orr, run, st = runner_with({"c1": {}, "p1": {}})
    _armed(run, st)
    orr.feed.latest["c1"] = Tick(112.5)
    run.tick(st, T("10:01"))
    p = st["users"]["u"]["position"]
    assert p["basis"] == "premium" and p["symbol"] == "NIFTY30DEC2625300CE" and p["entry"] == 112.5 and p["stop"] == 100
    assert p["target"] == pytest.approx(130.0) and p["lots"] == 128 and p["book_lots"] == 64     # 1 L / (12 premium pts x 65) = 128; 50% = 64
    orr.feed.latest["c1"] = Tick(130.5)                          # 1:1.5 reached -> 50% (64 lots) out
    run.tick(st, T("10:20"))
    assert len(p["legs"]) == 1 and p["legs"][0]["lots"] == 64
    orr.feed.latest["c1"] = Tick(104.0)                          # back down, above the stop 100: the rest run on
    run.tick(st, T("11:00"))
    assert st["users"]["u"]["position"] is not None
    orr.feed.latest["c1"] = Tick(130.0)
    run.tick(st, T("15:15"))
    tr = st["users"]["u"]["trades"][0]
    assert tr["why"] == "15:15" and tr["booked"] and tr["pnl"] == pytest.approx(18.0 * 64 * 65 + 17.5 * 64 * 65)


def test_put_setup_on_the_put_premium_and_its_stop():
    orr, run, st = runner_with({"c1": {}, "p1": {}})
    _armed(run, st, "PE", "p1", 40.0, 48.0)
    orr.feed.latest["p1"] = Tick(48.2)
    run.tick(st, T("11:00"))
    p = st["users"]["u"]["position"]
    assert p["side"] == "PE" and p["symbol"] == "NIFTY30DEC2625300PE" and p["stop"] == 40
    orr.feed.latest["p1"] = Tick(39.9)
    run.tick(st, T("11:05"))
    tr = st["users"]["u"]["trades"][0]
    assert tr["why"] == "STOP" and tr["pnl"] == pytest.approx((39.9 - 48.2) * p["qty"])


def test_cancel_below_low_no_entry_after_15_one_trade_at_a_time():
    orr, run, st = runner_with({"c1": {}, "p1": {}})
    m = _armed(run, st)
    orr.feed.latest["c1"] = Tick(99.0)
    run.tick(st, T("10:05"))
    assert m["phase"] == "low" and st["users"]["u"]["position"] is None
    m.update(phase="wait", low=100.0, high=112.0)
    orr.feed.latest["c1"] = Tick(113.0)
    run.tick(st, T("15:01"))
    assert st["users"]["u"]["position"] is None and m["phase"] is None
    u = st["users"]["u"]
    u["position"] = {"side": "PE", "basis": "premium", "token": "p1", "stop": 1.0, "target": 999.0, "legs": [], "entered": "2026-12-24 10:00:00",
                     "lots": 1, "lot_size": 65, "book_lots": 1, "entry": 10.0, "symbol": "P", "exit_due": None}
    orr.feed.latest["p1"] = Tick(12.0)
    m.update(phase="wait", low=100.0, high=112.0)
    run.tick(st, T("11:00"))
    assert u["position"]["side"] == "PE" and m["phase"] is None


def test_watch_moves_to_new_atm_only_before_its_setup_starts():
    orr, run, st = runner_with({"c1": {}, "c2": {}, "p1": {}})
    run.tick(st, T("10:00"))
    ce = st["signal"]["CE"]
    assert ce["w"]["token"] == "c1"
    ce["phase"] = "low"
    ce["low"] = 90.0
    orr.feed.latest["99926000"] = Tick(25395)
    run.tick(st, T("10:03"))
    assert ce["w"]["token"] == "c1"                               # its setup started: kept
    ce["phase"] = None
    run.tick(st, T("10:04"))
    assert st["signal"]["CE"]["w"]["token"] == "c2"


def test_option_chart_has_no_wicks_and_the_lines():
    y = dt.datetime.combine(D - dt.timedelta(days=1), dt.time(12, 0))
    orr, run, st = runner_with({"c1": _rows(y, 40, 200.0, -2.0), "p1": {}})
    _armed(run, st)
    out = r.option_chart(st, st["users"]["u"], run, "CE", T("15:30"))
    assert out["option"]["token"] == "c1" and out["candles"] and "rsi" not in out           # the RSI is NIFTY's (its own chart)
    assert all(c["high"] == max(c["open"], c["close"]) and c["low"] == min(c["open"], c["close"]) for c in out["candles"])
    assert [l["price"] for l in out["lines"]] == [112.0, 100.0, pytest.approx(130.0)]


def test_held_option_chart_drawn_even_when_it_is_no_longer_the_watched_atm():
    """A held option that has drifted away from the ATM (so its candles are no longer in calc) still draws its own premium history
    (premium_bars reads them read-only), not just the single forming candle — the blank-chart case the owner hit (deep-ITM held PUT)."""
    y = dt.datetime.combine(D - dt.timedelta(days=1), dt.time(12, 0))
    orr, run, st = runner_with({"c1": {}, "p1": _rows(y, 40, 60.0, 1.0)})      # p1 has 40 premium candles; the PE side is never armed
    st["users"]["u"]["position"] = {"side": "PE", "basis": "premium", "token": "p1", "symbol": "NIFTY30DEC2625300PE",
                                    "strike": 25300, "expiry": "2026-12-30", "entry": 60.0, "stop": 50.0, "target": 80.0,
                                    "lots": 100, "lot_size": 65, "book_lots": 50, "legs": [], "entered": "2026-12-24 10:00:00", "exit_due": None}
    assert run.calc.get("PE") is None                                          # nothing in calc for PE: the old code gave 0 candles
    out = r.option_chart(st, st["users"]["u"], run, "PE", T("15:30"))
    assert out["option"]["token"] == "p1" and out["option"]["held"] is True
    assert len(out["candles"]) > 1                                             # the full premium history, not just one forming bar


def test_nifty_chart_has_its_rsi():
    y = dt.datetime.combine(D - dt.timedelta(days=1), dt.time(12, 0))
    orr, run, st = runner_with({}, _nifty(_rows(y, 40, 25600.0, -6.0)))
    out = r.chart(st, st["users"]["u"], run, D)
    assert out["candles"] and out["rsi"] and all(c["high"] == max(c["open"], c["close"]) for c in out["candles"])
