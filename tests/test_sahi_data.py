"""Sahi market data: the token mint, candles (paging, paise -> rupees, UTC -> IST), the scrip master, the hand-written protobuf of the tick
stream, and the engine group that routes each person to the Angel One or the Sahi engine. All answers are made up in the shape the docs give
(docs.sahi.com); nothing here talks to Sahi or Angel One."""
import asyncio
import datetime as dt
import json

import httpx
import pandas as pd
import pytest

from app import data_source
from app.live import sahi_ticks
from app.paper_trading.engine import ALL
from app.providers import sahi_client, sahi_scrip_master
from app.providers.sahi_provider import SahiProvider, _frame
from app.services.sahi_credential_store import SahiCredentials

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CSV = """id,isin,symbol,company_name,series,underlying_symbol,exchange,segment,token,instrument_type,option_type,expiry_date,strike_price,lot_size,tick_size,freeze_quantity,price_precision,price_multiplier
10854,,,Nifty 50,,,NSE,NSE,26000,IDX,,,0.00,0,0.00,0,0,0
10860,,,Nifty Bank,,,NSE,NSE,26009,IDX,,,0.00,0,0.00,0,0,0
12027,INE002A01018,RELIANCE,Reliance Industries,EQ,,NSE,NSE,2885,STK,,,0.00,1,0.10,0,2,1
1914891,,NIFTY27OCT26C25000,,,NIFTY,NSE,NFO,51440,OPTIDX,CE,27-10-2026,25000.00,65,0.05,3510,2,1
1963491,,RELIANCE23NOV26F,,,RELIANCE,NSE,NFO,61697,FUTSTK,,23-11-2026,-0.01,500,0.10,20000,2,1
1963999,,RELIANCE28DEC26F,,,RELIANCE,NSE,NFO,61700,FUTSTK,,28-12-2026,-0.01,500,0.10,20000,2,1
1970001,,BANKNIFTY29DEC26F,,,BANKNIFTY,NSE,NFO,62001,FUTIDX,,29-12-2026,-0.01,30,0.20,900,2,1
2027645,,ALUMINI29JAN27,ALUMINI,,ALUMINI,MCX,MCX,587169,FUTBAS,,29-01-2027,0.00,1,0.05,150,2,1000
"""


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------------------------------------------- scrip master
@pytest.fixture
def master():
    sahi_scrip_master._reset_for_tests(sahi_scrip_master.parse_csv(CSV), sahi_scrip_master._trading_day())
    yield
    sahi_scrip_master._reset_for_tests()


def test_the_scrip_master_keeps_nse_cash_indices_nfo_futures_and_the_nifty_options_only():
    rows = sahi_scrip_master.parse_csv(CSV)
    assert {r["type"] for r in rows} == {"IDX", "STK", "FUTSTK", "FUTIDX", "OPTIDX"}  # no MCX (Sahi streams no MCX)
    opt = next(r for r in rows if r["type"] == "OPTIDX")                              # NIFTY index options only (Channel Break)
    assert (opt["underlying"], opt["strike"], opt["opt"], opt["expiry"]) == ("NIFTY", 25000.0, "CE", "2026-10-27")
    fut = next(r for r in rows if r["id"] == 1963491)
    assert fut["expiry"] == "2026-11-23" and fut["lot_size"] == 500 and fut["tick_size"] == 0.1 and fut["underlying"] == "RELIANCE"


def test_lookups_return_s_tokens_that_can_never_look_like_angel_tokens(master):
    assert run(sahi_scrip_master.resolve_index("NIFTY")).token == "S10854"
    assert run(sahi_scrip_master.resolve_index("BANKNIFTY")).token == "S10860"
    eq = run(sahi_scrip_master.resolve_equity("reliance"))
    assert (eq.token, eq.exch_seg) == ("S12027", "NSE")
    futs = run(sahi_scrip_master.get_future_contracts("RELIANCE"))
    assert [c.token for c in futs] == ["S1963491", "S1963999"] and futs[0].exch_seg == "NFO" and not futs[0].is_index
    assert run(sahi_scrip_master.get_future_contracts("BANKNIFTY"))[0].is_index
    assert run(sahi_scrip_master.get_future_contracts("ALUMINI")) == []
    assert sahi_scrip_master.id_of("S1963491") == 1963491 and sahi_scrip_master.is_sahi_token("S5") and not sahi_scrip_master.is_sahi_token("61697")
    with pytest.raises(ValueError):
        sahi_scrip_master.id_of("61697")


