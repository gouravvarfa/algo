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
    assert br["stop"] == round(br["lower"] - 1, 2) and abs(br["target"] - (190.0 + 1.5 * (190.0 - br["stop"]))) < 0.02   # profit booked at 1:1.5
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
    assert cb.exit_reason(p, 211.0, T(10, 30)) == "STOP" and cb.exit_reason(p, 169.0, T(10, 30)) == "TARGET 1:1.5"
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


def _runner(tmp_path, name="angel", feed=None, strikes=STRIKES):
    feed = feed or _Feed()
    r = cb.Runner(_Src(feed, name), book=cb.Book(tmp_path / f"{name}.json"))
    r.fut = {"symbol": "NIFTY29DEC26FUT", "token": "F", "expiry": "2026-12-29", "lot_size": 65}
    r._fut_tok, r.index_tok = "F", None
    r.atr15, r.lines, r.hist15, r._day = 20.0, [], [], D
    ex = dt.date(2026, 12, 29)
    strikes = {k: {"CE": cb.Opt(f"NIFTY {k:.0f} CE", f"C{k:.0f}", k, ex, "CE", 65), "PE": cb.Opt(f"NIFTY {k:.0f} PE", f"P{k:.0f}", k, ex, "PE", 65)}
               for k in strikes}
    r._book = {"day": D, "expiry": ex, "strikes": strikes, "keys": sorted(strikes)}
    feed.listeners.append(r._on_tick)
    return r, feed


def _minutes(m3):
    return [(b["t"] + dt.timedelta(minutes=k), b["open"], b["high"], b["low"], b["close"]) for b in m3 for k in range(3)]


def _play(r, feed, st, mins, opt=100.0, every_tick=True, strikes=STRIKES, prices=None, extra=None):
    """Each 1-minute bar as four ticks of the future (open, high, low, close at :00.2, :15, :30, :45) and the options once a minute
    (`prices`: token -> price, else `opt`; `extra`: more tokens -> price, e.g. today's expiry); step() right after each tick, as the loop
    does when a tick wakes it. Then one tick of the next minute closes the last candle."""
    for (t, o, h, l, c) in mins:
        for k in strikes:
            for tok in (f"C{k:.0f}", f"P{k:.0f}"):
                feed.push(tok, (prices or {}).get(tok, opt), t)
        for tok, px in (extra or {}).items():
            feed.push(tok, px, t)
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


# ------------------------------------------------------------------------------------------------------------------ Option Selling (rule 7)
def test_black_and_implied_vol_round_trip():
    t = 4 / 365
    for cp, k in (("PE", 25650.0), ("PE", 25350.0), ("CE", 25750.0), ("CE", 26050.0)):
        px = cb.black(25700.0, k, 0.12, t, cp)
        assert abs(cb.implied_vol(px, 25700.0, k, t, cp) - 0.12) < 1e-6
    assert abs(cb.black(25700.0, 25700.0, 0.12, t, "CE") - cb.black(25700.0, 25700.0, 0.12, t, "PE")) < 1e-9   # parity at the forward
    assert cb.implied_vol(0.0, 25700.0, 25650.0, t, "PE") is None
    assert cb.implied_vol(90.0, 25700.0, 25800.0, t, "PE") is None              # under its intrinsic (100): no vol gives it


def test_the_strike_sold_is_one_out_of_the_money_and_the_hedge_300_beyond_it():
    keys = [float(k) for k in range(25000, 26601, 50)]
    assert cb.spread_strikes(keys, 25700.0, "CALL") == (25650.0, 25350.0)   # a break up: PUTs under the price
    assert cb.spread_strikes(keys, 25700.0, "PUT") == (25750.0, 26050.0)    # a break down: CALLs over it
    assert cb.spread_strikes(keys, 25050.0, "CALL") is None                 # nothing listed under the strike sold: never sold naked
    sparse = [25300.0, 25400.0, 25500.0, 25600.0, 25650.0, 25700.0, 25750.0]
    assert cb.spread_strikes(sparse, 25700.0, "CALL") == (25650.0, 25300.0)  # no 25350 listed: the nearest, the farther one on a tie
    assert cb.spread_strikes([25600.0, 25700.0], 25700.0, "CALL") is None    # no 25650 to sell


