"""One Red Stocks (owner, 19 Dec 2026): live-picked bullish F&O stocks, One Red on the stock future, Sahi and Angel One kept apart. Synthetic data."""
import datetime as dt
from types import SimpleNamespace

from app import red_stocks as S

DAY = dt.date(2026, 12, 21)
T = lambda h, m: dt.datetime(2026, 12, 21, h, m)


def test_group_bars_build_15m_and_1h_from_0915_with_volume():
    rows = [(T(9, 15) + dt.timedelta(minutes=5 * i), 100 + i, 101 + i, 99 + i, 100.5 + i, 10.0) for i in range(14)]   # 09:15 .. 10:20
    b15 = S.group_bars(rows, 15)
    assert [b[0] for b in b15][:2] == [T(9, 15), T(9, 30)] and b15[0][1:] == (100, 103, 99, 102.5, 30.0)
    b60 = S.group_bars(rows, 60)
    assert [b[0] for b in b60] == [T(9, 15), T(10, 15)] and b60[0][5] == 120.0 and b60[1][5] == 20.0


def test_weekly_and_monthly_closes_take_the_live_price_as_the_current_period():
    daily = [(dt.date(2026, 12, 14) + dt.timedelta(days=i), 100.0 + i) for i in range(5)]          # Mon 14 .. Fri 18 Dec
    wk = S.period_last(daily, "W")
    assert [c for _, c in wk] == [104.0]
    assert S.with_today(wk, DAY, "W", 110.0) == [104.0, 110.0]                                    # Mon 21 Dec: a new week
    mo = S.period_last(daily, "M")
    assert S.with_today(mo, DAY, "M", 110.0) == [110.0]                                           # same month: replaced


def hist(rising=True, vol=1000.0):
    daily = [(dt.date(2024, 1, 1) + dt.timedelta(days=i), 100.0 + (i if rising else -i) * 0.5) for i in range(700)]
    return S.history(daily, max(c for _, c in daily), [vol] * 30)


def test_evaluate_a_strong_stock_near_its_high_with_a_volume_shock():
    h = hist()
    top = h["ath"]
    past = []
    for k, d in enumerate((16, 17, 18)):                                     # three earlier sessions, rising, 75 five-minute candles each
        for i in range(75):
            x = top - 20 + k * 5 + i * 0.06
            past.append((dt.datetime(2026, 12, d, 9, 15) + dt.timedelta(minutes=5 * i), x, x + 0.1, x - 0.05, x + 0.05, 50.0))
    h["bars5"] = past + [(T(9, 15) + dt.timedelta(minutes=5 * i), top - 5 + i * 0.1, top - 4.9 + i * 0.1, top - 5.1 + i * 0.1, top - 4.95 + i * 0.1, 200.0)
                         for i in range(12)]
    r = S.evaluate(h, top - 3.8, T(10, 15))
    assert r["rsi_d"] > 60 and r["rsi_w"] > 60 and r["rsi_m"] > 60 and r["rsi_15"] > 60 and r["rsi_1h"] > 60 and r["big_ok"]
    assert r["ath_gap"] == round(3.8 / top * 100, 2) and r["ath_ok"]
    # 12 x 200 shares today by 10:15 (60 of 375 minutes) against an average day of 1,000: 2,400 / 160 = 15x
    assert r["vol_x"] == 15.0 and r["vol_ok"] and r["live"]


def test_evaluate_a_falling_stock_is_not_live():
    h = hist(rising=False)
    r = S.evaluate(h, 10.0, T(10, 15))
    assert not r["big_ok"] and not r["live"]


def test_size_future_by_risk_and_margin():
    z = S.size_future(10_000_000, 1.0, 1800.0, 1790.0, 350)       # Rs 1 lakh / (10 x 350) = 28 lots; margin 20% x 1800 x 350 = 1.26 L a lot
    assert z["lots"] == 15 and z["margin_capped"]                  # capital / 5 = 20 L of margin -> 15 lots
    z = S.size_future(10_000_000, 1.0, 1800.0, 1750.0, 350)       # 50 pts: 5 lots by risk
    assert z["lots"] == 5 and not z["margin_capped"] and z["target"] == 1875.0


def test_est_costs_of_a_stock_future_round_trip():
    c = S.est_costs(1800.0, 1820.0, 350)
    b, s = 1800 * 350, 1820 * 350
    ex, sebi = 0.0000173 * (b + s), 0.000001 * (b + s)
    assert c["charges"] == round(0.0002 * s + ex + sebi + 0.00002 * b + 40 + 0.18 * (40 + ex + sebi), 2)
    assert c["slippage"] == round(0.0002 * (b + s), 2)


