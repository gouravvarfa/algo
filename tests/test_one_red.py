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
    assert z["target"] == 26_150 and not z["cash_capped"]


def test_sizing_never_more_than_the_capital_pays_for():
    z = R.sizing(1_000_000, 1.0, 26_005, 26_000, 65, 300.0)           # tiny stop: by risk 61 lots, the cash pays for 51
    assert z["lots"] == 51 and z["cash_capped"]


def test_setup_needs_two_greens_then_a_red_and_a_second_red_cancels():
    sig = {}
    assert R.on_bar(sig, bar(9, 15, 100, 105, 99, 104), True) is None
    assert R.on_bar(sig, bar(9, 18, 104, 108, 103, 107), True) is None
    assert R.on_bar(sig, bar(9, 21, 107, 109, 105, 106), True) == "setup"
    assert sig["setup"] == {"t": "2026-12-21 09:21", "high": 109, "low": 105}
    assert R.on_bar(sig, bar(9, 24, 106, 107, 104, 106.5), True) is None      # green, low broken: still alive
    assert R.on_bar(sig, bar(9, 27, 106.5, 107, 103, 104), True) == "cancel"
    assert sig["setup"] is None


def test_one_green_is_not_enough_and_a_doji_does_not_break_the_run():
    sig = {}
    R.on_bar(sig, bar(9, 15, 100, 105, 99, 104), True)
    assert R.on_bar(sig, bar(9, 18, 104, 106, 103, 103), True) is None        # red after one green
    R.on_bar(sig, bar(9, 21, 103, 105, 102, 104), True)
    R.on_bar(sig, bar(9, 24, 104, 105, 103, 104), True)                       # doji
    R.on_bar(sig, bar(9, 27, 104, 106, 103, 105), True)
    assert R.on_bar(sig, bar(9, 30, 105, 106, 104, 104.5), True) == "setup"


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
    assert p["lots"] == R.sizing(10_000_000, 1.0, 26101, 26050, 65, 120.0)["lots"] and p["target"] == 26101 + 2 * 51
    r.prices["111"] = 170.0
    run(r, st, T(9, 40), 26205)
    assert u["position"] is None and u["trades"][0]["why"] == "TARGET" and u["trades"][0]["pnl"] == 50.0 * p["qty"]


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
