import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type AutoscaleInfo, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useRef, useState } from 'react'
import { get, post } from '../../lib/api'

interface Call { symbol: string; strike: number; expiry: string; ltp: number }
interface Plan { t: string; high: number; low: number; risk_pts: number; lots: number; qty: number; risk_rs: number; budget: number
  premium: number | null; premium_rs: number | null; target: number; cash_capped: boolean; call?: Call }
interface Pos { level?: number; lock?: string | null; next?: string; entered: string; symbol: string; strike: number; expiry: string; entry: number; nifty_entry: number; stop: number; target: number
  lots: number; qty: number; risk_rs: number; premium_rs: number; ltp: number | null; nifty: number | null; open_pnl: number | null; exit_due?: string }
interface Trade { id: string; entered: string; exited: string; symbol: string; entry: number; exit: number; nifty_entry: number; nifty_exit: number | null
  lots: number; qty: number; why: string; pnl: number; premium_rs: number; risk_rs: number; stop: number; level?: number }
interface Data { enabled: boolean; capital: number; risk_pct: number; lot_size: number; nifty: number | null; greens: number; setup: Plan | null
  position: Pos | null; trades: Trade[]; booked: number; wins: number; count: number; signal_log: { t: string; msg: string }[]; log: { t: string; msg: string }[]
  rules: { min_greens: number; rr: number; last_entry: string; exit_at: string; delta: number }; watch?: string | null }

interface Candle { time: number; open: number; high: number; low: number; close: number }
interface Line { price: number; title: string; color: string }
interface ChartData { call: { symbol: string; strike: number; expiry: string } | null; candles: Candle[]; entry: number | null; ltp?: number | null; held?: boolean
  lots?: number | null; qty?: number | null; source?: string; lines?: Line[]; nifty?: { candles: Candle[]; lines: Line[] } }

/** Time left in the forming 3-minute candle (candles start at 09:15 IST, which is on the 3-minute grid of the day), counting down every second. */
function Countdown() {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id) }, [])
  const left = 180 - (Math.floor(now / 1000 + 19_800) % 180)          // IST = UTC + 5:30
  const mm = Math.floor(left / 60), ss = String(left % 60).padStart(2, '0')
  return <span title="time left in this 3-minute candle" style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 700, fontSize: 14, padding: '2px 8px', borderRadius: 6,
    background: left <= 10 ? 'var(--danger)' : 'var(--surface-2, #eef1f6)', color: left <= 10 ? '#fff' : 'inherit' }}>⏱ {mm}:{ss}</span>
}

/** A big coloured label, so the option chart and the index chart are told apart at a glance. */
function Tag({ text, bg }: { text: string; bg: string }) {
  return <span style={{ background: bg, color: '#fff', borderRadius: 6, padding: '3px 10px', marginRight: 10, fontSize: 13, fontWeight: 700, letterSpacing: 0.5 }}>{text}</span>
}

/** One live candle chart with price lines (the lines are redrawn on every refresh; the view is fitted when `fitKey` changes). */
function Candles({ candles, lines, fitKey, height }: { candles: Candle[]; lines: Line[]; fitKey: string; height: number }) {
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const pls = useRef<IPriceLine[]>([])
  const key = useRef('')
  const prices = useRef<number[]>([])

  useEffect(() => {
    const el = host.current
    if (!el) return
    const css = getComputedStyle(document.documentElement)
    const v = (n: string, f: string) => css.getPropertyValue(n).trim() || f
    const border = v('--border', '#dfe4ec'), muted = v('--text-muted', '#66748a'), up = v('--success', '#0a8a58'), down = v('--danger', '#d02d3c')
    const c = createChart(el, { autoSize: true, layout: { background: { color: 'transparent' }, textColor: muted, fontSize: 11, attributionLogo: false },
      crosshair: { mode: 0 }, grid: { vertLines: { color: border }, horzLines: { color: border } }, rightPriceScale: { borderColor: border, minimumWidth: 70 },
      timeScale: { borderColor: border, timeVisible: true, secondsVisible: false, rightOffset: 4 } })
    series.current = c.addCandlestickSeries({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false,
      // the price scale also takes in the lines (entry, stop, next level): a line outside the candles' range is still on screen
      autoscaleInfoProvider: (base: () => AutoscaleInfo | null) => {
        const r = base()
        const ps = prices.current
        if (!r || !r.priceRange || !ps.length) return r
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...ps), maxValue: Math.max(r.priceRange.maxValue, ...ps) } }
      } })
    chart.current = c
    key.current = ''
    return () => { c.remove(); chart.current = null; series.current = null; pls.current = [] }
  }, [])

  useEffect(() => {
    const s = series.current
    if (!s) return
    s.setData(candles.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    if (fitKey !== key.current && candles.length) { key.current = fitKey; chart.current?.timeScale().fitContent() }
    prices.current = lines.map((l) => l.price)
    pls.current.forEach((pl) => s.removePriceLine(pl))
    pls.current = lines.map((l) => s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: l.title }))
  }, [candles, lines, fitKey])

  return <div ref={host} style={{ height, marginTop: 8 }} />
}

