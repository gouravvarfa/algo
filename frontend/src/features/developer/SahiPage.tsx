import { useMutation, useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ApiError, get, post } from '../../lib/api'
import { useToast } from '../../lib/toast'
import { SahiLogo } from '../settings/dataSource'
import { SahiKeyCard } from '../settings/MarketDataCard'

interface Group { group: string; calls: number; errors: number; rate_limited: number; last_at: number | null; last_ms: number | null; max_ms: number | null; last_error: string | null; last_error_at: number | null }
interface Strat { id: string; symbol: string; type: string; timeframe: string; trading_symbol: string; token: string; owner: string; ltp: number | null; updated_at: string | null
  candles: number; latest_top: number | null; latest_bottom: number | null; position: string | null; error: string | null }
interface Data {
  key: { configured: boolean; key_id?: string; totp?: boolean; connected_at?: string | null }
  engine_running: boolean
  api?: { mints_24h: number; mint_limit: number; last_mint_at: number | null; token_expires_at: number | null; calls: number; last_error: string | null; groups: Group[] }
  feed?: { connected: boolean; last_tick_age_s: number | null; reconnects: number; subscribed: number; error: string | null }
  strategies?: Strat[]
  users: { username: string; strategies?: number }[]
  scrip_master: { rows: number | null; day: string | null }
}

