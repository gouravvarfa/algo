"""The real executor's broker calls against a person's OWN Sahi account (owner, 5 Dec 2026: 'real order algo top bottom ke liye sahi ko add karo').

The executor (app/broker/tb_real.py) speaks Angel One's shapes: an order payload with transactiontype / ordertype / producttype / price in rupees,
an order book with orderid / status / averageprice / filledshares / text, positions with tradingsymbol / netqty. This adapter turns them into Sahi's
API (docs.sahi.com: POST/PUT/DELETE /v1/orders, GET /v1/orders, /v1/positions, /v1/funds, POST /v1/margins/order; money in integer paise) and back,
so every safety rule of the executor (stop, halt, reconcile, Exit now) works unchanged.

Errors, as the executor needs them:
  * Sahi answered and refused (4xx)             -> AngelOneApiError: a refusal, nothing is open at Sahi.
  * no answer / 5xx on an order write          -> angel_orders.Unknown: the order may exist; the executor halts and a person looks.
Sahi's order writes need the server's IP registered in the person's Sahi account (403 IP_NOT_ALLOWED otherwise): a refusal, shown on screen.
"""
from __future__ import annotations

from app.broker import angel_orders
from app.providers import angelone_client as ao
from app.providers import sahi_client, sahi_scrip_master
from app.providers.sahi_client import SahiApiError, SahiClient

ORDER_TYPES = {"LIMIT": "LMT", "MARKET": "MKT", "STOPLOSS_LIMIT": "SL-LMT", "STOPLOSS_MARKET": "SL-MKT"}
# Sahi status -> the Angel One words the executor reads. A stop order not triggered yet must read 'trigger pending' (the executor takes 'open' on a
# stop as TRIGGERED and starts chasing it): Sahi's 'AwaitingTrigger' is that; an SL order with nothing filled that Sahi shows 'Open' is taken as
# waiting too (the docs do not say which word a resting stop shows), so a resting stop is never mistaken for a triggered one.
STATUS = {"Open": "open", "OpenPartial": "open", "AwaitingTrigger": "trigger pending", "Completed": "complete", "Cancelled": "cancelled",
          "Rejected": "rejected", "PartialFilled": "cancelled"}


def paise(rupees) -> int:
    return int(round(float(rupees or 0) * 100))


def product(producttype: str | None, exchange: str) -> str:
    p = (producttype or "CARRYFORWARD").upper()
    if p == "INTRADAY":
        return "I"
    return "M" if exchange in ("NFO", "BFO") else "C"            # carry forward: F&O 'M', cash 'C' (delivery)


def _refusal(exc: SahiApiError) -> bool:
    return exc.status is not None and 400 <= exc.status < 500


def to_sahi(payload: dict) -> dict:
    exch = payload.get("exchange") or "NFO"
    ot = ORDER_TYPES.get(str(payload.get("ordertype") or "").upper())
    if ot is None:
        raise ao.AngelOneApiError(f"order type {payload.get('ordertype')} is not supported on Sahi", "data")
    body = {"exchange_segment": exch, "symbol": payload["tradingsymbol"], "txn_type": "B" if payload["transactiontype"] == "BUY" else "S",
            "qty": int(payload["quantity"]), "order_type": ot, "product": product(payload.get("producttype"), exch),
            "validity": "IOC" if payload.get("duration") == "IOC" else "DAY", "price": 0 if ot in ("MKT", "SL-MKT") else paise(payload.get("price"))}
    if ot.startswith("SL"):
        body["trigger_price"] = paise(payload.get("triggerprice"))
    if ot in ("MKT", "SL-MKT"):
        body["market_protection"] = -1
    return body


def book_row(o: dict) -> dict:
    st = STATUS.get(str(o.get("status") or ""), str(o.get("status") or "").lower())
    filled = int(o.get("filled_qty") or 0)
    if st == "open" and str(o.get("order_type") or "").startswith("SL") and filled == 0 and o.get("status") == "Open":
        st = "trigger pending"
    return {"orderid": str(o.get("order_id")), "status": st, "orderstatus": st, "averageprice": str((o.get("avg_price") or 0) / 100.0),
            "filledshares": str(filled), "text": o.get("rejection_reason") or "", "tradingsymbol": o.get("symbol")}


_SYMBOLS: dict[int, str] = {}          # instrument id -> Sahi symbol, learned from the executor's own calls (it asks the price before the margin)


