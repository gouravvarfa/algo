"""Candles from Sahi with the same calls and the same DataFrame shape as AngelOneProvider (app/providers/angelone_provider.py), so the
paper engine runs unchanged on either source.

DataFrame: index = naive IST timestamps (the start of each candle; daily candles at midnight), columns open/high/low/close/volume as float,
prices in rupees. Tokens are the app's Sahi tokens ("S" + instrument_id, see sahi_scrip_master).
"""
from __future__ import annotations

import datetime as dt
import logging

import pandas as pd

from app.indicators.confirmed_bars import drop_incomplete_trailing_bars, drop_incomplete_trailing_daily_bar
from app.providers import sahi_scrip_master as scrip_master
from app.providers.angelone_provider import INTERVAL_MINUTES
from app.providers.sahi_client import IST, SIZES, SahiApiError, SahiClient

log = logging.getLogger("sahi")
COLUMNS = ["open", "high", "low", "close", "volume"]


def _frame(rows: list[list], daily: bool) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    idx = [dt.datetime.fromtimestamp(r[0] / 1000.0, IST).replace(tzinfo=None) for r in rows]
    if daily:
        idx = [t.replace(hour=0, minute=0, second=0, microsecond=0) for t in idx]
    df = pd.DataFrame({"open": [r[1] / 100.0 for r in rows], "high": [r[2] / 100.0 for r in rows], "low": [r[3] / 100.0 for r in rows],
                       "close": [r[4] / 100.0 for r in rows], "volume": [float(r[5]) if len(r) > 5 else 0.0 for r in rows]},
                      index=pd.DatetimeIndex(idx, name="date"))
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df[COLUMNS].astype(float)


class SahiProvider:
    name = "sahi"

    def __init__(self, client: SahiClient | None = None) -> None:
        self.client = client or SahiClient()
        self.relogins = 0

    # the tick feed asks for these (same names as AngelOneProvider's)
    async def get_session(self) -> str:
        return await self.client.token()

    def reset_session(self) -> None:
        self.relogins += 1
        self.client.reset_token()

    async def _rows(self, symbol_token: str, interval: str, start: dt.datetime, end: dt.datetime, include_partial: bool = False) -> list[list]:
        size = SIZES.get(interval)
        if size is None:
            raise SahiApiError(f"interval {interval} is not offered by Sahi")
        return await self.client.candles(scrip_master.id_of(symbol_token), size, start, end, include_partial=include_partial)

    async def get_intraday_ohlc(self, exch_seg: str, symbol_token: str, interval: str, days_back: int = 5,
                                include_partial: bool = False) -> pd.DataFrame:
        """Only closed candles unless include_partial (same rule as AngelOneProvider.get_intraday_ohlc)."""
        now = dt.datetime.now(IST)
        rows = await self._rows(symbol_token, interval, now - dt.timedelta(days=days_back), now, include_partial=include_partial)
        df = _frame(rows, interval == "ONE_DAY")
        if not include_partial and len(df):
            now_naive = now.replace(tzinfo=None)
            if interval == "ONE_DAY":
                df = drop_incomplete_trailing_daily_bar(df, now_naive)
            else:
                df = drop_incomplete_trailing_bars(df, INTERVAL_MINUTES[interval], now_naive)
        return df

    async def get_daily_ohlc_range(self, exch_seg: str, symbol_token: str, from_dt: dt.datetime, to_dt: dt.datetime) -> pd.DataFrame:
        f = from_dt if from_dt.tzinfo else from_dt.replace(tzinfo=IST)
        t = to_dt if to_dt.tzinfo else to_dt.replace(tzinfo=IST)
        return _frame(await self._rows(symbol_token, "ONE_DAY", f, t), True)

    async def resolve_index(self, name: str):
        return await scrip_master.resolve_index(name)

    async def resolve_equity(self, symbol: str):
        return await scrip_master.resolve_equity(symbol)

    async def resolve_stock_future(self, symbol: str):
        return await scrip_master.resolve_stock_future(symbol)
