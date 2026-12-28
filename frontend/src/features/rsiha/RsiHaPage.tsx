import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type AutoscaleInfo, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'
import { Countdown, Tag, type Candle, type Line } from '../onered/OneRedPage'

interface Plan { side?: string; entry: number; stop: number; risk_pts: number; target: number; high_t: string | null; low_t: string | null }
interface Side { phase: 'low' | 'up' | 'wait' | null; low: number | null; high: number | null; low_t: string | null; high_t: string | null; plan: Plan | null
  symbol: string | null; rsi: number | null; ltp: number | null }
interface Leg { t: string; lots: number; qty: number; exit: number; why: string; pnl: number }
interface Pos { side: string; symbol: string; entered: string; entry: number; lots: number; qty: number; book_lots: number; left: number; level: number
  stop: number; target: number; risk_pts: number; risk_rs: number; premium_rs: number; nifty_entry: number | null; ltp: number | null; open_pnl: number; legs: Leg[]
  exit_due: string | null }
interface Trade { id: string; entered: string; exited: string; side: string; symbol: string; entry: number; lots: number; qty: number; level: number; stop: number
  target: number; legs: Leg[]; why: string; booked: boolean; pnl: number; charges: number; slippage: number; net: number }
interface Note { t: string; msg: string }
interface Rules { tf: number; rsi: number; oversold: number; overbought: number; near: number; near_ob: number; rr: number; book_pct: number
  last_entry: string; exit_at: string }
export interface RsiHaData { enabled: boolean; capital: number; risk_pct: number; nifty: number | null; rsi: number | null; sides: Record<'CE' | 'PE', Side>
  position: Pos | null; trades: Trade[]; count: number; wins: number; gross: number; net: number; charges: number; log: Note[]; notes: Note[]; rules: Rules }
interface ChartData { candles: Candle[]; rsi?: { time: number; value: number }[]; lines: Line[]; ltp: number | null }
interface OptData extends ChartData { side: 'CE' | 'PE'; option: { symbol: string; strike: number; expiry: string; held: boolean } | null; phase?: string | null }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const why = (w: string) => (w === 'STOP' ? 'Stop-loss' : w === '15:15' ? '15:15 exit' : w === 'NEXT DAY' ? 'Next day' : w === '1:1.15' ? '1:1.15 (70%)' : w)

/** A 3-minute Heikin Ashi chart, bodies only (owner: "candel me wicks ko htadena"), with RSI(28) in its own pane under it, live, opened
 * zoomed in on the newest candles (again when `fitKey` changes: a new option). */
function HaChart({ d, fitKey, height = 300, showRsi = true }: { d?: ChartData; fitKey: string; height?: number; showRsi?: boolean }) {
  const host = useRef<HTMLDivElement>(null)
  const rhost = useRef<HTMLDivElement>(null)
  const cs = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const rsr = useRef<ISeriesApi<'Line'> | null>(null)
  const charts = useRef<IChartApi[]>([])
  const pls = useRef<IPriceLine[]>([])
  const prices = useRef<number[]>([])
  const fitted = useRef('')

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
    fitted.current = ''
    return () => { c.remove(); rc.remove(); charts.current = []; cs.current = null; rsr.current = null; pls.current = [] }
  }, [])

  useEffect(() => {
    const s = cs.current, r = rsr.current
    if (!s || !r || !d) return
    s.setData(d.candles.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    r.setData((d.rsi ?? []).map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    prices.current = d.lines.map((l) => l.price)
    pls.current.forEach((pl) => s.removePriceLine(pl))
    pls.current = d.lines.map((l) => s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: l.title }))
    if (fitted.current !== fitKey && d.candles.length) {
      fitted.current = fitKey
      const n = d.candles.length
      const zoom = () => charts.current[0]?.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 40), to: n + 3 })   // zoomed in (owner: "chart zoom in me hi rahna chahiy")
      zoom()
      requestAnimationFrame(zoom)                     // again once the chart has its width (an iPad lays the page out late)
    }
  }, [d, fitKey])

  return <><div ref={host} style={{ height, marginTop: 8 }} />
    <div className="sub" style={{ margin: '6px 0 0', display: showRsi ? undefined : 'none' }}>NIFTY RSI (28) · 30 / 70 · dashed: 32 / 68 ("near" counts) · it arms the CALL (≤ 32) and the PUT (≥ 68)</div>
    <div ref={rhost} style={{ height: showRsi ? 150 : 0 }} /></>
}

/** The ATM call's or put's own 3-minute premium chart, Heikin Ashi bodies (the open option of that side while a trade is held), laid out
 * as Channel Break's option charts (owner, 24 Dec 2026: "option chart esa dikhna chahiye", under the NIFTY chart). */