# ---------------------------------------------------------------------------------------------------------------- client
CREDS = SahiCredentials(key_id="pk_test123456", secret="sahi_sk_secretvalue", totp_secret="JBSWY3DPEHPK3PXP")


def _client(handler):
    async def no_sleep(_s):
        return None
    return sahi_client.SahiClient(creds=lambda: CREDS, transport=httpx.MockTransport(handler), sleep=no_sleep)


def test_a_token_is_minted_once_with_the_totp_and_reused_until_it_expires():
    seen = []

    def handler(req: httpx.Request):
        if req.url.path == "/api/v1/apikeys/token":
            body = json.loads(req.content)
            seen.append(body)
            return httpx.Response(200, json={"access_token": "tok1", "token_type": "Bearer", "expires_in": 3600,
                                             "expires_at": (dt.datetime.now(IST) + dt.timedelta(hours=5)).isoformat(), "scope": "marketdata.read"})
        assert req.headers["Authorization"] == "Bearer tok1" and req.headers["User-Agent"]
        return httpx.Response(200, json={"data": {"12027": {"last_trade_price": 251000, "last_trade_time": 1747798260123}, "999": None}})

    c = _client(handler)
    out = run(c.ltp([12027, 999]))
    run(c.ltp([12027]))
    assert out[12027][0] == 2510.0 and 999 not in out
    assert len(seen) == 1 and seen[0]["key_id"] == "pk_test123456" and len(seen[0]["totp"]) == 6 and seen[0]["scopes"] == ["marketdata.read"]


def test_a_401_mints_once_more_and_repeats_the_call():
    mints, calls = [], []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/token"):
            mints.append(1)
            return httpx.Response(200, json={"access_token": f"tok{len(mints)}", "expires_in": 3600})
        calls.append(req.headers["Authorization"])
        if req.headers["Authorization"] == "Bearer tok1":
            return httpx.Response(401, json={"code": "UNAUTHORIZED", "message": "expired"})
        return httpx.Response(200, json={"data": {}})

    run(_client(handler).ltp([1]))
    assert calls == ["Bearer tok1", "Bearer tok2"] and len(mints) == 2


def test_a_regular_key_not_approved_today_says_so():
    def handler(req):
        return httpx.Response(403, json={"code": "Forbidden", "message": "key not approved"})
    with pytest.raises(sahi_client.SahiApiError) as e:
        run(sahi_client.mint("pk_x", "sahi_sk_y", None, transport=httpx.MockTransport(handler)))
    assert "approved" in str(e.value) and e.value.status == 403


def test_candles_are_paged_backwards_and_joined_oldest_first():
    base = int(dt.datetime(2026, 12, 1, 9, 15, tzinfo=IST).timestamp() * 1000)
    asked = []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        q = dict(req.url.params)
        asked.append(q)
        if len(asked) == 1:            # the newest page
            rows = [[base + 60_000 * k, 100, 110, 90, 105, 7] for k in (2, 3)]
            return httpx.Response(200, json={"instrument_id": 5, "size": "1m", "candles": rows, "has_more": True})
        rows = [[base + 60_000 * k, 100, 110, 90, 105, 7] for k in (0, 1)]
        return httpx.Response(200, json={"instrument_id": 5, "size": "1m", "candles": rows, "has_more": False})

    out = run(_client(handler).candles(5, "1m", dt.datetime(2026, 12, 1, tzinfo=IST), dt.datetime(2026, 12, 2, tzinfo=IST)))
    assert [r[0] for r in out] == [base + 60_000 * k for k in range(4)]
    assert int(asked[1]["to"]) == base + 2 * 60_000 - 1 and asked[0]["size"] == "1m"


def test_a_rate_limit_answer_carries_retry_after_and_reads_as_a_rate_limit():
    def handler(req):
        if req.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(429, json={"code": "RATE_LIMITED", "message": "rate limit exceeded"}, headers={"Retry-After": "3"})
    with pytest.raises(sahi_client.SahiApiError) as e:
        run(_client(handler).ltp([1]))
    assert e.value.retry_after == 3.0 and "rate" in str(e.value).lower()      # the engine's candle back-off looks for "rate"