const ago = (t: number | null | undefined) => { if (!t) return '–'; const s = Math.round(Date.now() / 1000 - t); return s < 60 ? `${s}s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago` }
const until = (t: number | null | undefined) => { if (!t) return '–'; const s = Math.round(t - Date.now() / 1000); return s <= 0 ? 'expired' : s < 3600 ? `in ${Math.round(s / 60)} min` : `in ${(s / 3600).toFixed(1)} h` }
const ms = (v: number | null) => (v == null ? '–' : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`)
const num = (v: number | null) => (v == null ? '–' : v.toLocaleString('en-IN', { maximumFractionDigits: 2 }))
const NAMES: Record<string, string> = { candles: 'Candles (history)', ltp: 'Live price (LTP)', quotes: 'Quotes' }

/** Everything about the Sahi market-data side: key (masked), engine, live stream, API calls, instrument list, users and their strategies. */
export default function SahiPage() {
  const toast = useToast()
  const q = useQuery({ queryKey: ['dev', 'sahi'], queryFn: () => get<Data>('/api/dev/sahi'), refetchInterval: 15_000 })
  const probe = useMutation({
    mutationFn: () => post<{ ok: boolean; token_ms?: number; ltp_ms?: number; nifty?: number; error?: string }>('/api/dev/sahi/probe'),
    onSuccess: (r) => { toast(r.ok ? `Sahi answered: NIFTY ${r.nifty} · token ${r.token_ms} ms · price ${r.ltp_ms} ms` : `Probe failed: ${r.error}`); void q.refetch() },
    onError: (e) => toast(e instanceof ApiError ? e.message : 'Probe failed'),
  })
  const d = q.data
  const feedOk = !!d?.feed?.connected
  const errs = (d?.api?.groups ?? []).reduce((n, g) => n + g.errors, 0)
  const status = !d ? '…' : !d.key.configured ? 'NO KEY' : !d.engine_running ? 'STOPPED' : !feedOk ? 'STREAM DOWN' : errs ? 'ERRORS' : 'OK'
  const tone = status === 'OK' ? 'ok' : status === 'NO KEY' || status === '…' ? 'muted' : status === 'ERRORS' ? 'warn' : 'bad'
  return (
    <div className="page">
      <h1 className="srcchip"><SahiLogo size={26} decorative /> Sahi market data</h1>
      <p className="sub">The second market-data source (one admin key for everybody's charts and paper; a person's REAL orders on Sahi use their own Sahi trading key). Measured on the app's own calls; nothing extra is sent. Refreshes every 15 seconds.
        Each person's own key for REAL orders is in their <Link to="/settings">Settings</Link>.</p>

      <SahiKeyCard />

      <div className="card">
        <div className="card-head" style={{ gap: 10, flexWrap: 'wrap' }}>
          <h2>Overall</h2><span className={'chip ' + tone}>{status}</span><span className="spacer" />
          <button className="btn sm" disabled={probe.isPending || !d?.engine_running} onClick={() => probe.mutate()} title="One live NIFTY 50 price from Sahi. Read-only.">{probe.isPending ? 'Probing…' : 'Probe now'}</button>
        </div>
        {q.isLoading ? <div className="skeleton" style={{ height: 80 }} /> : d && (
          <dl className="kv">
            <dt>Key</dt><dd>{d.key.configured ? `${d.key.key_id} · ${d.key.totp ? 'TOTP (logs in by itself every day)' : 'regular (approve in Sahi daily)'}` : 'not saved'}</dd>
            <dt>Key saved</dt><dd>{d.key.connected_at ? new Date(d.key.connected_at).toLocaleString('en-IN') : '–'}</dd>
            <dt>Engine</dt><dd>{d.engine_running ? `running · ${d.strategies?.length ?? 0} strategies` : 'not running'}</dd>
            {d.api && <>
              <dt>Token</dt><dd>expires {until(d.api.token_expires_at)} · logins in 24 h: {d.api.mints_24h} / {d.api.mint_limit} · last {ago(d.api.last_mint_at)}</dd>
              <dt>API calls</dt><dd>{d.api.calls} since start{d.api.last_error ? ` · last error: ${d.api.last_error}` : ''}</dd>
            </>}
            <dt>Instrument list</dt><dd>{d.scrip_master.rows != null ? `${d.scrip_master.rows.toLocaleString('en-IN')} rows · day ${d.scrip_master.day ?? 'old copy'}` : 'not loaded yet (loads at the first lookup)'}</dd>
          </dl>
        )}
      </div>

      {d?.feed && (
        <div className="card">
          <div className="card-head"><h2>Live stream</h2><span className={'chip ' + (feedOk ? 'ok' : 'bad')}>{feedOk ? 'CONNECTED' : 'DISCONNECTED'}</span></div>
          <dl className="kv">
            <dt>Subscribed</dt><dd>{d.feed.subscribed} instruments (strategies + market bar)</dd>
            <dt>Last tick</dt><dd>{d.feed.last_tick_age_s != null ? `${d.feed.last_tick_age_s} s ago` : 'none yet (market closed?)'}</dd>
            <dt>Reconnects</dt><dd>{d.feed.reconnects}</dd>
            {d.feed.error && <><dt>Last error</dt><dd>{d.feed.error}</dd></>}
          </dl>
        </div>
      )}

      {d?.api && (
        <div className="card">
          <div className="card-head"><h2>Endpoints</h2></div>
          {d.api.groups.length === 0 ? <p className="sub">No call yet.</p> : (
            <div style={{ overflowX: 'auto' }}><table className="tbl">
              <thead><tr><th>Endpoint</th><th>Calls</th><th>Errors</th><th>Rate limited</th><th>Last</th><th>Max</th><th>When</th><th>Last error</th></tr></thead>
              <tbody>{d.api.groups.map((g) => (
                <tr key={g.group}><td>{NAMES[g.group] ?? g.group}</td><td>{g.calls}</td><td className={g.errors ? 'neg' : ''}>{g.errors}</td><td className={g.rate_limited ? 'neg' : ''}>{g.rate_limited}</td>
                  <td>{ms(g.last_ms)}</td><td>{ms(g.max_ms)}</td><td>{ago(g.last_at)}</td><td style={{ maxWidth: 360 }}>{g.last_error ? `${g.last_error} (${ago(g.last_error_at)})` : '–'}</td></tr>
              ))}</tbody>
            </table></div>
          )}
          <p className="sub" style={{ marginTop: 6 }}>Sahi's limits: candles 2 a second, live price 1 a second, 100 token logins a day. The app spaces its calls to stay inside them.</p>
        </div>
      )}

      <div className="card">
        <div className="card-head"><h2>People on Sahi</h2><span className="chip muted">{d?.users.length ?? 0}</span></div>
        {d && (d.users.length === 0 ? <p className="sub">Nobody has picked Sahi yet (Settings → Market data, or the switch in the top bar).</p> : (
          <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>{d.users.map((u) => <span key={u.username} className="chip">{u.username}{u.strategies != null ? ` · ${u.strategies}` : ''}</span>)}</div>
        ))}
      </div>

      {d?.strategies && (
        <div className="card">
          <div className="card-head"><h2>Strategies on Sahi data</h2></div>
          {d.strategies.length === 0 ? <p className="sub">None.</p> : (
            <div style={{ overflowX: 'auto' }}><table className="tbl">
              <thead><tr><th>Owner</th><th>Symbol</th><th>Contract</th><th>LTP</th><th>Top</th><th>Bottom</th><th>Position</th><th>Candles</th><th>Updated</th><th>Error</th></tr></thead>
              <tbody>{d.strategies.map((s) => (
                <tr key={s.id}><td>{s.owner}</td><td>{s.symbol} <span className="sub">{s.type === 'FUTURE' ? 'FUT' : 'EQ'} · {s.timeframe}</span></td><td>{s.trading_symbol}</td>
                  <td>{num(s.ltp)}</td><td>{num(s.latest_top)}</td><td>{num(s.latest_bottom)}</td><td>{s.position ?? 'flat'}</td><td>{s.candles}</td><td>{s.updated_at ?? '–'}</td>
                  <td className={s.error ? 'neg' : ''} style={{ maxWidth: 300 }}>{s.error ?? '–'}</td></tr>
              ))}</tbody>
            </table></div>
          )}
        </div>
      )}
    </div>
  )
}
