"""NIFTY futures 15-minute candles into the local candle store (owner, 22 Dec 2026: "nifty ka future chart me karna hai", "angel one se
nikalo"): the current and the next monthly contract, fetched with the app's OWN Angel One session (the provider every other caller uses: no
second login), once at start-up and then every hour; a 403 rate-limit refusal is only logged and tried at the next round. Read-only data,
no order is ever sent. The contracts (token, symbol, expiry) are written to data/nifty_fut/contracts.json for the charts and research."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

OUT = Path("data/nifty_fut/contracts.json")
INTERVAL = "FIFTEEN_MINUTE"
DAYS_BACK = 90                       # Angel One serves up to 200 days of 15-minute candles a call; 90 covers the current and the next month
EVERY_S = 3600


def pick(contracts: list, today: dt.date, n: int = 2) -> list:
    """The nearest NIFTY index futures (FUTIDX, underlying exactly NIFTY) not yet expired, nearest first."""
    rows = [c for c in contracts if c.underlying.upper() == "NIFTY" and c.is_index and dt.date.fromisoformat(c.expiry) >= today]
    return sorted(rows, key=lambda c: c.expiry)[:n]


async def fetch_once(provider) -> dict:
    from app.live import candle_store
    from app.providers import angelone_scrip_master
    today = dt.date.today()
    cons = pick(await angelone_scrip_master.get_future_contracts("NIFTY"), today)
    done = {}
    for c in cons:
        df = await provider.get_intraday_ohlc(c.exch_seg, c.token, INTERVAL, days_back=DAYS_BACK)
        n = await asyncio.to_thread(candle_store.put, c.token, INTERVAL, df)
        done[c.trading_symbol] = {"token": c.token, "expiry": c.expiry, "lot_size": c.lot_size, "rows": n}
        await asyncio.sleep(2)                   # gentle on Angel One's candle limits
    if done:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"updated": dt.datetime.now().isoformat(timespec="seconds"), "interval": INTERVAL, "contracts": done}, indent=1))
    return done


async def loop(provider) -> None:
    await asyncio.sleep(120)                     # after the start-up rush
    while True:
        try:
            got = await fetch_once(provider)
            log.info("NIFTY futures 15-minute candles stored: %s", {k: v["rows"] for k, v in got.items()})
        except Exception as exc:                 # a 403 rate-limit page or a network error: the next round tries again
            log.warning("NIFTY futures candles not fetched this round: %s", str(exc)[:160])
        await asyncio.sleep(EVERY_S)