def test_a_rate_limit_is_waited_out_once_as_sahi_asks_then_given_up():
    """5 Dec 2026 restart: one 429 on a 1-minute page left four Sahi strategies without a snapshot until the fault retry."""
    slept, n = [], {"c": 0}

    def handler(req):
        if req.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        n["c"] += 1
        return httpx.Response(429, json={"code": "RATE_LIMITED", "message": "rate limit exceeded"}, headers={"Retry-After": "2"})

    async def sleep(s):
        slept.append(s)
    c = sahi_client.SahiClient(creds=lambda: CREDS, transport=httpx.MockTransport(handler), sleep=sleep)
    with pytest.raises(sahi_client.SahiApiError):
        run(c.ltp([1]))
    assert n["c"] == 2 and 2.0 in slept                          # one more try after Sahi's Retry-After, not a loop


def test_the_gap_between_calls_counts_from_the_answer():
    t = {"now": 0.0}
    slept = []

    async def sleep(s):
        slept.append(round(s, 2)); t["now"] += s

    def handler(req):
        if req.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        t["now"] += 0.4                                           # Sahi takes 0.4 s to answer
        return httpx.Response(200, json={"data": {"1": {"last_trade_price": 100}}})
    c = sahi_client.SahiClient(creds=lambda: CREDS, transport=httpx.MockTransport(handler), sleep=sleep, clock=lambda: t["now"])
    run(c.ltp([1])); run(c.ltp([1]))
    assert slept == [sahi_client.MIN_GAP["ltp"]]                 # the full gap after the answer, not 1.05 - 0.4


def test_no_key_is_a_clear_error():
    c = sahi_client.SahiClient(creds=lambda: None)
    with pytest.raises(sahi_client.SahiNotConfigured):
        run(c.token())


# ---------------------------------------------------------------------------------------------------------------- provider
def test_candles_become_the_same_frame_as_angel_one_gives():
    t = int(dt.datetime(2026, 12, 1, 9, 15, tzinfo=IST).timestamp() * 1000)
    df = _frame([[t, 15497200, 15500000, 15490000, 15495400, 12], [t + 60_000, 15495400, 15496000, 15493000, 15494000, 3]], daily=False)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index[0] == pd.Timestamp("2026-12-01 09:15:00") and df.index.tz is None
    assert df.iloc[0]["open"] == 154972.0 and df.iloc[1]["close"] == 154940.0
    d = _frame([[int(dt.datetime(2026, 12, 1, 9, 15, tzinfo=IST).timestamp() * 1000), 100, 100, 100, 100, 1]], daily=True)
    assert d.index[0] == pd.Timestamp("2026-12-01 00:00:00")


def test_the_provider_strips_the_s_and_asks_the_right_size():
    got = {}

    class FakeClient:
        async def candles(self, iid, size, start, end, include_partial=False):
            got.update(iid=iid, size=size, partial=include_partial)
            return []

        async def token(self):
            return "t"

        def reset_token(self):
            got["reset"] = True

    p = SahiProvider(FakeClient())
    df = run(p.get_intraday_ohlc("NFO", "S1963491", "FIFTEEN_MINUTE", 5, include_partial=True))
    assert df.empty and got == {"iid": 1963491, "size": "15m", "partial": True}
    p.reset_session()
    assert got["reset"] and run(p.get_session()) == "t"


# ---------------------------------------------------------------------------------------------------------------- tick stream
def _ltp_frame(iid, seg, paise, ltt=None):
    inner = sahi_ticks._varint(1 << 3) + sahi_ticks._varint(iid) + sahi_ticks._varint(2 << 3) + sahi_ticks._varint(seg)
    inner += sahi_ticks._varint(3 << 3) + sahi_ticks._varint(7) + sahi_ticks._varint(4 << 3) + sahi_ticks._varint(paise)
    if ltt is not None:
        inner += sahi_ticks._varint(5 << 3) + sahi_ticks._varint(ltt)
    return sahi_ticks._len_field(2, inner)


