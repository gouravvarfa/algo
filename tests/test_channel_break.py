"""Channel Break (owner, 22 Dec 2026): 15-minute setups on the NIFTY future, 3-minute channel break picks CALL / PUT. Paper only.
The live runner (ticks -> its own minutes -> a channel worked out before each candle closes) must find exactly what the rule finds over
the whole day (first_break), decide in microseconds, never judge a candle over a hole in the data, and trade each person on their own
data source (Sahi / Angel One)."""
import datetime as dt
import random
import time
from types import SimpleNamespace

from app import channel_break as cb

D = dt.date(2026, 12, 22)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def T(h, m, day=D, s=0.0):
    return dt.datetime.combine(day, dt.time(h, m)) + dt.timedelta(seconds=s)


def bar(t, o, h, l, c):
    return {"t": t, "open": o, "high": h, "low": l, "close": c}


def test_bars_are_built_from_minutes_and_only_completed_ones_count():
    mins = [(T(9, 15) + dt.timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(7)]
    b3 = cb.bars(mins, D, T(9, 22), 3)
    assert [b["t"] for b in b3] == [T(9, 15), T(9, 18)]                    # the 09:21 candle is still forming
    assert b3[0] == {"t": T(9, 15), "open": 100, "high": 103, "low": 99, "close": 102.5}
    assert len(cb.bars(mins, D, T(9, 22), 3, partial=True)) == 3


def test_one_red_and_one_green_and_a_rejection_at_resistance_are_setups():
    rows = [bar(T(9, 15), 100, 125, 99, 124), bar(T(9, 30), 124, 145, 123, 144), bar(T(9, 45), 144, 170, 143, 169),
            bar(T(10, 0), 169, 172, 150, 152)]                               # 3 greens, 73 points, then a red
    s = cb.setups(rows, [], 20.0, D)
    assert [(x["kind"], x["t"], x["run_t"], x["mirror"]) for x in s] == [("1R", T(10, 0), T(9, 15), False)]
    rows = [bar(T(9, 15), 200, 201, 180, 181), bar(T(9, 30), 181, 182, 160, 161), bar(T(9, 45), 161, 162, 135, 136),
            bar(T(10, 0), 136, 150, 134, 148)]                               # the mirror: 3 reds, 66 points, then a green
    assert [(x["kind"], x["mirror"]) for x in cb.setups(rows, [], 20.0, D)] == [("1G", True)]
    rows = [bar(T(9, 15), 100, 110, 95, 108), bar(T(9, 30), 108, 112, 104, 106), bar(T(9, 45), 106, 140, 105, 138),
            bar(T(10, 0), 138, 149, 120, 125)]                               # up 54 into the 150 line, rejected under it
    s = cb.setups(rows, [{"price": 150.0, "touches": 3}], 20.0, D)
    assert [(x["kind"], x["run_t"], x["mirror"]) for x in s] == [("R150", T(9, 15), True)]
    assert cb.setups(rows, [{"price": 150.0, "touches": 3}], 20.0, dt.date(2026, 12, 23)) == []   # only today's candles


def _pullback(then):
    """A rally to 200 by 09:30, a falling 3-minute channel (highs 200, 196, 192 ...), then `then` (the close of the breaking candle)."""
    m3 = [bar(T(9, 15) + dt.timedelta(minutes=3 * i), 150 + 10 * i, 151 + 10 * i, 149 + 10 * i, 150 + 10 * i) for i in range(5)]
    t0 = T(9, 15) + dt.timedelta(minutes=15)
    hi = [200, 197, 193, 196, 189, 186, 189, 182, 179, 182]                 # lower highs with two swing highs on the line top - 4 x
    for j, h in enumerate(hi):
        m3.append(bar(t0 + dt.timedelta(minutes=3 * j), h - 3, h, h - 10, h - 4))
    t = t0 + dt.timedelta(minutes=3 * len(hi))
    m3.append(bar(t, then - 2, max(then, 180), min(then, 160), then))
    return m3, t


SETUP = {"t": T(9, 30), "run_t": T(9, 15), "mirror": False, "kind": "1R"}


def test_a_close_above_the_channel_is_a_call_and_below_it_a_put():
    m3, t = _pullback(190.0)
    br = cb.first_break(m3, SETUP, 20.0)
    assert br is not None and br["side"] == "CALL" and br["t"] == t and br["entry"] == 190.0
    assert br["stop"] == round(br["lower"] - 1, 2) and abs(br["target"] - (190.0 + 2 * (190.0 - br["stop"]))) < 0.02
    m3, t = _pullback(150.0)
    br = cb.first_break(m3, SETUP, 20.0)
    assert br["side"] == "PUT" and br["stop"] == round(br["upper"] + 1, 2) and br["target"] < 150.0
    m3, _ = _pullback(180.0)                                                # still inside: no break yet
    assert cb.first_break(m3[:-1], SETUP, 20.0) is None


def test_the_mirror_setup_reads_the_rising_channel_upside_down():
    m3, t = _pullback(150.0)
    flipped = cb._flip(m3)                                                  # the same picture upside down: a rising channel broken upward
    br = cb.first_break(flipped, {"t": T(9, 30), "run_t": T(9, 15), "mirror": True, "kind": "1G"}, 20.0)
    assert br["side"] == "CALL" and br["entry"] == -150.0


def test_the_channel_worked_out_before_the_close_gives_the_same_break_as_the_whole_day_rule():
    for then in (190.0, 150.0, 181.0):
        m3, t = _pullback(then)
        for mirror, rows in ((False, m3), (True, cb._flip(m3))):
            setup = {**SETUP, "mirror": mirror}
            ref = cb.first_break(rows, setup, 20.0)
            seg, start = cb.seg_of(rows[:-1], setup)
            ch = cb.next_channel(seg, start, 20.0)                          # made before the last candle closed
            seg = seg + [cb._flip1(rows[-1]) if mirror else rows[-1]]
            got = cb.judge(seg, len(seg) - 1, ch, mirror) if ch else None
            assert got == ref


def test_sizing_and_exits():
    z = cb.sizing(10_000_000, 1.0, 40.0, 65, 120.0)
    assert z["lots"] == 76 and z["qty"] == 76 * 65 and z["risk_rs"] == 76 * 0.5 * 40 * 65
    assert cb.sizing(100_000, 1.0, 40.0, 65, 120.0)["lots"] == 0
    p = {"side": "PUT", "stop": 210.0, "target": 170.0, "entered": "2026-12-22 10:00:00"}
    assert cb.exit_reason(p, 211.0, T(10, 30)) == "STOP" and cb.exit_reason(p, 169.0, T(10, 30)) == "TARGET 1:2"
    assert cb.exit_reason(p, 190.0, T(15, 15)) == "15:15" and cb.exit_reason(p, 190.0, T(11, 0)) is None


def test_levels_find_lines_where_price_turned_again_and_again():
    rows, t = [], T(9, 15, dt.date(2026, 12, 1))
    import math
    for i in range(300):                                                    # swings between ~100 and ~200
        c = 150 + 50 * math.sin(i / 6)
        rows.append(bar(t + dt.timedelta(minutes=15 * i), c - 1, c + 3, c - 3, c + 1))
    lv = cb.levels(rows)
    assert lv and min(abs(x["price"] - 200) for x in lv) < 10 and min(abs(x["price"] - 100) for x in lv) < 10


def test_future_contract_is_the_nearest_not_expired(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"contracts": {"NIFTY29DEC26FUT": {"token": "58875", "expiry": "2026-12-29", "lot_size": 65},'
                 ' "NIFTY25JAN27FUT": {"token": "54749", "expiry": "2027-01-25", "lot_size": 65}}}')
    assert cb.future_contract(D, p)["token"] == "58875"
    assert cb.future_contract(dt.date(2026, 12, 30), p)["token"] == "54749"


def test_boundary_and_holes():
    assert cb.boundary(T(9, 14, s=59), 3) is None and cb.boundary(T(9, 17, s=59.9), 3) == T(9, 15) and cb.boundary(T(9, 18, s=0.1), 3) == T(9, 18)
    assert cb.boundary(T(10, 14), 15) == T(10, 0) and cb.boundary(T(15, 40), 3) == T(15, 30)
    mins = [(T(9, 15), 1, 1, 1, 1), (T(9, 17), 1, 1, 1, 1)]
    assert cb.holes(mins, T(9, 18)) == [T(9, 16)]


# ------------------------------------------------------------------------------------------------------------------ the live runner
class _Feed:
    def __init__(self):
        self.latest, self.listeners, self.reconnects = {}, [], 0
        self.builder = SimpleNamespace(minutes=lambda tok: [])

    def subscribe_many(self, *_):
        pass

    def push(self, tok, px, ts, recv=None):
        t = SimpleNamespace(token=tok, ltp=px, exch_ts=ts.replace(tzinfo=IST), recv_at=time.time() if recv is None else recv)
        self.latest[tok] = t
        for fn in self.listeners:
            fn(t)


class _Src:
    name, label, sig_key = "angel", "Angel One", "signal"

    def __init__(self, feed, name="angel"):
        self.feed, self.engine, self.pinned = feed, None, set()
        if name == "sahi":
            self.name, self.label, self.sig_key = "sahi", "Sahi", "signal_sahi"

    def pin(self, toks):
        self.pinned |= set(toks)


STRIKES = (100.0, 150.0, 200.0, 250.0, 300.0)


def _runner(tmp_path, name="angel", feed=None):
    feed = feed or _Feed()
    r = cb.Runner(_Src(feed, name), book=cb.Book(tmp_path / f"{name}.json"))
    r.fut = {"symbol": "NIFTY29DEC26FUT", "token": "F", "expiry": "2026-12-29", "lot_size": 65}
    r._fut_tok, r.index_tok = "F", None
    r.atr15, r.lines, r.hist15, r._day = 20.0, [], [], D
    ex = dt.date(2026, 12, 29)
    strikes = {k: {"CE": cb.Opt(f"NIFTY {k:.0f} CE", f"C{k:.0f}", k, ex, "CE", 65), "PE": cb.Opt(f"NIFTY {k:.0f} PE", f"P{k:.0f}", k, ex, "PE", 65)}
               for k in STRIKES}
    r._book = {"day": D, "expiry": ex, "strikes": strikes, "keys": sorted(strikes)}
    feed.listeners.append(r._on_tick)
    return r, feed


def _minutes(m3):
    return [(b["t"] + dt.timedelta(minutes=k), b["open"], b["high"], b["low"], b["close"]) for b in m3 for k in range(3)]


def _play(r, feed, st, mins, opt=100.0, every_tick=True):
    """Each 1-minute bar as four ticks of the future (open, high, low, close at :00.2, :15, :30, :45) and the options once a minute;
    step() right after each tick, as the loop does when a tick wakes it. Then one tick of the next minute closes the last candle."""
    for (t, o, h, l, c) in mins:
        for k in STRIKES:
            feed.push(f"C{k:.0f}", opt, t)
            feed.push(f"P{k:.0f}", opt, t)
        for sec, px in ((0.2, o), (15, h), (30, l), (45, c)):
            ts = t + dt.timedelta(seconds=sec)
            feed.push("F", px, ts)
            if every_tick or sec == 0.2:
                r.step(st, ts + dt.timedelta(milliseconds=30))
    t = mins[-1][0] + dt.timedelta(minutes=1, seconds=0.2)
    feed.push("F", mins[-1][4], t)
    r.step(st, t + dt.timedelta(milliseconds=30))
    return t


def _state(setup=None, users=None):
    st = {"users": users or {"a": {"enabled": True}}, "signal": {"day": D.isoformat(), "last15": None, "log": [], "setups": []}}
    if setup:
        st["signal"]["setups"].append({**setup, "t": cb._key(setup["t"]), "run_t": cb._key(setup["run_t"]), "high": 200, "low": 150, "state": "watching"})
    return st


def test_the_runner_buys_the_atm_call_at_the_close_in_microseconds_and_exits_at_the_stop(tmp_path):
    r, feed = _runner(tmp_path)
    m3, t = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}, "b": {"enabled": False}})
    _play(r, feed, st, _minutes(m3))
    a, b = st["users"]["a"], st["users"]["b"]
    s = st["signal"]["setups"][0]
    assert s["state"] == "CALL entry" and s["break"]["t"] == cb._key(t)
    assert a["position"]["side"] == "CALL" and a["position"]["symbol"] == "NIFTY 200 CE" and a["position"]["entry"] == 100.0 and b["position"] is None
    assert a["position"]["src"] == "angel" and s["lag_ms"] < 1000 and s["decide_us"] < 50_000          # decided at once (a few ms at most in CI)
    assert r.stats["boundaries"] > 0 and r.stats["entries"] == 1
    feed.push("C200", 80.0, T(10, 3, s=5))
    feed.push("F", a["position"]["stop"] - 0.5, T(10, 3, s=5))              # the future falls through the stop
    r.step(st, T(10, 3, s=5.05))
    assert a["position"] is None and a["trades"][0]["why"] == "STOP" and a["trades"][0]["pnl"] == round(-20.0 * a["trades"][0]["qty"], 2)


