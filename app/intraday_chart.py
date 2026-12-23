"""The Top Bottom 15-minute chart (GET /api/instruments/{id}/candles): display only, the strategy itself is unchanged.

Until 23 Dec 2026 each ask read 10 days of 1-minute candles through pandas, walked them with iterrows and made every candle again: 0.6 s
of the event loop (laptop) on every open of the 15-minute view and every 30 s while one was open, market hours included, and every live
price and every trading decision waited behind it (owner: "charts turant open hojaye", "market open ho tab koi latency nhi aani chahiye").

Now the stored minutes are read in a worker thread, sqlite3 straight to tuples, at most every READ_EVERY seconds per contract (one read for
all viewers; only a chart with nothing read yet waits for its first read). Each earlier day's candles are made once (in that thread; their
minutes do not change), the partly shown first day once a minute (the window still starts `days` back from now), and today's are kept
between asks (chart_candles.Day): an ask costs a few dozen dictionary lookups. Same candles as engine.intraday_candles over the same
minutes (tests/test_chart_candles.py)."""
from __future__ import annotations

import asyncio
import bisect
import datetime as dt
import json
import logging
import time

from app import chart_candles
from app.live import candle_store

log = logging.getLogger(__name__)
READ_EVERY = 30.0
_M1 = dt.timedelta(minutes=1)
_J = {"ensure_ascii": False, "allow_nan": False, "separators": (",", ":")}


def _open_of(exch_seg: str) -> dt.time:
    return dt.time(9, 0) if (exch_seg or "").upper() == "MCX" else dt.time(9, 15)


def _text(rows: list[tuple], ticks: list[tuple], size: int, exch_seg: str) -> str:
    """engine.intraday_candles of these minutes as JSON text (the candles, no brackets)."""
    from app.paper_trading.engine import intraday_candles
    return ",".join(json.dumps(c, **_J) for c in intraday_candles(rows, ticks, size, exch_seg))


def _sig(rows: list[tuple]) -> tuple:
    return (len(rows), rows[0][0], rows[-1][0], sum(r[4] for r in rows)) if rows else (0,)