def test_pick_contract_skips_the_one_expiring_today():
    cs = [{"token": "1", "symbol": "A30DEC26FUT", "expiry": "2026-12-29", "lot": 100}, {"token": "2", "symbol": "A27JAN27FUT", "expiry": "2027-01-26", "lot": 100}]
    assert S.pick_contract(cs, DAY)["token"] == "1"
    assert S.pick_contract(cs, dt.date(2026, 12, 29))["token"] == "2"


# ---- the trading step with a fake source
class FakeFeed:
    def __init__(self):
        self.prices, self.mins = {}, {}
        self.latest = self
        self.builder = SimpleNamespace(minutes=lambda tok: self.mins.get(tok, []))
        self.subs = []

    def subscribe_many(self, exch, toks):
        self.subs += [(exch, t) for t in toks]

    def get(self, tok):
        return SimpleNamespace(ltp=self.prices[tok]) if tok in self.prices else None


def pipe_with(name, live=True, rsi5=41.0):
    feed = FakeFeed()
    p = S.Pipe(name, lambda: SimpleNamespace(feed=feed))
    p.contracts = {"SUNPHARMA": {"eq": "E1", "fut": "F1", "fut_symbol": "SUNPHARMA30DEC26FUT", "lot": 350, "expiry": "2026-12-29"}}
    p.rows = {"SUNPHARMA": {"live": live, "rsi5_ok": S.rsi5_in_zone(rsi5), "rsi_5": rsi5}}
    return p, feed


def minutes(bars):
    """5-minute (start, o, h, l, c) -> 1-minute rows (all five minutes the same candle shape)."""
    out = []
    for t, o, h, l, c in bars:
        for i in range(5):
            out.append((t + dt.timedelta(minutes=i), o if i == 0 else c, h, l, c))
    return out


def runner(monkeypatch, sources):
    r = S.Runner(SimpleNamespace(sahi=None, angel=None))
    monkeypatch.setattr(S.Runner, "source_of", staticmethod(lambda uid: sources[uid]))
    return r


def test_setup_entry_and_stop_on_the_future_only_for_people_on_that_source(monkeypatch):
    r = runner(monkeypatch, {"sahi_user": "sahi", "angel_user": "angel"})
    st = {"users": {}}
    for uid in ("sahi_user", "angel_user"):
        S.user_state(st, uid)["enabled"] = True
    pipe, feed = pipe_with("sahi")
    feed.mins["F1"] = minutes([(T(9, 15), 1800, 1806, 1799, 1805), (T(9, 20), 1805, 1810, 1801, 1803)])      # green, then red
    feed.prices["F1"] = 1803
    r.step(st, pipe, T(9, 25))
    sig = st["sources"]["sahi"]["sig"]["SUNPHARMA"]
    assert sig["setup"]["high"] == 1810 and sig["setup"]["low"] == 1801 and sig["setup"]["rsi5"] == 41.0
    feed.prices["F1"] = 1810.5
    r.step(st, pipe, T(9, 26))
    p = st["users"]["sahi_user"]["positions"]["SUNPHARMA"]
    assert p["entry"] == 1810.5 and p["stop"] == 1801 and p["source"] == "sahi" and p["lots"] == S.size_future(10_000_000, 1.0, 1810.5, 1801, 350)["lots"]
    assert st["users"]["angel_user"]["positions"] == {}                       # Angel One's person is not traded on Sahi's data
    r.step(st, pipe, T(9, 27))
    assert ("NFO", "F1") in feed.subs                                          # the open trade's future stays subscribed
    feed.prices["F1"] = 1800
    r.step(st, pipe, T(9, 40))
    t = st["users"]["sahi_user"]["trades"][0]
    assert t["why"] == "STOP" and t["pnl"] == round((1800 - 1810.5) * p["qty"], 2) and st["users"]["sahi_user"]["positions"] == {}


def test_no_setup_when_the_5_minute_rsi_is_not_near_40_or_the_stock_is_off_the_list(monkeypatch):
    r = runner(monkeypatch, {"u": "sahi"})
    st = {"users": {}}
    S.user_state(st, "u")["enabled"] = True
    for live, rsi5 in ((True, 55.0), (False, 41.0)):
        pipe, feed = pipe_with("sahi", live=live, rsi5=rsi5)
        st["sources"] = {}
        pipe.rows["SUNPHARMA"]["live"] = live
        feed.mins["F1"] = minutes([(T(9, 15), 1800, 1806, 1799, 1805), (T(9, 20), 1805, 1810, 1801, 1803)])
        feed.prices["F1"] = 1803
        r.step(st, pipe, T(9, 25))
        sig = st["sources"]["sahi"]["sig"].get("SUNPHARMA")
        assert sig is None or sig["setup"] is None


