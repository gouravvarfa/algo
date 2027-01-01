import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type BusinessDay, type SeriesMarker, type Time } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'
import { PAGE_FRIENDLY_CHART, attachChartFocus } from '../../lib/chartScroll'
import { cssVar } from '../../lib/theme'
import { n2 } from '../../lib/format'
import '../topbottom/topbottom.css'
import './advtopbottom.css'

interface Candle { date: string; open: number; high: number; low: number; close: number }
interface Swing { kind: 'TOP' | 'BOTTOM'; date: string; confirmed_date: string; price: number }
interface Position { direction: 'BUY' | 'SELL'; entry_date: string; entry_price: number; system_point: number; initial_sl?: number; active_stop: number; breakeven_armed?: boolean; pnl_points: number; pnl_rupees?: number | null }
interface TradeRow { direction: 'BUY' | 'SELL'; entry_date: string; entry_price: number; exit_date: string | null; exit_price: number | null; exit_reason: string | null; pnl_points: number | null; pnl_rupees?: number | null; open: boolean }
interface StockView {
  symbol: string; instrument_class?: string; lot_size?: number; contract?: string | null; expiry?: string | null; candles?: Candle[]; swings?: Swing[]; latest_top?: number | null; latest_bottom?: number | null
  position?: Position | null; trades?: TradeRow[]; last_close?: number | null; error?: string; stale?: boolean
}
interface AdvData { stocks: StockView[]; symbols: string[]; universe?: string[]; indices?: string[]; log: { at: string; msg: string }[]; rules: { breakeven_pct: number; index_breakeven_pct?: number; max_stocks: number; swing_bars: number } }

const fmt = (v: number | null | undefined, d = 2) => (v == null ? '–' : v.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }))
const pts = (v: number | null | undefined) => (v == null ? '–' : `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(2)} pts`)
const rs = (v: number | null | undefined) => (v == null ? '–' : `${v < 0 ? '−' : '+'}₹${Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`)
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const bday = (iso: string): BusinessDay => { const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return { year: y, month: m, day: d } }

/** The Advanced Top Bottom chart, in the Top Bottom style: Heikin-Ashi candles (with wicks) + the moving-average line
 * (MA 1 of the HA close), BUY / SELL arrows, the latest TOP and BOTTOM, and — for an open position — a green entry line
 * and a red stop line (with the one-lot rupee loss). Click it to zoom; it is rebuilt only when its data or the theme changes. */
