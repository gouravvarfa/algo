import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createChart, type AutoscaleInfo, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts'
import { useEffect, useMemo, useRef, useState } from 'react'
import { post } from '../../lib/api'
import { KEEP } from '../../lib/warm'
import { CHANNEL_KEY, loadChannel } from './load'

interface Candle { time: number; open: number; high: number; low: number; close: number }
interface Line { price: number; title: string; color: string }
interface Seg { from: number; to: number; a: number; b: number; color: string }
interface Break { t: string; side: 'CALL' | 'PUT'; entry: number; stop: number; target: number; upper: number; lower: number; start: string; slope: number }
interface Setup { t: string; kind: string; run_t: string; high: number; low: number; mirror: boolean; state: string; break?: Break }
interface Pos { entered: string; kind: string; setup: string; side: string; symbol: string; entry: number; fut_entry: number; stop: number; target: number
  lots: number; qty: number; risk_rs: number; premium_rs: number; ltp: number | null; fut: number | null; open_pnl: number | null; exit_due?: string }
interface Trade { id: string; entered: string; exited: string; kind: string; side: string; symbol: string; entry: number; exit: number; fut_entry: number
  fut_exit: number | null; lots: number; qty: number; why: string; pnl: number; charges: number; slippage: number }
interface Data { enabled: boolean; capital: number; risk_pct: number; lot_size: number; future: { symbol: string; ltp: number | null } | null
  lines: { price: number; touches: number }[]; setups: Setup[]; position: Pos | null; trades: Trade[]; booked: number; net: number; wins: number; count: number
  options?: Record<'CALL' | 'PUT', { symbol: string; ltp: number | null; held: boolean; candles: Candle[] }>; live_channels?: { start: string; t: string; upper: number; lower: number; slope: number; kind: string }[]; signal_log: { t: string; msg: string }[]; log: { t: string; msg: string }[]; candles15: Candle[]; candles15_hist?: Candle[] | null; candles3: Candle[]
  rules: { run_greens: number; run_points: number; rr: number; last_break: string; exit_at: string; delta: number }
  source?: string; lines_from?: string; speed?: { boundaries: number; last_us: number | null; max_us: number; entries: number }; keys?: { hist: string; trades: string } }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
/** 'YYYY-MM-DD HH:MM' (IST) -> the chart's time (IST wall clock as UTC seconds). */
const ts = (s: string) => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10), +s.slice(11, 13), +s.slice(14, 16)) / 1000

/** A candle chart with flat price lines and sloped segments (the channel). */
function Chart({ candles, lines, segs, fitKey, height }: { candles: Candle[]; lines: Line[]; segs: Seg[]; fitKey: string; height: number }) {
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const segSeries = useRef<ISeriesApi<'Line'>[]>([])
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
      autoscaleInfoProvider: (base: () => AutoscaleInfo | null) => {
        const r = base()
        const ps = prices.current
        if (!r || !r.priceRange || !ps.length) return r
        return { ...r, priceRange: { minValue: Math.min(r.priceRange.minValue, ...ps), maxValue: Math.max(r.priceRange.maxValue, ...ps) } }
      } })
    chart.current = c
    key.current = ''
    return () => { c.remove(); chart.current = null; series.current = null; pls.current = []; segSeries.current = [] }
  }, [])

  useEffect(() => {
    const s = series.current, c = chart.current
    if (!s || !c) return
    s.setData(candles.map((x) => ({ ...x, time: x.time as UTCTimestamp })))
    if (fitKey !== key.current && candles.length) { key.current = fitKey; c.timeScale().fitContent() }
    prices.current = lines.map((l) => l.price)
    pls.current.forEach((pl) => s.removePriceLine(pl))
    pls.current = lines.map((l) => s.createPriceLine({ price: l.price, color: l.color, lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: l.title }))
    segSeries.current.forEach((x) => c.removeSeries(x))
    segSeries.current = segs.filter((g) => g.to > g.from).map((g) => {
      const ls = c.addLineSeries({ color: g.color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false })
      ls.setData([{ time: g.from as UTCTimestamp, value: g.a }, { time: g.to as UTCTimestamp, value: g.b }])
      return ls
    })
  }, [candles, lines, segs, fitKey])

  return <div ref={host} style={{ height, marginTop: 8 }} />
}

const STATE: Record<string, string> = { watching: 'watching the 3-min channel' }

/** Channel Break (owner, 22 Dec 2026): NIFTY future 15-minute setups (One Red, One Green, resistance rejection), the 3-minute channel
 * break picks the side (above = ATM CALL, below = ATM PUT); stop beyond the other side of the channel, 1:2, out 15:15. PAPER only. */