def test_the_spread_is_sized_so_the_stop_costs_the_set_risk():
    t, fwd, cp = 4 / 365, 25700.0, "PE"
    sp, hp = cb.black(fwd, 25650.0, 0.12, t, cp), cb.black(fwd, 25350.0, 0.13, t, cp)
    z = cb.spread_sizing(10_000_000, 1.0, 60.0, "CALL", sp, hp, 25650.0, 25350.0, fwd, t, 65, 25690.0)
    loss = (cb.black(fwd - 60, 25650.0, 0.12, t, cp) - sp) - (cb.black(fwd - 60, 25350.0, 0.13, t, cp) - hp)
    assert abs(z["loss_pts"] - loss) < 0.01 and 0.25 * 60 < loss < 0.5 * 60   # each leg repriced with its own implied vol
    assert z["lots"] == int(100_000 // (z["loss_pts"] * 65)) and 98_000 < z["risk_rs"] <= 100_000 and z["qty"] == z["lots"] * 65
    assert z["credit"] == round(sp - hp, 2) and not z["margin_capped"]
    assert abs(z["margin_rs"] - z["lots"] * (300 - (sp - hp) + 0.03 * 25690.0) * 65) < 1.0
    fb = cb.spread_sizing(10_000_000, 1.0, 60.0, "CALL", sp, 0.0, 25650.0, 25350.0, fwd, t, 65, 25690.0)
    assert fb["lots"] == 100_000 // (0.5 * 60 * 65) and fb["iv"][1] is None  # no implied vol of a leg: 0.5 x the stop points
    none = cb.spread_sizing(10_000_000, 1.0, 60.0, "CALL", 20.0, 25.0, 25650.0, 25350.0, fwd, t, 65, 25690.0)
    assert none["lots"] == 0 and "no sensible credit" in none["why"]
    small = cb.spread_sizing(1_000_000, 10.0, 60.0, "CALL", sp, hp, 25650.0, 25350.0, fwd, t, 65, 25690.0)
    assert small["margin_capped"] and small["margin_rs"] <= 1_000_000 and small["lots"] < 100_000 // (small["loss_pts"] * 65)


WIDE = tuple(float(k) for k in range(50, 401, 50))
PRICES = {"P150": 8.0, "P50": 0.5, "C200": 100.0, "C250": 9.0, "C350": 0.6}
DOWN = {"C200": 9.0, "C300": 0.6}                                         # a break down at 150: sell the 200 CALL, hedge the 300


def test_option_selling_takes_the_same_break_hedge_first_with_its_own_book_and_pnl(tmp_path, monkeypatch):
    monkeypatch.setattr(cb, "HEDGE_GAP", 100.0)                               # the toy strikes are 50 .. 400
    r, feed = _runner(tmp_path, strikes=WIDE)
    m3, t = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}})                            # Option Buying on: Option Selling is made on too
    _play(r, feed, st, _minutes(m3), strikes=WIDE, prices=PRICES)
    a = st["users"]["a"]
    s = st["signal"]["setups"][0]
    assert s["state"] == "CALL entry" and s["sell_state"] == "CALL entry" and r.stats["entries"] == 1 and r.stats["sell_entries"] == 1
    assert a["position"]["symbol"] == "NIFTY 200 CE"                       # Option Buying: the ATM CALL, as before
    p = a["sell"]["position"]
    assert p["side"] == "CALL" and p["type"] == "PE" and p["sell"]["symbol"] == "NIFTY 150 PE" and p["hedge"]["symbol"] == "NIFTY 50 PE"
    assert p["sell"]["entry"] == 8.0 and p["hedge"]["entry"] == 0.5 and p["credit"] == 7.5 and p["lots"] >= 1 and p["risk_rs"] <= 100_000
    assert p["stop"] == a["position"]["stop"] and p["target"] == a["position"]["target"]   # the same exits, read on the future
    msg = a["sell"]["log"][0]["msg"]
    assert msg.index("1) BUY NIFTY 50 PE") < msg.index("2) SELL NIFTY 150 PE")             # the hedge is bought first
    assert {"P150", "P50"} <= r.src.pinned
    feed.push("C200", 80.0, T(10, 3, s=5))
    feed.push("P150", 20.0, T(10, 3, s=5))
    feed.push("P50", 1.0, T(10, 3, s=5))
    feed.push("F", p["stop"] - 0.5, T(10, 3, s=5))                          # the future falls through the stop: both books leave
    r.step(st, T(10, 3, s=5.05))
    bt, sl = a["trades"], a["sell"]["trades"]
    assert a["position"] is None and a["sell"]["position"] is None and len(bt) == 1 and len(sl) == 1
    assert bt[0]["pnl"] == round(-20.0 * bt[0]["qty"], 2)                   # Option Buying's P&L ...
    assert sl[0]["why"] == "STOP" and sl[0]["pts"] == -11.5 and sl[0]["pnl"] == round(-11.5 * sl[0]["qty"], 2)   # ... and Option Selling's
    assert sl[0]["slippage"] == 2 * sl[0]["qty"] and sl[0]["charges"] > 0 and sl[0]["entry"] == 7.5 and sl[0]["exit"] == 19.0
    out = a["sell"]["log"][0]["msg"]
    assert out.startswith("EXIT STOP") and out.index("1) BUY back NIFTY 150 PE") < out.index("2) SELL NIFTY 50 PE")


