"""Weekly Hedge — the event / result calendar (owner, 30 Dec 2026: "professionally pata ho kya hai uss din, auto update ho jaaye, hame kuch na karna pade").

Two sources, merged and labelled:
  * MACRO (US Fed / RBI / Union Budget): a built-in, rolling table — correct for the year ahead and shown with no work from anyone. The schedules
    change about once a year, so they live in code; the yearly Budget (1 Feb) is generated so it always appears ahead.
  * RESULTS: the NIFTY heavyweights' board-meeting result days, fetched live from NSE each night, so every quarter's result days fill in by themselves.

Each date is the IST trading day on which NIFTY is exposed to the event: a US Fed decision is announced at 2 p.m. ET, after NIFTY's close, so it
maps to the NEXT trading day; RBI / Budget / results land during Indian hours, so they map to that day (or the next trading day if it is a holiday).
Everything is sandboxed by the caller: a failed fetch keeps the last good results and the built-in macro, and never blocks trading. PAPER.
"""
from __future__ import annotations

import datetime as dt
import logging

log = logging.getLogger(__name__)

# US FOMC rate-decision dates (announced 2 p.m. ET -> after NIFTY's close; NIFTY reacts the next trading day). Fed's 2027 schedule, 12 Nov 2026 revision.
FOMC_US_DECISIONS = [
    "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17",
]  # Oct 26-27 is a strategy-only meeting (no rate decision) and is left out on purpose
# RBI MPC decision days (announced ~10:00 IST, same day). The FY27 calendar; later years fill in when the RBI publishes them.
RBI_DECISIONS = ["2027-02-05"]

# NIFTY heavyweights (the top index weights): NSE symbol -> short name. Their result days make the Weekly Hedge go flat (owner: "jisme nifty me heavy weight ho").
HEAVYWEIGHTS = {
    "HDFCBANK": "HDFC Bank", "ICICIBANK": "ICICI Bank", "RELIANCE": "Reliance", "INFY": "Infosys",
    "BHARTIARTL": "Bharti Airtel", "TCS": "TCS", "LT": "L&T", "ITC": "ITC", "AXISBANK": "Axis Bank",
    "SBIN": "SBI", "KOTAKBANK": "Kotak Bank", "HINDUNILVR": "HUL", "BAJFINANCE": "Bajaj Finance",
    "MARUTI": "Maruti", "M&M": "M&M", "SUNPHARMA": "Sun Pharma", "HCLTECH": "HCL Tech", "TITAN": "Titan",
}

BM_URL = "https://www.nseindia.com/api/corporate-board-meetings?index=equities"
BM_PAGE = "https://www.nseindia.com/companies-listing/corporate-filings-board-meetings"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*", "Referer": BM_PAGE}


def map_trading_day(d: dt.date, is_closed, next_td) -> dt.date:
    """The trading day the market feels the event: `d` itself when the market trades that day, otherwise the next trading day (weekend / holiday)."""
    if d.weekday() < 5 and not is_closed(d):
        return d
    return next_td(d)


def builtin_macro(today: dt.date, is_closed, next_td) -> dict[str, str]:
    """The built-in, labelled macro events from `today` on: US Fed (reacts the trading day AFTER the US decision), RBI (same day), Union Budget (1 Feb)."""
    ev: dict[str, str] = {}
    for s in FOMC_US_DECISIONS:
        try:
            ev[next_td(dt.date.fromisoformat(s)).isoformat()] = "US Fed rate decision (FOMC)"
        except (ValueError, TypeError):
            continue
    for s in RBI_DECISIONS:
        try:
            ev[map_trading_day(dt.date.fromisoformat(s), is_closed, next_td).isoformat()] = "RBI policy (MPC)"
        except (ValueError, TypeError):
            continue
    for yr in (today.year, today.year + 1):
        ev[map_trading_day(dt.date(yr, 2, 1), is_closed, next_td).isoformat()] = "Union Budget"
    t = today.isoformat()
    return {d: l for d, l in ev.items() if d >= t}


def parse_results(rows, today: dt.date, is_closed, next_td, heavyweights: dict[str, str] = HEAVYWEIGHTS) -> dict[str, str]:
    """The heavyweights' result days from NSE's board-meeting rows: {ISO date -> 'Name results'}; a day two of them report reads 'A, B results'."""
    by_date: dict[str, list[str]] = {}
    for x in rows or []:
        if not isinstance(x, dict):
            continue
        name = heavyweights.get(str(x.get("bm_symbol") or "").upper().strip())
        if not name:
            continue
        text = (str(x.get("bm_purpose") or "") + " " + str(x.get("bm_desc") or "")).lower()
        if "financial result" not in text:
            continue
        try:
            d = dt.datetime.strptime(str(x.get("bm_date") or "").strip(), "%d-%b-%Y").date()
        except (ValueError, TypeError):
            continue
        d = map_trading_day(d, is_closed, next_td)
        if d.isoformat() < today.isoformat():
            continue
        by_date.setdefault(d.isoformat(), [])
        if name not in by_date[d.isoformat()]:
            by_date[d.isoformat()].append(name)
    return {d: ", ".join(names) + " results" for d, names in by_date.items()}


async def fetch_board_meetings() -> list:
    """The raw NSE board-meeting feed. Does the cookie handshake NSE's API needs; the parsing (which reads the calendar) is left to a thread by the caller."""
    import httpx
    async with httpx.AsyncClient(headers=_HEADERS, timeout=20.0, follow_redirects=True) as cl:
        await cl.get(BM_PAGE)                        # NSE sets the cookies its API then checks
        r = await cl.get(BM_URL)
        r.raise_for_status()
        rows = r.json()
    if not isinstance(rows, list):
        raise ValueError("NSE's board-meeting feed was not a list")
    return rows