def test_only_the_people_this_runner_serves_are_traded(tmp_path):
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}, "b": {"enabled": True}})
    r._mine = {"b"}                                                         # "a" is on the other data source
    _play(r, feed, st, _minutes(m3))
    assert st["users"]["a"]["position"] is None and st["users"]["b"]["position"]["side"] == "CALL"


def test_no_live_option_price_means_no_trade(tmp_path):
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = _state(SETUP)
    _play(r, feed, st, _minutes(m3[:-1]))
    for k in STRIKES:                                                       # the options' last prices are 20 s old at the close
        feed.push(f"C{k:.0f}", 100.0, T(10, 2), recv=time.time() - 20)
        feed.push(f"P{k:.0f}", 100.0, T(10, 2), recv=time.time() - 20)
    for (t0, o, h, l, c) in _minutes(m3[-1:]):
        for sec, px in ((0.2, o), (15, h), (30, l), (45, c)):
            feed.push("F", px, t0 + dt.timedelta(seconds=sec))
    feed.push("F", 190.0, T(10, 3, s=0.2))
    r.step(st, T(10, 3, s=0.25))
    s = st["signal"]["setups"][0]
    assert st["users"]["a"]["position"] is None and s["state"] == "CALL break: no live option price, not taken"


def test_a_late_start_waits_for_the_candle_api_and_a_break_it_did_not_see_is_missed(tmp_path):
    r, feed = _runner(tmp_path)
    m3, t = _pullback(190.0)
    mins = _minutes(m3) + [(T(10, 3) + dt.timedelta(minutes=k), 190, 191, 189, 190) for k in range(3)]
    st = _state(SETUP)
    _play(r, feed, st, [m for m in mins if m[0] >= T(10, 3)])               # the app came up at 10:03: its first tick is late
    assert r._need == T(10, 3) and st["users"]["a"]["position"] is None
    assert any("read from Angel One first" in x["msg"] for x in st["signal"]["log"])
    r._apply_hist([m for m in mins if m[0] <= T(10, 4)], D)                 # the candle API's minutes (up to the one it had closed)
    r.step(st, T(10, 6, s=0.3))                                             # the 10:03 candle (closed at 10:06) is judged now
    s = st["signal"]["setups"][0]
    assert s["state"].startswith("missed") and s["break"]["t"] == cb._key(t) and st["users"]["a"]["position"] is None