def test_option_selling_runs_on_its_own_switch_and_never_without_the_hedge(tmp_path, monkeypatch):
    monkeypatch.setattr(cb, "HEDGE_GAP", 100.0)
    r, feed = _runner(tmp_path, strikes=WIDE)
    m3, _ = _pullback(150.0)                                                # a break DOWN: sell the CALL over the ATM, hedge higher
    st = _state(SETUP, {"a": {"enabled": False, "sell": {"enabled": True}}})
    _play(r, feed, st, _minutes(m3), strikes=WIDE, prices=DOWN)
    a = st["users"]["a"]
    s = st["signal"]["setups"][0]
    assert a["position"] is None and s["state"] == "PUT break (nobody switched on)"
    p = a["sell"]["position"]
    assert p["side"] == "PUT" and p["type"] == "CE" and p["sell"]["symbol"] == "NIFTY 200 CE" and p["hedge"]["symbol"] == "NIFTY 300 CE"
    (tmp_path / "x").mkdir()
    r2, feed2 = _runner(tmp_path / "x", strikes=WIDE)
    st2 = _state(SETUP, {"a": {"enabled": False, "sell": {"enabled": True}}})
    _play(r2, feed2, st2, _minutes(m3[:-1]), strikes=WIDE, prices=DOWN)
    feed2.push("C300", 0.6, T(10, 2), recv=time.time() - 30)                # the hedge's price is 30 s old at the break
    for (t0, o, h, l, c) in _minutes(m3[-1:]):
        for sec, px in ((0.2, o), (15, h), (30, l), (45, c)):
            feed2.push("F", px, t0 + dt.timedelta(seconds=sec))
    feed2.push("C200", 9.0, T(10, 3))
    feed2.push("F", 150.0, T(10, 3, s=0.2))
    r2.step(st2, T(10, 3, s=0.25))
    s2 = st2["signal"]["setups"][0]
    assert st2["users"]["a"]["sell"]["position"] is None and s2["sell_state"].startswith("PUT break: no live price")


def test_the_selling_exit_waits_for_both_legs(tmp_path):
    r, feed = _runner(tmp_path, strikes=WIDE)
    pos = {"entered": "2026-12-22 10:03:00", "side": "CALL", "type": "PE", "stop": 180.0, "target": 210.0, "qty": 650, "lots": 10, "src": "angel",
           "sell": {"symbol": "NIFTY 150 PE", "token": "P150", "strike": 150.0, "entry": 8.0},
           "hedge": {"symbol": "NIFTY 50 PE", "token": "P50", "strike": 50.0, "entry": 0.5}}
    st = _state(None, {"a": {"enabled": False, "sell": {"enabled": True, "position": pos}}})
    cb.user_state(st, "a")
    feed.push("P150", 3.0, T(15, 15, s=1))
    r.step(st, T(15, 15, s=1.05))
    b = st["users"]["a"]["sell"]
    assert b["position"]["exit_due"] == "15:15" and "NIFTY 50 PE" in b["log"][0]["msg"]   # the hedge has no price yet: nothing leaves alone
    feed.push("P50", 0.2, T(15, 15, s=2))
    r.step(st, T(15, 15, s=2.05))
    assert b["position"] is None and b["trades"][0]["pnl"] == round(((8.0 - 3.0) + (0.2 - 0.5)) * 650, 2) and st["users"]["a"]["trades"] == []


def test_the_page_shows_each_tab_its_own_book(tmp_path, monkeypatch):
    import asyncio
    import json
    monkeypatch.setattr(cb, "HEDGE_GAP", 100.0)
    r, feed = _runner(tmp_path, strikes=WIDE)
    m3, _ = _pullback(190.0)
    st = r.book.state()
    st.update(_state(SETUP, {"a": {"enabled": True}}))
    _play(r, feed, st, _minutes(m3), strikes=WIDE, prices=PRICES)
    u = st["users"]["a"]
    u["sell"]["trades"] = [{"id": "s1", "entered": "2026-12-19 10:00:00", "exited": "2026-12-19 11:00:00", "kind": "1R", "side": "CALL", "type": "PE",
                            "symbol": "NIFTY 150 PE", "hedge_symbol": "NIFTY 50 PE", "entry": 7.5, "exit": 4.0, "fut_entry": 1.0, "fut_exit": 2.0,
                            "lots": 1, "qty": 65, "why": "15:15", "pnl": 227.5, "charges": 30.0, "slippage": 130.0}]

    async def go():
        return (json.loads(cb.page_json(st, u, r, T(10, 4), book="sell")), json.loads(cb.page_json(st, u, r, T(10, 4))))

    sell, buy = asyncio.run(go())
    assert sell["book"] == "sell" and buy["book"] == "buy" and sell["enabled"] and buy["enabled"]
    assert sell["position"]["sell"]["symbol"] == "NIFTY 150 PE" and sell["position"]["hedge"]["ltp"] == 0.5 and sell["position"]["open_pnl"] is not None
    assert buy["position"]["symbol"] == "NIFTY 200 CE" and buy["count"] == 0 and buy["booked"] == 0
    assert sell["count"] == 1 and sell["booked"] == 227.5 and sell["net"] == round(227.5 - 160.0, 2)          # the P&L never mixed
    assert sell["options"]["PUT"]["symbol"] == "NIFTY 150 PE" and sell["options"]["PUT"]["held"] and sell["options"]["PUT"]["hedge"]["symbol"] == "NIFTY 50 PE"
    assert sell["options"]["CALL"]["symbol"] == "NIFTY 250 CE" and sell["options"]["CALL"]["hedge"]["symbol"] == "NIFTY 350 CE"
    assert all(isinstance(sell["options"][s]["hedge"]["candles"], list) for s in ("CALL", "PUT"))         # the hedge's own chart, shown now
    assert buy["options"]["CALL"]["symbol"] == "NIFTY 200 CE" and "hedge" not in buy["options"]["CALL"]
    assert sell["candles3"] == buy["candles3"] and sell["setups"] == buy["setups"]                             # the same breaks


