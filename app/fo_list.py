"""The F&O stock list, kept up to date by itself (owner, 14 Dec 2026: 'f and o ke liya autoupdate system banao ... announcement me dikhe ki yah hata
hai yah juda hai').

Once a trading day (before the Auto Stocks scan) the NSE stock futures are read from Angel One's scrip master (the cached copy the app already
keeps). When the set of underlyings changed, the new list is stored in data/auto_picks/fo_live.json with the change (added / removed); the notice
banner on every page shows it for NOTICE_DAYS. Test symbols (e.g. '011NSETEST') are left out. A suspicious read (too few stocks, or too many
changes at once) is not applied: the last good list stays and the reason is logged.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)

BASE_PATH = Path(__file__).parent / "providers" / "fo_stocks.json"        # the list shipped with the code (fallback)
LIVE_PATH = Path(__file__).resolve().parents[1] / "data" / "auto_picks" / "fo_live.json"
NOTICE_DAYS = 7
MIN_STOCKS = 150                     # NSE has ~200+ stock futures: fewer means a broken read
MAX_CHANGES = 40                     # more changes in one go also means a broken read
TEST = re.compile(r"NSETEST", re.I)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _load() -> dict:
    try:
        return json.loads(LIVE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def symbols() -> list[str]:
    """Today's F&O stocks: the self-updated list, else the one shipped with the code."""
    got = _load().get("symbols")
    return list(got) if got else list(json.loads(BASE_PATH.read_text(encoding="utf-8"))["symbols"])


def compare(old: set[str], rows: list[dict]) -> tuple[set[str] | None, str]:
    """The new set from scrip-master rows, or None with the reason when the read looks wrong."""
    new = {r["name"] for r in rows if r.get("exch_seg") == "NFO" and r.get("instrumenttype") == "FUTSTK" and r.get("name") and not TEST.search(r["name"])}
    if len(new) < MIN_STOCKS:
        return None, f"only {len(new)} stock futures read (fewer than {MIN_STOCKS}): list not changed"
    if len(new ^ old) > MAX_CHANGES:
        return None, f"{len(new ^ old)} changes at once (more than {MAX_CHANGES}): list not changed"
    return new, ""


def apply(rows: list[dict], now: dt.datetime | None = None) -> dict | None:
    """Store the new list when it changed; returns the change ({date, added, removed}) or None."""
    now = now or dt.datetime.now(IST)
    cur = _load()
    old = set(cur.get("symbols") or symbols())
    new, why = compare(old, rows)
    cur["checked_at"] = now.strftime("%Y-%m-%d %H:%M")
    if new is None:
        cur["last_problem"] = why
        log.warning("F&O list: %s", why)
        change = None
    else:
        cur.pop("last_problem", None)
        change = None
        if new != old:
            change = {"date": now.date().isoformat(), "added": sorted(new - old), "removed": sorted(old - new)}
            cur.setdefault("changes", []).append(change)
            cur["changes"] = cur["changes"][-30:]
            log.info("F&O list updated: +%s -%s", change["added"], change["removed"])
        cur["symbols"] = sorted(new)
    LIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LIVE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=0), encoding="utf-8")
    tmp.replace(LIVE_PATH)
    return change


async def refresh(now: dt.datetime | None = None) -> dict | None:
    from app.providers import angelone_scrip_master as asm
    return apply(await asm._fetch_scrip_master(), now)


def notices(now: dt.date | None = None) -> list[dict]:
    """Recent changes for the banner (last NOTICE_DAYS days), newest first."""
    today = now or dt.datetime.now(IST).date()
    out = []
    for c in reversed(_load().get("changes") or []):
        if (today - dt.date.fromisoformat(c["date"])).days > NOTICE_DAYS:
            continue
        parts = []
        if c["added"]:
            parts.append("jude: " + ", ".join(c["added"]))
        if c["removed"]:
            parts.append("hate: " + ", ".join(c["removed"]))
        out.append({"date": c["date"], "added": c["added"], "removed": c["removed"],
                    "text": f"F&O list {c['date']} ko update hui — " + " · ".join(parts) + ". Auto Stocks aur Best list ab nayi list par chalti hai."})
    return out
