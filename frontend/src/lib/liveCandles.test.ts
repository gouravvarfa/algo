import { describe, expect, it } from 'vitest'
import { type Bar, FRESH_MS, LiveCandles, MCX_SESSION, NSE_SESSION, type Start, type Target, bucketOf, linePoints } from './liveCandles'

/** A chart series that behaves like lightweight-charts: setData replaces, update moves the newest candle or adds a later one, an older
 * time is refused (the library throws "Cannot update oldest data"). */
class FakeSeries implements Target {
  data: Bar[] = []
  sets = 0
  updates = 0
  setData(b: Bar[]) { this.data = b.map((x) => ({ ...x })); this.sets++ }
  update(b: Bar) {
    const L = this.data[this.data.length - 1]
    if (L && b.time < L.time) throw new Error('Cannot update oldest data')
    if (L && b.time === L.time) this.data[this.data.length - 1] = { ...b }
    else this.data.push({ ...b })
    this.updates++
  }
}

const IST = 19_800
/** Chart seconds (IST wall clock as UTC) of a day and time. */
const at = (day: string, hhmm: string, sec = 0) => Date.UTC(+day.slice(0, 4), +day.slice(5, 7) - 1, +day.slice(8, 10), +hhmm.slice(0, 2), +hhmm.slice(3, 5), sec) / 1000
/** The exchange time in ms of a chart time (what a pushed tick carries). */
const ms = (chartSec: number) => (chartSec - IST) * 1000
const D = '2026-12-23'      // a Wednesday

function make(step = 180, start: Start = 'sameDay', session = NSE_SESSION) {
  const s = new FakeSeries()
  let now = 1_000_000
  const lc = new LiveCandles(s, step, session, start, () => now)
  return { s, lc, clock: (v: number) => { now = v }, now: () => now }
}

describe('bucketOf', () => {
  it('puts a tick in its 3-minute, 15-minute and daily candle, counted from the open', () => {
    expect(bucketOf(ms(at(D, '09:15', 1)), 180)).toBe(at(D, '09:15'))
    expect(bucketOf(ms(at(D, '09:17', 59)), 180)).toBe(at(D, '09:15'))
    expect(bucketOf(ms(at(D, '09:18')), 180)).toBe(at(D, '09:18'))
    expect(bucketOf(ms(at(D, '10:29', 59)), 900)).toBe(at(D, '10:15'))
    expect(bucketOf(ms(at(D, '15:29', 59)), 900)).toBe(at(D, '15:15'))
    expect(bucketOf(ms(at(D, '12:00')), 86400)).toBe(at(D, '00:00'))
    expect(bucketOf(ms(at(D, '09:00', 30)), 900, MCX_SESSION)).toBe(at(D, '09:00'))
    expect(bucketOf(ms(at(D, '21:07')), 900, MCX_SESSION)).toBe(at(D, '21:00'))
  })
  it('never makes a candle outside the session or on a weekend (Angel One re-sends old prices with off-hours times)', () => {
    expect(bucketOf(ms(at(D, '09:14', 59)), 180)).toBeNull()
    expect(bucketOf(ms(at(D, '15:30')), 180)).toBeNull()
    expect(bucketOf(ms(at(D, '04:05')), 900)).toBeNull()
    expect(bucketOf(ms(at('2026-12-26', '10:00')), 180)).toBeNull()     // Saturday
    expect(bucketOf(ms(at('2026-12-27', '10:00')), 180)).toBeNull()     // Sunday
    expect(bucketOf(ms(at(D, '08:59')), 900, MCX_SESSION)).toBeNull()
    expect(bucketOf(0, 180)).toBeNull()
    expect(bucketOf(Number.NaN, 180)).toBeNull()
  })
})

const bar = (t: number, o: number, h: number, l: number, c: number): Bar => ({ time: t, open: o, high: h, low: l, close: c })

