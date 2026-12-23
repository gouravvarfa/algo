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


def _with_one(m3, call=True):
    """After the 10:00 break of _pullback (190 UP / 150 DOWN): a candle with the trend, then a One Red (One Green), then the candle that
    crosses it: UP 10:03 green, 10:06 red (high 197, low 191), 10:09 opens 193, goes to 198 (the entry, over 197), never under 191.5;
    DOWN 10:03 red, 10:06 green (high 149, low 143), 10:09 opens 147, at most 148, down to 142 (the entry, under 143)."""
    if call:
        more = [bar(T(10, 3), 190, 196, 189, 195), bar(T(10, 6), 195, 197, 191, 192), bar(T(10, 9), 193, 198, 191.5, 197.8)]
    else:
        more = [bar(T(10, 3), 150, 151, 144, 145), bar(T(10, 6), 145, 149, 143, 148), bar(T(10, 9), 147, 148, 142, 142.5)]
    return m3 + more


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


def test_after_a_break_the_one_red_is_a_red_after_greens_outside_the_channel_and_its_next_candle_must_do_the_work():
    # owner, 23 Dec 2026: "entry 3 minute chart par hogi one red par", "jo no follow de wahi one red le" (19 Dec)
    brk = {"t": T(10, 0), "side": "CALL", "upper": 181.67, "lower": 165.33, "slope": -1.833}
    up = [bar(T(10, 0), 188, 190, 160, 190)]                                # the breaking candle (green: it counts for the run)
    one = bar(T(10, 3), 195, 197, 191.5, 192)                               # red right after it: a One Red (high 197 over the line 179.84)
    r = cb.one_red_scan(up + [one], brk)
    assert r["one"] == {"t": T(10, 3), "high": 197, "low": 191.5} and r["fired"] is None
    for nxt, why in ((bar(T(10, 6), 191.5, 199, 191, 198), "opened at 191.50, not above the One Red's low 191.50"),
                     (bar(T(10, 6), 193, 199, 190.4, 198), "follow-through: 190.40 is more than 1 pt under the One Red's low 191.50"),
                     (bar(T(10, 6), 193, 196.9, 191, 196), "did not cross the One Red's high 197.00")):
        r = cb.one_red_scan(up + [one, nxt], brk)
        assert r["fired"] is None and r["one"] is None and why in r["dropped"][0][1], why
    r = cb.one_red_scan(up + [one, bar(T(10, 6), 193, 198, 190.6, 197.5)], brk)           # within 1 pt of the low, over the high
    assert r["fired"][0]["t"] == T(10, 3) and r["fired"][1]["t"] == T(10, 6)
    # a dropped One Red: the next green + red is the next One Red; a red after a red is none
    seq = up + [one, bar(T(10, 6), 193, 196.9, 191, 196.5), bar(T(10, 9), 196, 198, 194, 195)]
    assert cb.one_red_scan(seq, brk)["one"]["t"] == T(10, 9)
    seq = up + [one, bar(T(10, 6), 193, 196.9, 191, 192), bar(T(10, 9), 192, 194, 190, 191)]
    assert cb.one_red_scan(seq, brk)["one"] is None
    # never inside the channel: a red whose high is under the upper line carried on is no One Red
    low = [bar(T(10, 0), 170, 186, 169, 185), bar(T(10, 3), 178, 179, 172, 176)]            # line at 10:03: 179.84
    assert cb.one_red_scan(low, brk)["one"] is None
    # the red at the break itself is none; and its next candle must end by 14:30
    assert cb.one_red_scan([bar(T(10, 0), 192, 196, 189, 190)], brk)["one"] is None
    late = {**brk, "t": T(14, 21)}
    assert cb.one_red_scan([bar(T(14, 21), 188, 190, 186, 190), bar(T(14, 24), 195, 197, 189, 192)], late)["one"]["t"] == T(14, 24)
    assert cb.one_red_scan([bar(T(14, 21), 188, 190, 186, 190), bar(T(14, 24), 190, 192, 189, 191), bar(T(14, 27), 191, 197, 189, 190)],
                           late)["one"] is None                                                # 14:27's next candle would end at 14:33


def test_a_break_down_waits_for_a_one_green_under_the_channel_crossed_at_its_low():
    brk = {"t": T(10, 0), "side": "PUT", "upper": 181.67, "lower": 165.33, "slope": -1.833}
    seq = [bar(T(10, 0), 160, 161, 149, 150), bar(T(10, 3), 150, 151, 144, 145), bar(T(10, 6), 145, 149, 143, 148)]
    r = cb.one_red_scan(seq, brk)
    assert r["one"] == {"t": T(10, 6), "high": 149, "low": 143}
    assert cb.one_red_scan(seq + [bar(T(10, 9), 147, 149.9, 142, 142.5)], brk)["fired"][0]["t"] == T(10, 6)
    r = cb.one_red_scan(seq + [bar(T(10, 9), 147, 150.5, 142, 142.5)], brk)
    assert r["fired"] is None and "more than 1 pt over the One Green's high 149.00" in r["dropped"][0][1]
    r = cb.one_red_scan(seq + [bar(T(10, 9), 149, 149.5, 142, 142.5)], brk)
    assert "opened at 149.00, not under the One Green's high 149.00" in r["dropped"][0][1]


