"""One Red (owner, 17-18 Dec 2026): NIFTY 3-minute setups, ATM call paper trades. Candles and prices are synthetic fixtures."""
import asyncio
import datetime as dt

from app import one_red as R
import pytest


@pytest.fixture(autouse=True)
def _old_books_on(monkeypatch, request):
    """The 3 / 5 / 15 books are stopped in the app (owner, 24 Dec 2026: "bus 10 star rehnedo"); their rules are still tested here."""
    if "stopped" not in request.node.name:
        monkeypatch.setattr(R, "RUNNING", R.TIMEFRAMES)

DAY = dt.date(2026, 12, 21)
T = lambda h, m, s=0: dt.datetime(2026, 12, 21, h, m, s)


def bar(h, m, o, hi, lo, c):
    return {"t": T(h, m), "open": o, "high": hi, "low": lo, "close": c}


def test_three_min_bars_only_completed_and_aligned_to_0915():
    mins = [(T(9, 15), 100, 101, 99, 100.5), (T(9, 16), 100.5, 102, 100, 101.5), (T(9, 17), 101.5, 103, 101, 102.0),
            (T(9, 18), 102, 102.5, 101, 101.2)]
    out = R.three_min_bars(mins, DAY, T(9, 18, 30))
    assert len(out) == 1 and out[0]["t"] == T(9, 15)
    assert (out[0]["open"], out[0]["high"], out[0]["low"], out[0]["close"]) == (100, 103, 99, 102.0)
    assert len(R.three_min_bars(mins, DAY, T(9, 21))) == 2


def test_sizing_one_percent_of_one_crore_with_the_atm_delta():
    z = R.sizing(10_000_000, 1.0, 26_050, 26_000, 65, 120.0)          # stop 50 pts -> 0.5 x 50 x 65 = Rs 1,625 a lot
    assert z["lots"] == 61 and z["qty"] == 61 * 65 and z["risk_rs"] == 99_125.0 and z["premium_rs"] == 61 * 65 * 120.0
    assert z["target"] == 26_125 and not z["cash_capped"]              # the first level, 1:1.5


def test_sizing_never_more_than_the_capital_pays_for():
    z = R.sizing(1_000_000, 1.0, 26_005, 26_000, 65, 300.0)           # tiny stop: by risk 61 lots, the cash pays for 51
    assert z["lots"] == 51 and z["cash_capped"]


def test_setup_after_greens_then_a_red_and_a_second_red_cancels():
    sig = {}
    assert R.on_bar(sig, bar(9, 15, 100, 105, 99, 104), True) is None
    assert R.on_bar(sig, bar(9, 18, 104, 108, 103, 107), True) is None
    assert R.on_bar(sig, bar(9, 21, 107, 109, 105, 106), True) == "setup"
    assert sig["setup"] == {"t": "2026-12-21 09:21", "high": 109, "low": 105}
    assert R.on_bar(sig, bar(9, 24, 106, 107, 104, 106.5), True) is None      # green, low broken: still alive
    assert R.on_bar(sig, bar(9, 27, 106.5, 107, 103, 104), True) == "cancel"
    assert sig["setup"] is None


def test_one_green_is_enough_and_a_red_first_is_not():
    sig = {}
    assert R.on_bar(sig, bar(9, 15, 100, 101, 98, 99), True) is None        # a red with no green before it
    R.on_bar(sig, bar(9, 18, 99, 103, 99, 102), True)                       # one green
    assert R.on_bar(sig, bar(9, 21, 102, 103, 100, 101), True) == "setup"   # owner, 18 Dec 2026: one green is enough


def test_a_doji_does_not_break_the_run():
    sig = {}
    R.on_bar(sig, bar(9, 15, 100, 105, 99, 104), True)
    R.on_bar(sig, bar(9, 18, 104, 105, 103, 104), True)                     # doji
    assert R.on_bar(sig, bar(9, 21, 104, 105, 102, 103), True) == "setup"


def test_pick_expiry_skips_the_expiring_one():
    ex = [dt.date(2026, 12, 22), dt.date(2026, 12, 29)]
    assert R.pick_expiry(ex, dt.date(2026, 12, 21)) == dt.date(2026, 12, 22)
    assert R.pick_expiry(ex, dt.date(2026, 12, 22)) == dt.date(2026, 12, 29)


class FakeRunner(R.Runner):
    def __init__(self):
        super().__init__(engine=None)
        self.prices = {}
        self.call = {"strike": 26100, "token": "111", "symbol": "NIFTY22DEC2626100CE", "expiry": "2026-12-22", "ltp": 120.0, "lot": 65}

    def ltp(self, token=R.TOKEN):
        return self.prices.get(str(token))

    def pin(self, token):
        pass

    async def atm_call(self, today):
        self.call["ltp"] = self.prices.get("111", self.call["ltp"])
        return dict(self.call)


def run(r, st, now, prem, bars=(), nifty=26100.0):
    """One poll with the watched call (token 111) at premium `prem`."""
    r.prices["111"], r.prices[R.TOKEN] = prem, nifty
    r.atm_now = dict(r.call)
    r.watch(st, now)
    return asyncio.run(r.step(st, now, prem, list(bars)))


WATCH = {"strike": 26100, "token": "111", "symbol": "NIFTY22DEC2626100CE", "expiry": "2026-12-22", "lot": 65}


def test_full_trade_on_the_call_premium():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 103, 110, 102, 109), bar(9, 21, 109, 110, 100, 105)]
    run(r, st, T(9, 24, 1), 105, bars)
    assert st["signal"]["setup"]["high"] == 110 and st["signal"]["setup"]["symbol"] == "NIFTY22DEC2626100CE" and u["position"] is None
    run(r, st, T(9, 25), 110.5)                                             # the call breaks its red high 110 -> BUY it at 110.5
    p = u["position"]
    assert p["basis"] == "option" and p["entry"] == 110.5 and p["stop"] == 100 and p["r_pts"] == 10.5
    assert p["lots"] == R.sizing(10_000_000, 1.0, 110.5, 100, 65, 110.5, delta=1.0)["lots"] and p["target"] == 110.5 + 15.75
    run(r, st, T(9, 40), 132)                                               # 1:1.5 (126.25) and 1:2 (131.5) -> stop 131.5, next 1:3 142
    assert p["level"] == 2 and p["stop"] == 131.5 and p["target"] == 142 and (p["lock"], p["next"]) == ("1:2", "1:3")
    run(r, st, T(9, 45), 135)
    assert u["position"] is not None
    run(r, st, T(9, 46), 131)                                               # back through 131.5: out, 1:2 locked
    t = u["trades"][0]
    assert u["position"] is None and t["why"] == "TRAIL 1:2" and t["pnl"] == round((131 - 110.5) * p["qty"], 2)


def test_an_older_nifty_trade_still_exits_on_nifty():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["position"] = {"id": "x", "entered": "2026-12-21 09:50:00", "nifty_entry": 26100.0, "stop": 26050.0, "target": 26175.0, "r_pts": 50.0,
                     "level": 0, "token": "222", "symbol": "OLD", "strike": 26100, "expiry": "2026-12-22", "entry": 120.0, "lots": 1, "qty": 65,
                     "risk_rs": 0, "premium_rs": 0}
    r.prices["222"] = 90.0
    run(r, st, T(10, 0), 150, nifty=26060)
    assert u["position"] is not None
    run(r, st, T(10, 1), 150, nifty=26049)
    assert u["position"] is None and u["trades"][0]["why"] == "STOP" and u["trades"][0]["exit"] == 90.0


