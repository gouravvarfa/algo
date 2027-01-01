import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest

from app import hedge, hedge_real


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


def test_set_lines_cleans_and_does_not_log():
    u = hedge.user_state({}, "u1")
    hedge.set_lines(u, [{"price": "26100.5", "tf": "W"}, {"price": 5}, {"x": 1}], dt.datetime(2026, 12, 16, 10))
    assert [(x["price"], x["tf"]) for x in u["lines"]] == [(26100.5, "W")]
    assert u["log"] == []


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

    def system_lines_for(self, day):
        return []                                  # the system's daily / weekly lines: none unless a test sets them

    def _m15_touched_lines(self, day, price):
        return []                                  # the most-touched 15-minute line: none unless a test sets them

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


def _gap_setup(open_, first_low, first_high, close_930):
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    u["lines"] = [{"id": "a", "price": 25800.0, "tf": "D"}]
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 30, 5), 14.0, 26000))
    pos = u["position"]
    pos["last_bar"], pos["last_close"] = "2026-12-22 15:30", 25900.0
    day = dt.date(2026, 12, 23)
    at = lambda h, m: dt.datetime.combine(day, dt.time(h, m))
    r.mins = [(at(9, 15), open_, open_, open_, open_), (at(9, 20), 0, first_high, first_low, close_930), (at(9, 29), 0, close_930, close_930, close_930)]
    r._minutes = lambda: r.mins
    r.market(25750)                                    # the toy chain prices only OTM strikes: every open leg stays priced
    bars = {at(9, 30): close_930}
    asyncio.run(r._user_step(u, at(9, 30), sorted(bars), bars, False))
    return r, u, pos, at, bars