def test_the_stop_trails_along_the_r_ladder_and_old_trades_keep_their_target():
    p = {"side": "CALL", "fut_entry": 100.0, "r_pts": 10.0, "level": 0, "stop": 90.0, "target": 115.0, "entered": "2026-12-23 10:00:00"}
    assert cb.trail(p, 114.9) == [] and p["stop"] == 90.0 and p["target"] == 115.0
    assert cb.trail(p, 131.0) == [1, 2, 3] and p["stop"] == 130.0 and p["target"] == 140.0          # 1:1.5, 1:2, 1:3 at once
    assert cb.exit_reason(p, 130.0, T(11, 0, dt.date(2026, 12, 23))) == "TRAIL 1:3" and cb.exit_reason(p, 135.0, T(11, 0, dt.date(2026, 12, 23))) is None
    q = {"side": "PUT", "fut_entry": 100.0, "r_pts": 10.0, "level": 0, "stop": 110.0, "target": 85.0, "entered": "2026-12-23 10:00:00"}
    assert cb.trail(q, 85.0) == [1] and q["stop"] == 85.0 and q["target"] == 80.0
    assert cb.exit_reason(q, 85.0, T(11, 0, dt.date(2026, 12, 23))) == "TRAIL 1:1.5"
    q2 = {**q, "level": 0, "stop": 110.0}
    assert cb.exit_reason(q2, 110.0, T(11, 0, dt.date(2026, 12, 23))) == "STOP"
    old = {"side": "CALL", "stop": 90.0, "target": 120.0, "entered": "2026-12-23 10:00:00"}         # opened before the ladder
    assert cb.trail(old, 200.0) == [] and cb.exit_reason(old, 120.0, T(11, 0, dt.date(2026, 12, 23))) == "TARGET 1:2"
    assert [cb.rr_text(n) for n in (1, 2, 3, 4)] == ["1:1.5", "1:2", "1:3", "1:4"]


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


def _play(r, feed, st, mins, opt=100.0, every_tick=True, strikes=STRIKES, prices=None):
    """Each 1-minute bar as four ticks of the future (open, high, low, close at :00.2, :15, :30, :45) and the options once a minute
    (`prices`: token -> price, else `opt`); step() right after each tick, as the loop does when a tick wakes it. Then one tick of the next
    minute closes the last candle."""
    for (t, o, h, l, c) in mins:
        for k in strikes:
            for tok in (f"C{k:.0f}", f"P{k:.0f}"):
                feed.push(tok, (prices or {}).get(tok, opt), t)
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


def test_after_the_break_the_one_red_is_bought_on_the_tick_that_crosses_its_high_and_the_stop_is_its_low(tmp_path):
    # owner, 23 Dec 2026: "entry 3 minute chart par hogi one red par": the break is no entry; the One Red after it is
    r, feed = _runner(tmp_path)
    m3, t = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}, "b": {"enabled": False}})
    _play(r, feed, st, _minutes(m3))                                        # the 10:00 close breaks the channel UP
    s = st["signal"]["setups"][0]
    assert s["state"] == "waiting for a One Red" and s["break"]["t"] == cb._key(t) and st["users"]["a"]["position"] is None
    (tmp_path / "x").mkdir()
    r, feed = _runner(tmp_path / "x")
    st = _state(SETUP, {"a": {"enabled": True}, "b": {"enabled": False}})
    _play(r, feed, st, _minutes(_with_one(m3)))
    a, b = st["users"]["a"], st["users"]["b"]
    s = st["signal"]["setups"][0]
    assert s["state"] == "CALL entry" and s["entry"]["one"] == "2026-12-22 10:06" and s["entry"]["t"] == "10:09:15"
    p = a["position"]
    assert p["side"] == "CALL" and p["symbol"] == "NIFTY 200 CE" and p["entry"] == 100.0 and b["position"] is None
    assert p["fut_entry"] == 198.0 and p["stop"] == 191.0 and p["r_pts"] == 7.0 and p["level"] == 0 and p["target"] == 208.5   # 1:1.5 next
    assert p["src"] == "angel" and s["decide_us"] < 50_000 and r.stats["entries"] == 1     # decided at once (a few ms at most in CI)
    assert any("One Red 10:06 (high 197.00, low 191.00): BUY when the next candle crosses 197.00" in x["msg"] for x in st["signal"]["log"])
    feed.push("C200", 80.0, T(10, 12, s=5))
    feed.push("F", 190.5, T(10, 12, s=5))                                   # the future falls through the One Red's low
    r.step(st, T(10, 12, s=5.05))
    assert a["position"] is None and a["trades"][0]["why"] == "STOP" and a["trades"][0]["pnl"] == round(-20.0 * a["trades"][0]["qty"], 2)


