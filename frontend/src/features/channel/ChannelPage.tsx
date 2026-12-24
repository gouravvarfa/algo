import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type AutoscaleInfo, type IChartApi, type IPriceLine, type ISeriesApi, type SeriesMarker, type Time } from 'lightweight-charts'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { post } from '../../lib/api'
import { PAGE_FRIENDLY_CHART, attachChartFocus } from '../../lib/chartScroll'
import { FRESH_MS, LiveCandles, NSE_SESSION, candleTarget, linePoints, type Start } from '../../lib/liveCandles'
import { fresh, stream, useLiveTicks } from '../../lib/stream'
import { KEEP } from '../../lib/warm'
import { BOOK_KEY, CHANNEL_KEY, bookKey, loadChannel, savedBook, type Book } from './load'

interface Candle { time: number; open: number; high: number; low: number; close: number }
interface Line { price: number; title: string; color: string; dash?: boolean }       // dash: a trade's own line (S / R lines are solid)
interface Seg { from: number; to: number; a: number; b: number; color: string }
interface Break { t: string; side: 'CALL' | 'PUT'; entry: number; stop: number; target: number; upper: number; lower: number; start: string; slope: number }
interface Setup { t: string; kind: string; run_t: string; high: number; low: number; mirror: boolean; state: string; sell_state?: string; exp_state?: string; break?: Break }
interface PosBase { entered: string; kind: string; setup: string; side: 'CALL' | 'PUT'; fut_entry: number; stop: number; target?: number
  lots: number; qty: number; risk_rs: number; fut: number | null; open_pnl: number | null; exit_due?: string }
/** Option Buying's open trade: the ATM CALL / PUT bought. */
interface Pos extends PosBase { symbol: string; token?: string; entry: number; premium_rs: number; ltp: number | null }
/** Expiry Break's open trade (rule 8): today's option EXP_ITM points in the money; no target, the stop goes to the entry and then trails. */
interface ExpPos extends Pos { strike: number; atm: number; expiry: string; rule_entry: number; r_pts: number; stop0: number; be_at: number; best: number
  delta: number; trailing?: boolean }
interface Leg { symbol: string; token: string; strike: number; entry: number; ltp?: number | null }
/** Option Selling's open trade: the hedge bought, then the option sold. */
interface SellPos extends PosBase { type: 'CE' | 'PE'; sell: Leg; hedge: Leg; credit: number; margin_rs: number; max_loss_rs: number }
interface Trade { id: string; entered: string; exited: string; kind: string; setup?: string; side: string; symbol: string; entry: number; exit: number; fut_entry: number
  fut_exit: number | null; lots: number; qty: number; why: string; pnl: number; charges: number; slippage: number
  type?: string; hedge_symbol?: string; sell_entry?: number; sell_exit?: number; hedge_entry?: number; hedge_exit?: number }
interface Panel { symbol: string; token?: string; strike?: number; ltp: number | null; held: boolean; candles: Candle[]
  hedge?: { symbol: string; token?: string; strike?: number; ltp: number | null; candles?: Candle[] } }
interface Data { book?: Book; enabled: boolean; capital: number; risk_pct: number; lot_size: number; future: { symbol: string; ltp: number | null; token?: string } | null
  lines: { price: number; touches: number }[]; setups: Setup[]; position: Pos | SellPos | null; trades: Trade[]; booked: number; net: number; wins: number; count: number
  options?: Record<'CALL' | 'PUT', Panel>; live_channels?: { start: string; t: string; upper: number; lower: number; slope: number; kind: string }[]; signal_log: { t: string; msg: string }[]; log: { t: string; msg: string }[]; candles15: Candle[]; candles15_hist?: Candle[] | null; candles3: Candle[]
  rules: { run_greens: number; run_points: number; rr: number; last_break: string; exit_at: string; delta: number; sell_otm?: number; hedge_gap?: number
    itm?: number; trail_at?: number; trail_gap?: number }
  source?: string; lines_from?: string; speed?: { boundaries: number; last_us: number | null; max_us: number; entries: number; sell_entries?: number; sell_last_us?: number | null
    exp_entries?: number; exp_last_us?: number | null }
  expiry?: { date: string | null; today: boolean }                // Expiry Break: the expiry its book trades on, and whether that is today
  keys?: { hist: string; trades: string } }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
/** 'YYYY-MM-DD HH:MM' (IST) -> the chart's time (IST wall clock as UTC seconds). */
const ts = (s: string) => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10), +s.slice(11, 13), +s.slice(14, 16)) / 1000

/** A candle chart with flat price lines and sloped segments (the channel). The price scale always takes in the candles and the `fit`
 * prices (default: every line); other lines show when they fall inside it. Smooth (owner, 23 Dec 2026: "chart bhot smooth hone chahiye"):
 * a poll moves only the candles that changed, the pushed ticks of `spec` (EXCH:TOKEN) move the newest candle as they come, lines and
 * channel sides are moved in place, the zoom / scroll stay where they are. The wheel scrolls the page; click the chart to zoom with it. */