def test_subscribe_is_encoded_exactly_as_protobuf_does():
    # ClientMessage{subscribe{mode: LTP, instrument_ids: [12027]}}: 0A 06 | 08 01 | 12 02 FB 5D
    assert sahi_ticks.encode_subscribe([12027]) == bytes([0x0A, 0x06, 0x08, 0x01, 0x12, 0x02, 0xFB, 0x5D])
    assert sahi_ticks.encode_unsubscribe([1, 300]) == bytes([0x12, 0x05, 0x0A, 0x03, 0x01, 0xAC, 0x02])


def test_a_tick_frame_becomes_an_app_tick_in_rupees_and_ist():
    ltt = int(dt.datetime(2026, 12, 4, 10, 1, 30, tzinfo=IST).timestamp() * 1000)
    kind, d = sahi_ticks.decode_server_message(_ltp_frame(1963491, 3, 15497250, ltt))
    assert kind == "tick" and d["segment"] == "NFO"
    t = sahi_ticks.tick_from(d)
    assert t.token == "S1963491" and t.ltp == 154972.5 and t.exchange_type == 2 and t.exch_ts.hour == 10 and t.exch_ts.utcoffset() == dt.timedelta(hours=5, minutes=30)
    assert sahi_ticks.tick_from({"instrument_id": 5, "ltp_paise": 0, "segment": "NSE", "ltt_ms": None}) is None


def test_the_feed_stores_builds_minutes_and_tells_listeners():
    feed = sahi_ticks.SahiTickFeed(lambda: None)
    heard = []
    feed.listeners.append(heard.append)
    ltt = int(dt.datetime(2026, 12, 4, 10, 1, 30, tzinfo=IST).timestamp() * 1000)      # a Friday, in session
    feed.accept(_ltp_frame(12027, 1, 251000, ltt))
    feed.accept(_ltp_frame(12027, 1, 252000, ltt + 1000))
    assert feed.latest["S12027"].ltp == 2520.0 and len(heard) == 2
    (m, o, h, lo, c), = feed.builder.minutes("S12027")
    assert (o, h, lo, c) == (2510.0, 2520.0, 2510.0, 2520.0)
    err = sahi_ticks._len_field(5, sahi_ticks._len_field(1, b"BAD") + sahi_ticks._len_field(2, b"nope"))
    assert feed.accept(err) is None and feed.last_error == "BAD: nope"


# ---------------------------------------------------------------------------------------------------------------- engine group
class FakeInst:
    def __init__(self, iid, owner, symbol, instrument_type="FUTURE", lots=2):
        self.id, self.owner, self.symbol, self.instrument_type, self.lots, self.quantity = iid, owner, symbol, instrument_type, lots, lots * 10
        self.timeframe, self.from_date, self.token, self.added_at = "1D", "2026-11-01T00:00:00", "", "2026-11-10T13:50:31"


class FakeFeed:
    def __init__(self):
        self.listeners, self.latest, self.subs, self.connected = [], {}, [], True

    def subscribe(self, ex, tok):
        self.subs.append(tok)

    def status(self):
        return {"connected": True}


class FakeEngine:
    def __init__(self, name):
        self.name, self.instruments, self.snapshots, self.errors, self.faults, self.feed = name, {}, {}, {}, {}, FakeFeed()
        self.added, self.removed = [], []

    async def add(self, symbol, instrument_type, timeframe, size, lookback_days, owner=None, added_at=None, from_date=None, long_only=False, auto=False):
        if symbol == "BAD":
            raise RuntimeError("not on Sahi")
        i = FakeInst(f"{self.name}-{symbol}", owner, symbol, instrument_type, size)
        i.added_at, i.from_date = added_at or "2026-12-05T11:15:00", from_date or i.from_date
        self.instruments[i.id] = i
        self.added.append((symbol, size, lookback_days))
        return i

    def remove(self, iid, owner=ALL):
        self.removed.append(iid)
        return self.instruments.pop(iid, None) is not None

    def owned(self, iid, owner):
        i = self.instruments.get(iid)
        return i if i is not None and (owner is ALL or i.owner == owner) else None

    def journal(self, limit=300, owner=ALL):
        return [{"at": f"2026-12-0{n}", "src": self.name} for n in ((1, 3) if self.name == "angel" else (2,))]

    def overview(self, owner=ALL):
        items = [{"instrument": {"id": i.id}, "position": None, "stats": {"live_trades": 1, "live_wins": 1, "live_realized": 10.0, "unrealized": 0.0}}
                 for i in self.instruments.values() if owner is ALL or i.owner == owner]
        return {"feed": {"name": self.name}, "items": items, "last_tick": None, "totals": {}}


