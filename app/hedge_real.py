"""As-if-real Weekly Hedge book: dual-ledger accounting (Sahi + Angel) so paper P&L matches what real money would net.

One rolling rule fires on NIFTY's 15-minute closes (source-independent), so both sources take the SAME actions at the SAME
times; they differ only in the fill LTP (Sahi feed vs Angel feed) and the brokerage. Slippage is the SAME for both: it is read
from the one NSE order book (a depth snapshot at the fill). So each fill updates:
  * realized  : per source, from that source's LTPs
  * charges   : per source, from that source's brokerage + the (shared) statutory charges
  * slippage  : once, shared (real depth walked for the traded qty)
Net per source = realized - slippage - charges.

Pure and JSON-serialisable: nothing here reads live data or places an order. The live Runner passes in the per-source prices
and the depth snapshot; this module only does the book-keeping and the history, and is unit-tested on its own.
"""
from __future__ import annotations

from app.options.charges import basket_charge
from app.options.slippage import fill_slippage

SOURCES = ("sahi", "angel")


def new_book(brokerage: dict | None = None) -> dict:
    """A fresh empty book. `brokerage`: {'sahi': Rs/order, 'angel': Rs/order} (default Rs 20 each)."""
    brok = {"sahi": 20.0, "angel": 20.0}
    if brokerage:
        brok.update(brokerage)
    return {"brokerage": brok, "sides": {}, "slippage": 0.0,
            "ledger": {s: {"realized": 0.0, "charges": 0.0} for s in SOURCES},
            "history": []}


def _leg_slip(leg: dict, qty: float, side: str) -> float:
    """Rupee slippage of one leg: walk the real book for `qty`. side 'sell' hits bids, 'buy' lifts asks."""
    d = leg.get("depth") or {}
    pts = fill_slippage(d.get("bids") or [], d.get("asks") or [], qty, side, ltp=_any_ltp(leg))
    return round((pts or 0.0) * qty, 2)


def _any_ltp(leg: dict):
    p = leg.get("price") or {}
    return p.get("angel") if p.get("angel") is not None else p.get("sahi")


def open_side(book: dict, opt: str, sell_leg: dict, hedge_leg: dict, now: str) -> None:
    """Open one side: SELL `sell_leg`, BUY `hedge_leg`. Each leg: {token, strike, qty, price:{sahi,angel}, depth:{bids,asks}}."""
    qty = float(sell_leg["qty"])
    slip = _leg_slip(sell_leg, qty, "sell") + _leg_slip(hedge_leg, qty, "buy")
    book["slippage"] += slip
    charges = {}
    for s in SOURCES:                                # one broker basket per side open (SELL + BUY), as the owner's estimate shows
        bc = basket_charge([(sell_leg["price"][s], qty, "sell"), (hedge_leg["price"][s], qty, "buy")], book["brokerage"][s])
        book["ledger"][s]["charges"] += bc["total"]
        charges[s] = bc
    book["sides"][opt] = {
        "qty": qty, "opened": now,
        "sell": {"strike": sell_leg["strike"], "token": sell_leg.get("token")},
        "hedge": {"strike": hedge_leg["strike"], "token": hedge_leg.get("token")},
        "entry": {s: {"sell": sell_leg["price"][s], "hedge": hedge_leg["price"][s]} for s in SOURCES},
    }
    book["history"].insert(0, {"t": now, "action": "open", "opt": opt, "qty": qty,
                               "sell_strike": sell_leg["strike"], "hedge_strike": hedge_leg["strike"],
                               "prices": {s: {"sell": sell_leg["price"][s], "hedge": hedge_leg["price"][s]} for s in SOURCES},
                               "slippage": round(slip, 2), "charges": charges, "pnl": None})


def close_side(book: dict, opt: str, exit_sell: dict, exit_hedge: dict, now: str, why: str = "close") -> dict | None:
    """Close one side: BUY the short back (`exit_sell`), SELL the hedge (`exit_hedge`). Returns the history row, or None."""
    side = book["sides"].pop(opt, None)
    if side is None:
        return None
    qty = side["qty"]
    slip = _leg_slip(exit_sell, qty, "buy") + _leg_slip(exit_hedge, qty, "sell")
    book["slippage"] += slip
    pnl, charges = {}, {}
    for s in SOURCES:
        realized = (side["entry"][s]["sell"] - exit_sell["price"][s]) * qty \
            + (exit_hedge["price"][s] - side["entry"][s]["hedge"]) * qty
        bc = basket_charge([(exit_sell["price"][s], qty, "buy"), (exit_hedge["price"][s], qty, "sell")], book["brokerage"][s])
        book["ledger"][s]["realized"] += realized
        book["ledger"][s]["charges"] += bc["total"]
        pnl[s] = round(realized, 2)
        charges[s] = bc
    row = {"t": now, "action": why, "opt": opt, "qty": qty,
           "sell_strike": side["sell"]["strike"], "hedge_strike": side["hedge"]["strike"],
           "exit": {s: {"sell": exit_sell["price"][s], "hedge": exit_hedge["price"][s]} for s in SOURCES},
           "slippage": round(slip, 2), "charges": charges, "pnl": pnl}
    book["history"].insert(0, row)
    return row


def settle_side(book: dict, opt: str, settle_price: float, now: str) -> dict | None:
    """Expiry settlement at the NIFTY close: intrinsic, NO slippage (not traded). STT on a long ITM hedge is folded into charges."""
    side = book["sides"].pop(opt, None)
    if side is None:
        return None
    qty = side["qty"]
    call = opt == "CE"
    iv_sell = max(0.0, (settle_price - side["sell"]["strike"]) if call else (side["sell"]["strike"] - settle_price))
    iv_hedge = max(0.0, (settle_price - side["hedge"]["strike"]) if call else (side["hedge"]["strike"] - settle_price))
    pnl = {}
    for s in SOURCES:
        realized = (side["entry"][s]["sell"] - iv_sell) * qty + (iv_hedge - side["entry"][s]["hedge"]) * qty
        book["ledger"][s]["realized"] += realized
        pnl[s] = round(realized, 2)
    row = {"t": now, "action": "settle", "opt": opt, "qty": qty, "settle": settle_price,
           "sell_strike": side["sell"]["strike"], "hedge_strike": side["hedge"]["strike"],
           "slippage": 0.0, "charges": {s: 0.0 for s in SOURCES}, "pnl": pnl}
    book["history"].insert(0, row)
    return row


def summary(book: dict) -> dict:
    """Per-source {realized, slippage, charges, net} for the page. Slippage is shared across both ledgers."""
    slip = round(book["slippage"], 2)
    out = {}
    for s in SOURCES:
        L = book["ledger"][s]
        out[s] = {"realized": round(L["realized"], 2), "slippage": slip, "charges": round(L["charges"], 2),
                  "net": round(L["realized"] - book["slippage"] - L["charges"], 2)}
    return out
