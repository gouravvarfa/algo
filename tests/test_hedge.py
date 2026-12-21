import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest

from app import hedge


def rows(spot, opt):
    """A toy chain: OTM premium falls 3.5x per 100 points away from the spot."""
    out = []
    for k in range(int(spot) - 1500, int(spot) + 1550, 50):
        d = (k - spot) if opt == "CE" else (spot - k)
        if d <= 0:
            continue
        out.append({"strike": float(k), "opt": opt, "ltp": round(120 * (0.72 ** (d / 50)), 2), "token": f"{opt}{k}"})
    return out


def test_choose_expiries_by_vix():
    tue = dt.date(2026, 12, 22)                                    # the roll day: the 22 Dec contract expires today
    ex = [tue, dt.date(2026, 12, 29), dt.date(2027, 1, 5)]
    assert hedge.choose_expiries(ex, tue, 14.9) == (dt.date(2027, 1, 5), dt.date(2026, 12, 29))   # below 15: sell the week after, hedge current
    assert hedge.choose_expiries(ex, tue, 15.0) == (dt.date(2026, 12, 29), dt.date(2026, 12, 29))  # 15 or more: both current
    assert hedge.choose_expiries([tue], tue, 16) is None


def test_pick_legs_sell_15_hedge_4_otm():
    spot = 26000.0
    for opt in ("CE", "PE"):
        sell, hed = hedge.pick_legs(rows(spot, opt), spot, opt)
        assert abs(sell["ltp"] - 15.5) < 4 and abs(hed["ltp"] - 4) < 2
        if opt == "CE":
            assert spot < sell["strike"] < hed["strike"]
        else:
            assert spot > sell["strike"] > hed["strike"]


def test_calendar_hedge_at_or_beyond_the_sold_strike():
    spot = 26000.0
    far = rows(spot, "CE")
    near = [{**r, "ltp": round(r["ltp"] * 0.45, 2), "token": "n" + r["token"]} for r in far]     # the current week is cheaper
    sell, hed = hedge.pick_legs(far, spot, "CE", near)
    assert hed["strike"] >= sell["strike"] and hed["token"].startswith("n") and abs(hed["ltp"] - 4) < 2


def test_pick_legs_refuses_a_broken_chain():
    assert hedge.pick_legs([{"strike": 26500.0, "ltp": 90.0, "token": "x"}], 26000, "CE") is None


def test_crossed_needs_a_close_beyond_the_line():
    assert hedge.crossed(26010, 25990, [26000]) == "support"
    assert hedge.crossed(25990, 26010, [26000]) == "resistance"
    assert hedge.crossed(26010, 26001, [26000]) is None          # touched, did not close beyond
    assert hedge.crossed(None, 25000, [26000]) is None
    assert hedge.plan("support") == ("PE", "CE") and hedge.plan("resistance") == ("CE", "PE")


def test_lots_67_a_crore_and_the_2_percent_month_target():
    sell, hed = {"strike": 26400.0, "ltp": 15.5}, {"strike": 26600.0, "ltp": 4.0}
    assert hedge.lots_for(10_000_000, 65, [(sell, hed)]) == 67              # the owner's slide: Rs 1 cr sells 67 lots (4,355 qty)
    assert hedge.lots_for(5_000_000, 65, [(sell, hed)]) == 33 and hedge.lots_for(100_000, 65, []) == 1
    u = {"cycles": [{"closed": "2026-12-09 09:30", "realized": 50_000.0}, {"closed": "2026-11-25 09:30", "realized": 99_999.0}]}
    m = hedge.month_view(u, 10_000_000, 30_000.0, dt.date(2026, 12, 21))
    assert m == {"month": "2026-12", "target": 200_000.0, "booked": 50_000.0, "pnl": 80_000.0, "points_month": 45.9}   # 2 L / 4,355 = 46 points


def test_bar_closes_from_minutes():
    day = dt.date(2026, 12, 16)
    m = [(dt.datetime.combine(day, dt.time(9, 15 + i)), 0, 0, 0, 100 + i) for i in range(15)]
    m += [(dt.datetime.combine(day, dt.time(9, 30)), 0, 0, 0, 500)]
    b = hedge.bar_closes(m, day)
    assert b[dt.datetime.combine(day, dt.time(9, 30))] == 114
    assert b[dt.datetime.combine(day, dt.time(9, 45))] == 500