def test_the_watched_call_moves_to_the_new_atm_only_without_a_setup():
    r, st = FakeRunner(), {"users": {}}
    run(r, st, T(9, 20), 100)
    assert st["signal"]["watch"]["token"] == "111"
    st["signal"]["setup"] = {"t": "2026-12-21 09:21", "high": 110, "low": 100}
    r.call = {**r.call, "strike": 26150, "token": "333", "symbol": "NIFTY22DEC2626150CE"}
    r.atm_now = dict(r.call)
    r.watch(st, T(9, 25))
    assert st["signal"]["watch"]["token"] == "111"                          # a setup waits: the call stays
    st["signal"]["setup"] = None
    r.prices[R.TOKEN] = 26130                                               # nearer 26150, but only 30 from 26100: no flip-flop
    r.watch(st, T(9, 26))
    assert st["signal"]["watch"]["token"] == "111"
    r.prices[R.TOKEN] = 26140
    r.watch(st, T(9, 27))
    assert st["signal"]["watch"]["token"] == "333" and st["signal"]["greens"] == 0


def test_an_old_red_candle_of_a_call_just_switched_to_is_not_taken():
    r, st = FakeRunner(), {"users": {}}
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 106, 110, 100, 103), bar(9, 21, 103, 112, 102, 111)]
    run(r, st, T(9, 24, 1), 111, bars)
    assert st["signal"]["setup"] is None and st["signal"]["greens"] == 1


def test_trail_ladder_starts_at_one_and_a_half_r():
    p = {"nifty_entry": 100.0, "r_pts": 10.0, "level": 0, "stop": 90.0}
    assert R.trail(p, 114.9) == [] and p["stop"] == 90.0 and p["target"] == 115.0 and p["next"] == "1:1.5"
    assert R.trail(p, 115.0) == [1] and p["stop"] == 115.0 and p["target"] == 120.0 and p["lock"] == "1:1.5"
    assert R.trail(p, 135.0) == [2, 3] and p["stop"] == 130.0 and p["target"] == 140.0 and (p["lock"], p["next"]) == ("1:3", "1:4")


def test_stop_exit_waits_for_a_call_price_and_closes_at_1515():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    st["signal"] = {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 110, "low": 100}, "last_bar": "2026-12-21 10:00",
                    "watch": dict(WATCH)}
    run(r, st, T(10, 5), 111)
    assert u["position"] is not None
    r.prices.pop("111")
    u["position"]["exit_due"] = "STOP"                                      # stop seen, no call price at that moment
    asyncio.run(r.step(st, T(10, 30), None, []))
    assert u["position"] is not None
    run(r, st, T(10, 31), 99)
    assert u["position"] is None and u["trades"][0]["why"] == "STOP" and u["trades"][0]["exit"] == 99
    u["position"] = {**u["trades"][0], "basis": "option", "token": "111", "level": 0, "r_pts": 11.0, "stop": 100.0}
    run(r, st, T(15, 15), 105)
    assert u["position"] is None and u["trades"][0]["why"] == "15:15"


def test_switched_off_user_gets_no_entry_and_no_entry_after_1500():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    st["signal"] = {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 110, "low": 100}, "last_bar": "2026-12-21 10:00",
                    "watch": dict(WATCH)}
    run(r, st, T(10, 5), 111)
    assert u["position"] is None and st["signal"]["setup"] is None
    u["enabled"] = True
    st["signal"]["setup"] = {"t": "2026-12-21 14:57", "high": 110, "low": 100}
    run(r, st, T(15, 1), 111)
    assert u["position"] is None and st["signal"]["setup"] is None


def test_view_shows_the_lots_the_moment_a_setup_forms():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    st["signal"] = {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 26100, "low": 26050}}
    r.atm_now = dict(r.call)
    v = R.view(st, u, r, DAY)
    assert v["setup"]["lots"] == R.sizing(10_000_000, 1.0, 26100, 26050, 65, 26100, delta=1.0)["lots"] and v["setup"]["call"]["strike"] == 26100
    assert v["setup"]["budget"] == 100_000


def test_chart_candles_include_the_forming_one_and_use_ist_seconds():
    mins = [(T(9, 15), 100, 101, 99, 100.5), (T(9, 16), 100.5, 102, 100, 101.5), (T(9, 18), 101, 104, 100.5, 103)]
    c3 = R.candles(mins, DAY, 3)
    assert len(c3) == 2 and c3[0] == {"time": __import__("calendar").timegm(T(9, 15).timetuple()), "open": 100, "high": 102, "low": 99, "close": 101.5}
    assert c3[1]["close"] == 103 and len(R.candles(mins, DAY, 1)) == 3


def test_chart_follows_the_open_call_else_the_atm():
    from types import SimpleNamespace
    r = FakeRunner()
    r.engine = SimpleNamespace(feed=SimpleNamespace(builder=SimpleNamespace(minutes=lambda tok: [(T(9, 15), 1, 2, 0.5, 1.5)] if tok == "111" else [])))
    st = {"users": {}}
    u = R.user_state(st, "u1")
    assert R.chart(u, r, DAY, 3)["call"] is None
    r.atm_now = dict(r.call)
    out = R.chart(u, r, DAY, 3)
    assert out["call"]["symbol"] == "NIFTY22DEC2626100CE" and len(out["candles"]) == 1 and not out["held"]


def test_quick_call_takes_the_nearest_strike_from_the_live_ticks():
    import time as _t
    r = FakeRunner()
    r.calls = {"day": DAY.isoformat(), "at": _t.monotonic(), "expiry": "2026-12-22", "lot": 65,
               "strikes": {26100.0: {"token": "111", "symbol": "C26100"}, 26150.0: {"token": "112", "symbol": "C26150"}}}
    r.prices["112"] = 95.5
    c = r.quick_call(DAY, 26140)
    assert c == {"strike": 26150.0, "token": "112", "symbol": "C26150", "expiry": "2026-12-22", "ltp": 95.5, "lot": 65}
    assert r.quick_call(DAY, 26105) is None                    # 26100 has no live tick: the full chain read is used
    r.calls["at"] -= 300
    assert r.quick_call(DAY, 26140) is None                    # older than 2 minutes


def test_sahi_ids_map_the_exchange_token_of_nifty_options():
    text = ("id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size\n"
            "2164828,,NIFTY05JAN27C20400,,,NIFTY,NSE,NFO,35036,OPTIDX,CE,05-01-2027,20400.00,65\n"
            "2149257,,NIFTY23FEB27F,,,NIFTY,NSE,NFO,67118,FUTIDX,,23-02-2027,-0.01,65\n"
            "3000001,,BANKNIFTY27JAN27C50000,,,BANKNIFTY,NSE,NFO,40001,OPTIDX,CE,27-01-2027,50000.00,30\n")
    assert R.sahi_ids_from_csv(text) == {"35036": 2164828}


def test_sahi_candles_none_without_a_sahi_engine():
    from types import SimpleNamespace
    assert asyncio.run(R.sahi_candles(SimpleNamespace(sahi=None), "35036", 3, DAY)) is None


def test_merge_live_keeps_the_day_and_moves_the_last_candle_with_the_ltp():
    base = [{"time": 100, "open": 10, "high": 12, "low": 9, "close": 11}, {"time": 280, "open": 11, "high": 13, "low": 10, "close": 12}]
    live = [{"time": 280, "open": 11.5, "high": 14, "low": 11, "close": 13.5}, {"time": 460, "open": 13.5, "high": 14, "low": 13, "close": 13.8}]
    out = R.merge_live(base, live, 14.6)
    assert [c["time"] for c in out] == [100, 280, 460]
    assert out[1] == {"time": 280, "open": 11, "high": 14, "low": 10, "close": 13.5}
    assert out[2]["close"] == 14.6 and out[2]["high"] == 14.6
    assert R.merge_live([], [], 5.0) == []


