"""Heikin-Ashi candles for Advanced Top Bottom (owner, 30 Dec 2026): proper HA candles (with wicks) + the MA line.

  HA close = (O + H + L + C) / 4 of the real candle.
  HA open  = (previous HA open + previous HA close) / 2, seeded on the first bar with (O + C) / 2.
  HA high  = max(real high, HA open, HA close);  HA low = min(real low, HA open, HA close)  (the wicks).

The Advanced Top Bottom line is "MA 1 of HA close", which is simply the HA close series itself; Top Bottom's swing /
entry / trailing-stop / reverse logic (app/strategy/top_bottom/backtest.py) then runs on that series, close-driven as
ever. Pure arithmetic, no I/O; unit-tested on its own.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HACandle:
    date: object
    open: float
    high: float    # max(real high, HA open, HA close) — the upper wick
    low: float     # min(real low, HA open, HA close) — the lower wick
    close: float


def heikin_ashi(dates: list, opens: list[float], highs: list[float], lows: list[float], closes: list[float]) -> list[HACandle]:
    """Real daily OHLC in, Heikin-Ashi candles out (same length, same order). high/low include the real high/low (wicks)."""
    n = len(closes)
    if not (len(dates) == len(opens) == len(highs) == len(lows) == n):
        raise ValueError("dates, opens, highs, lows, closes must be the same length")
    out: list[HACandle] = []
    prev_o: float | None = None
    prev_c: float | None = None
    for i in range(n):
        o, h, l, c = float(opens[i]), float(highs[i]), float(lows[i]), float(closes[i])
        ha_close = (o + h + l + c) / 4.0
        ha_open = (o + c) / 2.0 if prev_o is None else (prev_o + prev_c) / 2.0
        out.append(HACandle(date=dates[i], open=ha_open, high=max(h, ha_open, ha_close), low=min(l, ha_open, ha_close), close=ha_close))
        prev_o, prev_c = ha_open, ha_close
    return out


def ha_series(dates: list, opens: list[float], highs: list[float], lows: list[float], closes: list[float]):
    """Heikin-Ashi as parallel lists for the Top Bottom engine: (dates, ha_opens, ha_highs, ha_lows, ha_closes).
    ha_closes is the Advanced Top Bottom line (MA 1 of HA close); ha_highs / ha_lows are the candle's high / low (wicks)."""
    ha = heikin_ashi(dates, opens, highs, lows, closes)
    return ([x.date for x in ha], [x.open for x in ha], [x.high for x in ha], [x.low for x in ha], [x.close for x in ha])