/** The ATM call (the open call while a trade is held) and NIFTY, 3-minute, live: the day's candles from the person's data source (Sahi or
 * Angel One) with the ticks moving the newest candle every 2 seconds; the lots, the buy price, the stop and the next level drawn as lines. */
function Charts() {
  const q = useQuery({ queryKey: ['one-red-chart'], queryFn: () => get<ChartData>('/api/one-red/chart?tf=3'), refetchInterval: 2_000, retry: 1 })
  const d = q.data
  const callLines: Line[] = d?.lines ?? (d?.entry != null ? [{ price: d.entry, title: `BUY ${d.lots} lots (${d.qty})`, color: '#2563eb' }] : [])
  return (
    <>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text="OPTION · CALL PREMIUM" bg="#7c3aed" />{d?.call ? `Trade chart (entry, SL, levels) · ${d.held ? 'open call' : 'ATM call'} ${d.call.symbol}` : 'Option chart · ATM call'}{d?.ltp != null ? ` · ${d.ltp.toFixed(2)}` : ''}
            {d?.held && d.lots ? ` · ${d.lots} lots (${d.qty})` : ''}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}><Countdown /><span className="sub">3 min · live{d?.source ? ` · ${d.source}` : ''}</span></span>
        </div>
        {d && !d.call && <p className="sub">The ATM call appears once NIFTY's option chain is live (market hours).</p>}
        <Candles candles={d?.candles ?? []} lines={callLines} fitKey={d?.call?.symbol ?? ''} height={320} />
      </div>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text="INDEX · NIFTY" bg="#0f766e" />NIFTY 50 spot (only to look at: no entry from this chart)</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}><Countdown /><span className="sub">3 min · live</span></span>
        </div>
        <Candles candles={d?.nifty?.candles ?? []} lines={d?.nifty?.lines ?? []} fitKey="nifty" height={320} />
      </div>
    </>
  )
}

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')

/** One Red (owner, 18 Dec 2026): NIFTY 3-minute "2+ greens then one red" setups, BUY the NIFTY ATM call above the red high.
 * Lots = risk% of the capital / (ATM delta x stop points x lot), shown the moment a setup forms. PAPER only. */
interface StudyTrade { strike: number; red: string; in: string; out: string; entry: number; stop0: number; exit: number; why: string; r: number; tags: Record<string, boolean> }
interface StudyReport { day: string; made: string; source: string; expiry?: string; strikes: number[]; trades: StudyTrade[]
  summary: { filter: string; trades: number; wins: number; total_r: number; avg_r: number | null }[] }

const FILTER_NAME: Record<string, string> = { all: 'No filter (all trades)', prem_ema40: 'Premium near EMA 40', prem_ema60: 'Premium near EMA 60',
  nifty_ema40: 'NIFTY near EMA 40', nifty_ema60: 'NIFTY near EMA 60', rsi40: 'RSI near 40 (35-45)', rsi60: 'RSI near 60 (55-65)', any_40_60: 'Any of the 40/60 supports' }

