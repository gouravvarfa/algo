"""Auto stocks (owner, 8 Dec 2026): the scanner's Top-Bottom BUY setup, the strong-sector rule, and keeping the owner's paper Auto stocks in step."""
import asyncio
import datetime as dt
from types import SimpleNamespace

import pandas as pd

from app import auto_picks as ap


def S(*a, **k):
    """A setup whose own backtest passed (unless the test says otherwise)."""
    k.setdefault("bt", {"ok": True})
    return ap.Setup(*a, **k)


def frame(closes, start="2026-01-01"):
    idx = pd.bdate_range(start, periods=len(closes))
    return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes, "volume": 0.0}, index=idx)


def test_wilder_rsi_seeds_with_a_simple_mean_and_is_100_without_a_loss():
    assert ap.rsi_wilder([1.0] * 10) is None
    assert ap.rsi_wilder([float(i) for i in range(20)]) == 100.0
    up_down = [10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10]
    assert abs(ap.rsi_wilder([float(x) for x in up_down]) - 50.0) < 1e-9


def test_a_sector_is_strong_only_when_daily_weekly_and_monthly_rsi_are_all_above_60():
    rising = frame([100 + i * 0.5 + (1.5 if i % 2 else 0) for i in range(600)], "2024-01-01")
    assert ap.sector_verdict(rising)["verdict"] == "STRONG"
    falling = frame([400 - i * 0.5 - (1.5 if i % 2 else 0) for i in range(600)], "2024-01-01")
    assert ap.sector_verdict(falling)["verdict"] == "WEAK"
    assert ap.sector_verdict(frame([100.0] * 10))["verdict"] == "N/A"


def test_a_best_stock_is_added_signal_or_not_when_its_backtest_passes_and_rsi_is_above_60():
    assert ap.qualifies(S("X", "SELL", 100.0, 98.0, 2.0, 6, 65.0)) and ap.near(S("X", "SELL", 100.0, 98.0, 2.0, 6, 65.0))
    assert ap.qualifies(S("X", "SELL", 100.0, 90.0, 10.0, 6, 65.0)) and not ap.near(S("X", "SELL", 100.0, 90.0, 10.0, 6, 65.0))   # far: added, not near
    assert ap.qualifies(S("X", "BUY", None, 98.0, None, 0, 70.0))            # signal already came (DIVISLAB, 8 Dec): added, the engine takes the NEXT BUY
    assert not ap.near(S("X", "SELL", 100.0, 98.0, 2.0, 4, 65.0))           # not fresh
    assert ap.qualifies(S("X", "SELL", 100.0, 98.0, 2.0, 6, 55.0))          # RSI is not a paper gate (9 Dec): the Top Bottom BUY is
    assert not ap.qualifies(S("X", "SELL", 100.0, 98.0, 2.0, 6, 65.0, bt={"ok": False}))   # its own backtest failed: never added


def test_buy_setup_on_real_shaped_closes():
    # a rise, a fall into a SELL, a bounce that stays under the SELL's stop: SELL, BUY point above the close
    up = [80 + i * 2 for i in range(10)] + [100, 105, 110, 115, 120, 118, 112, 106, 100, 95, 90, 92, 88, 86, 84, 87, 85, 83, 86, 84]
    st = ap.buy_setup("TEST", frame([float(x) for x in up]))
    assert st is not None and st.state == "SELL" and st.point is not None and st.point > st.close == 84.0 and st.days > 0
    assert st.distance_pct == round((st.point - 84.0) / st.point * 100, 2)
    # the last close goes through the point: the engine's END_OF_BACKTEST trade is an OPEN BUY, never a flat setup
    st2 = ap.buy_setup("TEST", frame([float(x) for x in up + [st.point + 5]]))
    assert st2.state == "BUY" and st2.point is None and not ap.qualifies(st2)


class FakeGroup:
    def __init__(self):
        self.instruments, self.snapshots, self.removed, self.added = {}, {}, [], []

    def remove(self, iid, owner=None):
        self.removed.append(self.instruments.pop(iid).symbol)
        return True

    async def add(self, sym, typ, tf, size, lb, owner=None, long_only=False, auto=False):
        assert typ == "FUTURE" and tf == "1D" and size >= 1 and long_only and auto
        inst = SimpleNamespace(id=f"i-{sym}", symbol=sym, owner=owner, auto=True, quantity=100 * size, lots=size)
        self.instruments[inst.id] = inst
        self.added.append(sym)
        self.sizes = {**getattr(self, "sizes", {}), sym: size}
        return inst


def _contracts(monkeypatch, lot=100):
    async def contracts(sym):
        return [SimpleNamespace(underlying=sym, expiry="2026-12-29", lot_size=lot)]
    from app.providers import angelone_scrip_master
    monkeypatch.setattr(angelone_scrip_master, "get_future_contracts", contracts)


