"""Heikin-Ashi bodies (app/strategy/top_bottom/heikin_ashi.py) for Advanced Top Bottom."""
import datetime as dt
import math

import pytest

from app.strategy.top_bottom.heikin_ashi import ha_series, heikin_ashi


def approx(a, b):
    return math.isclose(a, b, abs_tol=1e-9)


def test_first_bar_seeds_open_from_real_open_close():
    d = [dt.date(2026, 1, 1)]
    ha = heikin_ashi(d, [100.0], [110.0], [90.0], [105.0])
    assert len(ha) == 1
    assert approx(ha[0].close, (100 + 110 + 90 + 105) / 4)      # 101.25
    assert approx(ha[0].open, (100 + 105) / 2)                  # 102.5 (seed)
    # with wicks: high = max(real high, ha open, ha close); low = min(real low, ...)
    assert approx(ha[0].high, max(110.0, 102.5, 101.25)) and approx(ha[0].low, min(90.0, 102.5, 101.25))


def test_second_bar_open_is_prev_ha_open_close_average():
    d = [dt.date(2026, 1, 1), dt.date(2026, 1, 2)]
    ha = heikin_ashi(d, [100.0, 105.0], [110.0, 115.0], [90.0, 100.0], [105.0, 112.0])
    assert approx(ha[1].close, (105 + 115 + 100 + 112) / 4)     # 108.0
    assert approx(ha[1].open, (102.5 + 101.25) / 2)             # 101.875
    # with wicks: high reaches the real 115, low reaches the real 100
    assert approx(ha[1].high, 115.0) and approx(ha[1].low, 100.0)


def test_ha_series_returns_parallel_lists_and_close_is_the_line():
    d = [dt.date(2026, 1, 1), dt.date(2026, 1, 2)]
    dates, o, h, l, c = ha_series(d, [100.0, 105.0], [110.0, 115.0], [90.0, 100.0], [105.0, 112.0])
    assert dates == d and len(o) == len(h) == len(l) == len(c) == 2
    assert approx(c[0], 101.25) and approx(c[1], 108.0)        # c is the MA1-of-HA-close line
    for i in range(2):                                          # every bar: low <= open,close <= high (a real body)
        assert l[i] <= o[i] <= h[i] and l[i] <= c[i] <= h[i]


def test_length_mismatch_raises():
    with pytest.raises(ValueError):
        heikin_ashi([dt.date(2026, 1, 1)], [100.0, 1.0], [110.0], [90.0], [105.0])