function HAChart({ s }: { s: StockView }) {
  const host = useRef<HTMLDivElement>(null)
  const [focused, setFocused] = useState(false)
  const [ohlc, setOhlc] = useState('')
  const [themeTick, setThemeTick] = useState(0)
  useEffect(() => {
    const on = () => setThemeTick((t) => t + 1)
    window.addEventListener('themechange', on)
    return () => window.removeEventListener('themechange', on)
  }, [])

  const candles = s.candles ?? []
  const trades = s.trades ?? []
  const swings = s.swings ?? []
  const lastTop = [...swings].reverse().find((w) => w.kind === 'TOP')
  const lastBot = [...swings].reverse().find((w) => w.kind === 'BOTTOM')
  const p = s.position
  // rebuild only when something the chart draws actually changes (not on every 60s refetch of identical data)
  const sig = JSON.stringify([candles.length, candles[candles.length - 1]?.date, s.lot_size,
    p && [p.direction, p.entry_price, p.active_stop], trades.map((t) => [t.entry_date, t.direction, Math.round(t.entry_price)]),
    lastTop && [lastTop.date, lastTop.price], lastBot && [lastBot.date, lastBot.price]])

  useEffect(() => {
    if (!host.current || !candles.length) return
    const col = { bg: cssVar('--bg-surface'), text: cssVar('--text-secondary'), grid: cssVar('--border'),
      up: cssVar('--success'), down: cssVar('--danger'), accent: cssVar('--accent'), warn: cssVar('--warning') }
    const chart = createChart(host.current, {
      ...PAGE_FRIENDLY_CHART, autoSize: true,
      layout: { background: { color: col.bg }, textColor: col.text, fontFamily: cssVar('--font-sans'), fontSize: 11 },
      grid: { vertLines: { color: col.grid }, horzLines: { color: col.grid } },
      crosshair: { mode: 0 },
      timeScale: { timeVisible: false, borderColor: col.grid, rightOffset: 6 },
      rightPriceScale: { borderColor: col.grid, scaleMargins: { top: 0.12, bottom: 0.12 } },
      localization: { priceFormatter: (v: number) => v.toLocaleString('en-IN', { maximumFractionDigits: 0 }) },
    })
    const cs = chart.addCandlestickSeries({ upColor: col.up, downColor: col.down, borderUpColor: col.up, borderDownColor: col.down, wickUpColor: col.up, wickDownColor: col.down, priceLineVisible: false, lastValueVisible: false })
    cs.setData(candles.map((c) => ({ time: bday(c.date), open: c.open, high: c.high, low: c.low, close: c.close })))
    const ln = chart.addLineSeries({ color: col.accent, lineWidth: 2, priceLineVisible: true, priceLineStyle: 2, lastValueVisible: true })
    ln.setData(candles.map((c) => ({ time: bday(c.date), value: c.close })))

    const marks: { iso: string; m: SeriesMarker<Time> }[] = []
    for (const t of trades) marks.push({ iso: t.entry_date.slice(0, 10), m: {
      time: bday(t.entry_date), position: t.direction === 'BUY' ? 'belowBar' : 'aboveBar',
      color: t.direction === 'BUY' ? col.up : col.down, shape: t.direction === 'BUY' ? 'arrowUp' : 'arrowDown',
      text: `${t.direction} ${Math.round(t.entry_price)}` } })
    for (const w of [lastTop, lastBot]) if (w) marks.push({ iso: w.date.slice(0, 10), m: {
      time: bday(w.date), position: w.kind === 'TOP' ? 'aboveBar' : 'belowBar', shape: 'circle', size: 0.6,
      color: col.warn, text: `${w.kind} ${Math.round(w.price)}` } })
    marks.sort((a, b) => (a.iso < b.iso ? -1 : a.iso > b.iso ? 1 : 0))
    cs.setMarkers(marks.map((x) => x.m))

    if (p) {
      ln.createPriceLine({ price: p.entry_price, color: col.up, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: `ENTRY ${p.direction} ${Math.round(p.entry_price)}` })
      const worse = p.direction === 'BUY' ? p.active_stop < p.entry_price : p.active_stop > p.entry_price
      const amt = Math.abs(p.entry_price - p.active_stop) * (s.lot_size ?? 0)
      const tail = s.lot_size ? ` · ${worse ? 'loss ' : 'locks +'}₹${Math.round(amt).toLocaleString('en-IN')}` : ''
      ln.createPriceLine({ price: p.active_stop, color: col.down, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: `STOP ${Math.round(p.active_stop)}${tail}` })
    }

    let want = '', frame = 0
    chart.subscribeCrosshairMove((pp) => {
      const cd = pp.seriesData.get(cs) as { open: number; high: number; low: number; close: number } | undefined
      want = cd && 'open' in cd ? `O ${n2(cd.open)}  H ${n2(cd.high)}  L ${n2(cd.low)}  C ${n2(cd.close)}` : ''
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; setOhlc((cur) => (cur === want ? cur : want)) })
    })

    const n = candles.length
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 55), to: n + 4 })   // open on the recent ~2-3 months; scroll back for the rest
    const detach = attachChartFocus(host.current, chart, setFocused)
    return () => { if (frame) cancelAnimationFrame(frame); detach(); chart.remove() }
  }, [sig, themeTick])   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className={'adv-chartbox' + (focused ? ' focused' : '')}>
      <div ref={host} className="adv-chartcanvas" />
      {ohlc && <div className="adv-ohlc num">{ohlc}</div>}
      <div className="adv-charthint">{focused ? 'Chart selected: the wheel zooms · click outside or Esc to scroll the page' : 'Click to zoom with the wheel · Ctrl + wheel zooms any time'}</div>
    </div>
  )
}