def test_apply_one_red_list_sizes_lots_for_1pct_risk_and_drops_flat_ones_off_the_list(monkeypatch):
    """Owner, 21 Dec 2026: Rs 1 crore, 1 % risk a stock; old Auto stocks off the One Red list go once flat; an open BUY stays."""
    g = FakeGroup()
    g.instruments["i-OLD"] = SimpleNamespace(id="i-OLD", symbol="OLD", owner="o", auto=True, quantity=100)
    g.instruments["i-OPEN"] = SimpleNamespace(id="i-OPEN", symbol="OPEN", owner="o", auto=True, quantity=100)
    g.instruments["i-MINE"] = SimpleNamespace(id="i-MINE", symbol="MINE", owner="o", auto=False, quantity=100)
    g.snapshots = {"i-OPEN": {"position": {"direction": "BUY"}, "ltp": 1000.0}, "i-OLD": {"position": None, "ltp": 10.0}}
    _contracts(monkeypatch)
    pick = lambda s, close, risk_pts: {"symbol": s, "point": close, "close": close, "stop": close - risk_pts, "distance_pct": 0.0, "weekly_rsi": 65, "sectors": ["Pharma"]}
    res = {"picks": [pick("A", 1000.0, 50.0),        # Rs 5,000 a lot to the stop -> 20 lots (Rs 1 lakh)
                     pick("B", 1000.0, 2000.0),      # one lot risks Rs 2 lakh: skipped
                     pick("C", 50000.0, 10.0),       # 100 lots: margin ~Rs 10 crore, above the Rs 1 crore cap
                     pick("MINE", 100.0, 5.0)]}
    st = {"log": []}
    asyncio.run(ap.apply(g, "o", res, st))
    assert g.removed == ["OLD"]                      # flat and off the list: out
    assert "i-OPEN" in g.instruments                 # open BUY: kept until its own stop
    assert g.added == ["A"] and g.sizes["A"] == 20
    assert any("B skipped: one lot risks" in e["msg"] for e in st["log"]) and any("C skipped: margin" in e["msg"] for e in st["log"])
    assert g.instruments["i-MINE"].auto is False     # the owner's own strategy stays theirs


def test_a_buy_already_on_waits_with_1_lot_and_the_next_buy_point_sets_the_lots(monkeypatch):
    g = FakeGroup()
    _contracts(monkeypatch)
    buy_on = lambda s: {"symbol": s, "state": "BUY", "point": None, "close": 1000.0, "stop": 600.0, "since": "2026-12-15", "sectors": ["Pharma"]}
    st = {"log": []}
    asyncio.run(ap.apply(g, "o", {"picks": [buy_on("GLEN")]}, st))
    assert g.sizes == {"GLEN": 1} and g.removed == []                    # far stop of the old BUY does not skip it, nor size it: 1 lot, waits
    g.instruments["i-GLEN"] = SimpleNamespace(id="i-GLEN", symbol="GLEN", owner="o", auto=True, quantity=100, lots=1, lot_size=100)
    g.snapshots = {"i-GLEN": {"position": None, "ltp": 1000.0}}
    g.added.clear(); g.sizes.clear()
    asyncio.run(ap.apply(g, "o", {"picks": [buy_on("GLEN")]}, st))
    assert g.removed == [] and g.added == []                             # still a BUY on: unchanged
    nxt = {"symbol": "GLEN", "state": "WAIT", "point": 1000.0, "close": 980.0, "stop": 950.0, "distance_pct": 2.0, "sectors": ["Pharma"]}
    asyncio.run(ap.apply(g, "o", {"picks": [nxt]}, st))
    assert g.removed == ["GLEN"] and g.sizes == {"GLEN": 20}              # next BUY 1000, stop 950: Rs 5,000 a lot -> 20 lots
    g.removed.clear(); g.added.clear()
    g.snapshots["i-GLEN"] = {"position": {"direction": "BUY"}, "ltp": 1000.0}
    g.instruments["i-GLEN"].lots = 5
    asyncio.run(ap.apply(g, "o", {"picks": [nxt]}, st))
    assert g.removed == [] and g.added == []                             # an open position is never resized


def test_lots_for_one_percent_risk():
    assert ap.CAPITAL == 10_000_000 and ap.RISK_CAP == 100_000
    assert ap.lots_for(1000.0, 950.0, 100) == 20
    assert ap.lots_for(1000.0, 0.0, 100) == 1                                  # exactly Rs 1 lakh a lot: 1 lot
    assert ap.lots_for(1000.0, 0.0, 200) == 0                                  # even one lot is too much
    assert ap.lots_for(None, 950.0, 100) is None and ap.lots_for(1000.0, 1000.0, 100) is None