def test_trail_ladder_on_the_future():
    p = {"entry": 100.0, "r_pts": 10.0, "level": 0, "stop": 90.0}
    assert S.trail(p, 114.9) == [] and p["target"] == 115.0
    assert S.trail(p, 125.0) == [1, 2] and p["stop"] == 120.0 and (p["lock"], p["next"]) == ("1:2", "1:3")


def test_view_shows_only_the_persons_own_source(monkeypatch):
    r = runner(monkeypatch, {"u": "angel"})
    st = {"users": {}}
    r.pipes["sahi"].rows = {"X": {"live": True}}
    v = S.view(st, "u", r, DAY)
    assert v["source"] == "angel" and v["rows"] == [] and v["enabled"] is False and v["capital"] == 10_000_000


def test_chart_of_one_stock_shows_its_setup_lines_then_its_trade_lines_and_never_waits(monkeypatch):
    import asyncio
    r = runner(monkeypatch, {"u": "sahi"})
    p, feed = pipe_with("sahi")
    r.pipes["sahi"] = p
    feed.mins["F1"] = minutes([(T(9, 15), 100, 102, 99, 101), (T(9, 20), 101, 103, 100, 102)])
    feed.prices["F1"] = 102.5
    asked = []

    async def fake(pipe, token):
        asked.append(token)
        return [], ""
    monkeypatch.setattr(S, "_fut_candles", fake)
    monkeypatch.setattr(S, "_CHART", {})
    monkeypatch.setattr(S, "_TASKS", {})
    st = {"users": {}, "sources": {"sahi": {"day": DAY.isoformat(), "sig": {"SUNPHARMA": {"setup": {"t": "x", "high": 110.0, "low": 100.0}}}}}}

    async def run():
        c = S.chart(st, "u", r, "SUNPHARMA", DAY)
        await asyncio.sleep(0)
        return c
    c = asyncio.run(run())
    assert c["symbol"] == "SUNPHARMA30DEC26FUT" and c["source"] == "Sahi" and asked == ["F1"]
    assert [l["title"] for l in c["lines"]] == ["BUY above", "SL", S.R.rr_text(1)] and c["lines"][2]["price"] == 125.0
    assert len(c["candles"]) == 2 and c["candles"][-1]["close"] == 102.5 and c["day"] == DAY.isoformat()
    u = S.user_state(st, "u")
    u["positions"]["SUNPHARMA"] = {"token": "F1", "symbol": "SUNPHARMA30DEC26FUT", "source": "sahi", "entry": 110.0, "stop": 100.0, "target": 125.0,
                                   "lots": 2, "qty": 700, "level": 0}
    titles = [l["title"] for l in S.chart_lines(u, None, "SUNPHARMA")]
    assert titles[0] == "BUY 2 lots (700)" and titles[1] == "SL"


def test_the_5_minute_rsi_takes_38_to_45_and_also_58_to_65():
    assert [S.rsi5_in_zone(v) for v in (37.9, 38, 41, 45, 50, 57.9, 58, 61, 65, 65.1, None)] == \
        [False, True, True, True, False, False, True, True, True, False, False]


def test_no_follow_through_on_stock_futures_too(monkeypatch):
    r = runner(monkeypatch, {"u": "sahi"})
    st = {"users": {}}
    S.user_state(st, "u")["enabled"] = True
    pipe, feed = pipe_with("sahi")
    feed.mins["F1"] = minutes([(T(9, 15), 1800, 1806, 1799, 1805), (T(9, 20), 1805, 1810, 1801, 1803)])      # green, then red 09:20-09:25
    feed.prices["F1"] = 1803
    r.step(st, pipe, T(9, 25))
    sig = st["sources"]["sahi"]["sig"]["SUNPHARMA"]
    assert sig["setup"]["until"] == "2026-12-21 09:30"
    feed.prices["F1"] = 1799.9                                                  # 1.1 below the red low 1801: follow-through
    r.step(st, pipe, T(9, 26))
    feed.prices["F1"] = 1811
    r.step(st, pipe, T(9, 27))
    assert sig["setup"] is None and st["users"]["u"]["positions"] == {}