export default function ChannelPage() {
  const qc = useQueryClient()
  // fetched ahead by lib/warm.ts: the page opens from what is in hand; an unchanged history / trade list is not sent again (./load.ts)
  const q = useQuery({ queryKey: CHANNEL_KEY, queryFn: () => loadChannel<Data>(qc), refetchInterval: 3_000, retry: false, gcTime: KEEP })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post('/api/channel-break/settings', b),
    onSuccess: () => qc.invalidateQueries({ queryKey: CHANNEL_KEY }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const d = q.data
  const c15 = useMemo(() => (d ? [...(d.candles15_hist ?? []), ...d.candles15] : []), [d?.candles15_hist, d?.candles15])
  if (q.isError && !d) return <div className="page"><div className="card"><h2>Channel Break</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const p = d.position
  const segs: Seg[] = []
  const last = d.future?.ltp ?? c15[c15.length - 1]?.close ?? 0
  const srLines: Line[] = d.lines.map((l) => ({ price: l.price, title: `${l.price > last ? 'R' : 'S'} ${l.price} (${l.touches})`, color: l.price > last ? '#dc2626' : '#16a34a' }))
  const tradeLines: Line[] = p ? [{ price: p.fut_entry, title: `${p.side} ${p.lots} lots`, color: '#2563eb' }, { price: p.stop, title: 'SL', color: '#6b7280' },
    { price: p.target, title: '1:2', color: '#0a8a58' }] : []
  for (const c of d.live_channels ?? []) {
    const from = ts(c.start), to = ts(c.t) + 180 * 6, m = (to - from) / 180
    const atEnd = (v: number) => v + c.slope * 6
    segs.push({ from, to, a: c.upper - c.slope * (m - 6), b: atEnd(c.upper), color: '#f59e0b' }, { from, to, a: c.lower - c.slope * (m - 6), b: atEnd(c.lower), color: '#f59e0b' })
  }
  const shown = [...d.setups].reverse().find((s) => s.break) ?? null
  if (shown?.break) {
    const b = shown.break, from = ts(b.start), to = ts(b.t), m = (to - from) / 180
    segs.push({ from, to, a: b.upper - b.slope * m, b: b.upper, color: '#9333ea' }, { from, to, a: b.lower - b.slope * m, b: b.lower, color: '#9333ea' })
  }

  return (
    <div className="page">
      {q.isError && <div className="alert">Connection lost: showing the last data, trying again every 3 seconds.</div>}
      <div className="card" style={{ borderLeft: '4px solid #7c3aed' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>Channel Break · NIFTY Future · ATM Call / Put · PAPER</h2>
            <div className="sub">15-min setups on {d.future?.symbol ?? 'the NIFTY future'}: One Red ({d.rules.run_greens}+ greens, {d.rules.run_points}+ pts, then a red), One Green (the mirror), or a red candle
              rejected at a resistance → on 3-min candles the channel of that move: a close above it = BUY the ATM CALL, below = BUY the ATM PUT (until {d.rules.last_break}) ·
              stop 1 pt beyond the other side of the channel, target 1:{d.rules.rr} (on the future) · out {d.rules.exit_at} · one trade at a time ·
              lots = {d.risk_pct}% of capital ÷ ({d.rules.delta} × stop points × lot)</div>
          </div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">{d.future?.symbol ?? 'Future'}</div><b style={{ fontSize: 20 }}>{num(d.future?.ltp)}</b></div>
          <div><div className="sub">Booked (paper)</div><b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b></div>
          <div><div className="sub">Net of est. costs</div><b style={{ color: tone(d.net) }}>{rs(d.net)}</b></div>
          <div><div className="sub">Trades / wins</div><b>{d.count} / {d.wins}</b></div>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div><div className="sub">Data (future, index, options)</div><b>{d.source ?? 'Angel One'}</b></div>
          <div><div className="sub">Decision at a candle close</div><b>{d.speed?.last_us != null ? `${d.speed.last_us.toLocaleString('en-IN')} µs` : '–'}</b>
            {d.speed?.max_us ? <span className="sub"> (max {d.speed.max_us.toLocaleString('en-IN')} µs)</span> : null}</div>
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

      {p && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trade (paper)</h3>
          <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
            <div><div className="sub">Side</div><b style={{ color: p.side === 'CALL' ? 'var(--success)' : 'var(--danger)' }}>{p.side}</b></div>
            <div><div className="sub">Option</div><b>{p.symbol}</b></div>
            <div><div className="sub">Bought</div><b>{p.entered.slice(11, 16)} @ {num(p.entry)}</b></div>
            <div><div className="sub">Now</div><b>{num(p.ltp)}</b></div>
            <div><div className="sub">Lots (qty)</div><b>{p.lots} ({p.qty})</b></div>
            <div><div className="sub">Future in / now</div><b>{num(p.fut_entry)} / {num(p.fut)}</b></div>
            <div><div className="sub">Stop (future)</div><b style={{ color: 'var(--danger)' }}>{num(p.stop)}</b></div>
            <div><div className="sub">Target 1:2 (future)</div><b>{num(p.target)}</b></div>
            <div><div className="sub">Setup</div><b>{p.kind} {p.setup.slice(11)}</b></div>
            <div><div className="sub">Open P&amp;L</div><b style={{ fontSize: 20, color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
            {p.exit_due && <div className="sub" style={{ color: 'var(--danger)' }}>Exit ({p.exit_due}) waits for an option price</div>}
          </div>
        </div>
      )}

      <div className="card">
        <h3 style={{ margin: 0 }}>15 minute · {d.future?.symbol ?? 'NIFTY future'} · support / resistance</h3>
        <p className="sub" style={{ margin: '4px 0 0' }}>{d.lines.length ? `${d.lines.length} lines from ${d.lines_from || 'the 15-minute history'} before today` : 'The lines are worked out from the 15-minute history before today (loading).'}</p>
        <Chart candles={c15} lines={[...srLines, ...tradeLines]} segs={[]} fitKey="c15" height={360} />
      </div>

      <div className="card">
        <h3 style={{ margin: 0 }}>3 minute · today · {(d.live_channels ?? []).length ? `watching ${(d.live_channels ?? []).map((c) => c.kind).join(', ')} (orange)` : 'a channel appears when a setup is watched'}{shown ? ` · last break ${shown.kind} ${shown.t.slice(11)} (purple)` : ''}</h3>
        <Chart candles={d.candles3} lines={tradeLines} segs={segs} fitKey="c3" height={320} />
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 16 }}>
      {(['CALL', 'PUT'] as const).map((side) => {
        const o = d.options?.[side]
        const lines: Line[] = p && p.side === side ? [{ price: p.entry, title: `BUY ${p.lots} lots`, color: '#2563eb' }] : []
        return (
          <div className="card" key={side}>
            <h3 style={{ margin: 0 }}><span style={{ background: side === 'CALL' ? '#16a34a' : '#dc2626', color: '#fff', borderRadius: 6, padding: '3px 10px', marginRight: 10, fontSize: 13 }}>
              ATM {side} · 3 MIN</span>{o ? `${o.symbol}${o.held ? ' (open trade)' : ''}${o.ltp != null ? ` · ${num(o.ltp)}` : ''}` : 'loading…'}</h3>
            <Chart candles={o?.candles ?? []} lines={lines} segs={[]} fitKey={`${side}-${o?.symbol ?? ''}`} height={280} />
          </div>
        )
      })}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Today's setups</h3>
        {d.setups.length === 0 ? <p className="sub">None yet: waiting for a One Red, a One Green or a rejection at a resistance on the 15-minute future.</p> : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead><tr><th>15-min candle</th><th>Setup</th><th>High / low</th><th>State</th><th>3-min break</th><th>Side</th><th>Stop / target (future)</th></tr></thead>
              <tbody>{d.setups.map((s) => (
                <tr key={s.t + s.kind}>
                  <td>{s.t.slice(11)}</td><td>{s.kind}</td><td>{num(s.high)} / {num(s.low)}</td><td>{STATE[s.state] ?? s.state}</td>
                  <td>{s.break ? `${s.break.t.slice(11)} close ${num(s.break.entry)}` : '–'}</td>
                  <td style={{ color: s.break?.side === 'PUT' ? 'var(--danger)' : 'var(--success)', fontWeight: 700 }}>{s.break?.side ?? '–'}</td>
                  <td>{s.break ? `${num(s.break.stop)} / ${num(s.break.target)}` : '–'}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>History (paper)</h3>
        <p className="sub" style={{ margin: '6px 0 0' }}>{d.count} trades · {d.wins} wins · booked <b style={{ color: tone(d.booked) }}>{rs(d.booked)}</b> · net of est. costs <b style={{ color: tone(d.net) }}>{rs(d.net)}</b></p>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : (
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
        <h3 style={{ marginTop: 0 }}>What happened</h3>
        {[...d.log.map((x) => ({ ...x, who: 'you' })), ...d.signal_log.map((x) => ({ ...x, who: 'market' }))].sort((a, b) => b.t.localeCompare(a.t)).slice(0, 80)
          .map((x, i) => <div key={i} className="sub">{x.t.slice(5, 16)} · {x.msg}</div>)}
      </div>
    </div>
  )
}
