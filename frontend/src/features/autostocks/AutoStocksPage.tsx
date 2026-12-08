import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { get, put } from '../../lib/api'

interface Sector { key: string; index: string; d?: number | null; w?: number | null; m?: number | null; verdict: string }
interface Pick { symbol: string; state: string; point: number; close: number; distance_pct: number; days: number; weekly_rsi: number; stop: number | null; as_of: string; sectors: string[]; tier?: string; near?: boolean
  rs?: { vs_nifty_3m?: number | null; vs_nifty_6m?: number | null; rising?: boolean; ok: boolean } | null
  bt?: { trades: number; wins: number; win_pct: number; total_pct: number; pf: number; max_dd_pct: number; from: string | null; ok: boolean } | null }
interface Item { id: string; symbol: string; contract: string; lots: number; lot_size: number; added_at: string; ltp: number | null; margin: number
  position: { direction: string; entry_price: number; stop?: number } | null }
export interface AutoData {
  enabled: boolean; ran_at: string | null; source: string | null; leading?: string | null; rotation_as_of?: string | null; sectors: Sector[]; strong: string[]; universe: number | null
  picks: Pick[]; near: Pick[]; failed: { symbol: string; why: string }[]; log: { at: string; msg: string }[]; items: Item[]; margin_used: number
  report_link?: string
  caps: { capital: number; margin: number; risk: number; band_pct: number; rsi: number; fresh: number; run_after: string }
}

const rs = (v: number | null | undefined) => (v == null ? '–' : '₹' + Math.round(v).toLocaleString('en-IN'))
const tone = (v: string) => (v === 'STRONG' ? 'var(--success)' : v === 'WEAK' ? 'var(--danger)' : 'var(--muted, #888)')

/** Auto Stocks (owner, 8 Dec 2026): the stocks the server picks every evening with the scanner's Top-Bottom BUY rule, run as PAPER 'Only BUY'
 * strategies. The list only chooses stocks; the Top-Bottom engine takes the BUY when a daily close goes through the point. */
