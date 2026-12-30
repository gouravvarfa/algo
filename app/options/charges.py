"""Real order charges for the as-if-real Weekly Hedge book.

Rates are PINNED to a broker's own "Estimated charges" breakup (NIFTY bull-put basket, 1 lot: Sell 24550 PE @13.65 + Buy 24000 PE
@3.15 -> Brokerage 20.00, Exchange 0.39, GST 3.67, STT 1.33, Stamp 0.01, Total 25.40). Every part except brokerage is a
government / exchange charge, identical for every broker; only `brokerage` is broker-specific (and configurable).

  * Exchange txn : 0.03553% of premium turnover, both legs           (NSE options)
  * STT         : 0.15%    of the SELL premium only                  (options sale)
  * Stamp duty  : 0.003%   of the BUY premium only
  * SEBI        : Rs 10 per crore of turnover (0.0001%)
  * GST         : 18% of (brokerage + exchange + SEBI)
  * Brokerage   : Rs 20 (default). per_order=True charges it per leg; per_order=False once per basket (as the screenshot shows).

Pure arithmetic: nothing here reads data or places an order. Values are in rupees; turnover = premium(points) x qty(units).
"""
from __future__ import annotations

EXCH_TXN = 0.0003553        # calibrated to reproduce the broker's 0.39 on 1092 turnover
STT_SELL = 0.0015           # 0.15% on the sell premium
STAMP_BUY = 0.00003         # 0.003% on the buy premium
SEBI = 10.0 / 1e7           # Rs 10 / crore
GST = 0.18
BROKERAGE = 20.0            # per order (leg); broker-specific, override per book


def statutory(premium: float, qty: float, side: str) -> dict:
    """Government / exchange charges of one leg (no brokerage, no GST): same for every broker."""
    turn = premium * qty
    return {"exchange": turn * EXCH_TXN, "sebi": turn * SEBI,
            "stt": turn * STT_SELL if side == "sell" else 0.0,
            "stamp": turn * STAMP_BUY if side == "buy" else 0.0}


def order_charge(premium: float, qty: float, side: str, brokerage: float = BROKERAGE) -> float:
    """All charges of ONE order (one leg), rupees. side: 'sell' | 'buy'."""
    s = statutory(premium, qty, side)
    gst = GST * (brokerage + s["exchange"] + s["sebi"])
    return brokerage + s["exchange"] + s["sebi"] + s["stt"] + s["stamp"] + gst


def basket_charge(legs: list[tuple[float, float, str]], brokerage: float = BROKERAGE, per_order: bool = False) -> dict:
    """Itemised charges of a basket of legs (premium, qty, side) for the history panel.

    per_order=False: one `brokerage` for the whole basket (matches the broker's basket estimate).
    per_order=True : `brokerage` per leg (what separate orders cost)."""
    tot = {"exchange": 0.0, "sebi": 0.0, "stt": 0.0, "stamp": 0.0}
    for premium, qty, side in legs:
        s = statutory(premium, qty, side)
        for k in tot:
            tot[k] += s[k]
    brok = brokerage * len(legs) if per_order else brokerage
    gst = GST * (brok + tot["exchange"] + tot["sebi"])
    total = brok + tot["exchange"] + tot["sebi"] + tot["stt"] + tot["stamp"] + gst
    return {"brokerage": round(brok, 2), "exchange": round(tot["exchange"], 2), "sebi": round(tot["sebi"], 4),
            "stt": round(tot["stt"], 2), "stamp": round(tot["stamp"], 2), "gst": round(gst, 2), "total": round(total, 2)}