def test_a_feed_gap_stops_the_judging_until_the_minutes_are_complete(tmp_path):
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    mins = _minutes(m3)
    st = _state(SETUP)
    _play(r, feed, st, [m for m in mins if m[0] < T(9, 51)])
    feed.push("F", 186.0, T(9, 51, s=40), recv=time.time() + 30)            # 30 s without a tick: the 09:51 minute may be incomplete
    assert r._need == T(9, 51)
    feed.push("F", 186.0, T(9, 54, s=0.2), recv=time.time() + 31)
    r.step(st, T(9, 54, s=0.25))
    assert r._b3 == T(9, 51) and any("read from Angel One first" in x["msg"] for x in st["signal"]["log"])
    r._apply_hist([m for m in mins if m[0] <= T(9, 53)], D)
    _play(r, feed, st, [m for m in mins if m[0] >= T(9, 54)])
    assert st["signal"]["setups"][0]["state"] == "CALL entry"               # the break at 10:03 is on time again: traded


def test_the_exit_waits_for_a_live_option_price_and_15_15_needs_no_future_price(tmp_path):
    r, feed = _runner(tmp_path)
    st = _state(None, {"a": {"enabled": True, "position": {"entered": "2026-12-22 10:03:00", "side": "CALL", "stop": 180.0, "target": 210.0,
                                                           "symbol": "NIFTY 200 CE", "token": "C200", "entry": 100.0, "qty": 650, "src": "angel"}}})
    cb.user_state(st, "a")
    r.step(st, T(15, 15, s=1))
    a = st["users"]["a"]
    assert a["position"]["exit_due"] == "15:15"                             # no live price of the option yet: it waits
    feed.push("C200", 120.0, T(15, 15, s=2))
    r.step(st, T(15, 15, s=2.05))
    assert a["position"] is None and a["trades"][0]["why"] == "15:15" and a["trades"][0]["exit"] == 120.0
    st["users"]["b"] = {"enabled": True, "position": {"entered": "2026-12-22 10:03:00", "side": "PUT", "stop": 220.0, "target": 150.0,
                                                      "symbol": "S", "token": "S1", "entry": 50.0, "qty": 65, "src": "sahi"}}
    r.step(st, T(15, 16))
    assert st["users"]["b"]["position"] is not None                         # Sahi's trade is the Sahi runner's to close