function OptChart({ side, base, kp }: { side: 'CE' | 'PE'; base: string; kp: string }) {
  const q = useQuery({ queryKey: [kp + '-opt', side], queryFn: () => get<OptData>(`${base}/option?side=${side}`), refetchInterval: 2_000, retry: 1 })
  const d = q.data, call = side === 'CE', o = d?.option
  return (
    <div className="card" style={{ margin: 0 }}>
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <div className="row" style={{ alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Tag text={`${call ? 'CALL' : 'PUT'} · 3 MIN`} bg={call ? '#15803d' : '#b91c1c'} />
          <b style={{ fontSize: 17 }}>{o ? `${call ? 'CALL' : 'PUT'} ${num(o.strike)}` : `ATM ${call ? 'CALL' : 'PUT'}`}</b>
          {o?.held && <span style={{ background: '#fef3c7', color: '#92400e', borderRadius: 999, padding: '2px 10px', fontSize: 12, fontWeight: 700 }}>open trade</span>}
        </div>
        <b style={{ fontSize: 17, fontVariantNumeric: 'tabular-nums' }}>{d?.ltp != null ? `₹${d.ltp.toFixed(2)}` : '–'}</b>
      </div>
      <div className="sub" style={{ marginTop: 4 }}>{o ? `${o.held ? 'the option bought' : 'ATM'} · ${o.symbol} · Heikin Ashi, no wicks · its LOW, HIGH and the entry are read on this chart` : `the ATM ${call ? 'call' : 'put'} appears in market hours`}</div>
      <HaChart d={d} fitKey={`${side}-${o?.symbol ?? ''}`} height={300} showRsi={false} />
    </div>
  )
}

function phaseText(side: 'CE' | 'PE', s: Side, r: Rules) {
  const n = side === 'CE' ? 'CALL' : 'PUT'
  if (s.plan) return <>READY · BUY the ATM {n} the moment its premium trades above <b>{num(s.plan.entry)}</b> · SL <b style={{ color: 'var(--danger)' }}>{num(s.plan.stop)}</b> ({num(s.plan.risk_pts)} pts) · 70% at <b>{num(s.plan.target)}</b></>
  if (s.phase === 'low') return <>NIFTY RSI {side === 'CE' ? `≤ ${r.near}` : `≥ ${r.near_ob}`} seen · the {n}'s LOW so far <b>{num(s.low)}</b> · waiting for a green Heikin Ashi candle to confirm it</>
  if (s.phase === 'up') return <>LOW <b>{num(s.low)}</b> confirmed · HIGH forming <b>{num(s.high)}</b> · waiting for the first red Heikin Ashi candle</>
  return <>Waiting for NIFTY's RSI {side === 'CE' ? `${r.oversold} or near (≤ ${r.near})` : `${r.overbought} or near (≥ ${r.near_ob})`}</>
}

const GREEN = '#15803d', RED = '#b91c1c', SKY = '#0284c7'
const tileBox = { background: 'var(--surface-2, #f4f6fa)', border: '1px solid var(--border, #e3e8f0)', borderRadius: 12, padding: '10px 14px' }

function Tile({ label, value, color, big = true }: { label: string; value: React.ReactNode; color?: string; big?: boolean }) {
  return <div style={tileBox}><div className="sub" style={{ fontSize: 12, textTransform: 'uppercase', letterSpacing: 0.6 }}>{label}</div>
    <div style={{ fontSize: big ? 22 : 16, fontWeight: 800, color, marginTop: 2, fontVariantNumeric: 'tabular-nums' }}>{value}</div></div>
}

function RuleCard({ title, color, steps }: { title: string; color: string; steps: React.ReactNode[] }) {
  return (
    <div style={{ ...tileBox, borderLeft: `5px solid ${color}`, padding: '12px 16px' }}>
      <div style={{ fontWeight: 800, color, letterSpacing: 0.5, marginBottom: 6 }}>{title}</div>
      <ol style={{ margin: 0, paddingLeft: 20, lineHeight: 1.55, fontSize: 14.5 }}>{steps.map((x, i) => <li key={i}>{x}</li>)}</ol>
    </div>
  )
}

/** One side's setup as steps: RSI zone -> first swing -> second swing -> ready (the current step lit). */
function Track({ side, s, r }: { side: 'CE' | 'PE'; s: Side; r: Rules }) {
  const call = side === 'CE', color = call ? GREEN : RED
  const at = s.phase === 'wait' ? 3 : s.phase === 'up' ? 2 : s.phase === 'low' ? 1 : 0
  const steps = [call ? `NIFTY RSI ≤ ${r.near}` : `NIFTY RSI ≥ ${r.near_ob}`, `LOW ${s.low != null ? num(s.low) : ''}`, `HIGH ${s.high != null ? num(s.high) : ''}`, `BUY ${call ? 'CALL' : 'PUT'} above HIGH`]
  return (
    <div style={{ ...tileBox, padding: '12px 16px' }}>
      <div className="row" style={{ gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
        <Tag text={call ? 'CALL' : 'PUT'} bg={color} />
        {s.symbol && <span className="sub">{s.symbol} · ₹{num(s.ltp)}</span>}
        {steps.map((t, i) => (
          <span key={i} className="row" style={{ alignItems: 'center', gap: 8 }}>
            <span style={{ padding: '4px 10px', borderRadius: 999, fontSize: 13, fontWeight: 700, whiteSpace: 'nowrap',
              background: i < at ? 'var(--surface, #fff)' : i === at ? color : 'transparent', color: i === at ? '#fff' : i < at ? color : 'var(--text-muted, #8a96a8)',
              border: `1px solid ${i <= at ? color : 'var(--border, #dfe4ec)'}` }}>{i < at ? '✓ ' : ''}{t.trim()}</span>
            {i < steps.length - 1 && <span className="sub">→</span>}
          </span>
        ))}
      </div>
      <div style={{ marginTop: 8, fontSize: 14.5 }}>{phaseText(side, s, r)}</div>
    </div>
  )
}

/** RSI Reversal · Heikin Ashi (owner, 24 Dec 2026): NIFTY 3-minute HA + RSI(28); oversold -> LOW -> HIGH -> its break = BUY the ATM call,
 * overbought -> the mirror with the ATM put; 70% out at 1:1.15, the rest on the original stop until 15:15. PAPER only. */
export default function RsiHaPage({ base = '/api/rsi-ha', kp = 'rsi-ha', title = 'RSI Reversal · Heikin Ashi' }: { base?: string; kp?: string; title?: string } = {}) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: [kp], queryFn: () => get<RsiHaData>(base), refetchInterval: 3_000, retry: false })
  const ch = useQuery({ queryKey: [kp + '-chart'], queryFn: () => get<ChartData>(base + '/chart'), refetchInterval: 2_000, retry: 1 })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post(base + '/settings', b),
    onSuccess: () => qc.invalidateQueries({ queryKey: [kp] }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>{title}</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const r = d.rules, p = d.position
  const zone = d.rsi == null ? undefined : d.rsi <= r.near ? GREEN : d.rsi >= r.near_ob ? RED : undefined
  const grid = (min: number) => ({ display: 'grid', gridTemplateColumns: `repeat(auto-fit, minmax(${min}px, 1fr))`, gap: 12 })
  return (
    <div className="page">
      <div className="card" style={{ borderTop: `4px solid ${SKY}` }}>
        <div className="row" style={{ alignItems: 'center', gap: 12, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>{title} · NIFTY {r.tf}-min · PAPER</h2>
            <div className="sub" style={{ marginTop: 4 }}>NIFTY's RSI({r.rsi}) arms it (≤ {r.near} CALL · ≥ {r.near_ob} PUT); the LOW, the HIGH and the entry are on the ATM CALL's / PUT's own {r.tf}-min premium chart · Heikin Ashi, no wicks: every level is the Heikin Ashi body</div>
          </div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <div style={{ ...grid(140), marginTop: 14 }}>
          <Tile label="NIFTY" value={num(d.nifty)} />
          <Tile label={`NIFTY RSI (${r.rsi})`} value={<>{num(d.rsi)}{zone && <span style={{ fontSize: 12, marginLeft: 6 }}>{zone === GREEN ? 'OVERSOLD' : 'OVERBOUGHT'}</span>}</>} color={zone} />
          <Tile label="Trades / wins" value={`${d.count} / ${d.wins}`} />
          <Tile label="Net after costs" value={rs(d.net)} color={tone(d.net)} />
          <Tile label="Status" value={d.enabled ? 'ON' : 'OFF'} color={d.enabled ? 'var(--success)' : 'var(--danger)'} />
        </div>
        <div className="row" style={{ gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 12 }}>
          <span className="sub">Capital {rs(d.capital)} · risk {d.risk_pct}% = {rs(d.capital * d.risk_pct / 100)} a trade</span>
          <input className="input" style={{ width: 130 }} placeholder="new capital" value={cap} onChange={(e) => setCap(e.target.value.replace(/[^0-9]/g, ''))} />
          <input className="input" style={{ width: 80 }} placeholder="risk %" value={risk} onChange={(e) => setRisk(e.target.value.replace(/[^0-9.]/g, ''))} />
          <button className="btn" disabled={(!cap && !risk) || settings.isPending}
            onClick={() => { settings.mutate({ ...(cap ? { capital: Number(cap) } : {}), ...(risk ? { risk_pct: Number(risk) } : {}) }); setCap(''); setRisk('') }}>Save</button>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Rules</h3>
        <div style={grid(280)}>
          <RuleCard title="CALL · NIFTY OVERSOLD" color={GREEN} steps={[<>NIFTY's RSI ≤ {r.near} (near {r.oversold})</>, <>then on the ATM <b>call's</b> own chart:</>, <>LOW · the first <b>green</b> HA confirms it</>,
            <>HIGH · the first <b>red</b> HA confirms it</>, <>a small pullback</>, <>premium above the HIGH → <b>BUY that call at once</b></>, <>SL = its LOW</>]} />
          <RuleCard title="PUT · NIFTY OVERBOUGHT" color={RED} steps={[<>NIFTY's RSI ≥ {r.near_ob} (near {r.overbought})</>, <>then on the ATM <b>put's</b> own chart:</>, <>LOW · the first <b>green</b> HA confirms it</>,
            <>HIGH · the first <b>red</b> HA confirms it</>, <>a small pullback</>, <>premium above the HIGH → <b>BUY that put at once</b></>, <>SL = its LOW</>]} />
          <RuleCard title="EXIT · SIZE · TIME" color={SKY} steps={[<>1:{r.rr} → sell <b>{r.book_pct}%</b></>, <>the rest: original SL, or {r.exit_at}</>,
            <>SL broken before the entry → that swing is cancelled</>, <>{d.risk_pct}% of capital ÷ (premium SL pts × lot)</>,
            <>ATM, nearest weekly expiry · one trade at a time</>, <>no entry after {r.last_entry} · out at {r.exit_at}</>]} />
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Setups now</h3>
        <div style={{ display: 'grid', gap: 10 }}>
          <Track side="CE" s={d.sides.CE} r={r} />
          <Track side="PE" s={d.sides.PE} r={r} />
        </div>
      </div>

      {p && (
        <div className="card" style={{ borderLeft: `5px solid ${p.side === 'CE' ? GREEN : RED}` }}>
          <h3 style={{ marginTop: 0 }}>Open trade (paper) · BUY ATM {p.side === 'CE' ? 'CALL' : 'PUT'} · {p.symbol}</h3>
          <div style={grid(140)}>
            <Tile big={false} label="Bought" value={`${p.entered.slice(11, 16)} @ ${num(p.entry)}`} />
            <Tile big={false} label="Now" value={num(p.ltp)} />
            <Tile big={false} label="Lots (open)" value={`${p.lots} (${p.left})`} />
            <Tile big={false} label="Entry level (HIGH)" value={num(p.level)} />
            <Tile big={false} label="SL (premium LOW)" value={num(p.stop)} color="var(--danger)" />
            <Tile big={false} label={`1:${r.rr} · ${p.book_lots} lots`} value={p.legs.length ? 'booked' : num(p.target)} />
            <Tile label="P&L (booked + open)" value={rs(p.open_pnl)} color={tone(p.open_pnl)} />
          </div>
          {p.exit_due && <p className="sub" style={{ color: 'var(--danger)' }}>Exit ({p.exit_due}) waits for an option price</p>}
        </div>
      )}

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text="INDEX · NIFTY · 3 MIN · HEIKIN ASHI" bg="#0369a1" />Its RSI arms the setups · the entry is on the option charts below{ch.data?.ltp != null ? ` · ${num(ch.data.ltp)}` : ''}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}><Countdown tf={3} /><span className="sub">3 min · live</span></span>
        </div>
        <HaChart d={ch.data} fitKey="nifty" height={320} />
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 16, marginBottom: 16 }}>
        <OptChart side="CE" base={base} kp={kp} />
        <OptChart side="PE" base={base} kp={kp} />
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>History (paper)</h3>
        <p className="sub" style={{ margin: '6px 0 0' }}>{d.count} trades · {d.wins} wins · P&amp;L <b style={{ color: tone(d.gross) }}>{rs(d.gross)}</b> · costs (est.) {rs(-d.charges)} · net <b style={{ color: tone(d.net) }}>{rs(d.net)}</b></p>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Side</th><th>Option</th><th>Lots</th><th>Buy @</th><th>Exits</th><th>HIGH → SL</th><th>Result</th><th>P&amp;L</th><th>Net</th></tr></thead>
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
