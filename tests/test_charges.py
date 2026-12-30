"""Charge model (app/options/charges.py) pinned to the broker's own 'Estimated charges' screenshot."""
import math

from app.options.charges import basket_charge, order_charge, statutory


def approx(a, b, tol=0.02):
    return math.isclose(a, b, abs_tol=tol)


def test_reproduces_broker_screenshot():
    # NIFTY bull put spread, 1 lot (65): Sell 24550 PE @13.65, Buy 24000 PE @3.15
    # broker showed: Brokerage 20.00, Exchange 0.39, GST 3.67, STT 1.33, Stamp 0.01, Total 25.40 (one brokerage for the basket)
    out = basket_charge([(13.65, 65, "sell"), (3.15, 65, "buy")], brokerage=20.0, per_order=False)
    assert approx(out["brokerage"], 20.00)
    assert approx(out["exchange"], 0.39)
    assert approx(out["stt"], 1.33)
    assert approx(out["stamp"], 0.01)
    assert approx(out["gst"], 3.67)
    assert approx(out["total"], 25.40)


def test_stt_only_on_sell_side():
    assert statutory(13.65, 65, "sell")["stt"] > 0
    assert statutory(3.15, 65, "buy")["stt"] == 0.0


def test_stamp_only_on_buy_side():
    assert statutory(3.15, 65, "buy")["stamp"] > 0
    assert statutory(13.65, 65, "sell")["stamp"] == 0.0


def test_statutory_is_broker_independent():
    # same statutory charges whatever the brokerage: these are government / exchange charges
    a = basket_charge([(13.65, 65, "sell"), (3.15, 65, "buy")], brokerage=20.0)
    b = basket_charge([(13.65, 65, "sell"), (3.15, 65, "buy")], brokerage=10.0)
    for k in ("exchange", "stt", "stamp"):
        assert approx(a[k], b[k])
    assert a["brokerage"] != b["brokerage"]      # only brokerage (and the GST on it) differs


def test_per_order_doubles_brokerage():
    one = basket_charge([(13.65, 65, "sell"), (3.15, 65, "buy")], brokerage=20.0, per_order=False)
    two = basket_charge([(13.65, 65, "sell"), (3.15, 65, "buy")], brokerage=20.0, per_order=True)
    assert approx(two["brokerage"], 40.0) and approx(one["brokerage"], 20.0)
    assert two["total"] > one["total"]


def test_scales_with_lots():
    # statutory scales linearly with turnover (x67); brokerage stays flat per order
    assert approx(statutory(13.65, 65 * 67, "sell")["stt"], statutory(13.65, 65, "sell")["stt"] * 67, tol=0.01)
    one_lot = order_charge(13.65, 65, "sell", brokerage=20.0)
    lots67 = order_charge(13.65, 65 * 67, "sell", brokerage=20.0)
    assert one_lot < lots67 < 67 * one_lot          # grows with turnover but slower than 67x (flat brokerage)
