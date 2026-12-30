"""As-if-real dual-ledger accounting (app/hedge_real.py)."""
import math

from app.hedge_real import close_side, new_book, open_side, settle_side, summary


def approx(a, b):
    return math.isclose(a, b, abs_tol=0.01)


def _depth(mid):
    # a tight 0.10 book around `mid`: best bid mid-0.05, best ask mid+0.05, 100000 qty each level
    return {"bids": [(round(mid - 0.05, 2), 100000), (round(mid - 0.10, 2), 100000)],
            "asks": [(round(mid + 0.05, 2), 100000), (round(mid + 0.10, 2), 100000)]}


def _leg(strike, qty, sahi, angel, mid):
    return {"token": f"T{strike}", "strike": strike, "qty": qty, "price": {"sahi": sahi, "angel": angel}, "depth": _depth(mid)}


def test_open_then_close_dual_ledger():
    b = new_book()
    open_side(b, "CE",
              _leg(26300, 100, sahi=15.0, angel=15.1, mid=15.0),      # SELL -> hits bid 14.95 -> slip 0.05
              _leg(26400, 100, sahi=4.0, angel=4.05, mid=4.0),        # BUY  -> lifts ask 4.05  -> slip 0.05
              now="2027-01-07 09:30")
    assert approx(b["slippage"], 10.0)                                # (0.05 + 0.05) * 100
    assert b["ledger"]["sahi"]["realized"] == 0.0                     # nothing realised on entry
    assert b["ledger"]["sahi"]["charges"] > 0 and b["ledger"]["angel"]["charges"] > 0

    row = close_side(b, "CE",
                     _leg(26300, 100, sahi=10.0, angel=10.2, mid=10.0),   # BUY back -> slip 0.05
                     _leg(26400, 100, sahi=2.5, angel=2.55, mid=2.5),     # SELL hedge -> slip 0.05
                     now="2027-01-07 11:00", why="roll")
    # realised: short (entry_sell - exit_sell) + hedge (exit_hedge - entry_hedge), per source
    assert approx(b["ledger"]["sahi"]["realized"], (15.0 - 10.0) * 100 + (2.5 - 4.0) * 100)   # 350
    assert approx(b["ledger"]["angel"]["realized"], (15.1 - 10.2) * 100 + (2.55 - 4.05) * 100)  # 340
    assert approx(b["slippage"], 20.0)                                # 10 open + 10 close, SHARED
    assert row["pnl"]["sahi"] == 350.0 and row["pnl"]["angel"] == 340.0
    assert approx(row["slippage"], 10.0)
    assert len(b["history"]) == 2 and b["history"][0]["action"] == "roll"   # newest first


def test_summary_net_is_realized_minus_shared_slippage_minus_charges():
    b = new_book()
    open_side(b, "PE", _leg(24400, 100, 15.0, 15.0, 15.0), _leg(24200, 100, 4.0, 4.0, 4.0), "t0")
    close_side(b, "PE", _leg(24400, 100, 9.0, 9.0, 9.0), _leg(24200, 100, 2.0, 2.0, 2.0), "t1")
    s = summary(b)
    assert s["sahi"]["slippage"] == s["angel"]["slippage"] == b["slippage"]   # slippage shared
    for src in ("sahi", "angel"):
        L = b["ledger"][src]
        assert approx(s[src]["net"], L["realized"] - b["slippage"] - L["charges"])


def test_settle_is_intrinsic_no_slippage():
    b = new_book()
    open_side(b, "CE", _leg(26300, 100, 15.0, 15.0, 15.0), _leg(26400, 100, 4.0, 4.0, 4.0), "t0")
    slip_before = b["slippage"]
    settle_side(b, "CE", settle_price=26350.0, now="t1")             # NIFTY 26350: short 26300 ITM by 50, hedge 26400 worthless
    # realised = (15 - 50)*100 + (0 - 4)*100 = -3900
    assert approx(b["ledger"]["sahi"]["realized"], (15.0 - 50.0) * 100 + (0.0 - 4.0) * 100)
    assert b["slippage"] == slip_before                             # settlement is not a trade: no slippage
    assert b["history"][0]["action"] == "settle"


def test_brokerage_override_changes_only_charges():
    cheap = new_book({"sahi": 5.0})
    normal = new_book()
    for b in (cheap, normal):
        open_side(b, "CE", _leg(26300, 100, 15.0, 15.0, 15.0), _leg(26400, 100, 4.0, 4.0, 4.0), "t0")
    assert cheap["ledger"]["sahi"]["charges"] < normal["ledger"]["sahi"]["charges"]
    assert approx(cheap["ledger"]["angel"]["charges"], normal["ledger"]["angel"]["charges"])   # angel unchanged
    assert approx(cheap["slippage"], normal["slippage"])            # slippage independent of brokerage
