"""Real Top-Bottom orders at a person's OWN Sahi account (owner, 5 Dec 2026: 'real order algo top bottom ke liye sahi ko add karo').
Against a fake Sahi (httpx MockTransport speaking Sahi's documented shapes: paise, order_ids, Open / Completed ...). No broker is reached."""
import asyncio
import json

import httpx
import pytest

from app.broker import angel_orders, sahi_broker, tb_real
from app.providers import angelone_client as ao
from app.providers.sahi_client import SahiClient
from app.services.sahi_credential_store import SahiCredentials
from tests.security.test_tb_real import MON, PAPER_BUY, async_test, env, secs  # noqa: F401  (env is a fixture)

CREDS = SahiCredentials(key_id="pk_test_1234", secret="sahi_sk_test_secret")
SYM = "BANKNIFTY25NOV26F"
SINST = {"trading_symbol": SYM, "token": "S777", "exch_seg": "NFO", "lot_size": 30, "lots": 1, "quantity": 30, "session": "NSE", "tick_size": 0.05}


class FakeSahi:
    """Sahi's order book, positions and funds, in paise, filling only when a test says so."""

    def __init__(self):
        self.orders, self.n, self.sent = {}, 0, []
        self.refuse = None

    def handler(self, req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p.endswith("/apikeys/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if p == "/v1/orders" and req.method == "POST":
            body = json.loads(req.content)
            self.sent.append(("POST", body))
            if self.refuse:
                return httpx.Response(self.refuse[0], json={"code": self.refuse[1], "message": "refused"})
            self.n += 1
            oid = f"S{self.n}"
            self.orders[oid] = {"order_id": oid, "status": "Open", "filled_qty": 0, "avg_price": 0, "rejection_reason": None, **body}
            return httpx.Response(201, json={"order_ids": [oid]})
        if p.startswith("/v1/orders/") and req.method == "PUT":
            oid = p.rsplit("/", 1)[1]
            body = json.loads(req.content)
            self.sent.append(("PUT", oid, body))
            self.orders[oid].update(body)
            return httpx.Response(200, json={"order_id": oid})
        if p.startswith("/v1/orders/") and req.method == "DELETE":
            oid = p.rsplit("/", 1)[1]
            self.sent.append(("DELETE", oid))
            self.orders[oid]["status"] = "Cancelled"
            return httpx.Response(204)
        if p == "/v1/orders":
            return httpx.Response(200, json={"orders": list(self.orders.values())})
        if p == "/v1/positions":
            net = {}
            for o in self.orders.values():
                if o["status"] == "Completed":
                    net[o["symbol"]] = net.get(o["symbol"], 0) + o["qty"] * (1 if o["txn_type"] == "B" else -1)
            return httpx.Response(200, json={"positions": [{"symbol": k, "exchange_segment": "NFO", "net_qty": v} for k, v in net.items()]})
        if p == "/v1/funds":
            return httpx.Response(200, json={"available": {"intraday_and_fno_selling": 50_000_000}, "utilised": {"mtm_loss": 0}})
        if p == "/v1/margins/order":
            return httpx.Response(200, json={"required_margin": 10_000_000, "available_margin": 50_000_000})
        if p == "/v1/marketdata/ltp":
            return httpx.Response(200, json={"data": {"777": {"last_trade_price": 5_000_100}}})
        return httpx.Response(404, json={"code": "NOT_FOUND", "message": p})

    def fill(self, oid, rupees):
        self.orders[oid].update(status="Completed", filled_qty=self.orders[oid]["qty"], avg_price=int(rupees * 100))

    def last(self, order_type):
        hits = [o for o in self.orders.values() if o["order_type"] == order_type and o["status"] == "Open"]
        return hits[-1] if hits else None


def broker(fake: FakeSahi) -> sahi_broker.SahiBroker:
    async def no_sleep(_s):
        return None
    return sahi_broker.SahiBroker(SahiClient(creds=lambda: CREDS, transport=httpx.MockTransport(fake.handler), sleep=no_sleep))


def run(co):
    return asyncio.run(co)


# ---------------------------------------------------------------------------------------------------------------- the adapter
def test_an_angel_one_payload_becomes_sahis_order_in_paise():
    body = sahi_broker.to_sahi({"exchange": "NFO", "tradingsymbol": SYM, "transactiontype": "SELL", "quantity": "30", "ordertype": "STOPLOSS_LIMIT",
                                "producttype": "CARRYFORWARD", "duration": "DAY", "price": "49450.05", "triggerprice": "49500"})
    assert body == {"exchange_segment": "NFO", "symbol": SYM, "txn_type": "S", "qty": 30, "order_type": "SL-LMT", "product": "M", "validity": "DAY",
                    "price": 4945005, "trigger_price": 4950000}
    assert sahi_broker.to_sahi({"exchange": "NSE", "tradingsymbol": "DLF", "transactiontype": "BUY", "quantity": 1, "ordertype": "LIMIT", "producttype": "CARRYFORWARD",
                                "price": 801})["product"] == "C"


def test_sahis_order_book_reads_as_angel_ones_and_a_resting_stop_is_never_taken_as_triggered():
    row = sahi_broker.book_row({"order_id": "9", "status": "Completed", "filled_qty": 30, "avg_price": 5000250, "order_type": "LMT"})
    assert row["orderid"] == "9" and row["status"] == "complete" and float(row["averageprice"]) == 50002.5 and row["filledshares"] == "30"
    assert sahi_broker.book_row({"order_id": "1", "status": "Open", "filled_qty": 0, "order_type": "SL-LMT"})["status"] == "trigger pending"
    assert sahi_broker.book_row({"order_id": "1", "status": "AwaitingTrigger", "filled_qty": 0, "order_type": "SL-LMT"})["status"] == "trigger pending"
    assert sahi_broker.book_row({"order_id": "2", "status": "Open", "filled_qty": 0, "order_type": "LMT"})["status"] == "open"
    r = sahi_broker.book_row({"order_id": "3", "status": "Rejected", "rejection_reason": "RMS: margin", "order_type": "LMT"})
    assert r["status"] == "rejected" and r["text"] == "RMS: margin"


def test_a_refusal_is_a_refusal_and_no_answer_is_unknown():
    fake = FakeSahi()
    b = broker(fake)
    pl = {"exchange": "NFO", "tradingsymbol": SYM, "transactiontype": "BUY", "quantity": 30, "ordertype": "LIMIT", "producttype": "CARRYFORWARD", "price": 50000}
    fake.refuse = (403, "IP_NOT_ALLOWED")
    with pytest.raises(ao.AngelOneApiError) as e:                 # nothing is open at Sahi: the executor treats it as refused
        run(b.place(pl))
    assert "IP_NOT_ALLOWED" in str(e.value)
    fake.refuse = (500, "INTERNAL")
    with pytest.raises(angel_orders.Unknown):                     # may exist: the executor halts and a person looks
        run(b.place(pl))

    def down(req):
        if req.url.path.endswith("/apikeys/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        raise httpx.ConnectError("no route")

    async def no_sleep(_s):
        return None
    b2 = sahi_broker.SahiBroker(SahiClient(creds=lambda: CREDS, transport=httpx.MockTransport(down), sleep=no_sleep))
    with pytest.raises(angel_orders.Unknown):
        run(b2.place(pl))


def test_positions_funds_and_margin_in_rupees():
    fake = FakeSahi()
    b = broker(fake)
    oid = run(b.place({"exchange": "NFO", "tradingsymbol": SYM, "transactiontype": "SELL", "quantity": 30, "ordertype": "LIMIT", "producttype": "CARRYFORWARD", "price": 50000}))
    fake.fill(oid, 50000)
    assert run(b.positions()) == [{"tradingsymbol": SYM, "netqty": "-30", "exchange": "NFO"}]
    assert float(run(b.funds())["availablecash"]) == 500000.0
    assert run(b.ltp("NFO", SYM, "S777")) == 50001.0


# ---------------------------------------------------------------------------------------------------------------- the executor
@async_test
async def test_a_strategy_on_sahi_trades_real_at_sahi_entry_then_its_stop(env, monkeypatch):
    fake = FakeSahi()
    b = broker(fake)

    async def sahi_for(c, uid):
        return b
    env.rt.sahi_broker_for = sahi_for
    env.rt.sync("i-bank", env.uid, "BANKNIFTY", {"instrument": dict(SINST), "ltp": 50001.0, "position": None}, MON)
    env.rt.handle([env.ev("ENTRY", "BUY", contract=SYM)], {}, MON)
    await env.rt.tick(MON)
    entry = fake.last("LMT")
    assert entry is not None and entry["txn_type"] == "B" and entry["qty"] == 30 and entry["product"] == "M" and isinstance(entry["price"], int)
    assert env.fb.n == 0                                                          # nothing went to Angel One
    fake.fill(entry["order_id"], 50002.5)
    env.rt.sync("i-bank", env.uid, "BANKNIFTY", {"instrument": dict(SINST), "ltp": 50001.0, "position": PAPER_BUY}, MON)
    await env.rt.tick(secs(5))
    a = env.state()
    assert a["position"]["side"] == "BUY" and a["position"]["entry_price"] == 50002.5 and a["position"]["token"] == "S777"
    stop = fake.last("SL-LMT")
    assert stop is not None and stop["txn_type"] == "S" and stop["trigger_price"] == 4949995 and env.fb.n == 0


@async_test
async def test_an_open_angel_one_position_stays_with_angel_one_whatever_the_strategy_now_reads(env):
    """The broker that HOLDS a position manages it: a strategy moved to Sahi data never sends its Angel One position's stop or exit to Sahi."""
    a = env.rt._acct(env.db, env.uid, "i-bank", "BANKNIFTY", 1.0)
    a["position"] = {"side": "BUY", "qty": 30, "contract": "BANKNIFTY25NOV26FUT", "token": "555", "exch": "NFO"}
    env.rt.sync("i-bank", env.uid, "BANKNIFTY", {"instrument": dict(SINST), "ltp": 50001.0, "position": PAPER_BUY}, MON)
    assert env.rt.on_sahi(a) is False
    a["position"] = None
    assert env.rt.on_sahi(a) is True
    assert env.rt.has_open(env.db, env.uid) == []


def test_a_person_with_only_a_sahi_key_shows_up_for_the_admins_real_access(env):
    from app.broker import sahi_keys, store
    uid = "u-sahi-only"
    assert env.db.execute("SELECT 1 FROM user_broker WHERE user_id=?", (uid,)).fetchone() is None
    sahi_keys.save(env.db, uid, "pk_x", "sk_x", None)
    r = store.row(env.db, uid)
    assert r is not None and r["broker"] == "sahi" and r["real_allowed"] == 0 and r["mode"] == "paper"
    store.grant(env.db, uid, True, 1, None, None, "admin")
    assert store.row(env.db, uid)["real_allowed"] == 1
    assert store.public(store.row(env.db, uid))["angel_set"] is False