/** One stock shown in the Top Bottom page's own layout: hero (direction + open P&L + stop bar + the futures contract),
 * a KPI row, the chart beside a Strategy-summary / Key-stats panel, then the trade legs. One instrument at a time, so
 * only one chart ever renders (the old all-cards-at-once page was heavy). */
function StockDashboard({ s, onRemove, removing }: { s: StockView; onRemove: (sym: string) => void; removing: boolean }) {
  const p = s.position
  const isIdx = s.instrument_class === 'INDEX'
  const bePct = isIdx ? 2 : 3
  const trades = s.trades ?? []
  const closed = trades.filter((t) => !t.open)
  const wins = closed.filter((t) => (t.pnl_points ?? 0) > 0)
  const netPts = closed.reduce((a, t) => a + (t.pnl_points ?? 0), 0)
  const netRs = closed.reduce((a, t) => a + (t.pnl_rupees ?? 0), 0)
  const winRate = closed.length ? (wins.length / closed.length) * 100 : null
  const heroTone = p ? (p.pnl_points >= 0 ? 'up' : 'down') : ''

  if (s.error) return (
    <section className="tbhero">
      <div className="hero-main">
        <div className="hero-top"><span className="eyebrow">Advanced Top Bottom · {s.symbol}</span></div>
        <p className="sub" style={{ color: 'var(--danger)' }}>{s.error}</p>
      </div>
      <div className="hero-side"><button className="btn" disabled={removing} onClick={() => onRemove(s.symbol)} style={{ color: 'var(--danger)' }}>Remove {s.symbol}</button></div>
    </section>)

  return (
    <>
      <section className={'tbhero' + (heroTone ? ' ' + heroTone : '')}>
        <div className="hero-main">
          <div className="hero-top">
            <span className="eyebrow">Advanced Top Bottom · Heikin-Ashi line · daily · PAPER</span>
            {isIdx && <span className="chip">index</span>}
            {s.stale && <span className="chip muted" title="Angel One throttled the live candles; showing the last-known view">last known · feed throttled</span>}
          </div>
          <div className="hero-pos">
            {p ? <span className={'dirpill ' + (p.direction === 'BUY' ? 'buy' : 'sell')}>{p.direction === 'BUY' ? '▲ LONG' : '▼ SHORT'}</span>
              : <span className="dirpill flat">FLAT</span>}
            <span className="hero-sym">{s.contract || s.symbol}</span>
            <span className="sub">1 lot{s.lot_size ? ` · ${s.lot_size} qty` : ''}</span>
          </div>
          <div className="hero-pnl">
            <span className="k">Open P&amp;L (1 lot)</span>
            <b style={{ color: p ? tone(p.pnl_points) : 'var(--text-muted)' }}>{p ? (p.pnl_rupees != null ? rs(p.pnl_rupees) : pts(p.pnl_points)) : '–'}</b>
            {p && <span className={'trend ' + (p.pnl_points >= 0 ? 'pos' : 'neg')}>{pts(p.pnl_points)}</span>}
          </div>
          {p ? <StopBar p={p} last={s.last_close} /> : <p className="sub">No open position — waiting for the next top / bottom break on the HA line.</p>}
        </div>
        <div className="hero-side">
          <div className="hero-q">
            <span className="k">{isIdx ? 'Index future' : 'Stock future'}</span>
            <b>{s.contract || s.symbol}</b>
            {s.expiry && <span className="num sub">exp {s.expiry}</span>}
          </div>
          <div className="hero-q"><span className="k">HA close</span><b className="num">{fmt(s.last_close)}</b></div>
          <button className="btn" disabled={removing} onClick={() => onRemove(s.symbol)} style={{ color: 'var(--danger)' }}>Remove {s.symbol}</button>
        </div>
      </section>

      <div className="tbkpis">
        <div className="stat"><div className="k">Entry</div><div className="v">{p ? fmt(p.entry_price) : '–'}</div><div className="s">{p ? p.entry_date.slice(0, 10) : 'flat'}</div></div>
        <div className="stat"><div className="k">Active stop</div><div className="v">{p ? fmt(p.active_stop) : '–'}</div><div className="s">{p ? (p.breakeven_armed ? `breakeven (${bePct}%)` : 'trailing') : ''}</div></div>
        <div className="stat"><div className="k">Latest top</div><div className="v">{fmt(s.latest_top)}</div><div className="s">confirmed swing</div></div>
        <div className="stat"><div className="k">Latest bottom</div><div className="v">{fmt(s.latest_bottom)}</div><div className="s">confirmed swing</div></div>
        <div className="stat"><div className="k">Closed · win</div><div className="v">{closed.length} · {winRate == null ? '–' : `${winRate.toFixed(0)}%`}</div><div className="s">all trades</div></div>
        <div className={'stat ' + (netRs >= 0 ? 'up' : 'down')}><div className="k">Net P&amp;L (1 lot)</div><div className="v">{s.lot_size ? rs(netRs) : pts(netPts)}</div><div className="s">{pts(netPts)}</div></div>
      </div>

      <div className="tbgrid">
        <div className="card chartcard">
          <div className="card-head">
            <h2>{s.symbol} · Heikin-Ashi · daily</h2>
            {!!s.lot_size && <span className="chip muted">1 lot · {s.lot_size} qty</span>}
          </div>
          <span className="legend">
            <i style={{ background: 'var(--accent)' }} />MA 1 of HA close
            <span>▲ BUY ▼ SELL</span>
            <span><i className="dash" style={{ color: 'var(--success)' }} />entry</span>
            <span><i className="dash" style={{ color: 'var(--danger)' }} />stop</span>
            <span style={{ color: 'var(--warning)' }}>● latest top / bottom</span>
          </span>
          {s.candles && s.candles.length ? <HAChart s={s} />
            : <p className="sub" style={{ padding: '0 16px 12px' }}>No daily candles yet.</p>}
          <p className="note">Heikin-Ashi candles (with wicks) and the moving-average line of the HA close. End-of-day; the rightmost bar is today's forming candle.</p>
        </div>

        <div className="side">
          <div className="card">
            <div className="card-head"><h2>Strategy summary</h2></div>
            <dl className="kv2">
              <dt>Strategy</dt><dd>Advanced Top Bottom</dd>
              <dt>Instrument</dt><dd>{s.symbol}{isIdx ? ' · index' : ''}</dd>
              <dt>Line</dt><dd>MA 1 of HA close</dd>
              <dt>Active contract</dt><dd>{s.contract || '–'}{s.expiry ? <><br /><span className="sub">exp {s.expiry}</span></> : null}</dd>
              <dt>Quantity</dt><dd>1 lot{s.lot_size ? ` · ${s.lot_size}` : ''}</dd>
              <dt>State</dt><dd style={{ color: p ? (p.direction === 'BUY' ? 'var(--success)' : 'var(--danger)') : undefined }}>{p ? p.direction : 'Flat'}</dd>
              <dt>Entry</dt><dd>{p ? <>{fmt(p.entry_price)}<br /><span className="sub">{p.entry_date.slice(0, 10)}</span></> : '–'}</dd>
              <dt>Initial SL</dt><dd>{p ? fmt(p.initial_sl) : '–'}</dd>
              <dt>Active stop</dt><dd>{p ? fmt(p.active_stop) : '–'}</dd>
              <dt>{bePct}% breakeven</dt><dd>{p ? (p.breakeven_armed ? 'reached' : 'not yet') : '–'}</dd>
            </dl>
          </div>
          <div className="card">
            <div className="card-head"><h2>Key stats</h2><span className="chip muted">all closed trades</span></div>
            <dl className="kv2">
              <dt>Closed trades</dt><dd>{closed.length}</dd>
              <dt>Win rate</dt><dd>{winRate == null ? '–' : `${winRate.toFixed(1)}%`}</dd>
              <dt>Net points</dt><dd style={{ color: tone(netPts) }}>{pts(netPts)}</dd>
              <dt>Net P&amp;L (1 lot)</dt><dd style={{ color: tone(netRs) }}>{s.lot_size ? rs(netRs) : '–'}</dd>
            </dl>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Recent trade legs</h2><span className="chip muted">latest first</span></div>
        {trades.length ? (
          <div className="scroll">
            <table className="table">
              <thead><tr><th>#</th><th>Side</th><th>Entry</th><th>Exit</th><th>Reason</th><th style={{ textAlign: 'right' }}>Points</th><th style={{ textAlign: 'right' }}>P&amp;L (1 lot)</th><th>Status</th></tr></thead>
              <tbody>
                {trades.map((t, i) => (
                  <tr key={i}>
                    <td className="sub">{i + 1}</td>
                    <td style={{ color: t.direction === 'BUY' ? 'var(--success)' : 'var(--danger)', fontWeight: 600 }}>{t.direction}</td>
                    <td>{fmt(t.entry_price)}<div className="sub">{t.entry_date.slice(0, 10)}</div></td>
                    <td>{t.open ? <span className="sub">open</span> : <>{fmt(t.exit_price)}<div className="sub">{t.exit_date?.slice(0, 10)}</div></>}</td>
                    <td className="sub">{(t.exit_reason ?? '').replace(/_/g, ' ').toLowerCase() || '–'}</td>
                    <td style={{ textAlign: 'right', color: tone(t.pnl_points) }}>{pts(t.pnl_points)}</td>
                    <td style={{ textAlign: 'right', color: tone(t.pnl_points) }}>{t.pnl_rupees != null ? rs(t.pnl_rupees) : '–'}</td>
                    <td>{t.open ? <span className="chip ok">open</span> : <span className="chip muted">closed</span>}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>
        ) : <p className="sub">No trades yet on this instrument.</p>}
      </div>
    </>)
}

/** The hero stop bar: where the live HA close sits between the entry and the stop. */
function StopBar({ p, last }: { p: Position; last?: number | null }) {
  const ltp = last ?? p.entry_price
  const lo = Math.min(p.entry_price, p.active_stop, ltp)
  const hi = Math.max(p.entry_price, p.active_stop, ltp)
  const span = hi - lo || 1
  const at = (v: number) => `${((v - lo) / span) * 100}%`
  return (
    <div className="stopbar">
      <div className="track">
        <i className="stop" style={{ left: at(p.active_stop) }} title={`stop ${fmt(p.active_stop)}`} />
        <i className="entry" style={{ left: at(p.entry_price) }} title={`entry ${fmt(p.entry_price)}`} />
        <i className="ltp" style={{ left: at(ltp) }} title={`HA close ${fmt(ltp)}`} />
      </div>
      <div className="legend2">
        <span><i style={{ background: 'var(--danger)' }} />stop {fmt(p.active_stop)}</span>
        <span><i style={{ background: 'var(--text-muted)' }} />entry {fmt(p.entry_price)}</span>
        <span><i style={{ background: 'var(--accent)' }} />now {fmt(ltp)}</span>
      </div>
    </div>)
}

export default function AdvancedTopBottomPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['adv-top-bottom'], queryFn: () => get<AdvData>('/api/adv-top-bottom'), refetchInterval: 60_000, retry: false })
  const add = useMutation({
    mutationFn: (symbol: string) => post('/api/adv-top-bottom/add', { symbol }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['adv-top-bottom'] }),
  })
  const remove = useMutation({
    mutationFn: (symbol: string) => post('/api/adv-top-bottom/remove', { symbol }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['adv-top-bottom'] }),
  })
  const [typed, setTyped] = useState('')
  const [focused, setFocused] = useState(false)
  const [sel, setSel] = useState<string>('')

  if (q.isError) return <div className="page tbpage"><div className="card"><h2>Advanced Top Bottom</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!q.data) return <div className="page tbpage"><div className="skeleton" style={{ height: 160 }} /></div>
  const d = q.data
  const pick = (sym: string) => { add.mutate(sym); setSel(sym); setTyped(''); setFocused(false) }
  const submit = () => { const s = typed.trim(); if (s) pick(s) }
  const q2 = typed.trim().toUpperCase()
  const matches = q2
    ? (d.universe ?? []).filter((s) => s.includes(q2) && !d.symbols.includes(s))
      .sort((a, b) => (a.startsWith(q2) ? 0 : 1) - (b.startsWith(q2) ? 0 : 1) || a.localeCompare(b)).slice(0, 10)
    : []
  const selected = d.stocks.find((s) => s.symbol === sel) ?? d.stocks[0]

  return (
    <div className="page tbpage">
      {/* header + add box: a high stacking context so the autocomplete paints OVER the tabs and dashboard below it */}
      <div className="card" style={{ borderLeft: '4px solid var(--accent)', position: 'relative', zIndex: 50 }}>
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <h2 style={{ margin: 0 }}>Advanced Top Bottom <span className="sub" style={{ fontWeight: 400 }}>· PAPER</span></h2>
            <div className="sub" style={{ marginTop: 4, maxWidth: 680 }}>
              The Top Bottom system on a <b>Heikin-Ashi</b> line (MA 1 of the HA close), on the <b>futures</b> contract, one
              lot each — end-of-day and paper only. Pick your own F&amp;O stocks and indices; pick one below to study it.
            </div>
          </div>
          <div className="row" style={{ gap: 6, alignItems: 'flex-start' }}>
            <div style={{ position: 'relative' }}>
              <input value={typed} onChange={(e) => setTyped(e.target.value.toUpperCase())}
                onFocus={() => setFocused(true)} onBlur={() => window.setTimeout(() => setFocused(false), 150)}
                onKeyDown={(e) => { if (e.key === 'Enter') submit() }} placeholder="Add a stock or index" autoComplete="off"
                style={{ padding: '8px 10px', borderRadius: 8, border: '1px solid var(--border)', minWidth: 220 }} />
              {focused && matches.length > 0 && (
                <div role="listbox" style={{ position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 60, marginTop: 4, maxHeight: 300, overflowY: 'auto',
                  background: 'var(--bg-surface)', border: '1px solid var(--border)', borderRadius: 8, boxShadow: '0 10px 30px rgba(0,0,0,.28)' }}>
                  {matches.map((s) => {
                    const i = s.indexOf(q2)
                    const isIdx = (d.indices ?? []).includes(s)
                    return (
                      <div key={s} role="option" aria-selected={false} title={`Add ${s}`}
                        onMouseDown={(e) => { e.preventDefault(); pick(s) }}
                        style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, padding: '8px 10px', cursor: 'pointer', fontSize: 14, whiteSpace: 'nowrap' }}
                        onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--bg-hover)')}
                        onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}>
                        <span>{i < 0 ? s : <>{s.slice(0, i)}<b>{s.slice(i, i + q2.length)}</b>{s.slice(i + q2.length)}</>}</span>
                        {isIdx && <span className="sub" style={{ fontSize: 11, color: 'var(--accent)' }}>index</span>}
                      </div>)
                  })}
                </div>)}
            </div>
            <button className="btn primary" disabled={add.isPending || !typed.trim()} onClick={submit}>Add</button>
          </div>
        </div>
        {add.data != null && !(add.data as { ok?: boolean }).ok && (
          <div className="sub" style={{ marginTop: 6, color: 'var(--danger)' }}>{(add.data as { message?: string }).message ?? 'could not add'}</div>
        )}
        <div className="sub" style={{ marginTop: 8 }}>Breakeven: stocks {d.rules.breakeven_pct}% · indices {d.rules.index_breakeven_pct ?? 2}% · one lot each (like Top Bottom) · up to {d.rules.max_stocks} names · your own list, nobody else's.</div>
      </div>

      {!d.symbols.length
        ? <div className="card"><p className="sub">No stocks yet. Add one above to see its Advanced Top Bottom line, position and trades.</p></div>
        : <>
          {d.stocks.length > 1 && (
            <div className="symtabs">
              {d.stocks.map((s) => (
                <button key={s.symbol} className={s.symbol === selected.symbol ? 'on' : ''} onClick={() => setSel(s.symbol)}>
                  {s.symbol}{s.position ? (s.position.direction === 'BUY' ? ' ▲' : ' ▼') : ''}
                </button>))}
            </div>)}
          {selected && <StockDashboard key={selected.symbol} s={selected} onRemove={(sym) => { remove.mutate(sym); setSel('') }} removing={remove.isPending} />}
        </>}
    </div>)
}