# ------------------------------------------------------------------------------------------------- the option charts hold their strike
def test_the_option_charts_hold_their_strike_near_the_halfway_mark(tmp_path):
    # owner, 23 Dec 2026: "ajj put ki candel sari nhi dikh rahi", "wah uppar niche horaha hai": the charts flipped between two strikes
    r, feed = _runner(tmp_path)
    r.index_tok = "I"
    at = T(11, 40)
    seen = []
    for px in (170, 180, 186, 170, 166, 164):                   # 175 is halfway between 150 and 200: it moves 10 pts past it (185 / 165)
        feed.push("I", px, at)
        seen.append(r._chart_atm(D))
    assert seen == [150, 150, 200, 200, 200, 150]
    assert cb.ATM_HOLD == 10.0
    # NIFTY's tick a minute old: its own price still counts (before, the future, ~35 pts higher, stood in and moved the charts a strike)
    feed.push("I", 160, at, recv=time.time() - 120)
    feed.push("F", 205, at)
    assert r._chart_atm(D) == 150
    # the entry is unchanged: the strike nearest NIFTY at the break, from a fresh price only (here the future, NIFTY's tick being old)
    feed.push("C200", 12.5, at)
    assert r.option_now("CALL", D)["strike"] == 200


def test_without_a_nifty_price_the_option_charts_read_the_future(tmp_path):
    r, feed = _runner(tmp_path)
    r.index_tok = "I"
    feed.push("F", 205, T(9, 20))
    assert r._chart_atm(D) == 200
    r._book = None
    assert r._chart_atm(D) is None


def test_an_empty_or_failed_option_candle_ask_keeps_the_minutes_and_asks_again_soon(tmp_path):
    import asyncio
    import pandas as pd
    import pytest

    r, _ = _runner(tmp_path)
    rows = [(T(9, 15), 100.0, 101.0, 99.0, 100.5), (T(9, 16), 100.5, 102.0, 100.0, 101.5)]
    r._opt_cache["P150"] = (time.monotonic() - 700, rows, {x[0]: x for x in rows}, rows[-1][0])

    class Engine:
        def __init__(self, out):
            self.out = out

        async def _candles(self, *_a, **_k):
            if isinstance(self.out, Exception):
                raise self.out
            return self.out

    def again_in():
        return cb.OPT_REFRESH - (time.monotonic() - r._opt_cache["P150"][0])

    r.src.engine = Engine(pd.DataFrame())                        # nothing came back
    asyncio.run(r._load_opt("P150", 1))
    assert r._opt_cache["P150"][1] == rows and r._opt_cache["P150"][3] == rows[-1][0]        # the morning's minutes stay
    assert 0 < again_in() <= cb.OPT_RETRY                                                     # asked again in 30 s, not in 10 minutes

    r.src.engine = Engine(RuntimeError("Angel One refused (HTTP 403)"))
    with pytest.raises(RuntimeError):
        asyncio.run(r._load_opt("P150", 1))
    assert r._opt_cache["P150"][1] == rows and 0 < again_in() <= cb.OPT_RETRY

    idx = pd.DatetimeIndex([pd.Timestamp(T(9, 15)), pd.Timestamp(T(9, 17))])
    r.src.engine = Engine(pd.DataFrame({"open": [1.0, 2.0], "high": [1.5, 2.5], "low": [0.5, 1.5], "close": [1.2, 2.2]}, index=idx))
    asyncio.run(r._load_opt("P150", 1))
    assert [x[0] for x in r._opt_cache["P150"][1]] == [T(9, 15), T(9, 17)] and again_in() > cb.OPT_REFRESH - 5