@pytest.fixture
def group(monkeypatch):
    g = data_source.EngineGroup(FakeEngine("angel"))
    g.sahi = FakeEngine("sahi")
    choice = {"u1": "sahi", "u2": "angel"}
    monkeypatch.setattr(data_source, "source_of", lambda uid, c=None: choice.get(uid, "angel"))
    return g


def test_an_add_goes_to_the_persons_engine_and_mcx_always_to_angel_one(group):
    assert run(group.add("RELIANCE", "FUTURE", "1D", 1, 30, owner="u1")).id == "sahi-RELIANCE"
    assert run(group.add("SILVERMIC", "FUTURE", "1D", 1, 30, owner="u1")).id == "angel-SILVERMIC"
    assert run(group.add("RELIANCE", "FUTURE", "1D", 1, 30, owner="u2")).id == "angel-RELIANCE"
    assert group.owned("sahi-RELIANCE", "u1") is not None and group.owned("sahi-RELIANCE", "u2") is None
    assert set(group.instruments) == {"sahi-RELIANCE", "angel-SILVERMIC", "angel-RELIANCE"}
    assert group.remove("sahi-RELIANCE", owner="u1") and group.sahi.removed == ["sahi-RELIANCE"]


def test_without_a_sahi_engine_everything_is_angel_one(group):
    group.sahi = None
    assert run(group.add("RELIANCE", "FUTURE", "1D", 1, 30, owner="u1")).id == "angel-RELIANCE"
    assert group.journal(10) == [{"at": "2026-12-01", "src": "angel"}, {"at": "2026-12-03", "src": "angel"}]


def test_journal_and_overview_join_both_engines(group):
    run(group.add("RELIANCE", "FUTURE", "1D", 1, 30, owner="u1"))
    run(group.add("SILVERMIC", "FUTURE", "1D", 1, 30, owner="u1"))
    assert [e["at"] for e in group.journal(10, owner="u1")] == ["2026-12-03", "2026-12-02", "2026-12-01"]
    ov = group.overview(owner="u1")
    assert {i["source"] for i in ov["items"]} == {"angel", "sahi"} and ov["totals"]["live_trades"] == 2 and ov["totals"]["live_realized"] == 20.0
    assert set(ov["feeds"]) == {"angel", "sahi"}


def test_the_feed_router_sends_s_tokens_to_sahi_and_listeners_to_both(group):
    group.feed.subscribe("NFO", "S1963491")
    group.feed.subscribe("NFO", "61697")
    assert group.sahi.feed.subs == ["S1963491"] and group.angel.feed.subs == ["61697"]
    fn = lambda t: None  # noqa: E731
    group.feed.listeners.append(fn)
    assert fn in group.sahi.feed.listeners and fn in group.angel.feed.listeners
    group.sahi = None
    group.feed.subscribe("NFO", "S1")                 # no Sahi engine: ignored, never sent to Angel One
    assert group.angel.feed.subs == ["61697"]


def test_switching_moves_nse_strategies_keeps_mcx_and_failures_where_they_are(group):
    a = group.angel
    for sym in ("RELIANCE", "SILVERMIC", "BAD"):
        i = FakeInst(f"old-{sym}", "u1", sym)
        a.instruments[i.id] = i
    res = run(data_source.move_strategies(group, "u1", "sahi"))
    assert [m["symbol"] for m in res["moved"]] == ["RELIANCE"]
    assert {k["symbol"] for k in res["kept"]} == {"SILVERMIC", "BAD"}
    assert set(a.instruments) == {"old-SILVERMIC", "old-BAD"} and set(group.sahi.instruments) == {"sahi-RELIANCE"}
    assert group.sahi.added[0][1] == 2                  # same lots
    back = run(data_source.move_strategies(group, "u1", "angel"))
    assert [m["symbol"] for m in back["moved"]] == ["RELIANCE"] and not group.sahi.instruments


