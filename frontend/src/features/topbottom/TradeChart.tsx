import { createChart, type IChartApi, type IPriceLine, type ISeriesApi, type SeriesMarker, type Time, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { PAGE_FRIENDLY_CHART, attachChartFocus } from '../../lib/chartScroll'
import { cssVar } from '../../lib/theme'
import { money, n2, num } from '../../lib/format'
import { LiveCandles, bothTargets, candleTarget, closeTarget, sessionOf } from '../../lib/liveCandles'
import { pnlUnits } from '../../lib/pnl'
import type { Snapshot } from '../../lib/types'

type Kind = 'line' | 'candle'
type Level = { price: number; color: string; title: string }

/** The price lines of one series moved in place: a line is created or removed only when the number of lines changes. */
function syncLevels(s: ISeriesApi<'Line'> | ISeriesApi<'Candlestick'>, cur: IPriceLine[], want: Level[]): IPriceLine[] {
  want.forEach((l, i) => {
    const o = cur[i]?.options()
    if (!o) cur.push(s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: l.title }))
    else if (o.price !== l.price || o.color !== l.color || o.title !== l.title) cur[i].applyOptions({ price: l.price, color: l.color, title: l.title })
  })
  while (cur.length > want.length) s.removePriceLine(cur.pop()!)
  return cur
}

/** The live chart: close line (or candles), BUY/SELL arrows, roll marker, the latest TOP and BOTTOM, and two dashed horizontal lines for the
 * OPEN position only: entry (green) and stop-loss (red, with the rupee loss if it is hit). The chart is rebuilt when the theme changes.
 * Smooth (owner, 23 Dec 2026: "chart bhot smooth hone chahiye"): a new snapshot moves only the candles that changed (lib/liveCandles.ts),
 * the pushed price (`liveLtp` at exchange time `liveTs`) moves the newest candle and on 15-minute candles (`step` 900) starts the next one
 * at its first tick; markers and lines are set again only when they changed, so the zoom / scroll never jump. */
