"""Local store of every candle the live engine has seen (data/paper_trading/candles.db).

Why: Angel One serves only the last ~25 days of 1-minute candles, and a futures contract disappears from its master when it expires.
Keeping what we have already fetched lets the engine re-evaluate a whole multi-contract history (Oct leg -> Nov leg -> Dec leg) later,
exactly as it was seen. Only REAL candles from Angel One are stored; a stored candle is overwritten by a later fetch of the same bar.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path

import pandas as pd

DB = Path("data/paper_trading/candles.db")
SCHEMA = """CREATE TABLE IF NOT EXISTS candles (
  token TEXT NOT NULL, interval TEXT NOT NULL, ts TEXT NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL, volume REAL,
  PRIMARY KEY (token, interval, ts)) WITHOUT ROWID"""
_READY: set[str] = set()


def _conn(db: Path | None = None) -> sqlite3.Connection:
    db = Path(db or DB)
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db, timeout=30)
    key = str(db.resolve())
    if key not in _READY:
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass
        c.execute(SCHEMA)
        _READY.add(key)
    return c


def put(token: str, interval: str, df: pd.DataFrame, db: Path | None = None) -> int:
    if df is None or df.empty:
        return 0
    # the columns as lists, not df.iterrows() (about 150 µs a row: 56 ms for one day of minutes, on the event loop the trading decisions
    # share; 23 Dec 2026): the same rows are written
    o, h, lo, cl = (df[k].tolist() for k in ("open", "high", "low", "close"))
    v = df["volume"].tolist() if "volume" in df else None
    tok = str(token)
    rows = [(tok, interval, ts.strftime("%Y-%m-%d %H:%M:%S"), float(o[i]), float(h[i]), float(lo[i]), float(cl[i]), float(v[i]) if v is not None else 0.0)
            for i, ts in enumerate(df.index) if min(o[i], h[i], lo[i], cl[i]) > 0]
    with _conn(db) as c:
        c.executemany("INSERT OR REPLACE INTO candles VALUES (?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def rows(token: str, interval: str, since: dt.datetime | None = None, db: Path | None = None) -> list[tuple]:
    """get() as (time, open, high, low, close) tuples, without pandas: the Top Bottom 15-minute chart reads 10 days of minutes this way, in a
    worker thread (get() + iterrows took 0.6 s of the event loop for them, 23 Dec 2026)."""
    q, a = "SELECT ts, open, high, low, close FROM candles WHERE token=? AND interval=?", [str(token), interval]
    if since is not None:
        q += " AND ts >= ?"
        a.append(since.strftime("%Y-%m-%d %H:%M:%S"))
    with _conn(db) as c:
        got = c.execute(q + " ORDER BY ts", a).fetchall()
    p = dt.datetime.fromisoformat
    return [(p(t), float(o), float(h), float(lo), float(cl)) for t, o, h, lo, cl in got]


def get(token: str, interval: str, since: dt.datetime | None = None, db: Path | None = None) -> pd.DataFrame:
    q, a = "SELECT ts, open, high, low, close, volume FROM candles WHERE token=? AND interval=?", [str(token), interval]
    if since is not None:
        q += " AND ts >= ?"
        a.append(since.strftime("%Y-%m-%d %H:%M:%S"))
    with _conn(db) as c:
        rows = c.execute(q + " ORDER BY ts", a).fetchall()
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
    if df.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")[["open", "high", "low", "close", "volume"]].astype(float)


def merge(stored: pd.DataFrame, fresh: pd.DataFrame) -> pd.DataFrame:
    """Union by timestamp; the fresh fetch wins for bars present in both."""
    if stored.empty:
        return fresh
    if fresh.empty:
        return stored
    out = pd.concat([stored[~stored.index.isin(fresh.index)], fresh]).sort_index()
    return out


def drop_day(interval: str, day: dt.date, db: Path | None = None) -> int:
    """Remove every stored candle of `interval` dated `day` (all tokens). Used at start-up for today's daily bars: one fetched during the session
    was still forming, and kept in the store it would pass as that day's real close the next morning."""
    with _conn(db) as c:
        return c.execute("DELETE FROM candles WHERE interval=? AND ts LIKE ?", (interval, day.isoformat() + "%")).rowcount