def test_one_red_symbols_daily_new_or_waiting_fo_and_leading_only():
    sig = lambda sym, **k: {"symbol": sym, "tf": "1d", "status": "new", "fno": True, "leading_sector": True, "sessions_ago": 0, **k}
    data = {"signals": [sig("AAA", sessions_ago=3, status="waiting"), sig("BBB"), sig("WEEK", tf="1w"), sig("TRIG", status="triggered"),
                        sig("CASH", fno=False), sig("LAG", leading_sector=False), sig("NOTFO"), sig("bbb", tf="1d")]}
    got = [x["symbol"] for x in ap.one_red_symbols(data, {"AAA", "BBB", "WEEK", "TRIG", "CASH", "LAG"})]
    assert got == ["BBB", "AAA"]                                               # newest red first; one per symbol


def _run_once(monkeypatch, tmp_path, data, setup_ok=True, read_fails=False, switch_off_midway=False, wk=65.0, first=False):
    monkeypatch.setattr(ap, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(ap, "owner_id", lambda: "o")
    monkeypatch.setattr(ap, "fo_symbols", lambda: ["AAA"])
    monkeypatch.setattr(ap, "_last_trading_day", lambda now: dt.date(2026, 12, 21))
    applied = []

    async def fetch():
        return data

    async def fake_daily(provider, token_of, name, days, now):
        if switch_off_midway:
            st = ap.load_state(); st["enabled"] = False; ap.save_state(st)
        if read_fails:
            raise RuntimeError("source down")
        return frame([100.0 + i for i in range(60)])

    async def fake_apply(group, owner, result, st):
        applied.append([p["symbol"] for p in result["picks"]])
    monkeypatch.setattr(ap, "fetch_one_red", fetch)
    monkeypatch.setattr(ap, "_daily", fake_daily)
    monkeypatch.setattr(ap, "buy_setup", lambda sym, df: ap.Setup(sym, "FLAT", 110.0, 109.0, 0.9, 6, wk, 100.0) if setup_ok else None)
    monkeypatch.setattr(ap, "apply", fake_apply)
    monkeypatch.setattr(ap.asyncio, "sleep", lambda s: asyncio.sleep(0))
    group = SimpleNamespace(sahi=None, angel=SimpleNamespace(provider=SimpleNamespace(resolve_equity=None)))
    st = asyncio.run(ap.run_once(group, first=first))
    return st, applied


ONE = {"data_as_of": "2026-12-21", "signals": [{"symbol": "AAA", "tf": "1d", "status": "new", "fno": True, "leading_sector": True, "sector": "Pharma"}],
       "leading_sectors": [{"key": "pharma", "label": "Pharma"}]}


def test_run_once_applies_a_fresh_one_red_file(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, ONE)
    assert applied == [["AAA"]] and st["last_day"] and st["one_red_as_of"] == "2026-12-21" and st["leading"] == "Pharma"


def test_only_a_weekly_rsi_above_60_is_taken(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, ONE, wk=60.0)
    assert applied == [[]] and "weekly RSI 60.0 is not above 60" in st["failed"][0]["why"]


def test_the_same_days_file_is_applied_once(monkeypatch, tmp_path):
    _run_once(monkeypatch, tmp_path, ONE)
    st, applied = _run_once(monkeypatch, tmp_path, ONE)
    assert applied == []                                                       # read again 5 minutes later: already applied


def test_run_once_waits_for_the_scanners_file_of_the_latest_day(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, {**ONE, "data_as_of": "2026-12-18"})
    assert applied == [] and "last_day" not in st and "waiting for 2026-12-21" in st["log"][0]["msg"]


def test_the_first_run_ever_takes_the_newest_file_even_if_older(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, {**ONE, "data_as_of": "2026-12-18"}, first=True)
    assert applied == [["AAA"]] and st["one_red_as_of"] == "2026-12-18"


def test_run_once_changes_nothing_when_no_candles_can_be_read(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, ONE, read_fails=True)
    assert applied == [] and "last_day" not in st and "nothing changed" in st["log"][0]["msg"]


def test_a_switch_off_while_the_list_is_read_wins(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, ONE, switch_off_midway=True)
    assert applied == [] and st["enabled"] is False and ap.load_state()["enabled"] is False


def test_a_switch_off_survives_a_run_whose_candles_fail(monkeypatch, tmp_path):
    st, applied = _run_once(monkeypatch, tmp_path, ONE, read_fails=True, switch_off_midway=True)
    assert applied == [] and ap.load_state()["enabled"] is False


def test_the_risk_cap_skips_a_far_stop(monkeypatch):
    g = FakeGroup()

    async def contracts(sym):
        return [SimpleNamespace(underlying=sym, expiry="2026-12-29", lot_size=1000)]
    from app.providers import angelone_scrip_master
    monkeypatch.setattr(angelone_scrip_master, "get_future_contracts", contracts)
    st = {"log": []}
    asyncio.run(ap.apply(g, "o", {"picks": [{"symbol": "FAR", "point": 1000.0, "close": 980.0, "stop": 800.0, "distance_pct": 2.0, "weekly_rsi": 70, "sectors": ["it"]}]}, st))
    assert g.added == [] and "risk" in st["log"][0]["msg"]


def test_an_auto_stock_is_never_told_to_the_real_executor():
    from app.paper_trading.engine import Instrument
    i = Instrument(id="x", symbol="DLF", instrument_type="FUTURE", timeframe="1D", quantity=1, token="1", trading_symbol="DLF", exch_seg="NFO",
                   from_date="2026-01-01", added_at="2026-01-01", auto=True)
    assert i.auto and Instrument(**{**i.model_dump(), "auto": False}).auto is False
    src = open("app/paper_trading/engine.py", encoding="utf-8").read()
    assert src.count('if not getattr(inst, "auto", False)') == 2


def test_best_candidates_leading_sector_first_then_strong_sectors_by_three_month_strength():
    rot = {"sectors": [
        {"key": "pharma", "now": {"m3": 1.1, "m6": 2}, "consistent": [{"symbol": s} for s in ["VIYASH", "SUNPHARMA", "IPCALAB", "DIVISLAB", "CIPLA", "LUPIN"]]},
        {"key": "psu_bank", "now": {"m3": 10.2, "m6": 11}, "consistent": [{"symbol": s} for s in ["INDIANB", "BANKBARODA", "CANBK", "UNIONBANK", "SBIN", "PNB"]]},
        {"key": "bank", "now": {"m3": 1.8, "m6": 5}, "consistent": [{"symbol": "FEDERALBNK"}]},
        {"key": "it", "now": {"m3": None}, "consistent": [{"symbol": "INFY"}]}]}
    fo = {"SUNPHARMA", "IPCALAB", "DIVISLAB", "CIPLA", "LUPIN", "INDIANB", "BANKBARODA", "CANBK", "UNIONBANK", "SBIN", "PNB", "FEDERALBNK", "INFY"}
    leading, order = ap.best_candidates(rot, {"psu_bank", "pharma", "bank"}, fo)
    assert leading == "psu_bank"
    assert order == [("psu_bank", ["INDIANB", "BANKBARODA", "CANBK", "UNIONBANK", "SBIN", "PNB"]),   # top 10 tested for paper (9 Dec)
                     ("bank", ["FEDERALBNK"]), ("pharma", ["SUNPHARMA", "IPCALAB", "DIVISLAB", "CIPLA", "LUPIN"])]
    leading, order = ap.best_candidates(rot, {"pharma", "bank"}, fo)
    assert leading == "psu_bank" and [k for k, _ in order] == ["psu_bank", "bank", "pharma"]     # the leading sector always counts (9 Dec 2026)   # non-F&O VIYASH dropped; LUPIN is 6th


def test_scan_takes_the_leading_sector_when_it_has_a_setup_else_the_strong_sectors(monkeypatch):
    rot = {"as_of": "2026-12-07", "sectors": [{"key": "psu_bank", "now": {"m3": 9}, "consistent": [{"symbol": "SBIN"}, {"symbol": "PNB"}]},
                                              {"key": "pharma", "now": {"m3": 2}, "consistent": [{"symbol": "CIPLA"}]}]}
    monkeypatch.setattr(ap, "fo_symbols", lambda: ["SBIN", "PNB", "CIPLA"])
    good = {"SBIN": False, "PNB": False, "CIPLA": True}

    class P:
        async def resolve_index(self, nm):
            return SimpleNamespace(exch_seg="NSE", token=nm)
        resolve_equity = resolve_index

        async def get_daily_ohlc_range(self, ex, tok, a, b):
            return frame([100.0] * 40)
    monkeypatch.setattr(ap, "sector_verdict", lambda df: {"verdict": "STRONG", "d": 70, "w": 70, "m": 70})
    monkeypatch.setattr(ap, "rel_strength", lambda df, n: {"ok": True})
    monkeypatch.setattr(ap, "buy_setup", lambda sym, df: S(sym, "SELL", 100.0, 98.0 if good[sym] else 90.0, 2.0 if good[sym] else 10.0, 8, 65.0))

    async def nosleep(_):
        return None
    r = asyncio.run(ap.scan(P(), now=dt.datetime(2026, 12, 8, 19), sleep=nosleep, rotation=rot))
    assert r["leading"] == "psu_bank" and [p["symbol"] for p in r["picks"]] == ["SBIN", "PNB", "CIPLA"]     # leading sector first, then strong
    assert [p["tier"] for p in r["picks"]] == ["leading", "leading", "strong"] and [p["near"] for p in r["picks"]] == [False, False, True]



def test_rotation_leading_sector_and_steady_leaders_like_the_scanner():
    from app import sector_rotation as sr
    secs = {"a": ["A1", "A2", "A3"], "b": ["B1", "B2", "B3"]}
    years, recent = {}, {}
    for y in range(2015, 2026):
        for s in ["A1", "A2", "A3"]:
            years.setdefault(s, {})[str(y)] = 30.0 + (5 if s == "A1" else 0)      # sector a beats the market every year; A1 beats its sector
        for s in ["B1", "B2", "B3"]:
            years.setdefault(s, {})[str(y)] = 0.0
    for s in secs["a"] + secs["b"]:
        recent[s] = {"last": "2026-12-08", "m1": 1.0, "m3": 9.0 if s.startswith("A") else 2.0, "m6": 5.0, "liq": 5e7}
    recent["A3"]["liq"] = 1e6                                                     # illiquid: never a leader
    rot = sr.rotation(secs, years, recent, 2026)
    a = next(x for x in rot["sectors"] if x["key"] == "a")
    assert a["now"]["m3"] == 9.0 and len(a["outperform_years"]) == 9          # 2017-2025: Sahi keeps 10 years
    assert [c["symbol"] for c in a["consistent"]] == ["A1", "A2"] and a["consistent"][0]["hit_rate"] == 100
    leading, order = ap.best_candidates(rot, {"a"}, {"A1", "A2", "B1"})
    assert leading == "a" and order == [("a", ["A1", "A2"])]


def test_year_returns_need_150_days_and_skip_the_current_year():
    from app import sector_rotation as sr
    idx = pd.bdate_range("2024-01-01", "2026-03-01")
    df = pd.DataFrame({"close": [100.0 + i for i in range(len(idx))], "volume": 1.0}, index=idx)
    yr = sr.year_returns(df, 2026)
    assert set(yr) == {"2024", "2025"} and yr["2025"] > 0
    assert sr.year_returns(df[df.index >= "2025-10-01"], 2026) == {}


def test_a_stocks_own_only_buy_backtest_decides_if_it_may_be_added(monkeypatch):
    """Valued at the CLOSES of the entry and exit days (conservative), SELL trades not counted, an open trade not counted."""
    from app.strategy.top_bottom import backtest as bt_mod
    closes = [100.0] * 60
    df = frame(closes)
    day = lambda i: df.index[i].to_pydatetime()
    T = lambda d, i, j, why="STOP": SimpleNamespace(direction=d, entry_date=day(i), exit_date=day(j), exit_reason=why)
    trades = []
    monkeypatch.setattr(bt_mod, "run_top_bottom_backtest", lambda *a, **k: ([], trades))

    def run(pairs):
        for k, v in pairs.items():
            closes[k] = v
        return ap.backtest("X", frame(closes))
    trades[:] = [T("BUY", 1, 2), T("SELL", 3, 4), T("BUY", 5, 6), T("BUY", 7, 8), T("BUY", 9, 10), T("BUY", 11, 59, "END_OF_BACKTEST")]
    r = run({2: 110, 6: 97, 8: 108, 10: 99, 59: 50})
    assert (r["trades"], r["wins"], r["total_pct"], r["pf"], r["max_dd_pct"]) == (4, 2, 14.0, 4.5, 3.0) and r["ok"] and r["fills"] == "closes"
    trades[:] = [T("BUY", 1, 2), T("BUY", 7, 8)]
    assert not ap.backtest("X", frame(closes))["ok"]                       # too few trades
    trades[:] = [T("BUY", 1, 2), T("BUY", 5, 6), T("BUY", 7, 8), T("BUY", 9, 10)]
    assert not run({2: 101, 6: 98, 8: 101, 10: 98})["ok"]                 # lost money overall
    assert not run({2: 101.2, 6: 99, 8: 101.2, 10: 99})["ok"]             # profit factor 1.2 is under 1.3
    assert not run({2: 160, 6: 70, 8: 101, 10: 100})["ok"]                # a 30 % drawdown is deeper than 25 %


def test_three_losing_buys_in_a_row_take_a_stock_out_and_another_pick_comes_in(monkeypatch):
    g = FakeGroup()
    L = lambda d, st: {"live": True, "status": st, "exit_date": d}
    g.instruments["i-BAD"] = SimpleNamespace(id="i-BAD", symbol="BAD", owner="o", auto=True, quantity=100)
    g.instruments["i-OK"] = SimpleNamespace(id="i-OK", symbol="OK", owner="o", auto=True, quantity=33300, lots=333)   # already 1 % risk lots
    g.snapshots = {"i-BAD": {"position": None, "ltp": 100.0, "trades": [L("2026-11-01", "WIN"), L("2026-11-10", "LOSS"), L("2026-11-20", "LOSS"), L("2026-12-01", "LOSS")]},
                   "i-OK": {"position": None, "ltp": 100.0, "trades": [L("2026-11-10", "LOSS"), L("2026-11-20", "LOSS"), L("2026-12-01", "WIN"),
                                                                       {"live": False, "status": "LOSS", "exit_date": "2026-12-02"}]}}

    async def contracts(sym):
        return [SimpleNamespace(underlying=sym, expiry="2026-12-29", lot_size=100)]
    from app.providers import angelone_scrip_master
    monkeypatch.setattr(angelone_scrip_master, "get_future_contracts", contracts)
    pick = lambda s: {"symbol": s, "point": 102.0, "close": 100.0, "stop": 99.0, "distance_pct": 2.0, "weekly_rsi": 65, "sectors": ["it"]}
    st = {"log": []}
    asyncio.run(ap.apply(g, "o", {"picks": [pick("BAD"), pick("OK"), pick("NEW")]}, st))
    assert "BAD" in g.removed and "i-OK" in g.instruments and g.added == ["NEW"]          # BAD out (and not re-added), NEW takes its place
    assert "BAD" in st["benched"]
    g.added.clear()
    asyncio.run(ap.apply(g, "o", {"picks": [pick("BAD")]}, st))
    assert g.added == []                                                                   # benched: not picked again for 60 days


def test_after_a_breakeven_exit_only_a_newer_top_is_a_buy_point(monkeypatch):
    from app.strategy.top_bottom import backtest as bt_mod, swing_detection as sd
    df = frame([100.0] * 40)
    d = lambda i: df.index[i].to_pydatetime()
    tr = [SimpleNamespace(direction="SELL", entry_date=d(20), exit_date=d(30), exit_reason="BREAKEVEN_EXIT_AFTER_2_PERCENT_PROFIT", active_stop=110.0)]
    monkeypatch.setattr(bt_mod, "run_top_bottom_backtest", lambda *a, **k: ([], tr))
    tops = [SimpleNamespace(kind="TOP", price=110.0, confirmed_index=15)]
    monkeypatch.setattr(sd, "detect_confirmed_swings", lambda *a, **k: tops)
    assert ap.buy_setup("X", df) is None                                       # the only Top is from before the exit: no BUY point
    tops.append(SimpleNamespace(kind="TOP", price=104.0, confirmed_index=35))
    st = ap.buy_setup("X", df)
    assert st.state == "FLAT" and st.point == 104.0 and st.days == 9


def test_a_better_ranked_new_pick_replaces_the_worst_flat_one_when_the_margin_is_full(monkeypatch):
    g = FakeGroup()
    for sym, pos in (("LOW", None), ("HELD", {"direction": "BUY"})):
        g.instruments[f"i-{sym}"] = SimpleNamespace(id=f"i-{sym}", symbol=sym, owner="o", auto=True, quantity=500)
        g.snapshots[f"i-{sym}"] = {"position": pos, "ltp": 50000.0}                     # Rs 50 lakh margin each: the Rs 1 crore cap is full
    _contracts(monkeypatch)
    pick = lambda s: {"symbol": s, "point": 50000.0, "close": 50000.0, "stop": 49000.0, "distance_pct": 0.0, "weekly_rsi": 65, "sectors": ["it"]}   # 1 lot
    st = {"log": []}
    asyncio.run(ap.apply(g, "o", {"picks": [pick("TOP"), pick("HELD"), pick("LOW")]}, st))
    assert g.removed == ["LOW"] and g.added == ["TOP"] and "i-HELD" in g.instruments          # the open BUY is never replaced
    assert any("LOW replaced by TOP" in e["msg"] for e in st["log"])


def test_strength_against_nifty_needs_3_and_6_months_ahead_and_a_rising_line():
    idx = pd.bdate_range("2025-01-01", periods=300)
    nifty = pd.DataFrame({"close": [100.0 + i * 0.05 for i in range(300)]}, index=idx)
    strong = pd.DataFrame({"close": [100.0 + i * 0.3 for i in range(300)]}, index=idx)
    r = ap.rel_strength(strong, nifty)
    assert r["ok"] and r["vs_nifty_3m"] > 0 and r["vs_nifty_6m"] > 0 and r["rising"]
    fading = pd.DataFrame({"close": [100.0 + i * 0.5 if i < 260 else 230.0 - (i - 260) * 0.5 for i in range(300)]}, index=idx)
    r = ap.rel_strength(fading, nifty)
    assert r["vs_nifty_6m"] > 0 and not r["rising"] and not r["ok"]                     # ahead over 6 months, but the lead is shrinking
    assert not ap.qualifies(S("X", "SELL", 100.0, 98.0, 2.0, 6, 65.0, rs={"ok": False}))


def test_a_sector_with_only_three_outperform_years_since_2017_still_has_leaders():
    from app import sector_rotation as sr
    secs = {"psu": ["P1", "P2", "P3"], "rest": ["R1", "R2", "R3"]}
    years = {s: {} for v in secs.values() for s in v}
    for y in range(2017, 2026):
        win = y in (2021, 2022, 2025)                                                  # psu beat the market only 3 times (PSU Bank, 8 Dec 2026)
        for s in secs["psu"]:
            years[s][str(y)] = (40.0 if win else -20.0) + (5 if s == "P1" else 0)
        for s in secs["rest"]:
            years[s][str(y)] = 10.0
    recent = {s: {"last": "2026-12-07", "m1": 1, "m3": 5, "m6": 5, "liq": 5e7} for s in years}
    psu = next(x for x in sr.rotation(secs, years, recent, 2026)["sectors"] if x["key"] == "psu")
    assert psu["outperform_years"] == [2021, 2022, 2025] and psu["consistent"][0]["symbol"] == "P1" and psu["consistent"][0]["years"] == 3


def test_the_one_pdf_report_builds_from_a_scan_state():
    from app import auto_report
    st = {"enabled": True, "ran_at": "2026-12-08T19:40", "leading": "psu_bank", "strong": ["pharma", "psu_bank"],
          "sectors": [{"key": "pharma", "index": "NIFTY PHARMA", "verdict": "STRONG"}],
          "rotation": {"as_of": "2026-12-08", "sectors": [{"key": "pharma", "now": {"m3": 1.0}, "consistent": [{"symbol": "DIVISLAB", "hits": 5, "years": 5}]}]},
          "picks": [{"symbol": "DIVISLAB", "sectors": ["pharma"], "close": 12875.0, "point": None, "weekly_rsi": 84.4,
                     "rs": {"vs_nifty_3m": 29.2, "vs_nifty_6m": 85.3}, "bt": {"trades": 65, "pf": 2.46, "max_dd_pct": 14.9}}],
          "log": [{"at": "2026-12-08 19:41", "msg": "DIVISLAB added, margin ~₹257,500"}]}
    pdf = auto_report.build(st, [{"symbol": "DIVISLAB", "contract": "DIVISLAB29DEC26FUT", "lots": 1, "lot_size": 100, "ltp": 1.0, "position": None, "margin": 1}],
                            {"margin": 2e6, "risk": 1e5, "rsi": 60, "run_after": "19:30"})
    assert pdf[:5] == b"%PDF-" and len(pdf) > 3000
    assert auto_report.build({}, [], {"margin": 2e6, "risk": 1e5, "rsi": 60, "run_after": "19:30"})[:5] == b"%PDF-"     # before the first scan


def test_held_days_counts_trading_sessions():
    assert ap.held_days(SimpleNamespace(added_at="2026-12-04T19:40"), dt.date(2026, 12, 18)) == 10       # Fri -> Fri two weeks on


def test_the_pdf_link_opens_without_a_login_only_with_its_secret_code(tmp_path, monkeypatch):
    from app import auth_api
    monkeypatch.setattr(ap, "STATE_PATH", tmp_path / "state.json")
    t = ap.report_token()
    assert len(t) >= 30 and ap.report_token() == t                       # made once, then the same link every day
    assert "/r/auto-stocks/x.pdf".startswith(auth_api.PUBLIC_PREFIXES) and not "/api/auto-picks/report.pdf".startswith(auth_api.PUBLIC_PREFIXES)
    import asyncio as aio
    import app.main as m
    from fastapi import HTTPException
    monkeypatch.setattr(ap, "owner_id", lambda: "o")
    try:
        aio.run(m.auto_picks_report_link("wrong-code"))
        raise AssertionError("a wrong code must not open the PDF")
    except HTTPException as e:
        assert e.status_code == 404


def test_the_best_pdf_says_what_is_missing_in_the_scanners_words():
    from app import auto_report as r
    row = lambda **k: {"symbol": "X", "fno": True, "state": "SELL", "point": 100.0, "close": 98.3, "distance_pct": 1.69, "days": 2, "weekly_rsi": 66.4, **k}
    assert r.verdict(row()) == ("SELL side par 2 session, 5 chahiye (3 aur).", "wait")                 # UNIONBANK, 7 Dec
    assert r.verdict(row(days=6))[1] == "ready"
    assert "Weekly RSI 58.7, 60 ke upar chahiye" in r.verdict(row(weekly_rsi=58.7, days=6))[0]
    assert "F&amp;O stock nahi" in r.verdict(row(fno=False, days=6))[0]
    t, k = r.verdict({"symbol": "B", "state": "BUY", "since": "2026-12-04", "entry": 277.95})
    assert k == "done" and t.startswith("Signal ho chuka: 4 Dec ko BUY")
    best = [{"key": "psu_bank", "now": {"m3": 10.2, "m6": 11.4}, "rows": [{**row(), "hits": 3, "years": 5}]}]
    pdf = r.build({"best": best, "leading": "psu_bank"}, [], {"margin": 2e6, "risk": 1e5, "rsi": 60, "run_after": "19:30"})
    assert pdf[:5] == b"%PDF-"


def test_auto_stocks_pnl_is_its_own_and_keeps_removed_stocks():
    st = {"auto_since": {"i-OLD": "2026-12-01 10:00"}}
    I = SimpleNamespace(id="i-OLD", symbol="OLD", added_at="2026-11-01T10:00:00")
    T = lambda e, st_, p: {"live": True, "entry_date": e, "status": st_, "pnl_amount": p, "exit_date": e}
    snap = {"trades": [T("2026-11-20 09:30", "WIN", 5000.0),                  # before it became auto: not counted
                       T("2026-12-02 09:30", "LOSS", -400.0), T("2026-12-03 09:30", "LOSS", -500.0)]}
    ap.bank_pnl(st, I, snap)
    assert st["closed"][0]["pnl"] == -900.0 and st["closed"][0]["trades"] == 2 and "i-OLD" not in st["auto_since"]
    items = [{"realized": 1500.0, "unrealized": 400.0, "trades": 2, "wins": 1}, {"realized": 0.0, "unrealized": -100.0, "trades": 0, "wins": 0}]
    s = ap.pnl_summary(st, items)
    assert s["realized"] == 600.0 and s["open"] == 300.0 and s["total"] == 900.0 and s["trades"] == 4 and s["wins"] == 1 and s["win_pct"] == 25.0


def test_an_adopted_stock_counts_from_its_move_not_from_when_the_owner_added_it():
    st = {"log": [{"at": "2026-12-09 10:52", "msg": "DIVISLAB taken into Auto Stocks: the owner's Only-BUY DIVISLAB already runs it"}]}
    I = SimpleNamespace(id="x", symbol="DIVISLAB", added_at="2026-11-10T13:50:47")
    T = lambda e, st_, p: {"live": True, "entry_date": e, "status": st_, "pnl_amount": p, "exit_date": e}
    snap = {"trades": [T("2026-11-19 14:52", "LOSS", -5400.0), T("2026-11-23 09:37", "LOSS", -11400.0), T("2026-11-27 09:16", "LOSS", -11752.0),
                       T("2026-12-14 09:44", "OPEN", 3400.0)]}
    p = ap.item_pnl(st, I, snap)
    assert p["since"] == "2026-12-09 10:52" and p["trades"] == 0 and p["realized"] == 0 and p["unrealized"] == 3400.0


def test_auto_stocks_under_another_account_move_to_the_owners_own_only_buy_copy(monkeypatch):
    g = FakeGroup()
    saved = []
    g.engine_of = lambda iid: SimpleNamespace(_save=lambda: saved.append(iid))
    g.instruments["i-X"] = SimpleNamespace(id="i-X", symbol="DIVISLAB", owner="old", auto=True, quantity=100)          # the old owner file's account
    g.instruments["i-Y"] = SimpleNamespace(id="i-Y", symbol="DIVISLAB", owner="o", auto=False, long_only=True, timeframe="1D", quantity=100)
    g.instruments["i-Z"] = SimpleNamespace(id="i-Z", symbol="BANKNIFTY", owner="o", auto=False, long_only=False, timeframe="1D", quantity=100)
    st = {"log": []}
    asyncio.run(ap.apply(g, "o", {"picks": []}, st))
    assert g.removed == ["DIVISLAB"] and g.instruments["i-Y"].auto is True and saved == ["i-Y"]
    assert g.instruments["i-Z"].auto is False                                   # the owner's own strategies are never touched


def test_the_fo_list_updates_itself_and_says_what_changed(tmp_path, monkeypatch):
    import datetime as _dt
    from app import fo_list
    monkeypatch.setattr(fo_list, "LIVE_PATH", tmp_path / "fo_live.json")
    base = fo_list.symbols()
    rows = lambda names: [{"exch_seg": "NFO", "instrumenttype": "FUTSTK", "name": n} for n in names]
    new = [s for s in base if s not in ("IEX", "IREDA")] + ["KARURVYSYA", "CUB", "011NSETEST"]
    ch = fo_list.apply(rows(new), _dt.datetime(2026, 12, 14, 16, 0))
    assert ch == {"date": "2026-12-14", "added": ["CUB", "KARURVYSYA"], "removed": ["IEX", "IREDA"]}      # test symbols never count
    assert "KARURVYSYA" in fo_list.symbols() and "IEX" not in fo_list.symbols()
    assert fo_list.apply(rows(new), _dt.datetime(2026, 12, 15, 16, 0)) is None                            # same list: no new change
    n = fo_list.notices(_dt.date(2026, 12, 16))
    assert len(n) == 1 and "added: CUB, KARURVYSYA" in n[0]["text"] and "removed: IEX, IREDA" in n[0]["text"]
    assert fo_list.notices(_dt.date(2026, 12, 30)) == []                                                  # shown for 7 days
    assert fo_list.apply(rows(new[:50]), _dt.datetime(2026, 12, 16, 16, 0)) is None and "KARURVYSYA" in fo_list.symbols()   # a broken read changes nothing