export default function AutoStocksPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['auto-picks'], queryFn: () => get<AutoData>('/api/auto-picks'), refetchInterval: 30_000, retry: false })
  const sw = useMutation({ mutationFn: (enabled: boolean) => put('/api/auto-picks/enabled', { enabled }), onSuccess: () => qc.invalidateQueries({ queryKey: ['auto-picks'] }) })
  const d = q.data
  if (q.isError) return <div className="page"><div className="card"><h2>Auto Stocks</h2><p className="sub">Only the owner can see this page.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const pct = Math.min(100, (d.margin_used / d.caps.margin) * 100)

  return (
    <div className="page">
      <div className="card" style={{ borderLeft: '4px solid var(--success)' }}>
        <div className="row" style={{ alignItems: 'center', gap: 24, flexWrap: 'wrap', justifyContent: 'space-between' }}>
          <div>
            <h2 style={{ margin: 0 }}>Auto Stocks · PAPER · Only BUY</h2>
            <div className="sub">Every trading day after {d.caps.run_after} the server takes the Best stocks of the STRONG sectors only (index RSI daily, weekly and monthly
              above 60): each one's top 5 steady leaders, the strongest sector first. The stock must be ahead of Nifty over 3 and 6 months with its lead still growing. A Best stock with weekly RSI above {d.caps.rsi} whose own Only-BUY backtest passes (4+ trades, profit, profit factor 1.3+,
              drawdown 25 % or less, valued at closes) is added whether or not its signal has come; the BUY is taken on its next daily close above the point.
              A stock no longer picked is removed only while flat; 3 losing BUYs in a row take it out for 60 days.</div>
          </div>
          <div className="row" style={{ gap: 8 }}>
            <a className="btn" href={d.report_link ?? '/api/auto-picks/report.pdf'} target="_blank" rel="noreferrer">PDF report</a>
            <button className={d.enabled ? 'btn' : 'btn primary'} onClick={() => sw.mutate(!d.enabled)} disabled={sw.isPending}>{d.enabled ? 'Switch OFF' : 'Switch ON'}</button>
          </div>
        </div>
        <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap' }}>
          <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div><div className="sub">Last scan</div><b>{d.ran_at ? d.ran_at.replace('T', ' ') : 'not yet'}</b>{d.source ? <span className="sub"> · {d.source}</span> : null}</div>
          <div style={{ minWidth: 220 }}>
            <div className="sub">Margin used (est.) {rs(d.margin_used)} of {rs(d.caps.margin)} · capital {rs(d.caps.capital)}</div>
            <div style={{ height: 8, background: 'var(--border, #ddd)', borderRadius: 4 }}><div style={{ width: pct + '%', height: 8, borderRadius: 4, background: 'var(--success)' }} /></div>
          </div>
          <div><div className="sub">Leading sector</div><b>{d.leading ?? '–'}</b>{d.rotation_as_of ? <span className="sub"> · rotation {d.rotation_as_of}</span> : null}</div>
          <div><div className="sub">Max risk per stock</div><b>{rs(d.caps.risk)}</b></div>
        </div>
      </div>

      <div className="card">
        <h3>Sectors</h3>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          {d.sectors.length === 0 ? <span className="sub">No scan yet.</span> : d.sectors.map((s) => (
            <span key={s.key} className="chip" title={`RSI daily ${s.d ?? '–'} · weekly ${s.w ?? '–'} · monthly ${s.m ?? '–'}`} style={{ border: `1px solid ${tone(s.verdict)}`, color: tone(s.verdict), padding: '2px 8px', borderRadius: 12 }}>
              {s.index} · {s.verdict}</span>))}
        </div>
      </div>

      <div className="card">
        <h3>Auto stocks running ({d.items.length})</h3>
        {d.items.length === 0 ? <p className="sub">None yet.</p> : (
          <table className="table"><thead><tr><th>Stock</th><th>Contract</th><th>Lot</th><th>LTP</th><th>Paper position</th><th>Margin (est.)</th><th>Added</th><th /></tr></thead>
            <tbody>{d.items.map((i) => (
              <tr key={i.id}><td><b>{i.symbol}</b></td><td>{i.contract}</td><td>{i.lots} × {i.lot_size}</td><td>{i.ltp ?? '–'}</td>
                <td>{i.position ? <b style={{ color: 'var(--success)' }}>BUY @ {i.position.entry_price}</b> : <span className="sub">waiting for a close above the point</span>}</td>
                <td>{rs(i.margin)}</td><td>{i.added_at.slice(0, 10)}</td><td><Link to={`/top-bottom?i=${i.id}`}>chart</Link></td></tr>))}</tbody></table>)}
      </div>

      <div className="card">
        <h3>Today's picks ({d.picks.length})</h3>
        {d.picks.length === 0 ? <p className="sub">No stock meets every rule today. That is normal: most days give 0 or 1.</p> : <PickTable rows={d.picks} />}
        {d.near.length > 0 && <><h4 style={{ marginTop: 16 }}>Best stocks near the point (0–5 %, for reference)</h4><PickTable rows={d.near} /></>}
      </div>

      <div className="card">
        <h3>Log</h3>
        {d.log.length === 0 ? <p className="sub">Nothing yet.</p> : <ul style={{ margin: 0, paddingLeft: 18 }}>{d.log.map((l, k) => <li key={k}><span className="sub">{l.at}</span> {l.msg}</li>)}</ul>}
        {d.failed.length > 0 && <p className="sub">Could not read: {d.failed.map((f) => f.symbol).join(', ')}</p>}
      </div>
    </div>
  )
}

function PickTable({ rows }: { rows: Pick[] }) {
  return (
    <table className="table"><thead><tr><th>Stock</th><th>Sector</th><th>BUY point</th><th>Close</th><th>Below point</th><th>Weekly RSI</th><th>Sessions on SELL</th><th>First stop</th><th>vs Nifty 3m / 6m</th><th>Backtest (Only BUY)</th></tr></thead>
      <tbody>{rows.map((p) => (
        <tr key={p.symbol}><td><b>{p.symbol}</b>{p.near ? ' · near' : ''}</td><td>{p.sectors.join(', ')}{p.tier ? ` · ${p.tier}` : ''}</td><td>{p.point}</td><td>{p.close}</td><td>{p.distance_pct}%</td>
          <td>{p.weekly_rsi}</td><td>{p.days}</td><td>{p.stop ?? '–'}</td>
          <td style={{ color: p.rs ? (p.rs.ok ? 'var(--success)' : 'var(--danger)') : undefined }}>{p.rs ? `${p.rs.vs_nifty_3m ?? '–'}% / ${p.rs.vs_nifty_6m ?? '–'}%${p.rs.rising ? ' · rising' : ''}` : '–'}</td>
          <td style={{ color: p.bt ? (p.bt.ok ? 'var(--success)' : 'var(--danger)') : undefined }}>{p.bt ? `${p.bt.ok ? 'PASS' : 'FAIL'} · ${p.bt.trades} trades · win ${p.bt.win_pct}% · ${p.bt.total_pct}% · PF ${p.bt.pf} · DD ${p.bt.max_dd_pct}%` : '–'}</td></tr>))}</tbody></table>
  )
}
