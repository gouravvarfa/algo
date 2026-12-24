import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type AutoscaleInfo, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'
import { Countdown, Tag, type Candle, type Line } from '../onered/OneRedPage'

interface Plan { side: string; entry: number; stop: number; risk_pts: number; target: number; high_t: string | null; low_t: string | null }
interface Side { phase: 'low' | 'up' | 'wait' | null; low: number | null; high: number | null; low_t: string | null; high_t: string | null; plan: Plan | null }
interface Leg { t: string; lots: number; qty: number; exit: number; why: string; nifty: number | null; pnl: number }
interface Pos { side: string; symbol: string; entered: string; entry: number; lots: number; qty: number; book_lots: number; left: number; level: number
  stop: number; target: number; risk_pts: number; risk_rs: number; premium_rs: number; nifty_entry: number; ltp: number | null; open_pnl: number; legs: Leg[]
  exit_due: string | null }
interface Trade { id: string; entered: string; exited: string; side: string; symbol: string; entry: number; lots: number; qty: number; level: number; stop: number
  target: number; legs: Leg[]; why: string; booked: boolean; pnl: number; charges: number; slippage: number; net: number }
interface Note { t: string; msg: string }
interface Rules { tf: number; rsi: number; oversold: number; overbought: number; near: number; near_ob: number; rr: number; book_pct: number; delta: number
  last_entry: string; exit_at: string }
export interface RsiHaData { enabled: boolean; capital: number; risk_pct: number; nifty: number | null; rsi: number | null; sides: Record<'CE' | 'PE', Side>
  position: Pos | null; trades: Trade[]; count: number; wins: number; gross: number; net: number; charges: number; log: Note[]; notes: Note[]; rules: Rules }
interface ChartData { candles: Candle[]; rsi: { time: number; value: number }[]; lines: Line[]; ltp: number | null }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const why = (w: string) => (w === 'STOP' ? 'Stop-loss' : w === '15:15' ? '15:15 exit' : w === 'NEXT DAY' ? 'Next day' : w === '1:1.15' ? '1:1.15 (70%)' : w)

/** NIFTY 3-minute Heikin Ashi, bodies only (owner: "candel me wicks ko htadena"), with RSI(28) in its own pane under it, live. */
function HaChart({ d }: { d?: ChartData }) {
  const host = useRef<HTMLDivElement>(null)
  const rhost = useRef<HTMLDivElement>(null)
  const cs = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const rsr = useRef<ISeriesApi<'Line'> | null>(null)
  const charts = useRef<IChartApi[]>([])
  const pls = useRef<IPriceLine[]>([])
  const prices = useRef<number[]>([])
  const fitted = useRef(false)

  useEffect(() => {
    if (!host.current || !rhost.current) return
    const css = getComputedStyle(document.documentElement)
    const v = (n: string, f: string) => css.getPropertyValue(n).trim() || f
    const border = v('--border', '#dfe4ec'), muted = v('--text-muted', '#66748a'), up = v('--success', '#0a8a58'), down = v('--danger', '#d02d3c')
    const base = { autoSize: true, layout: { background: { color: 'transparent' }, textColor: muted, fontSize: 11, attributionLogo: false },
      crosshair: { mode: 0 }, grid: { vertLines: { color: border }, horzLines: { color: border } }, rightPriceScale: { borderColor: border, minimumWidth: 70 },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false, rightOffset: 4 } }
    const c = createChart(host.current, base)
    cs.current = c.addCandlestickSeries({ upColor: up, downColor: down, wickVisible: false, borderVisible: false,
      autoscaleInfoProvider: (b: () => AutoscaleInfo | null) => {
        const r = b(), ps = prices.current
        if (!r || !r.priceRange || !ps.length) return r
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...ps), maxValue: Math.max(r.priceRange.maxValue, ...ps) } }
      } })
    const rc = createChart(rhost.current, base)
    rsr.current = rc.addLineSeries({ color: '#7c3aed', lineWidth: 2, priceLineVisible: false,
      autoscaleInfoProvider: () => ({ priceRange: { minValue: 10, maxValue: 90 } }) })
    for (const [p, col, st] of [[70, down, 0], [30, up, 0], [68, down, 2], [32, up, 2], [50, muted, 1]] as const)
      rsr.current.createPriceLine({ price: p, color: col, lineWidth: 1, lineStyle: st, axisLabelVisible: p === 70 || p === 30, title: '' })
    // the two panes scroll together
    c.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (r) rc.timeScale().setVisibleLogicalRange(r) })
    charts.current = [c, rc]
    fitted.current = false
    return () => { c.remove(); rc.remove(); charts.current = []; cs.current = null; rsr.current = null; pls.current = [] }
  }, [])

  useEffect(() => {
    const s = cs.current, r = rsr.current
    if (!s || !r || !d) return
    s.setData(d.candles.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    r.setData(d.rsi.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    prices.current = d.lines.map((l) => l.price)
    pls.current.forEach((pl) => s.removePriceLine(pl))
    pls.current = d.lines.map((l) => s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: l.title }))
    if (!fitted.current && d.candles.length) {
      fitted.current = true
      const n = d.candles.length
      charts.current[0]?.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 110), to: n + 4 })
    }
  }, [d])

  return <><div ref={host} style={{ height: 420, marginTop: 8 }} /><div className="sub" style={{ margin: '6px 0 0' }}>RSI (28) · 30 / 70 · dashed: 32 / 68 ("near" counts)</div>
    <div ref={rhost} style={{ height: 170 }} /></>
}

