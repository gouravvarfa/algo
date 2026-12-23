import type { ISeriesApi, UTCTimestamp } from 'lightweight-charts'

/** Smooth live candles (owner, 23 Dec 2026: "chart bhot smooth hone chahiye"). A chart's candles come two ways: a poll brings the server's
 * candles every few seconds, and the browser stream (lib/stream.ts) pushes the ticks every ~150 ms. LiveCandles puts both on the chart with
 * the least work, so it moves without a jump or a redraw:
 * - a poll that changed only the newest candle or added new ones goes in with update(): just those candles move, the zoom / scroll stay;
 *   only another day, another contract or a corrected older candle sets the whole series again (once);
 * - a tick moves the newest candle at once: its close is the price, its high / low only widen (a wick never shrinks back between two
 *   polls); a tick in the next candle's time starts that candle before the poll brings it (where the chart allows: `start`);
 * - while ticks arrive the poll never takes the newest candle back to an older price: it keeps the latest price and the widest high / low.
 * Times are IST wall clock written as UTC seconds, as every chart here. Display only: nothing here reaches a trading decision. */

export interface Bar { time: number; open: number; high: number; low: number; close: number }
/** Seconds after midnight (IST): the first candle's start and the close (the last candle starts before it). */
export type Session = readonly [number, number]
export const NSE_SESSION: Session = [9 * 3600 + 15 * 60, 15 * 3600 + 30 * 60]
export const MCX_SESSION: Session = [9 * 3600, 23 * 3600 + 55 * 60]
export const sessionOf = (exch?: string | null): Session => (exch?.toUpperCase() === 'MCX' ? MCX_SESSION : NSE_SESSION)

/** Where a tick may start a new candle: 'always' (a chart of several days: today's first candle after yesterday's), 'sameDay' (a chart of
 * one day: only after a candle of the same day, or the first one of an empty chart), 'never' (a daily chart: today's candle comes with the poll). */
export type Start = 'always' | 'sameDay' | 'never'

/** The chart side: a candlestick series, a close line, or both (lib callers wrap their series). */
export interface Target { setData(bars: Bar[]): void; update(bar: Bar): void }

const IST = 19_800
export const FRESH_MS = 5_000            // a tick older than this is not newer than the poll: the poll's candle is shown as it is

const asCandle = (b: Bar) => ({ time: b.time as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close })
const asPoint = (b: Bar) => ({ time: b.time as UTCTimestamp, value: b.close })
export const candleTarget = (s: ISeriesApi<'Candlestick'>): Target => ({ setData: (b) => s.setData(b.map(asCandle)), update: (b) => s.update(asCandle(b)) })
export const closeTarget = (s: ISeriesApi<'Line'>): Target => ({ setData: (b) => s.setData(b.map(asPoint)), update: (b) => s.update(asPoint(b)) })
export const bothTargets = (...ts: Target[]): Target => ({ setData: (b) => ts.forEach((t) => t.setData(b)), update: (b) => ts.forEach((t) => t.update(b)) })

const same = (a: Bar, b: Bar) => a.time === b.time && a.open === b.open && a.high === b.high && a.low === b.low && a.close === b.close
const dayOf = (t: number) => Math.floor(t / 86400)

/** The start of the candle a tick falls in (chart time), from its exchange time in ms; null on a weekend or outside the session (Angel One
 * re-sends the last price with an off-hours time on every re-subscribe: such a price never makes a candle). `stepSec` 86400: the day's candle. */
export function bucketOf(tsMs: number, stepSec: number, [open, close]: Session = NSE_SESSION): number | null {
  if (!Number.isFinite(tsMs) || tsMs <= 0) return null
  const t = Math.floor(tsMs / 1000) + IST
  const sod = t % 86400
  const wd = (dayOf(t) + 4) % 7                   // 1 Jan 1970 was a Thursday; 0 = Sunday
  if (wd === 0 || wd === 6 || sod < open || sod >= close) return null
  return stepSec >= 86400 ? t - sod : t - ((sod - open) % stepSec)
}

/** A straight line from (from, a) to (to, b) as a point on every candle (`step` seconds): the time axis then has a slot for each candle up
 * to the end (those still to come too), so the line keeps its true slope while new candles fill in (two points alone squeezed the part
 * ahead of the last candle into one slot). */
