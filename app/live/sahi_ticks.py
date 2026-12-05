"""Live ticks from Sahi's market-data stream (wss://direct.sahi.com/v1/stream/marketdata), behind the same interface as the Angel One
TickFeed (app/live/ticks.py): latest prices, 1-minute candles built from ticks, listeners, subscribe / unsubscribe, health.

Protocol (docs.sahi.com market-data reference and the official SDK sahiapi 0.5.0): `Authorization: Bearer <token>` and a User-Agent on the
upgrade request; binary protobuf frames, package sahi.direct.marketdata.v1. The client sends ClientMessage{subscribe(1): {mode(1),
instrument_ids(2)} | unsubscribe(2): {instrument_ids(1)}}; the server sends ServerMessage{ack(1) | ltp_tick(2) | quote_tick(3) | depth_tick(4) |
error(5)}. A tick: instrument_id(1), exchange_segment(2), instrument_type(3), last_trade_price(4, paise), last_trade_time(5, epoch ms,
absent for indices). The server pings every 30 s (answered by the websockets library). Close codes: 4401 token expired, 4403 no
marketdata.read scope, 4408 ping timeout, 4429 too many connections. Nothing survives a reconnect: everything is subscribed again.

The few protobuf messages are encoded / decoded by hand below (varints and length-delimited fields only), so no protobuf package is needed.
Tokens in and out are the app's Sahi tokens ("S" + instrument_id). Prices here are REAL traded prices from the exchange feed.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time

import websockets

from app.live.ticks import EXCHANGE_TYPE, IST, Tick, TickFeed
from app.providers import sahi_scrip_master
from app.providers.sahi_client import API_BASE, USER_AGENT

log = logging.getLogger("ticks.sahi")
URL = API_BASE.replace("https://", "wss://") + "/v1/stream/marketdata"
MODE_LTP = 1
SUB_CHUNK = 200
SEGMENTS = {1: "NSE", 2: "BSE", 3: "NFO", 4: "BFO"}      # Sahi's ExchangeSegment enum


# ---------------------------------------------------------------------------------------------------------------- minimal protobuf
def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1                                   # int64 two's complement, like protobuf
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _read_varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        if i >= len(buf):
            raise ValueError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def _len_field(num: int, payload: bytes) -> bytes:
    return _varint((num << 3) | 2) + _varint(len(payload)) + payload


def _packed(num: int, values) -> bytes:
    return _len_field(num, b"".join(_varint(int(v)) for v in values))


def encode_subscribe(ids, mode: int = MODE_LTP) -> bytes:
    return _len_field(1, _varint((1 << 3) | 0) + _varint(mode) + _packed(2, ids))


def encode_unsubscribe(ids) -> bytes:
    return _len_field(2, _packed(1, ids))


def _fields(buf: bytes) -> list[tuple[int, int, object]]:
    """(field number, wire type, value): varints as int, length-delimited as bytes; fixed 32/64-bit values are skipped over."""
    out, i = [], 0
    while i < len(buf):
        key, i = _read_varint(buf, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _read_varint(buf, i)
            out.append((num, wt, v))
        elif wt == 2:
            n, i = _read_varint(buf, i)
            if i + n > len(buf):
                raise ValueError("truncated field")
            out.append((num, wt, buf[i:i + n]))
            i += n
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        else:
            raise ValueError(f"unsupported wire type {wt}")
    return out


def decode_server_message(raw: bytes) -> tuple[str, dict]:
    """('tick', {instrument_id, segment, ltp_paise, ltt_ms}) | ('ack', {}) | ('error', {code, message}) | ('unknown', {})."""
    for num, wt, val in _fields(raw):
        if wt != 2:
            continue
        if num in (2, 3, 4):                              # ltp_tick, quote_tick, depth_tick: the first five fields are the same
            d = {"instrument_id": None, "segment": None, "ltp_paise": None, "ltt_ms": None}
            for n2, w2, v2 in _fields(val):
                if w2 != 0:
                    continue
                if n2 == 1:
                    d["instrument_id"] = v2
                elif n2 == 2:
                    d["segment"] = SEGMENTS.get(v2)
                elif n2 == 4:
                    d["ltp_paise"] = v2 - (1 << 64) if v2 >= 1 << 63 else v2
                elif n2 == 5:
                    d["ltt_ms"] = v2
            return "tick", d
        if num == 1:
            return "ack", {}
        if num == 5:
            d = {"code": "", "message": ""}
            for n2, w2, v2 in _fields(val):
                if w2 == 2 and n2 in (1, 2):
                    d["code" if n2 == 1 else "message"] = v2.decode("utf-8", "replace")
            return "error", d
    return "unknown", {}


def tick_from(d: dict, recv_at: float | None = None) -> Tick | None:
    """A decoded tick -> the app's Tick (rupees, IST, token "S"+id), or None when it is not a usable price (never guesses)."""
    iid, ltp, seg = d.get("instrument_id"), d.get("ltp_paise"), d.get("segment")
    if not iid or ltp is None or ltp <= 0:
        return None
    recv_at = recv_at or time.time()
    ts = dt.datetime.fromtimestamp((d["ltt_ms"] / 1000.0) if d.get("ltt_ms") else recv_at, IST)   # an index tick has no trade time
    et = EXCHANGE_TYPE.get(seg if seg in ("NSE", "NFO", "BSE", "BFO") else "NSE")
    return Tick(sahi_scrip_master.token_of(iid), et, ltp / 100.0, ts, recv_at)