function phaseText(side: 'CE' | 'PE', s: Side, r: Rules) {
  const call = side === 'CE'
  if (s.plan) return <>READY · BUY ATM {call ? 'CALL' : 'PUT'} the moment NIFTY trades {call ? 'above' : 'below'} <b>{num(s.plan.entry)}</b> · SL <b style={{ color: 'var(--danger)' }}>{num(s.plan.stop)}</b> ({num(s.plan.risk_pts)} pts) · 70% at <b>{num(s.plan.target)}</b></>
  if (s.phase === 'low') return <>RSI {call ? `≤ ${r.near}` : `≥ ${r.near_ob}`} seen · {call ? 'LOW' : 'HIGH'} so far <b>{num(s.low)}</b> · waiting for a {call ? 'green' : 'red'} Heikin Ashi candle to confirm it</>
  if (s.phase === 'up') return <>{call ? 'LOW' : 'HIGH'} <b>{num(s.low)}</b> confirmed · {call ? 'HIGH' : 'LOW'} forming <b>{num(s.high)}</b> · waiting for the first {call ? 'red' : 'green'} Heikin Ashi candle</>
  return <>Waiting for RSI {call ? `${r.oversold} or near (≤ ${r.near})` : `${r.overbought} or near (≥ ${r.near_ob})`}</>
}

/** RSI Reversal · Heikin Ashi (owner, 24 Dec 2026): NIFTY 3-minute HA + RSI(28); oversold -> LOW -> HIGH -> its break = BUY the ATM call,
 * overbought -> the mirror with the ATM put; 70% out at 1:1.15, the rest on the original stop until 15:15. PAPER only. */