def test_option_now_takes_the_strike_nearest_the_index(tmp_path):
    r, feed = _runner(tmp_path)
    r.index_tok = "I"
    feed.push("I", 226.0, T(10, 0))
    feed.push("P250", 42.5, T(10, 0))
    o = r.option_now("PUT", D)
    assert o["token"] == "P250" and o["strike"] == 250.0 and o["ltp"] == 42.5 and o["lot"] == 65
    assert r.option_now("CALL", D) is None                                  # the 250 call has no price
    feed.push("I", 224.0, T(10, 0, s=1))
    feed.push("C200", 61.0, T(10, 0, s=1))
    assert r.option_now("CALL", D)["token"] == "C200"


def test_the_live_runner_finds_exactly_what_the_rule_finds_on_random_days(tmp_path):
    found = 0
    for seed in range(8):
        rnd = random.Random(seed)
        px, mins, drift = 25_000.0, [], 0.0
        for i in range(375):                                               # a random NIFTY-like day with trends and pullbacks
            if i % rnd.choice((20, 30, 45)) == 0:
                drift = rnd.choice((-2.5, -1.5, 0.0, 1.5, 2.5))
            o = px
            c = o + drift + rnd.gauss(0, 5)
            h, l = max(o, c) + abs(rnd.gauss(0, 3)), min(o, c) - abs(rnd.gauss(0, 3))
            mins.append((T(9, 15) + dt.timedelta(minutes=i), round(o, 2), round(h, 2), round(l, 2), round(c, 2)))
            px = c
        (tmp_path / str(seed)).mkdir()
        r, feed = _runner(tmp_path / str(seed))
        lo, hi = min(m[3] for m in mins), max(m[2] for m in mins)
        r.lines = [{"price": round(lo + (hi - lo) * f, 2), "touches": 3} for f in (0.3, 0.6, 0.9)]
        st = _state(None, {"a": {"enabled": False}})                        # nobody trades: every setup is judged to its first break
        _play(r, feed, st, mins, every_tick=False)
        end = mins[-1][0] + dt.timedelta(minutes=1)
        m3 = cb.bars(mins, D, end, 3)
        b15 = cb.bars(mins, D, end, 15)
        want = {(cb._key(x["t"]), x["kind"]) for x in cb.setups(b15, r.lines, 20.0, D)}
        got = {(s["t"], s["kind"]) for s in st["signal"]["setups"]}
        assert got == want
        for s in st["signal"]["setups"]:
            ref = cb.first_break(m3, cb._parse(s), 20.0)
            if ref is None:
                assert "break" not in s and s["state"] in ("watching", "no break by 14:30"), (seed, s)
            else:
                found += 1
                assert s["break"] == cb._brk(ref), (seed, s)
    assert found >= 3                                                       # the days did make breaks to compare


