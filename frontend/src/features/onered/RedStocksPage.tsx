import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { get, post } from '../../lib/api'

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
  rules: { big_rsi: number; rsi5: [number, number]; ath_pct: number; vol_x: number; max_open: number; margin_pct: number; tf: number; last_entry: string; exit_at: string } }

const rs = (v: number | null | undefined) => (v == null ? '–' : (v < 0 ? '-₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN'))
const num = (v: number | null | undefined, d = 2) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: d }))
const tone = (v: number | null | undefined) => ((v ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)')
const ok = (b: boolean) => ({ color: b ? 'var(--success)' : 'var(--danger)', fontWeight: 600 })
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
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>One Red Stocks</h2><p className="sub">Could not load. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const live = d.rows.filter((r) => r.live)
  const shown = all ? d.rows : live
  const src = d.source === 'sahi' ? 'Sahi' : 'Angel One'
  const s = d.status

  return (
    <div className="page">
      <div className="card" style={{ borderLeft: '4px solid #7c3aed' }}>
        <div className="row" style={{ alignItems: 'center', gap: 16, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>One Red Stocks · Stock Futures · PAPER</h2>
            <div className="sub">Live list: RSI &gt; {d.rules.big_rsi} on 15 min, 1 hour, daily, weekly and monthly · within {d.rules.ath_pct}% of the all-time high ·
              volume shocker (today ≥ {d.rules.vol_x}× the 20-day average for this time of day). Trade: One Red on the future's {d.rules.tf}-min candles when the {d.rules.tf}-min RSI
              is {d.rules.rsi5[0]}–{d.rules.rsi5[1]} → BUY the future above the red high, stop = red low, trail 1:1.5, 1:2, 1:3 … · no entry after {d.rules.last_entry}, exit {d.rules.exit_at} ·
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
        {s.error && <p className="sub" style={{ color: 'var(--danger)', marginTop: 6 }}>Last scan problem: {s.error}</p>}
        <p className="sub" style={{ marginTop: 6 }}>Your data source is {src} (change it in your settings): the list, the prices and your trades all come from it.</p>
      </div>

      {d.positions.length > 0 && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Open trades (paper)</h3>
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead><tr><th>Stock</th><th>Future</th><th>Bought</th><th>Lots (qty)</th><th>Now</th><th>Stop now</th><th>Next level</th><th>Margin</th><th>Open P&amp;L</th></tr></thead>
              <tbody>{d.positions.map((p) => (
                <tr key={p.stock}><td><b>{p.stock}</b></td><td>{p.symbol}</td><td>{p.entered.slice(11, 16)} @ {num(p.entry)}</td><td>{p.lots} ({p.qty})</td><td>{num(p.ltp)}</td>
                  <td style={{ color: 'var(--danger)' }}>{num(p.stop)}{p.lock ? ` (${p.lock} locked)` : ''}</td><td>{p.next} @ {num(p.target)}</td><td>{rs(p.margin_rs)}</td>
                  <td style={{ color: tone(p.open_pnl), fontWeight: 700 }}>{rs(p.open_pnl)}</td></tr>))}</tbody>
            </table>
          </div>
        </div>
      )}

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

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Log</h3>
        {[...d.log.map((x) => ({ ...x, me: true })), ...d.signal_log.map((x) => ({ ...x, me: false }))]
          .sort((a, b) => (a.t < b.t ? 1 : -1)).slice(0, 80)
          .map((x, i) => <div key={i} className="sub" style={{ fontWeight: x.me ? 600 : 400 }}>{x.t.slice(5, 16)} · {x.msg}</div>)}
      </div>

      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <h3 style={{ margin: 0 }}>History (paper)</h3>
          <span className="sub">{d.count} trades · {d.wins} wins · P&amp;L {rs(d.gross)} · charges {rs(-d.charges)} · slippage {rs(-d.slippage)} · net <b style={{ color: tone(d.net) }}>{rs(d.net)}</b></span>
        </div>
        {d.trades.length === 0 ? <p className="sub">No trade yet.</p> : (
          <div style={{ overflowX: 'auto', marginTop: 8 }}>
            <table className="table">
              <thead><tr><th>Day</th><th>In</th><th>Out</th><th>Stock</th><th>Future</th><th>Lots (qty)</th><th>Buy @</th><th>Sell @</th><th>Result</th><th>P&amp;L</th><th>Costs (est.)</th><th>Net</th><th>Data</th></tr></thead>
              <tbody>{d.trades.map((t) => (
                <tr key={t.id}><td>{t.entered.slice(5, 10)}</td><td>{t.entered.slice(11, 19)}</td><td>{t.exited.slice(11, 19)}</td><td><b>{t.stock}</b></td><td>{t.symbol}</td>
                  <td>{t.lots} ({t.qty})</td><td>{num(t.entry)}</td><td>{num(t.exit)}</td>
                  <td>{t.why === 'STOP' ? 'Stop-loss' : t.why.startsWith('TRAIL') ? `Trail ${t.why.slice(6)} locked` : t.why === '15:15' ? '15:15 exit' : t.why}</td>
                  <td style={{ color: tone(t.pnl), fontWeight: 600 }}>{rs(t.pnl)}</td><td>{rs(-(t.charges + t.slippage))}</td>
                  <td style={{ color: tone(t.pnl - t.charges - t.slippage), fontWeight: 700 }}>{rs(t.pnl - t.charges - t.slippage)}</td>
                  <td>{t.source === 'sahi' ? 'Sahi' : 'Angel One'}</td></tr>))}</tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