export default function RsiHaPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['rsi-ha'], queryFn: () => get<RsiHaData>('/api/rsi-ha'), refetchInterval: 3_000, retry: false })
  const ch = useQuery({ queryKey: ['rsi-ha-chart'], queryFn: () => get<ChartData>('/api/rsi-ha/chart'), refetchInterval: 2_000, retry: 1 })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post('/api/rsi-ha/settings', b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['rsi-ha'] }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>RSI Reversal · Heikin Ashi</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const r = d.rules, p = d.position
  return (
    <div className="page">
      <div className="card" style={{ borderLeft: '4px solid #0ea5e9' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <h2 style={{ margin: 0 }}>RSI Reversal · Heikin Ashi · NIFTY {r.tf}-min · PAPER</h2>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <ol style={{ margin: '10px 0 10px 20px', padding: 0, lineHeight: 1.6, fontSize: 15 }}>
          <li><b>Chart:</b> NIFTY {r.tf}-min Heikin Ashi, no wicks: every level is the Heikin Ashi <b>body</b>. RSI({r.rsi}) {r.oversold} / {r.overbought}; near counts: ≤ {r.near} / ≥ {r.near_ob}.</li>
          <li><b style={{ color: 'var(--success)' }}>CALL:</b> RSI oversold → LOW (first green HA confirms) → HIGH (first red HA confirms) → pullback → NIFTY trades above the HIGH = <b>BUY ATM call at once</b>. SL = the LOW.</li>
          <li><b style={{ color: 'var(--danger)' }}>PUT:</b> RSI overbought → HIGH (first red HA confirms) → LOW (first green HA confirms) → bounce → NIFTY trades below the LOW = <b>BUY ATM put at once</b>. SL = the HIGH.</li>
          <li><b>Profit:</b> at 1:{r.rr} sell {r.book_pct}% · the rest keeps the original SL until the SL or {r.exit_at}. The SL level traded through before the entry → that swing is cancelled, a new one is looked for.</li>
          <li><b>Size:</b> {d.risk_pct}% of capital ÷ ({r.delta} × SL points × lot) · ATM option, nearest weekly expiry · one trade at a time · no entry after {r.last_entry} · out at {r.exit_at}.</li>
        </ol>
        <div className="row" style={{ gap: 24, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">NIFTY</div><b style={{ fontSize: 20 }}>{num(d.nifty)}</b></div>
          <div><div className="sub">RSI ({r.rsi})</div><b style={{ fontSize: 20, color: d.rsi != null && d.rsi <= r.near ? 'var(--success)' : d.rsi != null && d.rsi >= r.near_ob ? 'var(--danger)' : 'inherit' }}>{num(d.rsi)}</b></div>
          <div><div className="sub">Trades / wins</div><b>{d.count} / {d.wins}</b></div>
          <div><div className="sub">Net (after est. costs)</div><b style={{ fontSize: 20, color: tone(d.net) }}>{rs(d.net)}</b></div>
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
        <h3 style={{ marginTop: 0 }}>Setups now</h3>
        <div style={{ lineHeight: 1.8 }}>
          <div><Tag text="CALL" bg="#15803d" />{phaseText('CE', d.sides.CE, r)}</div>
          <div><Tag text="PUT" bg="#b91c1c" />{phaseText('PE', d.sides.PE, r)}</div>
        </div>
      </div>

      {p && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trade (paper) · BUY ATM {p.side === 'CE' ? 'CALL' : 'PUT'}</h3>
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Option</div><b>{p.symbol}</b></div>
            <div><div className="sub">Bought</div><b>{p.entered.slice(11, 16)} @ {num(p.entry)}</b></div>
            <div><div className="sub">Now</div><b>{num(p.ltp)}</b></div>
            <div><div className="sub">Lots (left)</div><b>{p.lots} ({p.left} open)</b></div>
            <div><div className="sub">NIFTY entry level</div><b>{num(p.level)}</b></div>
            <div><div className="sub">SL (NIFTY)</div><b style={{ color: 'var(--danger)' }}>{num(p.stop)}</b></div>
            <div><div className="sub">1:{r.rr} · {p.book_lots} lots out</div><b>{p.legs.length ? 'done' : num(p.target)}</b></div>
            <div><div className="sub">P&amp;L (booked + open)</div><b style={{ fontSize: 20, color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
            {p.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({p.exit_due}) waits for an option price</div>}
          </div>
        </div>
      )}

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text="INDEX · NIFTY · 3 MIN · HEIKIN ASHI" bg="#0369a1" />Bodies only · the rules read these candles{ch.data?.ltp != null ? ` · ${num(ch.data.ltp)}` : ''}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}><Countdown tf={3} /><span className="sub">3 min · live</span></span>
        </div>
        <HaChart d={ch.data} />
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>History (paper)</h3>
        <p className="sub" style={{ margin: '6px 0 0' }}>{d.count} trades · {d.wins} wins · P&amp;L <b style={{ color: tone(d.gross) }}>{rs(d.gross)}</b> · costs (est.) {rs(-d.charges)} · net <b style={{ color: tone(d.net) }}>{rs(d.net)}</b></p>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Side</th><th>Option</th><th>Lots</th><th>Buy @</th><th>Exits</th><th>NIFTY level → SL</th><th>Result</th><th>P&amp;L</th><th>Net</th></tr></thead>
              <tbody>{d.trades.map((t) => (
                <tr key={t.id}>
                  <td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 16)}</td><td>{t.side === 'CE' ? 'CALL' : 'PUT'}</td><td>{t.symbol}</td><td>{t.lots}</td>
                  <td>{num(t.entry)}</td><td>{t.legs.map((g) => `${g.lots} @ ${num(g.exit)} (${why(g.why)}, ${g.t.slice(11, 16)})`).join(' · ')}</td>
                  <td>{num(t.level)} → {num(t.stop)}</td><td>{why(t.why)}</td>
                  <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td><td style={{ color: tone(t.net), fontWeight: 700 }}>{rs(t.net)}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>What it saw</h3>
        <div className="sub" style={{ maxHeight: 220, overflowY: 'auto' }}>
          {[...d.notes.map((n) => ({ ...n, me: true })), ...d.log.map((n) => ({ ...n, me: false }))].sort((a, b) => (a.t < b.t ? 1 : -1)).slice(0, 40)
            .map((n, i) => <div key={i}>{n.t.slice(5, 16)} · {n.me ? <b>{n.msg}</b> : n.msg}</div>)}
          {d.log.length + d.notes.length === 0 && <div>Nothing yet: it starts in market hours.</div>}
        </div>
      </div>
    </div>
  )
}