function Chart({ candles, lines, segs, fitKey, height, fit, spec, step, start, bars, right = 4, marks }: { candles: Candle[]; lines: Line[]; segs: Seg[]; fitKey: string
  height: number; fit?: number[]; spec?: string | null; step: number; start: Start; bars: number; right?: number; marks?: SeriesMarker<Time>[] }) {
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const live = useRef<LiveCandles | null>(null)
  const segSeries = useRef<{ s: ISeriesApi<'Line'>; key: string }[]>([])
  const pls = useRef<IPriceLine[]>([])
  const key = useRef('')
  const prices = useRef<number[]>([])
  const [focused, setFocused] = useState(false)

  useEffect(() => {
    const el = host.current
    if (!el) return
    const css = getComputedStyle(document.documentElement)
    const v = (n: string, f: string) => css.getPropertyValue(n).trim() || f
    const border = v('--border', '#dfe4ec'), muted = v('--text-muted', '#66748a'), up = v('--success', '#0a8a58'), down = v('--danger', '#d02d3c')
    const c = createChart(el, { ...PAGE_FRIENDLY_CHART, autoSize: true, layout: { background: { color: 'transparent' }, textColor: muted, fontSize: 11, attributionLogo: false },
      crosshair: { mode: 0 }, grid: { vertLines: { color: border }, horzLines: { color: border } }, rightPriceScale: { borderColor: border, minimumWidth: 70 },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false, rightOffset: 4 } })
    const s = c.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false,
      autoscaleInfoProvider: (base: () => AutoscaleInfo | null) => {
        const r = base()
        const ps = prices.current
        if (!r || !r.priceRange || !ps.length) return r
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...ps), maxValue: Math.max(r.priceRange.maxValue, ...ps) } }
      } })
    series.current = s
    live.current = new LiveCandles(candleTarget(s), step, NSE_SESSION, start)
    chart.current = c
    key.current = ''
    const detach = attachChartFocus(el, c, setFocused)
    return () => { detach(); c.remove(); chart.current = null; series.current = null; live.current = null; pls.current = []; segSeries.current = [] }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // the pushed ticks (declared before the candles: another option's ticks start afresh before its candles go in)
  useEffect(() => {
    live.current?.resetTicks()
    if (!spec) return
    const tok = spec.slice(spec.indexOf(':') + 1)
    let seen = 0
    const on = () => {
      const t = stream.tick(tok)
      if (!t || t.at === seen || Date.now() - t.at > FRESH_MS) return
      seen = t.at
      live.current?.tick(t.ltp, t.ts)
    }
    const off = stream.subscribe([spec], on)
    on()
    return off
  }, [spec])

  // the server's candles (each poll): only what changed moves
  useEffect(() => {
    const lc = live.current, c = chart.current
    if (!lc || !c) return
    lc.set(candles)
    // the first view (owner, 23 Dec 2026: "itna zoom in me hona chahiye", as Sahi's 15-minute chart): the newest `bars` candles and `right`
    // slots of room; a chart with few candles yet keeps a normal candle width (room on the left), never two candles across the whole chart.
    // Later polls and ticks leave the zoom / scroll where the person put it
    if (fitKey !== key.current && candles.length) {
      key.current = fitKey
      const n = candles.length, span = Math.max(60, Math.min(n, bars))
      c.timeScale().setVisibleLogicalRange({ from: n - span - 0.5, to: n - 1 + right })
    }
  }, [candles, fitKey])

  // flat lines: moved in place, never removed and drawn again on a poll
  const linesKey = lines.map((l) => `${l.price}|${l.color}|${l.title}|${l.dash ? 1 : 0}`).join(';')
  const fitPrices = (fit ?? lines.map((l) => l.price)).join(',')
  useEffect(() => {
    const s = series.current
    if (!s) return
    prices.current = fitPrices ? fitPrices.split(',').map(Number) : []
    const cur = pls.current
    lines.forEach((l, i) => {
      const o = cur[i]?.options()
      const st = l.dash ? 2 : 0
      if (!o) cur.push(s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: st, axisLabelVisible: true, title: l.title }))
      else if (o.price !== l.price || o.color !== l.color || o.title !== l.title || o.lineStyle !== st) cur[i].applyOptions({ price: l.price, color: l.color, title: l.title, lineStyle: st })
    })
    while (cur.length > lines.length) s.removePriceLine(cur.pop()!)
  }, [linesKey, fitPrices]) // eslint-disable-line react-hooks/exhaustive-deps

  // the channel sides: a side's points are set again only when it moved
  const segsKey = segs.map((g) => `${g.from}|${g.to}|${g.a}|${g.b}|${g.color}`).join(';')
  useEffect(() => {
    const c = chart.current
    if (!c) return
    const want = segs.filter((g) => g.to > g.from)
    const cur = segSeries.current
    want.forEach((g, i) => {
      const k = `${g.from}|${g.to}|${g.a}|${g.b}|${g.color}`
      let x = cur[i]
      if (!x) {
        x = { s: c.addLineSeries({ color: g.color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }), key: '' }
        cur.push(x)
      }
      if (x.key === k) return
      x.key = k
      x.s.applyOptions({ color: g.color })
      x.s.setData(linePoints(g.from, g.to, g.a, g.b, step))
    })
    while (cur.length > want.length) c.removeSeries(cur.pop()!.s)
  }, [segsKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // arrows on candles (the breaks): set again only when one changed; only on a candle the chart has
  const first = candles[0]?.time ?? Infinity
  const mk = (marks ?? []).filter((m) => (m.time as number) >= first)
  const marksKey = mk.map((m) => `${m.time}|${m.text}|${m.color}|${m.shape}`).join(';')
  useEffect(() => { series.current?.setMarkers(mk) }, [marksKey]) // eslint-disable-line react-hooks/exhaustive-deps

  return <div ref={host} className={'cbchart' + (focused ? ' focused' : '')} style={{ height, marginTop: 8 }} />
}

/** A price that follows the pushed ticks of `spec` (only this number re-renders, at most every ~120 ms), else the poll's. */
function LivePx({ spec, fallback, render = num }: { spec?: string | null; fallback: number | null | undefined; render?: (v: number | null | undefined) => ReactNode }) {
  const { ticks } = useLiveTicks([spec], !!spec)
  const t = spec ? ticks[spec.slice(spec.indexOf(':') + 1)] : undefined
  return <>{render(fresh(t) ? t.ltp : fallback)}</>
}

/** Option Selling's open P&L from both legs' pushed ticks: (sold at - now) + (hedge now - bought at), times the quantity. */
function SpreadPnl({ p, sellSpec, hedgeSpec }: { p: SellPos; sellSpec: string | null; hedgeSpec: string | null }) {
  const { ticks } = useLiveTicks([sellSpec, hedgeSpec], !!(sellSpec || hedgeSpec))
  const tk = (spec: string | null) => (spec ? ticks[spec.slice(spec.indexOf(':') + 1)] : undefined)
  const a = tk(sellSpec), b = tk(hedgeSpec)
  const s = fresh(a) ? a.ltp : p.sell.ltp, h = fresh(b) ? b.ltp : p.hedge.ltp
  const pnl = s != null && h != null ? Math.round(((p.sell.entry - s) + (h - p.hedge.entry)) * p.qty * 100) / 100 : p.open_pnl
  return <b style={{ fontSize: 20, color: tone(pnl) }}>{rs(pnl)}</b>
}

/** NSE trading hours on a weekday (IST): the pushed ticks are asked for only then. */
const nseHours = (ms = Date.now()) => {
  const t = Math.floor(ms / 1000) + 19_800, sod = t % 86400, wd = (Math.floor(t / 86400) + 4) % 7
  return wd > 0 && wd < 6 && sod >= 9 * 3600 + 14 * 60 && sod < 15 * 3600 + 31 * 60
}

const STATE: Record<string, string> = { watching: 'watching the 3-min channel' }
const NO_SEGS: Seg[] = []
const NO_CANDLES: Candle[] = []

type OptNow = { symbol: string; strike?: number; ltp: number | null } | null | undefined
const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']
/** "29 Dec" from an option symbol of Angel One (NIFTY29DEC2625300PE) or Sahi (NIFTY29DEC26P25300); '' when none is found. */
const expiryOf = (sym?: string) => {
  const m = sym?.match(/(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2}/)
  return m && MONTHS.includes(m[2]) ? `${Number(m[1])} ${m[2][0]}${m[2].slice(1).toLowerCase()}` : ''
}
/** "29 Dec" from "2026-12-29". */
const dayName = (iso: string) => {
  const m = MONTHS[Number(iso.slice(5, 7)) - 1]
  return m ? `${Number(iso.slice(8, 10))} ${m[0]}${m.slice(1).toLowerCase()}` : iso
}
const px2 = (v: number) => '₹' + v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
/** "CALL 25,450" for an option (its strike), else its symbol. */
const optName = (type: 'CALL' | 'PUT', o: { symbol: string; strike?: number }) => (o.strike ? `${type} ${o.strike.toLocaleString('en-IN')}` : o.symbol)
/** A live option price of fixed width (two decimals, tabular figures, a set minimum width): a tick that changes its length never moves
 * the line, and so never the chart under it, up or down (owner, 23 Dec 2026: "number chal rahe hai ... uski wajah se poora chart uppar
 * niche horaha hai": the hedge's price went 34.05 / 34.1 / 34 and the line above the CALL chart wrapped onto two lines and back). */
const pxCell = (v: number | null | undefined) => <span className="cbpx">{v != null ? px2(v) : '–'}</span>

/** One step of a rule: what is done, to which option (as a person reads it: "PUT 25,300", not the exchange symbol) and its price now. */
function Step({ n, act, note, type, o }: { n: number; act: string; note: string; type: 'CALL' | 'PUT'; o: OptNow }) {
  return (
    <li>
      <span className="cbr-n">{n}</span>
      <span className="cbr-act">{act}<small>{note}</small></span>
      <span className="cbr-opt">{o ? (o.strike ? `${type} ${o.strike.toLocaleString('en-IN')}` : o.symbol) : type}</span>
      <span className="cbr-px">{o?.ltp != null ? px2(o.ltp) : '–'}</span>
    </li>
  )
}

/** Each tab's rules at the top (owner, 23 Dec 2026: "uske rules dikhne chahiye uppar ki yah hoga isme bada bada uppar hi"; then "font bhot
 * gande lag rahe hai" about the first version, a wall of big bold boxes): the two breaks side by side, each a short numbered list of what
 * is bought and sold with the options and prices of right now, then the exit and the size in two lines. */
function Rules({ d, sell }: { d: Data; sell: boolean }) {
  const r = d.rules
  const gap = r.hedge_gap ?? 300
  const risk = rs((d.capital * d.risk_pct) / 100)
  const call = d.options?.CALL, put = d.options?.PUT
  const expiry = expiryOf(call?.symbol ?? put?.symbol)
  return (
    <div className="card cbrules">
      <div className="cbr-head">
        <div>
          <div className="cbr-kicker">Rules</div>
          <h2>{sell ? 'Option Selling · directional hedge' : 'Option Buying · ATM CALL / PUT'}</h2>
          <p className="cbr-lead">{sell ? 'Sell an option in the direction of the break, its hedge bought first. Time decay is our profit.'
            : 'Buy the ATM option in the direction of the break.'}</p>
        </div>
        <div className="cbr-tags">{expiry && <span className="chip muted">Expiry {expiry}</span>}<span className="chip">PAPER</span></div>
      </div>
      <div className="cbr-grid">
        <div className="cbr-side up">
          <div className="cbr-side-h"><b>▲ Break UP</b><small>3-min close above the channel: in at that close</small></div>
          <ol className="cbr-steps" aria-label="Break UP steps">
            {sell ? (<>
              <Step n={1} act="Buy hedge" note={`${gap} pts lower`} type="PUT" o={put?.hedge} />
              <Step n={2} act="Sell" note="1 strike under the ATM" type="PUT" o={put} />
            </>) : <Step n={1} act="Buy" note="the ATM" type="CALL" o={call} />}
          </ol>
        </div>
        <div className="cbr-side down">
          <div className="cbr-side-h"><b>▼ Break DOWN</b><small>3-min close below the channel: in at that close</small></div>
          <ol className="cbr-steps" aria-label="Break DOWN steps">
            {sell ? (<>
              <Step n={1} act="Buy hedge" note={`${gap} pts higher`} type="CALL" o={call?.hedge} />
              <Step n={2} act="Sell" note="1 strike over the ATM" type="CALL" o={call} />
            </>) : <Step n={1} act="Buy" note="the ATM" type="PUT" o={put} />}
          </ol>
        </div>
      </div>
      <dl className="cbr-facts">
        <div><dt>Exit</dt><dd>Stop 1 pt beyond the other side of the channel · <b>profit booked at 1:{r.rr}</b> · out at {r.exit_at}, read on the NIFTY future
          <span className="ord">{sell ? '1) Buy back the sold option → 2) Sell the hedge' : 'Sell the option'}</span></dd></div>
        <div><dt>Size</dt><dd>{risk} ({d.risk_pct}% of the capital) is lost if the stop is hit{sell ? '' : ` (${r.delta} × stop points × lot)`} · one trade at a time
          {sell ? ' · never sold without the hedge' : ''} · its own trades and P&amp;L</dd></div>
      </dl>
      <p className="sub cbr-foot">Setups on the 15-min {d.future?.symbol ?? 'NIFTY future'}: One Red ({r.run_greens}+ greens, {r.run_points}+ pts, then a red),
        One Green (the mirror), or a red candle rejected at a resistance → the 3-min channel of that move; entries until {r.last_break}.
        Both tabs take the same breaks.</p>
    </div>
  )
}

/** Expiry Break's rules at the top (rule 8, owner, 23 Dec 2026: "ek alag algo banao", the 5-year study's best way): the same breaks, only
 * on the expiry day and with the run, today's option in the money, a stop that goes to the entry and then trails. */
function ExpRules({ d }: { d: Data }) {
  const r = d.rules
  const itm = r.itm ?? 100, at = r.trail_at ?? 1.5, gap = r.trail_gap ?? 1.5
  const risk = rs((d.capital * d.risk_pct) / 100)
  const e = d.expiry
  return (
    <div className="card cbrules">
      <div className="cbr-head">
        <div>
          <div className="cbr-kicker">Rules</div>
          <h2>Expiry Break · expiry day only · {itm} pts in the money</h2>
          <p className="cbr-lead">Channel Break's breaks, only on the day the NIFTY weekly options expire and only in the direction of the run:
            buy the option that expires today, {itm} points in the money.</p>
        </div>
        <div className="cbr-tags">
          {e?.today ? <span className="chip ok">Expiry day today: trading</span>
            : e?.date ? <span className="chip muted">Next expiry {dayName(e.date)}: trades only that day</span> : null}
          <span className="chip">PAPER</span></div>
      </div>
      <div className="cbr-grid">
        <div className="cbr-side up">
          <div className="cbr-side-h"><b>▲ Break UP</b><small>of a One Red or a rejection at a resistance (a run up)</small></div>
          <ol className="cbr-steps" aria-label="Break UP steps"><Step n={1} act="Buy" note={`${itm} pts under the ATM, expires today`} type="CALL" o={d.options?.CALL} /></ol>
        </div>
        <div className="cbr-side down">
          <div className="cbr-side-h"><b>▼ Break DOWN</b><small>of a One Green (a run down)</small></div>
          <ol className="cbr-steps" aria-label="Break DOWN steps"><Step n={1} act="Buy" note={`${itm} pts over the ATM, expires today`} type="PUT" o={d.options?.PUT} /></ol>
        </div>
      </div>
      <dl className="cbr-facts">
        <div><dt>Exit</dt><dd>Stop 1 pt beyond the other side of the channel · <b>no fixed target</b>: at {at} × the stop distance in profit the stop goes to
          the entry, then it stays {gap} × the stop distance behind the best 1-min close · out at {r.exit_at}, read on the NIFTY future
          <span className="ord">Sell the option</span></dd></div>
        <div><dt>Size</dt><dd>{risk} ({d.risk_pct}% of the capital) is lost if the stop is hit (the option's own delta × stop points × lot) · one trade at a
          time · its own trades and P&amp;L</dd></div>
      </dl>
      <p className="sub cbr-foot">Not taken: a break against the run (One Red → PUT, One Green → CALL) and every break on another day. Same setups and
        channels as Channel Break; entries until {r.last_break}. Backtest, Nov 2021 – Nov 2026 on real option prices (not a promise): Channel Break's
        rule lost; these breaks gained on expiry days.</p>
    </div>
  )
}

/** Channel Break (owner, 22 Dec 2026): NIFTY future 15-minute setups (One Red, One Green, resistance rejection), the 3-minute channel
 * break picks the side. Two tabs on the same breaks (owner, 23 Dec 2026): Option Buying (the ATM CALL / PUT bought) and Option Selling
 * (the directional hedge: an option sold, its hedge bought first); each its own switch, trades and P&L. PAPER only. */
export default function ChannelPage() {
  const [book, setBook] = useState<'buy' | 'sell'>(savedBook)
  const pick = (b: 'buy' | 'sell') => {
    setBook(b)
    try { localStorage.setItem(BOOK_KEY, b) } catch { /* private window: this visit only */ }
  }
  return (
    <div className="page">
      <div className="seg big cbtabs" role="tablist" aria-label="Channel Break">
        {(['buy', 'sell'] as const).map((b) => (
          <button key={b} type="button" role="tab" aria-selected={book === b} className={book === b ? 'on' : ''} onClick={() => pick(b)}>
            {b === 'buy' ? 'Option Buying' : 'Option Selling'}</button>))}
      </div>
      <Content key={book} book={book} />
    </div>
  )
}

/** One book's page: Channel Break's Option Buying / Option Selling tab, or Expiry Break's own page (book "expiry", ExpiryBreakPage.tsx):
 * the same lines, setups, channels and candles; that book's rules, switch, open trade, option charts, trades, P&L and log. */
export function Content({ book }: { book: Book }) {
  const qc = useQueryClient()
  const sell = book === 'sell'
  const exp = book === 'expiry'
  // fetched ahead by lib/warm.ts: the page opens from what is in hand; an unchanged history / trade list is not sent again (./load.ts)
  const q = useQuery({ queryKey: bookKey(book), queryFn: () => loadChannel<Data>(qc, book), refetchInterval: 3_000, retry: false, gcTime: KEEP })
  // the other tab fetched ahead once this one is in hand, so a switch opens at once (owner, 23 Dec 2026: "data turant aana chahiye")
  const ready = q.data != null
  useEffect(() => {
    if (!ready || exp) return                                     // Expiry Break: its own page, no other tab
    const other: Book = sell ? 'buy' : 'sell'
    const id = window.setTimeout(() => void qc.prefetchQuery({ queryKey: bookKey(other), queryFn: () => loadChannel(qc, other), staleTime: 10_000, gcTime: KEEP }), 2_000)
    return () => window.clearTimeout(id)
  }, [ready, sell, exp, qc])
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post('/api/channel-break/settings', { ...b, book }),
    onSuccess: () => qc.invalidateQueries({ queryKey: CHANNEL_KEY }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const d = q.data
  const c15 = useMemo(() => (d ? [...(d.candles15_hist ?? []), ...d.candles15] : []), [d?.candles15_hist, d?.candles15])
  if (q.isError && !d) return <div className="card"><h2>Channel Break</h2><p className="sub">Could not load. Please refresh.</p></div>
  if (!d) return <div className="skeleton" style={{ height: 140 }} />
  const bp = sell ? null : (d.position as Pos | null)             // Option Buying's open trade (Expiry Break's: the same shape and more)
  const sp = sell ? (d.position as SellPos | null) : null         // Option Selling's
  const ep = exp ? (bp as ExpPos | null) : null                   // Expiry Break's
  const p: PosBase | null = bp ?? sp
  const trailAt = d.rules.trail_at ?? 1.5
  // pushed ticks in NSE hours (Angel One's or Sahi's, as the page's data source): the charts and prices move with every tick
  const tickOn = nseHours()
  const futSpec = tickOn && d.future?.token ? `NFO:${d.future.token}` : null
  const optSpec = tickOn && bp?.token ? `NFO:${bp.token}` : null
  const sellSpec = tickOn && sp?.sell.token ? `NFO:${sp.sell.token}` : null
  const hedgeSpec = tickOn && sp?.hedge.token ? `NFO:${sp.hedge.token}` : null
  const segs: Seg[] = []
  const last = d.future?.ltp ?? c15[c15.length - 1]?.close ?? 0
  // the lines named from the price outward (owner, 23 Dec 2026: "proper pata chalna chahiye ki kaha line mark kari hai"): R1 the nearest
  // resistance above, S1 the nearest support below; solid lines with name, price and touches, and listed as tags above the chart
  const named = [...d.lines.filter((l) => l.price > last).sort((a, b) => a.price - b.price).map((l, i) => ({ ...l, name: `R${i + 1}` })),
    ...d.lines.filter((l) => l.price <= last).sort((a, b) => b.price - a.price).map((l, i) => ({ ...l, name: `S${i + 1}` }))]
  const srLines: Line[] = named.map((l) => ({ price: l.price, title: `${l.name} ${Math.round(l.price)} (${l.touches})`, color: l.name[0] === 'R' ? '#dc2626' : '#16a34a' }))
  // the 3-minute chart: the same 15-minute lines; its scale takes in the nearest resistance above and support below the price (owner, 23 Dec)
  const above = named.find((l) => l.name === 'R1')
  const below = named.find((l) => l.name === 'S1')
  // Expiry Break has no target: its line is where the stop goes to the entry (until it does; then the stop line itself trails)
  const goal: Line | null = !p ? null : ep ? (ep.trailing ? null : { price: ep.be_at, title: `1:${trailAt} → SL to entry`, color: '#0a8a58', dash: true })
    : p.target != null ? { price: p.target, title: `target 1:${d.rules.rr}`, color: '#0a8a58', dash: true } : null
  const tradeLines: Line[] = p ? [{ price: p.fut_entry, title: sp ? `SELL ${sp.type === 'PE' ? 'PUT' : 'CALL'} ${p.lots} lots` : `${p.side} ${p.lots} lots`, color: '#2563eb', dash: true },
    { price: p.stop, title: ep?.trailing ? 'SL (trailing)' : 'SL', color: '#6b7280', dash: true }, ...(goal ? [goal] : [])] : []
  for (const c of d.live_channels ?? []) {
    const from = ts(c.start), to = ts(c.t) + 180 * 6, m = (to - from) / 180
    const atEnd = (v: number) => v + c.slope * 6
    segs.push({ from, to, a: c.upper - c.slope * (m - 6), b: atEnd(c.upper), color: '#f59e0b' }, { from, to, a: c.lower - c.slope * (m - 6), b: atEnd(c.lower), color: '#f59e0b' })
  }
  // every break of the day with its own channel (owner, 23 Dec 2026: "trend channel ke andar hi liya usne": only the newest break's channel
  // was drawn, a later setup's, and the trade sat inside it): the channel the trade came from purple, the others grey, an arrow on each
  // break candle (ENTRY where this tab traded)
  const brks = d.setups.filter((s) => s.break)
  const stateOf = (s: Setup) => (exp ? (s.exp_state ?? s.state) : sell ? (s.sell_state ?? s.state) : s.state)
  const took = (s: Setup) => /entry$/.test((exp ? s.exp_state : sell ? s.sell_state : s.state) ?? '')
  const today = d.setups[0]?.t.slice(0, 10)
  const lastTrade = d.trades.find((t) => t.entered.slice(0, 10) === today && t.setup)
  const ref = p ? { setup: p.setup, kind: p.kind } : lastTrade ? { setup: lastTrade.setup!, kind: lastTrade.kind } : null
  const shown = (ref ? brks.find((s) => s.t === ref.setup && s.kind === ref.kind) : undefined) ?? [...brks].reverse().find(took) ?? brks[brks.length - 1] ?? null
  const marks: SeriesMarker<Time>[] = []
  for (const s of brks) {
    const b = s.break!, from = ts(b.start), to = ts(b.t), m = (to - from) / 180, color = s === shown ? '#9333ea' : '#94a3b8'
    segs.push({ from, to, a: b.upper - b.slope * m, b: b.upper, color }, { from, to, a: b.lower - b.slope * m, b: b.lower, color })
    const up = b.side === 'CALL'
    marks.push({ time: to as Time, position: up ? 'belowBar' : 'aboveBar', shape: up ? 'arrowUp' : 'arrowDown', color, text: `${s.kind} ${took(s) ? 'ENTRY' : 'break'}` })
  }
  marks.sort((x, y) => (x.time as number) - (y.time as number))
  const name = exp ? 'Expiry Break' : sell ? 'Option Selling' : 'Option Buying'
  const others = exp ? "Channel Break's Option Buying and Option Selling keep their own P&L" : sell ? 'Option Buying and Expiry Break keep their own P&L'
    : 'Option Selling and Expiry Break keep their own P&L'

  return (
    <>
      {q.isError && <div className="alert">Connection lost: showing the last data, trying again every 3 seconds.</div>}
      {exp ? <ExpRules d={d} /> : <Rules d={d} sell={sell} />}
      <div className="card" style={{ borderLeft: `4px solid ${exp ? '#0d9488' : '#7c3aed'}` }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <h2 style={{ margin: 0 }}>{exp ? 'Expiry Break · NIFTY Future · PAPER' : `Channel Break · NIFTY Future · ${name} · PAPER`}</h2>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? `Switch ${name} OFF` : `Switch ${name} ON (paper)`}</button>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">{d.future?.symbol ?? 'Future'}</div><b style={{ fontSize: 20 }}><LivePx spec={futSpec} fallback={d.future?.ltp} /></b></div>
          <div><div className="sub">Booked (paper, {name})</div><b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b></div>
          <div><div className="sub">Net of est. costs</div><b style={{ color: tone(d.net) }}>{rs(d.net)}</b></div>
          <div><div className="sub">Trades / wins</div><b>{d.count} / {d.wins}</b></div>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div><div className="sub">Data (future, index, options)</div><b>{d.source ?? 'Angel One'}</b></div>
          <div><div className="sub">Decision at a candle close</div><b>{d.speed?.last_us != null ? `${d.speed.last_us.toLocaleString('en-IN')} µs` : '–'}</b>
            {d.speed?.max_us ? <span className="sub"> (max {d.speed.max_us.toLocaleString('en-IN')} µs)</span> : null}</div>
          <div>
            <div className="sub">Capital, all three books (risk per trade {rs(d.capital * d.risk_pct / 100)})</div>
            <div className="row" style={{ gap: 6 }}>
              <input className="input" style={{ width: 130 }} placeholder={String(d.capital)} value={cap} onChange={(e) => setCap(e.target.value.replace(/[^0-9]/g, ''))} />
              <input className="input" style={{ width: 70 }} placeholder={`${d.risk_pct}%`} value={risk} onChange={(e) => setRisk(e.target.value.replace(/[^0-9.]/g, ''))} />
              <button className="btn" disabled={(!cap && !risk) || settings.isPending}
                onClick={() => { settings.mutate({ ...(cap ? { capital: Number(cap) } : {}), ...(risk ? { risk_pct: Number(risk) } : {}) }); setCap(''); setRisk('') }}>Save</button>
            </div>
          </div>
        </div>
      </div>

      {bp && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trade (paper) · {exp ? 'expiry break' : 'option buying'}</h3>
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Side</div><b style={{ color: bp.side === 'CALL' ? 'var(--success)' : 'var(--danger)' }}>{bp.side}</b></div>
            <div><div className="sub">Option{ep ? ` · ${d.rules.itm ?? 100} pts in the money` : ''}</div><b>{bp.symbol}</b>
              {ep ? <div className="sub">{d.expiry?.today && ep.expiry === d.expiry.date ? 'expires today' : `expiry ${dayName(ep.expiry)}`}</div> : null}</div>
            <div><div className="sub">Bought</div><b>{bp.entered.slice(11, 16)} @ {num(bp.entry)}</b></div>
            <div><div className="sub">Now</div><b><LivePx spec={optSpec} fallback={bp.ltp} /></b></div>
            <div><div className="sub">Lots (qty)</div><b>{bp.lots} ({bp.qty})</b></div>
            {ep ? <div><div className="sub">Delta (sized by it)</div><b>{num(ep.delta)}</b></div> : null}
            <div><div className="sub">Future in / now</div><b>{num(bp.fut_entry)} / <LivePx spec={futSpec} fallback={bp.fut} /></b></div>
            <div><div className="sub">Stop (future{ep?.trailing ? ', trailing' : ''})</div><b style={{ color: 'var(--danger)' }}>{num(bp.stop)}</b></div>
            {ep ? (ep.trailing
              ? <div><div className="sub">Best 1-min close (future)</div><b style={{ color: 'var(--success)' }}>+{num(ep.best)} pts</b></div>
              : <div><div className="sub">Stop to the entry at 1:{trailAt} (future)</div><b>{num(ep.be_at)}</b></div>)
              : <div><div className="sub">Profit booked at 1:{d.rules.rr} (future)</div><b>{num(bp.target)}</b></div>}
            <div><div className="sub">Setup</div><b>{bp.kind} {bp.setup.slice(11)}</b></div>
            <div><div className="sub">Open P&amp;L</div><LivePx spec={optSpec} fallback={bp.ltp} render={(v) => {
              const pnl = v != null ? Math.round((v - bp.entry) * bp.qty * 100) / 100 : bp.open_pnl
              return <b style={{ fontSize: 20, color: tone(pnl) }}>{rs(pnl)}</b>
            }} /></div>
            {bp.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({bp.exit_due}) waits for an option price</div>}
          </div>
        </div>
      )}

      {sp && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trade (paper) · option selling</h3>
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Break</div><b style={{ color: sp.side === 'CALL' ? 'var(--success)' : 'var(--danger)' }}>{sp.side === 'CALL' ? '▲ UP' : '▼ DOWN'}</b></div>
            <div><div className="sub">1) Hedge bought</div><b>{sp.hedge.symbol}</b>
              <div className="sub">@ {num(sp.hedge.entry)} · now <LivePx spec={hedgeSpec} fallback={sp.hedge.ltp} /></div></div>
            <div><div className="sub">2) Sold</div><b>{sp.sell.symbol}</b>
              <div className="sub">@ {num(sp.sell.entry)} · now <LivePx spec={sellSpec} fallback={sp.sell.ltp} /></div></div>
            <div><div className="sub">Credit a unit</div><b>{num(sp.credit)}</b></div>
            <div><div className="sub">In at</div><b>{sp.entered.slice(11, 16)}</b></div>
            <div><div className="sub">Lots (qty)</div><b>{sp.lots} ({sp.qty})</b></div>
            <div><div className="sub">Future in / now</div><b>{num(sp.fut_entry)} / <LivePx spec={futSpec} fallback={sp.fut} /></b></div>
            <div><div className="sub">Stop (future)</div><b style={{ color: 'var(--danger)' }}>{num(sp.stop)}</b></div>
            <div><div className="sub">Profit booked at 1:{d.rules.rr} (future)</div><b>{num(sp.target)}</b></div>
            <div><div className="sub">At risk at the stop · margin (est.)</div><b>{rs(sp.risk_rs)} · {rs(sp.margin_rs)}</b></div>
            <div><div className="sub">Setup</div><b>{sp.kind} {sp.setup.slice(11)}</b></div>
            <div><div className="sub">Open P&amp;L</div><SpreadPnl p={sp} sellSpec={sellSpec} hedgeSpec={hedgeSpec} /></div>
            {sp.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({sp.exit_due}) waits for a price of both options</div>}
          </div>
        </div>
      )}

      <div className="card">
        <h3 style={{ margin: 0 }}>15 minute · {d.future?.symbol ?? 'NIFTY future'} · support / resistance</h3>
        <p className="sub" style={{ margin: '4px 0 0' }}>{d.lines.length ? `${d.lines.length} lines from ${d.lines_from || 'the 15-minute history'} before today` : 'The lines are worked out from the 15-minute history before today (loading).'}
          {' · '}the candles move with every live tick · click a chart to zoom with the wheel (Ctrl + wheel any time), drag to move it</p>
        {named.length > 0 && (
          <div className="lnchips">{[...named.map((l) => ({ k: l.name, p: l.price, t: l.touches })), { k: 'NOW', p: last, t: -1 }].sort((a, b) => b.p - a.p).map((x) => (
            <span key={x.k} className={'lnchip ' + (x.k === 'NOW' ? 'now' : x.k[0] === 'R' ? 'r' : 's')}><b>{x.k}</b> {num(x.p)}{x.t >= 0 ? <small> · {x.t} touches</small> : null}</span>))}</div>
        )}
        <Chart candles={c15} lines={[...srLines, ...tradeLines]} segs={NO_SEGS} fitKey="c15" height={380} spec={futSpec} step={900} start="always" bars={125} right={6} />
      </div>

      <div className="card">
        <h3 style={{ margin: 0 }}>3 minute · today · {(d.live_channels ?? []).length ? `watching ${(d.live_channels ?? []).map((c) => c.kind).join(', ')} (orange)` : 'a channel appears when a setup is watched'}{shown?.break ? ` · ${took(shown) ? 'the trade\'s channel' : 'break'} ${shown.kind} ${shown.break.t.slice(11)} (purple)${brks.length > 1 ? ', other breaks grey' : ''}` : ''}</h3>
        <p className="sub" style={{ margin: '4px 0 0' }}>15-minute support (green) / resistance (red) lines drawn here too{above || below ? `: nearest ${below ? `S1 ${num(below.price)}` : ''}${above && below ? ' · ' : ''}${above ? `R1 ${num(above.price)}` : ''}` : ''}</p>
        <Chart candles={d.candles3} lines={[...srLines, ...tradeLines]} fit={[...tradeLines.map((l) => l.price), ...(above ? [above.price] : []), ...(below ? [below.price] : [])]} segs={segs} marks={marks} fitKey="c3" height={360} spec={futSpec} step={180} start="sameDay" bars={125} right={8} />
      </div>

      <div className="cbopts">{/* never wider than a phone; a long name is cut, never widening its chart */}
      {(['CALL', 'PUT'] as const).map((side) => {
        const o = d.options?.[side]
        const spec = tickOn && o?.token ? `NFO:${o.token}` : null
        if (sell) {
          // Option Selling: the CALL a break DOWN sells / the PUT a break UP sells, and under each the hedge bought first, its own chart
          // shown now, before any trade (owner, 23 Dec 2026: "jab hedge buy karega tab uska chart bhi aana chahiye", "abhi hi aajaye")
          const held = sp && sp.type === (side === 'CALL' ? 'CE' : 'PE') ? sp : null
          const lines: Line[] = held ? [{ price: held.sell.entry, title: `SOLD ${held.lots} lots`, color: '#dc2626', dash: true }] : []
          const hlines: Line[] = held ? [{ price: held.hedge.entry, title: `BOUGHT ${held.lots} lots`, color: '#2563eb', dash: true }] : []
          const h = o?.hedge
          const hspec = tickOn && h?.token ? `NFO:${h.token}` : null
          const brk = side === 'CALL' ? '▼ DOWN' : '▲ UP'
          return (
            <div className="cbcol" key={side}>
              <div className="card">
                <h3 className="cbopt-h"><span className="cbbadge" style={{ background: side === 'CALL' ? '#dc2626' : '#16a34a' }}>SELL {side} · 3 MIN</span>
                  <span className="cbopt-name">{o ? optName(side, o) : 'loading…'}</span>{o?.held ? <span className="chip warn">open trade</span> : null}
                  {o ? <LivePx spec={spec} fallback={o.ltp} render={pxCell} /> : null}</h3>
                <p className="sub cbopt-sub">sold on a break {brk}, after its hedge (the chart below)</p>
                <Chart candles={o?.candles ?? NO_CANDLES} lines={lines} segs={NO_SEGS} fitKey={`s${side}-${o?.symbol ?? ''}`} height={280} spec={spec} step={180} start="sameDay" bars={125} />
              </div>
              <div className="card">
                <h3 className="cbopt-h"><span className="cbbadge" style={{ background: '#2563eb' }}>HEDGE {side} · 3 MIN</span>
                  <span className="cbopt-name">{h ? optName(side, h) : 'loading…'}</span>{held ? <span className="chip warn">open trade</span> : null}
                  {h ? <LivePx spec={hspec} fallback={h.ltp} render={pxCell} /> : null}</h3>
                <p className="sub cbopt-sub">bought first on a break {brk} · {d.rules.hedge_gap ?? 300} pts {side === 'CALL' ? 'above' : 'under'} the {side} sold</p>
                <Chart candles={h?.candles ?? NO_CANDLES} lines={hlines} segs={NO_SEGS} fitKey={`h${side}-${h?.symbol ?? ''}`} height={240} spec={hspec} step={180} start="sameDay" bars={125} />
              </div>
            </div>
          )
        }
        const lines: Line[] = bp && bp.side === side ? [{ price: bp.entry, title: `BUY ${bp.lots} lots`, color: '#2563eb', dash: true }] : []
        return (
          <div className="card" key={side}>
            <h3 className="cbopt-h"><span className="cbbadge" style={{ background: side === 'CALL' ? '#16a34a' : '#dc2626' }}>{exp ? 'ITM' : 'ATM'} {side} · 3 MIN</span>
              <span className="cbopt-name">{o ? optName(side, o) : 'loading…'}</span>{o?.held ? <span className="chip warn">open trade</span> : null}
              {o ? <LivePx spec={spec} fallback={o.ltp} render={pxCell} /> : null}</h3>
            {exp ? <p className="sub cbopt-sub">bought on a break {side === 'CALL' ? '▲ UP' : '▼ DOWN'} · {d.rules.itm ?? 100} pts in the money · {o?.held || d.expiry?.today
              ? 'expires today' : d.expiry?.date ? `expiry ${dayName(d.expiry.date)}, traded on that day` : ''}</p> : null}
            <Chart candles={o?.candles ?? NO_CANDLES} lines={lines} segs={NO_SEGS} fitKey={`${side}-${o?.symbol ?? ''}`} height={280} spec={spec} step={180} start="sameDay" bars={125} />
          </div>
        )
      })}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Today's setups</h3>
        {d.setups.length === 0 ? <p className="sub">None yet: waiting for a One Red, a One Green or a rejection at a resistance on the 15-minute future.</p> : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead><tr><th>15-min candle</th><th>Setup</th><th>High / low</th><th>State ({name})</th><th>3-min break</th><th>Side</th><th>{exp ? 'Stop (future), then it trails' : 'Stop / target (future)'}</th></tr></thead>
              <tbody>{d.setups.map((s) => {
                const state = stateOf(s)
                return (
                  <tr key={s.t + s.kind}>
                    <td>{s.t.slice(11)}</td><td>{s.kind}</td><td>{num(s.high)} / {num(s.low)}</td><td>{STATE[state] ?? state}</td>
                    <td>{s.break ? `${s.break.t.slice(11)} close ${num(s.break.entry)}` : '–'}</td>
                    <td style={{ color: s.break?.side === 'PUT' ? 'var(--danger)' : 'var(--success)', fontWeight: 700 }}>{s.break ? (sell ? (s.break.side === 'CALL' ? '▲ sell PUT' : '▼ sell CALL') : s.break.side) : '–'}</td>
                    <td>{s.break ? (exp ? num(s.break.stop) : `${num(s.break.stop)} / ${num(s.break.target)}`) : '–'}</td></tr>)
              })}</tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>History (paper) · {name}</h3>
        <p className="sub" style={{ margin: '6px 0 0' }}>{d.count} trades · {d.wins} wins · booked <b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b> · net of est. costs <b style={{ color: tone(d.net) }}>{rs(d.net)}</b>
          {' · '}{others}</p>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : sell ? (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Setup</th><th>Break</th><th>Hedge (bought)</th><th>Sold</th><th>Lots (qty)</th><th>Hedge in → out</th>
                <th>Sold @ → bought back</th><th>Future in → out</th><th>Result</th><th>P&amp;L</th><th>Net</th></tr></thead>
              <tbody>{d.trades.map((t) => (
                <tr key={t.id}>
                  <td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td>{t.kind}</td><td>{t.side === 'CALL' ? '▲ UP' : '▼ DOWN'}</td>
                  <td>{t.hedge_symbol ?? '–'}</td><td>{t.symbol}</td><td>{t.lots} ({t.qty})</td><td>{num(t.hedge_entry)} → {num(t.hedge_exit)}</td>
                  <td>{num(t.sell_entry)} → {num(t.sell_exit)}</td><td>{num(t.fut_entry)} → {num(t.fut_exit)}</td><td>{t.why}</td>
                  <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td>
                  <td style={{ color: tone(t.pnl - t.charges - t.slippage), fontWeight: 700 }}>{rs(t.pnl - t.charges - t.slippage)}</td></tr>))}</tbody>
            </table>
          </div>
        ) : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Setup</th><th>Side</th><th>Option</th><th>Lots (qty)</th><th>Buy @</th><th>Sell @</th>
                <th>Future in → out</th><th>Result</th><th>P&amp;L</th><th>Net</th></tr></thead>
              <tbody>{d.trades.map((t) => (
                <tr key={t.id}>
                  <td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td>{t.kind}</td><td>{t.side}</td><td>{t.symbol}</td>
                  <td>{t.lots} ({t.qty})</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td><td>{num(t.fut_entry)} → {num(t.fut_exit)}</td><td>{t.why}</td>
                  <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td>
                  <td style={{ color: tone(t.pnl - t.charges - t.slippage), fontWeight: 700 }}>{rs(t.pnl - t.charges - t.slippage)}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>What happened · {name}</h3>
        {[...d.log.map((x) => ({ ...x, who: 'you' })), ...d.signal_log.map((x) => ({ ...x, who: 'market' }))].sort((a, b) => b.t.localeCompare(a.t)).slice(0, 80)
          .map((x, i) => <div key={i} className="sub">{x.t.slice(5, 16)} · {x.msg}</div>)}
      </div>
    </>
  )
}