describe('LiveCandles', () => {
  it('sets the first candles once, then a poll that changed only the newest candle or added one moves just those', () => {
    const { s, lc } = make()
    const a = [bar(at(D, '09:15'), 100, 102, 99, 101), bar(at(D, '09:18'), 101, 103, 100, 102)]
    expect(lc.set(a)).toBe(true)
    expect(s.sets).toBe(1)
    lc.set([a[0], bar(at(D, '09:18'), 101, 104, 100, 103.5)])
    lc.set([a[0], bar(at(D, '09:18'), 101, 104, 100, 103), bar(at(D, '09:21'), 103, 103, 103, 103)])
    expect(s.sets).toBe(1)
    expect(s.data).toEqual([a[0], bar(at(D, '09:18'), 101, 104, 100, 103), bar(at(D, '09:21'), 103, 103, 103, 103)])
    lc.set(s.data.map((x) => ({ ...x })))           // nothing changed: nothing is touched
    expect(s.updates).toBe(3)
  })

  it('sets the series whole only for a change before the newest candle, another day or fewer candles', () => {
    const { s, lc } = make()
    const a = [bar(at(D, '09:15'), 100, 102, 99, 101), bar(at(D, '09:18'), 101, 103, 100, 102)]
    lc.set(a)
    lc.set([bar(at(D, '09:15'), 100, 102.5, 99, 101), a[1]])
    expect(s.sets).toBe(2)
    lc.set([bar(at('2026-12-24', '09:15'), 90, 91, 89, 90)])
    expect(s.sets).toBe(3)
    expect(s.data).toEqual([bar(at('2026-12-24', '09:15'), 90, 91, 89, 90)])
  })

  it('a tick moves the newest candle at once; its wick only widens, never shrinks back before the next poll', () => {
    const { s, lc } = make()
    lc.set([bar(at(D, '09:15'), 100, 102, 99, 101)])
    lc.tick(105, ms(at(D, '09:16')))
    expect(s.data[0]).toEqual(bar(at(D, '09:15'), 100, 105, 99, 105))
    lc.tick(103, ms(at(D, '09:16', 5)))
    expect(s.data[0]).toEqual(bar(at(D, '09:15'), 100, 105, 99, 103))
    lc.tick(98, ms(at(D, '09:16', 9)))
    lc.tick(100, ms(at(D, '09:16', 12)))
    expect(s.data[0]).toEqual(bar(at(D, '09:15'), 100, 105, 98, 100))
    expect(s.sets).toBe(1)
  })

  it('a poll made before the latest ticks never takes the newest candle back to an older price', () => {
    const { s, lc, clock, now } = make()
    lc.set([bar(at(D, '09:15'), 100, 102, 99, 101)])
    lc.tick(106, ms(at(D, '09:16')))
    lc.tick(104, ms(at(D, '09:16', 3)))
    lc.set([bar(at(D, '09:15'), 100, 105, 99, 105)])           // the server's candle as it was a moment before the 106 / 104 ticks
    expect(s.data[0]).toEqual(bar(at(D, '09:15'), 100, 106, 99, 104))
    clock(now() + FRESH_MS + 1)                               // the ticks stopped (the line dropped): the poll is shown as it is
    lc.set([bar(at(D, '09:15'), 100, 107, 99, 106.5)])
    expect(s.data[0]).toEqual(bar(at(D, '09:15'), 100, 107, 99, 106.5))
  })

  it("a tick in the next candle's time starts it before the poll brings it; the poll then puts the server's candle in its place", () => {
    const { s, lc } = make()
    lc.set([bar(at(D, '09:15'), 100, 102, 99, 101)])
    lc.tick(101.5, ms(at(D, '09:18', 0)))
    lc.tick(102.5, ms(at(D, '09:18', 2)))
    expect(s.data).toEqual([bar(at(D, '09:15'), 100, 102, 99, 101), bar(at(D, '09:18'), 101.5, 102.5, 101.5, 102.5)])
    lc.set([bar(at(D, '09:15'), 100, 102, 99, 101.2), bar(at(D, '09:18'), 101.4, 102.5, 101.4, 102.5)])
    expect(s.data).toEqual([bar(at(D, '09:15'), 100, 102, 99, 101.2), bar(at(D, '09:18'), 101.4, 102.5, 101.4, 102.5)])
    // the poll may still lack the new candle: it is kept (fresh ticks), not dropped and drawn again
    lc.tick(103, ms(at(D, '09:21', 1)))
    lc.set([bar(at(D, '09:15'), 100, 102, 99, 101.2), bar(at(D, '09:18'), 101.4, 102.6, 101.4, 102.6)])
    expect(s.data.map((x) => x.time)).toEqual([at(D, '09:15'), at(D, '09:18'), at(D, '09:21')])
    expect(s.data[2]).toEqual(bar(at(D, '09:21'), 103, 103, 103, 103))
  })

  it('ignores a tick of an older candle, outside the session, or not a price', () => {
    const { s, lc } = make()
    lc.set([bar(at(D, '09:15'), 100, 102, 99, 101), bar(at(D, '09:18'), 101, 103, 100, 102)])
    const before = JSON.stringify(s.data)
    lc.tick(150, ms(at(D, '09:16')))
    lc.tick(150, ms(at(D, '15:31')))
    lc.tick(150, ms(at(D, '06:55')))
    lc.tick(0, ms(at(D, '09:19')))
    lc.tick(Number.NaN, ms(at(D, '09:19')))
    expect(JSON.stringify(s.data)).toBe(before)
  })

  it("a one-day chart never adds today's first candle after yesterday's; a chart of several days does; a daily chart moves only today's", () => {
    const y = [bar(at('2026-12-22', '15:27'), 100, 101, 99, 100)]
    const one = make(180, 'sameDay')
    one.lc.set(y)
    one.lc.tick(110, ms(at(D, '09:15', 1)))
    expect(one.s.data).toEqual(y)
    const many = make(900, 'always')
    many.lc.set([bar(at('2026-12-22', '15:15'), 100, 101, 99, 100)])
    many.lc.tick(110, ms(at(D, '09:15', 1)))
    expect(many.s.data[1]).toEqual(bar(at(D, '09:15'), 110, 110, 110, 110))
    const daily = make(86400, 'never')
    daily.lc.set([bar(at('2026-12-22', '00:00'), 100, 101, 99, 100)])
    daily.lc.tick(110, ms(at(D, '10:00')))
    expect(daily.s.data).toEqual([bar(at('2026-12-22', '00:00'), 100, 101, 99, 100)])     // yesterday's candle never takes today's price
    daily.lc.set([bar(at('2026-12-22', '00:00'), 100, 101, 99, 100), bar(at(D, '00:00'), 108, 109, 107, 108)])
    daily.lc.tick(111, ms(at(D, '10:01')))
    expect(daily.s.data[1]).toEqual(bar(at(D, '00:00'), 108, 111, 107, 111))
  })

  it('random ticks and polls: the chart always holds what it shows, wicks never shrink between polls, a final poll leaves the server candles', () => {
    let seed = 7
    const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648 }
    for (const step of [180, 900]) {
      for (let run = 0; run < 6; run++) {
        const { s, lc, clock } = make(step, step === 900 ? 'always' : 'sameDay')
        const server = new Map<number, Bar>()               // the server's candles: every tick, none missed
        let px = 26000 + run * 10, t = at(D, '09:15'), wall = 5_000_000, lastHi = -Infinity, lastLo = Infinity, lastT = -1
        const poll = () => [...server.values()].sort((a, b) => a.time - b.time).map((x) => ({ ...x }))
        for (let i = 0; i < 1500; i++) {
          t += 1 + Math.floor(rnd() * 4)
          if (t >= at(D, '15:30')) break
          px = Math.round((px + (rnd() - 0.5) * 6) * 20) / 20
          wall += 200
          clock(wall)
          const b = bucketOf(ms(t), step)!
          const k = server.get(b)
          server.set(b, k ? { ...k, high: Math.max(k.high, px), low: Math.min(k.low, px), close: px } : bar(b, px, px, px, px))
          if (rnd() < 0.7) lc.tick(px, ms(t))                // the stream drops some ticks (conflation): the poll has them
          const L = s.data[s.data.length - 1]
          if (L && L.time === lastT) {
            expect(L.high).toBeGreaterThanOrEqual(lastHi)
            expect(L.low).toBeLessThanOrEqual(lastLo)
          }
          if (rnd() < 0.08) lc.set(poll())                   // a poll (now and then a little older than the newest tick)
          const N = s.data[s.data.length - 1]
          if (N) { lastT = N.time; lastHi = N.high; lastLo = N.low }
        }
        clock(wall + FRESH_MS + 1)
        lc.set(poll())
        expect(s.data).toEqual(poll())
        // set whole: the first poll, and at most once a candle (the poll's final copy of the candle before one the ticks had started,
        // when the stream had dropped one of its ticks; same times, so the view stays); every other change went in with update()
        expect(s.sets).toBeLessThanOrEqual(1 + server.size)
        expect(s.updates).toBeGreaterThan(s.sets * 5)
      }
    }
  })
})

describe('linePoints', () => {
  it('a point on every candle from start to end, on one straight line, the end exact', () => {
    const p = linePoints(at(D, '10:00'), at(D, '10:30'), 100, 130, 180)
    expect(p.map((x) => x.time)).toEqual(Array.from({ length: 11 }, (_, i) => at(D, '10:00') + i * 180))
    p.forEach((x, i) => expect(x.value).toBeCloseTo(100 + 3 * i, 9))
    expect(linePoints(at(D, '10:00'), at(D, '10:00'), 1, 2, 180)).toHaveLength(2)
  })
})