def test_sahi_keeps_the_nifty_index_options_with_strike_and_side():
    from app.providers import sahi_scrip_master as sm
    csv = ("id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,"
           "lot_size,tick_size,freeze_quantity,price_precision,price_multiplier\n"
           "2174780,,NIFTY29DEC26C25500,,,NIFTY,NSE,NFO,53295,OPTIDX,CE,29-12-2026,25500.00,65,0.05,1800,2,1\n"
           "2174781,,NIFTY29DEC26P25500,,,NIFTY,NSE,NFO,53296,OPTIDX,PE,29-12-2026,25500.00,65,0.05,1800,2,1\n"
           "2174782,,BANKNIFTY29DEC26C59000,,,BANKNIFTY,NSE,NFO,53297,OPTIDX,CE,29-12-2026,59000.00,30,0.05,900,2,1\n"
           "2174783,,RELIANCE29DEC26C1500,,,RELIANCE,NSE,NFO,53298,OPTSTK,CE,29-12-2026,1500.00,500,0.05,9000,2,1\n"
           "2026361,,NIFTY29DEC26F,,,NIFTY,NSE,NFO,58875,FUTIDX,,29-12-2026,-0.01,65,0.10,1800,2,1\n")
    rows = sm.parse_csv(csv)
    opts = [r for r in rows if r["type"] == "OPTIDX"]
    assert [(r["symbol"], r["strike"], r["opt"], r["expiry"], r["lot_size"]) for r in opts] == [
        ("NIFTY29DEC26C25500", 25500.0, "CE", "2026-12-29", 65), ("NIFTY29DEC26P25500", 25500.0, "PE", "2026-12-29", 65)]
    assert {r["type"] for r in rows} == {"OPTIDX", "FUTIDX"}               # BANKNIFTY and stock options are not kept