def test_a_normal_break_during_the_day_rolls_at_once():
    r, u, pos, at, bars = _gap_setup(25890.0, 25850.0, 25895.0, 25870.0)          # opened above the line, no gap
    r.mins.append((at(10, 10), 0, 25860, 25740, 25750))
    bars[at(10, 15)] = 25750.0
    asyncio.run(r._user_step(u, at(10, 15), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1 and "wait_break" not in pos


def test_a_gap_down_waits_for_the_first_15_minute_low():
    r, u, pos, at, bars = _gap_setup(25700.0, 25650.0, 25760.0, 25720.0)          # opened below support 25800: a gap down
    assert set(pos["sides"]) == {"CE", "PE"} and pos["wait_break"]["trigger"] == 25650.0
    r.mins.append((at(9, 40), 0, 25730, 25660, 25700))                                 # above the low: still waits
    asyncio.run(r._user_step(u, at(9, 41), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE", "PE"} and "wait_break" in pos
    r.mins.append((at(9, 52), 0, 25700, 25640, 25645))                                 # the first 15-minute low broke: rolled
    asyncio.run(r._user_step(u, at(9, 53), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1 and "wait_break" not in pos


def test_a_gap_down_that_closes_back_above_the_line_is_cancelled():
    r, u, pos, at, bars = _gap_setup(25700.0, 25650.0, 25760.0, 25720.0)
    bars[at(9, 45)] = 25820.0                                                           # a 15-minute close back above support first
    asyncio.run(r._user_step(u, at(9, 45), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE", "PE"} and "wait_break" not in pos and pos["rolls"] == 0


def test_a_gap_up_waits_for_the_first_15_minute_high():
    r, u, pos, at, bars = _gap_setup(25700.0, 25650.0, 25760.0, 25720.0)
    pos.pop("wait_break")
    u["lines"] = [{"id": "b", "price": 26300.0, "tf": "D"}]
    pos["last_bar"], pos["last_close"] = "2026-12-23 15:30", 26200.0
    day2 = dt.date(2026, 12, 24)
    at2 = lambda h, m: dt.datetime.combine(day2, dt.time(h, m))
    r.mins = [(at2(9, 15), 26400, 26400, 26400, 26400), (at2(9, 20), 0, 26450, 26380, 26420), (at2(9, 29), 0, 26420, 26420, 26420)]
    r.market(26250)
    bars2 = {at2(9, 30): 26420.0}
    asyncio.run(r._user_step(u, at2(9, 30), sorted(bars2), bars2, False))
    assert pos["wait_break"]["event"] == "resistance" and pos["wait_break"]["trigger"] == 26450.0
    r.mins.append((at2(10, 5), 0, 26460, 26410, 26455))
    asyncio.run(r._user_step(u, at2(10, 6), sorted(bars2), bars2, False))
    assert "PE" in pos["sides"] and "CE" not in pos["sides"] and "wait_break" not in pos


def _entry_day_runner():
    r = FakeRunner()
    r.market(26000)
    r._vix = lambda: 14.0
    r._prev_close = lambda day: 25900.0                       # yesterday closed above support 25800
    day = dt.date(2026, 12, 22)
    at = lambda h, m, s=0: dt.datetime.combine(day, dt.time(h, m, s))
    r.mins = [(at(9, 15), 25890, 25895, 25740, 25750), (at(9, 29), 0, 25760, 25745, 25750)]   # opened above the line: no gap
    r._minutes = lambda: r.mins
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    u["lines"] = [{"id": "a", "price": 25800.0, "tf": "D"}]
    return r, u, at


def test_a_line_broken_by_the_0930_entry_candle_itself_is_rolled():
    # 22 Dec 2026: the 09:30 candle closed below support 25472 and the entry was made on that close; the break was never seen
    r, u, at = _entry_day_runner()
    bars = {at(9, 30): 25750.0}
    asyncio.run(r._user_step(u, at(9, 30, 5), sorted(bars), bars, True))
    pos = u["position"]
    assert set(pos["sides"]) == {"CE", "PE"} and pos["prev_close"] == 25900.0
    r.market(25750)
    asyncio.run(r._user_step(u, at(9, 30, 8), sorted(bars), bars, True))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1 and len(pos["breaks"]) == 1


def test_an_entry_candle_that_broke_nothing_does_nothing():
    r, u, at = _entry_day_runner()
    u["lines"] = [{"id": "a", "price": 25600.0, "tf": "D"}]
    bars = {at(9, 30): 25750.0}
    asyncio.run(r._user_step(u, at(9, 30, 5), sorted(bars), bars, True))
    asyncio.run(r._user_step(u, at(9, 30, 8), sorted(bars), bars, True))
    assert set(u["position"]["sides"]) == {"CE", "PE"} and u["position"]["rolls"] == 0


def test_a_position_entered_before_the_fix_catches_the_missed_entry_break_once():
    r, u, at = _entry_day_runner()
    asyncio.run(r.enter(u, at(9, 30, 5), 14.0, 25750))
    pos = u["position"]
    pos["last_bar"], pos["last_close"] = "2026-12-22 14:00", 25700.0            # as the live position stood
    r.market(25750)
    bars = {at(9, 30): 25750.0, at(14, 0): 25700.0}
    asyncio.run(r._user_step(u, at(14, 10), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1 and "missed then, acted on now" in " ".join(x["msg"] for x in u["log"])
    asyncio.run(r._user_step(u, at(14, 11), sorted(bars), bars, False))
    assert pos["rolls"] == 1


def test_the_catch_up_reads_the_stored_0930_candle_after_a_restart():
    r, u, at = _entry_day_runner()
    asyncio.run(r.enter(u, at(9, 30, 5), 14.0, 25750))
    pos = u["position"]
    pos["last_bar"], pos["last_close"] = "2026-12-22 14:00", 25700.0
    r._stored_close = lambda b: 25750.0 if b == at(9, 30) else None       # the 1-minute bars start after the restart
    r.market(25750)
    bars = {at(14, 15): 25690.0}
    asyncio.run(r._user_step(u, at(14, 16), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1


def test_the_one_time_repick_resells_the_call_near_15_once():
    r, u, at = _entry_day_runner()
    asyncio.run(r.enter(u, at(9, 30, 5), 14.0, 25750))
    pos = u["position"]
    pos["prev_close"] = None
    pos["sides"]["CE"]["sell"]["price"] = 10.0
    hedge.REPICK[pos["id"]] = "CE"
    try:
        r.market(26000)
        bars = {at(14, 30): 26000.0}
        pos["last_bar"], pos["last_close"] = "2026-12-22 14:30", 26000.0
        asyncio.run(r._user_step(u, at(14, 31), sorted(bars), bars, False))
        assert pos["repicked"] and 14 <= pos["sides"]["CE"]["sell"]["price"] <= 17 and len(pos["closed_legs"]) == 1
        asyncio.run(r._user_step(u, at(14, 32), sorted(bars), bars, False))
        assert len(pos["closed_legs"]) == 1
    finally:
        hedge.REPICK.pop(pos["id"], None)


# ---------------------------------------------------------------------------------------------------- the system's own lines (22 Dec 2026)
def _wave_days(n=400):
    """Daily candles swinging between about 24000 and 25000 (turns near 24000 and 25000 many times), last close 24500."""
    import math
    out, d = [], dt.date(2025, 1, 1)
    for i in range(n):
        mid = 24500 + 480 * math.sin(i / 8)
        out.append((d, mid - 20, mid + 60, mid - 60, mid + 20))
        d += dt.timedelta(days=1)
    out[-1] = (d, 24480, 24560, 24440, 24500)
    return out


def test_auto_levels_finds_the_repeated_turns_and_snaps_to_round_numbers():
    days = _wave_days()
    o, h, l, c = ([x[k] for x in days] for k in (1, 2, 3, 4))
    lv = hedge.auto_levels(o, h, l, c, 5, 120)
    r = [x for x in lv if x["kind"] == "R"]; s = [x for x in lv if x["kind"] == "S"]
    assert r and s and len(r) <= 3 and len(s) <= 3
    assert abs(r[0]["price"] - 25000) <= 150 and abs(s[0]["price"] - 24000) <= 150 and r[0]["touches"] >= 2
    assert all(x["price"] > 24500 for x in r) and all(x["price"] < 24500 for x in s)


def test_system_lines_has_daily_and_weekly_lines_without_near_duplicates():
    lines = hedge.system_lines(_wave_days())
    assert lines and all(x["auto"] and x["tf"] in ("D", "W") for x in lines)
    ps = sorted(x["price"] for x in lines)
    assert all(b - a > 50 for a, b in zip(ps, ps[1:]))


def test_touched_15m_picks_the_most_touched_level_not_the_nearest():
    # owner, 29 Dec 2026: on the 15-minute chart use the single MOST-TOUCHED level, so a weak nearby level never rolls the week on noise
    def wave(path, step=12):
        highs, cur = [], path[0]
        for tgt in path[1:]:
            while abs(cur - tgt) > step:
                cur += step if tgt > cur else -step
                highs.append(round(cur))
            cur = tgt
            highs.append(cur)
        return highs
    # resistance 25470 is hit three times; a nearer-but-weaker 25400 once; support 25100 twice, 25250 once
    path = [25100, 25470, 25100, 25470, 25100, 25470, 25250, 25400, 25250]
    t0 = dt.datetime.combine(dt.date(2026, 12, 22), dt.time(9, 15))
    bars15 = [(t0 + dt.timedelta(minutes=15 * i), h - 25, h, h - 35, h - 20) for i, h in enumerate(wave(path))]
    nb = hedge.touched_15m(bars15, 25300.0)
    assert nb["R"] is not None and abs(nb["R"]["price"] - 25470) <= 20 and nb["R"]["touches"] >= 3
    assert abs(nb["R"]["price"] - 25400) > 40                 # NOT the nearer, weaker 25400 level
    assert nb["S"] is not None and nb["S"]["price"] < 25300 and nb["S"]["touches"] >= 2
    assert hedge.touched_15m(bars15[:6], 25300.0) == {"R": None, "S": None}            # too short a window -> no level, never raises


def test_set_event_days_cleans_sorts_and_dedupes():
    st = {}
    out = hedge.set_event_days(st, ["2027-02-01", "not-a-date", "2026-12-29", "2027-02-01", 123])
    assert out == ["2026-12-29", "2027-02-01"] and st["event_days"] == out


def test_event_day_is_read_from_the_state():
    st = {"event_days": ["2026-12-29", "2027-02-01"]}
    assert hedge.is_event_day(st, dt.date(2026, 12, 29)) is True
    assert hedge.is_event_day(st, dt.date(2027, 2, 1)) is True
    assert hedge.is_event_day(st, dt.date(2026, 12, 30)) is False
    assert hedge.is_event_day({}, dt.date(2026, 12, 29)) is False


def test_event_day_holds_the_weekly_entry_then_takes_it_the_next_day():
    # owner rule 1 (Malkansview): no new entry on an event / result day; it is taken on the next normal trading day
    r = FakeRunner()
    r.market(26000)
    r._vix = lambda: 14.0
    r._prev_close = lambda day: None
    r.expiries = lambda: [dt.date(2026, 12, 29), dt.date(2027, 1, 5), dt.date(2027, 1, 12)]
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    day = dt.date(2026, 12, 29)
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 26000.0}
    asyncio.run(r._entry(u, dt.datetime.combine(day, dt.time(9, 30, 5)), list(bars), bars, True, True))
    assert u["position"] is None and u["await_entry"]["sides"] == ["CE", "PE"]       # held, nothing opened
    nxt = dt.date(2026, 12, 30)                                                       # next (normal) day: roll_day False, but await_entry fires
    bars2 = {dt.datetime.combine(nxt, dt.time(9, 30)): 26000.0}
    asyncio.run(r._entry(u, dt.datetime.combine(nxt, dt.time(9, 30, 5)), list(bars2), bars2, False, False))
    assert u.get("position") and set(u["position"]["sides"]) == {"CE", "PE"} and "await_entry" not in u


def test_event_day_does_not_roll_a_broken_line():
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    u["lines"] = [{"id": "a", "price": 25800.0, "tf": "D"}]
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 30, 5), 14.0, 26000))
    pos = u["position"]
    pos["prev_close"] = None
    pos["auto_lines"] = []; pos["m15_lines"] = []
    pos["last_bar"], pos["last_close"] = "2026-12-24 10:00", 25900.0
    r.market(25750)
    bars = {dt.datetime(2026, 12, 24, 10, 15): 25750.0}                               # support 25800 broken on a 15-min close
    asyncio.run(r._user_step(u, dt.datetime(2026, 12, 24, 10, 16), sorted(bars), bars, False, True))   # event day
    assert set(pos["sides"]) == {"CE", "PE"} and pos.get("rolls", 0) == 0             # held: no roll on an event day
    assert pos["last_close"] == 25900.0                                              # tracking frozen -> re-checked next normal day


def test_event_day_still_squares_off_on_the_expiry_morning():
    # closing an open position on its hedge-expiry morning is risk management, not a new trade: it still runs on an event day
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 31), 16.0, 26000))
    assert u["position"]["close_on"] == "2026-12-29"
    r.market(26050)
    r.expiries = lambda: [dt.date(2026, 12, 29), dt.date(2027, 1, 5), dt.date(2027, 1, 12)]
    day = dt.date(2026, 12, 29)
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 26050.0}
    asyncio.run(r._user_step(u, dt.datetime(2026, 12, 29, 9, 30, 10), list(bars), bars, True, True))   # event day
    assert u["position"] is None and len(u["cycles"]) == 1 and u["await_entry"]["sides"] == ["CE", "PE"]


def test_next_trading_day_skips_weekends_and_holidays():
    fri = dt.date(2027, 1, 1)                                                # a Friday
    assert hedge.next_trading_day(fri, lambda d: False) == dt.date(2027, 1, 4)              # -> Monday (skips Sat / Sun)
    assert hedge.next_trading_day(fri, lambda d: d == dt.date(2027, 1, 4)) == dt.date(2027, 1, 5)   # Monday a holiday -> Tuesday


def test_event_notice_pre_event_and_event_day():
    # owner, 30 Dec 2026: the page banner — flat across the event, squared off the day before, re-entered the day after
    ntd = lambda day: hedge.next_trading_day(day, lambda d: False)
    evs = ["2027-01-05"]                                                     # a Tuesday event
    n = hedge.event_notice(evs, dt.date(2027, 1, 4), ntd)                    # the Monday before it
    assert n["pre_event"] and not n["today_event"] and n["next_event"] == "2027-01-05" and n["resume"] == "2027-01-06"
    n = hedge.event_notice(evs, dt.date(2027, 1, 5), ntd)                    # the event day itself
    assert n["today_event"] and not n["pre_event"] and n["resume"] == "2027-01-06"
    n = hedge.event_notice(evs, dt.date(2026, 12, 28), ntd)                  # a quiet day well before
    assert not n["pre_event"] and not n["today_event"] and n["next_event"] == "2027-01-05"


def test_pre_event_day_squares_off_near_close_and_defers_entry():
    # owner, 30 Dec 2026: the WHOLE position is squared off near 15:20 the trading day BEFORE an event, then re-entered the day after
    r = FakeRunner()
    r.market(26000)
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    asyncio.run(r.enter(u, dt.datetime(2026, 12, 22, 9, 31), 16.0, 26000))
    assert set(u["position"]["sides"]) == {"CE", "PE"}
    pos = u["position"]
    pos["auto_lines"] = []; pos["m15_lines"] = []; pos["prev_close"] = None
    r.market(26050)                                                          # the toy chain prices only OTM strikes: every open leg stays priced
    day = dt.date(2026, 12, 23)                                              # a mid-week day that is the trading day before an event
    nxt = dt.date(2026, 12, 24)                                              # the event day
    before = dt.datetime.combine(day, dt.time(15, 0))                        # before 15:20: the position is still held
    asyncio.run(r._user_step(u, before, [], {}, False, False, True, nxt))
    assert u["position"] is not None
    at = dt.datetime.combine(day, dt.time(15, 20, 5))                        # at 15:20: squared off, week booked, entry deferred to after the event
    assert asyncio.run(r._user_step(u, at, [], {}, False, False, True, nxt)) is True
    assert u["position"] is None and len(u["cycles"]) == 1
    assert u["await_entry"]["sides"] == ["CE", "PE"] and u["await_entry"].get("reason") == "event"


def test_pre_event_day_holds_a_due_entry_for_after_the_event():
    # if the trading day before an event is also an expiry / roll day, no new entry is taken that day either (owner: Tuesday event -> Wednesday)
    r = FakeRunner()
    r.market(26000)
    r._vix = lambda: 14.0
    r._prev_close = lambda day: None
    r.expiries = lambda: [dt.date(2026, 12, 29), dt.date(2027, 1, 5), dt.date(2027, 1, 12)]
    u = hedge.user_state({}, "u1")
    u["enabled"] = True
    day = dt.date(2026, 12, 29)                                              # an expiry / roll day that is the day before an event
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 26000.0}
    asyncio.run(r._entry(u, dt.datetime.combine(day, dt.time(9, 30, 5)), list(bars), bars, True, False, True, dt.date(2026, 12, 30)))
    assert u.get("position") is None and u["await_entry"]["sides"] == ["CE", "PE"]


def test_a_break_of_a_system_line_rolls_like_a_drawn_line():
    r, u, at = _entry_day_runner()
    u["lines"] = []                                                    # no line of the person's own
    asyncio.run(r.enter(u, at(9, 30, 5), 14.0, 26000))
    pos = u["position"]
    pos["prev_close"] = None
    pos["auto_lines"] = [{"id": "auto-D-S1", "price": 25800.0, "tf": "D", "auto": True, "kind": "S"}]
    pos["last_bar"], pos["last_close"] = "2026-12-22 10:00", 25900.0
    r.market(25750)
    bars = {at(10, 15): 25750.0}
    asyncio.run(r._user_step(u, at(10, 16), sorted(bars), bars, False))
    assert set(pos["sides"]) == {"CE"} and pos["rolls"] == 1


def test_an_open_position_without_system_lines_gets_them_once():
    r, u, at = _entry_day_runner()
    r.system_lines_for = lambda day: [{"id": "auto-W-R1", "price": 26300.0, "tf": "W", "auto": True, "kind": "R", "touches": 6}]
    asyncio.run(r.enter(u, at(9, 30, 5), 14.0, 26000))
    pos = u["position"]
    pos["prev_close"] = None
    pos["last_bar"], pos["last_close"] = "2026-12-22 10:00", 26000.0
    bars = {at(10, 15): 26010.0}
    asyncio.run(r._user_step(u, at(10, 16), sorted(bars), bars, False))
    assert pos["auto_lines"][0]["price"] == 26300.0 and "system lines for this week" in " ".join(x["msg"] for x in u["log"])
    v = hedge.view(u, None)
    assert any(x["price"] == 26300.0 for x in v["system_lines"])


def test_hand_lines_removed_once_system_lines_stay(tmp_path, monkeypatch):
    """Owner, 23 Dec 2026: the hand-drawn lines of every person go (kept in the state as "lines_removed"), the system's stay; once only."""
    monkeypatch.setattr(hedge, "STATE_PATH", tmp_path / "state.json")
    now = dt.datetime(2026, 12, 23, 9, 40)
    sys_lines = [{"price": 26300.0, "tf": "W", "kind": "R"}, {"price": 25400.0, "tf": "D", "kind": "S"}]
    hedge.save_state({"users": {
        "a": {"enabled": True, "lines": [], "position": {"auto_lines": sys_lines, "m15_lines": []}, "log": []},
        "b": {"enabled": True, "lines": [{"id": "1", "price": 25472.0, "tf": "W"}, {"id": "2", "price": 25205.0, "tf": "D"}],
              "position": {"auto_lines": sys_lines, "m15_lines": [{"price": 25500.0}]}, "log": []}}, "log": []})
    assert hedge.clear_hand_lines_once(now) == 2
    st = hedge.load_state()
    b = st["users"]["b"]
    assert b["lines"] == [] and st["users"]["a"]["lines"] == []
    assert [x["price"] for x in b["lines_removed"][0]["lines"]] == [25472.0, 25205.0]
    assert "25472" in b["log"][0]["msg"]
    assert b["position"]["auto_lines"] == sys_lines and b["position"]["m15_lines"] == [{"price": 25500.0}]
    # owner, 1 Jan 2027: the 15-minute most-touched line was dropped from the roll check — only the main daily / weekly lines roll the week
    assert hedge.all_lines(b, b["position"]) == [26300.0, 25400.0]
    # a line drawn afterwards stays: the removal never runs again
    hedge.set_lines(b, [{"price": 25600, "tf": "D"}], now)
    hedge.save_state(st)
    assert hedge.clear_hand_lines_once(now) == 0
    assert [x["price"] for x in hedge.load_state()["users"]["b"]["lines"]] == [25600.0]


# ---------------------------------------------------------------------------------------------------- the as-if-real book (u["as_if_real"])
class RealRunner(FakeRunner):
    """FakeRunner that also serves canned order-book depth and a distinct Sahi price, so the as-if-real book can be
    driven end to end with no network and no Angel login."""

    def __init__(self):
        super().__init__()
        self.half_spread = 0.5                      # best bid = ltp - 0.5, best ask = ltp + 0.5 (a 1-point spread)

    async def _depth(self, tokens):
        out = {}
        for t in dict.fromkeys(str(x) for x in tokens):
            ltp = self.prices.get(t)
            if ltp is None:
                continue
            out[t] = {"ltp": ltp, "bids": [(round(ltp - self.half_spread, 2), 1_000_000)],
                      "asks": [(round(ltp + self.half_spread, 2), 1_000_000)], "tot_buy": 1_000_000, "tot_sell": 1_000_000}
        return out

    def _sahi_ltp(self, token):
        p = self.prices.get(str(token))
        return round(p * 1.01, 2) if p else None     # Sahi feed 1 % apart, so the two ledgers diverge on price, not only brokerage


def test_as_if_real_book_mirrors_fills_and_leaves_an_ordinary_user_untouched():
    r = RealRunner()
    r.market(26000)

    # an ordinary user (no as_if_real): never grows a real book or a fill queue
    n = hedge.user_state({}, "plain")
    n["enabled"] = True
    asyncio.run(r.enter(n, dt.datetime(2026, 12, 22, 9, 30, 5), 14.0, 26000))
    assert set(n["position"]["sides"]) == {"CE", "PE"}            # the normal book works exactly as before
    assert "real_book" not in n and "_rq" not in n

    # an as-if-real user: same rule, every fill mirrored into u["real_book"] with real depth slippage + per-broker charges
    u = hedge.user_state({}, "real1")
    u["enabled"] = True
    u["as_if_real"] = True
    u["lines"] = [{"id": "a", "price": 25800.0, "tf": "D"}]
    t0 = dt.datetime(2026, 12, 22, 9, 30, 5)
    asyncio.run(r.enter(u, t0, 14.0, 26000))
    assert len(u["_rq"]) == 2 and {it["kind"] for it in u["_rq"]} == {"open"}   # entry enqueued CE + PE opens
    asyncio.run(r._drain_real(u, t0))                            # what step() does after _user_step
    assert u["_rq"] == []
    book = u["real_book"]
    assert set(book["sides"]) == {"CE", "PE"} and len(book["history"]) == 2
    assert book["slippage"] > 0                                  # the real book was walked (half-spread 0.5 -> 0.5/unit a leg)
    s0 = hedge_real.summary(book)
    assert s0["angel"]["charges"] > 0 and s0["sahi"]["charges"] > 0
    assert s0["angel"]["slippage"] == s0["sahi"]["slippage"]     # slippage is the ONE NSE book, shared by both ledgers

    # a support break (15-min close below 25800): put out, call rolled -> close PE, close CE, reopen CE
    r.market(25750)
    u["position"]["last_close"] = 25900.0
    tb = dt.datetime(2026, 12, 17, 11, 0)
    asyncio.run(r.on_break(u, "support", 25750, 25800, tb))
    assert [it["kind"] for it in u["_rq"]] == ["close", "close", "open"]
    asyncio.run(r._drain_real(u, tb))
    assert set(book["sides"]) == {"CE"}                          # the roll landed in the real book too

    # the weekly square-off on the hedge-expiry morning: the open side is closed in the real book as well
    r.market(25900)
    day = dt.date(2026, 12, 29)
    bars = {dt.datetime.combine(day, dt.time(9, 30)): 25900.0}
    now = dt.datetime(2026, 12, 29, 9, 30, 5)
    asyncio.run(r._user_step(u, now, list(bars), bars, True))
    asyncio.run(r._drain_real(u, now))
    assert book["sides"] == {}

    net = hedge_real.summary(book)
    for src in ("angel", "sahi"):                                # net == realized - slippage - charges, per source
        assert abs(net[src]["net"] - (net[src]["realized"] - net[src]["slippage"] - net[src]["charges"])) < 0.01
    assert net["angel"]["slippage"] == net["sahi"]["slippage"]   # still shared
    assert net["angel"]["realized"] != net["sahi"]["realized"]   # Sahi price 1 % apart -> the ledgers diverge

    # the page payload: per-source summary, 2 % month target, history; an ordinary user is simply off
    rv = hedge.real_view(u)
    assert rv["on"] is True and set(rv["summary"]) == {"angel", "sahi"} and set(rv["pct"]) == {"angel", "sahi"}
    assert rv["target_month"] == round(hedge.DEFAULT_CAPITAL * hedge.MONTH_TARGET, 2)
    assert rv["history"] and rv["open_sides"] == []              # the week was squared off
    assert hedge.real_view(n) == {"on": False}
