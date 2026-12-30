"""Realistic execution slippage read from a live order-book depth snapshot.

The as-if-real Weekly Hedge book uses this so its paper P&L reflects what REAL money would actually fill at, instead of a
hardcoded point value. The NSE order book is one book for every broker, so the bid/ask ladder (and therefore the slip) does
not depend on which broker's quote API we read it from.

A snapshot is the exchange's best-5 (price, quantity) on each side (Angel One getMarketData FULL / Sahi quote):
  * bids: best buy orders, price DESCENDING (bids[0] = best bid)
  * asks: best sell orders, price ASCENDING (asks[0] = best ask)
To SELL we hit the BID ladder (fill against buyers); to BUY we lift the ASK ladder. Slip is how far the average fill of `qty`
units sits from the mid price, in index points per unit (always >= 0). Past the visible depth the remainder is charged a
linear market impact (one tick per visible-depth-worth past the last level) - a conservative stand-in until full depth is read.

Nothing here reads data or places an order; it is a pure calculation, unit-tested.
"""
from __future__ import annotations

Level = tuple[float, float]       # (price, quantity)
TICK = 0.05                       # NIFTY option tick size


def mid_price(bids: list[Level], asks: list[Level], ltp: float | None = None) -> float | None:
    """Mid of the best bid/ask; falls back to ltp when a side is empty, then to the other side."""
    bb = bids[0][0] if bids else None
    ba = asks[0][0] if asks else None
    if bb is not None and ba is not None:
        return (bb + ba) / 2.0
    return ltp if ltp is not None else (bb if bb is not None else ba)


def spread(bids: list[Level], asks: list[Level]) -> float | None:
    """Best-bid/ask spread in points, or None if a side is missing."""
    if not bids or not asks:
        return None
    return max(0.0, asks[0][0] - bids[0][0])


def _walk(ladder: list[Level], qty: float) -> tuple[float | None, float, float | None]:
    """Average fill price walking `ladder` (best-first) for `qty`: (avg, filled_qty, last_price_touched)."""
    rem, cost, filled, last = float(qty), 0.0, 0.0, (ladder[0][0] if ladder else None)
    for price, q in ladder:
        take = min(rem, float(q))
        if take <= 0:
            continue
        cost += take * price
        filled += take
        last = price
        rem -= take
        if rem <= 0:
            break
    return (cost / filled if filled > 0 else None), filled, last


def fill_slippage(bids: list[Level], asks: list[Level], qty: float, side: str,
                  ltp: float | None = None, tick: float = TICK) -> float | None:
    """Slippage in POINTS PER UNIT (>= 0) to fill `qty` right now.

    side 'sell'  -> we SELL, consuming the BID ladder (`bids`).
    side 'buy'   -> we BUY,  consuming the ASK ladder (`asks`).
    Returns None only when there is no book and no ltp to anchor a mid.
    """
    side = side.lower()
    if side not in ("sell", "buy"):
        raise ValueError(f"side must be 'sell' or 'buy', got {side!r}")
    mid = mid_price(bids, asks, ltp)
    if mid is None:
        return None
    ladder = list(bids if side == "sell" else asks)
    if not ladder:
        return round(max(0.0, (spread(bids, asks) or tick) / 2.0), 4)   # no book on our side: assume half a (fallback) spread
    avg, filled, last = _walk(ladder, qty)
    if filled <= 0:
        return round(tick, 4)
    if filled < qty and last is not None:
        depth_qty = sum(float(q) for _, q in ladder) or qty              # one tick worse per visible-depth-worth past the book
        steps = (qty - filled) / depth_qty
        worse = last - tick * steps if side == "sell" else last + tick * steps
        rem_avg = (last + worse) / 2.0
        avg = (avg * filled + rem_avg * (qty - filled)) / qty
    slip = (mid - avg) if side == "sell" else (avg - mid)
    return round(max(0.0, slip), 4)


def fill(bids: list[Level], asks: list[Level], qty: float, side: str, ltp: float | None = None) -> dict:
    """Full breakdown for the history panel: the mid, the spread, the average fill and the slip (points and rupees-per-unit)."""
    s = fill_slippage(bids, asks, qty, side, ltp)
    mid = mid_price(bids, asks, ltp)
    return {"side": side, "qty": qty, "mid": mid, "spread": spread(bids, asks), "slippage_pts": s,
            "slippage_value": round(s * qty, 2) if s is not None else None}