def test_nifty_lines_only_for_older_nifty_trades():
    st = {"users": {}, "signal": {"day": DAY.isoformat(), "setup": {"t": "2026-12-21 10:00", "high": 110, "low": 100}}}
    u = R.user_state(st, "u1")
    assert R.nifty_lines(st, u, DAY) == []                                  # setups are on the premium chart
    u["position"] = {"nifty_entry": 26101, "stop": 26152, "target": 26203, "level": 1, "lots": 61, "qty": 3965}
    assert [(x["title"], x["price"]) for x in R.nifty_lines(st, u, DAY)] == [("BUY 61 lots (3965)", 26101), ("SL 1:1.5 locked", 26152), ("1:2", 26203)]


def test_history_now_never_waits_and_fills_in_on_the_next_call():
    calls = []

    async def load():
        calls.append(1)
        await asyncio.sleep(0)
        return [{"time": 1, "open": 1, "high": 1, "low": 1, "close": 1}]

    async def go():
        first = R.history_now(("t", 1), load)
        await asyncio.sleep(0.01)
        second = R.history_now(("t", 1), load)
        return first, second

    first, second = asyncio.run(go())
    assert first is None and second == [{"time": 1, "open": 1, "high": 1, "low": 1, "close": 1}]


def test_call_lines_in_premium():
    u = {"position": {"basis": "option", "entry": 110.5, "stop": 131.5, "target": 142.0, "level": 2, "lots": 94, "qty": 6110}}
    assert [(x["title"], x["price"]) for x in R.call_lines({}, u, 135.0, DAY)] == [("BUY 94 lots (6110)", 110.5), ("SL 1:2 locked", 131.5), ("1:3", 142.0)]
    st = {"signal": {"day": DAY.isoformat(), "setup": {"high": 110.0, "low": 100.0}}}
    assert [(x["title"], x["price"]) for x in R.call_lines(st, {}, 105.0, DAY)] == [("BUY above", 110.0), ("SL", 100.0), ("1:1.5", 125.0)]


# ---- 5 and 15 minutes beside 3 (owner, 19 Dec 2026: "3 minute ka toh chal raha hai abb 5 minute 15 minute bhi add kardo ... bina kisi filter ke")
def test_tf_bars_build_5_and_15_minute_candles_from_0915():
    mins = [(T(9, 15) + dt.timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(20)]
    b5 = R.tf_bars(mins, DAY, T(9, 35), 5)
    assert [x["t"] for x in b5] == [T(9, 15), T(9, 20), T(9, 25), T(9, 30)]
    assert (b5[0]["open"], b5[0]["high"], b5[0]["low"], b5[0]["close"]) == (100, 105, 99, 104.5)
    assert [x["t"] for x in R.tf_bars(mins, DAY, T(9, 34, 59), 15)] == [T(9, 15)]        # 09:30 candle not over yet
    assert R.three_min_bars(mins, DAY, T(9, 21)) == R.tf_bars(mins, DAY, T(9, 21), 3)


def test_no_setup_whose_candle_ends_after_1500_on_any_timeframe():
    sig = {"greens": 1}
    assert R.on_bar(sig, bar(14, 45, 110, 112, 100, 105), True, 15) == "setup"            # ends 15:00
    sig = {"greens": 1}
    assert R.on_bar(sig, bar(14, 50, 110, 112, 100, 105), True, 15) is None               # would end 15:05
    sig = {"greens": 1}
    assert R.on_bar(sig, bar(14, 55, 110, 112, 100, 105), True, 5) == "setup"


def test_5_and_15_minute_books_trade_on_their_own():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    r.prices["111"], r.prices[R.TOKEN] = 105, 26100.0
    r.atm_now = dict(r.call)
    for tf in (3, 5):
        r.watch(st, T(9, 25, 1), tf)
    b5 = [bar(9, 15, 100, 104, 99, 103), bar(9, 20, 109, 110, 100, 105)]                    # green, then red: a 5-minute setup
    asyncio.run(r.step(st, T(9, 25, 1), 105, b5, 5))
    asyncio.run(r.step(st, T(9, 25, 1), 105, [], 3))
    assert st["signals"]["5"]["setup"]["high"] == 110 and not st["signal"].get("setup")
    asyncio.run(r.step(st, T(9, 26), 110.5, [], 5))                                          # the 5-minute book buys; the 3-minute one does not
    asyncio.run(r.step(st, T(9, 26), 110.5, [], 3))
    p5 = u["books"]["5"]["position"]
    assert p5["entry"] == 110.5 and p5["stop"] == 100 and u["position"] is None
    assert p5["lots"] == R.sizing(10_000_000, 1.0, 110.5, 100, 65, 110.5, delta=1.0)["lots"]
    r.prices["111"] = 99
    asyncio.run(r.step(st, T(9, 40), 99, [], 5))
    t = u["books"]["5"]["trades"][0]
    assert u["books"]["5"]["position"] is None and t["why"] == "STOP" and u["trades"] == []


def test_a_switched_off_person_gets_no_5_or_15_minute_entry():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    st["signals"] = {"15": {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 110, "low": 100},
                            "last_bar": "2026-12-21 10:00", "watch": dict(WATCH)}}
    r.prices["111"] = 111
    asyncio.run(r.step(st, T(10, 20), 111, [], 15))
    assert u["books"]["15"]["position"] is None and st["signals"]["15"]["setup"] is None


def test_est_costs_match_the_backtest_model():
    c = R.est_costs(152.3, 164.5, 22035)                    # the 18 Dec 09:54 paper trade
    assert round(c["charges"]) == 6658 and c["slippage"] == 22035


def test_compare_counts_each_book_from_the_start_day_after_costs():
    st = {"users": {}, "compare_from": "2026-12-21"}
    u = R.user_state(st, "u1")
    t = lambda d, e, x, q: {"id": d, "entered": f"{d} 10:00:00", "exited": f"{d} 10:30:00", "symbol": "C", "entry": e, "exit": x, "qty": q, "lots": q // 65,
                            "pnl": round((x - e) * q, 2), "why": "STOP"}
    u["trades"] = [t("2026-12-21", 100, 110, 650), t("2026-12-18", 100, 90, 650)]          # the 18th is before the start: left out
    R.book(st, "u1", 15)["trades"] = [t("2026-12-21", 100, 95, 1300)]
    out = R.compare(st, "u1", None, DAY)
    r3, r5, r15, r10 = out["rows"]                                                       # r10: the 10★ book (24 Dec 2026)
    assert (r3["tf"], r3["count"], r3["wins"], r3["gross"]) == (3, 1, 1, 6500.0) and r5["count"] == 0
    assert r10["tf"] == R.FRESH and r10["count"] == 0 and r10["fresh"]["adx"] is None
    c = R.est_costs(100, 110, 650)
    assert r3["net"] == round(6500 - c["charges"] - c["slippage"], 2)
    assert r15["gross"] == -6500.0 and r15["net"] < r15["gross"] and r15["trades"][0]["slippage"] == 1300