def test_set_lines_cleans_and_logs():
    u = hedge.user_state({}, "u1")
    hedge.set_lines(u, [{"price": "26100.5", "tf": "W"}, {"price": 5}, {"x": 1}], dt.datetime(2026, 12, 16, 10))
    assert [(x["price"], x["tf"]) for x in u["lines"]] == [(26100.5, "W")]
    assert "26100" in u["log"][0]["msg"]


# ---------------------------------------------------------------------------------------------------- a full paper week with a fake market
class FakeRunner(hedge.Runner):
    def __init__(self):
        self.lock = asyncio.Lock()
        self.spot = 26000.0
        self.prices = {}
        self.engine = SimpleNamespace(feed=SimpleNamespace(latest={}))

    def ltp(self, token):
        return self.prices.get(str(token))

    def pin(self, tokens):
        pass

    def symbol_of(self, token):
        return token

    def expiries(self):
        return [dt.date(2026, 12, 22), dt.date(2026, 12, 29), dt.date(2027, 1, 5)]

    def market(self, spot):
        self.spot = spot
        self.prices = {r["token"]: r["ltp"] for o in ("CE", "PE") for r in rows(spot, o)}

    async def chain(self, expiry):
        return self.spot, 65, rows(self.spot, "CE") + rows(self.spot, "PE")


def test_week_entry_break_roll_and_settle():
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    u["lines"] = [{"id": "a", "price": 25800.0, "tf": "D"}, {"id": "b", "price": 26300.0, "tf": "W"}]
    t0 = dt.datetime(2026, 12, 22, 9, 30, 5)
    asyncio.run(r.enter(u, t0, 14.0, 26000))
    pos = u["position"]
    assert (pos["expiry"], pos["hedge_expiry"], pos["close_on"]) == ("2027-01-05", "2026-12-29", "2026-12-29")
    assert set(pos["sides"]) == {"CE", "PE"} and pos["lots"] >= 1
    old_ce = pos["sides"]["CE"]["sell"]["strike"]
    # support 25800 broken on a 15-min close: put out, call rolled lower
    r.market(25750)
    pos["last_close"] = 25900.0
    asyncio.run(r.on_break(u, "support", 25750, 25800, dt.datetime(2026, 12, 17, 11, 0)))
    assert set(pos["sides"]) == {"CE"} and pos["sides"]["CE"]["sell"]["strike"] < old_ce and pos["rolls"] == 1
    assert len(pos["closed_legs"]) == 2
    # resistance broken afterwards: call out, put opened again
    r.market(25850)
    asyncio.run(r.on_break(u, "resistance", 25850, 25800, dt.datetime(2026, 12, 18, 10, 0)))
    assert set(pos["sides"]) == {"PE"}
    # next expiry morning 09:30: everything squared off at live prices and the new week entered at once
    r.market(25900)
    day = dt.date(2026, 12, 29)
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 25900.0}
    assert asyncio.run(r._user_step(u, dt.datetime(2026, 12, 29, 9, 30, 5), list(bars), bars, True)) is True
    assert u["cycles"][0]["expiry"] == "2027-01-05" and u["cycles"][0]["breaks"] == 2
    assert u["position"] is None                                   # no VIX in the fake feed: the entry waits (logged)


def test_switched_off_still_manages_open_position():
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = False
    assert asyncio.run(r._user_step(u, dt.datetime(2026, 12, 22, 9, 31), [], {}, True)) is False   # no entry when off
    u["enabled"] = True
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 31), 16.0, 26000))
    assert u["position"]["expiry"] == u["position"]["hedge_expiry"] == "2026-12-29"
    u["enabled"] = False
    day = dt.date(2026, 12, 29)
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 26050.0}
    assert asyncio.run(r._user_step(u, dt.datetime(2026, 12, 29, 9, 30, 10), list(bars), bars, True)) is True
    assert u["position"] is None and len(u["cycles"]) == 1