class SahiBroker:
    """The calls the executor needs, against one person's Sahi account (their own key)."""

    name = "sahi"

    def __init__(self, client: SahiClient):
        self.client = client

    async def _write(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            return await self.client.call(method, path, "orders", body=body)
        except SahiApiError as exc:
            if _refusal(exc):
                raise ao.AngelOneApiError(f"Sahi refused: {exc}", "data") from exc
            raise angel_orders.Unknown(f"Sahi gave no clear answer: {exc}") from exc

    async def place(self, payload):
        r = await self._write("POST", "/v1/orders", to_sahi(payload))
        ids = r.get("order_ids") or []
        if not ids:
            raise angel_orders.Unknown("Sahi accepted the order but returned no order id")
        return str(ids[0])

    async def modify(self, order_id, payload):
        body = {}
        if payload.get("quantity") is not None:
            body["qty"] = int(payload["quantity"])
        if payload.get("ordertype"):
            body["order_type"] = ORDER_TYPES.get(str(payload["ordertype"]).upper(), payload["ordertype"])
        if payload.get("price") is not None and body.get("order_type") not in ("MKT", "SL-MKT"):
            body["price"] = paise(payload["price"])
        if payload.get("triggerprice") not in (None, "", 0, "0"):
            body["trigger_price"] = paise(payload["triggerprice"])
        await self._write("PUT", f"/v1/orders/{order_id}", body)

    async def cancel(self, order_id):
        await self._write("DELETE", f"/v1/orders/{order_id}")

    async def book(self):
        r = await self.client.call("GET", "/v1/orders", "reads")
        return [book_row(o) for o in r.get("orders") or []]

    async def positions(self):
        r = await self.client.call("GET", "/v1/positions", "reads")
        return [{"tradingsymbol": p.get("symbol"), "netqty": str(int(p.get("net_qty") or 0)), "exchange": p.get("exchange_segment")} for p in r.get("positions") or []]

    async def funds(self):
        r = await self.client.call("GET", "/v1/funds", "funds")
        avail = (r.get("available") or {}).get("intraday_and_fno_selling") or 0
        mtm_loss = (r.get("utilised") or {}).get("mtm_loss") or 0
        return {"availablecash": str(avail / 100.0), "m2mrealized": "0", "m2munrealized": str(-abs(mtm_loss) / 100.0)}

    async def ltp(self, exchange, symbol, token):
        iid = sahi_scrip_master.id_of(str(token))
        if symbol:
            _SYMBOLS[iid] = str(symbol)
        got = await self.client.ltp([iid])
        return got[iid][0] if iid in got else None

    async def margin(self, basket):
        """Angel One's basket item (exchange, qty, token, tradeType, productType) -> Sahi's order margin for the same order."""
        leg = basket[0]
        iid = sahi_scrip_master.id_of(str(leg["token"]))
        sym = _SYMBOLS.get(iid) or next((r["symbol"] for r in await sahi_scrip_master.rows() if int(r["id"]) == iid), None)
        if sym is None:
            raise SahiApiError(f"instrument {iid} is not in Sahi's list today")
        body = {"exchange_segment": leg.get("exchange", "NFO"), "symbol": sym, "txn_type": "B" if leg.get("tradeType") == "BUY" else "S", "qty": int(leg["qty"]),
                "order_type": "MKT", "product": product(leg.get("productType"), leg.get("exchange", "NFO")), "validity": "DAY", "price": 0}
        r = await self.client.call("POST", "/v1/margins/order", "reads", body=body)
        return {"totalMarginRequired": (r.get("required_margin") or 0) / 100.0}


_clients: dict[str, tuple[str, SahiClient]] = {}


def client_for(c, user_id: str) -> SahiClient:
    """One client (one token a day) per person, made again when their key changes."""
    from app.broker import sahi_keys
    creds = sahi_keys.credentials(c, user_id)
    if creds is None:
        raise ao.AngelOneApiError("No Sahi API key of your own is saved (Settings, Sahi trading key).", "auth")
    hit = _clients.get(user_id)
    if hit is None or hit[0] != creds.key_id + creds.secret[-6:]:
        hit = (creds.key_id + creds.secret[-6:], SahiClient(creds=lambda creds=creds: creds, scopes=sahi_client.TRADE_SCOPES))
        _clients[user_id] = hit
    return hit[1]


def forget(user_id: str) -> None:
    _clients.pop(user_id, None)


async def sahi_broker_for(c, user_id: str) -> SahiBroker:
    return SahiBroker(client_for(c, user_id))
