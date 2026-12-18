import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'

interface Call { symbol: string; strike: number; expiry: string; ltp: number }
interface Plan { t: string; high: number; low: number; risk_pts: number; lots: number; qty: number; risk_rs: number; budget: number
  premium: number | null; premium_rs: number | null; target: number; cash_capped: boolean; call?: Call }
interface Pos { entered: string; symbol: string; strike: number; expiry: string; entry: number; nifty_entry: number; stop: number; target: number
  lots: number; qty: number; risk_rs: number; premium_rs: number; ltp: number | null; nifty: number | null; open_pnl: number | null; exit_due?: string }
interface Trade { id: string; entered: string; exited: string; symbol: string; entry: number; exit: number; nifty_entry: number; nifty_exit: number | null
  lots: number; qty: number; why: string; pnl: number }
interface Data { enabled: boolean; capital: number; risk_pct: number; lot_size: number; nifty: number | null; greens: number; setup: Plan | null
  position: Pos | null; trades: Trade[]; booked: number; wins: number; count: number; signal_log: { t: string; msg: string }[]; log: { t: string; msg: string }[]
  rules: { min_greens: number; rr: number; last_entry: string; exit_at: string; delta: number } }

interface Candle { time: number; open: number; high: number; low: number; close: number }
interface ChartData { call: { symbol: string; strike: number; expiry: string } | null; candles: Candle[]; entry: number | null; ltp?: number | null; held?: boolean
  source?: 'sahi' | 'ticks'; sahi_note?: string }