class _Chart:
    """One contract's stored minutes, read every READ_EVERY seconds, and its chart pieces."""

    def __init__(self, token: str, days: int):
        self.token, self.days = token, days
        self.read_at: float | None = None
        self.task: asyncio.Task | None = None
        self.version = 0
        self.stored: dict = {}            # day -> (rows, signature), days before today only
        self.ticks: dict = {}             # day -> live tick minutes of that (earlier) day
        self.parts: dict = {}             # (size, open, day) -> (key, text): the earlier days' candles
        self.today_rows: dict = {}        # minute -> stored row of today
        self.today_last: dt.datetime | None = None
        self.today_day: dt.date | None = None
        self.days_open: dict = {}         # (size, open) -> chart_candles.Day of today
        self.newest: dt.datetime | None = None

    async def read(self, since: dt.datetime, feed, today: dt.date, sizes: tuple) -> None:
        try:
            stored, today_rows = await asyncio.to_thread(self._read_rows, since, today)
        except Exception as exc:
            if self.read_at is None:
                raise
            log.warning("15-minute chart %s: stored minutes not read (%s)", self.token, str(exc)[:120])
            self.read_at = time.monotonic()
            return
        ticks: dict = {}
        try:
            for t, o, h, l, c in feed.builder.minutes(self.token):        # the earlier days' tick minutes, once per read
                n = t.replace(tzinfo=None) if t.tzinfo else t
                if since <= n and n.date() < today:
                    ticks.setdefault(n.date(), []).append((n, o, h, l, c))
        except Exception:
            ticks = {}
        self.stored, self.ticks = stored, ticks
        self.today_rows, self.today_last, self.today_day = {r[0]: r for r in today_rows}, (today_rows[-1][0] if today_rows else None), today
        self.version += 1
        self.read_at = time.monotonic()
        jobs = [(size, ex, d) for size, ex in sizes for d in self._full_days(since, today) if self._stale(size, ex, d, None)]
        if jobs:                                                           # the earlier days, made once, off the event loop
            made = await asyncio.to_thread(lambda: [(j, self._key(j[2], None), self._make(j, None)) for j in jobs])
            for (size, ex, d), key, text in made:
                self.parts[(size, _open_of(ex), d)] = (key, text)

    def _read_rows(self, since: dt.datetime, today: dt.date) -> tuple[dict, list]:
        by: dict = {}
        for r in candle_store.rows(self.token, "ONE_MINUTE", since):
            by.setdefault(r[0].date(), []).append(r)
        today_rows = by.pop(today, [])
        return {d: (rs, _sig(rs)) for d, rs in by.items() if d < today}, today_rows

    def _full_days(self, since: dt.datetime, today: dt.date) -> list:
        return sorted(d for d in set(self.stored) | set(self.ticks) if since.date() < d < today)

    def _key(self, d: dt.date, cut) -> tuple:
        rows, sig = self.stored.get(d, ([], (0,)))
        tk = self.ticks.get(d, [])
        return (sig, len(tk), tk[-1][0] if tk else None, cut)

    def _stale(self, size: int, ex: str, d: dt.date, cut) -> bool:
        hit = self.parts.get((size, _open_of(ex), d))
        return hit is None or hit[0] != self._key(d, cut)

    def _make(self, job: tuple, cut) -> str:
        size, ex, d = job
        rows = self.stored.get(d, ([], None))[0]
        tk = self.ticks.get(d, [])
        if cut is not None:
            rows = rows[bisect.bisect_left(rows, (cut,)):]
            tk = [m for m in tk if m[0] >= cut]
        return _text(rows, tk, size, ex)

    def earlier(self, size: int, ex: str, since: dt.datetime, today: dt.date) -> list[str]:
        out = []
        first = since.date()
        cut = since.replace(second=0, microsecond=0) + (_M1 if since.second or since.microsecond else dt.timedelta(0))
        if first < today and (first in self.stored or first in self.ticks):
            if self._stale(size, ex, first, cut):                          # the partly shown first day: once a minute
                self.parts[(size, _open_of(ex), first)] = (self._key(first, cut), self._make((size, ex, first), cut))
            out.append(self.parts[(size, _open_of(ex), first)][1])
        for d in self._full_days(since, today):
            if self._stale(size, ex, d, None):                             # not made at the read (a size asked for the first time)
                self.parts[(size, _open_of(ex), d)] = (self._key(d, None), self._make((size, ex, d), None))
            out.append(self.parts[(size, _open_of(ex), d)][1])
        return [p for p in out if p]

    def today_text(self, size: int, ex: str, feed, today: dt.date) -> str:
        rest = self.today_rows if self.today_day == today else {}
        tmap, conv = chart_candles.tick_minutes(feed, self.token)

        def look(k: dt.datetime):
            r = rest.get(k)
            if r is not None:
                return r                                                   # the stored (candle API) minute wins
            b = tmap.get(conv(k))
            return (k, b[0], b[1], b[2], b[3]) if b is not None else None

        known = self.newest if self.newest is not None and self.newest.date() == today else None
        lt = getattr(feed, "latest", {}).get(self.token) if feed is not None else None
        nm = chart_candles.newest_minute(tmap, conv, getattr(lt, "exch_ts", None), today, None, known)
        cand = [m for m in (self.today_last if rest else None, known, nm) if m is not None]
        newest = max(cand) if cand else None
        self.newest = newest
        o = _open_of(ex)
        day = self.days_open.get((size, o))
        if day is None:
            day = self.days_open[(size, o)] = chart_candles.Day(size, o)
        return day.json((self.version, today), today, newest, look)[1:-1]


_CHARTS: dict[tuple, _Chart] = {}


async def body(token: str, size: int, days: int, exch_seg: str, contract: str | None, feed, now: dt.datetime) -> bytes:
    """The answer of GET /api/instruments/{id}/candles: {"contract", "minutes", "candles"} as JSON bytes."""
    now = now.replace(tzinfo=None) if now.tzinfo else now
    token = str(token)
    since = now - dt.timedelta(days=days)
    today = now.date()
    ch = _CHARTS.get((token, days))
    if ch is None:
        ch = _CHARTS[(token, days)] = _Chart(token, days)
    if (ch.task is None or ch.task.done()) and (ch.read_at is None or time.monotonic() - ch.read_at >= READ_EVERY):
        ch.task = asyncio.create_task(ch.read(since, feed, today, ((size, exch_seg or "NFO"),)))
    if ch.read_at is None:
        await asyncio.shield(ch.task)                                      # the first ask waits for the first read (in a worker thread)
    parts = ch.earlier(size, exch_seg or "NFO", since, today)
    t = ch.today_text(size, exch_seg or "NFO", feed, today)
    if t:
        parts.append(t)
    return ('{"contract":' + json.dumps(contract, **_J) + ',"minutes":' + str(size) + ',"candles":[' + ",".join(parts) + "]}").encode("utf-8")