export function linePoints(from: number, to: number, a: number, b: number, step: number): { time: UTCTimestamp; value: number }[] {
  const span = to - from
  if (span <= 0 || !(step > 0) || span / step > 2000) return [{ time: from as UTCTimestamp, value: a }, { time: to as UTCTimestamp, value: b }]
  const out: { time: UTCTimestamp; value: number }[] = []
  for (let t = from; t < to; t += step) out.push({ time: t as UTCTimestamp, value: a + ((b - a) * (t - from)) / span })
  out.push({ time: to as UTCTimestamp, value: b })
  return out
}

export class LiveCandles {
  private shown: Bar[] = []                       // what the chart holds now
  private tk: { t: number; o: number; h: number; l: number; c: number; at: number } | null = null   // the newest candle's ticks
  sets = 0
  updates = 0

  constructor(private target: Target, private step: number, private session: Session = NSE_SESSION, private start: Start = 'always',
              private now: () => number = Date.now) {}

  /** Another instrument / contract on the same chart: its ticks start afresh (the next poll's candles replace the old ones). */
  resetTicks() { this.tk = null }

  /** The server's candles (a poll). Returns true when the whole series had to be set again. */
  set(next: readonly Bar[]): boolean {
    const want = next.slice()
    const k = this.tk
    if (k && this.now() - k.at < FRESH_MS) {
      const L = want[want.length - 1]
      if (L && L.time === k.t) want[want.length - 1] = { ...L, high: Math.max(L.high, k.h), low: Math.min(L.low, k.l), close: k.c }
      else if ((!L || L.time < k.t) && this.mayStart(L, k.t)) want.push({ time: k.t, open: k.o, high: k.h, low: k.l, close: k.c })
    }
    return this.apply(want)
  }

  /** A pushed tick: its price and exchange time (ms). */
  tick(ltp: number, tsMs: number): void {
    if (!(ltp > 0) || !Number.isFinite(ltp)) return
    let b = bucketOf(tsMs, this.step, this.session)
    if (b == null) return
    const L = this.shown[this.shown.length - 1]
    if (this.step >= 86400 && L && dayOf(L.time) === dayOf(b)) b = L.time      // a daily chart: today's candle, whatever time it carries
    if (L && b < L.time) return                                   // a tick of an older candle: the server's candles have it
    let k = this.tk
    if (!k || k.t !== b) {
      if (k && b < k.t) return
      k = this.tk = { t: b, o: ltp, h: ltp, l: ltp, c: ltp, at: 0 }
    }
    k.h = Math.max(k.h, ltp); k.l = Math.min(k.l, ltp); k.c = ltp; k.at = this.now()
    if (L && L.time === b) {
      const bar = { ...L, high: Math.max(L.high, ltp), low: Math.min(L.low, ltp), close: ltp }
      if (same(bar, L)) return
      this.shown[this.shown.length - 1] = bar
      this.put(bar)
    } else if (this.mayStart(L, b)) {
      const bar = { time: b, open: k.o, high: k.h, low: k.l, close: ltp }
      this.shown.push(bar)
      this.put(bar)
    }
  }

  private mayStart(L: Bar | undefined, t: number): boolean {
    if (this.start === 'never') return false
    return this.start === 'always' || !L || dayOf(L.time) === dayOf(t)
  }

  private put(bar: Bar) {
    try { this.target.update(bar); this.updates++ } catch { this.target.setData(this.shown); this.sets++ }
  }

  private apply(want: Bar[]): boolean {
    const prev = this.shown
    const n = Math.min(prev.length, want.length)
    let i = 0
    while (i < n && same(prev[i], want[i])) i++
    if (i === prev.length && i === want.length) return false
    this.shown = want
    const tail = prev.length > 0 && want.length >= prev.length && (i === prev.length || (i === prev.length - 1 && want[i].time === prev[i].time))
    if (tail) {
      try {
        for (let j = i; j < want.length; j++) this.target.update(want[j])
        this.updates++
        return false
      } catch { /* the chart refused (an older time): set it whole below */ }
    }
    this.target.setData(want)
    this.sets++
    return true
  }
}
