import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import TopBottomPage from '../topbottom/TopBottomPage'
import { autoStocksDataSource, DataSourceProvider } from '../../lib/datasource'
import { get, put } from '../../lib/api'
import { KEEP } from '../../lib/warm'

interface Sector { key: string; index: string; d?: number | null; w?: number | null; m?: number | null; verdict: string }
interface Pick { symbol: string; state: string; point: number; close: number; distance_pct: number; days: number; weekly_rsi: number; stop: number | null; as_of: string; sectors: string[]; tier?: string; near?: boolean
  rs?: { vs_nifty_3m?: number | null; vs_nifty_6m?: number | null; rising?: boolean; ok: boolean } | null
  bt?: { trades: number; wins: number; win_pct: number; total_pct: number; pf: number; max_dd_pct: number; from: string | null; ok: boolean } | null }
interface Item { realized?: number; unrealized?: number; id: string; symbol: string; contract: string; lots: number; lot_size: number; added_at: string; ltp: number | null; margin: number
  position: { direction: string; entry_price: number; stop?: number } | null }
export interface AutoData {
  enabled: boolean; ran_at: string | null; source: string | null; leading?: string | null; rotation_as_of?: string | null; sectors: Sector[]; strong: string[]; universe: number | null
  picks: Pick[]; near: Pick[]; failed: { symbol: string; why: string }[]; log: { at: string; msg: string }[]; items: Item[]; margin_used: number
  report_link?: string
  can_manage?: boolean
  pnl?: { total: number; realized: number; open: number; trades: number; wins: number; win_pct: number | null }
  caps: { capital: number; margin: number; risk: number; band_pct: number; rsi: number; fresh: number; run_after: string }
}

const rs = (v: number | null | undefined) => (v == null ? '–' : '₹' + Math.round(v).toLocaleString('en-IN'))

/** Auto Stocks (owner, 8 Dec 2026): the stocks the server picks every evening with the scanner's Top-Bottom BUY rule, run as PAPER 'Only BUY'
 * strategies. The list only chooses stocks; the Top-Bottom engine takes the BUY when a daily close goes through the point. */
export default function AutoStocksPage() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['auto-picks'], queryFn: () => get<AutoData>('/api/auto-picks'), refetchInterval: 30_000, retry: false, gcTime: KEEP })
  const sw = useMutation({ mutationFn: (enabled: boolean) => put('/api/auto-picks/enabled', { enabled }), onSuccess: () => qc.invalidateQueries({ queryKey: ['auto-picks'] }) })
  const d = q.data
  if (q.isError && !d) return <div className="page"><div className="card"><h2>Auto Stocks</h2><p className="sub">Could not load Auto Stocks. Please refresh.</p></div></div>
  if (!d) return <div className="page"><div className="skeleton" style={{ height: 140 }} /></div>
  const pct = Math.min(100, (d.margin_used / d.caps.margin) * 100)

  const top = (
    <div className="card" style={{ borderLeft: '4px solid var(--success)' }}>
      <div className="row" style={{ alignItems: 'center', gap: 24, flexWrap: 'wrap', justifyContent: 'space-between' }}>
        <div>
          <h2 style={{ margin: 0 }}>Auto Stocks · PAPER · Only BUY · Top Bottom</h2>
          <div className="sub">The stocks come from the scanner's One Red list (daily, F&O futures, leading sector, weekly RSI above 60), updated every trading day once the scanner's file is out (~19:00); each one runs the Top Bottom strategy here on its own. ₹1 crore capital, 1% risk a stock.</div>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <a className="btn" href={d.report_link ?? '/api/auto-picks/report.pdf'} target="_blank" rel="noreferrer">PDF report</a>
          {d.can_manage ? <button className={d.enabled ? 'btn' : 'btn primary'} onClick={() => sw.mutate(!d.enabled)} disabled={sw.isPending}>{d.enabled ? 'Switch OFF' : 'Switch ON'}</button>
            : <span className="chip">read-only</span>}
        </div>
      </div>
      <div className="row" style={{ gap: 24, marginTop: 12, flexWrap: 'wrap' }}>
        <div><div className="sub">Total P&L (paper, all auto stocks)</div><b style={{ fontSize: 22, color: (d.pnl?.total ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)' }}>{rs(d.pnl?.total ?? 0)}</b></div>
        <div><div className="sub">Booked</div><b style={{ color: (d.pnl?.realized ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)' }}>{rs(d.pnl?.realized ?? 0)}</b></div>
        <div><div className="sub">Open</div><b style={{ color: (d.pnl?.open ?? 0) >= 0 ? 'var(--success)' : 'var(--danger)' }}>{rs(d.pnl?.open ?? 0)}</b></div>
        <div><div className="sub">Trades · win</div><b>{d.pnl?.trades ?? 0}{d.pnl?.win_pct != null ? ` · ${d.pnl.win_pct}%` : ''}</b></div>
        <div><div className="sub">Status</div><b style={{ color: d.enabled ? 'var(--success)' : 'var(--danger)' }}>{d.enabled ? 'ON' : 'OFF'}</b></div>
        <div><div className="sub">Stocks running</div><b>{d.items.length}</b></div>
        <div><div className="sub">Last scan</div><b>{d.ran_at ? d.ran_at.replace('T', ' ') : 'not yet'}</b></div>
        <div style={{ minWidth: 220 }}>
          <div className="sub">Margin used (est.) {rs(d.margin_used)} of {rs(d.caps.margin)}</div>
          <div style={{ height: 8, background: 'var(--border, #ddd)', borderRadius: 4 }}><div style={{ width: pct + '%', height: 8, borderRadius: 4, background: 'var(--success)' }} /></div>
        </div>
      </div>
      <div className="row" style={{ gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
        {d.items.map((i) => { const v = (i.realized ?? 0) + (i.unrealized ?? 0); return (
          <span key={i.id} className="chip" style={{ padding: '2px 8px', borderRadius: 12, border: '1px solid var(--border, #ddd)' }}>
            {i.symbol} <b style={{ color: v >= 0 ? 'var(--success)' : 'var(--danger)' }}>{rs(v)}</b></span>) })}
      </div>
    </div>
  )
  if (d.items.length === 0) return <div className="page">{top}<div className="card"><p className="sub">No auto stock yet: the next scan adds them.</p></div></div>
  return <DataSourceProvider source={autoStocksDataSource}><TopBottomPage only={d.items.map((i) => i.id)} top={top} /></DataSourceProvider>
}