def test_chart_of_a_5_minute_book_shows_its_own_call_and_setup_lines():
    from types import SimpleNamespace
    r = FakeRunner()
    r.engine = SimpleNamespace(feed=SimpleNamespace(builder=SimpleNamespace(minutes=lambda tok: [(T(9, 15) + dt.timedelta(minutes=i), 1, 2, 0.5, 1.5) for i in range(10)] if tok == "555" else [])))
    r.atm_now = dict(r.call)                                                # the 3-minute call is 111
    st = {"users": {}}
    b = R.book(st, "u1", 5)
    w = {"strike": 26150, "token": "555", "symbol": "NIFTY22DEC2626150CE", "expiry": "2026-12-22", "lot": 65}
    out = R.chart(b, r, DAY, 5, w)
    assert out["call"]["token"] == "555" and len(out["candles"]) == 2       # two 5-minute candles from ten minutes
    sig = {"day": DAY.isoformat(), "setup": {"high": 120.0, "low": 110.0}}
    assert [(x["title"], x["price"]) for x in R.call_lines(st, b, None, DAY, sig)] == [("BUY above", 120.0), ("SL", 110.0), ("1:1.5", 135.0)]
    assert R.call_lines(st, b, None, DAY, {}) == []                          # the 3-minute setup is not drawn on the 5-minute chart


def test_chart_candle_sizes_asked_from_the_data_source():
    assert [R.INTERVALS[t] for t in (1, 3, 5, 15)] == ["ONE_MINUTE", "THREE_MINUTE", "FIVE_MINUTE", "FIFTEEN_MINUTE"]


def test_no_follow_through_only_the_next_candle_can_break_the_high():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 108, 110, 100, 105)]                 # green, then red 09:18-09:21 (high 110, low 100)
    run(r, st, T(9, 21, 1), 105, bars)
    assert st["signal"]["setup"]["until"] == "2026-12-21 09:24"
    run(r, st, T(9, 23), 108)
    run(r, st, T(9, 24), 111)                                                             # the next candle is over: too late
    assert u["position"] is None and st["signal"]["setup"] is None


def test_no_follow_through_drops_a_setup_that_goes_more_than_1_point_below_the_red_low():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 108, 110, 100, 105)]
    run(r, st, T(9, 21, 1), 105, bars)
    run(r, st, T(9, 22), 99.5)                                                            # 0.5 below the low: still fine
    assert st["signal"]["setup"] is not None
    run(r, st, T(9, 22, 30), 98.9)                                                        # 1.1 below: follow-through, dropped
    run(r, st, T(9, 23), 111)
    assert u["position"] is None and st["signal"]["setup"] is None


def test_no_follow_through_needs_the_next_candle_to_open_above_the_red_low():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 108, 110, 100, 105)]
    run(r, st, T(9, 21, 1), 100, bars)                                                    # opens at the red low itself
    run(r, st, T(9, 22), 111)
    assert u["position"] is None and st["signal"]["setup"] is None


def test_no_follow_through_entry_inside_the_next_candle():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 108, 110, 100, 105)]
    run(r, st, T(9, 21, 1), 104, bars)
    run(r, st, T(9, 22), 99.2)
    run(r, st, T(9, 23, 30), 110.5)
    assert u["position"]["entry"] == 110.5 and u["position"]["stop"] == 100


# ---- back in the menu (24 Dec 2026): the ATM call without the full chain, the state kept in memory, chart rows without iterrows
from types import SimpleNamespace as NS

EXP = dt.date(2026, 12, 29)


def _contracts():
    out = []
    for k in range(24_800, 26_050, 50):
        for o in ("CE", "PE"):
            out.append(NS(strike=float(k), option_type=o, expiry=EXP, token=f"{o}{k}", symbol=f"NIFTY29DEC26{k}{o}", lot_size=65))
    out.append(NS(strike=25_400.0, option_type="CE", expiry=dt.date(2027, 1, 5), token="NEXT", symbol="NIFTY05JAN2725400CE", lot_size=65))
    return out


def test_near_calls_is_the_strike_nearest_nifty_and_the_calls_within_500_points():
    atm, near, lot = R.near_calls(_contracts(), EXP, 25_386.05)
    assert atm == 25_400.0 and lot == 65
    assert set(near) == {float(k) for k in range(24_900, 25_950, 50)}               # 25400 +/- 500, calls of that expiry only
    assert all(c.option_type == "CE" and c.expiry == EXP for c in near.values())
    assert R.near_calls(_contracts(), dt.date(2027, 1, 12), 25_400) is None


class _Feed:
    def __init__(self, latest):
        self.latest, self.subs = latest, set()

    def subscribe_many(self, exch, toks):
        self.subs |= {(exch, str(t)) for t in toks}


def _atm_runner(monkeypatch, latest):
    from app.options import api as options_api, master
    info = NS(contracts=_contracts())
    monkeypatch.setattr(master, "load_underlying", lambda name: info)
    monkeypatch.setattr(master, "expiries", lambda inf: [dt.date(2026, 12, 22), EXP, dt.date(2027, 1, 5)])
    monkeypatch.setattr(options_api, "live_chain", None)                   # never used now: the whole chain is not built every 30 s
    monkeypatch.setattr(options_api, "_PINS", {})
    monkeypatch.setattr(options_api, "_OPTION_TOKENS", set())
    monkeypatch.setattr(options_api, "_TOKEN_EXCH", {})
    r = R.Runner(NS(feed=_Feed(latest)))
    return r, options_api


def test_atm_call_from_the_contracts_and_the_live_tick_with_only_the_near_calls_subscribed(monkeypatch):
    today = dt.date(2026, 12, 24)
    ts = dt.datetime(2026, 12, 24, 10, 0, 5)
    r, oa = _atm_runner(monkeypatch, {R.TOKEN: NS(ltp=25_386.05, exch_ts=ts), "CE25400": NS(ltp=201.5, exch_ts=ts)})
    got = asyncio.run(r.atm_call(today))
    assert got == {"strike": 25_400.0, "token": "CE25400", "symbol": "NIFTY29DEC2625400CE", "expiry": "2026-12-29", "ltp": 201.5, "lot": 65}
    assert r.atm_now == got and r.lot_size == 65
    subs = {t for _, t in r.feed.subs}
    assert len(subs) == 21 and "CE25400" in subs and "CE24900" in subs and "CE25900" in subs and not any(t.startswith("PE") for t in subs)
    assert set(oa._PINS) == subs and all(oa._TOKEN_EXCH[t] == "NFO" for t in subs)          # pinned: the chain clean-up keeps them
    assert set(r.calls["strikes"]) == {float(k) for k in range(24_900, 25_950, 50)}


def test_atm_call_waits_for_a_tick_of_today(monkeypatch):
    today = dt.date(2026, 12, 24)
    old = dt.datetime(2026, 12, 23, 15, 29, 59)
    r, _ = _atm_runner(monkeypatch, {R.TOKEN: NS(ltp=25_386.05, exch_ts=old), "CE25400": NS(ltp=190.0, exch_ts=old)})
    assert asyncio.run(r.atm_call(today)) is None
    assert r.atm_now["token"] == "CE25400" and r.atm_now["ltp"] is None             # the chart already knows its call
    r2, _ = _atm_runner(monkeypatch, {})                                           # no NIFTY tick yet: nothing picked
    assert asyncio.run(r2.atm_call(today)) is None and r2.atm_now is None