def test_the_stop_trails_at_one_and_a_half_r_then_two_then_three(tmp_path):
    # owner, 23 Dec 2026: "1.5 2 3 target", "uss samay toh exit hojana chahiye" (today the future reached 1:1.5 and came back)
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}})
    _play(r, feed, st, _minutes(_with_one(m3)))
    a = st["users"]["a"]
    p = a["position"]                                                       # in at 198, stop 191: R = 7
    for px, sec in ((208.4, 1), (208.6, 2), (212.0, 3)):
        feed.push("F", px, T(10, 15, s=sec))
        r.step(st, T(10, 15, s=sec + 0.05))
    assert p["level"] == 2 and p["stop"] == 212.0 and p["target"] == 219.0  # 1:1.5 (208.5) then 1:2 (212) reached: next 1:3 at 219
    assert any("reached 1:2: stop locked at 212.00, next 1:3 at 219.00" in x["msg"] for x in a["log"])
    feed.push("C200", 107.0, T(10, 15, s=4))
    feed.push("F", 211.9, T(10, 15, s=4))
    r.step(st, T(10, 15, s=4.05))
    assert a["position"] is None and a["trades"][0]["why"] == "TRAIL 1:2" and a["trades"][0]["level"] == 2


def test_only_the_people_this_runner_serves_are_traded(tmp_path):
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    st = _state(SETUP, {"a": {"enabled": True}, "b": {"enabled": True}})
    r._mine = {"b"}                                                         # "a" is on the other data source
    _play(r, feed, st, _minutes(_with_one(m3)))
    assert st["users"]["a"]["position"] is None and st["users"]["b"]["position"]["side"] == "CALL"


def test_no_live_option_price_means_no_trade(tmp_path):
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    m3 = _with_one(m3)
    st = _state(SETUP)
    _play(r, feed, st, _minutes(m3[:-1]))
    for k in STRIKES:                                                       # the options' last prices are 20 s old at the entry
        feed.push(f"C{k:.0f}", 100.0, T(10, 8), recv=time.time() - 20)
        feed.push(f"P{k:.0f}", 100.0, T(10, 8), recv=time.time() - 20)
    feed.push("F", 193.0, T(10, 9, s=0.2))
    r.step(st, T(10, 9, s=0.25))
    feed.push("F", 198.0, T(10, 9, s=15))                                   # crosses the One Red's high
    r.step(st, T(10, 9, s=15.05))
    s = st["signal"]["setups"][0]
    assert st["users"]["a"]["position"] is None and s["state"] == "CALL One Red: no live option price, not taken"


def test_a_late_start_waits_for_the_candle_api_and_an_entry_it_did_not_see_is_missed(tmp_path):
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
    assert s["state"] == "waiting for a One Red" and s["break"]["t"] == cb._key(t)   # the break is no entry: its One Red is still to come
    # an entry crossed while the app was down is never traded late
    (tmp_path / "x").mkdir()
    r, feed = _runner(tmp_path / "x")
    mins = _minutes(_with_one(m3)) + [(T(10, 12) + dt.timedelta(minutes=k), 198, 199, 197, 198) for k in range(3)]
    st = _state(SETUP)
    _play(r, feed, st, [m for m in mins if m[0] >= T(10, 12)])
    r._apply_hist([m for m in mins if m[0] <= T(10, 13)], D)
    r.step(st, T(10, 15, s=0.3))
    s = st["signal"]["setups"][0]
    assert s["state"].startswith("missed: the One Red 10:06 was crossed in the 10:09 candle") and st["users"]["a"]["position"] is None


