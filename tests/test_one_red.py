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


def run(r, st, now, nifty, bars=()):
    r.prices[R.TOKEN] = nifty
    return asyncio.run(r.step(st, now, nifty, list(bars)))


def test_full_trade_setup_entry_target():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    bars = [bar(9, 15, 26000, 26040, 25990, 26030), bar(9, 18, 26030, 26080, 26020, 26070), bar(9, 21, 26070, 26100, 26050, 26060)]
    run(r, st, T(9, 24, 1), 26060, bars)
    assert st["signal"]["setup"]["high"] == 26100 and u["position"] is None
    r.prices["111"] = 120.0
    run(r, st, T(9, 25), 26101)                                             # breaks the red high 26100 -> BUY the ATM call
    p = u["position"]
    assert p["symbol"] == "NIFTY22DEC2626100CE" and p["entry"] == 120.0 and p["stop"] == 26050
    assert p["lots"] == R.sizing(10_000_000, 1.0, 26101, 26050, 65, 120.0)["lots"] and p["target"] == 26101 + 76.5 and p["r_pts"] == 51
    r.prices["111"] = 170.0
    run(r, st, T(9, 40), 26205)                                             # 1:1.5 (26177.5) and 1:2 (26203) reached -> stop 26203, next 1:3 26254
    assert u["position"]["level"] == 2 and u["position"]["stop"] == 26203 and u["position"]["target"] == 26254
    assert (u["position"]["lock"], u["position"]["next"]) == ("1:2", "1:3")
    r.prices["111"] = 160.0
    run(r, st, T(9, 45), 26220)                                             # above the stop: held
    assert u["position"] is not None
    run(r, st, T(9, 46), 26202)                                             # back through 26203: out, 1:2 locked
    assert u["position"] is None and u["trades"][0]["why"] == "TRAIL 1:2" and u["trades"][0]["pnl"] == 40.0 * p["qty"]


def test_trail_ladder_starts_at_one_and_a_half_r():
    p = {"nifty_entry": 100.0, "r_pts": 10.0, "level": 0, "stop": 90.0}
    assert R.trail(p, 114.9) == [] and p["stop"] == 90.0 and p["target"] == 115.0 and p["next"] == "1:1.5"
    assert R.trail(p, 115.0) == [1] and p["stop"] == 115.0 and p["target"] == 120.0 and p["lock"] == "1:1.5"
    assert R.trail(p, 135.0) == [2, 3] and p["stop"] == 130.0 and p["target"] == 140.0 and (p["lock"], p["next"]) == ("1:3", "1:4")


def test_stop_exit_waits_for_a_call_price_and_closes_at_1515():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    u["enabled"] = True
    st["signal"] = {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 26100, "low": 26050}, "last_bar": "2026-12-21 10:00"}
    r.prices["111"] = 100.0
    run(r, st, T(10, 5), 26101)
    assert u["position"] is not None
    r.prices.pop("111")
    run(r, st, T(10, 30), 26040)                                            # stop hit, no call price yet
    assert u["position"]["exit_due"] == "STOP"
    r.prices["111"] = 70.0
    run(r, st, T(10, 31), 26080)                                            # NIFTY back up: the due stop still exits
    assert u["position"] is None and u["trades"][0]["why"] == "STOP" and u["trades"][0]["exit"] == 70.0


def test_switched_off_user_gets_no_entry_and_no_entry_after_1500():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    st["signal"] = {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 26100, "low": 26050}, "last_bar": "2026-12-21 10:00"}
    run(r, st, T(10, 5), 26101)
    assert u["position"] is None and st["signal"]["setup"] is None
    u["enabled"] = True
    st["signal"]["setup"] = {"t": "2026-12-21 14:57", "high": 26100, "low": 26050}
    run(r, st, T(15, 1), 26101)
    assert u["position"] is None and st["signal"]["setup"] is None


def test_view_shows_the_lots_the_moment_a_setup_forms():
    r, st = FakeRunner(), {"users": {}}
    u = R.user_state(st, "u1")
    st["signal"] = {"day": DAY.isoformat(), "greens": 0, "setup": {"t": "2026-12-21 10:00", "high": 26100, "low": 26050}}
    r.atm_now = dict(r.call)
    v = R.view(st, u, r, DAY)
    assert v["setup"]["lots"] == R.sizing(10_000_000, 1.0, 26100, 26050, 65, 120.0)["lots"] and v["setup"]["call"]["strike"] == 26100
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


def test_nifty_lines_for_a_setup_and_for_a_trade():
    st = {"users": {}, "signal": {"day": DAY.isoformat(), "setup": {"t": "2026-12-21 10:00", "high": 26100, "low": 26050}}}
    u = R.user_state(st, "u1")
    assert [(x["title"], x["price"]) for x in R.nifty_lines(st, u, DAY)] == [("BUY above", 26100), ("SL", 26050), ("1:1.5", 26175)]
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
    u = {"position": {"entry": 136.55, "nifty_entry": 25746.65, "stop": 25714.15, "target": 25795.4, "level": 0, "lots": 94, "qty": 6110}}
    got = [(x["title"], x["price"]) for x in R.call_lines({}, u, 146.0, DAY)]
    assert got == [("BUY 94 lots (6110)", 136.55), ("SL ~", 120.3), ("1:1.5 ~", 160.93)]
    st = {"signal": {"day": DAY.isoformat(), "setup": {"high": 26100.0, "low": 26050.0}}}
    assert [x["price"] for x in R.call_lines(st, {}, 150.0, DAY)] == [150.0, 125.0, 187.5]