def test_the_option_charts_minutes_are_asked_ahead_one_at_a_time_and_never_before_the_decisions_minutes(tmp_path, monkeypatch):
    # owner, 23 Dec 2026: "matlab abhi hi aajaye uss strike ka chart", "dekhna data turant aana chahiye": the CALL / PUT of both tabs, Option
    # Selling's hedges and this runner's open trades are asked from the candle API before any page opens; one ask at a time (after the
    # 12:40 deploy a burst of six made Angel One refuse and pause every candle ask), after the decisions' own minutes; the loop never waits
    import asyncio
    import json
    import pandas as pd

    monkeypatch.setattr(cb, "HEDGE_GAP", 100.0)
    monkeypatch.setattr(cb, "OPT_GAP", 0.0)
    r, feed = _runner(tmp_path, strikes=WIDE)
    r.index_tok = "I"
    asked, inflight, most = [], [0], [0]
    refuse = set()
    df = pd.DataFrame({"open": [1.0], "high": [1.5], "low": [0.5], "close": [1.2]}, index=pd.DatetimeIndex([pd.Timestamp(T(9, 15))]))

    class Engine:
        async def _candles(self, _exch, tok, *_a, **_k):
            asked.append(tok)
            inflight[0] += 1
            most[0] = max(most[0], inflight[0])
            await asyncio.sleep(0.001)
            inflight[0] -= 1
            if tok in refuse:
                raise RuntimeError("Angel One refused (HTTP 403)")
            return df

    r.src.engine = Engine()
    st = r.book.state()
    st["users"] = {"a": {"enabled": True, "position": {"token": "C300"}},                                   # an open trade here: its option too
                   "b": {"sell": {"position": {"src": "sahi", "sell": {"token": "P100"}, "hedge": {"token": "P50"}}}}}   # Sahi's runner's
    feed.push("I", 205, T(11, 40))                                    # ATM 200

    async def go(*times):
        for t in times:
            r._warm_charts(t)
            await asyncio.sleep(0.1)

    r._need = T(11, 30)                                               # the decisions wait for their own minutes: the charts wait too
    asyncio.run(go(T(11, 40)))
    assert asked == []
    r._need = None
    asyncio.run(go(T(11, 40), T(11, 41)))                             # a minute later: nothing is asked again
    # Option Buying: the 200 CALL / PUT; Option Selling: a break down sells the 250 CALL (hedge 350), a break up the 150 PUT (hedge 50)
    assert sorted(asked) == ["C200", "C250", "C300", "C350", "P150", "P200", "P50"] and most[0] == 1               # one at a time
    hedge = json.loads(r.option_charts_json(T(11, 41), "sell"))["CALL"]["hedge"]
    assert hedge["symbol"] == "NIFTY 350 CE" and hedge["candles"]                                          # in hand when the page opens

    # a refusal ends the round: nothing more is asked then, the rest come again OPT_RETRY seconds later (not 10 minutes)
    asked.clear()
    for tok in list(r._opt_cache):
        r._opt_again_soon(tok)
        r._opt_cache[tok] = (r._opt_cache[tok][0] - cb.OPT_RETRY - 1, *r._opt_cache[tok][1:])         # all due again
    refuse.add("C200")
    asyncio.run(go(T(11, 52)))
    assert asked == ["C200"] and all(0 < cb.OPT_REFRESH - (time.monotonic() - r._opt_cache[t][0]) <= cb.OPT_RETRY for t in r._opt_cache)
    r._book = None
    r._warm_charts(T(11, 53))                                         # no contracts yet (a fresh start): nothing to ask, no error


# ------------------------------------------------------------------------------------------------------------------ Expiry Break (rule 8)
def test_expiry_break_rules_with_the_run_in_the_money_delta_and_a_stop_that_trails():
    assert cb.with_run("1R", "CALL") and not cb.with_run("1R", "PUT") and cb.with_run("1G", "PUT") and not cb.with_run("1G", "CALL")
    assert cb.with_run("R25850", "CALL") and not cb.with_run("R25850", "PUT")          # a rejection at a resistance came after a move up
    keys = [float(k) for k in range(25000, 26001, 50)]
    assert cb.itm_strike(keys, 25500.0, "CALL") == 25400.0 and cb.itm_strike(keys, 25500.0, "PUT") == 25600.0
    assert cb.itm_strike(keys, 25050.0, "CALL") is None                                # 24950 is not listed
    t = 4 / (365 * 24)                                                                 # four hours to the expiry
    for cp, k in (("CE", 25400.0), ("PE", 25600.0)):
        px = cb.black(25500.0, k, 0.15, t, cp)
        num = abs(cb.black(25501.0, k, 0.15, t, cp) - cb.black(25499.0, k, 0.15, t, cp)) / 2
        assert abs(cb.itm_delta(px, 25500.0, k, t, cp) - num) < 0.01 and 0.8 < num < 0.95
    assert cb.itm_delta(99.0, 25500.0, 25400.0, t, "CE") == 1.0                         # at / under its intrinsic: moves like the future
    assert cb.itm_delta(5000.0, 25500.0, 25400.0, t, "CE") == cb.DELTA                  # no vol gives it: the plain estimate
    z = cb.sizing(10_000_000, 1.0, 20.0, 65, 150.0, delta=1.0)
    assert z["lots"] == 76 and z["risk_rs"] == 76 * 20.0 * 65                           # sized by its own delta

    p = {"side": "CALL", "rule_entry": 200.0, "r_pts": 20.0, "stop": 179.0, "stop0": 179.0, "best": 0.0, "entered": "2026-12-22 10:03:00"}
    assert cb.exp_exit_reason(p, 179.0, T(10, 30)) == "STOP"
    assert not cb.trail_stop(p, 225.0) and p["stop"] == 179.0 and p["best"] == 25.0    # 1.25 x the stop distance: not yet
    assert cb.trail_stop(p, 230.0) and p["stop"] == 200.0                              # 1.5 x: the stop to the entry
    assert cb.exp_exit_reason(p, 199.5, T(11, 0)) == "BREAKEVEN"
    assert cb.trail_stop(p, 245.0) and p["stop"] == 215.0                              # then 1.5 x the stop distance behind the best close
    assert not cb.trail_stop(p, 230.0) and p["stop"] == 215.0 and p["best"] == 45.0    # never back
    assert cb.exp_exit_reason(p, 214.0, T(11, 0)) == "TRAIL STOP" and cb.exp_exit_reason(p, 220.0, T(11, 0)) is None
    assert cb.exp_exit_reason(p, 220.0, T(15, 15)) == "15:15" and cb.exp_exit_reason(p, 220.0, T(9, 20, dt.date(2026, 12, 23))) == "NEXT DAY"
    q = {"side": "PUT", "rule_entry": 200.0, "r_pts": 10.0, "stop": 210.0, "stop0": 210.0, "best": 0.0, "entered": "2026-12-22 10:03:00"}
    assert cb.exp_exit_reason(q, 210.5, T(10, 30)) == "STOP" and cb.trail_stop(q, 180.0) and q["stop"] == 195.0
    e = {"expiry": "2026-12-22"}
    assert not cb._expired(e, T(15, 29)) and cb._expired(e, T(15, 30)) and cb._expired(e, T(9, 20, dt.date(2026, 12, 23)))