def test_view_totals():
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 31), 16.0, 26000))
    v = hedge.view(u, r)
    assert v["position"]["open_pnl"] == pytest.approx(0, abs=1) and len(v["position"]["sides"]) == 2


def _week(r, breaks):
    """A week entered on 22 Dec with both sides; `breaks` line events during it; then the 29 Dec 09:30 roll with VIX 14."""
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 30, 5), 14.0, 26000))
    for ev, spot in breaks:
        r.market(spot)
        asyncio.run(r.on_break(u, ev, spot, 25800, dt.datetime(2026, 12, 24, 11, 0)))
    r.market(25900)
    r._vix = lambda: 14.0
    r.expiries = lambda: [dt.date(2026, 12, 22), dt.date(2026, 12, 29), dt.date(2027, 1, 5), dt.date(2027, 1, 12)]
    day = dt.date(2026, 12, 29)
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 25900.0}
    asyncio.run(r._user_step(u, dt.datetime(2026, 12, 29, 9, 30, 5), list(bars), bars, True))
    return u


def test_roll_after_a_support_break_enters_only_the_call_side():
    # owner, 18 Dec 2026 (option b): support broken in the week -> only the call is open -> on Tuesday only the call side, no both-side entry
    u = _week(FakeRunner(), [("support", 25750)])
    assert u["cycles"][0]["breaks"] == 1
    assert set(u["position"]["sides"]) == {"CE"} and u["position"]["expiry"] == "2027-01-12"
    assert "carry" not in u and any("ONLY the call side" in x["msg"] for x in u["log"])


def test_roll_after_a_quiet_week_enters_both_sides_again():
    u = _week(FakeRunner(), [])
    assert set(u["position"]["sides"]) == {"CE", "PE"}


def test_a_one_side_week_with_no_new_break_goes_back_to_both_sides():
    # owner, 19 Dec 2026: "agar one side entry hai or agle weekly tak wah hata nhi toh hmm non directional banayenge"
    r = FakeRunner()
    u = _week(r, [("support", 25750)])                                     # 29 Dec: only the call side is entered
    assert set(u["position"]["sides"]) == {"CE"}
    close_on = dt.date.fromisoformat(u["position"].get("close_on") or u["position"]["expiry"])
    r.expiries = lambda: [dt.date(2027, 1, 5), dt.date(2027, 1, 12), dt.date(2027, 1, 19), dt.date(2027, 1, 26)]
    bars = {dt.datetime.combine(close_on, dt.time(9, 30)): 25900.0}
    asyncio.run(r._user_step(u, dt.datetime.combine(close_on, dt.time(9, 30, 5)), list(bars), bars, True))   # no break that week
    assert u["cycles"][0]["breaks"] == 0 and set(u["position"]["sides"]) == {"CE", "PE"}


def test_a_line_break_waits_15_minutes_and_the_next_close_decides():
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    u["lines"] = [{"id": "a", "price": 25800.0, "tf": "D"}]
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 30, 5), 14.0, 26000))
    pos = u["position"]
    pos["last_bar"], pos["last_close"] = "2026-12-23 10:00", 25900.0
    day = dt.date(2026, 12, 23)
    at = lambda h, m: dt.datetime.combine(day, dt.time(h, m))
    step = lambda bars, now: asyncio.run(r._user_step(u, now, sorted(bars), bars, False))
    r.market(25750)
    bars = {at(10, 15): 25750.0}
    step(bars, at(10, 15))
    assert set(pos["sides"]) == {"CE", "PE"} and pos["wait_break"]["line"] == 25800.0     # broken: nothing done yet, waits 15 minutes
    bars[at(10, 30)] = 25820.0                                                           # back above the line: a failed break
    step(bars, at(10, 30))
    assert set(pos["sides"]) == {"CE", "PE"} and "wait_break" not in pos and pos["rolls"] == 0
    bars[at(10, 45)] = 25760.0                                                           # broken again ...
    step(bars, at(10, 45))
    assert pos["wait_break"]["bar"] == "2026-12-23 10:45"
    bars[at(11, 0)] = 25740.0                                                            # ... and still below 15 minutes later: rolled
    step(bars, at(11, 0))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1 and "wait_break" not in pos