def test_a_feed_gap_stops_the_judging_until_the_minutes_are_complete(tmp_path):
    r, feed = _runner(tmp_path)
    m3, _ = _pullback(190.0)
    mins = _minutes(_with_one(m3))
    st = _state(SETUP)
    _play(r, feed, st, [m for m in mins if m[0] < T(9, 51)])
    feed.push("F", 186.0, T(9, 51, s=40), recv=time.time() + 30)            # 30 s without a tick: the 09:51 minute may be incomplete
    assert r._need == T(9, 51)
    feed.push("F", 186.0, T(9, 54, s=0.2), recv=time.time() + 31)
    r.step(st, T(9, 54, s=0.25))
    assert r._b3 == T(9, 51) and any("read from Angel One first" in x["msg"] for x in st["signal"]["log"])
    r._apply_hist([m for m in mins if m[0] <= T(9, 53)], D)
    _play(r, feed, st, [m for m in mins if m[0] >= T(9, 54)])
    assert st["signal"]["setups"][0]["state"] == "CALL entry"               # the One Red crossed at 10:09 is on time again: traded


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
    found = entries = 0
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
                # rule 4b: the live runner's One Red outcome is the day's own (it enters on a tick inside the candle, the replay reads the
                # closed candle, so a live entry may be on a One Red the replay drops for a later dip, never on one it does not know)
                scan = cb.one_red_scan(m3, ref)
                ones = {cb._key(o["t"]) for o, _ in scan["dropped"]} | ({cb._key(scan["fired"][0]["t"])} if scan["fired"] else set())
                name = "One Red" if ref["side"] == "CALL" else "One Green"
                if s.get("entry"):
                    entries += 1
                    assert s["entry"]["one"] in ones and s["state"] == f"{ref['side']} {name} (nobody switched on)", (seed, s)
                    assert not scan["fired"] or s["entry"]["one"] <= cb._key(scan["fired"][0]["t"]), (seed, s)
                elif scan["fired"]:
                    assert s["state"].startswith("missed"), (seed, s)        # crossed late in a minute it judged only at the minute's start
                else:
                    assert s["state"] == f"no {name} entry by 14:30", (seed, s)
    assert found >= 3                                                       # the days did make breaks to compare
    assert entries >= 3                                                     # ... and One Red entries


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
    _play(r, feed, st, _minutes(_with_one(m3)), strikes=WIDE, prices=PRICES)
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
    feed.push("C200", 80.0, T(10, 12, s=5))
    feed.push("P150", 20.0, T(10, 12, s=5))
    feed.push("P50", 1.0, T(10, 12, s=5))
    feed.push("F", p["stop"] - 0.5, T(10, 12, s=5))                         # the future falls through the stop: both books leave
    r.step(st, T(10, 12, s=5.05))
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
    m3 = _with_one(m3, call=False)                                          # ... entered on the One Green after it
    st = _state(SETUP, {"a": {"enabled": False, "sell": {"enabled": True}}})
    _play(r, feed, st, _minutes(m3), strikes=WIDE, prices=DOWN)
    a = st["users"]["a"]
    s = st["signal"]["setups"][0]
    assert a["position"] is None and s["state"] == "PUT One Green (nobody switched on)"
    p = a["sell"]["position"]
    assert p["side"] == "PUT" and p["type"] == "CE" and p["sell"]["symbol"] == "NIFTY 200 CE" and p["hedge"]["symbol"] == "NIFTY 300 CE"
    assert p["stop"] == 149.0 and p["fut_entry"] == 142.0 and p["r_pts"] == 7.0 and p["target"] == 131.5   # the One Green's high; 1:1.5 under
    (tmp_path / "x").mkdir()
    r2, feed2 = _runner(tmp_path / "x", strikes=WIDE)
    st2 = _state(SETUP, {"a": {"enabled": False, "sell": {"enabled": True}}})
    _play(r2, feed2, st2, _minutes(m3[:-1]), strikes=WIDE, prices=DOWN)
    feed2.push("C300", 0.6, T(10, 8), recv=time.time() - 30)                # the hedge's price is 30 s old at the entry
    feed2.push("C200", 9.0, T(10, 9))
    feed2.push("F", 142.0, T(10, 9, s=15))                                  # crosses the One Green's low
    r2.step(st2, T(10, 9, s=15.05))
    s2 = st2["signal"]["setups"][0]
    assert st2["users"]["a"]["sell"]["position"] is None and s2["sell_state"].startswith("PUT One Green: no live price")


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
    _play(r, feed, st, _minutes(_with_one(m3)), strikes=WIDE, prices=PRICES)
    u = st["users"]["a"]
    u["sell"]["trades"] = [{"id": "s1", "entered": "2026-12-19 10:00:00", "exited": "2026-12-19 11:00:00", "kind": "1R", "side": "CALL", "type": "PE",
                            "symbol": "NIFTY 150 PE", "hedge_symbol": "NIFTY 50 PE", "entry": 7.5, "exit": 4.0, "fut_entry": 1.0, "fut_exit": 2.0,
                            "lots": 1, "qty": 65, "why": "15:15", "pnl": 227.5, "charges": 30.0, "slippage": 130.0}]

    async def go():
        return (json.loads(cb.page_json(st, u, r, T(10, 13), book="sell")), json.loads(cb.page_json(st, u, r, T(10, 13))))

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
