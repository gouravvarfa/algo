"""One Red (owner, 17-18 Dec 2026): NIFTY 3-minute setups, ATM call paper trades. Candles and prices are synthetic fixtures."""
import asyncio
import datetime as dt

from app import one_red as R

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
    r3, r5, r15 = out["rows"]
    assert (r3["tf"], r3["count"], r3["wins"], r3["gross"]) == (3, 1, 1, 6500.0) and r5["count"] == 0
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
