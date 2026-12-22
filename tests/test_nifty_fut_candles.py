import datetime as dt

from app import nifty_fut_candles
from app.providers.angelone_scrip_master import FutureContract


def _c(sym, exp, under="NIFTY", idx=True):
    return FutureContract(underlying=under, trading_symbol=sym, token=sym, exch_seg="NFO", expiry=exp, is_index=idx, lot_size=65)


def test_pick_takes_the_two_nearest_live_nifty_index_futures():
    cons = [_c("NIFTY26JAN27FUT", "2027-01-26"), _c("NIFTY29DEC26FUT", "2026-12-29"), _c("NIFTY24NOV26FUT", "2026-11-24"),
            _c("NIFTY23FEB27FUT", "2027-02-23"), _c("BANKNIFTY29DEC26FUT", "2026-12-29", "BANKNIFTY"), _c("NIFTYNXT50", "2026-12-29", "NIFTYNXT50")]
    got = nifty_fut_candles.pick(cons, dt.date(2026, 12, 22))
    assert [c.trading_symbol for c in got] == ["NIFTY29DEC26FUT", "NIFTY26JAN27FUT"]
