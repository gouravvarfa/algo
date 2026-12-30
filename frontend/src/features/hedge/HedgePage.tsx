import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'
import { noPageZoom } from '../../lib/chartScroll'
import { fresh, streamSpec, useLiveTicks } from '../../lib/stream'
import { liveBar } from '../market/MarketTicker'

export interface HLine { id: string; price: number; tf: 'D' | 'W' }
/** A line the system drew itself (daily / weekly at the entry, the entry day's nearby 15-minute ones): shown dashed, never dragged. */
export interface SysLine { id: string; price: number; tf: 'D' | 'W' | '15'; kind: 'R' | 'S'; touches?: number }
interface Leg { strike: number; token: string; symbol: string; price: number; ltp?: number | null }
interface Side { opt: 'CE' | 'PE'; qty: number; opened: string; pnl: number | null; sell: Leg; hedge: Leg }
interface Position { id: string; expiry: string; hedge_expiry?: string; close_on?: string; vix: number; lots: number; lot_size: number; opened: string; realized: number; open_pnl: number; total: number
  rolls: number; breaks: { t: string; event: string; line: number; close: number }[]; sides: Side[]; pending?: string[]
  gross?: number; charges?: number; slippage?: number; net?: number }
interface Cycle { id: string; expiry: string; hedge_expiry?: string; vix: number; lots: number; opened: string; closed: string; realized: number; rolls: number; breaks: number; charges?: number; slippage?: number; net?: number }
export interface MonthTarget { month: string; target: number; booked: number; pnl: number; points_month: number; pnl_net?: number; costs?: number }
/** The page's event / result-day banner (owner rule 1): flat across each event — squared off the day before, re-entered the day after. */
export interface EventNotice { today_event: boolean; pre_event: boolean; next_event: string | null; resume: string | null; close_time: string; next_label?: string | null }
export interface HedgeData { enabled: boolean; capital: number; month_target?: MonthTarget; lines: HLine[]; system_lines?: SysLine[]; event_days?: string[]; event_labels?: Record<string, string>; events?: { date: string; label: string; auto: boolean; manual: boolean }[]; events_synced?: { at: string | null; results?: number | null; results_error?: string | null } | null; event_notice?: EventNotice; position: Position | null; cycles: Cycle[]; booked: number; booked_net?: number; booked_charges?: number; booked_slippage?: number
  log: { t: string; msg: string }[]; rules: { sell: number; hedge: number; vix_cut: number; risk: number; sell_band?: [number, number]; hedge_band?: [number, number]
    max_lots?: number; min_width?: number; entry?: string; last_entry?: string; lots_per_crore?: number; month_target?: number } }
interface Candle { time: number; open: number; high: number; low: number; close: number }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const newId = () => Math.random().toString(36).slice(2, 10)
/** Premium points = rupee P&L / quantity (lots × lot size). "How many points were covered." */
const ptsStr = (v: number | null | undefined, qty: number | null | undefined) => (v == null || !qty ? '–' : `${(v / qty).toFixed(1)} pts`)


/** Weekly Hedge (owner, 16 Dec 2026): NIFTY weekly option selling, both sides, with the person's own support / resistance lines.
 * The person draws and drags the lines; the server checks every 15-minute close against them. PAPER only. */
