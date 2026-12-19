import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { get, post } from '../../lib/api'
import { Candles, Countdown, Tag, type Candle, type Line } from './OneRedPage'

interface Row { stock: string; price: number; rsi_m: number | null; rsi_w: number | null; rsi_d: number | null; rsi_1h: number | null; rsi_15: number | null
  rsi_5: number | null; ath: number; ath_gap: number | null; vol_x: number | null; big_ok: boolean; ath_ok: boolean; vol_ok: boolean; live: boolean
  rsi5_ok: boolean; fut_symbol: string; lot: number; fut_ltp: number | null; greens: number; setup: { t: string; high: number; low: number; rsi5?: number } | null }
interface Pos { stock: string; symbol: string; entered: string; entry: number; stop: number; target: number; lots: number; qty: number; risk_rs: number
  margin_rs: number; level: number; lock?: string | null; next?: string; ltp: number | null; open_pnl: number | null; source: string }
interface Trade { id: string; stock: string; symbol: string; entered: string; exited: string; entry: number; exit: number; lots: number; qty: number
  why: string; pnl: number; charges: number; slippage: number; source: string }
interface Data { source: string; source_running: boolean; status: { phase?: string; error?: string | null; daily_done?: number; daily_total?: number; last_scan?: string | null }
  pool: number; enabled: boolean; capital: number; risk_pct: number; rows: Row[]; positions: Pos[]; trades: Trade[]; count: number; wins: number
  gross: number; charges: number; slippage: number; net: number; log: { t: string; msg: string }[]; signal_log: { t: string; msg: string }[]
  rules: { big_rsi: number; rsi5: [number, number][]; ath_pct: number; vol_x: number; max_open: number; margin_pct: number; tf: number; last_entry: string; exit_at: string } }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined, d = 2) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: d }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const ok = (b: boolean) => ({ color: b ? 'var(--success)' : 'var(--danger)', fontWeight: 600 })
const why = (w: string) => (w === 'STOP' ? 'Stop-loss' : w.startsWith('TRAIL') ? `Trail ${w.slice(6)} locked` : w === '15:15' ? '15:15 exit' : w)
interface ChartData { stock: string; symbol: string | null; source: string; candles: Candle[]; day: string | null; ltp: number | null; lines: Line[]; tf: number }
const r1 = (v: number | null, min: number) => <span style={ok(v != null && v > min)}>{num(v, 1)}</span>

/** One Red Stocks (owner, 19 Dec 2026): bullish F&O stocks picked live (RSI > 60 on 15m, 1h, daily, weekly, monthly; near the all-time high;
 * volume shocker), One Red on the stock future's 5-minute candles when the 5-minute RSI is near 40. On the person's own data source. PAPER only. */
