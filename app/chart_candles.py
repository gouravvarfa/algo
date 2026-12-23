"""Chart candles kept between page polls (owner, 23 Dec 2026: "charts turant open hojaye", "market open ho tab koi latency nhi aani chahiye").

A chart page asks again every few seconds, and the app's trading decisions share the event loop with those answers. Making a chart's candles
from all of the day's minutes on every ask cost milliseconds each time (the Channel Break page: ~10 ms for its four charts). `Day` keeps one
day's candles of one minute series as JSON text: a completed candle is made once; on each ask only the newest two are made again (the
forming one, and the one before it in case a late tick changed its last minute), from at most 2 x size minute lookups. When the minutes it
came from are replaced (a new day, a new contract, the candle API's answer), the caller's `key` changes and it starts again.

Same candles as making them all at once from the day's minutes (channel_break.bars(partial=True), engine.intraday_candles): checked on
random days in tests/test_chart_candles.py."""
from __future__ import annotations

import datetime as dt
import math

_M1 = dt.timedelta(minutes=1)
_EPOCH = dt.datetime(1970, 1, 1)


def ts(t: dt.datetime) -> int:
    """IST wall clock encoded as UTC seconds, as every chart in the app (= calendar.timegm(t.timetuple()) for a naive whole-second time)."""
    if t.tzinfo is not None:
        t = t.replace(tzinfo=None)                    # its wall clock, as timetuple() reads it
    return (t - _EPOCH) // dt.timedelta(seconds=1)


def candle_json(t: dt.datetime, o, h, l, c) -> str | None:
    """One chart candle as the JSON text json.dumps writes for {"time", "open", "high", "low", "close"}; None if a price is not a number."""
    v = (float(o), float(h), float(l), float(c))
    if not (math.isfinite(v[0]) and math.isfinite(v[1]) and math.isfinite(v[2]) and math.isfinite(v[3])):
        return None
    r = float.__repr__
    return f'{{"time":{ts(t)},"open":{r(v[0])},"high":{r(v[1])},"low":{r(v[2])},"close":{r(v[3])}}}'


class Day:
    """One day's `size`-minute candles of one minute series, counted from `open_t` (minutes before it are not drawn; with `close_t`, nor
    minutes from it on), as a JSON array, kept between asks."""
    __slots__ = ("size", "step", "open_t", "close_t", "key", "upto", "done")

    def __init__(self, size: int, open_t: dt.time, close_t: dt.time | None = None):
        self.size, self.step, self.open_t, self.close_t = size, dt.timedelta(minutes=size), open_t, close_t
        self.key, self.upto, self.done = None, None, ""

    def _make(self, s: dt.datetime, look) -> str | None:
        o = h = l = c = None
        t = s
        for _ in range(self.size):
            m = look(t)
            t += _M1
            if m is None:
                continue
            if o is None:
                o, h, l, c = m[1], m[2], m[3], m[4]
            else:
                if m[2] > h:
                    h = m[2]
                if m[3] < l:
                    l = m[3]
                c = m[4]
        return None if o is None else candle_json(s, o, h, l, c)

    def json(self, key, day: dt.date, newest: dt.datetime | None, look) -> str:
        """The candles of `day` up to the minute `newest` (the newest minute there is; None: none yet), the forming one included, as a JSON
        array. look(t) -> (t, open, high, low, close) of the minute starting at t (naive), or None. `key` names the minutes: a new key starts
        again."""
        start = dt.datetime.combine(day, self.open_t)
        if newest is not None and self.close_t is not None:
            newest = min(newest, dt.datetime.combine(day, self.close_t) - _M1)
        if key != self.key:
            self.key, self.upto, self.done = key, start, ""
        if newest is None or newest < start or newest.date() != day:
            return "[]"
        kb = start + self.step * ((newest - start) // self.step)          # the newest candle (still forming)
        freeze = kb - self.step                                          # candles before this one are final
        if self.upto > max(freeze, start):                               # the newest minute went back: start again
            self.upto, self.done = start, ""
        done = self.done
        while self.upto < freeze:
            cj = self._make(self.upto, look)
            if cj is not None:
                done = done + "," + cj if done else cj
            self.upto += self.step
        self.done = done
        out = done
        for s in (freeze, kb):
            if s >= start and s >= self.upto:
                cj = self._make(s, look)
                if cj is not None:
                    out = out + "," + cj if out else cj
        return "[" + out + "]"


def tick_minutes(feed, token: str):
    """(the live minute builder's own {minute: [o, h, l, c]} of a token, read only; a function turning a naive IST minute into its key there):
    one minute is then one dictionary lookup, not a sorted copy of up to 1800 minutes per ask."""
    b = getattr(getattr(feed, "builder", None), "bars", None)
    d = b.get(token) if isinstance(b, dict) else None
    if d is None:
        try:
            d = {m[0]: list(m[1:]) for m in feed.builder.minutes(token)}
        except Exception:
            d = {}
    k0 = next(iter(d), None)
    tz = getattr(k0, "tzinfo", None)
    return d, ((lambda t: t.replace(tzinfo=tz)) if tz is not None else (lambda t: t))


def newest_minute(tmap: dict, conv, latest_ts, day: dt.date, close_t: dt.time | None, known: dt.datetime | None) -> dt.datetime | None:
    """The newest live minute of `day` in a builder map: the latest tick's minute when it is one (one lookup); else (an off-session tick,
    say Angel One's closing price stamped after 15:30) the newest minute before it, by one scan when nothing is `known` yet."""
    if not tmap:
        return None
    if latest_ts is not None:
        m = (latest_ts.replace(tzinfo=None) if latest_ts.tzinfo else latest_ts).replace(second=0, microsecond=0)
        if m.date() == day:
            if close_t is not None:
                m = min(m, dt.datetime.combine(day, close_t) - _M1)
            if tmap.get(conv(m)) is not None:
                return m
    if known is not None and known.date() == day:
        return None                                   # the caller keeps what it found before
    best = None
    for k in tmap:
        n = k.replace(tzinfo=None) if getattr(k, "tzinfo", None) else k
        if n.date() == day and (close_t is None or n.time() < close_t) and (best is None or n > best):
            best = n
    return best