/** The day replayed after the close with each trade tagged by the "40 / 60" supports at its red candle (owner, 18 Dec 2026). Research only. */
function Study() {
  const q = useQuery({ queryKey: ['one-red-study'], queryFn: () => get<{ report: StudyReport | null }>('/api/one-red/study'), refetchInterval: 300_000 })
  const r = q.data?.report
  const tone = (x: number) => (x > 0 ? 'var(--success)' : x < 0 ? 'var(--danger)' : undefined)
  return (
    <div className="card">
      <h3 style={{ margin: 0 }}>Filter report · 40 / 60 support{r ? ` · ${r.day}` : ''}</h3>
      <div className="sub">The day's One Red trades replayed on the 3-min candles after 15:31, each tagged by the support at its red candle.
        1 R = the planned risk (1% of capital). One day is only a few trades: watch it over many days before keeping a filter.</div>
      {!r ? <p className="sub">The first report is made today after 15:31.</p> : (<>
        <table className="table" style={{ marginTop: 8 }}><thead><tr><th>Filter</th><th>Trades</th><th>Wins</th><th>Total R</th><th>Avg R</th></tr></thead>
          <tbody>{r.summary.map((x) => <tr key={x.filter}><td>{FILTER_NAME[x.filter] ?? x.filter}</td><td>{x.trades}</td><td>{x.wins}</td>
            <td style={{ color: tone(x.total_r), fontWeight: 600 }}>{x.total_r.toFixed(2)}</td><td>{x.avg_r == null ? '–' : x.avg_r.toFixed(2)}</td></tr>)}</tbody></table>
        <table className="table" style={{ marginTop: 8 }}><thead><tr><th>Strike</th><th>Red</th><th>In</th><th>Out</th><th>Buy</th><th>Stop</th><th>Sell</th><th>Result</th><th>R</th><th>Supports</th></tr></thead>
          <tbody>{r.trades.map((t, i) => <tr key={i}><td>{t.strike} CE</td><td>{t.red}</td><td>{t.in}</td><td>{t.out}</td><td>{t.entry.toFixed(2)}</td><td>{t.stop0.toFixed(2)}</td>
            <td>{t.exit.toFixed(2)}</td><td>{t.why}</td><td style={{ color: tone(t.r), fontWeight: 600 }}>{t.r.toFixed(2)}</td>
            <td className="sub">{Object.entries(t.tags).filter(([k, v]) => v && k !== 'any_40_60').map(([k]) => FILTER_NAME[k]).join(', ') || '–'}</td></tr>)}</tbody></table>
        <div className="sub">Data: {r.source} · calls {r.strikes.join(', ')} · made {r.made}</div>
      </>)}
    </div>
  )
}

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
            <div className="sub">Read on the ATM call's own 3-min premium chart{d.watch ? ` (${d.watch})` : ''}: {d.rules.min_greens}+ green candles, then one red → BUY that ATM call when its premium trades above the red high ·
              stop = red low (premium) · trailing: at 1:1.5 the stop locks at 1:1.5, then 1:2, 1:3, 1:4 … · a second red before the entry cancels · no entry after {d.rules.last_entry}, exit {d.rules.exit_at} ·
              lots = {d.risk_pct}% of capital ÷ (stop premium points × lot) · only the ATM call is bought, never a future</div>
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
            <div><div className="sub">BUY above (premium)</div><b style={{ color: 'var(--success)' }}>{num(s.high)}</b></div>
            <div><div className="sub">Stop (premium)</div><b style={{ color: 'var(--danger)' }}>{num(s.low)}</b></div>
            <div><div className="sub">1:1.5 (stop locks here)</div><b>{num(s.target)}</b></div>
            <div><div className="sub">Stop points</div><b>{num(s.risk_pts)}</b></div>
            <div><div className="sub">ATM call</div><b>{s.call ? `${s.call.symbol} @ ${num(s.call.ltp)}` : '–'}</b></div>
            <div><div className="sub">Lots (qty)</div><b style={{ fontSize: 20 }}>{s.lots} ({s.qty})</b></div>
            <div><div className="sub">Risk at stop</div><b>{rs(s.risk_rs)} of {rs(s.budget)}</b></div>
            <div><div className="sub">Premium used</div><b>{rs(s.premium_rs)}{s.premium_rs ? ` (${((s.premium_rs / d.capital) * 100).toFixed(1)}%)` : ''}</b></div>
            {s.cash_capped && <div className="sub" style={{ color: 'var(--danger)' }}>Lots cut to what the capital pays for</div>}
          </div>
        )}
      </div>

      <Charts />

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
            <div><div className="sub">Stop now (premium)</div><b style={{ color: 'var(--danger)' }}>{num(p.stop)}{p.lock ? ` (${p.lock} locked)` : ''}</b></div>
            <div><div className="sub">Next level {p.next ?? '1:1.5'}</div><b>{num(p.target)}</b></div>
            <div><div className="sub">Open P&amp;L</div><b style={{ fontSize: 20, color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
            {p.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({p.exit_due}) waits for a call price</div>}
          </div>
        </div>
      )}

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Log</h3>
        {[...d.log.map((x) => ({ ...x, me: true })), ...d.signal_log.map((x) => ({ ...x, me: false }))]
          .sort((a, b) => (a.t < b.t ? 1 : -1)).slice(0, 80)
          .map((x, i) => <div key={i} className="sub" style={{ fontWeight: x.me ? 600 : 400 }}>{x.t.slice(5, 16)} · {x.msg}</div>)}
      </div>
      <Study />
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}>History (paper)</h3>
          <span className="sub">{d.count} trades · {d.wins} wins · booked <b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b></span>
        </div>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Call</th><th>Lots (qty)</th><th>Buy @</th><th>Sell @</th><th>Premium</th><th>Risk</th>
                <th>NIFTY in → out</th><th>Stop at exit</th><th>Result</th><th>P&amp;L</th></tr></thead>
              <tbody>{d.trades.map((t) => (
                <tr key={t.id}>
                  <td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td>{t.symbol}</td>
                  <td>{t.lots} ({t.qty})</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td><td>{rs(t.premium_rs)}</td><td>{rs(t.risk_rs)}</td>
                  <td>{num(t.nifty_entry)} → {num(t.nifty_exit)}</td><td>{num(t.stop)}</td>
                  <td>{t.why === 'STOP' ? 'Stop-loss' : t.why.startsWith('TRAIL') ? `Trail ${t.why.slice(6)} locked` : t.why === '15:15' ? '15:15 exit' : t.why}</td>
                  <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