def test_state_is_parsed_only_when_the_file_changed(monkeypatch, tmp_path):
    monkeypatch.setattr(R, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(R, "_KEPT", {"key": None, "st": None})
    assert R.load_state() == {"users": {}, "signal": {}}                           # no file yet
    st = {"users": {"u1": {"enabled": True}}, "signal": {}}
    R.save_state(st)
    assert R.load_state() is st                                                     # the object written is handed out, no parse
    calls = []
    real = R.json.loads
    monkeypatch.setattr(R.json, "loads", lambda s: calls.append(1) or real(s))
    for _ in range(5):
        assert R.load_state() is st
    assert calls == []
    R.STATE_PATH.write_text('{"users": {"u2": {}}, "signal": {}, "extra": 1}', encoding="utf-8")   # changed by someone else
    got = R.load_state()
    assert got is not st and got["users"] == {"u2": {}} and calls == [1]


def test_frame_rows_are_the_old_iterrows_rows():
    import pandas as pd
    idx = pd.DatetimeIndex([dt.datetime(2026, 12, 24, 9, 15), dt.datetime(2026, 12, 24, 9, 18)]).tz_localize("Asia/Kolkata")
    df = pd.DataFrame({"open": [1, 2.5], "high": [3, 4], "low": [0.5, 2], "close": [2, 3.5], "volume": [0, 0]}, index=idx)
    old = [(t.to_pydatetime(), float(r.open), float(r.high), float(r.low), float(r.close)) for t, r in df.iterrows()]
    new = R.frame_rows(df)
    assert new == old and all(type(x) is float for row in new for x in row[1:])
    assert R.frame_rows(df.iloc[0:0]) == [] and R.frame_rows(None) == []


# ---- 10★ "Fresh trend" (24 Dec 2026): NIFTY 3-minute candles, ADX(14) < 20, the future's volume 1.5x, a close above the red high, the 10 EMA
import time as _time


def test_ema_series_starts_at_the_first_value():
    assert R.ema_series([10, 10, 10]) == [10.0, 10.0, 10.0]
    e = R.ema_series([1, 2])
    assert e[0] == 1.0 and abs(e[1] - (1 + 2 / 11)) < 1e-12


def _b(k, o, h, lo, c):
    return {"t": T(9, 15) + dt.timedelta(minutes=3 * k), "open": o, "high": h, "low": lo, "close": c}


def test_adx_is_none_until_defined_high_in_a_trend_and_low_in_a_chop():
    trend = [_b(k, 100 + k, 101 + k, 99 + k, 100.5 + k) for k in range(40)]
    a = R.adx_series(trend)
    assert all(x is None for x in a[:27]) and a[27] is not None            # 2 x 14 candles before ADX(14) is defined
    assert a[-1] > 40
    chop = [_b(k, 100, 101 + (k % 2), 99 + (k % 2), 100) for k in range(60)]
    assert R.adx_series(chop)[-1] < R.ADX_MAX
    assert R.adx_series(trend[:27]) == [None] * 27


def test_vol_ratio_is_the_rally_against_the_20_candles_before_it():
    bars = [_b(k, 100, 101, 99, 100) for k in range(24)]
    run = [b["t"].strftime("%Y-%m-%d %H:%M") for b in bars[20:23]]
    vols = {b["t"]: 100.0 for b in bars[:20]} | {b["t"]: 200.0 for b in bars[20:23]}
    assert R.vol_ratio(bars, vols, run) == (2.0, None)
    del vols[bars[22]["t"]]
    assert R.vol_ratio(bars, vols, run) == (None, "no future volume yet for 1 of its candles")
    assert R.vol_ratio(bars, vols, [bars[5]["t"].strftime("%Y-%m-%d %H:%M")]) == (None, "fewer than 20 candles before the rally")
    assert R.vol_ratio(bars, vols, []) == (None, "no rally")


def test_fresh_bar_three_greens_then_a_red_with_a_low_adx_is_a_candidate():
    sig = {}
    for m, c in ((15, 102), (18, 104), (21, 106)):
        assert R.fresh_bar(sig, bar(9, m, c - 2, c + 1, c - 3, c), 15.0, True) == []
    ev = R.fresh_bar(sig, bar(9, 24, 106, 108, 101, 103), 15.0, True)
    assert [e["ev"] for e in ev] == ["candidate"] and sig["run"] == []
    c = sig["pending"]
    assert (c["t"], c["high"], c["low"], c["adx"]) == ("2026-12-21 09:24", 108, 101, 15.0) and len(c["run"]) == 3


def test_fresh_bar_needs_three_greens_a_doji_does_not_break_them_and_adx_below_20():
    sig = {}
    for k, (o, c) in enumerate(((100, 102), (102, 104))):
        R.fresh_bar(sig, _b(k, o, c + 1, o - 1, c), 15.0, True)
    assert R.fresh_bar(sig, _b(2, 104, 105, 101, 103), 15.0, True) == [] and sig.get("pending") is None    # 2 greens only
    for k, (o, c) in enumerate(((100, 102), (102, 102), (102, 104), (104, 106)), start=3):                 # the doji (102, 102) is skipped
        R.fresh_bar(sig, _b(k, o, c + 1, o - 1, c), 15.0, True)
    assert len(sig["run"]) == 3
    ev = R.fresh_bar(sig, _b(7, 106, 107, 103, 104), 25.0, True)
    assert ev[0]["ev"] == "not10" and ev[0]["why"] == "ADX(14) 25.0 is not below 20" and sig.get("pending") is None
    for k in (8, 9, 10):
        R.fresh_bar(sig, _b(k, 100, 103, 99, 102), None, True)
    assert R.fresh_bar(sig, _b(11, 102, 103, 99, 100), None, True)[0]["why"] == "ADX(14) not known yet"
    for k in (12, 13, 14):
        R.fresh_bar(sig, _b(k, 100, 103, 99, 102), 15.0, False)
    assert R.fresh_bar(sig, _b(15, 102, 103, 99, 100), 15.0, False) == []                                 # in a 10★ trade: no new one


def test_fresh_bar_entry_on_a_close_above_the_red_high_not_a_touch():
    sig = {"run": [], "setup": {"t": "2026-12-21 09:24", "high": 108, "low": 101, "run": [], "adx": 15.0, "vol_x": 2.0}}
    assert R.fresh_bar(sig, bar(9, 27, 104, 110, 103, 107.5), 15.0, True) == [] and sig["setup"]           # high 110 touched, close 107.5
    ev = R.fresh_bar(sig, bar(9, 30, 107.5, 109, 107, 108.5), 15.0, True)
    assert ev[0]["ev"] == "entry" and ev[0]["close"] == 108.5 and sig["setup"] is None


def test_fresh_bar_a_red_close_cancels_and_nothing_after_1500():
    s = {"t": "2026-12-21 09:24", "high": 108, "low": 101, "run": [], "adx": 15.0}
    sig = {"run": [], "setup": dict(s)}
    assert R.fresh_bar(sig, bar(9, 27, 106, 107, 102, 103), 15.0, True)[0]["ev"] == "cancel" and sig["setup"] is None
    sig = {"run": [], "pending": dict(s)}
    assert R.fresh_bar(sig, bar(9, 27, 106, 107, 102, 103), 15.0, True)[0]["ev"] == "cancel" and sig["pending"] is None
    sig = {"run": [], "setup": dict(s)}
    assert R.fresh_bar(sig, bar(15, 0, 104, 110, 103, 109), 15.0, True)[0]["ev"] == "late"                 # ends 15:03
    sig = {"run": [], "setup": dict(s)}
    assert R.fresh_bar(sig, bar(15, 0, 104, 106, 103, 105), 15.0, True)[0]["ev"] == "expired" and sig["setup"] is None
    sig = {"run": []}
    for m in (48, 51, 54):
        R.fresh_bar(sig, bar(14, m, 100, 103, 99, 102), 15.0, True)
    assert R.fresh_bar(sig, bar(14, 57, 102, 103, 99, 100), 15.0, True)[0]["ev"] == "candidate"          # the red ends 15:00: still a setup
    sig = {"run": []}
    for m in (51, 54, 57):
        R.fresh_bar(sig, bar(14, m, 100, 103, 99, 102), 15.0, True)
    assert R.fresh_bar(sig, bar(15, 0, 102, 103, 99, 100), 15.0, True) == []                              # ends 15:03: no setup


def test_merge_index_takes_the_api_before_the_ticks_and_the_ticks_after():
    api = {T(9, 15): (1, 2, 0, 1.5), T(9, 18): (1.5, 3, 1, 2.5)}
    live = [bar(9, 18, 9, 9, 9, 9), bar(9, 21, 7, 8, 6, 7)]
    got = R.merge_index(api, live, T(9, 18))
    assert [b["t"] for b in got] == [T(9, 15), T(9, 18), T(9, 21)] and got[1]["open"] == 9 and got[0]["close"] == 1.5
    got = R.merge_index(api, live, T(9, 21))
    assert got[1]["open"] == 1.5 and got[2]["open"] == 7                     # the API's 09:18 is kept; 09:21 only the ticks have


# a day of NIFTY 3-minute candles: 20 dojis 09:15-10:12, three greens, the red 10:24 (high 26128, low 26112), a touch, the close above, a dip
FRESH_DAY = [(9, 15 + 3 * k, 26100, 26102, 26098, 26100) for k in range(15)] + [(10, 3 * k, 26100, 26102, 26098, 26100) for k in range(5)] + [
    (10, 15, 26100, 26110, 26099, 26108), (10, 18, 26108, 26118, 26106, 26116), (10, 21, 26116, 26126, 26114, 26124),
    (10, 24, 26124, 26128, 26112, 26115), (10, 27, 26115, 26130, 26113, 26127), (10, 30, 26127, 26140, 26126, 26138),
    (10, 33, 26138, 26140, 26113, 26114)]
FUT = {"symbol": "NIFTY29DEC26FUT", "token": "FUT1", "expiry": "2026-12-29", "lot_size": 65}


def _minutes(candles, first=T(9, 14)):
    out = [(first, 26100, 26100, 26100, 26100)] if first else []           # a pre-open minute: the ticks hold the day from 09:15
    for h, m, o, hi, lo, c in candles:
        t = T(h, m)
        out += [(t, o, hi, lo, c), (t + dt.timedelta(minutes=1), c, c, c, c), (t + dt.timedelta(minutes=2), c, c, c, c)]
    return out


class FreshRunner(R.Runner):
    def __init__(self, minutes):
        super().__init__(engine=NS(feed=NS(builder=NS(minutes=lambda tok: list(minutes) if tok == R.TOKEN else []), latest={})))
        self.prices, self.asked = {}, []
        self.calls = {"day": DAY.isoformat(), "at": _time.monotonic() + 1e6, "expiry": "2026-12-22", "lot": 65,
                      "strikes": {float(k): {"token": f"C{k}", "symbol": f"NIFTY22DEC26{k}CE"} for k in range(25_900, 26_350, 50)}}

    def ltp(self, token=R.TOKEN):
        return self.prices.get(str(token))

    def pin(self, token):
        pass

    def _fx_fetch(self, fx, idx, vol):                                       # the candle API is not asked in a test: the asks are kept
        if idx or vol:
            self.asked.append((idx, vol))


def _fresh(monkeypatch, candles=FRESH_DAY, greens_vol=200.0, fut=FUT, first=T(9, 14)):
    from app import channel_break
    monkeypatch.setattr(channel_break, "future_contract", lambda today: fut)
    monkeypatch.setattr(R, "adx_series", lambda bars, n=14: [15.0] * len(bars))       # the trend is only starting: ADX(14) 15
    r, st = FreshRunner(_minutes(candles, first)), {"users": {}}
    fx = r._fx_for(DAY)
    fx["idx"] = {dt.datetime(2026, 12, 18, 15, 0) + dt.timedelta(minutes=3 * k): (26100, 26102, 26098, 26100) for k in range(10)}
    fx["vol"] = {T(h, m): (greens_vol if (h, m) in ((10, 15), (10, 18), (10, 21)) else 100.0) for h, m, *_ in candles}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    return r, st, fx, R.book(st, "u1", R.FRESH)


def _poll(r, st, t, nifty):
    r.prices[R.TOKEN] = nifty
    return r.fresh_tick(st, t)


def _until(r, st, h, m, nifty=26105.0):
    """A poll a second after each candle closes, from 09:18 to h:m."""
    t = T(9, 18, 1)
    while t <= T(h, m, 1):
        _poll(r, st, t, nifty)
        t += dt.timedelta(minutes=3)


def test_10_star_full_trade_buy_on_the_close_above_out_below_the_10_ema(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    _until(r, st, 10, 27)                                                    # the red 10:24 closes at 10:27
    sig = st["signals"]["10"]
    s = sig["setup"]
    assert (s["t"], s["high"], s["low"], s["adx"], s["vol_x"]) == ("2026-12-21 10:24", 26128, 26112, 15.0, 2.0) and sig["pending"] is None
    assert any("10★ setup armed" in n["msg"] for n in sig["log"]) and r.asked == []
    _poll(r, st, T(10, 30, 1), 26127)                                       # 10:27 traded 26130 but closed 26127: a touch is not an entry
    assert b["position"] is None and sig["setup"]
    r.prices["C26150"] = 80.0
    _poll(r, st, T(10, 33, 1), 26138)                                       # 10:30 closed 26138 above 26128: BUY the call nearest NIFTY
    p = b["position"]
    assert (p["basis"], p["strike"], p["symbol"], p["entry"], p["stop"], p["nifty_entry"], p["bar"]) == (
        "fresh", 26150.0, "NIFTY22DEC2626150CE", 80.0, 26112, 26138, "2026-12-21 10:30")
    z = R.sizing(10_000_000, 1.0, 26138, 26112, 65, 80.0)                  # 1% of Rs 1 crore / (0.5 x 26 NIFTY points x 65)
    assert p["lots"] == z["lots"] == 118 and p["qty"] == 118 * 65 and p["target"] is None and sig["setup"] is None
    r.prices["C26150"] = 76.5
    _poll(r, st, T(10, 34, 30), 26113)                                       # above the red low: still in
    assert b["position"] is not None
    _poll(r, st, T(10, 36, 1), 26114)                                       # 10:33 closed 26114, below its 10 EMA (26116.44): out now
    t = b["trades"][0]
    assert b["position"] is None and (t["why"], t["exit"], t["pnl"]) == ("EMA10", 76.5, round((76.5 - 80.0) * 118 * 65, 2))
    assert any("below the 10 EMA" in n["msg"] for n in b["log"])


def test_10_star_stop_when_nifty_trades_below_the_red_low(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    _until(r, st, 10, 30)
    r.prices["C26150"] = 80.0
    _poll(r, st, T(10, 33, 1), 26138)
    assert b["position"]
    r.prices["C26150"] = 71.0
    _poll(r, st, T(10, 34, 10), 26111.5)
    assert b["position"] is None and b["trades"][0]["why"] == "STOP" and b["trades"][0]["exit"] == 71.0


def test_10_star_needs_the_rally_volume_1_5x(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch, greens_vol=120.0)
    _until(r, st, 10, 33)
    sig = st["signals"]["10"]
    assert sig["setup"] is None and b["position"] is None
    assert any(n["msg"] == "red 10:24 is not 10★: rally volume 1.20x, below 1.5x" for n in sig["log"])


def test_10_star_asks_the_future_volume_ahead_and_judges_it_when_it_comes(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    late = {t: fx["vol"].pop(t) for t in (T(10, 18), T(10, 21))}
    _until(r, st, 10, 24)
    assert r.asked and r.asked[-1] == (False, True) and r._fx["want_vol"] == T(10, 21)       # a 3+ green run: asked before the red closes
    _poll(r, st, T(10, 27, 1), 26115)
    sig = st["signals"]["10"]
    assert sig["pending"]["t"] == "2026-12-21 10:24" and sig["setup"] is None
    n = len(r.asked)
    _poll(r, st, T(10, 27, 5), 26115)                                       # nothing new: no work, the ask comes from the top of the poll
    assert sig["pending"] and len(r.asked) == n + 1
    fx["vol"].update(late)                                                  # the future's candles came in
    _poll(r, st, T(10, 28), 26115)
    assert sig["pending"] is None and sig["setup"]["vol_x"] == 2.0


def test_10_star_a_candidate_whose_volume_is_not_in_by_the_next_close_is_dropped(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    del fx["vol"][T(10, 21)]
    _until(r, st, 10, 27)
    sig = st["signals"]["10"]
    assert sig["pending"]
    _poll(r, st, T(10, 30, 1), 26127)
    assert sig["pending"] is None and sig["setup"] is None
    assert any("dropped: the future's volume was not read before the next candle closed" in n["msg"] for n in sig["log"])


def test_10_star_without_a_future_contract_no_candidate_is_taken(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch, fut=None)
    _until(r, st, 10, 27)
    sig = st["signals"]["10"]
    assert sig["pending"] is None and sig["setup"] is None
    assert any("dropped: no NIFTY future contract to read the volume from" in n["msg"] for n in sig["log"])


def test_10_star_poll_is_light_between_candle_closes(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    n = {"bars": 0}
    real = r._fresh_bars
    monkeypatch.setattr(r, "_fresh_bars", lambda *a: n.__setitem__("bars", n["bars"] + 1) or real(*a))
    _until(r, st, 10, 21)
    k = n["bars"]
    for s in (2, 10, 30, 59, 119, 178):
        assert _poll(r, st, T(10, 21, 1) + dt.timedelta(seconds=s), 26120) is False
    assert n["bars"] == k                                                   # the candles are worked out again only when one closes
    _poll(r, st, T(10, 24, 1), 26120)
    assert n["bars"] == k + 1


def test_10_star_after_a_restart_the_run_counts_again_and_a_waiting_setup_is_dropped(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    st["signals"] = {"10": {"day": DAY.isoformat(), "run": [], "pending": None, "last_bar": "2026-12-21 10:24", "log": [],
                            "setup": {"t": "2026-12-21 10:24", "high": 26128, "low": 26112, "run": [], "adx": 15.0, "vol_x": 2.0}}}
    assert _poll(r, st, T(10, 30, 1), 26127) is True                        # the first look of this (new) runner
    sig = st["signals"]["10"]
    assert sig["setup"] is None and sig["last_bar"] == "2026-12-21 10:27" and sig["run"] == ["2026-12-21 10:27"]
    assert "not carried over the app restart" in sig["log"][0]["msg"]
    r.prices["C26150"] = 80.0
    _poll(r, st, T(10, 33, 1), 26138)
    assert b["position"] is None                                            # no setup: the close above is not an entry


def test_10_star_waits_for_the_candle_api_to_cover_the_time_the_app_was_down(monkeypatch):
    day = [c for c in FRESH_DAY if (c[0], c[1]) >= (10, 15)]
    r, st, fx, b = _fresh(monkeypatch, candles=day, first=None)
    r.engine.feed.builder.minutes = lambda tok: [m for m in _minutes(day, None) if m[0] >= T(10, 16)]   # up at 10:16:30
    fx["idx"].update({T(9, 15) + dt.timedelta(minutes=3 * k): (26100, 26102, 26098, 26100) for k in range(20)})   # the API: up to 10:12
    assert r._live_from(fx, DAY) == T(10, 18)                               # 10:16 may have begun before the app: whole from 10:18
    _poll(r, st, T(10, 17, 0), 26110)
    assert "looked" not in fx and r.asked == []                             # 10:15 is not closed yet: nothing to ask
    _poll(r, st, T(10, 18, 2), 26110)
    assert "looked" not in fx and r.asked[-1] == (True, False)              # the 10:15 candle is asked from the candle API
    fx["idx"][T(10, 15)] = (26100, 26110, 26099, 26108)
    assert _poll(r, st, T(10, 18, 20), 26110) is True and fx["looked"]
    sig = st["signals"]["10"]
    assert sig["last_bar"] == "2026-12-21 10:15" and sig["run"] == ["2026-12-21 10:15"]


def test_10_star_out_at_1515_and_an_exit_waits_for_a_call_price(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    b["position"] = {"id": "x", "entered": "2026-12-21 14:00:00", "basis": "fresh", "bar": "2026-12-21 13:57", "nifty_entry": 26138, "stop": 26000,
                     "target": None, "r_pts": 138, "level": 0, "lock": None, "next": "10 EMA", "red": {}, "strike": 26150.0, "token": "C26150",
                     "symbol": "NIFTY22DEC2626150CE", "expiry": "2026-12-22", "entry": 80.0, "lots": 10, "lot_size": 65, "qty": 650,
                     "risk_rs": 0, "premium_rs": 52_000, "cash_capped": False}
    _poll(r, st, T(15, 15, 0), 26150)
    assert b["position"]["exit_due"] == "15:15" and "waits for a live price" in b["log"][0]["msg"]
    r.prices["C26150"] = 90.0
    _poll(r, st, T(15, 15, 2), 26150)
    assert b["position"] is None and b["trades"][0]["why"] == "15:15" and b["trades"][0]["pnl"] == 6500.0


def test_fx_fetch_reads_the_index_candles_and_the_future_volume_in_the_background():
    import pandas as pd
    idx = pd.DatetimeIndex([dt.datetime(2026, 12, 21, 9, 15), dt.datetime(2026, 12, 21, 9, 18)]).tz_localize("Asia/Kolkata")
    df = pd.DataFrame({"open": [1, 2], "high": [3, 4], "low": [0.5, 1], "close": [2, 3], "volume": [1000, 2000]}, index=idx)
    asked = []

    async def _candles(exch, tok, interval, days):
        asked.append((exch, tok, interval, days))
        return df

    r = R.Runner(NS(feed=None, _candles=_candles))
    fx = {"day": DAY, "fut": FUT, "idx": {}, "vol": {}, "idx_try": -1e9, "vol_try": -1e9, "task": None}

    async def main():
        r._fx_fetch(fx, True, True)
        await fx["task"]
        r._fx_fetch(fx, True, True)                                         # asked again within FRESH_RETRY: not sent
        assert fx["task"].done()

    asyncio.run(main())
    assert asked == [("NSE", R.TOKEN, "THREE_MINUTE", 5), ("NFO", "FUT1", "THREE_MINUTE", 5)]
    assert fx["idx"] == {T(9, 15): (1.0, 3.0, 0.5, 2.0), T(9, 18): (2.0, 4.0, 1.0, 3.0)}
    assert fx["vol"] == {T(9, 15): 1000.0, T(9, 18): 2000.0}


def test_fx_fetch_a_refused_index_request_still_asks_the_future():
    async def _candles(exch, tok, interval, days):
        if exch == "NSE":
            raise RuntimeError("HTTP 403")
        return None

    r = R.Runner(NS(feed=None, _candles=_candles))
    fx = {"day": DAY, "fut": FUT, "idx": {}, "vol": {}, "idx_try": -1e9, "vol_try": -1e9, "task": None}

    async def main():
        r._fx_fetch(fx, True, True)
        await fx["task"]

    asyncio.run(main())
    assert fx["why"] == "NIFTY candles not read: HTTP 403" and fx["idx"] == {} and fx["vol_try"] > 0


def test_10_star_lines_and_its_row_on_the_page(monkeypatch):
    r, st, fx, b = _fresh(monkeypatch)
    _until(r, st, 10, 27)
    sig = R.signal_of(st, R.FRESH)
    lines = R.fresh_nifty_lines(sig, b, r, DAY)
    assert [(x["price"], x["title"]) for x in lines[:2]] == [(26128, "BUY on a close above"), (26112, "SL")]
    assert lines[2]["title"] == "10 EMA" and lines[2]["price"] == fx["ema"]
    row = R.compare(st, "u1", r, DAY)["rows"][-1]
    assert row["tf"] == R.FRESH and row["greens"] == 0 and row["setup"] == {"t": "2026-12-21 10:24", "high": 26128, "low": 26112}
    assert row["fresh"]["vol_x"] == 2.0 and row["fresh"]["red_adx"] == 15.0 and row["fresh"]["adx"] == 15.0 and row["fresh"]["log"]
    r.prices["C26150"] = 80.0
    _poll(r, st, T(10, 30, 1), 26127)
    _poll(r, st, T(10, 33, 1), 26138)
    lines = R.fresh_nifty_lines(sig, b, r, DAY)
    assert [(x["price"], x["title"]) for x in lines] == [(26138, "BUY 118 lots (NIFTY then)"), (26112, "SL (red low)"), (fx["ema"], "10 EMA (exit below)")]
    assert R.fresh_call_lines(b) == [{"price": 80.0, "title": "BUY 118 lots (7670)", "color": "#2563eb"},
                                     {"price": 67.0, "title": "SL ~ (NIFTY red low)", "color": "#d02d3c"}]      # 80 - 0.5 x 26
    assert R.fresh_call_lines({"position": None}) == []


# ---- the candles of the old books, built without a datetime per minute and once per completed candle (24 Dec 2026): the same candles
def _old_tf_bars(minutes, day, now, tf):
    out = {}
    for m in minutes:
        t = m[0].replace(tzinfo=None) if m[0].tzinfo else m[0]
        if t.date() != day or not (R.SESSION_OPEN <= t.time() < R.SESSION_CLOSE):
            continue
        k = (t.hour * 60 + t.minute - (9 * 60 + 15)) // tf
        start = dt.datetime.combine(day, R.SESSION_OPEN) + dt.timedelta(minutes=tf * k)
        b = out.get(start)
        if b is None:
            out[start] = {"t": start, "open": m[1], "high": m[2], "low": m[3], "close": m[4]}
        else:
            b["high"], b["low"], b["close"] = max(b["high"], m[2]), min(b["low"], m[3]), m[4]
    now = now.replace(tzinfo=None) if now.tzinfo else now
    return [b for s, b in sorted(out.items()) if s + dt.timedelta(minutes=tf) <= now]


def _old_candles(minutes, day, tf):
    import calendar
    out = {}
    for m in minutes:
        t = m[0].replace(tzinfo=None) if m[0].tzinfo else m[0]
        if t.date() != day or not (R.SESSION_OPEN <= t.time() < R.SESSION_CLOSE):
            continue
        k = (t.hour * 60 + t.minute - (9 * 60 + 15)) // tf
        start = dt.datetime.combine(day, R.SESSION_OPEN) + dt.timedelta(minutes=tf * k)
        b = out.get(start)
        if b is None:
            out[start] = [m[1], m[2], m[3], m[4]]
        else:
            b[1], b[2], b[3] = max(b[1], m[2]), min(b[2], m[3]), m[4]
    return [{"time": calendar.timegm(s.timetuple()), "open": b[0], "high": b[1], "low": b[2], "close": b[3]} for s, b in sorted(out.items())]


def _days_of_minutes(seed, tz):
    import random
    rnd, out, px = random.Random(seed), [], 25_000.0
    for d in (dt.date(2026, 12, 18), dt.date(2026, 12, 21), dt.date(2026, 12, 22)):
        t = dt.datetime.combine(d, dt.time(9, 7))                            # a few pre-open minutes and up to 15:35
        while t < dt.datetime.combine(d, dt.time(15, 35)):
            if rnd.random() > 0.05:                                          # a minute with no tick now and then
                o = px
                px += rnd.uniform(-5, 5)
                out.append(((t.replace(tzinfo=tz) if tz else t), o, max(o, px) + rnd.uniform(0, 2), min(o, px) - rnd.uniform(0, 2), px))
            t += dt.timedelta(minutes=1)
    return out


def test_tf_bars_and_chart_candles_are_the_same_as_before_on_several_days_of_minutes():
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    for seed, tz in ((1, None), (2, ist)):
        mins = _days_of_minutes(seed, tz)
        for tf in (1, 3, 5, 15):
            for now in (T(9, 14), T(9, 18), T(11, 7, 59), T(11, 9, 0), T(15, 29, 30), T(16, 0)):
                assert R.tf_bars(mins, DAY, now, tf) == _old_tf_bars(mins, DAY, now, tf), (seed, tf, now)
            assert R.candles(mins, DAY, tf) == _old_candles(mins, DAY, tf)
        assert R.tf_bars(mins, dt.date(2026, 12, 19), T(12, 0), 3) == [] and R.candles(mins, dt.date(2026, 12, 23), 3) == []


def test_bars_of_builds_the_candles_once_per_completed_candle():
    mins = _days_of_minutes(3, None)
    calls = []
    r = R.Runner(NS(feed=NS(builder=NS(minutes=lambda tok: calls.append(tok) or mins))))
    a = r.bars_of("111", T(10, 33, 1), 3)
    assert a == R.tf_bars(mins, DAY, T(10, 33, 1), 3) and a[-1]["t"] == T(10, 30) and len(calls) == 1
    assert r.bars_of("111", T(10, 35, 59), 3) is a and len(calls) == 1               # the same candles until the next one completes
    b = r.bars_of("111", T(10, 36, 0), 3)
    assert b[-1]["t"] == T(10, 33) and len(calls) == 2
    assert r.bars_of("111", T(10, 36, 0), 5)[-1]["t"] == T(10, 30) and len(calls) == 3   # each candle size on its own
    short = [m for m in mins if m[0] < T(10, 33)]                                     # the newest candle has no minute yet
    r2 = R.Runner(NS(feed=NS(builder=NS(minutes=lambda tok: calls.append(tok) or short))))
    n = len(calls)
    assert r2.bars_of("111", T(10, 36, 1), 3)[-1]["t"] == T(10, 30)
    r2.bars_of("111", T(10, 36, 2), 3)
    assert len(calls) == n + 2                                                        # not kept: built again on every poll, as before


def test_fx_fetch_clears_an_earlier_refusal_once_the_candles_are_read():
    import pandas as pd
    idx = pd.DatetimeIndex([dt.datetime(2026, 12, 21, 9, 15)]).tz_localize("Asia/Kolkata")
    df = pd.DataFrame({"open": [1], "high": [2], "low": [0.5], "close": [1.5], "volume": [10]}, index=idx)

    async def _candles(exch, tok, interval, days):
        return df

    r = R.Runner(NS(feed=None, _candles=_candles))
    fx = {"day": DAY, "fut": FUT, "idx": {}, "vol": {}, "idx_try": -1e9, "vol_try": -1e9, "task": None, "why": "NIFTY candles not read: HTTP 403"}

    async def main():
        r._fx_fetch(fx, True, False)
        await fx["task"]

    asyncio.run(main())
    assert fx["why"] is None and fx["idx"]


def test_stopped_books_take_no_entry():
    assert R.RUNNING == ()
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 100, 104, 99, 103), bar(9, 18, 103, 110, 102, 109), bar(9, 21, 109, 110, 100, 105)]
    run(r, st, T(9, 24, 1), 105, bars)
    run(r, st, T(9, 25), 110.5)                                             # would be an entry on the old books
    assert u["position"] is None and u["trades"] == []