export function TradeChart({ snap, kind, fitSignal, liveLtp, liveTs, step = 86400 }: { snap: Snapshot; kind: Kind; fitSignal: number; liveLtp?: number; liveTs?: number; step?: number }) {
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const line = useRef<ISeriesApi<'Line'> | null>(null)
  const candle = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const lvLine = useRef<IPriceLine[]>([])
  const lvCandle = useRef<IPriceLine[]>([])
  const live = useRef<LiveCandles | null>(null)
  const liveFor = useRef('')
  const marks = useRef('')
  const timeVis = useRef<boolean | null>(null)
  const [themeTick, setThemeTick] = useState(0)
  const [ohlc, setOhlc] = useState('')
  const fitted = useRef(false)
  const shown = useRef('')                      // the instrument (and contract) on screen: another one is fitted afresh
  const [focused, setFocused] = useState(false)

  useEffect(() => {
    const on = () => setThemeTick((t) => t + 1)
    window.addEventListener('themechange', on)
    return () => window.removeEventListener('themechange', on)
  }, [])

  // (re)build the chart on mount and on theme change
  useEffect(() => {
    if (!host.current) return
    const c = { bg: cssVar('--bg-surface'), text: cssVar('--text-secondary'), grid: cssVar('--border'), up: cssVar('--success'), down: cssVar('--danger') }
    const ch = createChart(host.current, {
      ...PAGE_FRIENDLY_CHART,
      autoSize: true,
      layout: { background: { color: c.bg }, textColor: c.text, fontFamily: cssVar('--font-sans'), fontSize: 11 },
      grid: { vertLines: { color: c.grid }, horzLines: { color: c.grid } },
      crosshair: { mode: 0 },
      timeScale: { timeVisible: false, borderColor: c.grid, rightOffset: 6 },
      rightPriceScale: { borderColor: c.grid, scaleMargins: { top: 0.08, bottom: 0.08 } },
      localization: { priceFormatter: (p: number) => p.toLocaleString('en-IN', { maximumFractionDigits: 0 }) },
    })
    line.current = ch.addLineSeries({ color: cssVar('--accent'), lineWidth: 2, lastValueVisible: true, priceLineVisible: true, priceLineStyle: 2 })
    candle.current = ch.addCandlestickSeries({ upColor: c.up, downColor: c.down, borderUpColor: c.up, borderDownColor: c.down, wickUpColor: c.up, wickDownColor: c.down, priceLineStyle: 2, visible: false })
    // the O / H / L / C readout: worked out on the move, shown at most once a frame and only when its text changed (no re-render per mouse move)
    let want = '', frame = 0
    ch.subscribeCrosshairMove((p) => {
      const c = p.seriesData.get(candle.current!) as { open: number; high: number; low: number; close: number } | undefined
      const l = p.seriesData.get(line.current!) as { value: number } | undefined
      want = c && 'open' in c ? `O ${n2(c.open)}  H ${n2(c.high)}  L ${n2(c.low)}  C ${n2(c.close)}` : l ? `Close ${n2(l.value)}` : ''
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; setOhlc((cur) => (cur === want ? cur : want)) })
    })
    chart.current = ch
    lvLine.current = []; lvCandle.current = []
    live.current = null; liveFor.current = ''; marks.current = ''; timeVis.current = null
    fitted.current = false
    const detach = attachChartFocus(host.current, ch, setFocused)
    return () => { if (frame) cancelAnimationFrame(frame); detach(); setFocused(false); ch.remove(); chart.current = null }
  }, [themeTick])

  // data, markers, levels
  useEffect(() => {
    const ch = chart.current, ls = line.current, cs = candle.current
    if (!ch || !ls || !cs) return
    // Another instrument on the same chart (the tabs keep this component): fit it afresh. Before, it kept the last instrument's view: once the
    // chart had been dragged up / down (a finger on the iPad, or the price axis) its price axis stays where it was left, e.g. around BANKNIFTY's
    // 59,000, and GOLDTEN at 1,41,000 was off-screen: a blank chart until it was moved by hand (11 Nov 2026).
    const key = `${snap.instrument.id}|${snap.instrument.trading_symbol}`
    if (shown.current !== key) {
      shown.current = key
      fitted.current = false
      ch.priceScale('right').applyOptions({ autoScale: true })
    }
    // intraday candles (the 15-minute view): show the time of day on the axis, not only the date
    const c0 = snap.candles
    const tv = c0.length > 1 && c0[c0.length - 1].time - c0[c0.length - 2].time < 86400
    if (timeVis.current !== tv) { timeVis.current = tv; ch.timeScale().applyOptions({ timeVisible: tv }) }
    // the candles (and the close line): only what changed moves; another instrument, contract or timeframe is set afresh
    const lk = `${key}|${step}`
    if (!live.current || liveFor.current !== lk) {
      live.current = new LiveCandles(bothTargets(closeTarget(ls), candleTarget(cs)), step, sessionOf(snap.instrument.exch_seg), step >= 86400 ? 'never' : 'always')
      liveFor.current = lk
    }
    live.current.set(c0)

    // only trades, the roll and the System Points the rules use now (the latest TOP and the latest BOTTOM); other events live in the tables
    const pts = snap.system_points ?? []
    const last = (k: 'TOP' | 'BOTTOM') => pts.filter((p) => p.kind === k).slice(-1)
    const sp: SeriesMarker<Time>[] = [...last('TOP'), ...last('BOTTOM')].map((p) => ({
      time: p.time as UTCTimestamp, position: p.kind === 'TOP' ? 'aboveBar' : 'belowBar', shape: 'circle', size: 0.6, color: cssVar('--warning'), text: `${p.kind === 'TOP' ? 'TOP' : 'BOTTOM'} ${num(p.price)}`,
    }))
    const trades: SeriesMarker<Time>[] = snap.markers
      .filter((m) => /^(BUY|SELL) |^ROLL [A-Z]{3}→/.test(m.text))
      .map((m) => ({ time: m.time as UTCTimestamp, position: m.position, shape: m.shape as SeriesMarker<Time>['shape'], color: m.color, text: m.text.replace(/\.\d+$/, '') }))
    const markers = [...trades, ...sp].sort((a, b) => (a.time as number) - (b.time as number))
    const mk = kind + JSON.stringify(markers)
    if (marks.current !== mk) {
      marks.current = mk
      ls.setMarkers(kind === 'line' ? markers : [])
      cs.setMarkers(kind === 'candle' ? markers : [])
    }

    const p = snap.position
    const want: Level[] = []
    if (p) {
      const loss = Math.abs(p.entry_price - p.active_stop) * (snap.pnl_per_point ?? pnlUnits(snap.instrument))   // MCX gold: lots x point value, not the quantity
      const worse = p.direction === 'BUY' ? p.active_stop < p.entry_price : p.active_stop > p.entry_price
      want.push({ price: p.entry_price, color: cssVar('--success'), title: `ENTRY ${p.direction} ${num(p.entry_price)}` },
        { price: p.active_stop, color: cssVar('--danger'), title: worse ? `STOP ${num(p.active_stop)} · loss ${money(loss)}` : `STOP ${num(p.active_stop)} · locks +${money(loss)}` })
    }
    lvLine.current = syncLevels(ls, lvLine.current, want)
    lvCandle.current = syncLevels(cs, lvCandle.current, want)
    if (!fitted.current && snap.candles.length) {
      ch.timeScale().setVisibleLogicalRange({ from: Math.max(0, snap.candles.length - 45), to: snap.candles.length + 6 })
      fitted.current = true
    }
  }, [snap, kind, themeTick, step])

  useEffect(() => {
    line.current?.applyOptions({ visible: kind === 'line' })
    candle.current?.applyOptions({ visible: kind === 'candle' })
  }, [kind, themeTick])

  // a price pushed by the stream moves the forming (last) candle between snapshots: its close follows the price, its high / low only widen.
  // Only the candle of the tick's own time moves (exchange time, inside the session): an older day's candle never takes today's price
  // (19 Nov 2026: 18 Nov showed today's price); on 15-minute candles the next candle starts at its first tick, on daily ones the snapshot brings it
  useEffect(() => {
    if (liveLtp == null || liveTs == null) return
    live.current?.tick(liveLtp, liveTs)
  }, [liveLtp, liveTs])

  useEffect(() => {
    if (!fitSignal || !chart.current) return
    chart.current.priceScale('right').applyOptions({ autoScale: true })                // Fit also undoes a price axis dragged by hand
    chart.current.timeScale().setVisibleLogicalRange({ from: Math.max(0, snap.candles.length - 45), to: snap.candles.length + 6 })
  }, [fitSignal]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className={'chartbox' + (focused ? ' focused' : '')}>
      <div ref={host} className="chartcanvas" />
      {ohlc && <div className="ohlc num">{ohlc}</div>}
      <div className="charthint" aria-live="polite">{focused ? 'Chart selected: the wheel zooms and moves the chart · click outside or Esc to scroll the page' : 'Click the chart to zoom with the wheel · Ctrl + wheel zooms any time'}</div>
    </div>
  )
}