def test_tick_loads_the_day_in_the_background_and_manages_open_trades_meanwhile(tmp_path, monkeypatch):
    import asyncio
    import app.paper_trading.engine as eng
    monkeypatch.setattr(eng, "market_open", lambda now=None, session=None: True)
    ex = dt.date(2026, 12, 29)

    class Src(_Src):
        async def day(self, today):
            await asyncio.sleep(0)
            return {"fut": {"symbol": "NIFTY29DEC26FUT", "token": "F", "expiry": "2026-12-29", "lot_size": 65}, "index": "I", "index_exch": "NSE",
                    "expiry": ex, "options": [cb.Opt("NIFTY 200 CE", "C200", 200.0, ex, "CE", 65), cb.Opt("NIFTY 200 PE", "P200", 200.0, ex, "PE", 65)]}

        async def lines_rows(self, fut, today):
            return [], "test candles"

    feed = _Feed()
    r = cb.Runner(Src(feed), book=cb.Book(tmp_path / "b.json"))
    st = r.book.state()
    st["users"] = {"a": {"enabled": True, "position": {"entered": "2026-12-21 14:00:00", "side": "CALL", "stop": 180.0, "target": 210.0,
                                                       "symbol": "NIFTY 200 CE", "token": "C200", "entry": 100.0, "qty": 65, "src": "angel"}}}

    async def go():
        r.tick(T(9, 15, s=5))                                              # the day's contracts are loading in the background
        assert r._day is None and r._on_tick in feed.listeners
        feed.push("C200", 90.0, T(9, 15, s=6))
        r.tick(T(9, 15, s=6.1))                                            # yesterday's trade is closed meanwhile (NEXT DAY)
        await asyncio.sleep(0.05)
        r.tick(T(9, 15, s=7))
        return st["users"]["a"]

    a = asyncio.run(go())
    assert a["position"] is None and a["trades"][0]["why"] == "NEXT DAY" and a["trades"][0]["exit"] == 90.0
    assert r._day == D and r._fut_tok == "F" and r.index_tok == "I" and r._book["keys"] == [200.0] and r.lines_from == "test candles"
