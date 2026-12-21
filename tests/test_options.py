"""Black-Scholes and the option master helpers. (The Option Chain page and its module were removed, owner 21 Dec 2026.)"""
import datetime as dt

import pytest

from app.options import bs
from app.options.master import IST, OptionContract, UnderlyingInfo, expiries, pick_expiry

EXP = dt.date(2026, 10, 27)


def contract(strike, typ, token=None):
    return OptionContract(f"BANKNIFTY27OCT26{int(strike)}{typ}", token or f"{int(strike)}{typ}", "BANKNIFTY", strike, EXP, typ, 30, 0.05)


def info(strikes=(55400, 55500, 55600)):
    cs = [contract(k, t) for k in strikes for t in ("CE", "PE")]
    return UnderlyingInfo("BANKNIFTY", "99926009", "Nifty Bank", "99926017", cs, "test")


OPEN = dt.datetime(2026, 10, 19, 11, 0, 3, tzinfo=IST)      # Monday, market hours


# ---------------------------------------------------------------- Black-Scholes fallback
def test_put_call_parity_and_iv_round_trip():
    s, k, t, r, q = 55500.0, 55600.0, 7 / 365, 0.065, 0.0
    c, p = bs.price(s, k, t, r, q, 0.14, True), bs.price(s, k, t, r, q, 0.14, False)
    assert c - p == pytest.approx(s * 1 - k * pow(2.718281828459045, -r * t), abs=1e-6)
    assert bs.implied_vol(c, s, k, t, r, q, True) == pytest.approx(14.0, abs=0.01)
    assert bs.implied_vol(p, s, k, t, r, q, False) == pytest.approx(14.0, abs=0.01)
    assert bs.implied_vol(100.0, s, 54000.0, t, r, q, True) is None    # deep-ITM call priced below intrinsic: no fake IV
    g = bs.greeks(s, k, t, r, q, 0.14, True)
    assert 0 < g["delta"] < 1 and g["gamma"] > 0 and g["theta"] < 0 and g["vega"] > 0


# ---------------------------------------------------------------- master helpers
def test_only_tradable_expiries_and_explicit_pick():
    i = info()
    assert expiries(i, dt.datetime(2026, 10, 27, 15, 29, tzinfo=IST)) == [EXP]
    assert expiries(i, dt.datetime(2026, 10, 27, 15, 31, tzinfo=IST)) == []       # expiry day, after 15:30: gone
    assert pick_expiry(i, "27OCT2026", OPEN) == EXP and pick_expiry(i, "nearest", OPEN) == EXP
    with pytest.raises(ValueError):
        pick_expiry(i, "03NOV2026", OPEN)
