"""
Intraday execution of the Top-Bottom system (replay "Intraday 1-min" mode).

Responsibilities are split exactly as the daily strategy defines them:
  - DAILY candles own the structure. System points (latest confirmed Top /
    Bottom) come from the unchanged `detect_confirmed_swings` on daily closes
    and are only used once confirmed: on trading day D the levels known are
    those confirmed by D-1's close. Nothing from D itself is used before D
    has closed, so there is no look-ahead.
  - 1-MINUTE candles drive the playback: every minute is evaluated in order
    for system-point crossings, stop-loss hits, breakeven and exits.
  - The first 15-MINUTE candle (09:15-09:30, built from the 1-minute candles
    of that window) is used ONLY when the existing gap protocol triggers
    (gap_protocol.is_gap_through_stop / is_gap_past_system_point).

Rules reused unchanged from the daily engine (backtest.py):
  - BUY system point = latest confirmed Top, SELL = latest confirmed Bottom;
    initial stop = the opposite latest swing; no entry without that anchor.
  - The stop only ever trails forward (BUY up / SELL down) when a new opposite
    swing confirms - at the next day's open here, since swings confirm on
    daily closes.
  - REVERSING only at the latest System Point (owner, 26 Nov 2026): when a stop is hit the position exits; the opposite side is entered at the
    same price only if the stop IS the latest opposite Top / Bottom; a stop at an older or nearer level exits FLAT (STOP_EXIT_NO_REVERSAL)
    and waits for the latest Top / Bottom to be crossed. Otherwise as before: the opposite
    side is entered at the same price (the stop level becomes the new SELL/BUY
    system point), if the opposite anchor exists. After a GAP exit there is no
    automatic reverse - a fresh entry needs a genuine system-point crossing.
  - 2% profit -> breakeven stop (intrabar high/low), disabled when a new
    same-direction swing confirmed after entry.

Execution rules (decided with the user, 2026-10-10):
  - A level is crossed when the 1-minute high/low trades strictly beyond it.
  - Fill = the level, unless the candle OPENED beyond it (a gap through), in
    which case the candle's open is the fill. Signal price (the level) and
    fill price are both recorded.
  - Within ONE candle the intrabar order is unknown. Conservative rule: the
    adverse move for the open position is assumed to come first (BUY: low,
    SELL: high). A reversal made inside that candle is then exposed to the
    candle's other extreme. At most two stop-outs are processed per candle;
    any such chain is flagged `ambiguous`. A candle's high and low can each
    trigger only one thing on its assumed path (an entry made at the high
    cannot meet that same high again as a stop). A stop is always checked
    before breakeven. If a flat candle touches both system points, the nearer one to
    the candle's open is taken first (flagged ambiguous).
  - Whipsaw = a position entered and stopped out on the same trading day.
No slippage/brokerage is applied here.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from app.strategy.top_bottom.gap_protocol import (
    NSE,
    FirstCandle,
    Session,
    is_gap_past_system_point,
    is_gap_through_stop,
)
from app.strategy.top_bottom.models import Trade
from app.ops.stats import tracked
from app.strategy.top_bottom.swing_detection import detect_confirmed_swings

BREAKEVEN_TRIGGER_PCT = 0.02
BREAKEVEN_EVENT = "2% PROFIT → BREAKEVEN SL"
WHIPSAW_EVENT = "WHIPSAW (entered and stopped out the same day)"
NEW_SP_EVENT = "NEW SYSTEM POINT confirmed before +2% \u2192 structural trailing only"
BREAKEVEN_EXIT = "BREAKEVEN_EXIT_AFTER_2_PERCENT_PROFIT"
ENTRY_DAY_STOP_EXIT = "ENTRY_DAY_STOP_EXIT"
ENTRY_DAY_STOP_PCT = 0.01   # the live engine passes this: entry-day stop = entry price -/+ 1%
CAPPED_STOP_EXIT = "CAPPED_1_PERCENT_STOP_EXIT"
GAP_EXIT_NO_REVERSAL = "GAP_EXIT_15M_NO_REVERSAL"   # a gap exit (15-minute rule) of a stop at an older System Point: exit, stay FLAT (owner, 26 Nov 2026)
STOP_EXIT_NO_REVERSAL = "STOP_EXIT_NO_REVERSAL"   # the stop was not the latest opposite System Point: exit, stay FLAT (owner, 26 Nov 2026)
NOT_TAKEN_OVER = "NOT_TAKEN_OVER"   # history's position at the moment the instrument was added: never shown as a live trade
NEXT_DAY_REENTRY_FROM = dt.date(2026, 10, 27)   # from this day on, a position stopped out on its entry day may be re-entered NEXT day at the same System Point (earlier days keep their recorded result)
STRUCT_CAP_DISTANCE = 0.02  # structural stop this far (or farther) from the entry price -> the 1% stop stays instead
FIRST_15_START, FIRST_15_END = dt.time(9, 15), dt.time(9, 30)
LATE_OPEN = dt.timedelta(minutes=60)   # a day whose first minute is this much after the session start opened late: its first 15-minute candle starts then
# Owner, 17 Dec 2026 (SILVERMIC: the 1% capped stop closed the SELL at 09:00 and the 14:57 cross of the Top 153,661 was then refused):
# "ajj toh stop loss system point par aajana chahiye", "agar system point cross hota hai toh wapis entry le", "din ki 2 entry hona chahiye bus".
# From this day on: (1) no capped stop - from the day after entry the stop is the System Point, however far; (2) a 1% stop no longer blocks
# the rest of the day - a System Point crossing enters again, up to MAX_TRADES_PER_DAY. Earlier days keep their recorded result.
SP_STOP_FROM = dt.date(2026, 12, 18)
MAX_TRADES_PER_DAY = 2      # decided with the user, 10 Nov 2026: at most two entries (reversals included) per trading day


@dataclass(frozen=True)
class Minute:
    ts: dt.datetime
    open: float
    high: float
    low: float
    close: float


@dataclass
class IntradayInitial:
    """State at the first replay minute, reconstructed from earlier history: an open position (with its
    stop / breakeven status) and/or the waiting state after a breakeven exit (block_after)."""
    trade: Trade | None = None
    block_after: int | None = None


@dataclass
class IntradayResult:
    trades: list[Trade]
    levels: list[tuple[dt.datetime, float | None, float | None]]  # day start, latest Top, latest Bottom
    notes: list[dict]  # plain-words gap/15-minute rule events, each with the time it becomes known
    flags: list[dict]  # data-quality flags per trading day
    blocked: list[dict] = field(default_factory=list)  # entries/reversals refused by the optional separation filter


def _f(v: float) -> str:
    return f"{v:,.2f}"


@tracked("top_bottom.run_intraday")
def stop_is_breakeven(t: Trade) -> bool:
    """The 2%-profit breakeven stop (the entry price), not a System Point."""
    return t.breakeven_date is not None and abs(t.active_stop - t.entry_price) <= 1e-6


def stop_is_percent(t: Trade) -> bool:
    """A 1% stop (the entry-day stop, or the capped stop while the structural one is too far), not a System Point."""
    return t.entry_day_sl is not None and abs(t.active_stop - t.entry_day_sl) <= 1e-6


def run_intraday(
    symbol: str,
    daily_dates: list[dt.datetime],
    daily_closes: list[float],
    minutes: list[Minute],
    initial: IntradayInitial | None = None,
    first15: dict[dt.date, FirstCandle] | None = None,
    min_separation: float | None = None,
    entry_day_stop_pct: float | None = None,
    struct_cap_distance: float | None = None,
    roll_in: str | None = None,
    breakeven_pct: float | None = None,       # None = the index rule (2%); stocks pass 3%
    next_day_reentry_from: dt.date | None = NEXT_DAY_REENTRY_FROM,
    sp_stop_from: dt.date | None = SP_STOP_FROM,   # from this day: no capped stop, and a 1% stop does not end the day's entries (owner, 17 Dec 2026)
    session: Session = NSE,                   # NSE 09:15-15:30; MCX gold / silver start at 09:00
    flat_from: dt.datetime | None = None,     # the moment the instrument was added: a position held then is not taken over (see below)
    entries_from_day: dt.date | None = None,  # hold rule: from this day (the contract's cutoff) no NEW position here; the open one is still managed
    start_at: dt.datetime | None = None,      # hold rule: this contract takes over at this moment (earlier minutes only give the day its open / first candle)
    roll_fill: float | None = None,           # the take-over fill (default: that minute's open)
    roll_reverse: bool = False,               # the take-over is the REVERSAL of the previous contract's position (closed by its stop / System Point)
    no_entry_day: dt.date | None = None,      # a 1% stop closed the previous contract's position on this day: nothing more is entered that day
) -> IntradayResult:
    """Pure function: completed daily history + 1-minute candles in, trades out.
    `daily_*` must contain only daily candles of days BEFORE or EQUAL to the
    last minute day; a day's own daily candle is never used on that day.

    entry_day_stop_pct (optional, OFF when None): on the day a position is ENTERED (including a stop-and-reverse entry) its stop is
    exactly entry -/+ this fraction (BUY below, SELL above), replacing the structural stop for that day only. If it is hit the
    position closes (ENTRY_DAY_STOP_EXIT) and the strategy stays FLAT, like after a breakeven exit: no reverse, and a new entry
    needs a System Point confirmed after the exit. From the next day the ordinary structural / trailing stop applies again.
    next_day_reentry_from (a date; None = OFF): on days from that date on, after an ENTRY_DAY_STOP_EXIT on the previous trading day, the SAME
    side may be entered again when its System Point (the very same, already used one) is crossed again; the stop-out day itself stays flat, there is
    no reverse, and only that one next trading day gets this; after it the rule above applies again.

    roll_in ("BUY" / "SELL", optional): the position of the PREVIOUS contract is being rolled into this one. On the very first minute of the first
    day in `minutes` (if still flat) a fresh entry in that direction is taken at that minute's open, with this contract's OWN System Points:
    the stop is this contract's latest opposite point, the 2% breakeven counts from this entry, and the entry-day 1% stop applies. If this
    contract has no such System Point yet, no entry is taken (no guessing).

    struct_cap_distance (optional, needs entry_day_stop_pct): from the day AFTER entry, every day, if the structural stop (latest opposite
    System Point, trailed as usual) is this fraction or MORE away from the ENTRY price on the LOSS side (a stop trailed into profit is never capped), the stop stays at entry -/+ entry_day_stop_pct
    instead (fixed, never trails); once the structural stop is closer than that, it takes over. If the 1% stop is hit the position closes
    (CAPPED_1_PERCENT_STOP_EXIT) and the strategy stays FLAT until a System Point confirmed after the exit is crossed (no reverse).

    Contract hold rule (owner, 17 Nov 2026; orchestrated by app/live/chain_eval.py):
    entries_from_day: from that day on nothing NEW is opened in this contract (no entry, no reversal, no gap entry / gap reverse); a position
    already open keeps its stop, breakeven and gap rules until they close it. The chain then puts the next trade into the next contract.
    start_at (+ roll_in, roll_fill, roll_reverse): the next contract takes over at that moment. Minutes before it only give the day its open and
    first 15-minute candle; nothing is traded before it. With roll_in the position is opened at the first minute at or after start_at, at
    roll_fill (default: that minute's open), with this contract's OWN System Points as above (anchor, 1% entry-day stop). roll_reverse=True: it
    is the reversal of the previous contract's position (closed by its stop / System Point), so it is a fresh entry (it counts towards the
    day's entries) and not marked rolled_in. no_entry_day: a 1% stop closed the previous contract's position that day, so nothing more is
    entered that day (the same rule as a 1% stop inside one contract)."""
    swings = detect_confirmed_swings(daily_dates, daily_closes, 1, 1)
    by_day: dict[dt.date, list[Minute]] = {}
    for m in minutes:
        by_day.setdefault(m.ts.date(), []).append(m)
    daily_day = [d.date() for d in daily_dates]

    trades: list[Trade] = []
    levels: list[tuple[dt.datetime, float | None, float | None]] = []
    notes: list[dict] = []
    flags: list[dict] = []
    blocked: list[dict] = []
    blocked_seen: set[tuple[str, str, str]] = set()
    open_t: Trade | None = initial.trade if initial else None
    sw_ptr, cur_top, cur_bot = 0, None, None
    rolled_done = False
    cur_top_ci = cur_bot_ci = -1  # confirmation index of the latest Top / Bottom
    # After a 2%-breakeven exit the strategy stays FLAT until a System Point confirmed AFTER that
    # exit (confirmed_index > block_after) is crossed; every point existing at the exit is consumed.
    block_after: int | None = initial.block_after if initial else None
    stopped_day: dt.date | None = None      # the day of an ENTRY_DAY_STOP_EXIT; its side may be entered again on the NEXT trading day only
    stopped_side: str | None = None
    lift_day: dt.date | None = None         # that next trading day

    day_entries: dict[dt.date, int] = {}
    if flat_from is not None and minutes and (flat_from.tzinfo is None) != (minutes[0].ts.tzinfo is None):
        tz = minutes[0].ts.tzinfo                     # the add time is IST wall time; candles may carry +05:30
        flat_from = flat_from.replace(tzinfo=tz) if tz is not None else flat_from.replace(tzinfo=None)
    if flat_from is not None and (not minutes or flat_from <= min(m.ts for m in minutes)):
        flat_from = None                    # added before these minutes begin: the position running then is the strategy's own
    if start_at is not None and minutes and (start_at.tzinfo is None) != (minutes[0].ts.tzinfo is None):
        tz = minutes[0].ts.tzinfo
        start_at = start_at.replace(tzinfo=tz) if tz is not None else start_at.replace(tzinfo=None)
    flat_done = False
    fresh_top: float | None = None          # after the add: the Top / Bottom price was already beyond at that moment, so it is not a fresh crossing
    fresh_bot: float | None = None

    # A Top / Bottom the price is already beyond when a position closes to FLAT is SPENT (owner, 26 Nov 2026, SILVERMIC: "fresh bottom bana hi nhi
    # hai ... agar wah pichle bottom ke uppar niche bhi hua toh [bhi sell nahi]"): it never opens a trade again, even if price goes back across
    # it and through it once more. Only a NEW Top / Bottom (a later confirmation) may open that side; a Top / Bottom the price has not crossed
    # stays usable (BUY when the latest Top is crossed). Kept as the confirmation index of the spent point.
    spent_top_ci: int | None = None
    spent_bot_ci: int | None = None

    def spend(price: float, st: int | None, sb: int | None) -> tuple[int | None, int | None]:
        """The spent Top / Bottom after an exit to FLAT at `price` (SILVERMIC 26 Nov 2026: the breakeven exit at 151,750 was below the latest
        Bottom 153,737, and the SELL taken again at 09:01, and later at 10:51 on a re-cross of the same Bottom, should never have been)."""
        return (cur_top_ci if top is not None and price > top else st, cur_bot_ci if bot is not None and price < bot else sb)
    def old_rules(d: dt.date) -> bool:
        return sp_stop_from is None or d < sp_stop_from
    pct_stop_days: set[dt.date] = {no_entry_day} if no_entry_day and old_rules(no_entry_day) else set()   # days a 1% (entry-day) or capped stop closed a trade: no new entry for the rest of that day

    def can_enter(ts) -> bool:
        # decided with the user (12 Nov 2026): the day the 1% stop is hit, nothing more is entered (SILVERMIC 11 Nov: the 1% stop at 20:03 was
        # followed by a SELL at 20:07 on the older Bottom). From the next day the latest Top / Bottom trigger as usual.
        if entries_from_day is not None and ts.date() >= entries_from_day:
            return False                    # hold rule: past its cutoff this contract only manages the position it already holds
        return day_entries.get(ts.date(), 0) < MAX_TRADES_PER_DAY and ts.date() not in pct_stop_days

    def new_trade(direction, level, fill, anchor, ts, day_i, gap_state=None, count=True) -> Trade:
        if count:
            day_entries[ts.date()] = day_entries.get(ts.date(), 0) + 1
        t = Trade(
            direction=direction, symbol=symbol, trading_symbol=symbol, expiry="", instrument_class="INDEX", lot_size=0,
            signal_date=ts, entry_date=ts, entry_price=fill, system_point=level, initial_sl=anchor, active_stop=anchor,
            reversal_event_id="", stop_history=[(ts, anchor)], entry_index=day_i, signal_price=level, gap_state=gap_state,
        )
        t.struct_stop = anchor
        if entry_day_stop_pct:
            t.entry_day_sl = round(fill * (1 - entry_day_stop_pct) if direction == "BUY" else fill * (1 + entry_day_stop_pct), 2)
            t.active_stop = t.entry_day_sl
            t.stop_history.append((ts, t.entry_day_sl))
            t.events.append((ts, f"ENTRY-DAY STOP {entry_day_stop_pct * 100:g}%: stop {t.entry_day_sl:,.2f} for today only (structural stop {anchor:,.2f} applies from the next day)"))
        return t

    def close_trade(t: Trade, ts: dt.datetime, fill: float, signal: float | None, reason: str, ambiguous: bool = False) -> None:
        t.exit_date, t.exit_price, t.exit_reason, t.exit_signal_price = ts, fill, reason, signal
        t.ambiguous = t.ambiguous or ambiguous
        if reason == "STOP_LOSS_REVERSAL" and ts.date() == t.entry_date.date():
            t.events.append((ts, WHIPSAW_EVENT))
        trades.append(t)

    def take_over(ts: dt.datetime, day_i: int, fill: float, top_now: float | None, bot_now: float | None) -> None:
        """The previous contract's position continues here (roll_in) or is reversed into here (roll_reverse), with THIS contract's own System Points."""
        nonlocal open_t, block_after, rolled_done
        rolled_done = True
        anchor_r = bot_now if roll_in == "BUY" else top_now
        level_r = top_now if roll_in == "BUY" else bot_now
        what = "reversal" if roll_reverse else "position"
        if anchor_r is None or (roll_reverse and not can_enter(ts)):
            why = (f"it has no confirmed {'Bottom' if roll_in == 'BUY' else 'Top'} yet" if anchor_r is None else "no more entries are allowed today")
            notes.append({"kind": "ROLL_NO_ANCHOR", "side": roll_in, "pct": 0.0, "time": ts.isoformat(), "title": f"{'Reversal' if roll_reverse else 'Roll'} skipped",
                          "detail": f"The {roll_in} {what} could not be taken in this contract because {why}. The strategy stays flat."})
            return
        open_t = new_trade(roll_in, level_r if level_r is not None else fill, fill, anchor_r, ts, day_i, count=roll_reverse)
        open_t.rolled_in = not roll_reverse
        open_t.events.append((ts, (f"REVERSAL INTO THIS CONTRACT: the previous contract's position was closed by its stop / System Point, so the {roll_in} is "
                                   f"taken here at {_f(fill)} (stop {_f(anchor_r)} from this contract's own System Point)") if roll_reverse else
                              f"ROLL IN: {roll_in} continued in this contract at {_f(fill)} (stop {_f(anchor_r)} from this contract's own System Point)"))
        block_after = None

    last_day = max(by_day) if by_day else None
    for day in sorted(by_day):
        day_min = sorted(by_day[day], key=lambda m: m.ts)
        if stopped_day is not None and day > stopped_day and lift_day is None:
            lift_day = day                         # the first trading day after an entry-day stop-out
        i = sum(1 for d in daily_day if d < day)  # daily candles completed before this day
        while sw_ptr < len(swings) and swings[sw_ptr].confirmed_index <= i - 1:
            sw = swings[sw_ptr]
            if sw.kind == "TOP":
                cur_top, cur_top_ci = sw.price, sw.confirmed_index
            else:
                cur_bot, cur_bot_ci = sw.price, sw.confirmed_index
            sw_ptr += 1
        top, bot = cur_top, cur_bot
        top_ok = block_after is None or cur_top_ci > block_after   # False while the Top is a consumed point
        bot_ok = block_after is None or cur_bot_ci > block_after
        first = day_min[0]
        levels.append((first.ts, top, bot))
        # OPTIONAL filter (off unless min_separation > 0). Compares ONLY the latest Top and latest Bottom that are
        # already confirmed at this day's open (the same points every decision today uses): distance = |Top - Bottom|
        # in index points. Too close -> no NEW entry or reversal is taken (exits are never blocked). It does not
        # alter, delete or re-confirm any System Point and uses no later data.
        sep = abs(top - bot) if (top is not None and bot is not None) else None
        too_close = bool(min_separation) and sep is not None and sep < min_separation

        def block(c, kind: str, side: str, price: float | None) -> None:
            key = (day.isoformat(), kind, side)
            if kind != "REVERSAL" and key in blocked_seen:   # an ENTRY attempt repeats every minute: record once per day and side
                return
            blocked_seen.add(key)
            blocked.append({"time": c.ts.isoformat(), "date": day.isoformat(), "kind": kind, "side": side, "price": price,
                            "separation": round(sep, 2), "threshold": min_separation, "top": top, "bottom": bot})
        prev_close = daily_closes[i - 1] if i > 0 else None
        day_open = first.open

        flag = {"date": day.isoformat(), "minutes": len(day_min), "time": day_min[-1].ts.isoformat(), "issues": []}
        # The first 15-minute candle starts when the market OPENS that day. Normally the session's own start; but a day that opens LATE (MCX on an NSE
        # holiday trades only from 17:00, e.g. 10 Nov 2026) starts its first candle at its first minute. Before, such a day had no 09:00-09:15 candle,
        # the gap rule was skipped and the ordinary stop reversed a gapped position at the open.
        late = (dt.datetime.combine(day, first.ts.time()) - dt.datetime.combine(day, session.first_start)) >= LATE_OPEN
        d_first = first.ts.time().replace(second=0, microsecond=0) if late else session.first_start
        d_second = (dt.datetime.combine(day, d_first) + dt.timedelta(minutes=15)).time()
        window = [m for m in day_min if d_first <= m.ts.time() < d_second]
        first15_ok = len(window) == 15 and first.ts.time() == d_first
        fc = FirstCandle(high=max(m.high for m in window), low=min(m.low for m in window), open=window[0].open) if first15_ok else None
        fc_source = "derived from the genuine 1-minute candles"
        stored = (first15 or {}).get(day)
        if stored is not None:  # prefer the genuine stored 15-minute candle for the existing gap protocol
            fc, first15_ok, fc_source = stored, True, "stored 15-minute candle"
        if len(day_min) < session.minutes:
            flag["issues"].append(f"{session.minutes - len(day_min)} of {session.minutes} one-minute candles missing")

        if open_t is not None and open_t.new_sp_date is None and open_t.breakeven_date is None:
            kind_sp = "TOP" if open_t.direction == "BUY" else "BOTTOM"
            for sw in swings:
                if sw.kind != kind_sp or sw.confirmed_index <= open_t.entry_index or sw.confirmed_index > i - 1:
                    continue
                if (sw.price > open_t.system_point) if open_t.direction == "BUY" else (sw.price < open_t.system_point):
                    open_t.new_sp_date, open_t.new_sp_price = sw.confirmed_date, sw.price
                    open_t.events.append((sw.confirmed_date, NEW_SP_EVENT))
                    break
        cap_rule = open_t is not None and bool(struct_cap_distance) and open_t.entry_day_sl is not None and open_t.entry_date.date() < day and old_rules(day)
        if cap_rule:
            # capped-stop rule: track the structural stop on its own, then pick the stop for today (structural, or entry +/- 1% if it is too far)
            t = open_t
            buy_t = t.direction == "BUY"
            handover, t.handed_over = not t.handed_over, True                # the first day after the entry day: the 1% entry-day stop is handed over (may widen, by rule)
            struct = t.struct_stop if t.struct_stop is not None else t.initial_sl
            if buy_t and bot is not None and bot > struct:
                struct = bot
            elif not buy_t and top is not None and top < struct:
                struct = top
            t.struct_stop = struct
            # "far" means far on the LOSS side only (BUY: below entry, SELL: above). A structural stop that has trailed past the entry into
            # profit is never far: it was wrongly sent back to the 1% stop (BANKNIFTY, 10 Nov 2026: stop 58,926 above a 54,378 BUY -> 53,834)
            risk = (t.entry_price - struct) if buy_t else (struct - t.entry_price)
            far = risk / t.entry_price >= struct_cap_distance
            eff = t.entry_day_sl if far else struct
            if t.breakeven_date is not None:                                 # the 2% breakeven stop is never loosened
                eff = max(eff, t.entry_price) if buy_t else min(eff, t.entry_price)
            if not handover:                                                 # a trailing stop never moves back: from then on it only follows the trade
                eff = max(eff, t.active_stop) if buy_t else min(eff, t.active_stop)
            if far != t.capped and t.breakeven_date is None:
                t.events.append((first.ts, (f"STOP CAPPED AT {entry_day_stop_pct * 100:g}%: the structural stop {struct:,.2f} is {abs(t.entry_price - struct) / t.entry_price * 100:.2f}% from entry "
                                            f"(>= {struct_cap_distance * 100:g}%), so the stop stays at {t.entry_day_sl:,.2f}") if far else
                                 f"STOP BACK TO STRUCTURAL: the structural stop {struct:,.2f} is now within {struct_cap_distance * 100:g}% of entry"
                                 + ("" if eff == struct else f" (the stop never moves back, so it stays at {eff:,.2f})")))
            t.capped = far and t.breakeven_date is None
            if eff != t.active_stop:
                t.active_stop = eff
                t.stop_history.append((first.ts, eff))
        # an entry-day stop lives for ONE day: from the next day the structural stop (then the usual trailing) applies again
        if open_t is not None and not cap_rule and open_t.entry_day_sl is not None and open_t.entry_date.date() < day and open_t.active_stop == open_t.entry_day_sl:
            back = open_t.struct_stop if open_t.struct_stop is not None else open_t.initial_sl   # a position capped before SP_STOP_FROM: its trailed structural stop
            if open_t.capped:
                open_t.events.append((first.ts, f"STOP BACK TO THE SYSTEM POINT {back:,.2f}: no capped 1% stop from {sp_stop_from:%d %b %Y}"))
            open_t.capped = False
            open_t.active_stop = back
            open_t.stop_history.append((first.ts, back))
        # trail the stop with swings confirmed through the previous day
        if open_t is not None and not cap_rule:
            if open_t.direction == "BUY" and bot is not None and bot > open_t.active_stop:
                open_t.active_stop = bot
                open_t.stop_history.append((first.ts, bot))
            elif open_t.direction == "SELL" and top is not None and top < open_t.active_stop:
                open_t.active_stop = top
                open_t.stop_history.append((first.ts, top))

        if roll_in and open_t is None and not rolled_done and (start_at is None or first.ts >= start_at):
            take_over(first.ts, i, roll_fill if roll_fill is not None else first.open, top, bot)
        # ---- does the gap protocol apply today? ------------------------------
        mode, mode_side, mode_level, mode_anchor = None, None, None, None
        gap_pct = ((day_open - prev_close) / prev_close * 100.0) if prev_close else 0.0
        # LIVE: today's first 15-minute candle is still FORMING (the last minute we have is before its end). A gap decision then waits for it:
        # nothing fires before it completes. (Seen in tests of 10 Nov 2026: before 09:30 the ordinary stop 'reversed' a gapped position at the open,
        # and at 09:30 the gap rule took that reversal back; a real account would have traded both.) A PAST day with missing minutes is different:
        # its window never completes, so the ordinary rules are used there, as before.
        forming = day == last_day and day_min[-1].ts.time() < d_second
        if prev_close is not None:
            # the 15-minute gap rule only protects a stop that sits at a System Point (a Top / Bottom, owner, 26 Nov 2026: "15 minute wale rules bus
            # jab system point par hamara stop loss ho"). A breakeven stop or a 1% (entry-day / capped) stop gapped through exits at once at the
            # open by the ordinary rules below, and the strategy stays FLAT until the latest Top / Bottom is crossed.
            sp_stop = open_t is not None and not stop_is_breakeven(open_t) and not stop_is_percent(open_t)
            if open_t is not None and sp_stop and is_gap_through_stop(open_t.direction, day_open, open_t.active_stop):
                if first15_ok:
                    mode, mode_side = "exit", open_t.direction
                    mode_level = open_t.active_stop
                elif forming:
                    mode, mode_side, mode_level = "pending", open_t.direction, open_t.active_stop
                else:
                    flag["issues"].append("gap through the stop but the 09:15-09:30 candle is incomplete: gap protocol NOT applied, ordinary rules used")
            elif open_t is None and top is not None and bot is not None:
                for side, lvl, anchor, ok in (("BUY", top, bot, top_ok and spent_top_ci != cur_top_ci), ("SELL", bot, top, bot_ok and spent_bot_ci != cur_bot_ci)):
                    if ok and too_close and is_gap_past_system_point(side, prev_close, day_open, lvl):
                        block(first, "GAP_ENTRY", side, lvl)
                        break
                    if ok and is_gap_past_system_point(side, prev_close, day_open, lvl):
                        if first15_ok:
                            mode, mode_side, mode_level, mode_anchor = "entry", side, lvl, anchor
                        elif forming:
                            mode, mode_side, mode_level = "pending", side, lvl
                        else:
                            flag["issues"].append("gap past a system point but the 09:15-09:30 candle is incomplete: gap protocol NOT applied, ordinary rules used")
                        break
        if flag["issues"]:
            flags.append(flag)
        way = "up" if gap_pct > 0 else "down"
        lv15 = f"first 15-min candle (09:15-09:30; high {_f(fc.high)}, low {_f(fc.low)}; {fc_source})" if fc else ""
        gap_resolved = False

        def breakeven(c: Minute) -> None:
            t = open_t
            if t is None or t.breakeven_date is not None:
                return
            buy = t.direction == "BUY"
            be = BREAKEVEN_TRIGGER_PCT if breakeven_pct is None else breakeven_pct
            thr = t.entry_price * (1 + be if buy else 1 - be)
            if (c.high < thr) if buy else (c.low > thr):
                return
            kind = "TOP" if buy else "BOTTOM"
            for sw in swings:
                if sw.kind != kind or sw.confirmed_index <= t.entry_index or sw.confirmed_index > i - 1:
                    continue
                if (sw.price > t.system_point) if buy else (sw.price < t.system_point):
                    return  # a new system point appeared first: existing trailing rules govern
            be = max(t.active_stop, t.entry_price) if buy else min(t.active_stop, t.entry_price)
            t.breakeven_date = c.ts
            t.events.append((c.ts, BREAKEVEN_EVENT))
            if be != t.active_stop:
                t.active_stop = be
                t.stop_history.append((c.ts, be))

        for c in day_min:
            if start_at is not None and c.ts < start_at:
                continue                       # before this contract takes over: the minute only gives the day its open / first 15-minute candle
            if flat_from is not None and not flat_done and c.ts >= flat_from:
                # decided with the user (13 Nov 2026): an instrument added today starts FLAT; the position its history holds at that moment is
                # not taken over, and the first entry is a fresh crossing of the latest Top (BUY) / Bottom (SELL) after the add
                flat_done = True
                if open_t is not None:
                    close_trade(open_t, c.ts, c.open, None, NOT_TAKEN_OVER)
                    open_t = None
                block_after = None
                fresh_top = top if top is not None and c.open > top else None
                fresh_bot = bot if bot is not None and c.open < bot else None
            clock = c.ts.time()
            used_high = used_low = False  # a candle's high/low can each be "used" once on its assumed path
            if roll_in and open_t is None and not rolled_done:
                # hold rule: the take-over happens inside the day (the previous contract's position closed at this minute)
                take_over(c.ts, i, roll_fill if roll_fill is not None else c.open, top, bot)
                if open_t is not None:
                    mode = None                # the day's gap decision was made for a flat strategy; this position is managed by its own stop from now
            # ------- gap decision pending: nothing fires before 09:30 ---------
            if mode is not None and clock < d_second:
                continue
            # ------- GAP EXIT mode: ordinary stop suspended, 15-min level rules
            if mode == "exit" and open_t is not None:
                buy = open_t.direction == "BUY"
                broke = (c.low < fc.low) if buy else (c.high > fc.high)
                if broke:
                    level = fc.low if buy else fc.high
                    fill = min(level, c.open) if buy else max(level, c.open)
                    notes.append({
                        "kind": "GAP_EXITED", "side": open_t.direction, "pct": round(gap_pct, 2), "time": c.ts.isoformat(),
                        "title": f"Gap {way} {abs(gap_pct):.2f}% - {open_t.direction} exited by 15-min rule",
                        "detail": (f"Market opened at {_f(day_open)} ({abs(gap_pct):.2f}% gap {way}), {'below' if buy else 'above'} the {open_t.direction} position's "
                                   f"structural stop {_f(mode_level)}. The ordinary stop was suspended for the day and the {lv15} was used instead. "
                                   f"At {clock.strftime('%H:%M')} price broke {'below the 15-min low' if buy else 'above the 15-min high'}, so the {open_t.direction} was "
                                   f"exited at {_f(fill)}. No reverse trade is taken automatically; a fresh entry needs a genuine system-point crossing."),
                    })
                    open_t.gap_state = "GAP_EXITED"
                    open_t.gap_first_high, open_t.gap_first_low = fc.high, fc.low
                    latest_sp = bot if buy else top
                    at_latest = latest_sp is not None and abs(mode_level - latest_sp) <= 1e-6
                    close_trade(open_t, c.ts, fill, level, "GAP_EXIT_15M" if at_latest else GAP_EXIT_NO_REVERSAL)
                    open_t, mode, gap_resolved = None, None, True
                    if not at_latest:
                        # the stop was an older System Point, not the latest one: exit, stay FLAT, no reverse (owner, 26 Nov 2026)
                        block_after = None
                        spent_top_ci, spent_bot_ci = spend(fill, spent_top_ci, spent_bot_ci)
                        continue
                    # decided with the user (10 Nov 2026): the gap exit REVERSES at once, at the exit price, like a stop-and-reverse
                    rev = "SELL" if buy else "BUY"
                    anchor = top if rev == "SELL" else bot
                    if anchor is not None and can_enter(c.ts):
                        open_t = new_trade(rev, level, fill, anchor, c.ts, i)
                        open_t.events.append((c.ts, f"GAP REVERSE: {rev} at {_f(fill)} right after the 15-minute rule exit"))
                    continue  # the exit candle never also enters (conservative)
                breakeven(c)
                continue
            # ------- GAP ENTRY mode: wait for the 15-min level on the bypassed side
            if mode == "entry" and open_t is None:
                buy = mode_side == "BUY"
                hit = (c.high > fc.high) if buy else (c.low < fc.low)
                if hit:
                    level = fc.high if buy else fc.low
                    fill = max(level, c.open) if buy else min(level, c.open)
                    block_after = None
                    if not can_enter(c.ts):
                        continue
                    t = new_trade(mode_side, mode_level, fill, mode_anchor, c.ts, i, "GAP_ENTRY")
                    t.signal_price = level
                    t.gap_first_high, t.gap_first_low = fc.high, fc.low
                    open_t, mode, gap_resolved = t, None, True
                    used_high, used_low = buy, not buy
                    notes.append({
                        "kind": "GAP_ENTRY", "side": mode_side, "pct": round(gap_pct, 2), "time": c.ts.isoformat(),
                        "title": f"Gap {way} {abs(gap_pct):.2f}% - {mode_side} entry",
                        "detail": (f"Market opened at {_f(day_open)} ({abs(gap_pct):.2f}% gap {way}) and jumped past the {mode_side} system point {_f(mode_level)}. "
                                   f"The system waited for the {lv15}. At {clock.strftime('%H:%M')} price crossed {'above the 15-min high' if buy else 'below the 15-min low'}, "
                                   f"so {mode_side} was taken at {_f(fill)}. Structural stop kept at {_f(mode_anchor)}."),
                    })
                    # fall through: the entry candle may also touch the stop (ambiguous chain handled below)
                else:
                    # only the opposite side may still trigger normally; the bypassed side waits for the 15-min level
                    pass
            # ------- ordinary intraday processing -------------------------------
            stopouts = 0
            for _ in range(8):  # safety bound; real exit is via break
                if open_t is not None:
                    buy = open_t.direction == "BUY"
                    stop = open_t.active_stop
                    # adverse move first: BUY is exposed to the low, SELL to the high - unless that extreme already
                    # triggered something earlier on this candle's assumed path (it cannot be visited twice).
                    adverse = (c.low < stop and not used_low) if buy else (c.high > stop and not used_high)
                    if adverse:
                        gapped = stopouts == 0 and not (used_high or used_low) and ((c.open < stop) if buy else (c.open > stop))
                        fill = c.open if gapped else stop
                        if open_t.breakeven_date is not None and stop == open_t.entry_price:
                            # The 2%-profit BREAKEVEN stop was hit (not a structurally better stop): close, stay FLAT,
                            # never reverse, wait for a System Point confirmed after this exit.
                            close_trade(open_t, c.ts, fill, stop, BREAKEVEN_EXIT)
                            open_t = None
                            block_after = None      # the existing Top / Bottom stay usable (decided 10 Nov 2026)
                            spent_top_ci, spent_bot_ci = spend(fill, spent_top_ci, spent_bot_ci)   # ...except a spent one (26 Nov 2026)
                            if buy:
                                used_low = True
                            else:
                                used_high = True
                            break
                        if open_t.entry_day_sl is not None and stop == open_t.entry_day_sl and open_t.breakeven_date is None and (open_t.entry_date.date() == day or open_t.capped):
                            # the percentage stop (entry day, or capped while the structural stop is too far): close, stay FLAT, never reverse,
                            # wait for a System Point confirmed after this exit
                            close_trade(open_t, c.ts, fill, stop, ENTRY_DAY_STOP_EXIT if open_t.entry_date.date() == day else CAPPED_STOP_EXIT,
                                        ambiguous=open_t.entry_date == c.ts or stopouts > 0)
                            if open_t.entry_date.date() == day:
                                stopped_day, stopped_side, lift_day = day, open_t.direction, None
                            if old_rules(day):
                                pct_stop_days.add(day)
                            open_t = None
                            block_after = None      # the existing Top / Bottom stay usable (decided 10 Nov 2026)
                            spent_top_ci, spent_bot_ci = spend(fill, spent_top_ci, spent_bot_ci)   # ...except a spent one (26 Nov 2026)
                            if buy:
                                used_low = True
                            else:
                                used_high = True
                            break
                        same_candle = open_t.entry_date == c.ts or stopouts > 0
                        rev_level = bot if buy else top
                        if rev_level is None or abs(stop - rev_level) > 1e-6:
                            # The stop is an older / nearer level, not the LATEST opposite System Point: the stop-out stands, but no reversal.
                            # CANBK 26 Nov 2026: the SELL's stop 134.41 (the 17 Nov Top) was hit and a BUY was taken at 134.41 while the latest
                            # Top was 138.44 (owner: "top toh 138 hai, entry hi nhi honi chahiye thi"). Flat now; a BUY needs 138.44 crossed.
                            close_trade(open_t, c.ts, fill, stop, STOP_EXIT_NO_REVERSAL, ambiguous=same_candle)
                            open_t = None
                            block_after = None      # the existing Top / Bottom stay usable
                            spent_top_ci, spent_bot_ci = spend(fill, spent_top_ci, spent_bot_ci)   # ...except a spent one
                            if buy:
                                used_low = True
                            else:
                                used_high = True
                            break
                        close_trade(open_t, c.ts, fill, stop, "STOP_LOSS_REVERSAL", ambiguous=same_candle)
                        stopouts += 1
                        if buy:
                            used_low = True
                        else:
                            used_high = True
                        rev = "SELL" if buy else "BUY"
                        anchor = top if rev == "SELL" else bot   # latest Top / Bottom, as in the daily engine
                        if anchor is None or not can_enter(c.ts):
                            open_t = None
                            break
                        if too_close:   # filter ON and the points are too close: the stop-out stands, the REVERSAL is not taken
                            block(c, "REVERSAL", rev, stop)
                            open_t = None
                            break
                        t = new_trade(rev, stop, fill, anchor, c.ts, i)
                        t.ambiguous = t.entry_ambiguous = same_candle
                        open_t = t
                        continue
                    if (buy and not used_high) or (not buy and not used_low):
                        breakeven(c)  # only the unused favourable extreme can still count
                    break
                # flat: genuine system-point crossings only (the side of yesterday's entry-day stop-out may be taken again today, same point included)
                lifted = next_day_reentry_from is not None and day >= next_day_reentry_from and lift_day == day
                again_buy, again_sell = lifted and stopped_side == "BUY", lifted and stopped_side == "SELL"
                if mode == "entry" and not gap_resolved:
                    cand_buy = top is not None and bot is not None and (block_after is None or cur_top_ci > block_after or again_buy) and mode_side != "BUY" and c.high > top and not used_high and fresh_top != top and spent_top_ci != cur_top_ci
                    cand_sell = top is not None and bot is not None and (block_after is None or cur_bot_ci > block_after or again_sell) and mode_side != "SELL" and c.low < bot and not used_low and fresh_bot != bot and spent_bot_ci != cur_bot_ci
                else:
                    cand_buy = top is not None and bot is not None and (block_after is None or cur_top_ci > block_after or again_buy) and c.high > top and not used_high and fresh_top != top and spent_top_ci != cur_top_ci
                    cand_sell = top is not None and bot is not None and (block_after is None or cur_bot_ci > block_after or again_sell) and c.low < bot and not used_low and fresh_bot != bot and spent_bot_ci != cur_bot_ci
                if not (cand_buy or cand_sell) or not can_enter(c.ts):
                    break
                if too_close:   # a genuine crossing happened, but the opposing points are too close: no new entry
                    block(c, "ENTRY", "BUY" if cand_buy and not cand_sell else "SELL" if cand_sell and not cand_buy else "BUY/SELL", top if cand_buy else bot)
                    break
                both = cand_buy and cand_sell
                take_buy = cand_buy and (not both or abs(c.open - top) <= abs(c.open - bot))
                side = "BUY" if take_buy else "SELL"
                level, anchor = (top, bot) if take_buy else (bot, top)
                fill = max(level, c.open) if take_buy else min(level, c.open)
                t = new_trade(side, level, fill, anchor, c.ts, i)
                block_after = None  # a genuine new-System-Point entry ends the waiting state
                t.ambiguous = t.entry_ambiguous = both
                if take_buy:
                    used_high = True
                else:
                    used_low = True
                open_t = t
            if fresh_top is not None and (top != fresh_top or c.close < fresh_top):
                fresh_top = None
            if fresh_bot is not None and (bot != fresh_bot or c.close > fresh_bot):
                fresh_bot = None
            # Information only (no decision changes): a fake-out leaves price back through the level we entered at.
            if open_t is not None and not open_t.carried_in and open_t.round_trip_date is None and open_t.entry_date < c.ts:
                back = (c.close < open_t.entry_price) if open_t.direction == "BUY" else (c.close > open_t.entry_price)
                if back:
                    open_t.round_trip_date = c.ts
                    open_t.events.append((c.ts, f"ROUND TRIP: 1-min close {c.close:,.2f} back through the {open_t.direction} entry level {open_t.entry_price:,.2f} "
                                                f"(position still held; stop {open_t.active_stop:,.2f})"))
            # end of ordinary processing

        # ---- end of day bookkeeping for gap modes still unresolved -------------
        if mode == "pending":
            if open_t is not None:
                open_t.gap_state = "GAP_PENDING"        # the stop is suspended until the first 15-minute candle completes (a real account waits too)
            notes.append({"kind": "GAP_PENDING", "side": mode_side, "pct": round(gap_pct, 2), "time": day_min[-1].ts.isoformat(),
                          "title": f"Gap {way} {abs(gap_pct):.2f}% - waiting for the first 15-minute candle",
                          "detail": (f"Market opened at {_f(day_open)} ({abs(gap_pct):.2f}% gap {way}) beyond the {mode_side} "
                                     f"{'stop' if open_t is not None else 'system point'} {_f(mode_level)}. Nothing is decided before the "
                                     f"{d_first.strftime('%H:%M')}-{d_second.strftime('%H:%M')} candle completes.")})
        elif mode == "exit" and open_t is not None:
            buy = open_t.direction == "BUY"
            protective = fc.low if buy else fc.high
            open_t.gap_state = "GAP_HELD"
            open_t.gap_first_high, open_t.gap_first_low = fc.high, fc.low
            open_t.protective_sl, open_t.protective_sl_date = protective, day
            notes.append({
                "kind": "GAP_HELD", "side": open_t.direction, "pct": round(gap_pct, 2), "time": day_min[-1].ts.isoformat(),
                "title": f"Gap {way} {abs(gap_pct):.2f}% - {open_t.direction} held",
                "detail": (f"Market opened at {_f(day_open)} ({abs(gap_pct):.2f}% gap {way}), {'below' if buy else 'above'} the {open_t.direction} position's structural stop "
                           f"{_f(mode_level)}. The ordinary stop was suspended for the day and the {lv15} was used instead. Price never broke the "
                           f"{'15-min low' if buy else '15-min high'}, so the {open_t.direction} is held and today's protective stop was {_f(protective)} "
                           f"(valid for this day only; the structural stop applies again tomorrow)."),
            })
        elif mode == "entry" and open_t is None and not gap_resolved:
            notes.append({
                "kind": "GAP_NO_ENTRY", "side": mode_side, "pct": round(gap_pct, 2), "time": day_min[-1].ts.isoformat(),
                "title": f"Gap {way} {abs(gap_pct):.2f}% - no {mode_side} entry",
                "detail": (f"Market opened at {_f(day_open)} ({abs(gap_pct):.2f}% gap {way}) past the {mode_side} system point {_f(mode_level)}. "
                           f"The system waited for the {lv15} but price never crossed {'above the 15-min high' if mode_side == 'BUY' else 'below the 15-min low'}, so no entry was taken today."),
            })

    if open_t is not None:
        last = minutes[-1]
        open_t.exit_date, open_t.exit_price, open_t.exit_reason = last.ts, last.close, "END_OF_BACKTEST"
        trades.append(open_t)
    return IntradayResult(trades, levels, notes, flags, blocked)