# ---------------------------------------------------------------------------------------------------------------- the feed
class SahiTickFeed(TickFeed):
    """TickFeed with Sahi's transport. `get_session` returns the access token (SahiProvider.get_session)."""

    def _ids(self, toks) -> list[int]:
        out = []
        for t in toks:
            try:
                out.append(sahi_scrip_master.id_of(t))
            except ValueError:
                log.warning("not a Sahi token, not subscribed: %s", t)
        return sorted(set(out))

    async def _send_subscribe(self, subs: dict[int, set[str]], action: int = 1) -> None:
        if self._ws is None:
            return
        ids = self._ids(t for toks in subs.values() for t in toks)
        for i in range(0, len(ids), SUB_CHUNK):
            chunk = ids[i:i + SUB_CHUNK]
            try:
                await self._ws.send(encode_subscribe(chunk) if action else encode_unsubscribe(chunk))
            except Exception as exc:                    # the reconnect loop subscribes everything again
                log.warning("Sahi %s failed: %s", "subscribe" if action else "unsubscribe", exc)
                return

    def accept(self, raw: bytes) -> Tick | None:
        """One binary frame from the server: a price is stored, built into minutes and handed to the listeners."""
        try:
            kind, d = decode_server_message(raw)
        except ValueError as exc:
            log.warning("Sahi frame not understood: %s", exc)
            return None
        if kind == "error":
            self.last_error = f"{d.get('code')}: {d.get('message')}"[:200]
            log.warning("Sahi stream error: %s", self.last_error)
            return None
        if kind != "tick":
            return None
        t = tick_from(d)
        if t is None:
            return None
        self.latest[t.token] = t
        self.builder.add(t)
        self._notify(t)
        if t.token not in self.display_only:
            self.updated.set()
        return t

    async def _run(self) -> None:
        delay = 1.0
        while not self._stop:
            try:
                token = await self._get_session()
                headers = {"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT}
                async with websockets.connect(URL, additional_headers=headers, open_timeout=15, max_size=2**20,
                                              ping_interval=None) as ws:      # the server pings; the library answers
                    self._ws, self.connected, self.last_error = ws, True, None
                    delay = 1.0
                    await self._send_subscribe(self.subs)
                    log.info("Sahi tick feed connected (%d tokens)", sum(len(v) for v in self.subs.values()))
                    async for msg in ws:
                        if isinstance(msg, (bytes, bytearray)):
                            self.accept(bytes(msg))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                code = getattr(getattr(exc, "rcvd", None), "code", None)
                self.last_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                log.warning("Sahi tick feed dropped: %s", self.last_error)
                if self._reset_session and (code == 4401 or "401" in self.last_error):
                    self._reset_session()               # the token expired (06:00 IST) or was revoked: mint again
                if code in (4403, 4429):
                    delay = max(delay, 60.0)            # missing scope / too many connections: retrying fast cannot help
            finally:
                self.connected, self._ws = False, None
            if self._stop:
                break
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60.0)