def test_a_sahi_engine_has_its_own_files_and_no_shadow(tmp_path, monkeypatch):
    from app.paper_trading.engine import PaperEngine
    paths = {k: tmp_path / v.name for k, v in data_source.SAHI_PATHS.items()}
    e = PaperEngine(SahiProvider(object()), source="sahi", paths=paths, scrip=sahi_scrip_master, feed_factory=sahi_ticks.SahiTickFeed,
                    index_tokens={}, ticker_indices={})
    assert e.shadow is None and isinstance(e.feed, sahi_ticks.SahiTickFeed)
    assert e._p("STATE_PATH") == tmp_path / "watchlist.json" and e._p("JOURNAL_PATH") == tmp_path / "journal.jsonl"
    e._save()
    assert (tmp_path / "watchlist.json").exists()
    assert e._scrip_mod() is sahi_scrip_master and e._idx() == {} and e.journal() == []


# ---------------------------------------------------------------------------------------------------------------- market bar on Sahi (5 Dec 2026)
CSV_IDX = CSV + """10811,,,Nifty Fin Service,,,NSE,NSE,26037,IDX,,,0.00,0,0.00,0,0,0
11266,,,NIFTY MID SELECT,,,NSE,NSE,26074,IDX,,,0.00,0,0.00,0,0,0
1025962,,,Nifty Infrastructure,,,NSE,NSE,26019,IDX,,,0.00,0,0.00,0,0,0
736320,,,Sensex,,,BSE,BSE,1,IDX,,,0.00,0,0.00,0,0,0
736282,,,METAL,,,BSE,BSE,2,IDX,,,0.00,0,0.00,0,0,0
"""


@pytest.fixture
def master_idx():
    sahi_scrip_master._reset_for_tests(sahi_scrip_master.parse_csv(CSV_IDX), sahi_scrip_master._trading_day())
    yield
    sahi_scrip_master._reset_for_tests()


def test_sensex_is_the_only_bse_index_kept_and_the_index_names_are_sahis_own(master_idx):
    rows = sahi_scrip_master.parse_csv(CSV_IDX)
    bse = [r for r in rows if r["segment"] == "BSE"]
    assert [r["name"] for r in bse] == ["SENSEX"]                                      # BSE METAL etc. never collide with NSE names
    assert run(sahi_scrip_master.resolve_index("FINNIFTY")).token == "S10811"           # Sahi calls it "Nifty Fin Service"
    assert run(sahi_scrip_master.resolve_index("MIDCPNIFTY")).token == "S11266"         # ... and "NIFTY MID SELECT"


def test_the_market_bar_maps_to_sahi_tokens_and_leaves_out_what_sahi_does_not_list(master_idx):
    from app.paper_trading.engine import TICKER_INDICES
    t = run(sahi_scrip_master.ticker_indices(TICKER_INDICES))
    assert t["NIFTY"] == ("NSE", "S10854", "NIFTY 50") and t["BANKNIFTY"][1] == "S10860"
    assert t["SENSEX"] == ("BSE", "S736320", "SENSEX") and t["NIFTY INFRA"][1] == "S1025962" and t["FINNIFTY"][2] == "FINNIFTY"
    assert "NIFTY PHARMA" not in t                                                     # not in this list: left out, never guessed
    assert all(tok.startswith("S") for _ex, tok, _l in t.values())


def test_a_bse_index_tick_keeps_its_exchange():
    t = sahi_ticks.tick_from({"instrument_id": 736320, "segment": "BSE", "ltp_paise": 8512345, "ltt_ms": None}, recv_at=1796342400.0)
    assert t.token == "S736320" and t.exchange_type == 3 and t.ltp == 85123.45


class _BarFeed:
    def __init__(self):
        self.subs, self.display_only = [], set()

    def subscribe(self, ex, tok):
        self.subs.append((ex, tok))


def test_the_sahi_engine_gets_its_own_market_bar_and_index_prices(master_idx):
    class E:
        feed = _BarFeed()
    e = E()
    assert run(data_source.attach_sahi_indices(e, tries=1, wait=0))
    assert e._index_tokens == {"BANKNIFTY": ("NSE", "S10860"), "NIFTY": ("NSE", "S10854")}
    assert e._ticker_indices["SENSEX"][1] == "S736320"
    assert ("BSE", "S736320") in e.feed.subs and "S736320" in e.feed.display_only
    assert "S10854" not in e.feed.display_only                                         # NIFTY / BANKNIFTY prices may wake the engine, like Angel's


