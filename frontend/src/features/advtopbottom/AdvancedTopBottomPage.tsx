import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type BusinessDay, type IChartApi, type SeriesMarker, type Time } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'

interface Candle { date: string; open: number; close: number }
interface Swing { kind: 'TOP' | 'BOTTOM'; date: string; confirmed_date: string; price: number }
interface Position { direction: 'BUY' | 'SELL'; entry_date: string; entry_price: number; system_point: number; active_stop: number; pnl_points: number; pnl_rupees?: number | null }
interface TradeRow { direction: 'BUY' | 'SELL'; entry_date: string; entry_price: number; exit_date: string | null; exit_price: number | null; exit_reason: string | null; pnl_points: number | null; pnl_rupees?: number | null; open: boolean }
interface StockView {
  symbol: string; instrument_class?: string; lot_size?: number; candles?: Candle[]; swings?: Swing[]; latest_top?: number | null; latest_bottom?: number | null
  position?: Position | null; trades?: TradeRow[]; last_close?: number | null; error?: string
}
interface AdvData { stocks: StockView[]; symbols: string[]; universe?: string[]; indices?: string[]; log: { at: string; msg: string }[]; rules: { breakeven_pct: number; index_breakeven_pct?: number; max_stocks: number; swing_bars: number } }

const fmt = (v: number | null | undefined, d = 2) => (v == null ? '–' : v.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }))
const pts = (v: number | null | undefined) => (v == null ? '–' : `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(2)} pts`)
const rs = (v: number | null | undefined) => (v == null ? '–' : `${v < 0 ? '−' : '+'}₹${Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`)
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const bday = (iso: string): BusinessDay => { const [y, m, d] = iso.slice(0, 10).split('-').map(Number); return { year: y, month: m, day: d } }

/** Heikin-Ashi bodies (no wicks) + the HA-close line, with the confirmed tops / bottoms marked. */
function HAChart({ candles, swings }: { candles: Candle[]; swings: Swing[] }) {
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!host.current || !candles.length) return
    const chart: IChartApi = createChart(host.current, {
      height: 260, autoSize: true,
      layout: { background: { color: 'transparent' }, textColor: 'rgba(120,130,150,.9)', fontSize: 11 },
      rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false },
      grid: { horzLines: { color: 'rgba(130,140,160,.10)' }, vertLines: { visible: false } },
      handleScroll: true, handleScale: true,
    })
    // bodies only: high = max(open,close), low = min(open,close) -> the candle has no wick
    const cs = chart.addCandlestickSeries({ upColor: '#16a34a', downColor: '#dc2626', borderUpColor: '#16a34a', borderDownColor: '#dc2626', wickUpColor: 'rgba(0,0,0,0)', wickDownColor: 'rgba(0,0,0,0)' })
    cs.setData(candles.map((c) => ({ time: bday(c.date), open: c.open, high: Math.max(c.open, c.close), low: Math.min(c.open, c.close), close: c.close })))
    const ln = chart.addLineSeries({ color: 'rgba(80,110,230,.9)', lineWidth: 1, priceLineVisible: false, lastValueVisible: false })
    ln.setData(candles.map((c) => ({ time: bday(c.date), value: c.close })))
    if (swings.length) {
      const markers: SeriesMarker<Time>[] = swings.map((w) => ({
        time: bday(w.date), position: w.kind === 'TOP' ? 'aboveBar' : 'belowBar',
        color: w.kind === 'TOP' ? '#dc2626' : '#16a34a', shape: w.kind === 'TOP' ? 'arrowDown' : 'arrowUp', text: w.kind === 'TOP' ? 'T' : 'B',
      }))
      cs.setMarkers(markers)
    }
    const n = candles.length
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 140), to: n + 1 })  // recent ~6 months, distinct candles (scroll back for history)
    return () => chart.remove()
  }, [candles, swings])
  return <div ref={host} style={{ width: '100%', height: 260 }} />
}