export default function HedgePage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['hedge'], queryFn: () => get<HedgeData>('/api/hedge'), refetchInterval: 10_000, retry: false })
  const saveLines = useMutation({ mutationFn: (lines: HLine[]) => post('/api/hedge/lines', { lines }), onSuccess: () => qc.invalidateQueries({ queryKey: ['hedge'] }) })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number }) => post('/api/hedge/settings', b), onSuccess: () => qc.invalidateQueries({ queryKey: ['hedge'] }) })
  const eventDays = useMutation({ mutationFn: (b: { add?: string; remove?: string }) => post('/api/hedge/event-days', b), onSuccess: () => qc.invalidateQueries({ queryKey: ['hedge'] }) })
  const [tf, setTf] = useState<'1D' | '1W' | '15m' | '5m'>('1D')
  const [drawing, setDrawing] = useState(false)
  const [typed, setTyped] = useState('')
  const [lines, setLines] = useState<HLine[] | null>(null)
  const [cap, setCap] = useState('')
  const [evDate, setEvDate] = useState('')
  const [evClosed, setEvClosed] = useState(false)
  const d = q.data
  const lineTf: 'D' | 'W' = tf === '1W' ? 'W' : 'D'       // a line put on the weekly chart is a weekly line, else a daily one
  useEffect(() => { if (d && lines === null) setLines(d.lines) }, [d, lines])
  const evPhase = q.data?.event_notice ? (q.data.event_notice.today_event ? 'event' : q.data.event_notice.pre_event ? 'pre' : '') : ''
  useEffect(() => { setEvClosed(false) }, [evPhase])     // a new event phase (none -> the day before -> the event day) re-shows the popup
  if (q.isError) return <div className="page"><div className="card"><h2>Weekly Hedge</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d || lines === null) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>

  const commit = (next: HLine[]) => { setLines(next); saveLines.mutate(next) }
  const p = d.position
  const dirty = JSON.stringify(lines) !== JSON.stringify(d.lines)

  return (
    <div className="page">
      {d.event_notice && (d.event_notice.today_event || d.event_notice.pre_event) && !evClosed && (
        <div onClick={() => setEvClosed(true)} style={{ position: 'fixed', inset: 0, zIndex: 50, background: 'rgba(0,0,0,.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
          <div onClick={(e) => e.stopPropagation()} className="card" style={{ maxWidth: 460, borderLeft: '4px solid var(--warning, #c77700)' }}>
            <h3 style={{ marginTop: 0 }}>⚠️ Event / result day — Weekly Hedge stays flat</h3>
            {d.event_notice.pre_event ? (
              <p className="sub">Tomorrow is an event / result day{d.event_notice.next_event ? ` (${d.event_notice.next_event}${d.event_notice.next_label ? ` — ${d.event_notice.next_label}` : ''})` : ''}. The Weekly Hedge <b>squares off the whole position near {d.event_notice.close_time} today</b> and stays flat through the event — no trade, no roll. The new week is entered at <b>09:30{d.event_notice.resume ? ` on ${d.event_notice.resume}` : ''}</b> (the first trading day after the event).</p>
            ) : (
              <p className="sub">Today is an event / result day. The Weekly Hedge is <b>flat — no new trade and no roll</b>. The new week is entered at <b>09:30{d.event_notice.resume ? ` on ${d.event_notice.resume}` : ''}</b> (the first trading day after the event).</p>
            )}
            <div className="row" style={{ justifyContent: 'flex-end', marginTop: 8 }}>
              <button className="btn primary" onClick={() => setEvClosed(true)}>Got it</button>
            </div>
          </div>
        </div>
      )}
      <div className="card" style={{ borderLeft: '4px solid var(--accent)' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>Weekly Hedge · NIFTY · PAPER</h2>
            <div className="sub">Every expiry day (Tuesday) at 09:30: the whole position is squared off and the new week entered at once (both sides after a quiet week; only the side still open after a line break) ·
              VIX below {d.rules.vix_cut}: sell next week's ₹15–16, hedge ₹3–5 in the current week · VIX {d.rules.vix_cut}+: both in the current week · both sides ·
              a 15-min close beyond your line (gap day: after the first 15-min low / high breaks): support → put out, call rolled; resistance → call out, put rolled · no stop-loss · size = {d.rules.lots_per_crore ?? 67} lots a crore · target {(d.rules.month_target ?? 0.02) * 100}% a month</div>
            {d.month_target && <div className="row" style={{ gap: 16, marginTop: 8, flexWrap: 'wrap' }}>
              <div><div className="sub">This month ({d.month_target.month}) · target 2% · net of costs</div>
                <b style={{ color: (d.month_target.pnl_net ?? d.month_target.pnl) >= 0 ? 'var(--success)' : 'var(--danger)' }}>₹{Math.round(d.month_target.pnl_net ?? d.month_target.pnl).toLocaleString('en-IN')}</b>
                <span className="sub"> of ₹{Math.round(d.month_target.target).toLocaleString('en-IN')} ({Math.round(((d.month_target.pnl_net ?? d.month_target.pnl) / d.month_target.target) * 100)}%){d.month_target.costs != null ? ` · costs ₹${Math.round(d.month_target.costs).toLocaleString('en-IN')}` : ''}</span></div>
              <div><div className="sub">Needed</div><b>{d.month_target.points_month} pts a month · ~{Math.round(d.month_target.points_month / 4)} a week</b></div>
            </div>}
          </div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">This week (paper · net of costs)</div><b style={{ fontSize: 22, color: tone(p ? (p.net ?? p.total) : null) }}>{p ? rs(p.net ?? p.total) : '–'}</b>
            {p && <div className="sub">gross {rs(p.gross ?? p.total)} · charges {rs(p.charges)} · slippage {rs(p.slippage)}</div>}
            {p && <div className="sub">{ptsStr(p.net ?? p.total, p.lots * p.lot_size)} covered (net)</div>}</div>
          <div><div className="sub">All weeks booked (net)</div><b style={{ color: tone(d.booked_net ?? d.booked) }}>{rs(d.booked_net ?? d.booked)}</b>
            <div className="sub">gross {rs(d.booked)} · costs {rs((d.booked_charges ?? 0) + (d.booked_slippage ?? 0))}</div></div>
          <div><div className="sub">Weeks done</div><b>{d.cycles.length}</b></div>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div>
            <div className="sub">Capital (lots = 2% of it)</div>
            <div className="row" style={{ gap: 6 }}>
              <input className="input" style={{ width: 130 }} placeholder={String(d.capital)} value={cap} onChange={(e) => setCap(e.target.value.replace(/[^0-9]/g, ''))} />
              <button className="btn" disabled={!cap || settings.isPending} onClick={() => { settings.mutate({ capital: Number(cap) }); setCap('') }}>Save</button>
            </div>
            <div className="sub">{rs(d.capital)}</div>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <div className="row" style={{ gap: 6 }}>
            {(['1W', '1D', '15m', '5m'] as const).map((x) => <button key={x} className={tf === x ? 'btn primary' : 'btn'} onClick={() => setTf(x)}>{x === '1W' ? 'Weekly' : x === '1D' ? 'Daily' : x === '15m' ? '15 min' : '5 min'}</button>)}
          </div>
          <div className="row" style={{ gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <input className="input" style={{ width: 110 }} placeholder="or type price" value={typed} onChange={(e) => setTyped(e.target.value.replace(/[^0-9.]/g, ''))}
              onKeyDown={(e) => { if (e.key === 'Enter' && Number(typed) > 0) { commit([...lines, { id: newId(), price: Number(typed), tf: lineTf }]); setTyped('') } }} />
            <button className="btn" disabled={!(Number(typed) > 0)} onClick={() => { commit([...lines, { id: newId(), price: Number(typed), tf: lineTf }]); setTyped('') }}>Add</button>
          </div>
        </div>
        <div className="sub" style={{ marginTop: 6 }}>Touch / move on the chart: the + beside the price scale goes to that level and stays there; press it to put a line (or type a price). Drag a line up / down to move it; tap a line and press the red × to remove it.</div>
        <LineChart tf={tf} lines={lines} system={d.system_lines ?? []} position={p} drawing={drawing}
          onAdd={(price) => { commit([...lines, { id: newId(), price: Math.round(price * 100) / 100, tf: lineTf }]); setDrawing(false) }}
          onCancel={() => setDrawing(false)}
          onMove={(id, price) => commit(lines.map((l) => (l.id === id ? { ...l, price: Math.round(price * 100) / 100 } : l)))}
          onDelete={(id) => commit(lines.filter((l) => l.id !== id))}
          onToggle={(id) => commit(lines.map((x) => (x.id === id ? { ...x, tf: x.tf === 'W' ? 'D' : 'W' } : x)))} />
        <div className="row" style={{ gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
          {[...lines].sort((a, b) => b.price - a.price).map((l) => (
            <span key={l.id} className="chip" style={{ borderColor: l.tf === 'W' ? 'var(--purple)' : 'var(--accent)' }}>
              <button className="btn" style={{ padding: '0 6px', marginRight: 6 }} title="switch daily / weekly"
                onClick={() => commit(lines.map((x) => (x.id === l.id ? { ...x, tf: x.tf === 'W' ? 'D' : 'W' } : x)))}>{l.tf === 'W' ? 'Weekly' : 'Daily'}</button>
              {l.price.toFixed(2)}
              <button className="btn" style={{ padding: '0 6px', marginLeft: 6 }} title="remove" onClick={() => commit(lines.filter((x) => x.id !== l.id))}>×</button>
            </span>))}
          {!lines.length && <span className="sub">No line of your own yet: press the + beside the price scale where your support / resistance is.</span>}
          {saveLines.isPending && <span className="sub">saving…</span>}
          {dirty && !saveLines.isPending && <span className="sub" style={{ color: 'var(--danger)' }}>not saved</span>}
        </div>
        {!!d.system_lines?.length && <div className="row" style={{ gap: 8, flexWrap: 'wrap', marginTop: 8, alignItems: 'center' }}>
          <span className="sub">System lines{p ? ' (this week)' : ' (for the next entry)'}:</span>
          {[...d.system_lines].sort((a, b) => b.price - a.price).map((l) => (
            <span key={l.id} className="chip" title={l.touches ? `${l.touches} turns` : undefined}
              style={{ borderStyle: 'dashed', borderColor: l.kind === 'R' ? 'var(--danger)' : 'var(--success)' }}>
              {l.tf === 'W' ? 'Weekly' : l.tf === 'D' ? 'Daily' : '15-min'} {l.kind === 'R' ? 'resistance' : 'support'} {l.price.toFixed(0)}
            </span>))}
        </div>}
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <h3 style={{ margin: 0 }}>Event / result days · no new trade</h3>
          <div className="row" style={{ gap: 6, alignItems: 'center' }}>
            <input className="input" type="date" style={{ width: 160 }} value={evDate} onChange={(e) => setEvDate(e.target.value)} />
            <button className="btn" disabled={!evDate || eventDays.isPending}
              onClick={() => { eventDays.mutate({ add: evDate }); setEvDate('') }}>Add</button>
          </div>
        </div>
        <div className="sub" style={{ marginTop: 6 }}>Rule 1 (Malkansview): the Weekly Hedge stays <b>flat across an event / result day</b> — RBI, Fed, Budget, big results.
          The whole position is <b>squared off near {d.event_notice?.close_time ?? '15:20'} the trading day before</b>, nothing is traded or rolled on the event day, and the new week is entered at <b>09:30 the first trading day after</b> it (an event on the Tuesday expiry starts the new week Wednesday). Market-wide · paper.</div>
        <div className="sub" style={{ marginTop: 4, color: 'var(--success)' }}>✓ Auto-updated — RBI / MPC, US Fed (FOMC), the Union Budget and NIFTY-heavyweight results fill in by themselves{d.events_synced?.at ? `; last checked ${d.events_synced.at} IST` : ''}. You need not add anything; the date box below is only for an extra one.
          {d.events_synced?.results_error && <span style={{ color: 'var(--danger)' }}> · results feed hiccup — keeping the last good list.</span>}</div>
        {d.event_notice && (d.event_notice.today_event || d.event_notice.pre_event) && (
          <div style={{ marginTop: 8, padding: '8px 10px', borderRadius: 8, background: 'rgba(199,119,0,.12)', color: 'var(--warning, #c77700)', fontWeight: 600, fontSize: 13 }}>
            {d.event_notice.pre_event
              ? `Event / result day tomorrow${d.event_notice.next_event ? ` (${d.event_notice.next_event}${d.event_notice.next_label ? ` — ${d.event_notice.next_label}` : ''})` : ''} — the position is squared off near ${d.event_notice.close_time} today; the new week starts 09:30${d.event_notice.resume ? ` on ${d.event_notice.resume}` : ''}.`
              : `Event / result day today${d.event_notice.next_label ? ` (${d.event_notice.next_label})` : ''} — flat, no trade; the new week starts 09:30${d.event_notice.resume ? ` on ${d.event_notice.resume}` : ''}.`}
          </div>
        )}
        <div className="row" style={{ gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
          {(d.events ?? []).map((e) => (
            <span key={e.date} className="chip" style={{ borderColor: e.manual ? 'var(--accent)' : 'var(--purple)' }}>
              <b>{e.date}</b>
              {e.label && <span style={{ marginLeft: 6 }}>{e.label}</span>}
              <span className="sub" style={{ marginLeft: 6, opacity: .65 }}>{e.manual ? 'added' : 'auto'}</span>
              <button className="btn" style={{ padding: '0 6px', marginLeft: 6 }} title="remove"
                onClick={() => eventDays.mutate({ remove: e.date })}>×</button>
            </span>))}
          {!(d.events ?? []).length && <span className="sub">No event day in the next few weeks yet — RBI / Fed / Budget / heavyweight results fill in automatically.</span>}
          {eventDays.isPending && <span className="sub">saving…</span>}
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Position</h3>
        {!p ? <p className="sub">No open position. {d.enabled ? 'The next entry is at 09:30 on the weekly expiry day (Tuesday).' : 'Switch ON to start (paper).'}</p> : (
          <>
            <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
              <div><div className="sub">Sell expiry</div><b>{p.expiry}</b></div>
              <div><div className="sub">Hedge expiry</div><b>{p.hedge_expiry ?? p.expiry}</b></div>
              <div><div className="sub">Squared off</div><b>{p.close_on ?? p.expiry} 09:30</b></div>
              <div><div className="sub">VIX at entry</div><b>{p.vix}</b></div>
              <div><div className="sub">Lots</div><b>{p.lots} × {p.lot_size}</b></div>
              <div><div className="sub">Opened</div><b>{p.opened}</b></div>
              <div><div className="sub">Open P&L</div><b style={{ color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
              <div><div className="sub">Booked this week</div><b style={{ color: tone(p.realized) }}>{rs(p.realized)}</b></div>
              <div><div className="sub">Charges</div><b>{rs(p.charges)}</b></div>
              <div><div className="sub">Slippage</div><b>{rs(p.slippage)}</b></div>
              <div><div className="sub">Net (after costs)</div><b style={{ color: tone(p.net ?? p.total) }}>{rs(p.net ?? p.total)}</b></div>
              <div><div className="sub">Points covered</div><b style={{ color: tone(p.net ?? p.total) }}>{ptsStr(p.net ?? p.total, p.lots * p.lot_size)}</b></div>
              <div><div className="sub">Line breaks · rolls</div><b>{p.breaks.length} · {p.rolls}</b></div>
            </div>
            <table className="table" style={{ marginTop: 10 }}>
              <thead><tr><th>Side</th><th>Sold</th><th>Entry</th><th>Now</th><th>Hedge</th><th>Entry</th><th>Now</th><th>Qty</th><th>P&L</th><th>Points</th></tr></thead>
              <tbody>{p.sides.map((s) => (
                <tr key={s.opt}><td>{s.opt === 'CE' ? 'Call' : 'Put'}</td><td>{s.sell.strike}</td><td>{s.sell.price.toFixed(2)}</td><td>{s.sell.ltp?.toFixed(2) ?? '–'}</td>
                  <td>{s.hedge.strike}</td><td>{s.hedge.price.toFixed(2)}</td><td>{s.hedge.ltp?.toFixed(2) ?? '–'}</td><td>{s.qty}</td>
                  <td style={{ color: tone(s.pnl) }}>{rs(s.pnl)}</td>
                  <td style={{ color: tone(s.pnl) }}>{ptsStr(s.pnl, s.qty)}</td></tr>))}
                {!p.sides.length && <tr><td colSpan={10} className="sub">No side open right now.</td></tr>}</tbody>
            </table>
          </>)}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Weeks</h3>
        {!d.cycles.length ? <p className="sub">No finished week yet.</p> : (
          <table className="table">
            <thead><tr><th>Opened</th><th>Sell / hedge expiry</th><th>VIX</th><th>Lots</th><th>Breaks</th><th>Rolls</th><th>P&L (gross)</th><th>Costs</th><th>Net</th></tr></thead>
            <tbody>{d.cycles.map((c) => (
              <tr key={c.id}><td>{c.opened}</td><td>{c.expiry}{c.hedge_expiry && c.hedge_expiry !== c.expiry ? ` / ${c.hedge_expiry}` : ''}</td><td>{c.vix}</td><td>{c.lots}</td><td>{c.breaks}</td><td>{c.rolls}</td>
                <td style={{ color: tone(c.realized) }}>{rs(c.realized)}</td><td>{rs((c.charges ?? 0) + (c.slippage ?? 0))}</td><td style={{ color: tone(c.net ?? c.realized) }}>{rs(c.net ?? c.realized)}</td></tr>))}</tbody>
          </table>)}
      </div>
    </div>
  )
}

/** NIFTY candles with the person's lines. Click = add a line at that price; drag a line = move it (saved when released). */
function LineChart({ tf, lines, system = [], position, drawing, onAdd, onMove, onCancel, onDelete, onToggle }: { tf: string; lines: HLine[]; system?: SysLine[]; position: Position | null; drawing: boolean
  onAdd: (price: number) => void; onMove: (id: string, price: number) => void; onCancel: () => void; onDelete: (id: string) => void; onToggle: (id: string) => void }) {
  const host = useRef<HTMLDivElement>(null)
  const plus = useRef<HTMLButtonElement>(null)
  const plusY = useRef<number | null>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const pls = useRef<{ id: string; pl: IPriceLine }[]>([])
  const legs = useRef<IPriceLine[]>([])
  const sysPls = useRef<IPriceLine[]>([])
  const drag = useRef<{ id: string; moved: boolean } | null>(null)
  const preview = useRef<IPriceLine | null>(null)
  const fitted = useRef(false)
  const [tick, setTick] = useState(0)
  const onPlus = useRef(false)
  const [sel, setSel] = useState<string | null>(null)       // the selected line: handle + toolbar, as in TradingView
  const hdrag = useRef<{ price: number } | null>(null)
  const [, redraw] = useState(0)
  const cb = useRef({ onAdd, onMove, onCancel, onDelete, drawing })
  cb.current = { onAdd, onMove, onCancel, onDelete, drawing }
  const q = useQuery({ queryKey: ['hedge-chart', tf], queryFn: () => get<{ candles: Candle[] }>(`/api/market/chart/NIFTY?tf=${tf}`),
    refetchInterval: tf === '15m' || tf === '5m' ? 30_000 : 300_000, retry: 1 })
  const candles = q.data?.candles
  const { ticks } = useLiveTicks([streamSpec('NSE', '99926000')])      // NIFTY 50's pushed price: the forming candle moves between the polls
  const liveTick = ticks['99926000']
  const built = useRef<{ tf: string; bar: Candle } | null>(null)

  useEffect(() => {
    const el = host.current
    if (!el) return
    const css = getComputedStyle(document.documentElement)
    const v = (n: string, f: string) => css.getPropertyValue(n).trim() || f
    const border = v('--border', '#dfe4ec'), muted = v('--text-muted', '#66748a'), up = v('--success', '#0a8a58'), down = v('--danger', '#d02d3c')
    const c = createChart(el, { autoSize: true, layout: { background: { color: 'transparent' }, textColor: muted, fontSize: 11, attributionLogo: false },
      crosshair: { mode: 0 },                     // Normal: the crosshair follows the mouse (Magnet snapped it to the close, away from the '+')
      grid: { vertLines: { color: border }, horzLines: { color: border } }, rightPriceScale: { borderColor: border, minimumWidth: 78 },
      timeScale: { borderColor: border, timeVisible: tf === '15m' || tf === '5m', secondsVisible: false, rightOffset: 4 } })
    const unzoom = noPageZoom(el)                 // a pinch zooms the chart, never the whole page
    const s = c.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false })
    fitted.current = false
    chart.current = c
    series.current = s
    pls.current = []
    legs.current = []

    const near = (y: number) => {
      let best: { id: string; d: number } | null = null
      for (const x of pls.current) {
        const yy = s.priceToCoordinate(x.pl.options().price)
        if (yy == null) continue
        const dd = Math.abs(yy - y)
        if (dd <= 10 && (!best || dd < best.d)) best = { id: x.id, d: dd }
      }
      return best?.id ?? null
    }
    const yOf = (e: PointerEvent) => e.clientY - el.getBoundingClientRect().top
    const down_ = (e: PointerEvent) => {
      if (cb.current.drawing) return               // placing a new line: a click puts it, no drag
      const id = near(yOf(e))
      if (!id) { setSel(null); return }
      drag.current = { id, moved: false }
      c.applyOptions({ handleScroll: false, handleScale: false })
      el.setPointerCapture(e.pointerId)
      e.preventDefault()
    }
    const move = (e: PointerEvent) => {
      const y = yOf(e)
      if (!drag.current) {
        if (cb.current.drawing) {
          el.style.cursor = 'crosshair'
          const price = s.coordinateToPrice(y)
          if (price != null) {
            if (!preview.current) preview.current = s.createPriceLine({ price, color: '#888', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'new line' })
            else preview.current.applyOptions({ price })
          }
          return
        }
        el.style.cursor = near(y) ? 'ns-resize' : 'default'
        return
      }
      const price = s.coordinateToPrice(y)
      const x = pls.current.find((p) => p.id === drag.current!.id)
      if (price != null && x) { x.pl.applyOptions({ price }); drag.current.moved = true }
    }
    const upE = (e: PointerEvent) => {
      const dr = drag.current
      if (!dr) return
      drag.current = null
      c.applyOptions({ handleScroll: true, handleScale: true })
      try { el.releasePointerCapture(e.pointerId) } catch { /* already released */ }
      const x = pls.current.find((p) => p.id === dr.id)
      if (dr.moved && x) cb.current.onMove(dr.id, x.pl.options().price)
      setSel(dr.id)                                // a tap (or a drag) selects the line: handle + toolbar
      suppressClick = true
      setTimeout(() => { suppressClick = false }, 50)
    }
    let suppressClick = false
    c.timeScale().subscribeVisibleLogicalRangeChange(() => redraw((t) => t + 1))   // keep the handle on its line while scrolling
    const clearPreview = () => { if (preview.current) { s.removePriceLine(preview.current); preview.current = null } }
    const click = (e: MouseEvent) => {
      if (suppressClick || drag.current || !cb.current.drawing) return
      const y = e.clientY - el.getBoundingClientRect().top
      const price = s.coordinateToPrice(y)
      clearPreview()
      if (price != null) cb.current.onAdd(price)
    }
    const leave = () => {
      clearPreview()
      // the '+' is not hidden here: on a phone the finger leaves the screen before it can tap the '+'
    }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && cb.current.drawing) { clearPreview(); cb.current.onCancel() } }
    // TradingView-style '+': on the price scale, on the crosshair's own horizontal line (the chart's own coordinates, not the mouse's)
    c.subscribeCrosshairMove((param) => {
      const b = plus.current
      if (!b) return
      if (onPlus.current) return                     // the mouse is on the '+': it stays where it is
      if (!param.point || drag.current) return      // touch: the finger lifted (or the mouse left): the '+' STAYS where it was
      plusY.current = param.point.y
      const paneW = c.timeScale().width()
      b.style.top = `${Math.round(param.point.y - 11)}px`
      b.style.left = `${Math.round(paneW - 26)}px`              // just left of the price label, as in TradingView
      b.style.display = 'block'
    })
    el.addEventListener('pointerdown', down_, true)
    el.addEventListener('pointermove', move, true)
    el.addEventListener('pointerup', upE, true)
    el.addEventListener('click', click)
    el.addEventListener('pointerleave', leave)
    window.addEventListener('keydown', key)
    setTick((t) => t + 1)
    return () => {
      el.removeEventListener('pointerdown', down_, true)
      el.removeEventListener('pointermove', move, true)
      el.removeEventListener('pointerup', upE, true)
      el.removeEventListener('click', click)
      el.removeEventListener('pointerleave', leave)
      window.removeEventListener('keydown', key)
      preview.current = null
      unzoom()
      c.remove()
      chart.current = null
      series.current = null
    }
  }, [tf])

  // new candles (refetch) go into the same chart: the chart is not rebuilt, so a drag or the '+' is never lost
  useEffect(() => {
    const s = series.current, c = chart.current
    if (!s || !c || !candles?.length) return
    s.setData(candles.map((k) => ({ time: k.time as UTCTimestamp, open: k.open, high: k.high, low: k.low, close: k.close })))
    if (!fitted.current) { c.timeScale().fitContent(); fitted.current = true }
  }, [candles, tick])

  // one live tick stretches the forming candle (the last bar) between the polls, exactly as the index chart does — the poll (5 min daily / 30 s
  // intraday) still corrects it with the server's own candle
  useEffect(() => {
    const s = series.current
    if (!s || !liveTick || !fresh(liveTick) || !candles?.length) return
    const bar = liveBar(candles, built.current?.tf === tf ? built.current.bar : null, liveTick, tf)
    if (!bar) return
    built.current = { tf, bar }
    s.update({ time: bar.time as UTCTimestamp, open: bar.open, high: bar.high, low: bar.low, close: bar.close })
  }, [liveTick?.ltp, liveTick?.ts, candles, tf])

  useEffect(() => {                             // drawing cancelled from the buttons: the dashed preview goes away
    if (!drawing && preview.current && series.current) { series.current.removePriceLine(preview.current); preview.current = null }
  }, [drawing])
  // the lines (and the sold strikes of the open position) on the chart; the system's lines by value (a new array every poll)
  const sysKey = JSON.stringify(system)
  useEffect(() => {
    const s = series.current
    if (!s || drag.current || hdrag.current) return
    for (const x of pls.current) s.removePriceLine(x.pl)
    for (const x of legs.current) s.removePriceLine(x)
    for (const x of sysPls.current) s.removePriceLine(x)
    const css = getComputedStyle(document.documentElement)
    const accent = css.getPropertyValue('--accent').trim() || '#1456f0', purple = css.getPropertyValue('--purple').trim() || '#6d4aff'
    const warn = css.getPropertyValue('--warning').trim() || '#c77700'
    pls.current = lines.map((l) => ({ id: l.id, pl: s.createPriceLine({ price: l.price, color: l.tf === 'W' ? purple : accent, lineWidth: l.id === sel ? 3 : 2, lineStyle: 0,
      axisLabelVisible: true, title: l.tf === 'W' ? 'weekly' : 'daily' }) }))
    legs.current = (position?.sides ?? []).map((x) => s.createPriceLine({ price: x.sell.strike, color: warn, lineWidth: 1, lineStyle: 2, axisLabelVisible: true,
      title: `sold ${x.opt}` }))
    const ok = css.getPropertyValue('--success').trim() || '#16a34a', bad = css.getPropertyValue('--danger').trim() || '#dc2626'
    sysPls.current = system.map((l) => s.createPriceLine({ price: l.price, color: l.kind === 'R' ? bad : ok, lineWidth: l.tf === '15' ? 1 : 2, lineStyle: 2,
      axisLabelVisible: true, title: `system ${l.tf === 'W' ? 'weekly' : l.tf === 'D' ? 'daily' : '15m'}` }))
  }, [lines, sysKey, position, tick, sel])

  if (q.isError) return <p className="sub">NIFTY chart not available right now; it is tried again soon.</p>
  // the selected line: a round handle on it (drag it) and a toolbar above it (Daily / Weekly, remove), as in TradingView
  const selLine = lines.find((l) => l.id === sel) ?? null
  const sx = series.current, cx = chart.current
  const livePrice = hdrag.current?.price ?? selLine?.price ?? null
  const selY = selLine && sx && livePrice != null ? sx.priceToCoordinate(livePrice) : null
  const paneW = cx ? cx.timeScale().width() : 0
  const hMove = (e: React.PointerEvent) => {
    if (!hdrag.current || !sel || !host.current || !sx) return
    const price = sx.coordinateToPrice(e.clientY - host.current.getBoundingClientRect().top)
    const x = pls.current.find((p) => p.id === sel)
    if (price == null || !x) return
    x.pl.applyOptions({ price })
    hdrag.current = { price }
    redraw((t) => t + 1)
  }
  const hUp = (e: React.PointerEvent) => {
    const d = hdrag.current
    hdrag.current = null
    cx?.applyOptions({ handleScroll: true, handleScale: true })
    try { (e.target as HTMLElement).releasePointerCapture(e.pointerId) } catch { /* released */ }
    if (d && sel) cb.current.onMove(sel, d.price)
  }
  const addAtPlus = () => {
    const s = series.current
    if (s && plusY.current != null) {
      const price = s.coordinateToPrice(plusY.current)
      if (price != null) cb.current.onAdd(price)
    }
  }
  return (
    <div style={{ position: 'relative', marginTop: 10 }}>
      <div ref={host} style={{ height: 460, touchAction: 'none' }} />
      {selLine && selY != null && selY > 0 && (
        <>
          <div title="Drag to move the line"
            onPointerDown={(e) => { e.preventDefault(); e.stopPropagation(); (e.target as HTMLElement).setPointerCapture(e.pointerId)
              hdrag.current = { price: selLine.price }; cx?.applyOptions({ handleScroll: false, handleScale: false }) }}
            onPointerMove={hMove} onPointerUp={hUp} onPointerCancel={hUp}
            style={{ position: 'absolute', zIndex: 7, left: Math.round(paneW / 2) - 9, top: Math.round(selY) - 9, width: 18, height: 18, borderRadius: 6,
              border: '2px solid var(--accent, #1456f0)', background: 'var(--surface, #fff)', cursor: 'ns-resize', touchAction: 'none' }} />
          <div onPointerDown={(e) => e.stopPropagation()}
            style={{ position: 'absolute', zIndex: 8, left: Math.max(4, Math.round(paneW / 2) - 110), top: Math.max(4, Math.round(selY) - 54),
              display: 'flex', alignItems: 'center', gap: 6, padding: '4px 8px', borderRadius: 10, background: 'var(--surface, #fff)',
              border: '1px solid var(--border, #dfe4ec)', boxShadow: '0 4px 14px rgba(0,0,0,.15)', fontSize: 13, whiteSpace: 'nowrap' }}>
            <span style={{ color: 'var(--text-muted, #66748a)', letterSpacing: -2 }}>⋮⋮</span>
            <b style={{ minWidth: 70 }}>{(livePrice ?? 0).toFixed(2)}</b>
            <button className="btn" style={{ padding: '2px 8px' }} title="switch daily / weekly" onClick={() => onToggle(selLine.id)}>{selLine.tf === 'W' ? 'Weekly' : 'Daily'}</button>
            <button className="btn" style={{ padding: '2px 8px', color: 'var(--danger, #d02d3c)' }} title="Remove this line"
              onClick={() => { onDelete(selLine.id); setSel(null) }}>🗑</button>
            <button className="btn" style={{ padding: '2px 8px' }} title="Close" onClick={() => setSel(null)}>✕</button>
          </div>
        </>)}
      <button ref={plus} title="Add a horizontal line here"
        onPointerDown={(e) => { e.preventDefault(); e.stopPropagation(); addAtPlus() }}
        onPointerEnter={() => { onPlus.current = true }}
        onPointerLeave={() => { onPlus.current = false }}
        style={{ position: 'absolute', display: 'none', zIndex: 5, width: 22, height: 22, lineHeight: '18px', padding: 0, borderRadius: 4,
          border: '1px solid var(--border, #ccc)', background: 'var(--surface, #fff)', color: 'var(--text, #222)', fontSize: 16, cursor: 'pointer' }}>+</button>
    </div>)
}