/** The ATM call's candles (the open call while a trade is held), 1 or 3 minutes, from the live ticks; the buy price as a line. */
function CallChart() {
  const [tf, setTf] = useState<1 | 3>(3)
  const [src, setSrc] = useState<'sahi' | 'ticks'>('sahi')
  const q = useQuery({ queryKey: ['one-red-chart', tf, src], queryFn: () => get<ChartData>(`/api/one-red/chart?tf=${tf}&source=${src}`),
    refetchInterval: src === 'sahi' ? 15_000 : 3_000, retry: 1 })
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const line = useRef<IPriceLine | null>(null)
  const key = useRef('')
  const d = q.data

  useEffect(() => {
    const el = host.current
    if (!el) return
    const css = getComputedStyle(document.documentElement)
    const v = (n: string, f: string) => css.getPropertyValue(n).trim() || f
    const border = v('--border', '#dfe4ec'), muted = v('--text-muted', '#66748a'), up = v('--success', '#0a8a58'), down = v('--danger', '#d02d3c')
    const c = createChart(el, { autoSize: true, layout: { background: { color: 'transparent' }, textColor: muted, fontSize: 11, attributionLogo: false },
      crosshair: { mode: 0 }, grid: { vertLines: { color: border }, horzLines: { color: border } }, rightPriceScale: { borderColor: border, minimumWidth: 70 },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false, rightOffset: 4 } })
    series.current = c.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false })
    chart.current = c
    key.current = ''
    return () => { c.remove(); chart.current = null; series.current = null; line.current = null }
  }, [tf])

  useEffect(() => {
    const s = series.current
    if (!s || !d) return
    s.setData(d.candles.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    const k = `${d.call?.symbol}|${tf}|${src}`
    if (k !== key.current) { key.current = k; chart.current?.timeScale().fitContent() }
    if (line.current) { s.removePriceLine(line.current); line.current = null }
    if (d.entry != null) line.current = s.createPriceLine({ price: d.entry, color: '#2563eb', lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: 'bought' })
  }, [d, tf, src])

  return (
    <div className="card">
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
        <h3 style={{ margin: 0 }}>{d?.call ? `${d.held ? 'Open call' : 'ATM call'} · ${d.call.symbol}` : 'ATM call'}{d?.ltp != null ? ` · ${d.ltp.toFixed(2)}` : ''}</h3>
        <div className="row" style={{ gap: 6 }}>
          {([1, 3] as const).map((x) => <button key={x} className={tf === x ? 'btn primary' : 'btn'} onClick={() => setTf(x)}>{x} min</button>)}
          {(['sahi', 'ticks'] as const).map((x) => <button key={x} className={src === x ? 'btn primary' : 'btn'} onClick={() => setSrc(x)}>{x === 'sahi' ? 'Sahi API' : 'Live ticks'}</button>)}
        </div>
      </div>
      {d && !d.call && <p className="sub">The ATM call appears once NIFTY's option chain is live (market hours).</p>}
      <div ref={host} style={{ height: 320, marginTop: 8 }} />
      <div className="sub">{d?.source === 'sahi' ? 'Candles from Sahi\'s market-data API (the whole day, refreshed every 15 s).'
        : 'Candles from the live ticks since the call was subscribed (after an app restart, from the restart).'}{d?.sahi_note ? ` ${d.sahi_note}.` : ''}</div>
    </div>
  )
}

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')

/** One Red (owner, 18 Dec 2026): NIFTY 3-minute "2+ greens then one red" setups, BUY the NIFTY ATM call above the red high.
 * Lots = risk% of the capital / (ATM delta x stop points x lot), shown the moment a setup forms. PAPER only. */
export default function OneRedPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['one-red'], queryFn: () => get<Data>('/api/one-red'), refetchInterval: 3_000, retry: false })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post('/api/one-red/settings', b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['one-red'] }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>One Red</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const s = d.setup, p = d.position

  return (
    <div className="page">
      <div className="card" style={{ borderLeft: '4px solid var(--danger)' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>One Red · NIFTY ATM Call · PAPER</h2>
            <div className="sub">3-min NIFTY: {d.rules.min_greens}+ green candles, then one red → BUY the ATM call when NIFTY trades above the red high ·
              stop = red low · target 1:{d.rules.rr} · a second red before the entry cancels · no entry after {d.rules.last_entry}, exit {d.rules.exit_at} ·
              lots = {d.risk_pct}% of capital ÷ ({d.rules.delta} × stop points × lot)</div>
          </div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">NIFTY</div><b style={{ fontSize: 20 }}>{num(d.nifty)}</b></div>
          <div><div className="sub">Booked (paper)</div><b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b></div>
          <div><div className="sub">Trades / wins</div><b>{d.count} / {d.wins}</b></div>
          <div><div className="sub">Green run now</div><b>{d.greens}</b></div>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div>
            <div className="sub">Capital (risk per trade {rs(d.capital * d.risk_pct / 100)})</div>
            <div className="row" style={{ gap: 6 }}>
              <input className="input" style={{ width: 130 }} placeholder={String(d.capital)} value={cap} onChange={(e) => setCap(e.target.value.replace(/[^0-9]/g, ''))} />
              <input className="input" style={{ width: 70 }} placeholder={`${d.risk_pct}%`} value={risk} onChange={(e) => setRisk(e.target.value.replace(/[^0-9.]/g, ''))} />
              <button className="btn" disabled={(!cap && !risk) || settings.isPending}
                onClick={() => { settings.mutate({ ...(cap ? { capital: Number(cap) } : {}), ...(risk ? { risk_pct: Number(risk) } : {}) }); setCap(''); setRisk('') }}>Save</button>
            </div>
          </div>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Setup now</h3>
        {!s ? <p className="sub">No setup: waiting for {d.rules.min_greens}+ green 3-minute candles followed by one red.</p> : (
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Red candle</div><b>{s.t.slice(11)}</b></div>
            <div><div className="sub">BUY above (NIFTY)</div><b style={{ color: 'var(--success)' }}>{num(s.high)}</b></div>
            <div><div className="sub">Stop (NIFTY)</div><b style={{ color: 'var(--danger)' }}>{num(s.low)}</b></div>
            <div><div className="sub">Target (NIFTY)</div><b>{num(s.target)}</b></div>
            <div><div className="sub">Stop points</div><b>{num(s.risk_pts)}</b></div>
            <div><div className="sub">ATM call</div><b>{s.call ? `${s.call.symbol} @ ${num(s.call.ltp)}` : '–'}</b></div>
            <div><div className="sub">Lots (qty)</div><b style={{ fontSize: 20 }}>{s.lots} ({s.qty})</b></div>
            <div><div className="sub">Risk at stop</div><b>{rs(s.risk_rs)} of {rs(s.budget)}</b></div>
            <div><div className="sub">Premium used</div><b>{rs(s.premium_rs)}{s.premium_rs ? ` (${((s.premium_rs / d.capital) * 100).toFixed(1)}%)` : ''}</b></div>
            {s.cash_capped && <div className="sub" style={{ color: 'var(--danger)' }}>Lots cut to what the capital pays for</div>}
          </div>
        )}
      </div>

      <CallChart />

      {p && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trade (paper)</h3>
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Call</div><b>{p.symbol}</b></div>
            <div><div className="sub">Bought</div><b>{p.entered.slice(11, 16)} @ {num(p.entry)}</b></div>
            <div><div className="sub">Now</div><b>{num(p.ltp)}</b></div>
            <div><div className="sub">Lots (qty)</div><b>{p.lots} ({p.qty})</b></div>
            <div><div className="sub">Premium</div><b>{rs(p.premium_rs)}</b></div>
            <div><div className="sub">NIFTY entry / now</div><b>{num(p.nifty_entry)} / {num(p.nifty)}</b></div>
            <div><div className="sub">Stop / target (NIFTY)</div><b>{num(p.stop)} / {num(p.target)}</b></div>
            <div><div className="sub">Open P&amp;L</div><b style={{ fontSize: 20, color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
            {p.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({p.exit_due}) waits for a call price</div>}
          </div>
        </div>
      )}

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Trades</h3>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead><tr><th>Day</th><th>Call</th><th>In</th><th>Out</th><th>Lots</th><th>NIFTY in → out</th><th>Exit</th><th>P&amp;L</th></tr></thead>
              <tbody>{d.trades.map((t) => (
                <tr key={t.id}><td>{t.entered.slice(0, 16)}</td><td>{t.symbol}</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td><td>{t.lots}</td>
                  <td>{num(t.nifty_entry)} → {num(t.nifty_exit)}</td><td>{t.why}</td><td style={{ color: tone(t.pnl) }}>{rs(t.pnl)}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Log</h3>
        {[...d.log.map((x) => ({ ...x, me: true })), ...d.signal_log.map((x) => ({ ...x, me: false }))]
          .sort((a, b) => (a.t < b.t ? 1 : -1)).slice(0, 80)
          .map((x, i) => <div key={i} className="sub" style={{ fontWeight: x.me ? 600 : 400 }}>{x.t.slice(5, 16)} · {x.msg}</div>)}
      </div>
    </div>
  )
}