def test_without_the_instrument_list_the_bar_stays_angel_ones(monkeypatch):
    async def fail(_labels):
        raise RuntimeError("download failed")
    monkeypatch.setattr(sahi_scrip_master, "ticker_indices", fail)

    class E:
        feed = _BarFeed()
    e = E()
    assert not run(data_source.attach_sahi_indices(e, tries=2, wait=0))
    assert not hasattr(e, "_ticker_indices") and e.feed.subs == []


def test_the_market_bar_a_person_sees_follows_their_source(group, monkeypatch):
    monkeypatch.setattr(data_source, "group", group)
    assert data_source.market_engine("u1") is group.angel                               # Sahi's bar not ready yet: Angel One's
    group.sahi._ticker_indices = {"NIFTY": ("NSE", "S10854", "NIFTY 50")}
    assert data_source.market_engine("u1") is group.sahi
    assert data_source.market_engine("u2") is group.angel and data_source.market_engine(None) is group.angel
    group.sahi = None
    assert data_source.market_engine("u1") is group.angel


def test_the_client_counts_calls_errors_and_rate_limits_per_endpoint():
    n = {"ltp": 0}

    def handler(req: httpx.Request):
        if req.url.path.endswith("/apikeys/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        n["ltp"] += 1
        if n["ltp"] == 2:
            return httpx.Response(429, json={"code": "RATE_LIMITED", "message": "slow down"}, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"data": {"10854": {"last_trade_price": 2579630}}})
    c = _client(handler)
    assert run(c.ltp([10854]))[10854][0] == 25796.30
    assert run(c.ltp([10854]))[10854][0] == 25796.30           # the 429 is waited out and the call sent once more
    st = c.stats["ltp"]
    assert (st["calls"], st["errors"], st["rate_limited"]) == (3, 1, 1) and "429" in st["last_error"] and st["last_ms"] is not None
    assert len(c.mint_times) == 1 and c.token_expires_at() is not None


def test_a_cached_list_from_older_code_is_read_again_from_sahi(tmp_path, monkeypatch):
    """5 Dec 2026: the server kept the morning's copy (written before SENSEX was kept) and the market bar lost SENSEX until 06:00 next day."""
    day = sahi_scrip_master._trading_day()
    path = tmp_path / "instruments.json"
    path.write_text(json.dumps({"day": day, "rows": [r for r in sahi_scrip_master.parse_csv(CSV_IDX) if r["segment"] != "BSE"]}))   # no version: old code
    monkeypatch.setattr(sahi_scrip_master, "CACHE_PATH", path)
    sahi_scrip_master._reset_for_tests()
    hits = []

    async def download(transport=None):
        hits.append(1)
        return CSV_IDX
    monkeypatch.setattr(sahi_scrip_master, "_download", download)
    rows = run(sahi_scrip_master.rows())
    assert hits == [1] and any(r["name"] == "SENSEX" for r in rows)
    assert json.loads(path.read_text())["version"] == sahi_scrip_master.CACHE_VERSION
    sahi_scrip_master._reset_for_tests()
    assert run(sahi_scrip_master.rows()) and hits == [1]                               # today's new copy is used, not downloaded again
    sahi_scrip_master._reset_for_tests()


def test_a_moved_strategy_keeps_its_add_time_and_history_start_so_its_position_carries_on(group):
    """5 Dec 2026: gaurav's first switch to Sahi added every strategy as new (added now), so DLF SELL, SUNPHARMA SELL ... showed flat."""
    i = FakeInst("old-DLF", "u1", "DLF")
    i.added_at, i.from_date = "2026-11-11T10:19:43", "2025-12-31T00:00:00"
    group.angel.instruments[i.id] = i
    run(data_source.move_strategies(group, "u1", "sahi"))
    new = group.sahi.instruments["sahi-DLF"]
    assert (new.added_at, new.from_date) == ("2026-11-11T10:19:43", "2025-12-31T00:00:00")