def _expiry_runner(tmp_path, **kw):
    """_runner on an expiry day: today's (D's) options too, tokens XC / XP."""
    r, feed = _runner(tmp_path, **kw)
    s0 = {k: {"CE": cb.Opt(f"NIFTY {k:.0f} CE (today)", f"XC{k:.0f}", k, D, "CE", 65), "PE": cb.Opt(f"NIFTY {k:.0f} PE (today)", f"XP{k:.0f}", k, D, "PE", 65)}
          for k in STRIKES}
    r._book0 = {"day": D, "expiry": D, "strikes": s0, "keys": sorted(s0)}
    return r, feed


TODAY = {"XC100": 90.2, "XP300": 110.0}          # the future 190 at the break: ATM 200, today's 100 CALL / 300 PUT are 100 points in the money


def test_expiry_break_buys_todays_in_the_money_call_and_trails_its_stop_with_its_own_pnl(tmp_path):
    r, feed = _expiry_runner(tmp_path)
    m3, _ = _pullback(190.0)
    br = cb.first_break(m3, SETUP, 20.0)
    st = _state(SETUP, {"a": {"enabled": True}})                            # Option Buying on: Expiry Break is made on too
    _play(r, feed, st, _minutes(m3), extra=TODAY)
    a = st["users"]["a"]
    s = st["signal"]["setups"][0]
    p = a["expiry"]["position"]
    assert s["state"] == "CALL entry" and s["exp_state"] == "CALL entry" and r.stats["exp_entries"] == 1 and s["exp_decide_us"] < 50_000
    assert a["position"]["symbol"] == "NIFTY 200 CE"                       # Option Buying: next week's ATM CALL, as before
    assert p["symbol"] == "NIFTY 100 CE (today)" and p["strike"] == 100.0 and p["atm"] == 200.0 and p["expiry"] == D.isoformat()
    rp = round(190.0 - br["stop"], 2)
    assert p["entry"] == 90.2 and p["delta"] == 1.0 and p["rule_entry"] == 190.0 and p["stop"] == p["stop0"] == br["stop"] and p["r_pts"] == rp
    assert p["be_at"] == round(190.0 + 1.5 * rp, 2) and "target" not in p and p["lots"] == int(100_000 // (rp * 65)) and "XC100" in r.src.pinned
    assert a["expiry"]["log"][0]["msg"].startswith("BUY NIFTY 100 CE (today)")
    up = round(190.0 + 2 * rp, 2)
    feed.push("F", up, T(10, 3, s=40))                                      # 2 x the stop distance in profit ...
    r.step(st, T(10, 3, s=40.05))
    assert p["stop"] == p["stop0"]                                          # ... but the 10:03 minute has not closed yet
    feed.push("XC100", 90.2 + 2 * rp, T(10, 4))
    feed.push("F", up, T(10, 4, s=0.2))
    r.step(st, T(10, 4, s=0.25))
    assert p["best"] == round(2 * rp, 2) and abs(p["stop"] - (190.0 + 0.5 * rp)) < 0.011 and p["trailing"] and p["best_upto"] == "2026-12-22 10:03"
    assert a["expiry"]["log"][0]["msg"].startswith("stop moved to") and p["mark"] == 90.2 + 2 * rp
    feed.push("XC100", 120.0, T(10, 5, s=10))
    feed.push("F", p["stop"] - 0.5, T(10, 5, s=10))                         # back through the trailed stop
    r.step(st, T(10, 5, s=10.05))
    tr = a["expiry"]["trades"][0]
    assert a["expiry"]["position"] is None and tr["why"] == "TRAIL STOP" and tr["exit"] == 120.0 and tr["stop0"] < tr["stop"]
    assert tr["pnl"] == round((120.0 - 90.2) * tr["qty"], 2) and len(a["expiry"]["trades"]) == 1
    assert all(t["symbol"] == "NIFTY 200 CE" for t in a["trades"]) and a["sell"]["trades"] == []      # each book its own P&L
    assert p["id"] not in r._trail_upto


def test_expiry_break_takes_only_the_break_with_the_run_on_its_own_switch_and_only_on_an_expiry_day(tmp_path):
    r, feed = _expiry_runner(tmp_path)
    m3, _ = _pullback(150.0)                                                # a PUT break of a One Red: against the rally
    st = _state(SETUP, {"a": {"enabled": True}})
    _play(r, feed, st, _minutes(m3), extra=TODAY)
    a, s = st["users"]["a"], st["signal"]["setups"][0]
    assert s["state"] == "PUT entry" and a["position"]["side"] == "PUT"     # Option Buying takes it ...
    assert a["expiry"]["position"] is None and s["exp_state"] == "PUT break against the 1R run: not taken"   # ... Expiry Break does not
    m3, _ = _pullback(190.0)
    for i, (users, want) in enumerate((({"a": {"enabled": True, "expiry": {"enabled": False}}}, "CALL break (nobody switched on)"),
                                       ({"a": {"enabled": False, "expiry": {"enabled": True}}}, "CALL entry"))):
        (tmp_path / f"s{i}").mkdir()
        r, feed = _expiry_runner(tmp_path / f"s{i}")
        st = _state(SETUP, users)
        _play(r, feed, st, _minutes(m3), extra=TODAY)
        s = st["signal"]["setups"][0]
        assert s["exp_state"] == want and (st["users"]["a"]["expiry"]["position"] is not None) == (want == "CALL entry")
    assert s["state"] == "CALL break (nobody switched on)" and st["users"]["a"]["position"] is None         # Option Buying off: its own switch
    (tmp_path / "x").mkdir()
    r, feed = _runner(tmp_path / "x")                                       # not an expiry day: no options end today
    st = _state(SETUP, {"a": {"enabled": True}})
    _play(r, feed, st, _minutes(m3))
    s = st["signal"]["setups"][0]
    assert s["state"] == "CALL entry" and s["exp_state"] == "not an expiry day" and st["users"]["a"]["expiry"]["position"] is None
    assert r.option_itm("CALL", D) is None


def test_expiry_break_waits_for_a_fresh_price_and_closes_an_expired_option_at_its_last_price(tmp_path):
    r, feed = _expiry_runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": False, "expiry": {"enabled": True}}})
    _play(r, feed, st, _minutes(m3[:-1]), extra=TODAY)
    feed.push("XC100", 90.2, T(10, 2), recv=time.time() - 20)              # today's 100 CALL: its price 20 s old at the close
    for (t0, o, h, l, c) in _minutes(m3[-1:]):
        for sec, px in ((0.2, o), (15, h), (30, l), (45, c)):
            feed.push("F", px, t0 + dt.timedelta(seconds=sec))
    feed.push("F", 190.0, T(10, 3, s=0.2))
    r.step(st, T(10, 3, s=0.25))
    s = st["signal"]["setups"][0]
    assert st["users"]["a"]["expiry"]["position"] is None and s["exp_state"] == "CALL break: no live price of today's in-the-money CALL, not taken"
    pos = {"id": "e1", "entered": "2026-12-22 13:00:00", "side": "CALL", "rule_entry": 200.0, "r_pts": 10.0, "stop": 195.0, "stop0": 190.0,
           "be_at": 215.0, "best": 20.0, "best_upto": "2026-12-22 15:10", "symbol": "NIFTY 100 CE (today)", "token": "XC100", "strike": 100.0,
           "expiry": "2026-12-22", "entry": 90.0, "mark": 104.5, "qty": 650, "lots": 10, "src": "angel"}
    (tmp_path / "y").mkdir()
    r3, _ = _runner(tmp_path / "y")
    st3 = _state(None, {"a": {"enabled": False, "expiry": {"enabled": True, "position": pos}}})
    cb.user_state(st3, "a")
    r3.step(st3, T(9, 16, dt.date(2026, 12, 23)))                            # the app was down through the expiry: no price left
    b = st3["users"]["a"]["expiry"]
    assert b["position"] is None and b["trades"][0]["why"] == "NEXT DAY" and b["trades"][0]["exit"] == 104.5
    assert "has expired with no live price" in b["log"][1]["msg"] and b["trades"][0]["pnl"] == round(14.5 * 650, 2)


def test_the_expiry_break_page_shows_its_own_book_and_todays_in_the_money_charts(tmp_path):
    import asyncio
    import json
    r, feed = _expiry_runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = r.book.state()
    st.update(_state(SETUP, {"a": {"enabled": True}}))
    _play(r, feed, st, _minutes(m3), extra=TODAY)
    u = st["users"]["a"]

    async def go():
        return json.loads(cb.page_json(st, u, r, T(10, 4), book="expiry")), json.loads(cb.page_json(st, u, r, T(10, 4)))

    ex, buy = asyncio.run(go())
    assert ex["book"] == "expiry" and ex["enabled"] and ex["expiry"] == {"date": D.isoformat(), "today": True} and "expiry" not in buy
    assert ex["position"]["symbol"] == "NIFTY 100 CE (today)" and ex["position"]["ltp"] == 90.2 and ex["position"]["open_pnl"] == 0.0
    assert buy["position"]["symbol"] == "NIFTY 200 CE" and ex["count"] == 0 and ex["setups"][0]["exp_state"] == "CALL entry"
    assert ex["options"]["CALL"]["symbol"] == "NIFTY 100 CE (today)" and ex["options"]["CALL"]["held"]
    assert ex["options"]["PUT"]["symbol"] == "NIFTY 300 PE (today)" and not ex["options"]["PUT"]["held"]
    assert ex["rules"]["itm"] == 100.0 and ex["rules"]["trail_at"] == 1.5 and ex["rules"]["trail_gap"] == 1.5
    assert ex["candles3"] == buy["candles3"] and ex["setups"] == buy["setups"]                                # the same breaks
    r._book0 = None                                                         # another day: next week's contracts, the next expiry
    assert r.expiry_info(D) == {"date": "2026-12-29", "today": False}

    async def other_day():
        return json.loads(r.option_charts_json(T(10, 4), "expiry"))

    other = asyncio.run(other_day())                                        # its charts: next week's 100 points in the money (held: its own)
    assert other["CALL"]["symbol"] == "NIFTY 100 CE (today)" and other["PUT"]["symbol"] == "NIFTY 300 PE"


def test_both_sources_hand_over_the_options_that_end_today_on_an_expiry_day(monkeypatch):
    import asyncio
    from app.options import master
    nxt = dt.date(2026, 12, 29)

    def c(k, ot, ex):
        return SimpleNamespace(symbol=f"N{ex:%d}{k}{ot}", token=f"{ex:%d}{k}{ot}", strike=k, expiry=ex, option_type=ot, lot_size=65)

    info = SimpleNamespace(contracts=[c(25500, "CE", D), c(25500, "CE", nxt), c(25600, "PE", D)])
    monkeypatch.setattr(master, "load_underlying", lambda sym: info)
    monkeypatch.setattr(master, "expiries", lambda i: sorted({x.expiry for x in i.contracts}))
    monkeypatch.setattr(cb, "future_contract", lambda today, path=None: {"symbol": "NIFTY29DEC26FUT", "token": "F", "expiry": "2026-12-29", "lot_size": 65})
    d = asyncio.run(cb.AngelSource(None).day(D))
    assert d["expiry"] == nxt and [o.token for o in d["options"]] == ["2925500CE"]               # Option Buying / Selling: next week's
    assert d["expiry0"] == D and sorted(o.token for o in d["options0"]) == ["2225500CE", "2225600PE"]   # Expiry Break: today's
    d = asyncio.run(cb.AngelSource(None).day(dt.date(2026, 12, 23)))
    assert d["expiry0"] is None and d["options0"] == []


def test_a_failure_in_expiry_break_never_stops_channel_breaks_own_books(tmp_path, monkeypatch):
    r, feed = _expiry_runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}})

    def boom(*_a, **_k):
        raise RuntimeError("test")

    monkeypatch.setattr(r, "_exp_entry", boom)
    _play(r, feed, st, _minutes(m3), extra=TODAY)
    a, s = st["users"]["a"], st["signal"]["setups"][0]
    assert s["state"] == "CALL entry" and a["position"]["symbol"] == "NIFTY 200 CE" and s["exp_state"].startswith("not taken: an error")
    a["expiry"]["position"] = {"src": "angel"}                              # a broken expiry trade: its exit fails ...
    monkeypatch.setattr(r, "_exit_exp", boom)
    feed.push("C200", 80.0, T(10, 3, s=5))
    feed.push("F", a["position"]["stop"] - 0.5, T(10, 3, s=5))
    r.step(st, T(10, 3, s=5.05))
    assert a["position"] is None and a["trades"][0]["why"] == "STOP"        # ... Option Buying's trade still leaves at its stop
    r._pin(D)                                                               # and the strikes are still kept live
    assert "C200" in r.src.pinned