export default function RedStocksPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['red-stocks'], queryFn: () => get<Data>('/api/red-stocks'), refetchInterval: 3_000, retry: false })
  const settings = useMutation({ mutationFn: (b: { enabled?: boolean; capital?: number; risk_pct?: number }) => post('/api/red-stocks/settings', b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['red-stocks'] }) })
  const [cap, setCap] = useState('')
  const [risk, setRisk] = useState('')
  const [all, setAll] = useState(false)
  const [pick, setPick] = useState<string | null>(null)
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>One Red Stocks</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const live = d.rows.filter((r) => r.live)
  const shown = all ? d.rows : live
  const src = d.source === 'sahi' ? 'Sahi' : 'Angel One'
  const s = d.status
  const stocks = [...new Set([...d.positions.map((p) => p.stock), ...d.rows.filter((r) => r.setup).map((r) => r.stock), ...live.map((r) => r.stock),
    ...d.trades.map((t) => t.stock)])]
  const cur = pick && stocks.includes(pick) ? pick : stocks[0]
  const pnlOf = (x: string) => d.trades.filter((t) => t.stock === x).reduce((a, t) => a + t.pnl - t.charges - t.slippage, 0) + (d.positions.find((p) => p.stock === x)?.open_pnl ?? 0)

  return (
    <div className="page">
      <div className="card" style={{ borderLeft: '4px solid #7c3aed' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>One Red Stocks · Stock Futures · PAPER</h2>
            <div className="sub">Live list: RSI &gt; {d.rules.big_rsi} on 15 min, 1 hour, daily, weekly and monthly · within {d.rules.ath_pct}% of the all-time high ·
              volume shocker (today ≥ {d.rules.vol_x}× the 20-day average for this time of day). Trade: One Red on the future's {d.rules.tf}-min candles when the {d.rules.tf}-min RSI
              is {d.rules.rsi5.map(([a, b]) => `${a}–${b}`).join(' or ')} → BUY the future above the red high, only in the candle right after the red (no follow-through: it must open above the red low and not go more than 1 point below it), stop = red low, trail 1:1.5, 1:2, 1:3 … · no entry after {d.rules.last_entry}, exit {d.rules.exit_at} ·
              lots = {d.risk_pct}% of capital ÷ (stop × lot), margin ≤ capital ÷ {d.rules.max_open} · at most {d.rules.max_open} trades open</div>
          </div>
          <button className={d.enabled ? 'btn' : 'btn primary'} disabled={settings.isPending} onClick={() => settings.mutate({ enabled: !d.enabled })}>
            {d.enabled ? 'Switch OFF' : 'Switch ON (paper)'}</button>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div><div className="sub">Data</div><b>{src}{d.source_running ? '' : ' (not running)'}</b></div>
          <div><div className="sub">Scan</div><b>{s.phase === 'daily' ? `daily ${s.daily_done}/${s.daily_total}` : s.phase ?? 'idle'}</b>{s.last_scan ? <span className="sub"> · 5-min at {s.last_scan}</span> : null}</div>
          <div><div className="sub">Pool / live</div><b>{d.pool} / {live.length}</b></div>
          <div><div className="sub">Trades / wins</div><b>{d.count} / {d.wins}</b></div>
          <div><div className="sub">P&amp;L (paper)</div><b style={{ color: tone(d.gross) }}>{rs(d.gross)}</b></div>
          <div><div className="sub">Net after costs (est.)</div><b style={{ fontSize: 20, color: tone(d.net) }}>{rs(d.net)}</b></div>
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
        {stocks.length > 0 && <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginTop: 10 }}>
          {stocks.map((x) => <span key={x} onClick={() => setPick(x)} style={{ cursor: 'pointer', padding: '3px 10px', borderRadius: 12, fontSize: 13, fontWeight: 600,
            background: 'var(--surface-2, #eef1f6)' }}>{x} <span style={{ color: tone(pnlOf(x)) }}>{rs(pnlOf(x))}</span></span>)}
        </div>}
        {s.error && <p className="sub" style={{ color: 'var(--danger)', marginTop: 6 }}>Last scan problem: {s.error}</p>}
        <p className="sub" style={{ marginTop: 6 }}>Your data source is {src} (change it in your settings): the list, the prices and your trades all come from it.</p>
      </div>

      <div className="row" style={{ gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
        {stocks.length === 0 ? <span className="sub">No stock yet: the stocks appear here once they are on the live list, have a setup, or were traded.</span>
          : stocks.map((x) => <button key={x} className={x === cur ? 'btn primary' : 'btn'} onClick={() => setPick(x)}>{x}</button>)}
      </div>
      {cur && <StockPanel d={d} stock={cur} />}

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}>{all ? `Pool (${d.rows.length})` : `Live list (${live.length})`}</h3>
          <button className="btn" onClick={() => setAll(!all)}>{all ? 'Show the live list only' : `Show the whole pool (${d.rows.length})`}</button>
        </div>
        {shown.length === 0 ? <p className="sub">{d.rows.length ? 'No stock meets every rule right now.' : 'The list appears once the scan has run (trading days, from 09:00).'}</p> : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Stock</th><th>Price</th><th>RSI M</th><th>RSI W</th><th>RSI D</th><th>RSI 1h</th><th>RSI 15m</th><th>RSI 5m</th><th>From high</th><th>Volume ×</th>
                <th>Future</th><th>Setup</th></tr></thead>
              <tbody>{shown.map((r) => (
                <tr key={r.stock} style={r.live ? { background: 'rgba(10,138,88,0.07)' } : undefined}>
                  <td><b>{r.stock}</b>{r.live ? ' ✓' : ''}</td><td>{num(r.price)}</td>
                  <td>{r1(r.rsi_m, d.rules.big_rsi)}</td><td>{r1(r.rsi_w, d.rules.big_rsi)}</td><td>{r1(r.rsi_d, d.rules.big_rsi)}</td>
                  <td>{r1(r.rsi_1h, d.rules.big_rsi)}</td><td>{r1(r.rsi_15, d.rules.big_rsi)}</td>
                  <td><span style={ok(r.rsi5_ok)}>{num(r.rsi_5, 1)}</span></td>
                  <td><span style={ok(r.ath_ok)}>{r.ath_gap != null ? `${num(r.ath_gap, 1)}%` : '–'}</span></td>
                  <td><span style={ok(r.vol_ok)}>{r.vol_x != null ? `${num(r.vol_x, 1)}×` : '–'}</span></td>
                  <td>{r.fut_symbol} · {num(r.fut_ltp)}</td>
                  <td>{r.setup ? `red ${r.setup.t.slice(11)}: BUY > ${num(r.setup.high)}, SL ${num(r.setup.low)}` : r.live ? `green run ${r.greens}` : '–'}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>

    </div>
  )
}

/** One stock (owner, 19 Dec 2026: "alag alag stock dikhe ... or chart bhi dikhe"): its future now (open trade or setup), its live checks, the
 * future's 5-minute chart with the trade's or the setup's lines, and its own trades. */
function StockPanel({ d, stock }: { d: Data; stock: string }) {
  const q = useQuery({ queryKey: ['red-stocks-chart', stock], queryFn: () => get<ChartData>(`/api/red-stocks/chart?stock=${encodeURIComponent(stock)}`), refetchInterval: 3_000, retry: 1 })
  const c = q.data
  const p = d.positions.find((x) => x.stock === stock)
  const r = d.rows.find((x) => x.stock === stock)
  const tr = d.trades.filter((t) => t.stock === stock)
  const net = tr.reduce((a, t) => a + t.pnl - t.charges - t.slippage, 0)
  const ltp = c?.ltp ?? p?.ltp ?? r?.fut_ltp ?? null
  const today = c?.day && c.day === new Date(Date.now() + 19_800_000).toISOString().slice(0, 10)
  return (
    <>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 12 }}>
          <div>
            <div className="sub" style={{ letterSpacing: 1, fontWeight: 600 }}>ONE RED · {stock} FUTURES · {d.rules.tf} MIN</div>
            <div className="row" style={{ gap: 12, alignItems: 'center', marginTop: 6, flexWrap: 'wrap' }}>
              <b style={{ color: p ? 'var(--success)' : 'inherit' }}>{p ? 'OPEN' : 'FLAT'}</b>
              <b style={{ fontSize: 18 }}>{c?.symbol ?? p?.symbol ?? r?.fut_symbol ?? '–'}</b>
              {r && <span className="sub">lot {r.lot}</span>}
              {r ? <span className="sub">{r.live ? 'on the live list ✓' : 'not on the live list now'}</span> : <span className="sub">not in today's pool</span>}
            </div>
          </div>
          <div style={{ textAlign: 'right' }}><div className="sub">{stock} FUT</div><b style={{ fontSize: 20 }}>{num(ltp)}</b></div>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap' }}>
          {p ? <>
            <div><div className="sub">Bought</div><b>{p.entered.slice(11, 16)} @ {num(p.entry)}</b></div>
            <div><div className="sub">Lots (qty)</div><b>{p.lots} ({p.qty})</b></div>
            <div><div className="sub">Stop now</div><b style={{ color: 'var(--danger)' }}>{num(p.stop)}{p.lock ? ` (${p.lock} locked)` : ''}</b></div>
            <div><div className="sub">Next level {p.next}</div><b>{num(p.target)}</b></div>
            <div><div className="sub">Margin (est.)</div><b>{rs(p.margin_rs)}</b></div>
            <div><div className="sub">Open P&amp;L</div><b style={{ fontSize: 20, color: tone(p.open_pnl) }}>{rs(p.open_pnl)}</b></div>
          </> : r?.setup ? <>
            <div><div className="sub">Red candle</div><b>{r.setup.t.slice(11)}</b></div>
            <div><div className="sub">BUY above</div><b style={{ color: 'var(--success)' }}>{num(r.setup.high)}</b></div>
            <div><div className="sub">Stop</div><b style={{ color: 'var(--danger)' }}>{num(r.setup.low)}</b></div>
          </> : <div className="sub">Waiting for a setup{r?.live ? ` · green run ${r.greens}` : ''}.</div>}
          <div><div className="sub">Trades · net (est.)</div><b>{tr.length} · <span style={{ color: tone(net) }}>{rs(net)}</span></b></div>
        </div>
        {r && <div className="sub" style={{ marginTop: 8 }}>RSI M {r1(r.rsi_m, d.rules.big_rsi)} · W {r1(r.rsi_w, d.rules.big_rsi)} · D {r1(r.rsi_d, d.rules.big_rsi)} · 1h {r1(r.rsi_1h, d.rules.big_rsi)}
          {' '}· 15m {r1(r.rsi_15, d.rules.big_rsi)} · 5m <span style={ok(r.rsi5_ok)}>{num(r.rsi_5, 1)}</span> · from high <span style={ok(r.ath_ok)}>{r.ath_gap != null ? `${num(r.ath_gap, 1)}%` : '–'}</span>
          {' '}· volume <span style={ok(r.vol_ok)}>{r.vol_x != null ? `${num(r.vol_x, 1)}×` : '–'}</span></div>}
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}><Tag text={`FUTURE · ${d.rules.tf} MIN`} bg="#7c3aed" />{c?.symbol ?? stock}{ltp != null ? ` · ${num(ltp)}` : ''}</h3>
          <span className="row" style={{ gap: 8, alignItems: 'center' }}>{today && <Countdown tf={d.rules.tf} />}
            <span className="sub">{c?.day ? (today ? 'live' : `last session ${c.day}`) : 'loading'}{c?.source ? ` · ${c.source}` : ''}</span></span>
        </div>
        {c && c.candles.length === 0 && <p className="sub">The candles appear in a few seconds (asked from {c.source}).</p>}
        <Candles candles={c?.candles ?? []} lines={c?.lines ?? []} fitKey={`${stock}-${c?.day ?? ''}`} height={340} />
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}>{stock} · trades (paper)</h3>
          <span className="sub">{tr.length} trades · {tr.filter((t) => t.pnl > 0).length} wins · net <b style={{ color: tone(net) }}>{rs(net)}</b></span>
        </div>
        {tr.length === 0 ? <p className="sub">No {stock} trade yet.</p> : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Future</th><th>Lots (qty)</th><th>Buy @</th><th>Sell @</th><th>Result</th><th>P&amp;L</th><th>Costs (est.)</th><th>Net</th><th>Data</th></tr></thead>
              <tbody>{tr.map((t) => (
                <tr key={t.id}><td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td>{t.symbol}</td>
                  <td>{t.lots} ({t.qty})</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td><td>{why(t.why)}</td>
                  <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td><td>{rs(-(t.charges + t.slippage))}</td>
                  <td style={{ color: tone(t.pnl - t.charges - t.slippage), fontWeight: 700 }}>{rs(t.pnl - t.charges - t.slippage)}</td>
                  <td>{t.source === 'sahi' ? 'Sahi' : 'Angel One'}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>
    </>
  )
}
