import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { get, post } from '../../lib/api'

interface Rot { key: string; now: { m1: number | null; m3: number | null; m6: number | null }; consistent: { symbol: string; hit_rate: number; hits: number; years: number; avg_excess: number }[] }
interface Data {
  enabled: boolean; running: boolean; progress: { running: boolean; done: number; total: number; started?: string; failed?: number }; run_after: string
  last_day: string | null; ran_at: string | null; source: string | null; history_stocks: number; rotation_stocks: number | null; rotation_as_of: string | null
  leading: string | null; strong: string[]; sectors: { key: string; index: string; d?: number; w?: number; m?: number; verdict: string }[]; rotation: Rot[]
  picks: { symbol: string; point: number; close: number; distance_pct: number; tier?: string }[]; failed: { symbol: string; why: string }[]
  items: { id: string; symbol: string; contract: string; ltp: number | null; position: string | null; error: string | null; updated_at: string | null }[]
  log: { at: string; msg: string }[]
}

/** Developer view of the Auto stocks evening job: is it running, how far, what it read, what it decided, and every error. Read only. */
export default function AutoJobPage() {
  const q = useQuery({ queryKey: ['dev', 'auto-stocks'], queryFn: () => get<Data>('/api/dev/auto-stocks'), refetchInterval: 10_000 })
  const qc = useQueryClient()
  const run = useMutation({ mutationFn: () => post<{ started: boolean; why?: string }>('/api/dev/auto-stocks/run'), onSuccess: () => qc.invalidateQueries({ queryKey: ['dev', 'auto-stocks'] }) })
  const d = q.data
  if (q.isError) return <div className="card"><h2>Auto stocks job</h2><p className="sub">Could not load.</p></div>
  if (!d) return <div className="skeleton" style={{ height: 140 }} />
  const p = d.progress
  return (
    <>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
          <h2>Auto stocks job</h2>
          <button className="btn primary" onClick={() => run.mutate()} disabled={run.isPending || d.running}>{d.running ? 'Running…' : 'Run scan now'}</button>
        </div>
        {run.data && !run.data.started && <p className="sub">Not started: {run.data.why}</p>}
        <div className="row" style={{ gap: 24, flexWrap: 'wrap' }}>
          <div><div className="sub">Switch</div><b>{d.enabled ? 'ON' : 'OFF'}</b></div>
          <div><div className="sub">Now</div><b>{d.running ? `running · ${p.done}/${p.total} stocks` : 'idle'}</b></div>
          <div><div className="sub">Runs</div><b>trading days after {d.run_after} IST</b></div>
          <div><div className="sub">Last run</div><b>{d.ran_at?.replace('T', ' ') ?? 'never'}</b>{d.source ? <span className="sub"> · {d.source}</span> : null}</div>
          <div><div className="sub">Stocks with year history</div><b>{d.history_stocks}</b></div>
          <div><div className="sub">Read last run</div><b>{d.rotation_stocks ?? '–'}</b>{p.failed ? <span className="sub"> · {p.failed} failed</span> : null}</div>
          <div><div className="sub">Data as of</div><b>{d.rotation_as_of ?? '–'}</b></div>
          <div><div className="sub">Leading sector</div><b>{d.leading ?? '–'}</b></div>
        </div>
        {d.running && p.total > 0 && <div style={{ height: 6, background: 'var(--border, #ddd)', borderRadius: 3, marginTop: 10 }}><div style={{ width: `${(p.done / p.total) * 100}%`, height: 6, background: 'var(--accent, #3b82f6)', borderRadius: 3 }} /></div>}
      </div>

      <div className="card">
        <h3>Sector rotation (3-month median, steady leaders: top 5 on the PDF, top 10 tested for paper)</h3>
        <table className="table"><thead><tr><th>Sector</th><th>Index RSI d / w / m</th><th>m1</th><th>m3</th><th>m6</th><th>Top 5 steady leaders</th></tr></thead>
          <tbody>{d.rotation.map((r) => {
            const s = d.sectors.find((x) => x.key === r.key)
            return (
              <tr key={r.key} style={r.key === d.leading ? { fontWeight: 700 } : undefined}>
                <td>{r.key}{r.key === d.leading ? ' · leading' : ''}{d.strong.includes(r.key) ? ' · STRONG' : ''}</td>
                <td>{s ? `${s.d ?? '–'} / ${s.w ?? '–'} / ${s.m ?? '–'}` : 'no index'}</td>
                <td>{r.now.m1 ?? '–'}</td><td>{r.now.m3 ?? '–'}</td><td>{r.now.m6 ?? '–'}</td>
                <td>{r.consistent.map((c) => `${c.symbol} (${c.hits}/${c.years})`).join(', ') || '–'}</td>
              </tr>)
          })}</tbody></table>
      </div>

      <div className="card">
        <h3>Picks ({d.picks.length}) · Auto strategies ({d.items.length})</h3>
        <p className="sub">{d.picks.map((x) => `${x.symbol} ${x.distance_pct}% below ${x.point} (${x.tier ?? ''})`).join(' · ') || 'No pick.'}</p>
        {d.items.length > 0 && <table className="table"><thead><tr><th>Stock</th><th>Contract</th><th>LTP</th><th>Paper</th><th>Updated</th><th>Error</th></tr></thead>
          <tbody>{d.items.map((i) => <tr key={i.id}><td>{i.symbol}</td><td>{i.contract}</td><td>{i.ltp ?? '–'}</td><td>{i.position ?? 'flat'}</td><td>{i.updated_at ?? '–'}</td><td style={{ color: i.error ? 'var(--danger)' : undefined }}>{i.error ?? '–'}</td></tr>)}</tbody></table>}
        {d.failed.length > 0 && <p className="sub" style={{ color: 'var(--danger)' }}>Not read: {d.failed.map((f) => `${f.symbol} (${f.why})`).join(', ')}</p>}
      </div>

      <div className="card">
        <h3>Log</h3>
        <ul style={{ margin: 0, paddingLeft: 18 }}>{d.log.map((l, k) => <li key={k}><span className="sub">{l.at}</span> {l.msg}</li>)}</ul>
      </div>
    </>
  )
}