def test_manual_break_opens_a_paper_trade_at_the_live_price(tmp_path):
    r, feed = _runner(tmp_path)                                              # fut 25xx-like here: strikes are 100..300, spot from F
    r.hist15 = [{"t": T(9, 30), "open": 240.0, "high": 260.0, "low": 230.0, "close": 250.0}]
    feed.push("F", 226.0, T(10, 0))                                          # live future price = the entry
    feed.push("P250", 42.5, T(10, 0))                                        # nearest PE to the spot has a price
    st = _state()
    u = cb.user_state(st, "a")
    out = r.manual_break(u, T(10, 0, s=1), "PUT")
    assert out["ok"] and out["side"] == "PUT" and out["entry"] == 226.0
    assert out["stop"] > 226.0 and out["target"] < 226.0                    # PUT: stop above, target below (1:1.5)
    assert abs((226.0 - out["target"]) - 1.5 * (out["stop"] - 226.0)) < 0.1
    assert u["position"] is not None and u["position"]["symbol"] == "NIFTY 250 PE" and u["position"]["side"] == "PUT"
    assert u["position"]["entry"] == 42.5 and u["position"]["stop"] == out["stop"]


def test_headroom_guard_skips_a_break_with_a_level_just_ahead(tmp_path):
    r, _feed = _runner(tmp_path)
    # a CALL break at 25,409.90 with R2 only ~3 pts above (28 Dec's fake) -> blocked; with room -> taken
    br = {"side": "CALL", "entry": 25_409.9}
    r.lines = [{"price": 25_413.0, "touches": 6}, {"price": 25_300.0, "touches": 4}]
    assert r._headroom(br) == round(25_413.0 - 25_409.9, 2)                  # 3.1 pts ahead, < HEADROOM -> blocked
    r.lines = [{"price": 25_450.0, "touches": 6}]                            # 40 pts of room
    assert r._headroom(br) is None
    pbr = {"side": "PUT", "entry": 25_320.0}                                 # a down break with S1 just below -> blocked
    r.lines = [{"price": 25_312.0, "touches": 4}]
    assert r._headroom(pbr) == 8.0
    r.lines = []                                                            # no lines -> never blocks
    assert r._headroom(pbr) is None
