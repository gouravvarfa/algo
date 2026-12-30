"""Realistic slippage-from-depth (app/options/slippage.py): pure, no live data."""
import math

import pytest

from app.options.slippage import fill, fill_slippage, mid_price, spread

BIDS = [(100.0, 1000), (99.95, 2000), (99.90, 5000)]      # price descending, best first
ASKS = [(100.10, 1500), (100.15, 3000), (100.20, 4000)]   # price ascending, best first


def approx(a, b):
    return math.isclose(a, b, abs_tol=1e-4)


def test_mid_and_spread():
    assert approx(mid_price(BIDS, ASKS), 100.05)
    assert approx(spread(BIDS, ASKS), 0.10)
    assert mid_price([], [], ltp=42.0) == 42.0            # no book -> ltp anchors the mid
    assert spread([], ASKS) is None


def test_sell_at_best_bid_is_half_spread():
    # sell 1000 fills at the best bid 100.0; slip = mid - fill = 0.05
    assert approx(fill_slippage(BIDS, ASKS, 1000, "sell"), 0.05)


def test_buy_at_best_ask_is_half_spread():
    assert approx(fill_slippage(BIDS, ASKS, 1500, "buy"), 0.05)


def test_sell_walks_two_levels():
    # 1000@100.0 + 1000@99.95 -> avg 99.975 -> slip 0.075
    assert approx(fill_slippage(BIDS, ASKS, 2000, "sell"), 0.075)


def test_buy_walks_two_levels():
    # 1500@100.10 + 1500@100.15 -> avg 100.125 -> slip 0.075
    assert approx(fill_slippage(BIDS, ASKS, 3000, "buy"), 0.075)


def test_bigger_order_slips_more():
    small = fill_slippage(BIDS, ASKS, 1000, "sell")
    big = fill_slippage(BIDS, ASKS, 6000, "sell")
    assert big > small                                     # walking deeper into the book costs more


def test_beyond_visible_depth_adds_impact():
    # total visible bid qty = 8000; asking to sell 10000 must slip MORE than consuming just the book
    within = fill_slippage(BIDS, ASKS, 8000, "sell")
    beyond = fill_slippage(BIDS, ASKS, 10000, "sell")
    assert beyond > within
    assert beyond > 0.10                                   # clearly past a single best-level half-spread


def test_no_book_on_our_side_falls_back():
    # selling but no bids: half of the fallback tick spread, not a crash
    s = fill_slippage([], ASKS, 1000, "sell")
    assert s is not None and s > 0


def test_no_book_no_ltp_is_none():
    assert fill_slippage([], [], 1000, "sell") is None


def test_side_must_be_valid():
    with pytest.raises(ValueError):
        fill_slippage(BIDS, ASKS, 100, "hold")


def test_fill_breakdown_has_value_in_rupees():
    out = fill(BIDS, ASKS, 2000, "sell")
    assert out["side"] == "sell" and out["qty"] == 2000
    assert approx(out["slippage_pts"], 0.075)
    assert approx(out["slippage_value"], 0.075 * 2000)     # points -> rupees per unit