function StockCard({ s, onRemove, removing }: { s: StockView; onRemove: (sym: string) => void; removing: boolean }) {
  const p = s.position
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <div className="row" style={{ alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <b style={{ fontSize: 18 }}>{s.symbol}</b>
          {s.instrument_class === 'INDEX' && <span className="pill" style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}>index</span>}
          {!!s.lot_size && <span className="sub">1 lot × {s.lot_size}</span>}
          {s.error ? <span className="sub" style={{ color: 'var(--danger)' }}>{s.error}</span>
            : p ? <span className="pill" style={{ color: p.direction === 'BUY' ? 'var(--success)' : 'var(--danger)' }}>{p.direction}</span>
              : <span className="sub">flat</span>}
        </div>
        <button className="btn" title={`Remove ${s.symbol}`} disabled={removing}
          onClick={() => onRemove(s.symbol)} style={{ color: 'var(--danger)' }}>Remove</button>
      </div>

      {!s.error && (
        <>
          <div className="row" style={{ gap: 20, marginTop: 8, flexWrap: 'wrap' }}>
            <div><div className="sub">HA close (line)</div><b>{fmt(s.last_close)}</b></div>
            <div><div className="sub">Latest top</div><b style={{ color: 'var(--danger)' }}>{fmt(s.latest_top)}</b></div>
            <div><div className="sub">Latest bottom</div><b style={{ color: 'var(--success)' }}>{fmt(s.latest_bottom)}</b></div>
            {p && <>
              <div><div className="sub">Entry</div><b>{fmt(p.entry_price)}</b><div className="sub">{p.entry_date.slice(0, 10)}</div></div>
              <div><div className="sub">Trailing stop</div><b>{fmt(p.active_stop)}</b></div>
              <div><div className="sub">Open P&L (1 lot)</div><b style={{ color: tone(p.pnl_points) }}>{p.pnl_rupees != null ? rs(p.pnl_rupees) : pts(p.pnl_points)}</b>{p.pnl_rupees != null && <div className="sub">{pts(p.pnl_points)}</div>}</div>
            </>}
          </div>

          {s.candles && s.candles.length ? <HAChart candles={s.candles} swings={s.swings ?? []} />
            : <p className="sub" style={{ marginTop: 10 }}>No daily candles yet.</p>}

          {!!(s.trades && s.trades.length) && (
            <table className="table" style={{ marginTop: 8 }}>
              <thead><tr><th>Dir</th><th>Entry</th><th>Exit</th><th>Reason</th><th>P&L (1 lot)</th></tr></thead>
              <tbody>
                {s.trades.slice(0, 8).map((t, i) => (
                  <tr key={i}>
                    <td style={{ color: t.direction === 'BUY' ? 'var(--success)' : 'var(--danger)' }}>{t.direction}</td>
                    <td>{fmt(t.entry_price)}<div className="sub">{t.entry_date.slice(0, 10)}</div></td>
                    <td>{t.open ? <span className="sub">open</span> : <>{fmt(t.exit_price)}<div className="sub">{t.exit_date?.slice(0, 10)}</div></>}</td>
                    <td className="sub">{(t.exit_reason ?? '').replace(/_/g, ' ').toLowerCase() || '–'}</td>
                    <td style={{ color: tone(t.pnl_points) }}>{t.pnl_points == null ? '–' : (t.pnl_rupees != null ? <>{rs(t.pnl_rupees)}<div className="sub">{pts(t.pnl_points)}</div></> : pts(t.pnl_points))}</td>
                  </tr>))}
              </tbody>
            </table>)}
        </>)}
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

  if (q.isError) return <div className="page"><div className="card"><h2>Advanced Top Bottom</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!q.data) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const d = q.data
  const pick = (sym: string) => { add.mutate(sym); setTyped(''); setFocused(false) }
  const submit = () => { const s = typed.trim(); if (s) pick(s) }
  const q2 = typed.trim().toUpperCase()
  const matches = q2
    ? (d.universe ?? []).filter((s) => s.includes(q2) && !d.symbols.includes(s))
      .sort((a, b) => (a.startsWith(q2) ? 0 : 1) - (b.startsWith(q2) ? 0 : 1) || a.localeCompare(b)).slice(0, 10)
    : []

  return (
    <div className="page">
      <div className="card" style={{ borderLeft: '4px solid var(--accent)' }}>
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start', gap: 12, flexWrap: 'wrap' }}>
          <div>
            <h2 style={{ margin: 0 }}>Advanced Top Bottom <span className="sub" style={{ fontWeight: 400 }}>· PAPER</span></h2>
            <div className="sub" style={{ marginTop: 4, maxWidth: 680 }}>
              The Top Bottom system on a <b>Heikin-Ashi</b> line: the line is <b>MA 1 of the HA close</b> (the HA close
              itself). Tops, bottoms, entries, the trailing stop and the reverse all work exactly as Top Bottom, on that
              line. Pick your own F&amp;O stocks and indices; each is sized at <b>one lot</b>, end-of-day and paper only.
            </div>
          </div>
          <div className="row" style={{ gap: 6, alignItems: 'flex-start' }}>
            <div style={{ position: 'relative' }}>
              <input value={typed} onChange={(e) => setTyped(e.target.value.toUpperCase())}
                onFocus={() => setFocused(true)} onBlur={() => window.setTimeout(() => setFocused(false), 150)}
                onKeyDown={(e) => { if (e.key === 'Enter') submit() }} placeholder="Add a stock or index" autoComplete="off"
                style={{ padding: '8px 10px', borderRadius: 8, border: '1px solid var(--border)', minWidth: 220 }} />
              {focused && matches.length > 0 && (
                <div role="listbox" style={{ position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 30, marginTop: 4, maxHeight: 300, overflowY: 'auto',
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
        : d.stocks.map((s) => <StockCard key={s.symbol} s={s} onRemove={(sym) => remove.mutate(sym)} removing={remove.isPending} />)}
    </div>)
}
